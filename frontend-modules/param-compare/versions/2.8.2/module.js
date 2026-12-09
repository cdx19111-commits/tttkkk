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
let previewImages = [];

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
  const tokens = String(text ?? '').match(/[+]?[A-Za-z0-9.%]+|[+×*/]|\s+|./gu) || [];
  const lines = [];
  let line = '';
  const punctuation = /^[，。；：、！？）】」：；]$/;
  const push = () => { lines.push(line); line = ''; };
  for (const token of tokens) {
    if (!line && /^\s+$/.test(token)) continue;
    if (ctx.measureText(line + token).width <= maxWidth || (punctuation.test(token) && line)) {
      line += token;
      continue;
    }
    if (line) push();
    if (ctx.measureText(token).width <= maxWidth) {
      line = token;
      continue;
    }
    for (const char of token) {
      if (ctx.measureText(line + char).width > maxWidth && line) push();
      line += char;
    }
  }
  if (line) push();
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

function layoutRich(ctx, segments, maxWidth, size = 22) {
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
    ctx.font = token.bold ? `700 ${size}px ${CN_FONT}` : `400 ${size}px ${CN_FONT}`;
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
  // 京东商详图：1125 宽、黑白主色、大字号优先保证手机端可读
  const W = 1125;
  const PAD = 40;
  const PARAM_W = 240;
  const COL_W = (W - PAD * 2 - PARAM_W) / 2;
  const INK_DARK = '#111111';
  const INK_BODY = '#333333';
  const INK_GRAY = '#8a8a8a';
  const LINE = '#ededed';
  const HEAD_BG2 = '#f6f6f7';
  const WIN_BG2 = '#f2f2f2';
  const F = {
    title: 44, subtitle: 20, conclTitle: 30, conclBody: 34, counts: 30,
    ratio: 56, caption: 18, head: 32, param: 30, value: 36, label: 22,
  };
  const measure = document.createElement('canvas').getContext('2d');

  measure.font = `700 ${F.title}px ${CN_FONT}`;
  const titleLines = wrapLines(measure, `${data.left.name} VS ${data.right.name}`, W - PAD * 2, 2);
  const titleBottom = 84 + titleLines.length * 54;
  const subtitleY = titleBottom + 10;

  const c = data.counts || {};
  const wins = c.left || 0;
  const losses = c.right || 0;
  const ties = c.tie || 0;
  const comparable = data.comparable || (wins + losses + ties);
  const summaryText = withModelName(data.summary || '暂无结论', data.left.name);
  const summaryLines = layoutRich(measure, markEmphasis(parseRich(summaryText), data.left.name), W - PAD * 2 - 56, F.conclBody);
  const boxTop = subtitleY + 38;
  const boxH = 132 + summaryLines.length * 46 + 30;
  const tableTop = boxTop + boxH + 34;

  const layout = data.rows.map((row) => {
    measure.font = `${F.value}px ${CN_FONT}`;
    const leftLines = row.left ? wrapLines(measure, row.left, COL_W - 36, 4) : ['—'];
    const rightLines = row.right ? wrapLines(measure, row.right, COL_W - 36, 4) : ['—'];
    const lines = Math.max(leftLines.length, rightLines.length, 1);
    return { row, leftLines, rightLines, height: 22 + lines * 46 + 22 };
  });
  const bodyH = layout.reduce((sum, item) => sum + item.height, 0);
  const headH = 100;
  const H = tableTop + headH + bodyH + 44;

  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = Math.round(H);
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, W, H);
  ctx.textBaseline = 'middle';

  ctx.textAlign = 'center';
  ctx.fillStyle = INK_DARK;
  ctx.font = `700 ${F.title}px ${CN_FONT}`;
  titleLines.forEach((line, index) => {
    ctx.fillText(line, W / 2, 84 + index * 54);
  });
  ctx.fillStyle = INK_GRAY;
  ctx.font = `${F.subtitle}px ${CN_FONT}`;
  ctx.fillText('参数对比', W / 2, subtitleY + 8);
  ctx.textAlign = 'left';

  // 结论框
  ctx.fillStyle = '#fafafa';
  ctx.fillRect(PAD, boxTop, W - PAD * 2, boxH);
  ctx.strokeStyle = '#e8e8e8';
  ctx.lineWidth = 1;
  ctx.strokeRect(PAD + 0.5, boxTop + 0.5, W - PAD * 2 - 1, boxH - 1);
  ctx.fillStyle = INK_DARK;
  ctx.fillRect(PAD, boxTop, 4, boxH);

  ctx.fillStyle = INK_DARK;
  ctx.font = `700 ${F.conclTitle}px ${CN_FONT}`;
  ctx.fillText('结论', PAD + 24, boxTop + 42);

  // 计数行：字号自适应，避免长型号名撑出框
  const countsText = ` 占优 ${wins} 项，持平 ${ties} 项，落后 ${losses} 项（共 ${comparable} 项可比）`;
  let countsSize = F.counts;
  for (const size of [F.counts, F.counts - 2, F.counts - 4, F.counts - 6]) {
    ctx.font = `700 ${size}px ${CN_FONT}`;
    const nameW = ctx.measureText(data.left.name).width;
    ctx.font = `400 ${size}px ${CN_FONT}`;
    const restW = ctx.measureText(countsText).width;
    if (nameW + restW <= W - PAD * 2 - 48 - 170) { countsSize = size; break; }
  }
  ctx.fillStyle = BRAND_RED;
  ctx.font = `700 ${countsSize}px ${CN_FONT}`;
  ctx.fillText(data.left.name, PAD + 24, boxTop + 86);
  const nameWidth = ctx.measureText(data.left.name).width;
  ctx.fillStyle = INK_BODY;
  ctx.font = `400 ${countsSize}px ${CN_FONT}`;
  ctx.fillText(countsText, PAD + 24 + nameWidth, boxTop + 86);

  ctx.textAlign = 'right';
  ctx.fillStyle = BRAND_RED;
  ctx.font = `700 ${F.ratio}px ${CN_FONT}`;
  ctx.fillText(`${wins} : ${losses}`, W - PAD - 24, boxTop + 46);
  ctx.fillStyle = INK_GRAY;
  ctx.font = `${F.caption}px ${CN_FONT}`;
  ctx.fillText('占优 : 落后', W - PAD - 24, boxTop + 86);
  ctx.textAlign = 'left';

  let textY = boxTop + 132;
  for (const line of summaryLines) {
    let x = PAD + 24;
    for (const token of line) {
      const bold = token.bold;
      const accent = token.accent;
      ctx.font = (bold || accent) ? `700 ${F.conclBody}px ${CN_FONT}` : `400 ${F.conclBody}px ${CN_FONT}`;
      ctx.fillStyle = accent ? BRAND_RED : (bold ? BRAND_RED : INK_BODY);
      const tokenWidth = ctx.measureText(token.text).width;
      ctx.fillText(token.text, x, textY);
      x += tokenWidth;
    }
    textY += 46;
  }

  // 表头
  const cols = [
    { x: PAD, w: PARAM_W },
    { x: PAD + PARAM_W, w: COL_W },
    { x: PAD + PARAM_W + COL_W, w: COL_W },
  ];
  ctx.fillStyle = HEAD_BG2;
  ctx.fillRect(PAD, tableTop, W - PAD * 2, headH);
  ctx.fillStyle = INK_GRAY;
  ctx.font = `${F.label}px ${CN_FONT}`;
  ctx.textAlign = 'center';
  ctx.fillText('参数', cols[0].x + cols[0].w / 2, tableTop + headH / 2);
  for (const [index, item] of [data.left, data.right].entries()) {
    const col = cols[index + 1];
    ctx.fillStyle = INK_DARK;
    ctx.font = `700 ${F.head}px ${CN_FONT}`;
    const lines = wrapLines(ctx, item.name, col.w - 24, 2);
    lines.forEach((line, lineIndex) => {
      ctx.fillText(line, col.x + col.w / 2, tableTop + headH / 2 + (lineIndex - (lines.length - 1) / 2) * 38);
    });
  }

  let y = tableTop + headH;
  layout.forEach((item) => {
    const { row, leftLines, rightLines, height } = item;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(PAD, y, W - PAD * 2, height);
    for (const [side, x] of [['left', cols[1].x], ['right', cols[2].x]]) {
      if (row.winner === side) {
        ctx.fillStyle = WIN_BG2;
        ctx.fillRect(x, y, COL_W, height);
      }
    }
    ctx.fillStyle = INK_DARK;
    ctx.font = `500 ${F.param}px ${CN_FONT}`;
    ctx.textAlign = 'left';
    const nameLines = wrapLines(ctx, row.name, cols[0].w - 24, 2);
    nameLines.forEach((line, lineIndex) => {
      ctx.fillText(line, cols[0].x + 12, y + height / 2 + (lineIndex - (nameLines.length - 1) / 2) * 46);
    });

    for (const [side, lines, col] of [['left', leftLines, cols[1]], ['right', rightLines, cols[2]]]) {
      const win = row.winner === side;
      ctx.fillStyle = row[side] ? INK_DARK : '#bbbbbb';
      ctx.font = `${win ? '700' : '400'} ${F.value}px ${CN_FONT}`;
      ctx.textAlign = 'left';
      lines.forEach((line, lineIndex) => {
        ctx.fillText(line, col.x + 18, y + height / 2 + (lineIndex - (lines.length - 1) / 2) * 46);
      });
    }
    ctx.strokeStyle = LINE;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(PAD, y + height - 0.5);
    ctx.lineTo(W - PAD, y + height - 0.5);
    ctx.stroke();
    y += height;
  });

  return canvas;
}

