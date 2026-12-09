"""FFmpeg 成片：四段海报做缓慢推拉，烧录字幕，混入配音与轻量背景音乐。"""
from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import config


class RenderError(RuntimeError):
    pass


def _run(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RenderError(result.stderr[-1200:] or "FFmpeg 执行失败")
    return result


def _probe(path: Path) -> dict:
    result = _run([
        config.FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ], timeout=60)
    return json.loads(result.stdout)


def make_bgm(path: Path, duration: float) -> None:
    """合成一条无版权风险的轻量背景音乐（柔和和弦垫 + 拨弦 + 轻鼓点）。"""
    sr = 48000
    n = max(1, int(duration * sr))
    t = np.arange(n, dtype=np.float32) / sr
    music = np.zeros(n, dtype=np.float32)
    chords = [
        [261.63, 329.63, 392.00, 493.88],  # Cmaj7
        [196.00, 246.94, 293.66, 392.00],  # G
        [220.00, 261.63, 329.63, 392.00],  # Am7
        [174.61, 220.00, 261.63, 329.63],  # Fmaj7
    ]
    bar = 4.0
    bars = int(math.ceil(duration / bar)) + 1
    for bar_index in range(bars):
        start = bar_index * bar
        if start >= duration:
            break
        chord = chords[bar_index % len(chords)]
        length = min(bar + 0.6, duration - start)
        idx = slice(int(start * sr), min(n, int((start + length) * sr)))
        tt = t[idx] - start
        attack = np.clip(tt / 0.35, 0, 1)
        release = np.clip((length - tt) / 0.55, 0, 1)
        env = attack * release
        for note_index, freq in enumerate(chord):
            music[idx] += 0.045 * env * np.sin(2 * np.pi * freq * tt + note_index * 0.4)
        music[idx] += 0.075 * env * np.sin(2 * np.pi * (chord[0] / 2) * tt)
        for step in range(8):
            note_start = start + step * 0.5
            if note_start >= duration:
                break
            note = chord[step % len(chord)] * 2
            offset = int(note_start * sr)
            tail = min(n - offset, int(0.42 * sr))
            if tail <= 0:
                continue
            tt = np.arange(tail) / sr
            music[offset:offset + tail] += 0.028 * np.exp(-tt / 0.16) * np.sin(
                2 * np.pi * note * tt)
    for beat in np.arange(0, duration, 2.0):
        offset = int(beat * sr)
        tail = min(n - offset, int(0.28 * sr))
        if tail <= 0:
            continue
        tt = np.arange(tail) / sr
        music[offset:offset + tail] += 0.085 * np.exp(-tt / 0.09) * np.sin(
            2 * np.pi * 54 * tt)
    for tick in np.arange(0, duration, 1.0):
        offset = int(tick * sr)
        tail = min(n - offset, int(0.05 * sr))
        if tail <= 0:
            continue
        rng = np.random.default_rng(int(tick * 1000))
        music[offset:offset + tail] += 0.012 * np.exp(
            -np.arange(tail) / sr / 0.012) * rng.normal(0, 1, tail)
    fade_in = np.clip(t / 1.2, 0, 1)
    fade_out = np.clip((duration - t) / 2.2, 0, 1)
    music *= fade_in * fade_out
    peak = float(np.max(np.abs(music))) or 1.0
    music = music * (0.72 / peak)
    stereo = np.stack([music, np.roll(music, 24)], axis=1)
    pcm = np.clip(stereo * 32767, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(2)
        writer.setsampwidth(2)
        writer.setframerate(sr)
        writer.writeframes(pcm.tobytes())


def _scene_clip(poster: Path, duration: float, index: int, out: Path,
                scene_start: float, scene_subs: list[tuple[int, dict]]) -> None:
    # 用 1.1 倍画布 + crop 做缓慢横移；比 zoompan 省很多 CPU，画面仍有动效。
    pans = [
        ("(iw-ow)/2+12*sin(t*0.25)", "(ih-oh)/2"),
        ("(iw-ow)/2-16*sin(t*0.22)", "(ih-oh)/2+4*sin(t*0.30)"),
        ("(iw-ow)/2+16*sin(t*0.20)", "(ih-oh)/2-4*sin(t*0.25)"),
        ("(iw-ow)/2-12*sin(t*0.24)", "(ih-oh)/2"),
    ]
    x_expr, y_expr = pans[index % len(pans)]
    fade_out_start = max(0.1, duration - 0.32)
    vf = (
        "scale=1124:1998,"
        f"crop=1080:1920:x='{x_expr}':y='{y_expr}',setsar=1,"
        "fade=t=in:st=0:d=0.30,"
        f"fade=t=out:st={fade_out_start:.3f}:d=0.32,"
        "format=yuv420p[base]"
    )
    filters = [vf]
    current = "base"
    for order, (_, cue) in enumerate(scene_subs, start=1):
        start = max(0.0, float(cue["start"]) - scene_start)
        end = min(duration, float(cue["end"]) - scene_start)
        if end <= start + 0.05:
            continue
        label = f"v{order}"
        filters.append(
            f"[{current}][{order}:v]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})'[{label}]"
        )
        current = label
    args = [config.FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-framerate", "30", "-t", f"{duration:.3f}", "-i", str(poster)]
    # 字幕输入顺序与 filters 中 [{order}:v] 的序号一致
    for _, cue in scene_subs:
        args += ["-loop", "1", "-framerate", "30", "-t", f"{duration:.3f}",
                 "-i", str(cue["_path"])]
    args += ["-filter_complex", ";".join(filters), "-map", f"[{current}]", "-an",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
             "-g", "30", "-pix_fmt", "yuv420p", "-r", "30",
             "-threads", "2", "-filter_threads", "2", str(out)]
    _run(args, timeout=300)



def render(job_dir: Path, posters: list[Path], timing: dict) -> Path:
    durations = timing["scene_durations"]
    starts = timing["scene_starts"]
    total = float(sum(durations))
    if len(posters) != 4:
        raise RenderError("需要 4 张海报")
    subtitles = timing.get("subtitles") or []
    sub_paths = [job_dir / "subs" / f"sub_{index:02d}.png" for index in range(len(subtitles))]

    clips = []
    for index, (poster, duration) in enumerate(zip(posters, durations)):
        scene_start = float(starts[index])
        scene_subs = []
        for sub_index, cue in enumerate(subtitles):
            if not sub_paths[sub_index].is_file():
                continue
            if cue["end"] <= scene_start or cue["start"] >= scene_start + duration:
                continue
            scene_subs.append((sub_index, dict(cue, _path=str(sub_paths[sub_index]))))
        clip = job_dir / f"scene_{index}.mp4"
        _scene_clip(poster, duration, index, clip, scene_start, scene_subs)
        clips.append(clip)

    concat_list = job_dir / "scenes.txt"
    concat_list.write_text("".join(f"file '{clip.name}'\n" for clip in clips), encoding="utf-8")
    base = job_dir / "base.mp4"
    _run([config.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat",
          "-safe", "0", "-i", str(concat_list), "-c", "copy", "-avoid_negative_ts", "make_zero",
          str(base)], timeout=300)

    bgm = job_dir / "bgm.wav"
    make_bgm(bgm, total)

    filters = [
        "[1:a]aresample=48000,volume=1.0[voice]",
        f"[2:a]aresample=48000,volume=0.16,"
        f"afade=t=in:st=0:d=1.2,afade=t=out:st={max(0.0, total - 2.4):.2f}:d=2.4[bgm]",
        "[voice][bgm]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.94[audio]",
    ]
    out = job_dir / "final.mp4"
    _run([
        config.FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(base), "-i", str(job_dir / "voice.wav"), "-i", str(bgm),
        "-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[audio]",
        "-t", f"{total:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart", str(out),
    ], timeout=300)

    info = _probe(out)
    video_stream = next((s for s in info["streams"] if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in info["streams"] if s.get("codec_type") == "audio"), {})
    duration = float(info.get("format", {}).get("duration") or 0)
    result = {
        "path": str(out),
        "duration": round(duration, 2),
        "width": int(video_stream.get("width") or 0),
        "height": int(video_stream.get("height") or 0),
        "fps": video_stream.get("r_frame_rate"),
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_stream.get("codec_name"),
        "has_audio": bool(audio_stream),
        "size_bytes": out.stat().st_size,
    }
    if result["width"] != config.VIDEO_W or result["height"] != config.VIDEO_H:
        raise RenderError(f"成片尺寸异常：{result['width']}x{result['height']}")
    if not (40 <= duration <= 50.5):
        raise RenderError(f"成片时长 {duration:.1f}s 不在 40~50 秒")
    if not result["has_audio"]:
        raise RenderError("成片没有音轨")
    (job_dir / "render_check.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    return out
