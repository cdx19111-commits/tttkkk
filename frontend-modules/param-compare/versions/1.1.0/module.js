/* 型号参数对比（param-compare@1.1.0）
 * 数据：/static/model_params.json（盖亚手机型号参数，只读）
 * 交互：按品牌浏览选 2–6 个型号 → 参数面板随型号更新、默认勾差异项 → 出图预览 + 下载
 */

const MAX_MODELS = 6;
const DATA_URL = '/static/model_params.json';
const CN_FONT = '"PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif';
const INK = '#16202e';
const INK_2 = '#5a6576';
const INK_3 = '#8a95a6';
const LINE_SOFT = '#eef1f6';
const HEAD_BG = '#eef4ff';
const DIFF_BG = '#fff8e8';
const DIFF_INK = '#8a4b06';

let root = null;
let fetchImpl = (url, opts) => window.fetch(url, opts);
let DATA = null;
let dataPromise = null;
let previewUrl = '';
let previewName = '';

const state = {
  selected: [],
  brand: '',
  modelQuery: '',
  params: new Set(),
  paramQuery: '',
  manualParams: false,
};

const $ = (id) => root.querySelector('#' + id);
const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

function brandLabel(model) {
  const brand = String(model.brand || '').trim();
  const name = String(model.name || '').trim();
  if (!brand) return '';
  const base = brand.replace(/[（(].*$/, '').trim();
  if (base && name.toLowerCase().includes(base.toLowerCase())) return '';
  return brand;
}

function note(message) {
  const el = $('pcNote');
  if (el) el.textContent = message || '';
}

function selectedModels() {
  if (!DATA) return [];
  return state.selected.map((id) => DATA.byId[id]).filter(Boolean);
}

/* ---------- 数据 ---------- */

function loadData() {
  if (dataPromise) return dataPromise;
  dataPromise = fetchImpl(DATA_URL)
    .then((response) => {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then((payload) => {
      const models = payload && payload.models;
      if (!models || typeof models !== 'object') throw new Error('参数数据格式异常');
      const list = [];
      const byId = Object.create(null);
      const brandCount = new Map();
      for (const [id, raw] of Object.entries(models)) {
        if (!raw || typeof raw !== 'object') continue;
        const params = Array.isArray(raw.params)
          ? raw.params.filter((pair) => Array.isArray(pair) && pair.length >= 2
              && pair[0] !== '' && pair[0] != null && pair[1] !== '' && pair[1] != null)
              .map((pair) => [String(pair[0]), String(pair[1]).trim()])
          : [];
        const item = {
          id,
          name: String(raw.model_name || id),
          brand: String(raw.brand_name || ''),
          params,
        };
        byId[id] = item;
        list.push(item);
        const brand = item.brand || '未知品牌';
        brandCount.set(brand, (brandCount.get(brand) || 0) + 1);
      }
      const brands = [...brandCount.entries()]
        .map(([name, count]) => ({ name, count }))
        .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      // 型号列表按品牌热门度排，默认「全部」先看到 vivo/小米/华为这些常用品牌
      const rank = new Map(brands.map((brand, index) => [brand.name, index]));
      list.sort((a, b) => (rank.get(a.brand || '未知品牌') - rank.get(b.brand || '未知品牌'))
        || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      DATA = { list, byId, brands, generatedAt: payload.generated_at || '' };
      return DATA;
    })
    .catch((error) => {
      dataPromise = null;
      throw error;
    });
  return dataPromise;
}

/* ---------- 选型号 ---------- */

function renderBrands() {
  const host = $('pcBrands');
  if (!DATA) { host.innerHTML = ''; return; }
  const chip = (value, label, count) => (
    `<button type="button" class="pc-brand${state.brand === value ? ' active' : ''}"`
    + ` data-pc-brand="${esc(value)}" aria-pressed="${state.brand === value}">`
    + `${esc(label)}<span>${count}</span></button>`
  );
  host.innerHTML = chip('', '全部', DATA.list.length)
    + DATA.brands.map((brand) => chip(brand.name, brand.name, brand.count)).join('');
}

function renderModels() {
  const host = $('pcModels');
  const countEl = $('pcModelCount');
  if (!DATA) {
    host.innerHTML = '<p class="pc-empty">正在加载型号参数库…</p>';
    countEl.textContent = '';
    return;
  }
  const query = state.modelQuery.trim().toLowerCase();
  let list = DATA.list;
  if (state.brand) list = list.filter((model) => model.brand === state.brand);
  if (query) {
    list = list.filter((model) => (model.brand + ' ' + model.name).toLowerCase().includes(query));
  }
  const limit = (state.brand || query) ? 240 : 120;
  const shown = list.slice(0, limit);
  if (!shown.length) {
    host.innerHTML = '<p class="pc-empty">这个范围内没有匹配的型号。</p>';
    countEl.textContent = `共 ${list.length} 个型号`;
    return;
  }
  host.innerHTML = shown.map((model) => {
    const on = state.selected.includes(model.id);
    return `<button type="button" class="pc-model${on ? ' active' : ''}"`
      + ` data-pc-toggle="${esc(model.id)}" aria-pressed="${on}">`
      + '<span class="pc-model-box" aria-hidden="true"></span>'
      + `<span class="pc-model-name">${esc(model.name)}</span>`
      + `<span class="pc-model-meta">${model.params.length} 项</span></button>`;
  }).join('');
  countEl.textContent = `共 ${list.length} 个型号`
    + (list.length > shown.length ? `，显示前 ${shown.length} 个` : '');
}

function renderChips() {
  const models = selectedModels();
  $('pcChips').innerHTML = models.map((model) => {
    const brand = brandLabel(model);
    const brandHtml = brand ? `<b>${esc(brand)}</b>` : '';
    return `<span class="pc-chip">${brandHtml}${esc(model.name)}`
      + `<button type="button" data-pc-remove="${esc(model.id)}" aria-label="移除 ${esc(model.name)}">×</button></span>`;
  }).join('');
  $('pcPickerHint').textContent = `${models.length}/${MAX_MODELS} 个型号`
    + (models.length < 2 ? '，建议 2 个以上' : '');
}

function toggleModel(id) {
  if (!DATA || !DATA.byId[id]) return;
  if (state.selected.includes(id)) {
    state.selected = state.selected.filter((item) => item !== id);
  } else {
    if (state.selected.length >= MAX_MODELS) {
      note(`最多对比 ${MAX_MODELS} 个型号`);
      return;
    }
    state.selected.push(id);
    note('');
  }
  syncParams();
  renderAll();
}

function removeModel(id) {
  state.selected = state.selected.filter((item) => item !== id);
  syncParams();
  renderAll();
}

/* ---------- 选参数 ---------- */

function paramRows(models) {
  const index = models.map((model) => {
    const map = new Map();
    for (const [name, value] of model.params) if (!map.has(name)) map.set(name, value);
    return map;
  });
  const names = [];
  const seen = new Set();
  for (const model of models) {
    for (const [name] of model.params) {
      if (!seen.has(name)) { seen.add(name); names.push(name); }
    }
  }
  return names.map((name) => {
    const values = index.map((map) => (map.has(name) ? map.get(name) : ''));
    const distinct = new Set(values);
    const count = values.filter((value) => value !== '').length;
    return { name, values, diff: distinct.size > 1, count };
  });
}

function syncParams() {
  const models = selectedModels();
  const rows = models.length ? paramRows(models) : [];
  const available = new Set(rows.map((row) => row.name));
  if (!state.manualParams) {
    const auto = models.length >= 2 ? rows.filter((row) => row.diff) : rows;
    state.params = new Set(auto.map((row) => row.name));
    return;
  }
  state.params = new Set([...state.params].filter((name) => available.has(name)));
}

function setParamSelection(names) {
  state.params = new Set(names);
  state.manualParams = true;
  renderAll();
}

function renderParams() {
  const models = selectedModels();
  const rows = models.length ? paramRows(models) : [];
  const button = $('pcParamBtn');
  const hint = $('pcParamHint');
  button.disabled = models.length === 0;
  if (!models.length) {
    button.textContent = '先选型号';
    button.setAttribute('aria-expanded', 'false');
    $('pcParamPop').hidden = true;
    hint.textContent = '选完型号后这里会自动勾选差异项';
    $('pcCount').textContent = '';
    return;
  }
  button.textContent = `已选 ${state.params.size} 项参数 ${$('pcParamPop').hidden ? '▾' : '▴'}`;
  const diffCount = rows.filter((row) => row.diff).length;
  hint.textContent = models.length >= 2
    ? `共 ${rows.length} 项可选 · 有差异 ${diffCount} 项`
    : `只有 1 个型号，共 ${rows.length} 项参数`;
  const visible = rows.filter((row) => state.params.has(row.name)).length;
  $('pcCount').textContent = `显示 ${visible} / ${rows.length} 项 · ${models.length} 款型号`;
}

function renderParamList() {
  const host = $('pcParamList');
  const models = selectedModels();
  if (!models.length) { host.innerHTML = ''; return; }
  const query = state.paramQuery.trim().toLowerCase();
  const rows = paramRows(models).filter((row) => !query || row.name.toLowerCase().includes(query));
  if (!rows.length) {
    host.innerHTML = '<p class="pc-empty">没有匹配的参数。</p>';
    return;
  }
  host.innerHTML = rows.map((row) => {
    const checked = state.params.has(row.name);
    const tags = (row.diff ? '<em class="pc-tag pc-tag-diff">差异</em>' : '<em class="pc-tag">相同</em>')
      + (row.count < models.length ? `<em class="pc-tag">${row.count}/${models.length} 款有</em>` : '');
    return `<label class="pc-param-row${checked ? ' active' : ''}">`
      + `<input type="checkbox" data-pc-param="${esc(row.name)}"${checked ? ' checked' : ''}>`
      + `<span class="pc-param-name">${esc(row.name)}</span>`
      + `<span class="pc-param-tags">${tags}</span></label>`;
  }).join('');
}

/* ---------- 表格 ---------- */

function renderTable() {
  const models = selectedModels();
  const table = $('pcTable');
  const empty = $('pcEmpty');
  if (!DATA) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '正在加载参数库…';
    $('pcPreview').disabled = true;
    return;
  }
  if (!models.length) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '先在上面选型号（建议 2 个以上）。';
    $('pcPreview').disabled = true;
    return;
  }
  const allRows = paramRows(models);
  const rows = allRows.filter((row) => state.params.has(row.name));
  if (!rows.length) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '还没勾选参数，点上面的「已选参数」挑几项。';
    $('pcPreview').disabled = true;
    return;
  }
  const mixDiff = rows.some((row) => !row.diff);
  $('pcPreview').disabled = models.length < 2;

  $('pcTableHead').innerHTML = '<tr><th class="pc-param-col" scope="col">参数</th>'
    + models.map((model) => {
      const brand = brandLabel(model);
      const brandHtml = brand ? `<span class="pc-th-brand">${esc(brand)}</span>` : '';
      return `<th scope="col">${brandHtml}<span class="pc-th-model">${esc(model.name)}</span></th>`;
    }).join('') + '</tr>';

  $('pcTableBody').innerHTML = rows.map((row) => {
    const cells = row.values.map((value) => (value
      ? `<td>${esc(value)}</td>`
      : '<td><span class="pc-miss">—</span></td>')).join('');
    const cls = row.diff && mixDiff ? ' class="pc-diff"' : '';
    return `<tr${cls}><th scope="row">${esc(row.name)}</th>${cells}</tr>`;
  }).join('');

  table.hidden = false;
  empty.hidden = true;
}

function renderAll() {
  renderBrands();
  renderModels();
  renderChips();
  renderParams();
  if (!$('pcParamPop').hidden) renderParamList();
  renderTable();
}

/* ---------- 出图 ---------- */

function wrapLines(ctx, text, maxWidth, maxLines) {
  const words = String(text ?? '').split(/(\s+)/).filter((part) => part !== '');
  const lines = [];
  let line = '';
  for (const word of words) {
    if (ctx.measureText(line + word).width <= maxWidth) { line += word; continue; }
    if (line.trim() !== '') { lines.push(line); line = ''; }
    let rest = word.trimStart();
    while (rest && ctx.measureText(rest).width > maxWidth) {
      let cut = rest.length - 1;
      while (cut > 0 && ctx.measureText(rest.slice(0, cut)).width > maxWidth) cut -= 1;
      lines.push(rest.slice(0, Math.max(1, cut)));
      rest = rest.slice(Math.max(1, cut));
    }
    line = rest;
  }
  if (line) lines.push(line);
  if (!lines.length) return [''];
  if (lines.length <= maxLines) return lines;
  const kept = lines.slice(0, maxLines);
  let last = kept[maxLines - 1];
  while (last && ctx.measureText(last + '…').width > maxWidth) last = last.slice(0, -1);
  kept[maxLines - 1] = last + '…';
  return kept;
}

function drawImage(models, rows) {
  const PAD = 44;
  const PARAM_W = 220;
  let COL_W = 224;
  let W = PAD * 2 + PARAM_W + models.length * COL_W;
  if (W < 1120) {
    COL_W = Math.max(224, (1120 - PAD * 2 - PARAM_W) / models.length);
    W = PAD * 2 + PARAM_W + models.length * COL_W;
  }
  W = Math.round(W);

  const measure = document.createElement('canvas').getContext('2d');
  const layout = rows.map((row) => {
    measure.font = `14px ${CN_FONT}`;
    const cells = row.values.map((value) => (value
      ? wrapLines(measure, value, COL_W - 30, 3)
      : ['—']));
    measure.font = `500 14px ${CN_FONT}`;
    const nameLines = wrapLines(measure, row.name, PARAM_W - 30, 2);
    const lines = Math.max(nameLines.length, ...cells.map((cell) => cell.length));
    return { row, cells, nameLines, height: 18 + lines * 20 + 18 };
  });

  const TITLE_H = 150;
  const HEAD_H = 96;
  const FOOT_H = 48;
  const bodyH = layout.reduce((sum, item) => sum + item.height, 0);
  const H = TITLE_H + HEAD_H + bodyH + FOOT_H;

  // 控制画布内存：设备像素上限约 2400 万（约 96 MB），高分辨率优先。
  const pixels = W * H;
  const scale = Math.min(2, Math.max(1, Math.sqrt(24e6 / Math.max(1, pixels))),
    32767 / W, 32767 / H);

  const canvas = document.createElement('canvas');
  canvas.width = Math.round(W * scale);
  canvas.height = Math.round(H * scale);
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, W, H);
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';

  const now = new Date();
  ctx.fillStyle = INK_3;
  ctx.font = `12px ${CN_FONT}`;
  ctx.fillText('爱回收 · 图库管理平台', PAD, 44);
  ctx.fillStyle = INK;
  ctx.font = `700 30px ${CN_FONT}`;
  ctx.fillText('型号参数对比', PAD, 82);
  ctx.fillStyle = INK_2;
  ctx.font = `13px ${CN_FONT}`;
  const allDiff = !rows.some((row) => !row.diff);
  ctx.fillText(`${models.length} 款型号 · ${rows.length} 项参数 · ${allDiff ? '仅显示差异项' : '差异项高亮'}`,
    PAD, 114);

  ctx.textAlign = 'right';
  ctx.fillStyle = INK_3;
  ctx.font = `12px ${CN_FONT}`;
  ctx.fillText('数据来源：盖亚型号参数库', W - PAD, 44);
  ctx.fillText(`生成时间 ${now.toLocaleString('zh-CN', { hour12: false })}`, W - PAD, 64);
  ctx.textAlign = 'left';

  const tableTop = TITLE_H;
  ctx.fillStyle = HEAD_BG;
  ctx.fillRect(PAD, tableTop, W - PAD * 2, HEAD_H);
  ctx.fillStyle = INK;
  ctx.font = `600 13px ${CN_FONT}`;
  ctx.fillText('参数', PAD + 16, tableTop + HEAD_H / 2);

  models.forEach((model, index) => {
    const x = PAD + PARAM_W + index * COL_W;
    const brand = brandLabel(model);
    ctx.fillStyle = INK_3;
    ctx.font = `12px ${CN_FONT}`;
    if (brand) ctx.fillText(brand, x + 15, tableTop + 30);
    ctx.fillStyle = INK;
    ctx.font = `700 16px ${CN_FONT}`;
    const lines = wrapLines(ctx, model.name, COL_W - 30, 2);
    const center = tableTop + (brand ? 58 : 50);
    lines.forEach((line, lineIndex) => {
      ctx.fillText(line, x + 15, center + lineIndex * 22);
    });
  });

  const mixDiff = rows.some((row) => !row.diff);
  let y = tableTop + HEAD_H;
  const bodyTop = y;
  layout.forEach((item, index) => {
    const { row, cells, nameLines, height } = item;
    const tint = row.diff && mixDiff;
    ctx.fillStyle = tint ? DIFF_BG : (index % 2 ? '#fafbfd' : '#ffffff');
    ctx.fillRect(PAD, y, W - PAD * 2, height);

    ctx.fillStyle = row.diff && mixDiff ? DIFF_INK : '#334155';
    ctx.font = `500 14px ${CN_FONT}`;
    nameLines.forEach((line, lineIndex) => {
      ctx.fillText(line, PAD + 16, y + height / 2 + (lineIndex - (nameLines.length - 1) / 2) * 20);
    });

    cells.forEach((lines, column) => {
      const x = PAD + PARAM_W + column * COL_W + 15;
      const missing = row.values[column] === '';
      ctx.font = `14px ${CN_FONT}`;
      ctx.fillStyle = missing ? '#a8b1c1' : INK;
      lines.forEach((line, lineIndex) => {
        ctx.fillText(line, x, y + height / 2 + (lineIndex - (lines.length - 1) / 2) * 20);
      });
    });

    ctx.strokeStyle = LINE_SOFT;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(PAD, y + height - 0.5);
    ctx.lineTo(W - PAD, y + height - 0.5);
    ctx.stroke();
    y += height;
  });

  ctx.strokeStyle = '#e6ebf3';
  ctx.lineWidth = 1;
  for (let index = 0; index <= models.length; index += 1) {
    const x = PAD + PARAM_W + index * COL_W;
    ctx.beginPath();
    ctx.moveTo(x + 0.5, tableTop);
    ctx.lineTo(x + 0.5, y);
    ctx.stroke();
  }
  ctx.strokeStyle = '#d9e1ee';
  ctx.strokeRect(PAD + 0.5, tableTop + 0.5, W - PAD * 2 - 1, bodyTop - tableTop + (y - bodyTop) - 1);

  ctx.fillStyle = INK_3;
  ctx.font = `12px ${CN_FONT}`;
  ctx.fillText(`共 ${rows.length} 项参数 · 参数缺失显示「—」`, PAD, H - 24);
  ctx.textAlign = 'right';
  ctx.fillText('爱回收 图库管理平台', W - PAD, H - 24);
  ctx.textAlign = 'left';

  return canvas;
}

