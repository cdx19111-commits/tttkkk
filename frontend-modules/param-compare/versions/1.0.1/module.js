/* 型号参数对比（param-compare@1.0.0）
 * 数据：/static/model_params.json（盖亚手机型号参数，只读）
 * 交互：选 2–6 个型号 → 只看差异 → 生成对比图（canvas 出图，前端预览 + 下载）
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

const state = { selected: [], onlyDiff: true, paramQuery: '' };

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
      }
      list.sort((a, b) => a.brand.localeCompare(b.brand, 'zh-Hans-CN')
        || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      DATA = { list, byId, generatedAt: payload.generated_at || '' };
      return DATA;
    })
    .catch((error) => {
      dataPromise = null;
      throw error;
    });
  return dataPromise;
}

/* ---------- 搜索与选择 ---------- */

function renderResults() {
  const box = $('pcResults');
  const query = $('pcSearch').value.trim().toLowerCase();
  if (!query) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  if (!DATA) {
    box.hidden = false;
    box.innerHTML = '<div class="pc-result" style="cursor:default;color:#8a95a6">参数库加载中…</div>';
    return;
  }
  const hits = DATA.list
    .filter((model) => (model.brand + ' ' + model.name).toLowerCase().includes(query))
    .slice(0, 12);
  if (!hits.length) {
    box.hidden = false;
    box.innerHTML = '<div class="pc-result" style="cursor:default;color:#8a95a6">没有匹配的型号</div>';
    return;
  }
  const full = state.selected.length >= MAX_MODELS;
  box.innerHTML = hits.map((model) => {
    const added = state.selected.includes(model.id);
    const disabled = added || full;
    const meta = added ? '已添加' : (full ? '已达上限' : model.params.length + ' 项参数');
    const brand = brandLabel(model);
    const brandHtml = brand ? `<span class="pc-result-brand">${esc(brand)}</span>` : '';
    return `<button type="button" class="pc-result" data-pc-add="${esc(model.id)}"${disabled ? ' disabled' : ''}>`
      + `<span>${brandHtml}${esc(model.name)}</span>`
      + `<span class="pc-result-meta">${meta}</span></button>`;
  }).join('');
  box.hidden = false;
}

function addModel(id) {
  if (!DATA || !DATA.byId[id]) return;
  if (state.selected.includes(id)) return;
  if (state.selected.length >= MAX_MODELS) {
    note(`最多对比 ${MAX_MODELS} 个型号`);
    return;
  }
  state.selected.push(id);
  $('pcSearch').value = '';
  $('pcResults').hidden = true;
  $('pcResults').innerHTML = '';
  note('');
  renderAll();
}

function removeModel(id) {
  state.selected = state.selected.filter((item) => item !== id);
  renderAll();
}

function renderChips() {
  const models = selectedModels();
  $('pcChips').innerHTML = models.map((model) => {
    const brand = brandLabel(model);
    const brandHtml = brand ? `<b>${esc(brand)}</b>` : '';
    return `<span class="pc-chip">${brandHtml}${esc(model.name)}`
      + `<button type="button" data-pc-remove="${esc(model.id)}" aria-label="移除 ${esc(model.name)}">×</button></span>`;
  }).join('');
}

/* ---------- 参数行 ---------- */

function buildRows(models) {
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
    return { name, values, diff: distinct.size > 1 };
  });
}

function visibleRows(rows, models) {
  let output = rows;
  if (state.onlyDiff && models.length >= 2) output = output.filter((row) => row.diff);
  const query = state.paramQuery.trim().toLowerCase();
  if (query) output = output.filter((row) => row.name.toLowerCase().includes(query));
  return output;
}

function renderTable() {
  const models = selectedModels();
  const table = $('pcTable');
  const empty = $('pcEmpty');
  if (!DATA) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '正在加载参数库…';
    $('pcCount').textContent = '';
    $('pcPreview').disabled = true;
    return;
  }
  if (!models.length) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '先在上面搜索并添加型号（建议 2 个以上）。';
    $('pcCount').textContent = '';
    $('pcPreview').disabled = true;
    return;
  }
  const allRows = buildRows(models);
  const rows = visibleRows(allRows, models);
  const mixDiff = rows.some((row) => !row.diff);
  $('pcCount').textContent = `显示 ${rows.length} / ${allRows.length} 项 · ${models.length} 款型号`;
  $('pcPreview').disabled = models.length < 2 || rows.length === 0;

  if (!rows.length) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = state.onlyDiff ? '这几款在现有参数上没有差异，取消「只看差异项」可看全部参数。' : '没有匹配的参数。';
    return;
  }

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
  renderChips();
  renderTable();
  const models = selectedModels();
  if (models.length === 1) note('再加一个型号就能看差异项。');
  else if (models.length >= 2) note('');
  $('pcPickerHint').textContent = `${models.length}/${MAX_MODELS} 个型号，建议 2 个以上`;
}

/* ---------- 出图 ---------- */

function wrapLines(ctx, text, maxWidth, maxLines) {
  const chars = Array.from(String(text ?? ''));
  const lines = [];
  let line = '';
  for (const char of chars) {
    const next = line + char;
    if (ctx.measureText(next).width <= maxWidth) { line = next; continue; }
    if (lines.length === maxLines - 1) {
      let cut = line;
      while (cut && ctx.measureText(cut + '…').width > maxWidth) cut = cut.slice(0, -1);
      lines.push((cut || '') + '…');
      return lines;
    }
    lines.push(line);
    line = char;
  }
  if (line) lines.push(line);
  return lines.length ? lines : [''];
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
  const rows = visibleRows(buildRows(models), models);
  if (!rows.length) { note('当前筛选下没有可对比的参数。'); return; }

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

function bind() {
  $('pcSearch').addEventListener('input', renderResults);
  $('pcSearch').addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { $('pcResults').hidden = true; }
  });
  $('pcParamSearch').addEventListener('input', () => {
    state.paramQuery = $('pcParamSearch').value;
    renderTable();
  });
  $('pcOnlyDiff').addEventListener('change', () => {
    state.onlyDiff = $('pcOnlyDiff').checked;
    renderTable();
  });
  $('pcPreview').addEventListener('click', openPreview);
  $('pcModalBody').addEventListener('click', (event) => {
    if (event.target.closest('img') && previewUrl) {
      window.open(previewUrl, '_blank', 'noopener');
    }
  });
  root.addEventListener('click', (event) => {
    const add = event.target.closest('[data-pc-add]');
    if (add) { addModel(add.dataset.pcAdd); return; }
    const remove = event.target.closest('[data-pc-remove]');
    if (remove) { removeModel(remove.dataset.pcRemove); return; }
    if (event.target.closest('[data-pc-close]')) { closePreview(); return; }
    const retry = event.target.closest('[data-pc-retry]');
    if (retry) { activate(); }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('pcModal').hidden) closePreview();
  });
}

function showLoadError(error) {
  const empty = $('pcEmpty');
  empty.hidden = false;
  empty.innerHTML = `参数库加载失败（${esc(error && error.message ? error.message : error)}）`
    + '<br><button type="button" class="pc-btn pc-btn-ghost" data-pc-retry="1" style="margin-top:10px">重试</button>';
  $('pcTable').hidden = true;
  $('pcCount').textContent = '';
  $('pcPreview').disabled = true;
}

function activate() {
  if (DATA) { renderAll(); return; }
  const empty = $('pcEmpty');
  empty.hidden = false;
  empty.textContent = '正在加载型号参数库（约 3 MB，首次稍慢）…';
  loadData()
    .then(() => {
      renderAll();
      if ($('pcSearch').value.trim()) renderResults();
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
