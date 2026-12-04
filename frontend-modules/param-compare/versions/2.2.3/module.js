/* 型号参数对比（param-compare@2.0.0）
 * 数据：/static/model_params.json（选型号）；/api/v1/param-compare/summary（规则判优 + DeepSeek 结论）
 * 交互：选主型号 → 选对比机型 → 选参数（默认 15 项重点）→ 出对比图和结论
 */

const DATA_URL = '/static/model_params.json';
const SUMMARY_URL = '/api/v1/param-compare/summary';
const CN_FONT = '"PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif';
const INK = '#16202e';
const INK_2 = '#5a6576';
const INK_3 = '#8a95a6';
const LINE_SOFT = '#eef1f6';
const HEAD_BG = '#eef4ff';
const WIN_BG = '#fdf3e3';
const WIN_INK = '#7a3f05';
const BRAND_RED = '#c62828';

const DEFAULT_KEY_PARAMS = [
  'CPU型号', '后置摄像头像素', '前置摄像头像素', '摄像头总数',
  '屏幕类型', '屏幕尺寸', '分辨率', '屏幕刷新率',
  '电池容量', '有线充电', '无线充电',
  '面部识别', '指纹识别', 'NFC', '重量',
];

let root = null;
let fetchImpl = (url, opts) => window.fetch(url, opts);
let DATA = null;
let dataPromise = null;
let previewUrl = '';

const state = {
  left: null,
  right: null,
  activeSlot: 'left',
  brand: '',
  modelQuery: '',
  params: new Set(),
  paramQuery: '',
  manualParams: false,
  result: null,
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

function model(id) {
  return id && DATA ? DATA.byId[id] || null : null;
}

function selectedModels() {
  return [model(state.left), model(state.right)].filter(Boolean);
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
        const item = { id, name: String(raw.model_name || id), brand: String(raw.brand_name || ''), params };
        byId[id] = item;
        list.push(item);
        const brand = item.brand || '未知品牌';
        brandCount.set(brand, (brandCount.get(brand) || 0) + 1);
      }
      const brands = [...brandCount.entries()]
        .map(([name, count]) => ({ name, count }))
        .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      const rank = new Map(brands.map((brand, index) => [brand.name, index]));
      list.sort((a, b) => (rank.get(a.brand || '未知品牌') - rank.get(b.brand || '未知品牌'))
        || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      DATA = { list, byId, brands };
      return DATA;
    })
    .catch((error) => {
      dataPromise = null;
      throw error;
    });
  return dataPromise;
}

/* ---------- 选型号 ---------- */

function renderSlots() {
  const left = model(state.left);
  const right = model(state.right);
  $('pcLeftName').textContent = left ? left.name : '点击下面型号填入';
  $('pcRightName').textContent = right ? right.name : '点击下面型号填入';
  $('pcSlotLeft').classList.toggle('active', state.activeSlot === 'left');
  $('pcSlotRight').classList.toggle('active', state.activeSlot === 'right');
  $('pcSlotLeft').setAttribute('aria-pressed', String(state.activeSlot === 'left'));
  $('pcSlotRight').setAttribute('aria-pressed', String(state.activeSlot === 'right'));
  $('pcPickerHint').textContent = `正在填入：${state.activeSlot === 'left' ? '主型号' : '对比型号'}`;
}

function renderBrands() {
  if (!DATA) { $('pcBrands').innerHTML = ''; return; }
  const chip = (value, label, count) => (
    `<button type="button" class="pc-brand${state.brand === value ? ' active' : ''}"`
    + ` data-pc-brand="${esc(value)}" aria-pressed="${state.brand === value}">`
    + `${esc(label)}<span>${count}</span></button>`
  );
  $('pcBrands').innerHTML = chip('', '全部', DATA.list.length)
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
  if (state.brand) list = list.filter((item) => item.brand === state.brand);
  if (query) list = list.filter((item) => (item.brand + ' ' + item.name).toLowerCase().includes(query));
  const limit = (state.brand || query) ? 240 : 120;
  const shown = list.slice(0, limit);
  if (!shown.length) {
    host.innerHTML = '<p class="pc-empty">这个范围内没有匹配的型号。</p>';
    countEl.textContent = `共 ${list.length} 个型号`;
    return;
  }
  host.innerHTML = shown.map((item) => {
    const role = state.left === item.id ? '主' : (state.right === item.id ? '竞' : '');
    return `<button type="button" class="pc-model${role ? ' active' : ''}"`
      + ` data-pc-pick="${esc(item.id)}" aria-pressed="${Boolean(role)}">`
      + '<span class="pc-model-box" aria-hidden="true"></span>'
      + `<span class="pc-model-name">${esc(item.name)}</span>`
      + (role ? `<span class="pc-model-role">${role}</span>` : '')
      + `<span class="pc-model-meta">${item.params.length} 项</span></button>`;
  }).join('');
  countEl.textContent = `共 ${list.length} 个型号`
    + (list.length > shown.length ? `，显示前 ${shown.length} 个` : '');
}