async function openPreview() {
  const models = selectedModels();
  if (models.length < 2) return;
  const rows = paramRows(models).filter((row) => state.params.has(row.name));
  if (!rows.length) { note('当前没有勾选参数。'); return; }

  const button = $('pcPreview');
  const original = button.textContent;
  button.disabled = true;
  button.textContent = '生成中…';
  try {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    const canvas = drawImage(models, rows);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!blob) throw new Error('浏览器未能生成图片');
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(blob);
    const stamp = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    previewName = `型号参数对比_${stamp.getFullYear()}${pad(stamp.getMonth() + 1)}${pad(stamp.getDate())}`
      + `_${pad(stamp.getHours())}${pad(stamp.getMinutes())}.png`;
    $('pcModalBody').innerHTML = `<img src="${previewUrl}" alt="型号参数对比预览">`;
    $('pcModalMeta').textContent = `${models.length} 款型号 · ${rows.length} 项参数 · ${canvas.width}×${canvas.height}px`;
    const link = $('pcDownload');
    link.href = previewUrl;
    link.download = previewName;
    $('pcModal').hidden = false;
    $('pcModalBody').scrollTop = 0;
    note('');
  } catch (error) {
    note('生成失败：' + (error && error.message ? error.message : error));
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

function closePreview() {
  $('pcModal').hidden = true;
  $('pcModalBody').innerHTML = '';
}

/* ---------- 挂载 ---------- */

function toggleParamPop(open) {
  const pop = $('pcParamPop');
  const button = $('pcParamBtn');
  const next = open === undefined ? pop.hidden : open;
  if (next) {
    if (selectedModels().length === 0) return;
    pop.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    button.textContent = `已选 ${state.params.size} 项参数 ▴`;
    renderParamList();
  } else {
    pop.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    button.textContent = `已选 ${state.params.size} 项参数 ▾`;
  }
}

function bind() {
  $('pcModelSearch').addEventListener('input', () => {
    state.modelQuery = $('pcModelSearch').value;
    renderModels();
  });
  $('pcBrands').addEventListener('click', (event) => {
    const brand = event.target.closest('[data-pc-brand]');
    if (!brand) return;
    state.brand = brand.dataset.pcBrand;
    renderBrands();
    renderModels();
  });
  $('pcModels').addEventListener('click', (event) => {
    const model = event.target.closest('[data-pc-toggle]');
    if (model) toggleModel(model.dataset.pcToggle);
  });
  $('pcParamBtn').addEventListener('click', () => toggleParamPop());
  $('pcParamSearch').addEventListener('input', () => {
    state.paramQuery = $('pcParamSearch').value;
    renderParamList();
  });
  $('pcParamPop').addEventListener('click', (event) => {
    const action = event.target.closest('[data-pc-param-action]');
    if (!action) return;
    const models = selectedModels();
    const rows = models.length ? paramRows(models) : [];
    if (action.dataset.pcParamAction === 'all') setParamSelection(rows.map((row) => row.name));
    if (action.dataset.pcParamAction === 'diff') {
      setParamSelection(rows.filter((row) => row.diff).map((row) => row.name));
    }
    if (action.dataset.pcParamAction === 'none') setParamSelection([]);
  });
  $('pcParamList').addEventListener('change', (event) => {
    const box = event.target.closest('[data-pc-param]');
    if (!box) return;
    const name = box.dataset.pcParam;
    if (box.checked) state.params.add(name);
    else state.params.delete(name);
    state.manualParams = true;
    renderParams();
    renderTable();
    const row = box.closest('.pc-param-row');
    if (row) row.classList.toggle('active', box.checked);
  });
  $('pcPreview').addEventListener('click', openPreview);
  $('pcModalBody').addEventListener('click', (event) => {
    if (event.target.closest('img') && previewUrl) {
      window.open(previewUrl, '_blank', 'noopener');
    }
  });
  root.addEventListener('click', (event) => {
    const remove = event.target.closest('[data-pc-remove]');
    if (remove) { removeModel(remove.dataset.pcRemove); return; }
    if (event.target.closest('[data-pc-close]')) { closePreview(); return; }
    const retry = event.target.closest('[data-pc-retry]');
    if (retry) { activate(); }
  });
  document.addEventListener('click', (event) => {
    if (!$('pcParamPop').hidden && !event.target.closest('.pc-params')) toggleParamPop(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (!$('pcModal').hidden) { closePreview(); return; }
    if (!$('pcParamPop').hidden) toggleParamPop(false);
  });
}

function showLoadError(error) {
  const empty = $('pcEmpty');
  empty.hidden = false;
  empty.innerHTML = `参数库加载失败（${esc(error && error.message ? error.message : error)}）`
    + '<br><button type="button" class="pc-btn pc-btn-ghost" data-pc-retry="1" style="margin-top:10px">重试</button>';
  $('pcTable').hidden = true;
  $('pcPreview').disabled = true;
}

function activate() {
  if (DATA) { renderAll(); return; }
  const empty = $('pcEmpty');
  empty.hidden = false;
  empty.textContent = '正在加载型号参数库（约 3 MB，首次稍慢）…';
  loadData()
    .then(() => {
      syncParams();
      renderAll();
    })
    .catch(showLoadError);
}

export function mount(rootElement, ctx = {}) {
  root = rootElement;
  if (ctx && typeof ctx.fetch === 'function') fetchImpl = ctx.fetch;
  bind();
  renderAll();
  return { activate };
}
