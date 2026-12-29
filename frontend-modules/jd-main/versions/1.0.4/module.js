export async function mount(root) {
  const $ = (id) => root.querySelector('#' + id);
  const esc = (value) => String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const fmtNum = (n) => Number(n ?? 0).toLocaleString('zh-CN');
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  function fmtTime(iso) {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    }).format(date);
  }
  function bind(id, type, handler) {
    const el = $(id);
    if (el) el.addEventListener(type, handler);
    return el;
  }

  const STATUS = {
    ok: ['已生成', 'ok'], missing: ['未生成', 'missing'], stale: ['待更新', 'stale'],
    failed: ['失败', 'failed'], missing_file: ['文件缺失', 'missing'],
  };
  const state = {
    tab: 'library', templates: [], activeTemplate: null, generating: false, stopGenerate: null,
    preview: null, sheet: null,
    lib: { items: [], total: 0, offset: 0, limit: 48, q: '', busy: false, seq: 0, selected: new Set() },
    gen: {
      items: [], total: 0, offset: 0, limit: 48, q: '', brand: '', status: '',
      stats: null, brands: [], busy: false, seq: 0, selected: new Set(),
    },
  };
  const editor = { template: null, config: null, base: null, modelKey: '' };

  async function api(path, options = {}) {
    const response = await fetch('/api/v1/main-images/jd' + path, {
      credentials: 'same-origin', ...options,
    });
    if (response.status === 401 || response.status === 403) throw new Error('登录状态已失效，请重新登录');
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `请求失败（${response.status}）`);
    return data;
  }

  function findModel(key) {
    return state.lib.items.find((item) => item.key === key)
      || state.gen.items.find((item) => item.key === key) || null;
  }

  function outputThumbSrc(item) {
    if (!item.output_thumb_url) return item.source_thumb_url || '';
    return item.output_thumb_url + '&t=' + encodeURIComponent(item.generated_at || '');
  }

  // ------------------------------------------------------------------ 模板
  async function loadTemplates() {
    const data = await api('/templates');
    state.templates = data.items || [];
    state.activeTemplate = state.templates.find((item) => item.active) || null;
    renderTemplates();
    renderTemplateHint();
    $('jdLibTemplates').textContent = fmtNum(state.templates.length);
  }

  function renderTemplateHint() {
    const active = state.activeTemplate;
    $('jdGenTemplateHint').textContent = active
      ? `当前模板：${active.name} · 第 ${active.revision} 版。改版式或换模板请点「模板管理」。`
      : '还没有模板。点右上角蓝色「模板管理」新建一个模板并拖好版式。';
    $('jdGenTemplates').textContent = state.templates.length
      ? `模板管理（${state.templates.length}）` : '模板管理';
  }

  function templateCardHtml(template) {
    const previewUrl = `/api/v1/main-images/jd/templates/${template.id}/preview-image?rev=${template.revision}&t=${encodeURIComponent(template.updated_at || '')}`;
    return `<article class="jd-template-card ${template.active ? 'is-active' : ''}" data-jd-template-id="${template.id}">
      <div class="jd-template-thumb"><img loading="lazy" src="${esc(previewUrl)}" alt="${esc(template.name)} 模板效果"></div>
      <div class="jd-template-meta">
        <b>${esc(template.name)}</b>
        <small>第 ${fmtNum(template.revision)} 版 · ${template.active ? '当前使用' : '未使用'}</small>
        <small>更新 ${esc(fmtTime(template.updated_at))}</small>
      </div>
      <div class="jd-template-actions">
        ${template.active ? '' : `<button class="btn ghost jd-btn-sm" type="button" data-jd-template-activate="${template.id}">设为当前</button>`}
        <button class="btn ghost jd-btn-sm" type="button" data-jd-template-edit="${template.id}">编辑版式</button>
        <button class="btn ghost jd-btn-sm" type="button" data-jd-template-rename="${template.id}">重命名</button>
        <button class="btn ghost jd-btn-sm jd-danger" type="button" data-jd-template-delete="${template.id}">删除</button>
      </div>
    </article>`;
  }

  function renderTemplates() {
    const host = $('jdTemplateList');
    host.innerHTML = state.templates.length
      ? state.templates.map(templateCardHtml).join('')
      : '<p class="muted">还没有模板。先给模板起个名字，新建后进入版式编辑。</p>';
  }

  async function refreshTemplatesAndModels() {
    await loadTemplates();
    await loadModels(true);
  }

  async function createTemplate() {
    const button = $('jdTemplateCreate');
    const file = $('jdTemplateFile').files?.[0];
    const form = new FormData();
    form.append('name', $('jdTemplateName').value.trim() || '京东笔记本模板');
    if (file) form.append('file', file);
    button.disabled = true;
    $('jdTemplateStatus').textContent = '正在新建模板…';
    try {
      const response = await fetch('/api/v1/main-images/jd/templates', {
        method: 'POST', credentials: 'same-origin', body: form,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `新建模板失败（${response.status}）`);
      $('jdTemplateName').value = '';
      $('jdTemplateFile').value = '';
      $('jdTemplateFileName').textContent = '未选择文件';
      await refreshTemplatesAndModels();
      $('jdTemplateStatus').textContent = `已新建模板「${data.name}」，现在编辑版式`;
      await openLayoutEditor(data.id);
    } catch (error) {
      $('jdTemplateStatus').textContent = error.message || '新建模板失败';
    } finally {
      button.disabled = false;
    }
  }

  async function activateTemplate(id) {
    try {
      await api(`/templates/${id}/activate`, { method: 'POST' });
      await refreshTemplatesAndModels();
      $('jdTemplateStatus').textContent = '已设为当前模板，旧模板生成的主图会标成「待更新」';
    } catch (error) {
      $('jdTemplateStatus').textContent = error.message || '切换模板失败';
    }
  }

  async function deleteTemplate(id) {
    const template = state.templates.find((item) => item.id === id);
    if (!template) return;
    if (!window.confirm(`删除模板「${template.name}」？已经生成的主图不会被删除。`)) return;
    try {
      await api(`/templates/${id}/delete`, { method: 'POST' });
      await refreshTemplatesAndModels();
      $('jdTemplateStatus').textContent = '模板已删除';
    } catch (error) {
      $('jdTemplateStatus').textContent = error.message || '删除模板失败';
    }
  }

  async function renameTemplate(id) {
    const template = state.templates.find((item) => item.id === id);
    if (!template) return;
    const input = window.prompt('给模板起个新名字', template.name);
    if (input === null) return;
    const name = input.trim();
    if (!name) { window.alert('模板名称不能为空'); return; }
    if (name === template.name) return;
    try {
      await api(`/templates/${id}/rename`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
      await loadTemplates();
      $('jdTemplateStatus').textContent = `已把模板重命名为「${name}」`;
    } catch (error) {
      $('jdTemplateStatus').textContent = error.message || '重命名失败';
    }
  }

  // ------------------------------------------------------------------ 主图库
  function renderLibraryGrid() {
    const host = $('jdLibGrid');
    host.innerHTML = state.lib.items.map((item) => {
      const checked = state.lib.selected.has(item.key);
      const st = STATUS[item.status] || ['未知', ''];
      return `<article class="jd-card ${checked ? 'is-selected' : ''}" data-jd-key="${esc(item.key)}">
        <button type="button" class="jd-card-check" data-jd-select="${esc(item.key)}" aria-pressed="${checked}" aria-label="选择 ${esc(item.model_name)}">${checked ? '✓' : ''}</button>
        <button type="button" class="jd-card-thumb" data-jd-open-preview="${esc(item.key)}"><img loading="lazy" src="${esc(outputThumbSrc(item))}" alt="${esc(item.model_name)}"></button>
        <div class="jd-card-body">
          <b title="${esc(item.model_name)}">${esc(item.model_name)}</b>
          <small>${esc(item.brand)} · <span class="jd-badge ${st[1]}">${st[0]}</span></small>
          ${item.generated_at ? `<small>${esc(fmtTime(item.generated_at))}</small>` : ''}
          <div class="jd-card-actions"><button class="jd-card-delete" type="button" data-jd-delete="${esc(item.key)}" title="删除这张主图（图片文件也删除，可重新生成）">删除</button></div>
        </div>
      </article>`;
    }).join('');
  }

  function updateLibSelectionUI() {
    const n = state.lib.selected.size;
    $('jdLibSelected').textContent = fmtNum(n);
    $('jdLibSelectionInfo').textContent = `已选 ${fmtNum(n)} 张`;
    $('jdLibDownload').disabled = n === 0;
  }

  async function loadLibrary(reset = true) {
    const lib = state.lib;
    if (reset) {
      lib.seq += 1;
      lib.items = [];
      lib.offset = 0;
      renderLibraryGrid();
    }
    const seq = lib.seq;
    lib.busy = true;
    try {
      const params = new URLSearchParams({
        generated: '1', limit: String(lib.limit), offset: String(lib.offset),
      });
      if (lib.q) params.set('q', lib.q);
      const data = await api('/models?' + params.toString());
      if (seq !== lib.seq) return;
      lib.items = reset ? (data.items || []) : lib.items.concat(data.items || []);
      lib.total = data.total;
      lib.offset += (data.items || []).length;
      const stats = data.stats || {};
      $('jdLibTotal').textContent = fmtNum((stats.ok || 0) + (stats.stale || 0));
      renderLibraryGrid();
      $('jdLibEmpty').hidden = lib.total > 0;
      if (!lib.total) {
        $('jdLibEmpty').textContent = lib.q
          ? '没有找到符合条件的京东主图' : '还没有京东主图，去「主图生成」做一个模板后生成吧。';
      }
      $('jdLibMore').hidden = lib.offset >= lib.total;
      updateLibSelectionUI();
    } catch (error) {
      $('jdLibEmpty').textContent = error.message || '读取主图库失败';
      $('jdLibEmpty').hidden = false;
    } finally {
      if (seq === lib.seq) lib.busy = false;
    }
  }

  async function refreshLibrary() {
    try {
      await loadTemplates();
      await loadLibrary(true);
    } catch (error) {
      $('jdLibEmpty').textContent = error.message || '读取主图库失败';
      $('jdLibEmpty').hidden = false;
    }
  }

  async function downloadSelected(keys, button) {
    if (!keys.length) return;
    const previous = button.disabled;
    button.disabled = true;
    try {
      const response = await fetch('/api/v1/main-images/jd/download-selected', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_keys: keys }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || `下载失败（${response.status}）`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = '京东主图.zip';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) {
      window.alert(error.message || '下载失败');
    } finally {
      button.disabled = previous && button.id !== 'jdLibDownload';
      updateLibSelectionUI();
    }
  }

  // ------------------------------------------------------------------ 主图生成：型号列表
  function renderGenStats() {
    const stats = state.gen.stats || {};
    $('jdGenTotal').textContent = fmtNum(stats.total || 0);
    $('jdGenOk').textContent = fmtNum(stats.ok || 0);
    $('jdGenMissing').textContent = fmtNum(stats.missing || 0);
    $('jdGenStale').textContent = fmtNum(stats.stale || 0);
    $('jdGenFailed').textContent = fmtNum(stats.failed || 0);
  }

  function updateBrandOptions() {
    const select = $('jdGenBrand');
    const brands = state.gen.brands || [];
    select.innerHTML = '<option value="">全部品牌</option>' + brands.map((item) =>
      `<option value="${esc(item.brand)}">${esc(item.brand)}（${fmtNum(item.count)}）</option>`).join('');
    if (brands.some((item) => item.brand === state.gen.brand)) select.value = state.gen.brand;
    else { select.value = ''; state.gen.brand = ''; }
  }

  function genCardHtml(item) {
    const checked = state.gen.selected.has(item.key);
    const st = STATUS[item.status] || ['未知', ''];
    const hasOutput = !!item.output_thumb_url;
    const thumb = hasOutput ? outputThumbSrc(item) : item.source_thumb_url;
    return `<article class="jd-model-card ${checked ? 'is-selected' : ''}" data-jd-key="${esc(item.key)}">
      <label class="jd-model-check"><input type="checkbox" data-jd-gen-select="${esc(item.key)}" ${checked ? 'checked' : ''} aria-label="选择 ${esc(item.model_name)}"></label>
      <button class="jd-model-thumb ${hasOutput ? '' : 'plain'}" type="button" ${hasOutput ? `data-jd-gen-open="${esc(item.key)}"` : 'disabled'} title="${hasOutput ? '查看已生成主图' : '白底源图'}"><img loading="lazy" src="${esc(thumb)}" alt="${esc(item.model_name)}"></button>
      <div class="jd-model-info">
        <b title="${esc(item.model_name)}">${esc(item.model_name)}</b>
        <small>${esc(item.brand)}${item.color ? ' · ' + esc(item.color) : ''}${item.quality ? ' · ' + esc(item.quality) + ' 级白底' : ''}</small>
        <div class="jd-model-state"><span class="jd-badge ${st[1]}">${st[0]}</span>${item.generated_at ? `<small>${esc(fmtTime(item.generated_at))}</small>` : ''}${item.status === 'failed' && item.error ? `<small title="${esc(item.error)}">${esc(String(item.error).slice(0, 40))}</small>` : ''}</div>
      </div>
      <div class="jd-model-actions"><button class="btn ghost jd-btn-sm" type="button" data-jd-gen="${esc(item.key)}">${item.status === 'ok' ? '重新生成' : '生成'}</button></div>
    </article>`;
  }

  function renderGenGrid() {
    $('jdGenList').innerHTML = state.gen.items.map(genCardHtml).join('');
  }

  function updateGenSelectionUI() {
    const n = state.gen.selected.size;
    $('jdGenSelectionInfo').textContent = `已选 ${fmtNum(n)} 个`;
    const button = $('jdGenGenerateSelected');
    button.textContent = `生成选中（${fmtNum(n)}）`;
    button.disabled = n === 0 || state.generating;
  }

  async function loadModels(reset = true) {
    const gen = state.gen;
    if (reset) {
      gen.seq += 1;
      gen.items = [];
      gen.offset = 0;
      renderGenGrid();
    }
    const seq = gen.seq;
    gen.busy = true;
    try {
      const params = new URLSearchParams({ limit: String(gen.limit), offset: String(gen.offset) });
      if (gen.q) params.set('q', gen.q);
      if (gen.brand) params.set('brand', gen.brand);
      if (gen.status) params.set('status', gen.status);
      const data = await api('/models?' + params.toString());
      if (seq !== gen.seq) return;
      gen.items = reset ? (data.items || []) : gen.items.concat(data.items || []);
      gen.total = data.total;
      gen.stats = data.stats || {};
      gen.brands = data.brands || [];
      gen.offset += (data.items || []).length;
      state.activeTemplate = data.active_template || null;
      if (reset) updateBrandOptions();
      renderGenGrid();
      renderGenStats();
      renderTemplateHint();
      $('jdGenLoaded').textContent = `已加载 ${fmtNum(gen.items.length)} / ${fmtNum(gen.total)} 个型号`;
      $('jdGenMore').hidden = gen.offset >= gen.total;
      $('jdGenEmpty').hidden = gen.total > 0;
      $('jdGenEmpty').textContent = '没有符合条件的型号';
      updateGenSelectionUI();
    } catch (error) {
      $('jdGenEmpty').textContent = error.message || '读取型号失败';
      $('jdGenEmpty').hidden = false;
    } finally {
      if (seq === gen.seq) gen.busy = false;
    }
  }

  async function refreshGenerate() {
    try {
      await loadTemplates();
      await loadModels(true);
    } catch (error) {
      $('jdGenEmpty').textContent = error.message || '读取型号失败';
      $('jdGenEmpty').hidden = false;
    }
  }

  async function selectAllFiltered() {
    try {
      const gen = state.gen;
      const params = new URLSearchParams({ limit: '5000', offset: '0' });
      if (gen.q) params.set('q', gen.q);
      if (gen.brand) params.set('brand', gen.brand);
      if (gen.status) params.set('status', gen.status);
      const data = await api('/models?' + params.toString());
      state.gen.selected = new Set((data.items || []).map((item) => item.key));
      renderGenGrid();
      updateGenSelectionUI();
    } catch (error) {
      window.alert(error.message || '全选失败');
    }
  }

  function setGeneratingUI(on) {
    state.generating = on;
    $('jdGenProgress').hidden = !on && !$('jdGenProgressText').textContent;
    $('jdGenGenerateSelected').disabled = on || state.gen.selected.size === 0;
    $('jdGenProgressStop').disabled = !on;
  }

  async function runGeneration(keys) {
    if (state.generating) return;
    if (!state.activeTemplate) {
      window.alert('还没有模板。请先在「模板管理」里新建模板并保存版式。');
      return;
    }
    const unique = [...new Set(keys)].filter(Boolean);
    if (!unique.length) return;
    state.stopGenerate = null;
    setGeneratingUI(true);
    $('jdGenProgress').hidden = false;
    $('jdGenProgressBar').style.width = '0%';
    let ok = 0;
    let failed = 0;
    let skipped = 0;
    let processed = 0;
    let lastError = '';
    for (let index = 0; index < unique.length; index += 1) {
      if (state.stopGenerate) break;
      const key = unique[index];
      const item = findModel(key);
      $('jdGenProgressText').textContent = `正在生成 ${index + 1}/${unique.length}：${item?.model_name || key}`;
      $('jdGenProgressBar').style.width = `${Math.round((index / unique.length) * 100)}%`;
      try {
        const data = await api('/generate', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model_key: key }),
        });
        processed += 1;
        if (data.status === 'ok') {
          if (data.skipped) skipped += 1; else ok += 1;
        } else { failed += 1; lastError = data.error || lastError; }
      } catch (error) {
        processed += 1;
        failed += 1;
        lastError = error.message || lastError;
        console.warn('京东主图生成失败', key, error);
      }
    }
    $('jdGenProgressBar').style.width = '100%';
    const errorTail = failed && lastError ? ` · 最近错误：${lastError.slice(0, 120)}` : '';
    $('jdGenProgressText').textContent = (state.stopGenerate
      ? `已停止：成功 ${ok}，跳过 ${skipped}，失败 ${failed}`
      : `完成：成功 ${ok}，跳过 ${skipped}，失败 ${failed}`) + errorTail;
    state.stopGenerate = null;
    setGeneratingUI(false);
    await loadModels(true);
    if (state.tab === 'library') await loadLibrary(true);
    const hideTimer = setTimeout(() => {
      if (!state.generating) $('jdGenProgress').hidden = true;
    }, 6000);
    if (typeof hideTimer === 'object' && hideTimer?.unref) hideTimer.unref();
    if (failed > 0) console.warn(`京东主图生成失败 ${failed} 个（共尝试 ${processed} 个）`);
  }

  // ------------------------------------------------------------------ 预览弹窗
  function openPreview(key) {
    const item = findModel(key);
    if (!item || !item.output_url) return;
    state.preview = { key };
    $('jdPreviewTitle').textContent = item.model_name || '';
    $('jdPreviewMeta').textContent = [item.brand, (STATUS[item.status] || [''])[0]]
      .filter(Boolean).join(' · ');
    $('jdPreviewImage').src = `/api/v1/main-images/jd/output?model_key=${encodeURIComponent(key)}&t=${Date.now()}`;
    $('jdPreviewDownload').href = `/api/v1/main-images/jd/output?model_key=${encodeURIComponent(key)}&download=1`;
    $('jdPreviewStatus').textContent = '';
    $('jdPreviewRegenerate').disabled = false;
    $('jdPreviewModal').hidden = false;
  }

  function closePreview() {
    state.preview = null;
    $('jdPreviewModal').hidden = true;
    $('jdPreviewImage').removeAttribute('src');
  }

  async function regeneratePreview() {
    if (!state.preview || state.generating) return;
    const key = state.preview.key;
    $('jdPreviewStatus').textContent = '正在用当前模板重新生成…';
    $('jdPreviewRegenerate').disabled = true;
    try {
      await runGeneration([key]);
      $('jdPreviewStatus').textContent = '已用当前模板重新生成';
      $('jdPreviewImage').src = `/api/v1/main-images/jd/output?model_key=${encodeURIComponent(key)}&t=${Date.now()}`;
    } catch (error) {
      $('jdPreviewStatus').textContent = error.message || '生成失败';
    } finally {
      $('jdPreviewRegenerate').disabled = false;
    }
  }

  async function deleteGenerated(key) {
    if (state.generating) { window.alert('正在生成中，请等生成结束后再删除'); return; }
    const item = findModel(key);
    const name = item?.model_name || key;
    if (!window.confirm(`确定删除「${name}」这张京东主图？\n会同时删除图片文件，该型号回到「未生成」，可以重新生成。`)) return;
    try {
      await api('/output/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_key: key }),
      });
      state.lib.selected.delete(key);
      state.gen.selected.delete(key);
      if (state.preview && state.preview.key === key) closePreview();
      if (state.tab === 'library') await loadLibrary(true);
      else await loadModels(true);
    } catch (error) {
      window.alert(error.message || '删除失败');
    }
  }

  // ------------------------------------------------------------------ 型号表格导入
  function collectSheetChosen() {
    const data = state.sheet;
    const keys = new Set();
    if (!data) return keys;
    data.rows.forEach((row, index) => {
      if (row.status === 'matched' && row.matches[0]) {
        const box = root.querySelector(`[data-jd-sheet-match="${index}"]`);
        if (box && box.checked) keys.add(row.matches[0].key);
      } else if (row.status === 'ambiguous') {
        const select = root.querySelector(`[data-jd-sheet-choose="${index}"]`);
        if (select && select.value) keys.add(select.value);
      }
    });
    return keys;
  }

  function updateSheetChosenUI() {
    if (!state.sheet) return;
    const keys = collectSheetChosen();
    $('jdSheetApply').textContent = `加入已选（${fmtNum(keys.size)}）`;
    $('jdSheetApply').disabled = keys.size === 0;
    const willAdd = $('jdSheetWillAdd');
    if (willAdd) willAdd.textContent = fmtNum(keys.size);
  }

  function sheetRowHtml(row, index) {
    const orig = `<div class="jd-sheet-orig"><small>第 ${row.row} 行</small> · ${esc(row.brand || '未填品牌')}${row.series ? ' / ' + esc(row.series) : ''} / <b>${esc(row.model)}</b></div>`;
    if (row.status === 'matched' && row.matches.length === 1) {
      const match = row.matches[0];
      return `<article class="jd-sheet-row matched">${orig}
        <label class="jd-sheet-match"><input type="checkbox" data-jd-sheet-match="${index}" checked><span>→ <b>${esc(match.model_name)}</b></span></label></article>`;
    }
    if (row.status === 'ambiguous') {
      const options = row.matches.map((match) =>
        `<option value="${esc(match.key)}">${esc(match.model_name)}</option>`).join('');
      const note = row.matches_truncated
        ? `<div class="jd-sheet-candidate-note">只列出前 ${fmtNum(row.matches.length)} 个，共 ${fmtNum(row.candidate_count)} 个候选</div>` : '';
      return `<article class="jd-sheet-row ambiguous">${orig}
        <select data-jd-sheet-choose="${index}" aria-label="第 ${row.row} 行的候选型号">
          <option value="">请选择（有 ${fmtNum(row.candidate_count)} 个候选）</option>${options}
        </select>${note}</article>`;
    }
    return `<article class="jd-sheet-row unmatched">${orig}
      <div class="jd-sheet-unmatched">没有匹配到当前京东主图型号池里的型号；可以回原表改一下再上传，或关闭后手动搜索。</div></article>`;
  }

  function renderSheetResult() {
    const data = state.sheet;
    if (!data) return;
    const s = data.summary || {};
    $('jdSheetSummary').innerHTML =
      `<div><b>${esc(data.file_name || '型号表格')}</b></div>` +
      `<div>共读取 ${fmtNum(s.total_rows)} 行（${fmtNum(s.unique_models)} 个不同型号${s.duplicate_rows ? '，重复 ' + fmtNum(s.duplicate_rows) + ' 行' : ''}）：` +
      `<b>自动匹配 ${fmtNum(s.matched)}</b> · <b>需确认 ${fmtNum(s.ambiguous)}</b> · <b>没找到 ${fmtNum(s.unmatched)}</b>。当前京东主图型号池 ${fmtNum(s.pool_total)} 个型号。</div>` +
      `<div>本次将加入 <b id="jdSheetWillAdd">0</b> 个型号到已选（当前已选 ${fmtNum(state.gen.selected.size)} 个）。</div>`;

    const groups = { ambiguous: [], unmatched: [], matched: [] };
    data.rows.forEach((row, index) => {
      (groups[row.status] || groups.unmatched).push([row, index]);
    });
    const meta = {
      ambiguous: ['需确认', '每个请从下拉选一个候选，不选不会加入'],
      unmatched: ['没匹配到', '不会加入已选'],
      matched: ['自动匹配', '已默认勾选，可取消'],
    };
    const sections = ['ambiguous', 'unmatched', 'matched'].map((key) => {
      const items = groups[key];
      if (!items.length) return '';
      const open = key === 'matched' ? '' : ' open';
      return `<details class="jd-sheet-group"${open}><summary><b>${meta[key][0]}（${fmtNum(items.length)}）</b>` +
        `<span class="muted">${meta[key][1]}</span></summary>` +
        `<div class="jd-sheet-group-body">${items.map(([row, index]) => sheetRowHtml(row, index)).join('')}</div></details>`;
    }).join('');
    $('jdSheetList').innerHTML = sections;
    updateSheetChosenUI();
  }

  function resetSheetImport() {
    state.sheet = null;
    $('jdSheetResult').hidden = true;
    $('jdSheetDrop').hidden = false;
    $('jdSheetList').replaceChildren();
    $('jdSheetSummary').textContent = '';
    const message = $('jdSheetMessage');
    message.hidden = true;
    message.className = 'muted';
    message.textContent = '';
    $('jdSheetStatus').textContent = '';
    $('jdSheetFile').value = '';
    $('jdSheetApply').disabled = true;
    $('jdSheetApply').textContent = '加入已选（0）';
  }

  function closeSheetModal() {
    $('jdSheetModal').hidden = true;
  }

  function openSheetModal() {
    if (!state.sheet) resetSheetImport();
    $('jdSheetModal').hidden = false;
  }

  async function loadSheetFile(file) {
    if (!file) return;
    const message = $('jdSheetMessage');
    state.sheet = null;
    $('jdSheetResult').hidden = true;
    $('jdSheetDrop').hidden = true;
    message.hidden = false;
    message.className = 'muted';
    message.textContent = `正在解析「${file.name}」…`;
    $('jdSheetStatus').textContent = '';
    try {
      const form = new FormData();
      form.append('file', file, file.name || 'models');
      const data = await api('/sheet-import/preview', { method: 'POST', body: form });
      state.sheet = data;
      message.hidden = true;
      $('jdSheetDrop').hidden = true;
      $('jdSheetResult').hidden = false;
      renderSheetResult();
    } catch (error) {
      state.sheet = null;
      $('jdSheetResult').hidden = true;
      $('jdSheetDrop').hidden = false;
      message.hidden = false;
      message.className = 'jd-sheet-error';
      message.textContent = error.message || '表格解析失败';
    } finally {
      try { $('jdSheetFile').value = ''; } catch (error) { /* ignore */ }
    }
  }

  function applySheetSelection() {
    if (!state.sheet) return;
    const keys = [...collectSheetChosen()];
    if (!keys.length) return;
    const fileName = state.sheet.file_name || '表格';
    let added = 0;
    for (const key of keys) {
      if (!state.gen.selected.has(key)) { state.gen.selected.add(key); added += 1; }
    }
    closeSheetModal();
    renderGenGrid();
    updateGenSelectionUI();
    window.alert(`已从「${fileName}」加入 ${fmtNum(added)} 个型号到已选（去重后 ${fmtNum(keys.length)} 个，现有已选 ${fmtNum(state.gen.selected.size)} 个）。\n点「生成选中」开始生成。`);
    resetSheetImport();
  }

  // ------------------------------------------------------------------ 版式编辑器
  function editorMetrics() {
    const stage = $('jdLayoutStage');
    const rect = stage.getBoundingClientRect();
    return { stage, rect, unit: 1080 / Math.max(1, rect.width) };
  }

  function editorModelName() {
    const select = $('jdLayoutModel');
    return select?.selectedOptions?.[0]?.textContent || editor.modelKey || '型号';
  }

  function hideEditorExact() {
    const exact = $('jdLayoutExact');
    if (exact.hidden) return;
    if (exact.src && exact.src.startsWith('blob:')) URL.revokeObjectURL(exact.src);
    exact.removeAttribute('src');
    exact.hidden = true;
    $('jdLayoutExactBtn').hidden = false;
    $('jdLayoutBackEdit').hidden = true;
  }

  function renderEditor() {
    const cfg = editor.config;
    if (!cfg) return;
    hideEditorExact();
    const rect = editorMetrics().rect;
    const product = cfg.product_image || {};
    const text = cfg.product_name || {};
    const wrap = $('jdLayoutProductWrap');
    const productX = clamp(Number(product.center_x) || 540, 0, 1080);
    const productY = clamp(Number(product.center_y) || 560, 0, 1080);
    const maxWidth = clamp(Number(product.max_width) || 600, 40, 1080);
    const maxHeight = clamp(Number(product.max_height) || 520, 40, 1080);
    wrap.style.left = `${productX / 10.8}%`;
    wrap.style.top = `${productY / 10.8}%`;
    wrap.style.width = `${maxWidth / 10.8}%`;
    wrap.style.height = `${maxHeight / 10.8}%`;
    const image = $('jdLayoutProduct');
    if (image?.naturalWidth && image.naturalHeight) {
      const boxW = rect.width * maxWidth / 1080;
      const boxH = rect.height * maxHeight / 1080;
      const scale = Math.min(boxW / image.naturalWidth, boxH / image.naturalHeight);
      image.style.width = `${image.naturalWidth * scale}px`;
      image.style.height = `${image.naturalHeight * scale}px`;
    }

    const textX = clamp(Number(text.center_x) || 540, 0, 1080);
    const textY = clamp(Number(text.center_y) || 130, 0, 1080);
    const node = $('jdLayoutText');
    const value = String(text.text || '').trim() || editorModelName();
    const basePx = Math.max(10, (Number(text.font_size) || 56) / 1080 * rect.width);
    const maxPx = Math.max(10, (Number(text.max_width) || 900) / 1080 * rect.width);
    let fontPx = basePx;
    try {
      const canvas = document.createElement('canvas');
      const context = canvas.getContext('2d');
      if (context) {
        context.font = `400 ${basePx}px JdMainImageFont, "Noto Sans CJK SC", "PingFang SC", sans-serif`;
        const measured = context.measureText(value).width;
        if (measured > maxPx) fontPx = Math.max(10, basePx * maxPx / measured);
      }
    } catch (error) { /* 量字失败时保留原字号 */ }
    node.style.left = `${textX / 10.8}%`;
    node.style.top = `${textY / 10.8}%`;
    node.style.fontSize = `${fontPx}px`;
    node.style.color = text.color || '#1a1a1a';
    node.style.fontWeight = '400';
    node.style.webkitTextStrokeWidth = text.bold === false ? '0' : `${Math.max(0, rect.width / 1080)}px`;
    node.style.webkitTextStrokeColor = text.color || '#1a1a1a';
    node.style.maxWidth = `${Math.max(10, Math.min(100, (Number(text.max_width) || 900) / 10.8))}%`;
    node.textContent = value;
  }

  function loadLayoutProduct() {
    const select = $('jdLayoutModel');
    const key = select.value || editor.modelKey;
    if (!key) {
      $('jdLayoutStatus').textContent = '没有可预览的型号';
      return;
    }
    editor.modelKey = key;
    $('jdLayoutStatus').textContent = '正在读取商品图…';
    const image = $('jdLayoutProduct');
    image.onload = () => {
      $('jdLayoutStatus').textContent = '';
      renderEditor();
    };
    image.onerror = () => {
      $('jdLayoutStatus').textContent = '该型号没有可用的商品图';
    };
    image.src = `/api/v1/main-images/jd/product-cutout?model_key=${encodeURIComponent(key)}&t=${Date.now()}`;
    renderEditor();
  }

  async function populateEditorModels() {
    let items = state.gen.items || [];
    if (!items.length) {
      const data = await api('/models?limit=100');
      items = data.items || [];
    }
    const select = $('jdLayoutModel');
    select.innerHTML = items.map((item) =>
      `<option value="${esc(item.key)}">${esc(item.model_name)}</option>`).join('');
    if (editor.modelKey && items.some((item) => item.key === editor.modelKey)) {
      select.value = editor.modelKey;
    }
    editor.modelKey = select.value || '';
  }

  async function openLayoutEditor(templateId) {
    const template = state.templates.find((item) => item.id === Number(templateId));
    if (!template) return;
    const cfg = JSON.parse(JSON.stringify(template.config || {}));
    cfg.product_image = {
      center_x: 540, center_y: 560, max_width: 600, max_height: 520,
      fit_mode: 'contain', auto_crop_square: false, ...(cfg.product_image || {}),
    };
    cfg.product_name = {
      center_x: 540, center_y: 130, font_size: 56, color: '#1a1a1a', max_width: 900,
      align: 'center', auto_shrink: true, bold: true, text: '',
      ...(cfg.product_name || {}),
    };
    editor.template = template;
    editor.config = cfg;
    editor.base = JSON.parse(JSON.stringify(cfg));
    $('jdLayoutTitle').textContent = `编辑版式 · ${template.name} · 第 ${template.revision} 版`;
    const hasBackground = !!template.image_url;
    $('jdLayoutTemplate').hidden = !hasBackground;
    if (hasBackground) {
      $('jdLayoutTemplate').src = `${template.image_url}?t=${encodeURIComponent(template.updated_at || '')}`;
    } else {
      $('jdLayoutTemplate').removeAttribute('src');
    }
    $('jdLayoutStage').classList.toggle('is-white', !hasBackground);
    $('jdLayoutFont').value = String(cfg.product_name.font_size || 56);
    $('jdLayoutFontValue').textContent = String(cfg.product_name.font_size || 56);
    $('jdLayoutScale').value = '100';
    $('jdLayoutScaleValue').textContent = '100%';
    $('jdLayoutTextInput').value = cfg.product_name.text || '';
    $('jdLayoutStatus').textContent = '';
    hideEditorExact();
    $('jdLayoutModal').hidden = false;
    document.body.classList.add('jd-layout-open');
    try {
      await populateEditorModels();
      loadLayoutProduct();
    } catch (error) {
      $('jdLayoutStatus').textContent = error.message || '读取型号失败';
    }
    requestAnimationFrame(() => {
      if (!$('jdLayoutModal').hidden && editor.config) renderEditor();
    });
    setTimeout(() => {
      if (!$('jdLayoutModal').hidden && editor.config) renderEditor();
    }, 150);
  }

  function closeLayoutEditor() {
    hideEditorExact();
    $('jdLayoutModal').hidden = true;
    $('jdLayoutProduct').removeAttribute('src');
    $('jdLayoutTemplate').removeAttribute('src');
    document.body.classList.remove('jd-layout-open');
    editor.template = null;
    editor.config = null;
    editor.base = null;
  }

  async function saveEditor() {
    const template = editor.template;
    const cfg = editor.config;
    if (!template || !cfg) return;
    const button = $('jdLayoutSave');
    button.disabled = true;
    $('jdLayoutStatus').textContent = '正在保存模板…';
    try {
      const data = await api(`/templates/${template.id}/config`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          product_image: cfg.product_image, product_name: cfg.product_name,
        }),
      });
      closeLayoutEditor();
      await refreshTemplatesAndModels();
      $('jdTemplateStatus').textContent = `已保存「${data.name}」第 ${data.revision} 版；之前生成的主图会标成「待更新」。`;
    } catch (error) {
      $('jdLayoutStatus').textContent = error.message || '保存失败';
    } finally {
      button.disabled = false;
    }
  }

  async function showEditorExact() {
    if (!editor.config || !editor.template) return;
    $('jdLayoutStatus').textContent = '正在生成最终效果…';
    try {
      const response = await fetch('/api/v1/main-images/jd/preview-config', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model_key: editor.modelKey, template_id: editor.template.id, config: editor.config,
        }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || `生成预览失败（${response.status}）`);
      }
      const blob = await response.blob();
      const exact = $('jdLayoutExact');
      if (exact.src && exact.src.startsWith('blob:')) URL.revokeObjectURL(exact.src);
      exact.src = URL.createObjectURL(blob);
      exact.hidden = false;
      $('jdLayoutExactBtn').hidden = true;
      $('jdLayoutBackEdit').hidden = false;
      $('jdLayoutStatus').textContent = '这是服务端生成的最终效果，与正式生成使用同一个模板';
    } catch (error) {
      $('jdLayoutStatus').textContent = error.message || '生成最终效果失败';
    }
  }

  function bindEditorDrag() {
    for (const [id, kind] of [['jdLayoutProductWrap', 'product'], ['jdLayoutText', 'text']]) {
      const node = $(id);
      if (!node) continue;
      node.style.touchAction = 'none';
      node.addEventListener('pointerdown', (event) => {
        if (event.button !== 0 || $('jdLayoutModal').hidden || !editor.config) return;
        if (!$('jdLayoutExact').hidden) return;
        event.preventDefault();
        const cfg = editor.config[kind === 'product' ? 'product_image' : 'product_name'];
        if (!cfg) return;
        const rect = editorMetrics().rect;
        const start = {
          x: event.clientX, y: event.clientY,
          cx: Number(cfg.center_x) || 540, cy: Number(cfg.center_y) || 540,
        };
        let frame = 0;
        const move = (moveEvent) => {
          const dx = (moveEvent.clientX - start.x) * 1080 / Math.max(1, rect.width);
          const dy = (moveEvent.clientY - start.y) * 1080 / Math.max(1, rect.height);
          cfg.center_x = Math.max(0, Math.min(1080, Math.round(start.cx + dx)));
          cfg.center_y = Math.max(0, Math.min(1080, Math.round(start.cy + dy)));
          if (!frame) {
            frame = requestAnimationFrame(() => {
              frame = 0;
              if (editor.config) renderEditor();
            });
          }
        };
        const finish = () => {
          window.removeEventListener('pointermove', move);
          window.removeEventListener('pointerup', finish);
          window.removeEventListener('pointercancel', finish);
          if (frame) cancelAnimationFrame(frame);
          frame = 0;
          if (editor.config) renderEditor();
        };
        window.addEventListener('pointermove', move);
        window.addEventListener('pointerup', finish);
        window.addEventListener('pointercancel', finish);
      });
    }
  }

  // ------------------------------------------------------------------ 事件绑定
  root.querySelectorAll('[data-jd-tab]').forEach((button) => {
    button.addEventListener('click', () => switchTab(button.dataset.jdTab));
  });

  async function switchTab(tab) {
    state.tab = tab;
    root.querySelectorAll('[data-jd-tab]').forEach((button) => {
      const active = button.dataset.jdTab === tab;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });
    $('jdLibraryPane').hidden = tab !== 'library';
    $('jdGeneratePane').hidden = tab !== 'generate';
    if (tab === 'generate') await refreshGenerate();
    else await refreshLibrary();
  }

  let libTimer = 0;
  bind('jdLibSearch', 'input', () => {
    clearTimeout(libTimer);
    libTimer = setTimeout(() => { state.lib.q = $('jdLibSearch').value.trim(); loadLibrary(true); }, 250);
  });
  bind('jdLibReload', 'click', () => refreshLibrary());
  bind('jdLibMore', 'click', () => loadLibrary(false));
  bind('jdLibSelectAll', 'click', () => {
    state.lib.items.forEach((item) => state.lib.selected.add(item.key));
    renderLibraryGrid();
    updateLibSelectionUI();
  });
  bind('jdLibClear', 'click', () => {
    state.lib.selected.clear();
    renderLibraryGrid();
    updateLibSelectionUI();
  });
  bind('jdLibDownload', 'click', () => downloadSelected([...state.lib.selected], $('jdLibDownload')));
  $('jdLibGrid').addEventListener('click', (event) => {
    const remove = event.target.closest('[data-jd-delete]');
    if (remove) { deleteGenerated(remove.dataset.jdDelete); return; }
    const select = event.target.closest('[data-jd-select]');
    if (select) {
      const key = select.dataset.jdSelect;
      if (state.lib.selected.has(key)) state.lib.selected.delete(key);
      else state.lib.selected.add(key);
      renderLibraryGrid();
      updateLibSelectionUI();
      return;
    }
    const open = event.target.closest('[data-jd-open-preview]');
    if (open) openPreview(open.dataset.jdOpenPreview);
  });

  let genTimer = 0;
  bind('jdGenSearch', 'input', () => {
    clearTimeout(genTimer);
    genTimer = setTimeout(() => { state.gen.q = $('jdGenSearch').value.trim(); loadModels(true); }, 250);
  });
  bind('jdGenBrand', 'change', () => { state.gen.brand = $('jdGenBrand').value; loadModels(true); });
  bind('jdGenStatus', 'change', () => { state.gen.status = $('jdGenStatus').value; loadModels(true); });
  bind('jdGenRefresh', 'click', () => refreshGenerate());
  bind('jdGenMore', 'click', () => loadModels(false));
  bind('jdGenSelectAll', 'click', () => selectAllFiltered());
  bind('jdGenClear', 'click', () => {
    state.gen.selected.clear();
    renderGenGrid();
    updateGenSelectionUI();
  });
  bind('jdGenGenerateSelected', 'click', () => runGeneration([...state.gen.selected]));
  bind('jdGenProgressStop', 'click', () => { if (state.generating) state.stopGenerate = true; });

  $('jdGenList').addEventListener('change', (event) => {
    const box = event.target.closest('[data-jd-gen-select]');
    if (!box) return;
    const key = box.dataset.jdGenSelect;
    if (box.checked) state.gen.selected.add(key); else state.gen.selected.delete(key);
    box.closest('.jd-model-card')?.classList.toggle('is-selected', box.checked);
    updateGenSelectionUI();
  });
  $('jdGenList').addEventListener('click', (event) => {
    const generate = event.target.closest('[data-jd-gen]');
    if (generate) { runGeneration([generate.dataset.jdGen]); return; }
    const open = event.target.closest('[data-jd-gen-open]');
    if (open) openPreview(open.dataset.jdGenOpen);
  });

  bind('jdGenImportOpen', 'click', () => openSheetModal());
  bind('jdSheetClose', 'click', () => closeSheetModal());
  bind('jdSheetPick', 'click', () => $('jdSheetFile').click());
  bind('jdSheetFile', 'change', () => {
    const file = $('jdSheetFile').files?.[0];
    if (file) loadSheetFile(file);
  });
  bind('jdSheetReset', 'click', () => resetSheetImport());
  bind('jdSheetApply', 'click', () => applySheetSelection());
  $('jdSheetList').addEventListener('change', (event) => {
    if (event.target.closest('[data-jd-sheet-match], [data-jd-sheet-choose]')) updateSheetChosenUI();
  });
  $('jdSheetModal').addEventListener('click', (event) => {
    if (event.target.id === 'jdSheetModal') closeSheetModal();
  });
  const sheetDrop = $('jdSheetDrop');
  for (const name of ['dragenter', 'dragover']) {
    sheetDrop.addEventListener(name, (event) => {
      event.preventDefault();
      event.stopPropagation();
      sheetDrop.classList.add('is-over');
    });
  }
  for (const name of ['dragleave', 'dragend', 'drop']) {
    sheetDrop.addEventListener(name, (event) => {
      event.preventDefault();
      event.stopPropagation();
      sheetDrop.classList.remove('is-over');
    });
  }
  sheetDrop.addEventListener('drop', (event) => {
    const file = event.dataTransfer?.files?.[0];
    if (file) loadSheetFile(file);
  });

  bind('jdGenTemplates', 'click', async () => {
    const panel = $('jdTemplatePanel');
    panel.hidden = !panel.hidden;
    if (!panel.hidden) {
      try { await loadTemplates(); } catch (error) { $('jdTemplateStatus').textContent = error.message; }
    }
  });
  bind('jdTemplateClose', 'click', () => { $('jdTemplatePanel').hidden = true; });
  bind('jdTemplateCreate', 'click', () => createTemplate());
  bind('jdTemplateFile', 'change', () => {
    const file = $('jdTemplateFile').files?.[0];
    $('jdTemplateFileName').textContent = file ? file.name : '未选择文件';
  });
  $('jdTemplateList').addEventListener('click', (event) => {
    const activate = event.target.closest('[data-jd-template-activate]');
    if (activate) { activateTemplate(Number(activate.dataset.jdTemplateActivate)); return; }
    const edit = event.target.closest('[data-jd-template-edit]');
    if (edit) { openLayoutEditor(Number(edit.dataset.jdTemplateEdit)); return; }
    const rename = event.target.closest('[data-jd-template-rename]');
    if (rename) { renameTemplate(Number(rename.dataset.jdTemplateRename)); return; }
    const remove = event.target.closest('[data-jd-template-delete]');
    if (remove) deleteTemplate(Number(remove.dataset.jdTemplateDelete));
  });

  bind('jdPreviewClose', 'click', () => closePreview());
  bind('jdPreviewRegenerate', 'click', () => regeneratePreview());
  bind('jdPreviewDelete', 'click', () => { if (state.preview) deleteGenerated(state.preview.key); });
  $('jdPreviewModal').addEventListener('click', (event) => {
    if (event.target.id === 'jdPreviewModal') closePreview();
  });

  bind('jdLayoutClose', 'click', () => closeLayoutEditor());
  bind('jdLayoutCancel', 'click', () => closeLayoutEditor());
  $('jdLayoutModal').addEventListener('click', (event) => {
    if (event.target.id === 'jdLayoutModal') { closeLayoutEditor(); return; }
    const align = event.target.closest('[data-jd-align]');
    if (!align || !editor.config) return;
    if (align.dataset.jdAlign === 'center') {
      editor.config.product_image.center_x = 540;
      editor.config.product_name.center_x = 540;
    } else if (align.dataset.jdAlign === 'top') {
      editor.config.product_name.center_y = 130;
    } else if (align.dataset.jdAlign === 'reset') {
      editor.config = JSON.parse(JSON.stringify(editor.base));
      $('jdLayoutScale').value = '100';
      $('jdLayoutScaleValue').textContent = '100%';
      $('jdLayoutFont').value = String(editor.config.product_name.font_size || 56);
      $('jdLayoutFontValue').textContent = String(editor.config.product_name.font_size || 56);
      $('jdLayoutTextInput').value = editor.config.product_name.text || '';
    }
    renderEditor();
  });
  bind('jdLayoutSave', 'click', () => saveEditor());
  bind('jdLayoutReloadProduct', 'click', () => loadLayoutProduct());
  bind('jdLayoutModel', 'change', () => { editor.modelKey = $('jdLayoutModel').value; loadLayoutProduct(); });
  bind('jdLayoutScale', 'input', () => {
    if (!editor.config || !editor.base) return;
    const base = editor.base.product_image;
    const factor = Number($('jdLayoutScale').value) / 100;
    $('jdLayoutScaleValue').textContent = `${$('jdLayoutScale').value}%`;
    editor.config.product_image.max_width = Math.round(base.max_width * factor);
    editor.config.product_image.max_height = Math.round(base.max_height * factor);
    renderEditor();
  });
  bind('jdLayoutFont', 'input', () => {
    if (!editor.config) return;
    editor.config.product_name.font_size = Number($('jdLayoutFont').value);
    $('jdLayoutFontValue').textContent = $('jdLayoutFont').value;
    renderEditor();
  });
  bind('jdLayoutTextInput', 'input', () => {
    if (!editor.config) return;
    editor.config.product_name.text = $('jdLayoutTextInput').value;
    renderEditor();
  });
  bind('jdLayoutExactBtn', 'click', () => showEditorExact());
  bind('jdLayoutBackEdit', 'click', () => { hideEditorExact(); renderEditor(); });

  bindEditorDrag();

  if (typeof ResizeObserver === 'function') {
    new ResizeObserver(() => {
      if (!$('jdLayoutModal').hidden && editor.config) renderEditor();
    }).observe($('jdLayoutStage'));
  }
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (!$('jdSheetModal').hidden) { closeSheetModal(); return; }
    if (!$('jdPreviewModal').hidden) { closePreview(); return; }
    if (!$('jdLayoutModal').hidden) closeLayoutEditor();
  });

  updateLibSelectionUI();
  updateGenSelectionUI();

  return {
    activate: async () => { await switchTab(state.tab); },
  };
}