function pickModel(id) {
  if (!DATA || !DATA.byId[id]) return;
  if (state.activeSlot === 'left') {
    if (state.right === id) state.right = null;
    state.left = id;
  } else {
    if (state.left === id) state.left = null;
    state.right = id;
  }
  const other = state.activeSlot === 'left' ? 'right' : 'left';
  if (!state[other]) state.activeSlot = other;
  syncParams();
  renderAll();
}

function setSlot(slot) {
  state.activeSlot = slot;
  renderSlots();
}

/* ---------- 参数 ---------- */

function paramRows(models) {
  const index = models.map((item) => {
    const map = new Map();
    for (const [name, value] of item.params) if (!map.has(name)) map.set(name, value);
    return map;
  });
  const names = [];
  const seen = new Set();
  for (const item of models) {
    for (const [name] of item.params) {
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
    const defaults = DEFAULT_KEY_PARAMS.filter((name) => available.has(name));
    state.params = new Set(defaults.length ? defaults : rows.map((row) => row.name));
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
  button.disabled = models.length === 0;
  if (!models.length) {
    button.textContent = '先选型号';
    button.setAttribute('aria-expanded', 'false');
    $('pcParamPop').hidden = true;
    $('pcParamHint').textContent = '选完型号后这里会默认勾选 15 项重点参数';
    $('pcCount').textContent = '';
    return;
  }
  button.textContent = `已选 ${state.params.size} 项参数 ${$('pcParamPop').hidden ? '▾' : '▴'}`;
  const diffCount = rows.filter((row) => row.diff).length;
  $('pcParamHint').textContent = models.length === 2
    ? `共 ${rows.length} 项可选 · 不同 ${diffCount} 项`
    : `只有 1 个型号，共 ${rows.length} 项参数`;
  $('pcCount').textContent = `显示 ${rows.filter((row) => state.params.has(row.name)).length} / ${rows.length} 项`;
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
    const tags = (row.diff ? '<em class="pc-tag pc-tag-diff">不同</em>' : '<em class="pc-tag">相同</em>')
      + (row.count < models.length ? `<em class="pc-tag">${row.count}/${models.length} 款有</em>` : '');
    return `<label class="pc-param-row${checked ? ' active' : ''}">`
      + `<input type="checkbox" data-pc-param="${esc(row.name)}"${checked ? ' checked' : ''}>`
      + `<span class="pc-param-name">${esc(row.name)}</span>`
      + `<span class="pc-param-tags">${tags}</span></label>`;
  }).join('');
}

/* ---------- 表格 ---------- */

function renderTable() {
  const left = model(state.left);
  const right = model(state.right);
  const table = $('pcTable');
  const empty = $('pcEmpty');
  if (!DATA) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '正在加载参数库…';
    $('pcPreview').disabled = true;
    return;
  }
  if (!left || !right) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = left ? '再选一个对比型号。' : (right ? '再选一个主型号。' : '先选出主型号和对比型号。');
    $('pcPreview').disabled = true;
    return;
  }
  const rows = paramRows([left, right]).filter((row) => state.params.has(row.name));
  if (!rows.length) {
    table.hidden = true;
    empty.hidden = false;
    empty.textContent = '还没勾选参数，点上面的「已选参数」挑几项。';
    $('pcPreview').disabled = true;
    return;
  }
  $('pcPreview').disabled = false;
  $('pcTableHead').innerHTML = '<tr><th class="pc-param-col" scope="col">参数</th>'
    + `<th scope="col"><span class="pc-th-brand">主型号</span><span class="pc-th-model">${esc(left.name)}</span></th>`
    + `<th scope="col"><span class="pc-th-brand">对比型号</span><span class="pc-th-model">${esc(right.name)}</span></th>`
    + '</tr>';
  $('pcTableBody').innerHTML = rows.map((row) => {
    const cell = (value) => (value ? `<td>${esc(value)}</td>` : '<td><span class="pc-miss">—</span></td>');
    return `<tr class="${row.diff ? 'pc-diff' : ''}"><th scope="row">${esc(row.name)}</th>`
      + cell(row.values[0]) + cell(row.values[1]) + '</tr>';
  }).join('');
  table.hidden = false;
  empty.hidden = true;
}

