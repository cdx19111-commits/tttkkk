/* 视频创作中心 · 前端模块（独立资源，不修改共享外壳） */

const STAGES = [
  ["prepare", "读取图库素材"],
  ["script", "生成讲解稿"],
  ["tts", "配音 + 字幕"],
  ["posters", "生成四张图"],
  ["render", "FFmpeg 合成"],
];
const STAGE_TEXT = {
  queued: "等待 n8n 工作流启动…",
  prepare: "正在从图库读取型号、参数和 A 级白底图…",
  script: "DeepSeek 正在根据真实参数写分镜和讲解稿…",
  tts: "正在生成配音，并按配音时间生成字幕…",
  posters: "正在生成封面对比、参数对比、差异讲解、购机导购四张图…",
  render: "FFmpeg 正在合成动效、转场、配音、字幕和背景音乐…",
  done: "生成完成。",
};
const QUICK_MODELS = ["小米 17", "小米 17 Pro", "vivo X300", "vivo X300 Pro", "OPPO Find X9", "iPhone 18 Pro"];

const esc = (value) => String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {hour12: false});
}

function statusText(status) {
  return {queued: "排队中", running: "生成中", completed: "已完成", failed: "失败"}[status] || status;
}

export async function mount(root) {
  const $ = (id) => root.querySelector(`#${id}`);
  const apiBase = (() => {
    const override = new URLSearchParams(location.search).get("video_api");
    if (override) return override.replace(/\/$/, "");
    const local = ["127.0.0.1", "localhost", "0.0.0.0"].includes(location.hostname);
    if (local) return "http://127.0.0.1:8091";
    // 生产图库走 18090；视频服务由同机 nginx 的 /video-center-api/ 反代到 127.0.0.1:8091
    if (location.port === "18090") return `${location.protocol}//${location.hostname}/video-center-api`;
    return "/api/v1/video-center";
  })();

  const state = {
    selected: {a: null, b: null},
    healthy: false,
    busy: false,
    currentJobId: "",
    job: null,
    pollTimer: 0,
    searchTimers: {a: 0, b: 0},
    searchAbort: {a: null, b: null},
    history: [],
  };

  const assetUrl = (path) => {
    if (!path) return "";
    if (/^https?:\/\//i.test(path)) return path;
    return apiBase + (path.startsWith("/") ? path : `/${path}`);
  };
  const versioned = (path, version) => {
    const url = assetUrl(path);
    if (!url || !version) return url;
    return `${url}${url.includes("?") ? "&" : "?"}v=${encodeURIComponent(version)}`;
  };

  async function request(path, options = {}) {
    const response = await fetch(assetUrl(path), {
      ...options,
      headers: {"Content-Type": "application/json", ...(options.headers || {})},
    });
    let data = {};
    try { data = await response.json(); } catch (_) { data = {}; }
    if (!response.ok) throw new Error(data.detail || `请求失败（HTTP ${response.status}）`);
    return data;
  }

  let toastTimer = 0;
  function toast(message, ok = true) {
    root.querySelectorAll(".vc-toast").forEach((el) => el.remove());
    const el = document.createElement("div");
    el.className = `vc-toast${ok ? "" : " err"}`;
    el.textContent = message;
    document.body.appendChild(el);
    clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => el.remove(), 2800);
  }

  function setHealth(ok, text) {
    state.healthy = ok;
    const el = $("vcHealth");
    if (!el) return;
    el.className = `vc-health ${ok ? "ok" : "err"}`;
    el.innerHTML = `<i></i>${esc(text)}`;
    updateGenerate();
  }

  async function checkHealth() {
    try {
      const data = await request("/healthz");
      setHealth(!!data.ok, data.ok ? "视频服务在线 · n8n 工作流已连接" : "视频服务异常");
    } catch (error) {
      setHealth(false, "视频服务未连接（先运行 run/start.sh）");
    }
  }

  function miniParams(model) {
    const p = model.preview || model.params || {};
    const picks = [p["屏幕尺寸"], p["电池容量"], p["重量"]].filter(Boolean);
    return picks.map((v) => `<span>${esc(v)}</span>`).join("");
  }

  function renderSelected(slot) {
    const model = state.selected[slot];
    const selectedEl = $(slot === "a" ? "vcSelectedA" : "vcSelectedB");
    const searchEl = $(slot === "a" ? "vcSearchBoxA" : "vcSearchBoxB");
    const hintEl = $(slot === "a" ? "vcHintA" : "vcHintB");
    const clearBtn = root.querySelector(`[data-vc-clear="${slot}"]`);
    const slotEl = root.querySelector(`.vc-slot[data-slot="${slot}"]`);
    if (!model) {
      selectedEl.hidden = true;
      selectedEl.innerHTML = "";
      searchEl.hidden = false;
      hintEl.hidden = false;
      clearBtn.hidden = true;
      slotEl.classList.remove("filled");
      return;
    }
    selectedEl.hidden = false;
    searchEl.hidden = true;
    hintEl.hidden = true;
    clearBtn.hidden = false;
    slotEl.classList.add("filled");
    const params = model.params || {};
    selectedEl.innerHTML = `
      <img src="${esc(assetUrl(model.thumb))}" alt="${esc(model.model)}">
      <div>
        <div class="vc-selected-name">${esc(model.model)}</div>
        <div class="vc-selected-meta">${esc(model.brand || "")} · Gaia ${esc(model.model_id)} · ${esc(model.image_count || 0)} 张白底图</div>
        <div class="vc-mini-params">
          ${["屏幕尺寸", "电池容量", "重量"].map((key) => params[key] ? `<span>${esc(key.replace("尺寸", "").replace("容量", ""))} ${esc(params[key])}</span>` : "").join("")}
        </div>
      </div>`;
  }

  function updateGenerate() {
    const {a, b} = state.selected;
    const button = $("vcGenerate");
    const hint = $("vcGenerateHint");
    if (!button) return;
    let text = "先选出两款不同型号。";
    let ok = false;
    if (a && b && a.model_id === b.model_id) text = "两款型号相同，请换一款再生成。";
    else if (a && b) {
      text = `将生成「${a.model} vs ${b.model}」对比视频。`;
      ok = true;
    } else if (a || b) text = "再选一款不同型号。";
    if (!state.healthy) { text = "视频服务未连接，请先启动本地服务。"; ok = false; }
    if (state.busy) { text = "已有任务在生成，请等待完成。"; ok = false; }
    button.disabled = !ok;
    hint.textContent = text;
  }

  function renderSearchResults(slot, models) {
    const box = $(slot === "a" ? "vcResultsA" : "vcResultsB");
    if (!models.length) {
      box.innerHTML = `<div class="vc-results-empty">没有找到带 A 级白底图的型号，换个关键词试试</div>`;
      box.hidden = false;
      return;
    }
    const selectedId = state.selected[slot]?.model_id;
    box.innerHTML = models.map((model) => {
      const preview = model.preview || model.params || {};
      const bits = [preview["屏幕尺寸"], preview["电池容量"], preview["重量"]].filter(Boolean).join(" · ");
      return `<button type="button" class="vc-result-item" data-vc-model="${esc(model.model_id)}" data-vc-slot="${slot}">
        <img src="${esc(assetUrl(model.thumb))}" loading="lazy" alt="">
        <span class="vc-result-main"><b>${esc(model.model)}</b><small>${esc(model.brand || "")} · Gaia ${esc(model.model_id)}</small><em>${esc(bits)}</em></span>
        <span class="vc-pick">${selectedId === model.model_id ? "已选" : "选择 →"}</span>
      </button>`;
    }).join("");
    box.hidden = false;
    // 把完整参数挂到按钮上，选择时免二次请求
    models.forEach((model) => {
      const btn = box.querySelector(`[data-vc-model="${CSS.escape(String(model.model_id))}"]`);
      if (btn) btn._vcModel = model;
    });
  }

  async function doSearch(slot, query) {
    const box = $(slot === "a" ? "vcResultsA" : "vcResultsB");
    if (!query.trim()) {
      box.innerHTML = `<div class="vc-results-empty">输入型号搜索，或点下方快速填入</div>`;
      box.hidden = false;
      return;
    }
    box.innerHTML = `<div class="vc-results-empty">搜索中…</div>`;
    box.hidden = false;
    try {
      if (state.searchAbort[slot]) state.searchAbort[slot].abort();
      const controller = new AbortController();
      state.searchAbort[slot] = controller;
      const data = await request(`/api/models?q=${encodeURIComponent(query.trim())}&limit=10`, {signal: controller.signal});
      renderSearchResults(slot, data.items || []);
    } catch (error) {
      if (error.name === "AbortError") return;
      box.innerHTML = `<div class="vc-results-empty">${esc(error.message || "搜索失败")}</div>`;
    }
  }

  function selectModel(slot, model) {
    const other = state.selected[slot === "a" ? "b" : "a"];
    if (other && other.model_id === model.model_id) {
      toast("两款型号不能相同，请换一款", false);
      return;
    }
    state.selected[slot] = model;
    renderSelected(slot);
    const box = $(slot === "a" ? "vcResultsA" : "vcResultsB");
    box.hidden = true;
    updateGenerate();
  }

  function clearSlot(slot) {
    state.selected[slot] = null;
    renderSelected(slot);
    const input = $(slot === "a" ? "vcSearchA" : "vcSearchB");
    if (input) input.value = "";
    updateGenerate();
  }

  function markSteps(stage, status) {
    const order = STAGES.map(([key]) => key);
    const current = order.indexOf(stage);
    root.querySelectorAll(".vc-steps li").forEach((li) => {
      const index = order.indexOf(li.dataset.stage);
      li.classList.remove("active", "done");
      if (status === "completed") { li.classList.add("done"); return; }
      if (current < 0) return;
      if (index < current) li.classList.add("done");
      else if (index === current && status === "running") li.classList.add("active");
      else if (index === current && status === "failed") li.classList.add("active");
    });
  }

  function showProgress(job) {
    $("vcProgress").hidden = false;
    $("vcResult").hidden = true;
    $("vcProgressTitle").textContent = `正在生成：${job.model_a} vs ${job.model_b}`;
    const pct = Math.max(0, Math.min(100, Number(job.progress || 0)));
    $("vcProgressPct").textContent = `${pct}%`;
    $("vcProgressBar").style.width = `${pct}%`;
    $("vcProgressMsg").textContent = job.error || STAGE_TEXT[job.stage] || STAGE_TEXT.queued;
    markSteps(job.stage, job.status);
    const errorEl = $("vcError");
    if (job.status === "failed") {
      errorEl.hidden = false;
      errorEl.textContent = `失败原因：${job.error || "未知原因"}\n可以点下方“重新生成”，或调整机型后重试。`;
    } else {
      errorEl.hidden = true;
      errorEl.textContent = "";
    }
  }

  function renderPosterCell(url, label, version, previewUrl) {
    const full = versioned(url, version);
    const src = versioned(previewUrl || url, version);
    return `<div class="vc-poster-cell">
      <a class="vc-poster" href="${esc(full)}" target="_blank" rel="noopener" title="打开原图">
        <img src="${esc(src)}" loading="lazy" alt="${esc(label)}">
      </a>
      <div class="vc-poster-meta"><span>${esc(label)}</span><span>查看原图</span></div>
    </div>`;
  }

  function renderResult(job) {
    state.job = job;
    $("vcProgress").hidden = true;
    $("vcResult").hidden = false;
    $("vcResultBadge").textContent = "已完成 · 待人工审核";
    $("vcResultTitle").textContent = `${job.model_a} vs ${job.model_b}`;
    const result = job.result || {};
    $("vcResultMeta").textContent = `生成于 ${formatTime(job.created_at)} · ${result.width || 1080}×${result.height || 1920} · ${result.duration || "—"} 秒 · ${(result.size_bytes ? (result.size_bytes / 1024 / 1024).toFixed(1) + " MB" : "MP4")}`;
    const version = job.updated_at || job.created_at || String(Date.now());
    const posterList = job.artifacts || [];
    const video = $("vcVideo");
    // 切换任务时先清掉旧视频/旧封面，避免新片还没加载时显示上一单的画面
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("poster");
    video.load();
    video.src = versioned(job.video_url, version);
    video.poster = posterList[0] ? versioned(posterList[0].preview_url || posterList[0].url, version) : "";
    video.load();
    $("vcDownload").href = versioned(job.download_url, version);
    $("vcDownload").setAttribute("download", `视频创作_${job.model_a}_vs_${job.model_b}.mp4`);

    const labels = {"poster_1_cover": "01 封面对比", "poster_2_params": "02 参数对比", "poster_3_diff": "03 差异讲解", "poster_4_guide": "04 购机导购"};
    $("vcPosters").innerHTML = posterList.map((item) => renderPosterCell(item.url, labels[item.key] || item.key, version, item.preview_url)).join("");

    const facts = job.facts || {};
    const script = job.script || {};
    const rows = (facts.rows || []).filter((row) => !row.missing).slice(0, 8);
    const warnings = (job.warnings || []).filter(Boolean);
    const scriptSource = script.source === "llm"
      ? `DeepSeek ${script.compressed ? "（压缩改写）" : ""}生成，已通过事实数字与禁用词校验`
      : "参数模板兜底（LLM 稿件未通过校验）";
    $("vcAudit").innerHTML = `
      <h5>审核信息</h5>
      <p>讲解稿：${esc(scriptSource)}</p>
      <p>参数来源：${esc(facts.source?.type || "gallery_readonly_api")} · 快照 ${esc(formatTime(facts.generated_at))}</p>
      <p>字幕：${esc((job.timing?.subtitles || []).length)} 条 · 配音总时长 ${esc(job.timing?.total_duration || "—")} 秒 · 画幅 1080×1920</p>
      ${warnings.length ? `<ul>${warnings.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : `<p style="color:var(--vc-ok)">无校验警告。</p>`}
      <table>
        <thead><tr><th>参数</th><th>${esc(job.model_a)}</th><th>${esc(job.model_b)}</th></tr></thead>
        <tbody>${rows.map((row) => `<tr><td>${esc(row.label)}</td><td>${esc(row.a)}</td><td>${esc(row.b)}</td></tr>`).join("")}</tbody>
      </table>
      <p style="margin-top:8px">价格、手感、发热、续航实测等图库未提供的信息未纳入。</p>`;
    $("vcScriptBody").innerHTML = (script.scenes || []).map((scene, index) => {
      const stage = STAGES[index]?.[1] || `第 ${index + 1} 段`;
      return `<div class="vc-scene"><b>${esc(String(index + 1).padStart(2, "0"))}<br>${esc(stage)}</b><div><p>${esc(scene.narration)}</p></div></div>`;
    }).join("") || `<p class="vc-hint">暂无讲解稿</p>`;
    $("vcScriptBody").hidden = true;
    $("vcScriptToggle").setAttribute("aria-expanded", "false");
    $("vcScriptToggle").innerHTML = `讲解稿与字幕 <span>展开</span>`;
    state.busy = false;
    updateGenerate();
    $("vcResult").scrollIntoView({behavior: "smooth", block: "start"});
  }

  function renderFailed(job) {
    state.job = job;
    showProgress(job);
    state.busy = false;
    updateGenerate();
  }

  function renderJob(job) {
    state.job = job;
    if (job.status === "completed") renderResult(job);
    else if (job.status === "failed") renderFailed(job);
    else showProgress(job);
    if (job.status === "completed" || job.status === "failed") loadHistory();
  }

  async function pollJob(jobId) {
    clearTimeout(state.pollTimer);
    state.currentJobId = jobId;
    try {
      const job = await request(`/api/jobs/${jobId}`);
      renderJob(job);
      if (job.status === "running" || job.status === "queued") {
        state.pollTimer = window.setTimeout(() => pollJob(jobId), 2200);
      }
    } catch (error) {
      $("vcProgress").hidden = false;
      $("vcProgressMsg").textContent = `读取任务失败：${error.message}`;
      state.pollTimer = window.setTimeout(() => pollJob(jobId), 4000);
    }
  }

  async function loadJobDetail(jobId) {
    try {
      const job = await request(`/api/jobs/${jobId}`);
      renderJob(job);
      if (job.status === "running" || job.status === "queued") pollJob(jobId);
    } catch (error) {
      toast(error.message || "读取任务失败", false);
    }
  }

  async function generate() {
    const {a, b} = state.selected;
    if (!a || !b || a.model_id === b.model_id) return;
    state.busy = true;
    updateGenerate();
    $("vcResult").hidden = true;
    $("vcProgress").hidden = false;
    $("vcProgressTitle").textContent = "正在创建任务…";
    $("vcProgressPct").textContent = "0%";
    $("vcProgressBar").style.width = "0%";
    $("vcProgressMsg").textContent = "正在交给 n8n 工作流…";
    $("vcError").hidden = true;
    markSteps("queued", "running");
    try {
      const job = await request("/api/jobs", {
        method: "POST",
        body: JSON.stringify({model_a_id: a.model_id, model_b_id: b.model_id, template: "param-compare"}),
      });
      if (job.status === "failed") {
        renderFailed(job);
        toast("任务启动失败，请看失败原因", false);
        return;
      }
      toast("任务已创建，正在按 n8n 流程生成");
      pollJob(job.id);
    } catch (error) {
      state.busy = false;
      updateGenerate();
      $("vcError").hidden = false;
      $("vcError").textContent = `创建任务失败：${error.message}`;
      toast(error.message || "创建任务失败", false);
    }
  }

  async function regenerate() {
    if (!state.job?.id || state.busy) return;
    state.busy = true;
    updateGenerate();
    try {
      const job = await request(`/api/jobs/${state.job.id}/regenerate`, {method: "POST"});
      toast("已创建重新生成任务");
      $("vcResult").hidden = true;
      pollJob(job.id);
    } catch (error) {
      state.busy = false;
      updateGenerate();
      toast(error.message || "重新生成失败", false);
    }
  }

  function renderHistory(jobs) {
    const list = $("vcHistoryList");
    state.history = jobs;
    $("vcHistoryEmpty").hidden = jobs.length !== 0;
    list.innerHTML = jobs.map((job) => {
      const statusClass = job.status === "completed" ? "done" : (job.status === "failed" ? "err" : "run");
      const meta = `${job.model_a} vs ${job.model_b}`;
      const extra = job.status === "completed"
        ? `${job.duration || "—"} 秒 · ${formatTime(job.created_at)}`
        : (job.error ? job.error.slice(0, 38) : `${STAGE_TEXT[job.stage] || "处理中"} · ${job.progress || 0}%`);
      const cover = job.cover_url
        ? `<img src="${esc(versioned(job.cover_url, job.updated_at || job.created_at))}" loading="lazy" alt="">`
        : `<div style="height:100%;display:grid;place-items:center;color:#5a6576;font-size:11px">无预览</div>`;
      return `<button type="button" class="vc-job" data-vc-job="${esc(job.id)}">
        <span class="vc-job-cover">${cover}</span>
        <span class="vc-job-main">
          <b>${esc(meta)}</b>
          <small>${esc(extra)}</small>
          <span class="vc-job-status ${statusClass}"><i></i>${esc(statusText(job.status))}</span>
        </span>
      </button>`;
    }).join("");
    list.querySelectorAll("[data-vc-job]").forEach((button) => {
      button.addEventListener("click", () => loadJobDetail(button.dataset.vcJob));
    });
  }

  async function loadHistory() {
    try {
      const data = await request("/api/jobs?limit=12");
      renderHistory(data.items || []);
      const running = (data.items || []).find((job) => job.status === "running" || job.status === "queued");
      if (running && !state.currentJobId) pollJob(running.id);
    } catch (error) {
      $("vcHistoryEmpty").hidden = false;
      $("vcHistoryEmpty").textContent = `任务列表读取失败：${error.message}`;
    }
  }

  // 事件绑定
  root.querySelectorAll("[data-vc-clear]").forEach((button) => {
    button.addEventListener("click", () => clearSlot(button.dataset.vcClear));
  });

  ["a", "b"].forEach((slot) => {
    const input = $(slot === "a" ? "vcSearchA" : "vcSearchB");
    input.addEventListener("focus", () => {
      if (input.value.trim()) doSearch(slot, input.value);
    });
    input.addEventListener("input", () => {
      clearTimeout(state.searchTimers[slot]);
      state.searchTimers[slot] = window.setTimeout(() => doSearch(slot, input.value), 240);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") $(slot === "a" ? "vcResultsA" : "vcResultsB").hidden = true;
    });
  });

  root.querySelectorAll("[data-vc-quick]").forEach((button) => {
    button.addEventListener("click", () => {
      const target = state.selected.a ? "b" : "a";
      const input = $(target === "a" ? "vcSearchA" : "vcSearchB");
      input.value = button.dataset.vcQuick;
      input.focus();
      doSearch(target, input.value);
    });
  });

  root.querySelectorAll(".vc-results").forEach((box) => {
    box.addEventListener("click", (event) => {
      const button = event.target.closest("[data-vc-model]");
      if (!button) return;
      const slot = button.dataset.vcSlot;
      const model = button._vcModel;
      if (model) selectModel(slot, model);
    });
  });

  document.addEventListener("click", (event) => {
    if (!root.contains(event.target)) return;
    if (event.target.closest(".vc-search")) return;
    root.querySelectorAll(".vc-results").forEach((box) => { box.hidden = true; });
  });

  $("vcGenerate").addEventListener("click", generate);
  $("vcRegenerate").addEventListener("click", regenerate);
  $("vcRefresh").addEventListener("click", () => { checkHealth(); loadHistory(); });
  $("vcHistoryRefresh").addEventListener("click", loadHistory);
  $("vcScriptToggle").addEventListener("click", () => {
    const body = $("vcScriptBody");
    body.hidden = !body.hidden;
    $("vcScriptToggle").setAttribute("aria-expanded", String(!body.hidden));
    $("vcScriptToggle").innerHTML = `讲解稿与字幕 <span>${body.hidden ? "展开" : "收起"}</span>`;
  });

  // 初始状态
  updateGenerate();
  await checkHealth();
  await loadHistory();

  return {
    activate() {
      checkHealth();
      loadHistory();
    },
  };
}
