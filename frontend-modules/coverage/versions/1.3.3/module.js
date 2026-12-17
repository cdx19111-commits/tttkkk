let root;
let coverageCategory = 'phone';
let coverageScope = 'post2021';
let coverageView = 'combinations';
let coverageOffset = 0;
let coverageTotal = 0;
let coverageSequence = 0;
let summarySequence = 0;
let coverageSearchTimer;
let phonePoolsPromise = null;
let uploadTarget = null;
let uploadContext = null;
const summaries = {phone: null, tablet: null, laptop: null, earphone: null, watch: null};
const CATEGORY_META = {
  phone: {label: '手机'},
  tablet: {label: '平板'},
  laptop: {label: '笔记本'},
  earphone: {label: '耳机'},
  watch: {label: '手表'},
};
const $ = (id) => root.querySelector(`#${id}`);
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const fmtNum = (n) => Number(n ?? 0).toLocaleString('zh-CN');
const fmtPct = (value) => {
  const n = Number(value);
  return Number.isFinite(n) ? `${(n * 100).toFixed(1)}%` : '—';
};

function summaryParams(category, scope = coverageScope) {
  return new URLSearchParams({
    category, scope: category === 'phone' ? scope : 'all', limit: '1', view: 'combinations',
  });
}

async function fetchSummary(category, scope = coverageScope) {
  const response = await fetch('/api/v1/coverage-monitor?' + summaryParams(category, scope).toString());
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function updatePageCopy() {
  const meta = CATEGORY_META[coverageCategory];
  $('coverageListTitle').textContent = `${meta.label}待补齐清单`;
  $('coverageListHint').textContent = '支持搜索品牌、型号、颜色或 Gaia ID；只显示未覆盖的型号 × 颜色。';
  $('coverageTitle').textContent = '型号 × 颜色覆盖监控';
  $('coverageSubtitle').textContent = coverageCategory === 'phone'
    ? '手机按 2021 年及以后 / 盖亚全量统计；只统计 A 级白底图。'
    : `${meta.label}按 Gaia 型号池统计；只统计 A 级白底图。`;
}

function renderScope() {
  const visible = coverageCategory === 'phone';
  $('coverageScopeSwitch').hidden = !visible;
  root.querySelectorAll('[data-coverage-scope]').forEach((button) => {
    const active = button.dataset.coverageScope === coverageScope;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  root.querySelectorAll('[data-coverage-view]').forEach((button) => {
    const active = button.dataset.coverageView === coverageView;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
}

function renderCategories() {
  const grid = $('coverageCategories');
  if (!grid) return;
  grid.innerHTML = ['phone', 'tablet', 'laptop', 'earphone', 'watch'].map((category) => {
    const meta = CATEGORY_META[category];
    const data = summaries[category];
    const summary = data?.summary;
    const rate = summary?.combination_coverage_rate;
    const total = Number(summary?.combinations_total ?? 0);
    const covered = Number(summary?.combinations_covered ?? 0);
    const gap = Number(summary?.combinations_missing ?? 0);
    const quality = summary?.quality_mix || {};
    const width = Number.isFinite(Number(rate)) ? Math.max(0, Math.min(100, Number(rate) * 100)) : 0;
    let note;
    if (!summary) {
      note = '统计加载失败，点击可重试';
    } else if (category === 'phone') {
      note = `只统计 A 级白底图 · ${coverageScope === 'post2021' ? '2021 年及以后' : '盖亚全量'}`;
    } else if (category === 'tablet') {
      note = `A 级图 ${fmtNum(quality.A || 0)} 张`;
    } else {
      note = `A 级图 ${fmtNum(quality.A || 0)} 张`;
    }
    const active = category === coverageCategory;
    const coveredLine = summary
      ? `<span class="coverage-covered-main"><span class="coverage-covered-label">已覆盖</span><b>${fmtNum(covered)}</b><span class="coverage-covered-unit">/ ${fmtNum(total)} 个组合</span></span><em>覆盖率 ${fmtPct(rate)}</em>`
      : '—';
    return `<button type="button" class="coverage-category-card${active ? ' active' : ''}" data-category="${category}" aria-pressed="${active}">
      <span class="coverage-category-top"><span class="coverage-category-name">${meta.label}</span><span class="coverage-category-rate">${fmtPct(rate)}</span></span>
      <span class="coverage-category-gap">${summary ? `${fmtNum(gap)} 个型号×颜色缺口` : '缺口统计不可用'}</span>
      <span class="coverage-category-bar" aria-hidden="true"><i style="width:${width}%"></i></span>
      <span class="coverage-category-covered">${coveredLine}</span>
      <span class="coverage-category-note">${esc(note)}</span>
    </button>`;
  }).join('');
}

async function loadSummaries() {
  const sequence = ++summarySequence;
  const results = await Promise.all(['phone', 'tablet', 'laptop', 'earphone', 'watch'].map(async (category) => {
    try {
      return [category, await fetchSummary(category)];
    } catch (error) {
      return [category, null];
    }
  }));
  if (sequence !== summarySequence) return;
  results.forEach(([category, data]) => { summaries[category] = data; });
  renderCategories();
}

function renderSnapshot(data) {
  const summary = data.summary || {};
  const parts = [`型号池快照：${data.gaia_snapshot_at || '未知'}`, '图库数据实时读取'];
  if (coverageCategory === 'phone' && summary.launch_year_unknown_all) {
    parts.push(`${fmtNum(summary.launch_year_unknown_all)} 个型号上市年份未知`);
  } else if (coverageCategory !== 'phone') {
    parts.push('只统计 A 级白底图');
  }
  $('coverageSnapshot').textContent = parts.join(' · ');
}

function renderTable(data) {
  const isPhone = coverageCategory === 'phone';
  const modelView = coverageView === 'models';
  const headers = modelView
    ? (isPhone
      ? ['Gaia ID', '品牌', '型号', '上市年', 'A 级图数', '型号状态', '缺少颜色']
      : ['Gaia ID', '品牌', '型号', 'A 级图数', '型号状态', '缺少颜色'])
    : (isPhone
      ? ['Gaia ID', '品牌', '型号', '上市年', '缺失颜色', '现有 A 级图数', '缺口类型', '操作']
      : ['Gaia ID', '品牌', '型号', '缺失颜色', '现有 A 级图数', '缺口类型', '操作']);
  $('coverageHead').innerHTML = `<tr>${headers.map((x) => `<th>${x}</th>`).join('')}</tr>`;
  $('coverageRows').innerHTML = (data.items || []).map((item) => {
    if (modelView) {
      const launch = isPhone ? `<td>${esc(item.launch_year || '未知')}</td>` : '';
      return `<tr><td>${esc(item.model_id || '—')}</td><td>${esc(item.brand || '—')}</td><td>${esc(item.model || '—')}</td>${launch}<td>${fmtNum(item.image_count)}</td><td>${esc(item.model_status || '—')}</td><td>${esc((item.missing_colors || []).join('、') || '—')}</td></tr>`;
    }
    const launch = isPhone ? `<td>${esc(item.launch_year || '未知')}</td>` : '';
    const action = isPhone && item.color
      ? `<button type="button" class="coverage-upload-trigger" data-model-id="${esc(item.model_id)}" data-brand="${esc(item.brand)}" data-model="${esc(item.model)}" data-color="${esc(item.color)}">上传图片</button>`
      : '—';
    return `<tr><td>${esc(item.model_id || '—')}</td><td>${esc(item.brand || '—')}</td><td>${esc(item.model || '—')}</td>${launch}<td>${esc(item.color || '—')}</td><td>${fmtNum(item.image_count)}</td><td>${esc(item.gap_type || '—')}</td><td>${action}</td></tr>`;
  }).join('');
}

function renderBasis(data) {
  const summary = data.summary || {};
  const modelCount = fmtNum(summary.models_total);
  const comboCount = fmtNum(summary.combinations_total);
  if (coverageCategory === 'phone') {
    $('coverageBasisNote').textContent = `手机：型号池 ${modelCount} 个型号 / ${comboCount} 个组合；只统计 A 级白底图，重复图不重复计数。`;
    $('coverageFootnote').textContent = '覆盖只认精确 Gaia 型号 ID 与标准颜色；只统计 A 级白底图；B/X、软隐藏、目录候选、用途不明不计入；上市年份未知的型号不计入 2021 年及以后范围。';
  } else if (coverageCategory === 'tablet') {
    $('coverageBasisNote').textContent = `平板：型号池 ${modelCount} 个型号 / ${comboCount} 个组合；有双维=是行时只用双维颜色，否则用全部颜色；只统计 A 级白底图。`;
    $('coverageFootnote').textContent = '覆盖只认精确 Gaia 型号 ID 与标准颜色；只统计 A 级白底图；软隐藏、目录候选、用途不明不计入。';
  } else if (coverageCategory === 'earphone') {
    $('coverageBasisNote').textContent = `耳机：型号池 ${modelCount} 个型号 / ${comboCount} 个组合；按颜色全部统计（是否双维成色全部为否）；只统计 A 级白底图。`;
    $('coverageFootnote').textContent = '覆盖只认精确 Gaia 型号 ID 与标准颜色；只统计 A 级白底图；软隐藏、目录候选、用途不明不计入。';
  } else if (coverageCategory === 'watch') {
    $('coverageBasisNote').textContent = `手表：型号池 ${modelCount} 个型号 / ${comboCount} 个组合；有双维=是行时只用是色，否则用全部颜色；保留旧池已覆盖的型号×颜色；只统计 A 级白底图。`;
    $('coverageFootnote').textContent = '覆盖只认精确 Gaia 型号 ID 与标准颜色；只统计 A 级白底图；软隐藏、目录候选、用途不明不计入。';
  } else {
    $('coverageBasisNote').textContent = `笔记本：型号池 ${modelCount} 个型号 / ${comboCount} 个组合；按全部颜色统计（双维仅 16 个 Apple 型号，严格双维 52 组合另表）；只统计 A 级白底图。`;
    $('coverageFootnote').textContent = '覆盖只认精确 Gaia 型号 ID 与标准颜色；只统计 A 级白底图；软隐藏、目录候选、用途不明不计入。';
  }
}

async function ensurePhonePools() {
  if (!phonePoolsPromise) {
    phonePoolsPromise = fetch('/api/v1/asset-pools')
      .then((response) => (response.ok ? response.json() : null))
      .then((pools) => {
        if (!pools) return '';
        const labels = {
          white_assets: ['白底图片总数', '明确标记为白底用途的手机图片，包含不同质量等级'],
          white_A_visible: ['可用 A 级白底图', '已关联标准型号和颜色、可用于覆盖统计'],
          feishu_source: ['飞书来源', '按来源统计，可与白底图片池重叠'],
          douyin_marked_in_phone_base: ['手机底表中被隔离的主图标记', '不参与白底覆盖'],
          purpose_quarantine: ['用途待确认', '不能确定为白底或抖音用途的记录'],
          douyin_main_separate: ['抖音主图（独立图库）', '独立存放和统计，不参与白底图库覆盖'],
        };
        // 2026-12-07：B 级（review_queue）/ X 级（soft_hidden）已停用，不再展示
        const HIDDEN_POOLS = new Set(['review_queue', 'soft_hidden']);
        return pools.pools.filter((pool) => !HIDDEN_POOLS.has(pool.id)).map((pool) => {
          const [label, description] = labels[pool.id] || [pool.id, pool.description || ''];
          return `<div class="pool-chip"><b>${esc(label)} <span>${fmtNum(pool.asset_count)} 张</span></b><small>${esc(description)}</small></div>`;
        }).join('');
      })
      .catch(() => '');
  }
  return phonePoolsPromise;
}

async function renderPools(data) {
  $('coveragePoolDetails').hidden = false;
  renderBasis(data);
  if (coverageCategory === 'phone') {
    $('coveragePools').innerHTML = await ensurePhonePools();
    return;
  }
  const quality = data.summary?.quality_mix || {};
  $('coveragePools').innerHTML = `
    <div class="pool-chip"><b>A 级图 <span>${fmtNum(quality.A || 0)} 张</span></b><small>计入覆盖率</small></div>
    <div class="pool-chip"><b>型号池 <span>${fmtNum(data.summary?.models_total)} 个型号</span></b><small>${esc(data.gaia_snapshot_at || '快照时间未知')}</small></div>`;
}

async function loadList(reset = true, clear = false) {
  const sequence = ++coverageSequence;
  if (reset) coverageOffset = 0;
  $('coveragePageInfo').textContent = '正在加载…';
  $('coverageError').hidden = true;
  if (clear) {
    $('coverageHead').innerHTML = '';
    $('coverageRows').innerHTML = '<tr><td colspan="8" class="coverage-loading">正在加载…</td></tr>';
    $('coverageEmpty').hidden = true;
  }
  const q = ($('coverageSearch')?.value || '').trim();
  const params = new URLSearchParams({
    category: coverageCategory,
    scope: coverageCategory === 'phone' ? coverageScope : 'all',
    view: coverageView,
    offset: String(coverageOffset),
    limit: '100',
  });
  if (q) params.set('q', q);
  try {
    const response = await fetch('/api/v1/coverage-monitor?' + params.toString());
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (sequence !== coverageSequence) return;
    coverageTotal = Number(data.items_total || 0);
    summaries[coverageCategory] = data;
    renderCategories();
    renderScope();
    renderSnapshot(data);
    renderTable(data);
    renderPools(data);
    $('coverageError').hidden = true;
    $('coverageEmpty').hidden = (data.items || []).length !== 0;
    const modelView = coverageView === 'models';
    const unit = modelView ? '个型号' : '条';
    const pages = Math.max(1, Math.ceil(coverageTotal / 100));
    $('coveragePageInfo').textContent = `共 ${fmtNum(coverageTotal)} ${unit} · 第 ${coverageTotal ? Math.floor(coverageOffset / 100) + 1 : 1} / ${pages} 页`;
    $('coveragePrev').disabled = coverageOffset <= 0;
    $('coverageNext').disabled = coverageOffset + 100 >= coverageTotal;
  } catch (error) {
    if (sequence !== coverageSequence) return;
    $('coverageRows').innerHTML = '';
    $('coverageError').textContent = '覆盖数据加载失败：请确认 Gaia 型号池可用，或检查图库数据库配置。';
    $('coverageError').hidden = false;
    $('coverageEmpty').hidden = true;
  }
}

async function openUploadDialog(button) {
  uploadTarget = {
    model_id: button.dataset.modelId,
    brand: button.dataset.brand,
    model: button.dataset.model,
    color: button.dataset.color,
  };
  uploadContext = null;
  $('coverageUploadFile').value = '';
  $('coverageUploadFile').disabled = false;
  $('coverageUploadPreview').hidden = true;
  $('coverageUploadStatus').textContent = '';
  $('coverageUploadSubmit').disabled = true;
  $('coverageUploadContext').textContent = '正在读取 Gaia 型号、颜色和参数…';
  $('coverageUploadDialog').showModal();
  try {
    const params = new URLSearchParams({model_id: uploadTarget.model_id, color: uploadTarget.color});
    const response = await fetch('/api/v1/coverage-upload-context?' + params.toString());
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    uploadContext = data;
    const paramRows = (data.model_params || []).map((x) => `<li>${esc(x.name)}：${esc(x.value)}</li>`).join('');
    $('coverageUploadContext').innerHTML = `<p><b>${esc(data.brand)} ${esc(data.model)}</b> · Gaia ID ${esc(data.model_id)} · ${esc(data.launch_year || '上市年未知')} · ${esc(data.color)}</p><p>型号参数（${(data.model_params || []).length} 项）</p>${paramRows ? `<ul>${paramRows}</ul>` : '<p class="coverage-upload-warning">当前没有可用型号参数，暂不能提交。</p>'}<p class="coverage-upload-warning">上传后进入业务决策台待审核；确认型号、颜色和白底质量后才会计入覆盖。</p>`;
    $('coverageUploadSubmit').disabled = !data.can_upload;
  } catch (error) {
    $('coverageUploadContext').textContent = `无法确认缺口数据：${error.message}`;
    $('coverageUploadStatus').textContent = '未接收图片。请刷新页面或稍后重试。';
  }
}

function resetUploadDialog() {
  if ($('coverageUploadDialog').open) $('coverageUploadDialog').close();
  uploadTarget = null;
  uploadContext = null;
}

export function mount(rootElement) {
  root = rootElement;
  root.addEventListener('click', (event) => {
    const button = event.target.closest('.coverage-upload-trigger');
    if (button) openUploadDialog(button);
  });
  $('coverageCategories').addEventListener('click', (event) => {
    const card = event.target.closest('[data-category]');
    if (!card || card.dataset.category === coverageCategory) return;
    coverageCategory = card.dataset.category;
    coverageOffset = 0;
    $('coverageSearch').value = '';
    updatePageCopy();
    renderScope();
    renderCategories();
    loadList(true, true);
  });
  root.querySelectorAll('[data-coverage-scope]').forEach((button) => button.addEventListener('click', async () => {
    if (coverageCategory !== 'phone' || coverageScope === button.dataset.coverageScope) return;
    coverageScope = button.dataset.coverageScope;
    renderScope();
    try {
      summaries.phone = await fetchSummary('phone');
      renderCategories();
    } catch (error) {
      summaries.phone = null;
      renderCategories();
    }
    if (coverageCategory === 'phone') loadList(true, true);
  }));
  root.querySelectorAll('[data-coverage-view]').forEach((button) => button.addEventListener('click', () => {
    if (coverageView === button.dataset.coverageView) return;
    coverageView = button.dataset.coverageView;
    renderScope();
    loadList(true, true);
  }));
  $('coverageSearch').addEventListener('input', () => {
    clearTimeout(coverageSearchTimer);
    coverageSearchTimer = setTimeout(() => loadList(true), 220);
  });
  $('coveragePrev').addEventListener('click', () => {
    coverageOffset = Math.max(0, coverageOffset - 100);
    loadList(false);
  });
  $('coverageNext').addEventListener('click', () => {
    if (coverageOffset + 100 < coverageTotal) coverageOffset += 100;
    loadList(false);
  });
  $('coverageUploadCancel').addEventListener('click', resetUploadDialog);
  $('coverageUploadFile').addEventListener('change', () => {
    const file = $('coverageUploadFile').files?.[0];
    const preview = $('coverageUploadPreview');
    if (!file) {
      preview.hidden = true;
      $('coverageUploadSubmit').disabled = !uploadContext?.can_upload;
      return;
    }
    const allowed = ['image/jpeg', 'image/png', 'image/webp'].includes(file.type);
    const validSize = file.size > 0 && file.size <= 20 * 1024 * 1024;
    $('coverageUploadStatus').textContent = !allowed ? '格式不支持，请选择 JPEG、PNG 或 WebP。' : !validSize ? '文件为空或超过 20 MB。' : '';
    if (allowed && validSize) {
      preview.src = URL.createObjectURL(file);
      preview.hidden = false;
    } else {
      preview.hidden = true;
    }
    $('coverageUploadSubmit').disabled = !(allowed && validSize && uploadContext?.can_upload);
  });
  $('coverageUploadSubmit').addEventListener('click', async () => {
    const file = $('coverageUploadFile').files?.[0];
    if (!file || !uploadTarget || !uploadContext?.can_upload) return;
    const button = $('coverageUploadSubmit');
    button.disabled = true;
    $('coverageUploadStatus').textContent = '正在上传并校验图片…';
    try {
      const params = new URLSearchParams({model_id: uploadTarget.model_id, color: uploadTarget.color, filename: file.name});
      const response = await fetch('/api/v1/business-review/uploads?' + params.toString(), {
        method: 'POST', headers: {'Content-Type': file.type}, body: file,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
      $('coverageUploadStatus').textContent = `${data.message}（审核单 ${data.item_id}）`;
      $('coverageUploadFile').disabled = true;
      await loadSummaries();
      await loadList(true, true);
    } catch (error) {
      $('coverageUploadStatus').textContent = `上传失败：${error.message}`;
      button.disabled = false;
    }
  });
  return {
    activate: () => {
      updatePageCopy();
      renderScope();
      loadSummaries().then(() => loadList(true, true));
    },
  };
}