function renderAll() {
  renderSlots();
  renderBrands();
  renderModels();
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

function withModelName(text, name) {
  const value = String(text || '').trim();
  if (!value) return '';
  if (value.startsWith(name)) return value;
  return `${name}：${value}`;
}

function escapeRegExp(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function splitEmphasis(text, name) {
  const alternatives = [];
  if (name) alternatives.push(escapeRegExp(name));
  alternatives.push('更[轻重大小高低快慢强弱好薄]', '强于', '优于', '高于', '快于', '好于', '多出', '高出', '领先');
  const pattern = new RegExp(`(${alternatives.join('|')})`, 'g');
  const segments = [];
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) segments.push({ text: text.slice(last, match.index), bold: false });
    segments.push({ text: match[0], bold: false, accent: true });
    last = match.index + match[0].length;
  }
  if (last < text.length) segments.push({ text: text.slice(last), bold: false });
  return segments.length ? segments : [{ text, bold: false }];
}

function markEmphasis(segments, name) {
  const output = [];
  for (const segment of segments) {
    if (segment.bold) { output.push(segment); continue; }
    output.push(...splitEmphasis(segment.text, name));
  }
  return output;
}

function parseRich(text) {
  return String(text ?? '').split(/(\*\*[\s\S]+?\*\*)/g).filter((part) => part !== '').map((part) => (
    part.startsWith('**') && part.endsWith('**')
      ? { text: part.slice(2, -2), bold: true }
      : { text: part, bold: false }
  ));
}

function layoutRich(ctx, segments, maxWidth) {
  const tokens = [];
  for (const segment of segments) {
    for (const piece of (segment.text.match(/[A-Za-z0-9.+%:/]+|\s+|./gu) || [])) {
      tokens.push({ text: piece, bold: segment.bold, accent: Boolean(segment.accent) });
    }
  }
  const lines = [];
  let line = [];
  let width = 0;
  for (const token of tokens) {
    if (!line.length && /^\s+$/.test(token.text)) continue;
    ctx.font = token.bold ? `700 14px ${CN_FONT}` : `400 14px ${CN_FONT}`;
    const tokenWidth = ctx.measureText(token.text).width;
    const punctuation = /^[，。；：、！？）】」]$/.test(token.text);
    if (!line.length || width + tokenWidth <= maxWidth || punctuation) {
      line.push(token);
      width += tokenWidth;
      continue;
    }
    lines.push(line);
    line = [token];
    width = tokenWidth;
  }
  if (line.length) lines.push(line);
  return lines.length ? lines : [[]];
}

