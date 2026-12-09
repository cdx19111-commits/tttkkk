"""配音与字幕时间轴。

优先使用本机已配置的 edge-tts（中文神经音色）；失败时退回 macOS say，
保证任务仍能出片。字幕优先使用 TTS 返回的句子时间戳，再按标点拆成
适合竖屏阅读的短句，并按字数比例分配时长。
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import time
import wave
from pathlib import Path

from . import config

LEAD = 0.5
GAP = 0.45
TAIL = 1.2
SR = 24000


class TTSError(RuntimeError):
    pass


def normalize_for_tts(text: str) -> str:
    text = str(text or "")
    text = text.replace("mAh", "毫安时").replace("mah", "毫安时")
    text = text.replace("ƒ/", "f").replace("f/", "f")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*W\b", r"\1瓦", text, flags=re.I)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*g\b", r"\1克", text, flags=re.I)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*mm\b", r"\1毫米", text, flags=re.I)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*Hz\b", r"\1赫兹", text, flags=re.I)
    # 中文口播里空格会被 TTS 读成停顿，甚至写成逗号；统一去掉。
    text = re.sub(r"\s+", "", text)
    text = text.replace("vs", "对比")
    return text


def _run(cmd: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def probe_duration(path: Path) -> float:
    result = _run([
        config.FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path),
    ], timeout=30)
    if result.returncode != 0:
        raise TTSError(f"无法读取音频时长：{result.stderr[-300:]}")
    return float(result.stdout.strip())


def _parse_srt(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8", errors="ignore").replace("\ufeff", "")
    cues = []
    pattern = re.compile(
        r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
        r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*\n(.*?)(?=\n\s*\n|\Z)",
        re.S,
    )
    for match in pattern.finditer(raw):
        h1, m1, s1, ms1, h2, m2, s2, ms2 = [int(match.group(i)) for i in range(1, 9)]
        start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000
        end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000
        text = re.sub(r"\s*\n\s*", "", match.group(9)).strip()
        if text:
            cues.append({"start": start, "end": max(end, start + 0.35), "text": text})
    return cues


def split_subtitle_text(text: str, max_chars: int = 18) -> list[str]:
    text = re.sub(r"\s+", "", str(text or ""))
    if not text:
        return []
    clauses = re.findall(r"[^，。！？；、]*[，。！？；、]?", text)
    clauses = [clause for clause in clauses if clause]
    chunks: list[str] = []
    current = ""
    for clause in clauses:
        if len(clause) <= max_chars:
            if len(current) + len(clause) <= max_chars:
                current += clause
            else:
                if current:
                    chunks.append(current)
                current = clause
        else:
            if current:
                chunks.append(current); current = ""
            # 长句按数字+单位、英文型号、单个汉字切，避免把 6.3英寸 拆开
            token_re = re.compile(
                r"[A-Za-z0-9][A-Za-z0-9.+/%-]*(?:英寸|毫安时|毫安|毫米|赫兹|万|亿|克|瓦|倍|核|代)?|."
            )
            part = ""
            for token in token_re.findall(clause):
                if part and len(part) + len(token) > max_chars:
                    chunks.append(part); part = token
                else:
                    part += token
            if part:
                chunks.append(part)
    if current:
        chunks.append(current)
    return [chunk for chunk in chunks if chunk.strip()]

def _cues_from_srt(srt: Path, scene_start: float) -> list[dict]:
    cues: list[dict] = []
    for cue in _parse_srt(srt):
        chunks = split_subtitle_text(cue["text"])
        if not chunks:
            continue
        total_chars = sum(len(chunk) for chunk in chunks)
        duration = max(0.4, cue["end"] - cue["start"])
        cursor = scene_start + cue["start"]
        for chunk in chunks:
            share = duration * (len(chunk) / total_chars)
            if chunk.strip("，。！？；、 "):
                if cues and cursor - cues[-1]["end"] < 0.05 and len(chunk) <= 2:
                    cues[-1]["text"] += chunk
                    cues[-1]["end"] = round(cursor + share, 3)
                else:
                    cues.append({"start": round(cursor, 3), "end": round(cursor + share, 3),
                                 "text": chunk})
            cursor += share
    # 太短的碎句并入前一句，避免一闪而过
    merged: list[dict] = []
    for cue in cues:
        if merged and (cue["end"] - cue["start"] < 0.35 or len(cue["text"]) <= 2):
            merged[-1]["text"] += cue["text"]
            merged[-1]["end"] = max(merged[-1]["end"], cue["end"])
        else:
            merged.append(cue)
    return merged


def _cues_proportional(text: str, scene_start: float, duration: float) -> list[dict]:
    chunks = split_subtitle_text(text)
    if not chunks:
        return []
    total_chars = sum(len(chunk) for chunk in chunks)
    cues = []
    cursor = scene_start
    for chunk in chunks:
        share = duration * (len(chunk) / total_chars)
        cues.append({"start": round(cursor, 3), "end": round(cursor + share, 3), "text": chunk})
        cursor += share
    return cues


def _synthesize_edge(text: str, out_mp3: Path, out_srt: Path, rate: str) -> None:
    cmd = [
        config.EDGE_TTS, "--voice", config.TTS_VOICE, f"--rate={rate}",
        "--text", text, "--write-media", str(out_mp3), "--write-subtitles", str(out_srt),
    ]
    last_error = ""
    for attempt in range(2):
        result = _run(cmd, timeout=18)
        if result.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 1000:
            return
        last_error = result.stderr[-400:] or "无输出"
        time.sleep(1.2 * (attempt + 1))
    raise TTSError(f"edge-tts 失败：{last_error}")


def _synthesize_say(text: str, out_mp3: Path, out_aiff: Path) -> float:
    # 新版 macOS 对 --data-format 支持不稳定，直接输出默认 AIFF，交给 ffmpeg 重采样。
    cmd = ["say", "-v", "Tingting", "-r", "190", "-o", str(out_aiff), text]
    result = _run(cmd, timeout=120)
    if result.returncode != 0 or not out_aiff.is_file() or out_aiff.stat().st_size < 1000:
        raise TTSError(f"系统 TTS 失败：{result.stderr[-200:]}")
    return probe_duration(out_aiff)


def _mp3_to_wav(src: Path, dst: Path) -> None:
    subprocess.run([
        config.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
        "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(dst),
    ], check=True, capture_output=True)
    if not dst.is_file() or dst.stat().st_size < 1000:
        raise TTSError("音频转 WAV 失败")


def _concat_wav(paths: list[Path], scenes: list[dict], lead: float, gap: float,
                tail: float, out: Path) -> float:
    with wave.open(str(out), "wb") as writer:
        writer.setnchannels(1); writer.setsampwidth(2); writer.setframerate(SR)
        writer.writeframes(b"\x00\x00" * int(SR * lead))
        for index, path in enumerate(paths):
            with wave.open(str(path), "rb") as reader:
                if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
                    raise TTSError("配音 WAV 参数异常")
                writer.writeframes(reader.readframes(reader.getnframes()))
            pause = gap if index < len(paths) - 1 else tail
            writer.writeframes(b"\x00\x00" * int(SR * pause))
    return probe_duration(out)


def synthesize(job_dir: Path, scenes: list[dict]) -> dict:
    """生成四段配音、同步字幕和整条音轨，返回 timing 结构。"""
    voice_dir = job_dir / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    def attempt(rate: str, use_say: bool = False) -> tuple[list[Path], list[Path], list[float]]:
        mp3s, srts, durations = [], [], []
        for index, scene in enumerate(scenes):
            text = normalize_for_tts(scene["narration"])
            mp3 = voice_dir / f"scene_{index}.mp3"
            srt = voice_dir / f"scene_{index}.srt"
            wav = voice_dir / f"scene_{index}.wav"
            if use_say:
                aiff = voice_dir / f"scene_{index}.aiff"
                _synthesize_say(text, mp3, aiff)
                subprocess.run([
                    config.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(aiff),
                    "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(wav),
                ], check=True, capture_output=True)
                srt.unlink(missing_ok=True)
            else:
                _synthesize_edge(text, mp3, srt, rate)
                _mp3_to_wav(mp3, wav)
                time.sleep(0.6)
            durations.append(probe_duration(wav))
        return [voice_dir / f"scene_{i}.wav" for i in range(len(scenes))], \
            [voice_dir / f"scene_{i}.srt" for i in range(len(scenes))], durations

    rate = config.TTS_RATE
    try:
        wavs, srts, durations = attempt(rate)
    except TTSError as exc:
        warnings.append(f"edge-tts 不可用，改用系统 TTS：{exc}")
        wavs, srts, durations = attempt(rate, use_say=True)

    def projected(ds: list[float], tail_s: float = TAIL) -> float:
        return LEAD + sum(ds) + GAP * (len(ds) - 1) + tail_s

    if projected(durations) > 48.5:
        for faster in ("+8%", "+14%"):
            rate = faster
            try:
                wavs, srts, durations = attempt(rate)
                warnings.append(f"口播偏长，已按 {rate} 语速重新配音")
                if projected(durations) <= 48.5:
                    break
            except TTSError as exc:
                warnings.append(f"加速配音失败：{exc}")
                break
    tail = TAIL
    if projected(durations, tail) < 40:
        tail = min(4.5, tail + (40 - projected(durations, tail)))
        warnings.append(f"口播偏短，已把片尾停留延长到 {tail:.1f} 秒")

    voice_path = job_dir / "voice.wav"
    total = _concat_wav(wavs, scenes, LEAD, GAP, tail, voice_path)

    scene_durations = []
    scene_starts = []
    cursor = 0.0
    for index, duration in enumerate(durations):
        extra = GAP if index < len(durations) - 1 else tail
        if index == 0:
            extra += LEAD
            cursor = 0.0
            scene_durations.append(LEAD + duration + (GAP if len(durations) > 1 else tail))
            scene_starts.append(0.0)
            cursor = scene_durations[-1]
            continue
        scene_starts.append(cursor)
        scene_durations.append(duration + extra)
        cursor += scene_durations[-1]

    subtitles: list[dict] = []
    for index, (scene, srt) in enumerate(zip(scenes, srts)):
        start = scene_starts[index] + (LEAD if index == 0 else 0.0)
        cues = _cues_from_srt(srt, start) if srt.is_file() else []
        if not cues:
            cues = _cues_proportional(normalize_for_tts(scene["narration"]), start, durations[index])
        subtitles.extend(cues)

    subtitles.sort(key=lambda cue: (cue["start"], cue["end"]))
    for index in range(1, len(subtitles)):
        if subtitles[index]["start"] < subtitles[index - 1]["end"]:
            subtitles[index]["start"] = subtitles[index - 1]["end"]
        if subtitles[index]["end"] <= subtitles[index]["start"]:
            subtitles[index]["end"] = subtitles[index]["start"] + 0.35
    timing = {
        "lead": LEAD, "gap": GAP, "tail": tail,
        "rate": rate,
        "scene_durations": [round(x, 3) for x in scene_durations],
        "scene_starts": [round(x, 3) for x in scene_starts],
        "scene_audio_durations": [round(x, 3) for x in durations],
        "subtitles": subtitles,
        "voice_wav": str(voice_path),
        "total_duration": round(total, 3),
        "warnings": warnings,
    }
    return timing


def run_async(coro):
    return asyncio.run(coro)