function selectPreview(index) {
  const output = previewImages[index];
  if (!output) return;
  previewUrl = output.url;
  const image = document.createElement('img');
  image.src = previewUrl;
  image.alt = output.label + '预览';
  const body = $('pcModalBody');
  body.replaceChildren(image);
  body.scrollTop = 0;
  $('pcModalMeta').textContent = output.meta;
  const link = $('pcDownload');
  link.href = previewUrl;
  link.download = output.filename;
  link.textContent = previewImages.length > 1 ? '下载' + output.label + ' PNG' : '下载 PNG';
  $('pcOutputTabs').querySelectorAll('button').forEach((button, i) =>
    button.setAttribute('aria-pressed', String(i === index)));
}

async function showPreview(canvas, names, count, suffix = '', cover = null) {
  const outputs = cover ? [
    { canvas: cover, label: '封面图', fileSuffix: '_小红书封面', detail: '' },
    { canvas, label: '参数对比图', fileSuffix: '_小红书对比', detail: count + ' 项参数 · ' },
  ] : [{ canvas, label: '参数对比图', fileSuffix: '', detail: count + ' 项参数 · ' }];
  const blobs = await Promise.all(outputs.map(({ canvas }) =>
    new Promise((resolve) => canvas.toBlob(resolve, 'image/png'))));
  if (blobs.some((blob) => !blob)) throw new Error('浏览器未能生成图片');
  const now = new Date();
  const pad = (value) => String(value).padStart(2, '0');
  const date = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}`;
  previewImages.forEach(({ url }) => URL.revokeObjectURL(url));
  previewImages = outputs.map((output, i) => ({
    url: URL.createObjectURL(blobs[i]),
    label: output.label,
    filename: `${names.join('_VS_')}_${date}${output.fileSuffix}.png`,
    meta: output.detail + output.canvas.width + '×' + output.canvas.height + 'px'
      + (output.canvas === canvas ? suffix : ''),
  }));
  $('pcOutputTabs').hidden = !cover;
  selectPreview(0);
  $('pcModal').hidden = false;
}

async function generate() {
  const left = model(state.left);
  const right = model(state.right);
  if (!left || !right) return;
  const template = $('pcTemplate').value;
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
    if ($('pcCategory').value !== 'phone' || $('pcTemplate').value !== template
        || state.left !== left.id || state.right !== right.id) return;
    const social = template === 'xiaohongshu';
    const [photos, artwork] = social ? await Promise.all([
      Promise.all([phonePhoto(data.left), phonePhoto(data.right)]),
      socialArtwork(data),
    ]) : [null, null];
    if ($('pcCategory').value !== 'phone' || $('pcTemplate').value !== template
        || state.left !== left.id || state.right !== right.id) return;
    if (social) {
      try { await document.fonts.load('112px "Gallery Social Display"', '两款手机怎么选对比看这篇'); }
      catch { /* Native title font fallback. */ }
    }
    const canvas = social ? drawScenes(data, photos, artwork) : drawVersus(data);
    await showPreview(canvas, [left.name, right.name], data.rows.length,
      data.llm_ok ? '' : ' · 结论生成失败', social ? drawSocialCover(data, photos, artwork) : null);
    if (social && !artwork) { note('AI 底图暂不可用，已使用标准版式出图。'); return; }
    note(data.cached ? '这次用了缓存结果，没有重复调用大模型。' : '');
  } catch (error) {
    note('生成失败：' + (error && error.message ? error.message : error));
  } finally {
    button.textContent = original;
    renderTable();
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
  $('pcOutputTabs').addEventListener('click', (event) => {
    const button = event.target.closest('[data-pc-output]');
    if (button) selectPreview(Number(button.dataset.pcOutput));
  });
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
  bindTemplates();
  renderAll();
  return { activate };
}

const MODEL_TABLE = '/api/v1/coverage-module/model-asset-table';
const LAPTOP_DEFAULT_PARAMS = [
  '处理器', '显卡', '内存容量', '硬盘容量', '屏幕尺寸', '屏幕分辨率',
  '屏幕刷新率', '屏幕色域', '重量', '厚度', '电池容量', '电源适配器',
  '散热情况', '操作系统', '数据接口',
];
const LAPTOP_PARAM_ALIASES = {
  处理器: ['处理器', '处理器型号', 'CPU型号'],
  显卡: ['显卡', '显卡型号', 'GPU型号'],
  内存容量: ['内存容量', '内存大小'],
  硬盘容量: ['硬盘容量', '存储容量'],
};
const SIDE_NAMES = ['二手', '新品'];

async function readModelTable(params) {
  const response = await fetchImpl(MODEL_TABLE + '?' + new URLSearchParams(params));
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
}

function bindTemplates() {
  const category = $('pcCategory');
  const template = $('pcTemplate');
  const form = $('pcLaptop');
  const status = $('pcLaptopStatus');
  const models = [$('pcUsedModel'), $('pcNewModel')];
  const fields = $('pcLaptopFields');
  const submit = form.querySelector('button[type="submit"]');
  const selected = new Set();
  let optionsLoaded = false;
  let optionsLoading = false;
  let generation = 0;
  let generating = false;

  function syncButton() {
    submit.disabled = generating || models.some((control) => !control.value);
  }

  function renderFields(names) {
    for (const name of names) {
      if ([...fields.querySelectorAll('input')].some((input) => input.value === name)) continue;
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.value = name;
      label.append(input, name);
      fields.append(label);
    }
  }

  function syncParamSummary() {
    $('pcLaptopParamSummary').textContent = selected.size
      ? `对比参数（已选 ${selected.size} 项）` : '对比参数（默认 15 项）';
  }

  async function syncMode() {
    const laptop = category.value === 'laptop';
    ++generation;
    template.innerHTML = laptop ? '<option value="laptop">二手 vs 新品</option>'
      : '<option value="jd">京东参数对比</option><option value="xiaohongshu">小红书场景对比</option>';
    form.hidden = !laptop;
    $('pcPhone').hidden = laptop;
    if (!laptop || optionsLoaded || optionsLoading) return;
    optionsLoading = true;
    status.textContent = '正在加载笔记本型号…';
    try {
      const data = await readModelTable({ category: 'laptop', options: 'true' });
      const options = data.options.filter((item) => /^\d+$/.test(item.model_id));
      if (!options.length) throw new Error('暂无可选型号');
      for (const control of models) {
        control.replaceChildren(new Option('请选择型号', ''), ...options.map((item) =>
          new Option(item.model + ' · ' + item.model_id, item.model_id)));
        control.disabled = false;
      }
      optionsLoaded = true;
      status.textContent = '';
    } catch {
      status.textContent = '笔记本型号加载失败，请重新切换品类后重试。';
    } finally {
      optionsLoading = false;
    }
  }

  async function loadModel(id) {
    const data = await readModelTable({ category: 'laptop', model_id: id, limit: 1 });
    const item = data.items.find((entry) => String(entry.model_id) === id);
    if (!item) throw new Error('所选型号已不可用，请重新选择');
    const values = new Map();
    for (const { name, value } of item.model_params || []) {
      const key = Object.keys(LAPTOP_PARAM_ALIASES).find((label) => LAPTOP_PARAM_ALIASES[label].includes(name)) || name;
      const existing = values.get(key);
      if (!existing) values.set(key, value);
      else if (!existing.split(' / ').includes(value)) values.set(key, existing + ' / ' + value);
    }
    return { name: item.model, values };
  }

  async function updateFields() {
    const request = ++generation;
    status.textContent = '';
    syncButton();
    [...fields.querySelectorAll('label')].slice(LAPTOP_DEFAULT_PARAMS.length).forEach((label) => {
      selected.delete(label.firstChild.value);
      label.remove();
    });
    syncParamSummary();
    try {
      const entries = await Promise.all(models.map((control) => control.value ? loadModel(control.value) : null));
      if (request !== generation) return;
      renderFields(entries.flatMap((entry) => entry ? [...entry.values.keys()] : []));
    } catch {
      // 生成时重新读取，并向用户显示具体错误。
    }
  }

  renderFields(LAPTOP_DEFAULT_PARAMS);
  models.forEach((control) => control.addEventListener('change', updateFields));
  fields.addEventListener('change', (event) => {
    const input = event.target;
    if (input.checked) selected.add(input.value);
    else selected.delete(input.value);
    syncParamSummary();
  });
  $('pcLaptopReset').addEventListener('click', () => {
    selected.clear();
    fields.querySelectorAll('input').forEach((input) => { input.checked = false; });
    syncParamSummary();
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const ids = models.map((control) => control.value);
    const request = generation;
    const params = selected.size ? [...selected] : LAPTOP_DEFAULT_PARAMS;
    generating = true;
    syncButton();
    status.textContent = '正在生成对比图…';
    try {
      const entries = await Promise.all(ids.map(loadModel));
      await document.fonts?.ready;
      if (request !== generation) return;
      const rows = params.map((label) => [label, ...entries.map(({ values }) => values.get(label) || '暂无数据')]);
      await showPreview(drawLaptop(entries.map(({ name }) => name), rows, ''), entries.map(({ name }) => name), rows.length);
      status.textContent = '';
    } catch (error) {
      if (request === generation) status.textContent = '生成失败：' + error.message;
    } finally {
      generating = false;
      syncButton();
    }
  });
  category.addEventListener('change', syncMode);
  syncMode();
}

function compareCanvas(height, color) {
  const canvas = document.createElement('canvas');
  canvas.width = 1120;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, canvas.width, height);
  return ctx;
}

function templateText(ctx, value, x, y, width, size, { color = INK, weight = 500, lines = 3 } = {}) {
  ctx.fillStyle = color;
  ctx.font = weight + ' ' + size + 'px ' + CN_FONT;
  ctx.textBaseline = 'top';
  wrapLines(ctx, value, width, lines).forEach((line, i) => ctx.fillText(line, x, y + i * (size + 8)));
}

function drawLaptop(names, rows, conclusion) {
  const ctx = compareCanvas(250 + rows.length * 150 + (conclusion ? 180 : 30), '#ffffff');
  templateText(ctx, '二手与新品 · 核心配置对比', 40, 35, 1040, 49, { weight: 750 });
  SIDE_NAMES.forEach((side, i) => {
    const x = 235 + i * 435;
    ctx.fillStyle = i ? '#485363' : '#b83f1c';
    ctx.fillRect(x, 115, 425, 126);
    templateText(ctx, side, x + 18, 128, 390, 24, { color: '#fff', weight: 700 });
    templateText(ctx, names[i], x + 18, 166, 390, 24, { color: '#fff', lines: 2 });
  });
  rows.forEach(([label, left, right], i) => {
    const y = 250 + i * 150;
    ctx.fillStyle = i % 2 ? '#fff' : '#f4f5f7';
    ctx.fillRect(32, y, 1064, 150);
    templateText(ctx, label, 48, y + 25, 165, 30, { weight: 700 });
    [left, right].forEach((value, side) =>
      templateText(ctx, value || '—', 253 + side * 435, y + 18, 390, 25, { lines: 4 }));
  });
  if (conclusion) {
    const y = 270 + rows.length * 150;
    ctx.fillStyle = '#fff1e9';
    ctx.fillRect(32, y, 1064, 135);
    templateText(ctx, '怎么选', 52, y + 15, 1000, 32, { color: '#a83214', weight: 700 });
    templateText(ctx, conclusion, 52, y + 58, 1000, 24, { lines: 2 });
  }
  return ctx.canvas;
}

const SCENES = [
  ['拍照与视频', /摄像|镜头|光圈|视频/],
  ['观影与浏览', /屏幕|刷新率|分辨率/],
  ['外出使用', /电池|充电|重量/],
  ['应用与游戏', /CPU|处理器|芯片/i],
];

async function phonePhoto(entry) {
  try {
    const result = await readModelTable({ category: 'phone', model_id: entry.model_id, limit: 1 });
    const url = result.items[0]?.images?.[0]?.thumb_url;
    if (!url?.startsWith('/api/v1/images/')) return null;
    const img = new Image();
    img.src = url.replace(/\?w=160$/, '?w=480');
    await img.decode();
    return img;
  } catch {
    return null;
  }
}

async function socialArtwork(data) {
  const key = [data.left.model_id, data.right.model_id].sort().join(':');
  const theme = [...key].reduce((hash, char) => Math.imul(hash ^ char.charCodeAt(0), 16777619) >>> 0, 2166136261) % 4;
  const image = new Image();
  image.src = '/api/v1/param-compare/social-art/' + theme;
  try {
    await image.decode();
    return image;
  } catch {
    return null;
  }
}

function drawArtwork(ctx, image, opacity) {
  if (!image) return;
  const { width, height } = ctx.canvas;
  const scale = Math.max(width / image.width, height / image.height);
  const w = image.width * scale;
  const h = image.height * scale;
  ctx.save();
  ctx.globalAlpha = opacity;
  ctx.drawImage(image, (width - w) / 2, (height - h) / 2, w, h);
  ctx.restore();
}

function drawScenes(data, photos, artwork) {
  const previous = compareCanvas(1, '#f4f1ff');
  previous.font = '500 27px ' + CN_FONT;
  const groups = [...SCENES, ['其他配置', /./]].map(([label]) => ({ label, rows: [] }));
  for (const row of data.rows) {
    const match = SCENES.findIndex(([, pattern]) => pattern.test(row.name));
    const cells = [row.left, row.right].map((value) => wrapLines(previous, value || '暂无数据', 450, 8));
    groups[match < 0 ? groups.length - 1 : match].rows.push({
      ...row, cells, height: 76 + Math.max(...cells.map((lines) => lines.length)) * 35,
    });
  }
  const populated = groups.filter(({ rows }) => rows.length);
  const height = 397 + populated.reduce((total, { rows }) =>
    total + 70 + rows.reduce((sum, row) => sum + row.height, 0), 0);
  const ctx = compareCanvas(height, '#f4f1ff');
  drawArtwork(ctx, artwork, 0.8);
  ctx.fillStyle = '#fffdf5';
  ctx.beginPath();
  ctx.roundRect(35, 26, 1050, 84, 24);
  ctx.fill();
  centeredLabel(ctx, '这两台手机，哪台更适合你？', 560, 69, 960, 52, INK);

  const colors = ['#6332bb', '#1564ac'];
  const tints = ['#f1ebff', '#e9f5ff'];
  ['left', 'right'].forEach((side, i) => {
    const x = 35 + 530 * i;
    ctx.fillStyle = tints[i];
    ctx.beginPath();
    ctx.roundRect(x, 128, 520, 220, 26);
    ctx.fill();
    const image = photos[i];
    if (image) {
      const cutout = coverCutout(image);
      const scale = Math.min(197 / cutout.width, 157 / cutout.height);
      const w = cutout.width * scale;
      const h = cutout.height * scale;
      ctx.drawImage(cutout.image, cutout.x, cutout.y, cutout.width, cutout.height,
        x + (520 - w) / 2, 141 + (157 - h) / 2, w, h);
    } else {
      centeredLabel(ctx, '图库暂无机型图', x + 260, 220, 450, 28, INK_2);
    }
    centeredLabel(ctx, data[side].name, x + 260, 316, 470, 33, colors[i]);
  });

  let y = 369;
  populated.forEach(({ label, rows }) => {
    ctx.fillStyle = '#fffdf7';
    ctx.beginPath();
    ctx.roundRect(35, y, 1050, 54, 17);
    ctx.fill();
    coverSpark(ctx, 68, y + 27, 12, '#ffb738');
    templateText(ctx, label, 93, y + 11, 950, 30, { weight: 750, lines: 1 });
    y += 62;
    rows.forEach((row) => {
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.roundRect(35, y, 1050, row.height - 8, 17);
      ctx.fill();
      centeredLabel(ctx, row.name, 560, y + 24, 960, 24, INK_2);
      row.cells.forEach((lines, i) => {
        const x = 54 + 520 * i;
        ctx.fillStyle = tints[i];
        ctx.beginPath();
        ctx.roundRect(x, y + 45, 492, row.height - 63, 12);
        ctx.fill();
        ctx.font = '500 27px ' + CN_FONT;
        ctx.textBaseline = 'top';
        ctx.fillStyle = row[i ? 'right' : 'left'] ? INK : INK_2;
        lines.forEach((line, j) => ctx.fillText(line, x + 19, y + 56 + j * 35));
      });
      y += row.height;
    });
    y += 8;
  });
  return ctx.canvas;
}

function centeredLabel(ctx, value, x, y, width, size, color) {
  ctx.save();
  ctx.fillStyle = color;
  ctx.font = '800 ' + size + 'px ' + CN_FONT;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  const lines = wrapLines(ctx, value, width, 2);
  lines.forEach((line, i) =>
    ctx.fillText(line, x, y + (i - (lines.length - 1) / 2) * (size + 6), width));
  ctx.restore();
}


// Remove only near-white pixels reached from the image edges. White details
// enclosed by the device outline remain in the original product photo.
function coverCutout(photo) {
  const canvas = document.createElement('canvas');
  const ratio = Math.min(1, 600 / Math.max(photo.width, photo.height));
  const width = canvas.width = Math.max(1, Math.round(photo.width * ratio));
  const height = canvas.height = Math.max(1, Math.round(photo.height * ratio));
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  ctx.drawImage(photo, 0, 0, width, height);
  const pixels = ctx.getImageData(0, 0, width, height);
  const rgba = pixels.data;
  const queue = new Int32Array(width * height);
  let head = 0;
  let tail = 0;
  function visit(index) {
    const offset = index * 4;
    if (!rgba[offset + 3] || Math.min(rgba[offset], rgba[offset + 1], rgba[offset + 2]) < 244) return;
    rgba[offset + 3] = 0;
    queue[tail++] = index;
  }
  for (let x = 0; x < width; x++) {
    visit(x);
    visit((height - 1) * width + x);
  }
  for (let y = 0; y < height; y++) {
    visit(y * width);
    visit(y * width + width - 1);
  }
  while (head < tail) {
    const i = queue[head++];
    const x = i % width;
    if (x) visit(i - 1);
    if (x + 1 < width) visit(i + 1);
    if (i >= width) visit(i - width);
    if (i < width * (height - 1)) visit(i + width);
  }
  let left = width, top = height, right = -1, bottom = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (!rgba[(y * width + x) * 4 + 3]) continue;
      left = Math.min(left, x);
      top = Math.min(top, y);
      right = Math.max(right, x);
      bottom = Math.max(bottom, y);
    }
  }
  if (right < left) return { image: photo, x: 0, y: 0, width: photo.width, height: photo.height };
  ctx.putImageData(pixels, 0, 0);
  return { image: canvas, x: left, y: top, width: right - left + 1, height: bottom - top + 1 };
}

function coverHeadline(ctx, text, x, y, size, angle, color, rim) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.font = size + 'px "Gallery Social Display",' + CN_FONT;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.lineWidth = 18;
  ctx.strokeStyle = rim;
  ctx.strokeText(text, 0, 0, 970);
  ctx.fillStyle = color;
  ctx.fillText(text, 0, 0, 970);
  ctx.restore();
}

function coverSpark(ctx, x, y, size, color) {
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(x, y - size);
  ctx.quadraticCurveTo(x + size / 5, y - size / 5, x + size, y);
  ctx.quadraticCurveTo(x + size / 5, y + size / 5, x, y + size);
  ctx.quadraticCurveTo(x - size / 5, y + size / 5, x - size, y);
  ctx.quadraticCurveTo(x - size / 5, y - size / 5, x, y - size);
  ctx.fill();
}

function coverDoodles(ctx) {
  ctx.save();
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = '#fff7dc';
  ctx.lineWidth = 9;
  ctx.beginPath();
  ctx.moveTo(91, 397);
  ctx.bezierCurveTo(113, 440, 165, 427, 203, 463);
  ctx.lineTo(173, 458);
  ctx.moveTo(203, 463);
  ctx.lineTo(190, 437);
  ctx.moveTo(1037, 410);
  ctx.quadraticCurveTo(1006, 412, 982, 452);
  ctx.lineTo(985, 427);
  ctx.moveTo(982, 452);
  ctx.lineTo(1008, 443);
  ctx.stroke();
  coverSpark(ctx, 61, 381, 13, '#ffdc53');
  coverSpark(ctx, 1064, 387, 17, '#ffdc53');
  ctx.restore();
}

function drawSocialCover(data, photos, artwork) {
  const ctx = compareCanvas(1493, '#173a91');
  ctx.fillStyle = '#fffdf5';
  ctx.fillRect(24, 24, 1072, 1445);
  ctx.strokeStyle = '#eae7db';
  ctx.lineWidth = 1;
  for (let x = 48; x < 1096; x += 32) {
    ctx.beginPath();
    ctx.moveTo(x, 24);
    ctx.lineTo(x, 1469);
    ctx.stroke();
  }
  for (let y = 48; y < 1469; y += 32) {
    ctx.beginPath();
    ctx.moveTo(24, y);
    ctx.lineTo(1096, y);
    ctx.stroke();
  }
  drawArtwork(ctx, artwork, 1);
  coverHeadline(ctx, '两款手机怎么选', 560, 164, 124, -0.057, '#142a70', '#fff9e8');
  coverHeadline(ctx, '对比看这篇', 580, 316, 103, 0.047, '#282044', '#ffdb53');
  coverSpark(ctx, 91, 304, 31, '#ffdf5a');
  coverSpark(ctx, 992, 363, 34, '#fff4cd');
  coverDoodles(ctx);

  ['left', 'right'].forEach((side, i) => {
    const x = 55 + 522 * i;
    const dark = i === 0;
    const color = dark ? '#2446a6' : '#ffcf3f';
    ctx.save();
    ctx.translate(x + 245, 945);
    ctx.rotate(dark ? -0.04 : 0.04);
    ctx.fillStyle = artwork ? (dark ? '#111c49df' : '#ffcf3fee') : color;
    ctx.beginPath();
    ctx.roundRect(-241, -480, 482, 960, 32);
    ctx.fill();
    centeredLabel(ctx, data[side].name, 0, -368, 416, 51, dark ? '#fff' : '#25233b');
    const photo = photos[i];
    if (photo) {
      const cutout = coverCutout(photo);
      const scale = Math.min(421 / cutout.width, 651 / cutout.height);
      const w = cutout.width * scale;
      const h = cutout.height * scale;
      ctx.shadowColor = '#14172983';
      ctx.shadowBlur = 27;
      ctx.shadowOffsetY = 19;
      ctx.drawImage(cutout.image, cutout.x, cutout.y, cutout.width, cutout.height, -w / 2, 48 - h / 2, w, h);
      ctx.shadowColor = 'transparent';
      coverSpark(ctx, dark ? -179 : 176, 360, 22, dark ? '#ffdb53' : '#fff9ed');
    } else {
      centeredLabel(ctx, '图库暂无机型图', 0, 61, 380, 28, dark ? '#fff' : INK);
    }
    ctx.restore();
  });
  ctx.beginPath();
  ctx.arc(560, 973, 72, 0, Math.PI * 2);
  ctx.fillStyle = '#fff7dc';
  ctx.fill();
  ctx.beginPath();
  ctx.arc(560, 973, 63, 0, Math.PI * 2);
  ctx.fillStyle = '#1e3373';
  ctx.fill();
  centeredLabel(ctx, 'VS', 560, 973, 110, 58, '#fff');
  return ctx.canvas;
}