function drawVersus(data) {
  const W = 1120;
  const PAD = 40;
  const PARAM_W = 210;
  const COL_W = (W - PAD * 2 - PARAM_W) / 2;
  const measure = document.createElement('canvas').getContext('2d');

  measure.font = `700 26px ${CN_FONT}`;
  const titleLines = wrapLines(measure, `${data.left.name} VS ${data.right.name}`, W - PAD * 2, 2);
  const titleBottom = 64 + titleLines.length * 34;
  const subtitleY = titleBottom + 8;

  const c = data.counts || {};
  const wins = c.left || 0;
  const losses = c.right || 0;
  const ties = c.tie || 0;
  const comparable = data.comparable || (wins + losses + ties);
  const summaryText = withModelName(data.summary || '暂无结论', data.left.name);
  const summaryLines = layoutRich(measure, markEmphasis(parseRich(summaryText), data.left.name), W - PAD * 2 - 44);
  const boxTop = subtitleY + 30;
  const boxH = 86 + summaryLines.length * 24 + 18;
  const tableTop = boxTop + boxH + 22;

  const layout = data.rows.map((row) => {
    measure.font = `14px ${CN_FONT}`;
    const leftLines = row.left ? wrapLines(measure, row.left, COL_W - 36, 3) : ['—'];
    const rightLines = row.right ? wrapLines(measure, row.right, COL_W - 36, 3) : ['—'];
    const lines = Math.max(leftLines.length, rightLines.length, 1);
    return { row, leftLines, rightLines, height: 18 + lines * 20 + 18 };
  });
  const bodyH = layout.reduce((sum, item) => sum + item.height, 0);
  const H = tableTop + 64 + bodyH + 30;

  const scale = Math.min(2, Math.max(1, Math.sqrt(20e6 / Math.max(1, W * H))), 32767 / W, 32767 / H);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(W * scale);
  canvas.height = Math.round(H * scale);
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, W, H);
  ctx.textBaseline = 'middle';

  ctx.textAlign = 'center';
  ctx.fillStyle = INK;
  ctx.font = `700 26px ${CN_FONT}`;
  titleLines.forEach((line, index) => {
    ctx.fillText(line, W / 2, 64 + index * 34);
  });
  ctx.fillStyle = INK_2;
  ctx.font = `13px ${CN_FONT}`;
  ctx.fillText('参数对比', W / 2, subtitleY + 4);
  ctx.textAlign = 'left';

  // 结论框（放在表格上方）
  ctx.fillStyle = '#fff8ec';
  ctx.fillRect(PAD, boxTop, W - PAD * 2, boxH);
  ctx.strokeStyle = '#f0d3a0';
  ctx.lineWidth = 1;
  ctx.strokeRect(PAD + 0.5, boxTop + 0.5, W - PAD * 2 - 1, boxH - 1);
  ctx.fillStyle = '#e6a23c';
  ctx.fillRect(PAD, boxTop, 4, boxH);

  ctx.fillStyle = INK;
  ctx.font = `700 16px ${CN_FONT}`;
  ctx.fillText('结论', PAD + 20, boxTop + 28);
  ctx.fillStyle = BRAND_RED;
  ctx.font = `700 13px ${CN_FONT}`;
  ctx.fillText(data.left.name, PAD + 20, boxTop + 54);
  const nameWidth = ctx.measureText(data.left.name).width;
  ctx.fillStyle = INK_2;
  ctx.font = `400 13px ${CN_FONT}`;
  ctx.fillText(` 占优 ${wins} 项，持平 ${ties} 项，落后 ${losses} 项（共 ${comparable} 项可比）`,
    PAD + 20 + nameWidth, boxTop + 54);

  ctx.textAlign = 'right';
  ctx.fillStyle = '#b26a00';
  ctx.font = `700 30px ${CN_FONT}`;
  ctx.fillText(`${wins} : ${losses}`, W - PAD - 20, boxTop + 30);
  ctx.fillStyle = INK_3;
  ctx.font = `11px ${CN_FONT}`;
  ctx.fillText('占优 : 落后', W - PAD - 20, boxTop + 54);
  ctx.textAlign = 'left';

  let textY = boxTop + 86;
  for (const line of summaryLines) {
    let x = PAD + 22;
    for (const token of line) {
      const bold = token.bold;
      const accent = token.accent;
      ctx.font = (bold || accent) ? `700 14px ${CN_FONT}` : `400 14px ${CN_FONT}`;
      ctx.fillStyle = (accent || bold) ? BRAND_RED : INK_2;
      const tokenWidth = ctx.measureText(token.text).width;
      ctx.fillText(token.text, x, textY);
      x += tokenWidth;
    }
    textY += 24;
  }

  // 参数表
  const cols = [
    { x: PAD, w: PARAM_W },
    { x: PAD + PARAM_W, w: COL_W },
    { x: PAD + PARAM_W + COL_W, w: COL_W },
  ];
  const headH = 64;
  ctx.fillStyle = HEAD_BG;
  ctx.fillRect(PAD, tableTop, W - PAD * 2, headH);
  ctx.fillStyle = INK_2;
  ctx.font = `13px ${CN_FONT}`;
  ctx.textAlign = 'center';
  ctx.fillText('参数', cols[0].x + cols[0].w / 2, tableTop + headH / 2);
  for (const [index, item] of [data.left, data.right].entries()) {
    const col = cols[index + 1];
    ctx.fillStyle = INK;
    ctx.font = `700 15px ${CN_FONT}`;
    const lines = wrapLines(ctx, item.name, col.w - 30, 2);
    lines.forEach((line, lineIndex) => {
      ctx.fillText(line, col.x + col.w / 2, tableTop + headH / 2 + (lineIndex - (lines.length - 1) / 2) * 20);
    });
  }

  let y = tableTop + headH;
  layout.forEach((item, index) => {
    const { row, leftLines, rightLines, height } = item;
    ctx.fillStyle = index % 2 ? '#fafbfd' : '#ffffff';
    ctx.fillRect(PAD, y, W - PAD * 2, height);
    for (const [side, x] of [['left', cols[1].x], ['right', cols[2].x]]) {
      if (row.winner === side) {
        ctx.fillStyle = WIN_BG;
        ctx.fillRect(x, y, COL_W, height);
      }
    }
    ctx.fillStyle = INK_2;
    ctx.font = `500 14px ${CN_FONT}`;
    ctx.textAlign = 'left';
    const nameLines = wrapLines(ctx, row.name, cols[0].w - 30, 1);
    ctx.fillText(nameLines[0], cols[0].x + 16, y + height / 2);

    for (const [side, lines, col] of [['left', leftLines, cols[1]], ['right', rightLines, cols[2]]]) {
      const win = row.winner === side;
      ctx.fillStyle = win ? WIN_INK : (row[side] ? INK : '#a8b1c1');
      ctx.font = `${win ? '700' : '400'} 14px ${CN_FONT}`;
      ctx.textAlign = 'center';
      lines.forEach((line, lineIndex) => {
        ctx.fillText(line, col.x + col.w / 2, y + height / 2 + (lineIndex - (lines.length - 1) / 2) * 20);
      });
    }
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
  for (const col of cols.slice(1)) {
    ctx.beginPath();
    ctx.moveTo(col.x + 0.5, tableTop);
    ctx.lineTo(col.x + 0.5, y);
    ctx.stroke();
  }
  ctx.strokeStyle = '#d9e1ee';
  ctx.strokeRect(PAD + 0.5, tableTop + 0.5, W - PAD * 2 - 1, y - tableTop - 1);

  return canvas;
}

async function generate() {
  const left = model(state.left);
  const right = model(state.right);
  if (!left || !right) return;
  const params = [...state.params];
  if (!params.length) { note('至少勾选一个参数'); return; }

  const button = $('pcPreview');
  const original = button.textContent;
  button.disabled = true;
  button.textContent = '生成中…';
  try {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    const response = await fetchImpl(SUMMARY_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ left: left.id, right: right.id, params }),
    });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const body = await response.json();
        if (body && body.detail) detail = String(body.detail);
      } catch (error) { /* 保留 HTTP 状态 */ }
      throw new Error(detail);
    }
    const data = await response.json();
    state.result = data;
    const canvas = drawVersus(data);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!blob) throw new Error('浏览器未能生成图片');
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(blob);
    const now = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    const filename = `${left.name}_VS_${right.name}_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}.png`;
    $('pcModalBody').innerHTML = `<img src="${previewUrl}" alt="型号参数对比预览">`;
    $('pcModalMeta').textContent = `${data.rows.length} 项参数 · ${canvas.width}×${canvas.height}px`
      + (data.llm_ok ? '' : ' · 结论生成失败');
    const link = $('pcDownload');
    link.href = previewUrl;
    link.download = filename;
    $('pcModal').hidden = false;
    $('pcModalBody').scrollTop = 0;
    note(data.cached ? '这次用了缓存结果，没有重复调用大模型。' : '');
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
    if (!selectedModels().length) return;
    pop.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    renderParamList();
  } else {
    pop.hidden = true;
    button.setAttribute('aria-expanded', 'false');
  }
  renderParams();
}

