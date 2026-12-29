const RULES = {
  A: `<b>A 池｜当前白底图库</b><p>当前业务可检索的白底图。应对应准确型号和 Gaia 标准颜色，图片清晰、主体完整、白底干净，没有明显促销文字或水印；同一精确型号 × 标准颜色只保留一张最佳图。历史 A 图仍可被业务复核，不代表未经复核的素材永远不会调整。</p>`,
  B: `<b>B 池｜存疑 / 待复核</b><p>尚不能确认可直接使用，也没有证据证明必须废弃。常见原因：型号或版本不清、颜色不确定、白底/完整度/水印需确认。必须记录具体原因；复核后可转 A 或 C。</p>`,
  C: `<b>C 池｜已证明当前不可用</b><p>已确认不符合当前直接使用要求，退出 A 池展示。保留图片和处理原因，等待加白边、去水印等处理；处理后的新结果回 B 复核。图片文件不会因为进入 C 池而被物理删除。</p><p class="muted">界面显示 C，数据库兼容沿用历史 X 标记。</p>`,
};
const $ = (id, root) => root.querySelector(`#${id}`);
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const fmt = (n) => Number(n || 0).toLocaleString('zh-CN');

function installFaviconFromLogo() {
  const mark = document.querySelector('.logo-mark');
  if (!mark) return;
  const canvas = document.createElement('canvas');
  const size = 64;
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const radius = size * 9 / 32;
  const style = getComputedStyle(mark);
  const colors = [...(style.backgroundImage || '').matchAll(/rgba?\([^)]+\)/g)].map((match) => match[0]);
  const gradient = ctx.createLinearGradient(0, 0, size, size);
  gradient.addColorStop(0, colors[0] || '#3d7bf5');
  gradient.addColorStop(1, colors[colors.length - 1] || '#2f6fed');
  ctx.beginPath();
  if (typeof ctx.roundRect === 'function') ctx.roundRect(0, 0, size, size, radius);
  else {
    ctx.moveTo(radius, 0);
    ctx.arcTo(size, 0, size, size, radius);
    ctx.arcTo(size, size, 0, size, radius);
    ctx.arcTo(0, size, 0, 0, radius);
    ctx.arcTo(0, 0, size, 0, radius);
    ctx.closePath();
  }
  ctx.fillStyle = gradient;
  ctx.fill();
  const box = mark.getBoundingClientRect();
  const scale = box.width ? size / box.width : size / 32;
  ctx.fillStyle = style.color || '#fff';
  ctx.font = `${style.fontWeight} ${parseFloat(style.fontSize) * scale || size * 15 / 32}px ${style.fontFamily}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText((mark.textContent || '').trim(), size / 2, size / 2 + size * 0.015);
  let link = document.querySelector('link[rel="icon"]');
  if (!link) {
    link = document.createElement('link');
    link.rel = 'icon';
    document.head.appendChild(link);
  }
  link.type = 'image/png';
  link.sizes = '64x64';
  link.href = canvas.toDataURL('image/png');
}

function filterPicker(root, id, label, allLabel, onChange) {
  const trigger = $(id, root);
  const caption = trigger.querySelector('span');
  const list = $(id + 'List', root);
  const allOption = {value: '', label: allLabel};
  let groups = [];
  let selected = allOption;
  let options = new Map();
  let positioning;

  function select(value) {
    selected = options.get(value) || allOption;
    caption.textContent = selected.label;
    trigger.title = selected.label;
  }

  function renderOption(item) {
    return `<div role="option" tabindex="-1" aria-selected="${item === selected}" data-value="${esc(item.value)}">${esc(item.label)}</div>`;
  }

  function position() {
    const rect = trigger.getBoundingClientRect();
    if (!rect.width || rect.bottom <= 0 || rect.top >= window.innerHeight) {
      list.hidePopover();
      return;
    }
    const below = window.innerHeight - rect.bottom - 12;
    const above = rect.top - 12;
    const openUp = below < 280 && above > below;
    const width = Math.min(rect.width, window.innerWidth - 16);
    Object.assign(list.style, {
      width: width + 'px',
      left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) + 'px',
      maxHeight: Math.min(280, openUp ? above : below) + 'px',
      top: openUp ? 'auto' : rect.bottom + 4 + 'px',
      bottom: openUp ? window.innerHeight - rect.top + 4 + 'px' : 'auto',
    });
  }

  function choose(option) {
    const previous = selected;
    select(option.dataset.value);
    list.hidePopover();
    trigger.focus({preventScroll: true});
    if (previous !== selected) onChange();
  }

  list.addEventListener('beforetoggle', (event) => {
    positioning?.abort();
    const opening = event.newState === 'open';
    trigger.setAttribute('aria-expanded', String(opening));
    if (!opening) return;
    list.innerHTML = renderOption(allOption) + groups.map(({label: group, items}) => {
      const content = items.map(renderOption).join('');
      return group ? `<div role="group" aria-label="${esc(group)}"><div class="ap-filter-group" aria-hidden="true">${esc(group)}</div>${content}</div>` : content;
    }).join('');
    position();
    positioning = new AbortController();
    const {signal} = positioning;
    window.addEventListener('resize', position, {signal});
    window.addEventListener('scroll', (scroll) => {
      if (scroll.target !== list) position();
    }, {capture: true, signal});
  });
  list.addEventListener('toggle', (event) => {
    if (event.newState === 'open') {
      const option = list.querySelector('[aria-selected="true"]');
      option.focus({preventScroll: true});
      list.scrollTop = option.offsetTop - list.clientHeight / 2 + option.offsetHeight / 2;
    }
  });
  list.addEventListener('click', (event) => {
    const option = event.target.closest('[role="option"]');
    if (option) choose(option);
  });
  list.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      choose(event.target);
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const items = Array.from(list.querySelectorAll('[role="option"]'));
    const index = items.indexOf(event.target);
    const next = {ArrowDown: Math.min(items.length - 1, index + 1), ArrowUp: Math.max(0, index - 1), Home: 0, End: items.length - 1}[event.key];
    const option = items[next];
    option.focus({preventScroll: true});
    option.scrollIntoView({block: 'nearest'});
  });
  trigger.addEventListener('keydown', (event) => {
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    list.showPopover();
  });
  trigger.parentElement.addEventListener('focusout', (event) => {
    if (event.relatedTarget && !trigger.parentElement.contains(event.relatedTarget)) list.hidePopover();
  });
  list.setAttribute('aria-label', label);
  return {
    get value() { return selected.value; },
    set value(value) { select(value); },
    setGroups(next) {
      list.hidePopover();
      groups = next;
      options = new Map(groups.flatMap(({items}) => items.map(item => [item.value, item])));
      select(selected.value);
    },
    set hidden(value) {
      if (value) list.hidePopover();
      trigger.parentElement.hidden = value;
    },
  };
}

export async function mount(root) {
  const platform = { pool: 'A', offset: 0, limit: 40, total: 0, rows: [], current: null, seq: 0, suggestSeq: 0, suggestItems: [], gallery: null, poolCounts: null, busy: false };
  const suggestions = $('apSuggestions', root);
  const input = $('apSearch', root);
  const hideLegacyEntries = () => {
    const decisionsNav = document.querySelector('.nav-item[data-view="decisions"]');
    const libraryNav = document.querySelector('.nav-item[data-view="library"]');
    const galleryNav = document.querySelector('.nav-item[data-view="white-gallery"]');
    if (decisionsNav) decisionsNav.style.display = 'none';
    if (libraryNav) libraryNav.style.display = 'none';
    if (galleryNav) galleryNav.style.display = 'none';
    document.querySelector('#view-decisions')?.setAttribute('hidden', '');
    const logo = document.querySelector('.logo-text strong');
    if (logo) logo.textContent = '图片资产管理平台';
    document.title = '图片资产管理平台';
    installFaviconFromLogo();
  };
  hideLegacyEntries();

  // 三个品类统一用型号表展示，不再加载图片卡片库。
  const libraryRoot = $('apGalleryRoot', root);
  libraryRoot.hidden = true;
  const filterHost=document.createElement('div');
  filterHost.className='ap-model-filters';
  filterHost.innerHTML = `
    <label>品类 <select id="apCategory"><option value="phone">手机</option><option value="tablet">平板电脑</option><option value="watch">智能手表</option><option value="laptop">笔记本</option><option value="earphone">耳机</option></select></label>
    ${[['apBrand', '品牌'], ['apModel', '型号']].map(([id, label]) => `
      <div class="ap-filter-picker">
        <span id="${id}Label">${label}</span>
        <button type="button" id="${id}" class="ap-filter-button" popovertarget="${id}List" aria-haspopup="listbox" aria-expanded="false" aria-controls="${id}List" aria-labelledby="${id}Label ${id}Value"><span id="${id}Value">全部${label}</span></button>
        <div id="${id}List" class="ap-filter-list" popover role="listbox"></div>
      </div>`).join('')}
    <button class="btn" id="apResetFilters">重置</button>
    <button class="btn" id="apDownloadFiltered" type="button" title="按当前筛选导出原图 ZIP">下载筛选结果</button>
    <button class="btn" id="apAddTag" type="button">新建标签</button>`;
  libraryRoot.before(filterHost);
  const categorySelect = $('apCategory', filterHost);
  const brandSelect = filterPicker(filterHost, 'apBrand', '品牌', '全部品牌', () => {
    modelSelect.value = '';
    refreshModelOptions();
    loadModels(true);
  });
  const modelSelect = filterPicker(filterHost, 'apModel', '型号', '全部型号', () => loadModels(true));
  const downloadButton = $('apDownloadFiltered', filterHost);
  const tagFilters = new Map();
  const tagEndpoint = '/api/v1/coverage-module/model-tags';
  const tagButton = $('apAddTag', filterHost);
  const tagDialog = document.createElement('dialog');
  tagDialog.className = 'ap-tag-dialog';
  tagDialog.innerHTML = `
    <form>
      <h2>新建型号标签</h2>
      <p data-tag-category></p>
      <div data-tag-clauses></div>
      <button class="btn" type="button" data-tag-add>添加条件</button>
      <p>支持大于、小于、等于、包含、有值和为空等条件。多条条件从上到下计算。保存后，型号参数更新时自动重新判断。</p>
      <label>标签名称 <input name="label" required maxlength="60" placeholder="例如 大容量电池"></label>
      <p role="alert" data-tag-error></p>
      <div class="ap-tag-actions">
        <button class="btn" type="button" data-tag-cancel>取消</button>
        <button class="btn primary" type="submit">保存标签</button>
      </div>
    </form>`;
  filterHost.after(tagDialog);
  const tagForm = tagDialog.querySelector('form');
  const tagRows = tagDialog.querySelector('[data-tag-clauses]');
  const tagError = tagDialog.querySelector('[data-tag-error]');
  const tagSubmit = tagDialog.querySelector('[type=submit]');
  let tagFields = {};
  let tagCategory = '';
  function addTagClause() {
    const row = document.createElement('div');
    row.className = 'ap-tag-clause';
    const additional = tagRows.children.length > 0;
    row.innerHTML = `
      <select name="join" aria-label="连接逻辑" ${additional ? '' : 'hidden'}>
        ${additional ? '<option value="and">与</option><option value="or">或</option><option value="and_not">并且不是</option>' : '<option value="first">首个条件</option>'}
      </select>
      <select name="field" aria-label="字段" required>
        <option value="">选择字段</option>
        ${Object.entries(tagFields).map(([key, label]) => `<option value="${esc(key)}">${esc(label)}</option>`).join('')}
      </select>
      <input name="condition" aria-label="筛选条件" placeholder="例如 大于 4000 毫安时" maxlength="200" required>
      ${additional ? '<button class="btn" type="button">移除</button>' : ''}`;
    row.querySelector('button')?.addEventListener('click', () => {
      row.remove();
      tagDialog.querySelector('[data-tag-add]').disabled = false;
    });
    tagRows.append(row);
    tagDialog.querySelector('[data-tag-add]').disabled = tagRows.children.length >= 12;
  }
  tagDialog.querySelector('[data-tag-add]').onclick = addTagClause;
  tagDialog.querySelector('[data-tag-cancel]').onclick = () => tagDialog.close();
  tagButton.onclick = async () => {
    tagCategory = categorySelect.value;
    tagButton.disabled = true;
    try {
      const result = await requestJson(tagEndpoint + '?' + new URLSearchParams({category: tagCategory}));
      if (tagCategory !== categorySelect.value || !tagDialog.isConnected) return;
      tagFields = result.fields;
      tagRows.replaceChildren();
      tagForm.reset();
      tagError.textContent = '';
      tagDialog.querySelector('[data-tag-category]').textContent = '品类 · ' + categorySelect.selectedOptions[0].text;
      addTagClause();
      tagDialog.showModal();
    } catch (error) {
      toast(error.message, false);
    } finally {
      tagButton.disabled = false;
    }
  };
  tagForm.onsubmit = async (event) => {
    event.preventDefault();
    if (tagSubmit.disabled) return;
    tagSubmit.disabled = true;
    tagError.textContent = '';
    const clauses = Array.from(tagRows.children, row => Object.fromEntries(
      Array.from(row.querySelectorAll('select, input'), control => [control.name, control.value])
    ));
    try {
      await requestJson(tagEndpoint + '?' + new URLSearchParams({category: tagCategory}), {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: tagForm.elements.label.value, clauses}),
      });
      tagDialog.close();
      await loadModels(true);
    } catch (error) {
      tagError.textContent = error.message;
    } finally {
      tagSubmit.disabled = false;
    }
  };

  function addTagParams(params) {
    if (tagFilters.size) {
      params.set('tag_filter', Array.from(tagFilters, ([key, value]) => key + ':' + value).join(','));
    }
    return params;
  }

  function tagHeading(rule) {
    const value = tagFilters.get(String(rule.id)) || '';
    return `<th><span>${esc(rule.name)}</span>
      <select data-tag-filter="${esc(rule.id)}" aria-label="${esc(rule.name)}筛选">
        ${[['', '全部'], ['yes', '是'], ['no', '否']].map(([key, label]) =>
          `<option value="${key}" ${key === value ? 'selected' : ''}>${label}</option>`).join('')}
      </select></th>`;
  }

  function tagCell(value) {
    if (value === true) return '<td class="ap-tag-yes">是</td>';
    if (value === false) return '<td>否</td>';
    return '<td>否 <abbr tabindex="0" title="所需字段缺失或无法解析">ⓘ</abbr></td>';
  }

  let allModelOptions=[];
  function brandOptions(brands){
    const remaining=new Set(brands.filter(Boolean));
    const families=[
      ['苹果',[/^Apple$/i,/^苹果/]],
      ['华为',[/^华为(?:（|\s|$)/,/^HUAWEI$/i,/^Hi nova$/i]],
      ['荣耀',[/^荣耀(?:（|\s|$)/,/^honor$/i]],
      ['小米系',[/^小米(?:（|\s|$)/,/^Redmi$/i]],
      ['vivo 系',[/^vivo$/i,/^iQOO$/i]],
      ['OPPO 系',[/^OPPO$/i,/^一加$/,/^真我(?:（|\s|$)/,/^realme$/i]],
      ['三星',[/^三星(?:（|\s|$)/,/^Samsung$/i]],
    ];
    const groups=families.map(([label,patterns])=>{
      const found=[];
      for(const pattern of patterns) for(const brand of remaining) if(pattern.test(brand)){found.push(brand);remaining.delete(brand);}
      return {label,brands:found};
    }).filter(group=>group.brands.length);
    if(remaining.size)groups.push({label:'其他品牌',brands:[...remaining].sort((a,b)=>a.localeCompare(b,'zh-CN'))});
    brandSelect.setGroups(groups.map(({label, brands}) => ({
      label, items: brands.map(brand => ({value: brand, label: brand})),
    })));
  }
  async function loadOptions(){
    const params = new URLSearchParams({options: 'true', category: categorySelect.value});
    const response=await fetch('/api/v1/coverage-module/model-asset-table?' + params.toString());
    if(!response.ok) return;
    const data=await response.json();allModelOptions=data.options||[];
    brandOptions([...new Set(allModelOptions.map(x=>x.brand))]);refreshModelOptions();
  }
  function refreshModelOptions() {
    const rows = allModelOptions.filter(row => !brandSelect.value || row.brand === brandSelect.value);
    modelSelect.setGroups([{items: rows.map(row => ({value: String(row.model_id), label: row.model}))}]);
  }
  function switchCategory() {
    tagFilters.clear();
    const phone = categorySelect.value === 'phone';
    libraryRoot.hidden = true;
    tableHost.hidden = false;
    brandSelect.hidden = false;
    modelSelect.hidden = false;
    downloadButton.hidden = !phone;
    brandSelect.value = '';
    modelSelect.value = '';
    input.value = '';
    $('apSearchClear', root).hidden = true;
    closeSuggestions();
    refreshModelOptions();
    loadOptions();
    loadModels(true);
  }
  function exportParams() {
    const params = new URLSearchParams();
    const query = input.value.trim();
    if (query) params.set('q', query);
    if (brandSelect.value) params.set('brand', brandSelect.value);
    if (modelSelect.value) params.set('model_id', modelSelect.value);
    return addTagParams(params);
  }
  async function downloadFiltered() {
    if (downloadButton.disabled) return;
    const params = exportParams();
    params.set('count', '1');
    const label = downloadButton.textContent;
    downloadButton.disabled = true;
    downloadButton.textContent = '准备下载…';
    try {
      const response = await fetch('/api/v1/coverage-module/model-asset-download?' + params, {cache: 'no-store'});
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `准备下载失败（${response.status}）`);
      if (!data.files) { toast('当前筛选没有可下载的图片', false); return; }
      const megabytes = (Number(data.bytes || 0) / 1024 / 1024).toFixed(1);
      if (data.files > 200 && !window.confirm(`将下载 ${data.files} 张图片（约 ${megabytes} MB），继续？`)) return;
      params.delete('count');
      const link = document.createElement('a');
      link.href = '/api/v1/coverage-module/model-asset-download?' + params;
      link.download = '';
      document.body.appendChild(link);
      link.click();
      link.remove();
      toast(`开始下载 ${data.files} 张图片（约 ${megabytes} MB）`);
    } catch (error) {
      toast(error.message || '下载失败', false);
    } finally {
      downloadButton.disabled = false;
      downloadButton.textContent = label;
    }
  }
  categorySelect.onchange=switchCategory;
  downloadButton.onclick=downloadFiltered;
  filterHost.querySelector('#apResetFilters').onclick=()=>{brandSelect.value='';modelSelect.value='';input.value='';refreshModelOptions();switchCategory();};

  const tableHost = document.createElement('div');
  tableHost.className = 'ap-model-table';
  libraryRoot.after(tableHost);
  let modelOffset = 0, modelSequence = 0;
  async function loadModels(reset = false) {
    if (reset) modelOffset = 0;
    const sequence = ++modelSequence;
    tableHost.setAttribute('aria-busy', 'true');
    try {
      const params = new URLSearchParams({q: input.value.trim(), brand:brandSelect.value, model_id:modelSelect.value, category: categorySelect.value, offset: modelOffset, limit: 25});
      addTagParams(params);
      const response = await fetch('/api/v1/coverage-module/model-asset-table?' + params.toString(), {cache:'no-store'});
      if (!response.ok) throw new Error('型号表加载失败（' + response.status + '）');
      const data = await response.json();
      if (sequence !== modelSequence) return;
      const rules = data.tag_rules || [];
      const phone = data.category === 'phone';
      // 手机保留全品类 A 图总数（和 A 池口径一致）；非手机显示当前筛选后的图片数。
      const visibleImages = phone ? (data.category_image_total ?? data.image_total) : data.image_total;
      const galleryNote = phone ? '图片读取当前 A 级白底图库' : '图片读取当前已发布白底图库';
      const emptyLabel = phone ? '暂无 A 级图片' : '暂无白底图';
      // 后端给出固定参数列顺序；手机仍按当前页参数动态取列。
      const fields = (data.param_fields && data.param_fields.length)
        ? data.param_fields
        : [...new Set(data.items.flatMap(m => m.model_params.map(p => p.name)))];
      const paramsNote = (data.param_fields && data.param_fields.length && data.params_snapshot_at)
        ? ` · 参数：EJ ${esc(String(data.params_snapshot_at).slice(0, 10))}` : '';
      const countEl = $('apACount', root);
      if (countEl) countEl.textContent = `${fmt(data.total)} 个型号 · ${fmt(visibleImages || 0)} 张白底图`;
      tableHost.innerHTML = `<p>共 ${fmt(data.total)} 个型号 · ${fmt(visibleImages || 0)} 张白底图 · Gaia 数据时间：${esc(data.gaia_snapshot_at || '未知')} · ${galleryNote}${paramsNote}</p><div class="ap-table-scroll"><table><thead><tr>${['型号','品牌','Gaia 标准颜色','已有颜色图片','缺图颜色',...fields].map(x=>`<th>${esc(x)}</th>`).join('')}${rules.map(tagHeading).join('')}</tr></thead><tbody>${data.items.map(m=>`<tr><th>${esc(m.model)}<small>${m.model_id ? 'Gaia ' + esc(m.model_id) : '目录型号 · 未关联 Gaia'}</small></th><td>${esc(m.brand)}</td><td>${esc(m.colors.join('、') || (m.unlinked ? '未关联 Gaia 型号' : 'Gaia 暂无标准颜色'))}</td><td><div class="ap-model-images">${m.images.map(i=>`<a href="${esc(i.file_url)}" target="_blank" rel="noopener"><img src="${esc(i.thumb_url)}" loading="lazy" alt="${esc(m.model+' '+(i.color||'未标色'))}"><span>${esc(i.color || '未标色')}</span></a>`).join('') || emptyLabel}</div></td><td>${esc(m.missing_colors.join('、') || (m.unlinked ? '—' : (m.colors.length ? '全色覆盖' : '待补标准颜色')))}</td>${fields.map(f=>`<td>${m.model_params.filter(p=>p.name===f).map(p=>esc(p.value)).join('<br>') || '—'}</td>`).join('')}${rules.map(rule => tagCell(m.tags?.[rule.id])).join('')}</tr>`).join('')}</tbody></table></div><div class="ap-model-pages"><button class="btn" data-model-prev ${modelOffset===0?'disabled':''}>上一页</button><span>${data.total ? modelOffset+1 : 0}–${Math.min(modelOffset+25,data.total)} / ${fmt(data.total)} 型号</span><button class="btn" data-model-next ${modelOffset+25>=data.total?'disabled':''}>下一页</button></div>`;
      tableHost.querySelectorAll('[data-tag-filter]').forEach(select => {
        select.onchange = () => {
          if (select.value) tagFilters.set(select.dataset.tagFilter, select.value);
          else tagFilters.delete(select.dataset.tagFilter);
          loadModels(true);
        };
      });
      tableHost.querySelector('[data-model-prev]').onclick=()=>{modelOffset=Math.max(0,modelOffset-25);loadModels();};
      tableHost.querySelector('[data-model-next]').onclick=()=>{modelOffset+=25;loadModels();};
    } catch(error) { if(sequence===modelSequence) tableHost.textContent=error.message; }
    finally { if(sequence===modelSequence) tableHost.removeAttribute('aria-busy'); }
  }
  $('apRefresh',root).addEventListener('click',()=>{if(platform.pool==='A')loadModels(true);});
  await loadModels(true);
  await loadOptions();
  function toast(message, ok = true) {
    const el = $('apToast', root); el.textContent = message; el.hidden = false;
    el.style.background = ok ? '#182230' : '#9b3932';
    clearTimeout(platform.toastTimer); platform.toastTimer = setTimeout(() => { el.hidden = true; }, 2800);
  }
  function request(path, options) {
    return requestJson('/api/v1/pool-management' + path, options);
  }
  async function requestJson(path, options) {
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401 || response.status === 403) throw new Error('登录状态已失效，请重新登录后继续');
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `请求失败（${response.status}）`);
    return data;
  }
  function showPool(pool) {
    platform.pool = pool; platform.offset = 0; platform.rows = [];
    root.querySelectorAll('[data-ap-pool]').forEach((button) => {
      const active = button.dataset.apPool === pool;
      button.classList.toggle('active', active); button.setAttribute('aria-selected', String(active));
    });
    $('apRule', root).innerHTML = `<span class="ap-rule-version">图片用途规则 · 业务可讨论修订</span>${RULES[pool]}`;
    $('apViewA', root).hidden = pool !== 'A'; $('apViewOther', root).hidden = pool === 'A';
    $('apSearch', root).placeholder = pool === 'A' ? '输入品牌、型号或颜色，实时查看候选' : '搜索当前池的品牌、型号、颜色或原因';
    closeSuggestions();
    if (pool === 'A') {
      if (platform.poolCounts?.A !== undefined) $('apACount', root).textContent = `${fmt(platform.poolCounts.A)} 条图片—型号关系`;
      else request('/summary').then((summary) => {
        platform.poolCounts = summary.pools;
        $('apACount', root).textContent = `${fmt(summary.pools.A)} 条图片—型号关系`;
      }).catch(() => {});
      loadModels(true);
    }
    else loadPool(true);
  }
  async function loadPool(reset = true) {
    const seq = ++platform.seq;
    if (reset) { platform.offset = 0; platform.rows = []; }
    $('apError', root).hidden = true;
    const q = input.value.trim();
    const params = new URLSearchParams({limit: String(platform.limit), offset: String(platform.offset)});
    if (q) params.set('q', q);
    try {
      const [summary, page] = await Promise.all([
        request('/summary'), request(`/${platform.pool}/items?${params.toString()}`),
      ]);
      if (seq !== platform.seq) return;
      platform.poolCounts = summary.pools;
      for (const pool of ['A', 'B', 'C']) $(`apCount${pool}`, root).textContent = fmt(summary.pools[pool]);
      platform.total = page.total;
      platform.rows = reset ? page.items : platform.rows.concat(page.items);
      $('apACount', root).textContent = `${fmt(platform.total)} 条图片—型号关系`;
      $('apGrid', root).innerHTML = platform.rows.map((item) => `<button class="ap-card" type="button" data-ap-asset="${esc(item.asset_id)}">
        <img src="${esc(item.thumb_url)}" loading="lazy" alt="${esc(item.brand)} ${esc(item.model)}">
        <span class="ap-card-main"><b>${esc(item.brand)} · ${esc(item.model)}</b><small>${esc(item.color || '颜色未标注')} · ${esc(item.width || '?')} × ${esc(item.height || '?')}</small><small>原因：${esc(item.reason || '未记录')}</small><em>${platform.pool} 池${item.legacy ? ' · 历史候选' : ''}</em></span></button>`).join('');
      $('apEmpty', root).hidden = platform.rows.length !== 0;
      $('apMore', root).hidden = platform.rows.length >= page.total;
    } catch (error) {
      if (seq !== platform.seq) return;
      $('apError', root).textContent = error.message || '图片池加载失败'; $('apError', root).hidden = false;
    }
  }
  async function showAsset(id) {
    const item = platform.rows.find((row) => row.asset_id === id); if (!item) return;
    platform.current = item;
    $('apDetailTitle', root).textContent = `${item.brand} · ${item.model}`;
    $('apDetailSub', root).textContent = `${item.pool} 池 · ${item.legacy ? '历史候选关系' : '图片 ID ' + item.asset_id} · Gaia ${item.model_id || '未关联'}`;
    $('apDetailImage', root).src = item.file_url; $('apLightboxImage', root).src = item.file_url; $('apOriginal', root).href = item.file_url;
    $('apDetailBody', root).innerHTML = `<dl class="ap-detail-list">
      <dt>颜色</dt><dd>${esc(item.color || '未标注')}（来源于当前库字段，需结合图片核对）</dd>
      <dt>尺寸 / 格式</dt><dd>${esc(item.width || '?')} × ${esc(item.height || '?')} · ${esc(item.format || '?')}</dd>
      <dt>SHA-256</dt><dd>${esc(item.sha256 || '未记录')}</dd>
      <dt>型号状态</dt><dd>${esc(item.match_status || '未记录')}</dd>
      <dt>图片来源</dt><dd>${esc(item.source_channel || '未记录')}</dd>
      <dt>商品页</dt><dd>${item.product_page_url ? `<a href="${esc(item.product_page_url)}" target="_blank" rel="noopener">打开来源页面</a>` : '未记录'}</dd>
      <dt>当前归池原因</dt><dd>${esc(item.reason || '未记录')}</dd>
      ${item.legacy ? `<dt>历史 Gaia 颜色候选</dt><dd><select id="apLegacyColor"><option value="">选择准确标准色</option>${(item.allowed_colors || []).map((color) => `<option value="${esc(color)}">${esc(color)}</option>`).join('')}</select></dd>` : ''}</dl>`;
    const targets = item.pool === 'A' ? [['B', '移入 B 池'], ['C', '移入 C 池']] : item.pool === 'B' ? [['A', '复核后进入 A 池'], ['C', '确认不可用，移入 C 池']] : [['B', '处理后回 B 池复核']];
    $('apMoveActions', root).innerHTML = targets.map(([pool, text]) => `<button class="btn ${pool === 'C' ? 'danger' : pool === 'A' ? 'primary' : 'ghost'}" type="button" data-ap-target="${pool}">${text}</button>`).join('');
    $('apMoveReason', root).value = '';
    const history = await request(`/assets/${encodeURIComponent(id)}/history`).catch(() => ({events: []}));
    $('apHistory', root).innerHTML = `<h3>调整记录</h3>${history.events.length ? history.events.map((event) => `<p>${esc(event.created_at)} · ${esc(event.from_status)} → ${esc(event.to_status)} · ${esc(event.reviewer_note)}</p>`).join('') : '<p>暂无池子调整记录</p>'}`;
    $('apDrawer', root).hidden = false; $('apDrawerMask', root).hidden = false;
  }
  function closeAsset() { $('apDrawer', root).hidden = true; $('apDrawerMask', root).hidden = true; platform.current = null; }
  async function moveAsset(target, reason, color = '') {
    if (!platform.current || !reason.trim()) { toast('请填写调整原因', false); return; }
    if (target === 'C' && !window.confirm('移入 C 池后会退出 A 池展示，但原图不会删除。继续吗？')) return;
    const result = await request(`/assets/${encodeURIComponent(platform.current.asset_id)}/pool`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({pool: target, reason, color})});
    toast(`${result.from_pool || '图片'} → ${target} 池，原因已记录`); closeAsset(); await loadPool(true);
  }
  function closeSuggestions() { suggestions.hidden = true; input.setAttribute('aria-expanded', 'false'); platform.suggestItems = []; }
  function renderSuggestions(items, query) {
    platform.suggestItems = items;
    if (!items.length) {
      suggestions.innerHTML = `<div class="ap-suggestion"><span>按“${esc(query)}”搜索全部匹配内容</span><small>回车搜索</small></div>`;
    } else {
      suggestions.innerHTML = items.map((item, index) => `<button class="ap-suggestion${index === 0 ? ' active' : ''}" type="button" role="option" aria-selected="${index === 0}" data-ap-suggest="${index}"><span><i class="ap-suggestion-kind">${item.kind}</i>${esc(item.value)}</span><small>${fmt(item.count)} 张</small></button>`).join('');
    }
    suggestions.hidden = false; input.setAttribute('aria-expanded', 'true');
  }
  async function suggest(query) {
    const seq = ++platform.suggestSeq;
    if (!query) { closeSuggestions(); return; }
    if (platform.pool !== 'A') {
      const values = [];
      for (const row of platform.rows) {
        for (const [kind, value, count] of [
          ['品牌', row.brand, 1], ['型号', row.model, 1], ['颜色', row.color, 1],
        ]) {
          if (value && String(value).toLocaleLowerCase().includes(query.toLocaleLowerCase())) values.push({kind, value, count});
        }
      }
      const seen = new Set();
      renderSuggestions(values.filter((item) => {
        const key = `${item.kind}\0${item.value}`; if (seen.has(key)) return false; seen.add(key); return true;
      }).slice(0, 10), query);
      return;
    }
    try {
      const facetsParams = new URLSearchParams({q: query});
      const treeParams = new URLSearchParams({q: query});
      if (categorySelect.value !== 'phone') {
        facetsParams.set('category', categorySelect.value);
        treeParams.set('category', categorySelect.value);
      }
      const [facetsResponse, treeResponse] = await Promise.all([
        fetch('/api/v1/images-facets?' + facetsParams.toString()),
        fetch('/api/v1/brand-tree?' + treeParams.toString()),
      ]);
      if (!facetsResponse.ok || !treeResponse.ok) throw new Error('suggestions unavailable');
      const [facets, tree] = await Promise.all([facetsResponse.json(), treeResponse.json()]);
      if (seq !== platform.suggestSeq || query !== input.value.trim()) return;
      const items = [];
      for (const brand of (facets.brands || [])) items.push({kind: '品牌', value: brand.value, count: brand.count});
      for (const group of (tree.groups || [])) for (const brand of (group.brands || [])) if (brand.count) items.push({kind: '品牌', value: brand.value, count: brand.count});
      const models = facets.models || {};
      for (const item of [...(models.standard || []), ...(models.directory || [])]) items.push({kind: '型号', value: item.value, count: item.count});
      for (const color of (facets.colors || [])) items.push({kind: '颜色', value: color.value, count: color.count});
      const seen = new Set();
      renderSuggestions(items.filter((item) => {
        const key = `${item.kind}\0${item.value}`; if (seen.has(key)) return false; seen.add(key); return true;
      }).slice(0, 10), query);
    } catch (_) {
      if (seq === platform.suggestSeq) renderSuggestions([], query);
    }
  }
  function applySearch(value) {
    input.value = value; $('apSearchClear', root).hidden = !value; closeSuggestions();
    if (platform.pool === 'A') loadModels(true); else loadPool(true);
  }

  root.querySelectorAll('[data-ap-pool]').forEach((button) => button.addEventListener('click', () => showPool(button.dataset.apPool)));
  $('apRefresh', root).addEventListener('click', () => {
    if (platform.pool === 'A') loadModels(true); else loadPool(true);
  });
  let poolSearchTimer, suggestTimer;
  input.addEventListener('input', () => {
    const value = input.value.trim(); $('apSearchClear', root).hidden = !value;
    clearTimeout(poolSearchTimer); clearTimeout(suggestTimer);
    if (platform.pool === 'A') poolSearchTimer = setTimeout(() => loadModels(true), 220);
    else poolSearchTimer = setTimeout(() => loadPool(true), 220);
    suggestTimer = setTimeout(() => suggest(value), 180);
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeSuggestions();
    if (event.key === 'Enter') { event.preventDefault(); const first = platform.suggestItems[0]; applySearch(first?.value || input.value.trim()); }
    if (event.key === 'ArrowDown' && !suggestions.hidden) { event.preventDefault(); suggestions.querySelector('.ap-suggestion')?.focus(); }
  });
  suggestions.addEventListener('click', (event) => {
    const button = event.target.closest('[data-ap-suggest]');
    if (button) applySearch(platform.suggestItems[Number(button.dataset.apSuggest)]?.value || input.value.trim());
  });
  document.addEventListener('click', (event) => { if (!event.target.closest('.ap-search-wrap')) closeSuggestions(); });
  $('apSearchClear', root).addEventListener('click', () => applySearch(''));
  $('apMore', root).addEventListener('click', () => { platform.offset += platform.limit; loadPool(false); });
  $('apGrid', root).addEventListener('click', (event) => { const card = event.target.closest('[data-ap-asset]'); if (card) showAsset(card.dataset.apAsset); });
  $('apEntrySubmit', root).addEventListener('click', async (event) => {
    const button = event.currentTarget, id = $('apEntryId', root).value.trim(), reason = $('apEntryReason', root).value.trim();
    if (!id || !reason) { toast('请填写图片 ID 和录入原因', false); return; }
    button.disabled = true;
    try {
      const response = await fetch('/api/v1/pool-management/assets/' + encodeURIComponent(id) + '/pool', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pool:'B', reason})});
      const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.detail || `录入失败（${response.status}）`);
      $('apEntryId', root).value = ''; $('apEntryReason', root).value = ''; showPool('B'); toast('已录入 B 池并记录原因');
    } catch (error) { toast(error.message || '录入失败', false); } finally { button.disabled = false; }
  });
  $('apMoveActions', root).addEventListener('click', (event) => {
    const button = event.target.closest('[data-ap-target]'); if (!button || platform.busy) return;
    const color = $('apLegacyColor', root)?.value || '';
    if (button.dataset.apTarget === 'A' && platform.current?.legacy && !color) { toast('先选择与图片一致的 Gaia 标准色', false); return; }
    platform.busy = true; button.disabled = true;
    moveAsset(button.dataset.apTarget, $('apMoveReason', root).value, color).catch((error) => toast(error.message || '调整失败', false)).finally(() => { platform.busy = false; });
  });
  $('apClose', root).addEventListener('click', closeAsset); $('apDrawerMask', root).addEventListener('click', closeAsset);
  $('apDetailImage', root).addEventListener('click', () => { $('apLightbox', root).hidden = false; });
  $('apLightboxClose', root).addEventListener('click', () => { $('apLightbox', root).hidden = true; });
  $('apLightbox', root).addEventListener('click', (event) => { if (event.target.id === 'apLightbox') event.currentTarget.hidden = true; });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') { closeSuggestions(); closeAsset(); $('apLightbox', root).hidden = true; } });

  // Keep old deep links working while presenting one unified platform entry.
  const normalizeOldRoute = () => {
    if (['', '#module-error', '#decisions', '#white-gallery', '#library'].includes(location.hash)) history.replaceState(null, '', location.pathname + location.search + '#asset-platform');
  };
  normalizeOldRoute(); window.addEventListener('hashchange', normalizeOldRoute);
  return {activate: async () => {
    hideLegacyEntries();
    const summary = await request('/summary').catch(() => null);
    if (summary) {
      platform.poolCounts = summary.pools;
      for (const pool of ['A', 'B', 'C']) $(`apCount${pool}`, root).textContent = fmt(summary.pools[pool]);
    }
    if (platform.pool === 'A') await loadModels(true);
    else await loadPool(true);
  }};
}