function bind() {
  $('pcSlotLeft').addEventListener('click', () => setSlot('left'));
  $('pcSlotRight').addEventListener('click', () => setSlot('right'));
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
    const card = event.target.closest('[data-pc-pick]');
    if (card) pickModel(card.dataset.pcPick);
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
    const kind = action.dataset.pcParamAction;
    if (kind === 'all') setParamSelection(rows.map((row) => row.name));
    if (kind === 'none') setParamSelection([]);
    if (kind === 'default') {
      const available = new Set(rows.map((row) => row.name));
      setParamSelection(DEFAULT_KEY_PARAMS.filter((name) => available.has(name)));
    }
  });
  $('pcParamList').addEventListener('change', (event) => {
    const box = event.target.closest('[data-pc-param]');
    if (!box) return;
    if (box.checked) state.params.add(box.dataset.pcParam);
    else state.params.delete(box.dataset.pcParam);
    state.manualParams = true;
    renderParams();
    renderTable();
    const row = box.closest('.pc-param-row');
    if (row) row.classList.toggle('active', box.checked);
  });
  $('pcPreview').addEventListener('click', generate);
  $('pcModalBody').addEventListener('click', (event) => {
    if (event.target.closest('img') && previewUrl) {
      window.open(previewUrl, '_blank', 'noopener');
    }
  });
  root.addEventListener('click', (event) => {
    if (event.target.closest('[data-pc-close]')) { closePreview(); return; }
    const retry = event.target.closest('[data-pc-retry]');
    if (retry) activate();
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
