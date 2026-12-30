const KEPT_CATS = ['Com_Rosto', 'Fotos_Outros', 'Documentos'];
const ALL_CATS = ['Prints_Mensagens', 'Revisar', 'Com_Rosto', 'Fotos_Outros', 'Documentos'];

let currentSession = null;
let classifiedItems = [];
let filteredItems = [];
let overrides = {};
let editHistory = [];
let selectedIds = new Set();

let activeTab = 'Prints_Mensagens'; // Prints_Mensagens | Revisar | Mantidas | Erros
let keptSubfilter = 'all';
let visibleLimit = 60;
let scopeMode = 'all';
let exifPhotoPreserve = true;

let isReclassifying = false;
let reclassifySeq = 0;
let reclassifyTimer = null;
let pollTimer = null;

// Estado seguro da ampliação (evita foto anterior com legenda/botões atuais).
let lightboxOpen = false;
let lightboxIdx = -1;
let lightboxItemId = null;
let lightboxReqSeq = 0;
let lightboxAbortController = null;
let lightboxBlobUrl = null;
let lightboxOriginalReady = false;
let lastFocusedBeforeLightbox = null;

window.__cmcMetrics = [];

let browseState = { current: '', parent: '', targetInputId: 'folderInput' };

let currentProfile = 'limpar_mensagens';
let folderMap = {
  Com_Rosto: '',
  Fotos_Outros: '',
  Documentos: '',
  Prints_Mensagens: 'Prints_Mensagens',
  Revisar: '',
};

function fmtBytes(b) {
  if (!b) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0, v = b;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${u[i]}`;
}

function escapeHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function getActionMode() {
  const checked = document.querySelector('input[name="actionMode"]:checked');
  return checked ? checked.value : 'move';
}

function getConsequenceInfo(category) {
  const dest = (folderMap[category] || '').trim();
  const isCopy = getActionMode() === 'copy';
  if (!dest) {
    return { text: 'Fica na origem', willMove: false };
  }
  const label = dest === 'Prints_Mensagens' ? 'Mensagens' : dest;
  return {
    text: isCopy ? `Será copiada para ${label}` : `Vai para ${label}`,
    willMove: true,
  };
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) {
    const err = new Error(data.error || 'Erro na requisição');
    err.payload = data;
    throw err;
  }
  return data;
}

function showView(viewId) {
  for (const id of ['viewHome', 'viewAnalyzing', 'viewReview', 'viewConfirm']) {
    document.getElementById(id).classList.toggle('hidden', id !== viewId);
  }
  window.scrollTo(0, 0);
}

async function init() {
  const cfg = await api('/api/config');
  document.getElementById('slFace').value = cfg.face_threshold;
  document.getElementById('slRev').value = cfg.review_threshold;
  document.getElementById('slClip').value = cfg.clip_threshold;
  document.getElementById('slDoc').value = cfg.doc_threshold;
  document.getElementById('useClipCheck').checked = cfg.use_clip;
  document.getElementById('useOcrCheck').checked = false;
  document.getElementById('preserveSubCheck').checked = cfg.preserve_subfolders;
  currentProfile = cfg.profile || 'limpar_mensagens';
  folderMap = { ...folderMap, ...(cfg.folder_map || {}) };
  syncSliderLabels();
  await refreshSessions();
}

function setScope(mode) {
  scopeMode = mode;
  document.getElementById('scopeAllBtn').classList.toggle('active', mode === 'all');
  document.getElementById('scopeSampleBtn').classList.toggle('active', mode === 'sample');
  document.getElementById('sampleField').classList.toggle('hidden', mode !== 'sample');
}

function syncSliderLabels() {
  const f = (+document.getElementById('slFace').value).toFixed(2);
  const r = (+document.getElementById('slRev').value).toFixed(2);
  const c = (+document.getElementById('slClip').value).toFixed(2);
  const d = (+document.getElementById('slDoc').value).toFixed(2);
  document.getElementById('valFace').textContent = f;
  document.getElementById('valRev').textContent = r;
  document.getElementById('valClip').textContent = c;
  document.getElementById('valDoc').textContent = d;

  document.getElementById('mSlFace').value = f;
  document.getElementById('mSlRev').value = r;
  document.getElementById('mSlClip').value = c;
  document.getElementById('mSlDoc').value = d;
  document.getElementById('mValFace').textContent = f;
  document.getElementById('mValRev').textContent = r;
  document.getElementById('mValClip').textContent = c;
  document.getElementById('mValDoc').textContent = d;
  document.getElementById('modalUseClip').checked = document.getElementById('useClipCheck').checked;
}

function onSliderInput() { syncSliderLabels(); }

function syncModalSliders() {
  document.getElementById('slFace').value = document.getElementById('mSlFace').value;
  document.getElementById('slRev').value = document.getElementById('mSlRev').value;
  document.getElementById('slClip').value = document.getElementById('mSlClip').value;
  document.getElementById('slDoc').value = document.getElementById('mSlDoc').value;
  document.getElementById('useClipCheck').checked = document.getElementById('modalUseClip').checked;
  syncSliderLabels();
  scheduleReclassify(false);
}

function applyPreset(face, rev, clip, doc) {
  document.getElementById('slFace').value = face;
  document.getElementById('slRev').value = rev;
  document.getElementById('slClip').value = clip;
  document.getElementById('slDoc').value = doc;
  syncSliderLabels();
  if (currentSession) scheduleReclassify(false);
}

function getSliderParams() {
  return {
    face_threshold: +document.getElementById('slFace').value,
    review_threshold: +document.getElementById('slRev').value,
    clip_threshold: +document.getElementById('slClip').value,
    doc_threshold: +document.getElementById('slDoc').value,
    use_clip: document.getElementById('useClipCheck').checked,
    exif_photo_preserve: exifPhotoPreserve,
  };
}

async function saveCurrentConfig() {
  await api('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...getSliderParams(),
      preserve_subfolders: document.getElementById('preserveSubCheck').checked,
      profile: currentProfile,
      folder_map: folderMap,
    }),
  });
  alert('Preferências salvas. O OCR continua desmarcado ao abrir o painel.');
}

async function refreshSessions() {
  const data = await api('/api/sessions');
  const box = document.getElementById('sessionsList');
  if (!data.sessions.length) {
    box.innerHTML = '<div class="notice">Nenhuma análise anterior salva ainda.</div>';
    return;
  }
  box.innerHTML = '';
  for (const s of data.sessions) {
    const row = document.createElement('div');
    row.className = 'session-row';
    const extra = s.stopped_early ? ' · parcial' : (s.is_sample ? ' · amostra' : '');
    row.innerHTML = `
      <div class="session-info">
        <div class="session-path" title="${escapeHtml(s.root)}">${escapeHtml(s.root)}</div>
        <div class="meta">${escapeHtml(s.created_at)} · ${s.total_analyzed} foto(s)${extra} · ${escapeHtml(s.mode_label || 'Análise rápida')}</div>
      </div>
      <button type="button" class="btn btn-sm" onclick="resumeSession('${escapeHtml(s.session_id)}')">Retomar revisão</button>
    `;
    box.appendChild(row);
  }
}

async function startAnalysis(forceNoOcr = false) {
  const folder = document.getElementById('folderInput').value.trim();
  if (!folder) {
    alert('Escolha uma pasta de fotos antes de iniciar.');
    return;
  }
  const sample = scopeMode === 'sample' ? (+document.getElementById('sampleInput').value || 100) : 0;
  const useOcr = forceNoOcr ? false : Boolean(document.getElementById('useOcrCheck').checked);
  const useClip = Boolean(document.getElementById('useClipCheck').checked);

  try {
    await api('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder, sample, use_clip: useClip, use_ocr: useOcr }),
    });
    document.getElementById('analyzingTitle').textContent = 'Analisando fotos';
    document.getElementById('analyzingFolder').textContent = folder;
    document.getElementById('analyzingBar').style.width = '0%';
    document.getElementById('analyzingCounts').textContent = '0 / 0';
    document.getElementById('analyzingEta').textContent = 'Calculando...';
    document.getElementById('analyzingCurrent').textContent = '';
    showView('viewAnalyzing');
    startPolling();
  } catch (e) {
    if (e.payload && e.payload.ocr_missing) {
      document.getElementById('ocrInstallCmd').textContent = e.payload.install_hint || '';
      openModal('ocrMissingModal');
    } else {
      alert(e.message);
    }
  }
}

function continueWithoutOcr() {
  closeModal('ocrMissingModal');
  document.getElementById('useOcrCheck').checked = false;
  startAnalysis(true);
}

async function stopJob() {
  await api('/api/stop', { method: 'POST', body: '{}' });
  document.getElementById('analyzingPhase').textContent = 'Parando após o arquivo atual...';
}

function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    const st = await api('/api/status');
    const pct = st.total > 0 ? Math.round((st.done / st.total) * 100) : 0;
    document.getElementById('analyzingBar').style.width = `${pct}%`;
    document.getElementById('analyzingPhase').textContent = st.phase || '';
    const errTxt = st.errors_count ? ` · ${st.errors_count} falha(s)` : '';
    document.getElementById('analyzingCounts').textContent = `${st.done} / ${st.total}${errTxt}`;
    document.getElementById('analyzingEta').textContent = st.running ? `${st.rate}/s · ETA ${st.eta}` : '';
    document.getElementById('analyzingCurrent').textContent = st.current_file || '';

    if (!st.running) {
      clearInterval(pollTimer);
      if (st.error) {
        alert(st.error);
        showView(currentSession ? 'viewReview' : 'viewHome');
        return;
      }
      if (st.kind === 'analyze' && st.result) {
        await refreshSessions();
        await resumeSession(st.result.session_id);
      } else if (st.kind === 'execute' && st.result) {
        renderExecuteResult(st.result);
      }
    }
  }, 500);
}

async function resumeSession(sid) {
  currentSession = await api(`/api/session/${sid}`);
  overrides = currentSession.overrides || {};
  editHistory = [];
  selectedIds.clear();
  activeTab = 'Prints_Mensagens';
  keptSubfilter = 'all';
  visibleLimit = 60;
  document.getElementById('searchInput').value = '';
  document.getElementById('reasonFilter').value = '';
  document.getElementById('sortSelect').value = 'default';
  document.getElementById('batchFeedback').classList.add('hidden');

  const parts = currentSession.root.replace(/\\/g, '/').split('/').filter(Boolean);
  const shortName = parts.slice(-2).join(' / ') || currentSession.root;
  document.getElementById('reviewFolderName').textContent = shortName;
  document.getElementById('reviewFolderName').title = currentSession.root;

  showView('viewReview');
  await reclassifyFromServer(true);
}

function goHome() {
  closeLightbox();
  showView('viewHome');
  refreshSessions();
}

function scheduleReclassify(resetLimit) {
  isReclassifying = true;
  document.getElementById('btnOpenConfirm').disabled = true;
  clearTimeout(reclassifyTimer);
  reclassifyTimer = setTimeout(() => reclassifyFromServer(resetLimit), 90);
}

async function reclassifyFromServer(resetLimit = false) {
  if (!currentSession) return;
  const mySeq = ++reclassifySeq;
  isReclassifying = true;
  document.getElementById('btnOpenConfirm').disabled = true;
  const savedY = window.scrollY;

  const data = await api('/api/reclassify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: currentSession.session_id,
      ...getSliderParams(),
      overrides,
    }),
  });

  if (mySeq !== reclassifySeq) return;

  classifiedItems = data.items;
  isReclassifying = false;

  const badge = document.getElementById('reviewModeBadge');
  badge.textContent = data.mode_label || 'Análise rápida';
  badge.className = 'status-pill' + (data.mode_label === 'OCR indisponível' ? ' status-review' : '');

  renderReviewWarnings(data);
  if (resetLimit) visibleLimit = 60;
  renderTabs();
  populateReasonFilter();
  renderGallery();
  renderDock();

  if (!resetLimit) requestAnimationFrame(() => window.scrollTo(0, savedY));
}

function renderReviewWarnings(data) {
  const box = document.getElementById('reviewWarnings');
  const html = [];
  if (currentSession.is_sample) {
    html.push('<div class="notice notice-warn">Sessão amostral: apenas parte da pasta foi analisada.</div>');
  }
  if (currentSession.stopped_early) {
    html.push('<div class="notice notice-warn">Análise interrompida antes do fim (resultado parcial).</div>');
  }
  if (data.needs_reanalysis) {
    html.push('<div class="notice notice-warn">Sessão antiga sem hash de integridade: reanalise antes de mover.</div>');
  }
  if (data.mode_label === 'OCR indisponível') {
    html.push('<div class="notice notice-warn">OCR indisponível nesta sessão: casos dependentes de texto ficaram em Revisar.</div>');
  }
  if (data.session_rules_version !== data.rules_version && data.rule_v6_promoted > 0) {
    html.push(
      `<div class="notice">Regra ${escapeHtml(data.rules_version)} preservou <b>${data.rule_v6_promoted}</b> foto(s) de câmera que estavam em Revisar (mensagens inalteradas). ` +
      `<button type="button" class="btn btn-sm btn-ghost" onclick="toggleExifPreserve()">` +
      `${exifPhotoPreserve ? 'Comparar sem regra 6.0' : 'Ativar regra 6.0'}</button></div>`
    );
  }
  box.innerHTML = html.join('');
}

function toggleExifPreserve() {
  exifPhotoPreserve = !exifPhotoPreserve;
  reclassifyFromServer(false);
}

function getTabCounts() {
  let msg = 0, rev = 0, kept = 0, err = 0;
  for (const it of classifiedItems) {
    if (it.error) err++;
    if (it.category === 'Prints_Mensagens') msg++;
    else if (it.category === 'Revisar') rev++;
    else if (KEPT_CATS.includes(it.category)) kept++;
  }
  return { Prints_Mensagens: msg, Revisar: rev, Mantidas: kept, Erros: err };
}

function renderTabs() {
  const counts = getTabCounts();
  const defs = [
    ['Prints_Mensagens', 'Mensagens'],
    ['Revisar', 'Revisar'],
    ['Mantidas', 'Mantidas'],
    ['Erros', 'Erros'],
  ];
  const bar = document.getElementById('tabsBar');
  bar.innerHTML = '';
  for (const [key, label] of defs) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.role = 'tab';
    btn.ariaSelected = String(activeTab === key);
    btn.className = 'tab-btn' + (activeTab === key ? ' active' : '');
    btn.innerHTML = `${label} <span class="tab-count">${counts[key]}</span>`;
    btn.onclick = () => {
      activeTab = key;
      keptSubfilter = 'all';
      visibleLimit = 60;
      document.getElementById('reasonFilter').value = '';
      renderTabs();
      populateReasonFilter();
      renderGallery();
      renderDock();
    };
    bar.appendChild(btn);
  }

  const sub = document.getElementById('keptSubfilters');
  if (activeTab === 'Mantidas') {
    sub.classList.remove('hidden');
    const cRosto = classifiedItems.filter(i => i.category === 'Com_Rosto').length;
    const cFoto = classifiedItems.filter(i => i.category === 'Fotos_Outros').length;
    const cDoc = classifiedItems.filter(i => i.category === 'Documentos').length;
    const chips = [
      ['all', `Todas (${cRosto + cFoto + cDoc})`],
      ['Com_Rosto', `Rostos (${cRosto})`],
      ['Fotos_Outros', `Outras fotos (${cFoto})`],
      ['Documentos', `Documentos (${cDoc})`],
    ];
    sub.innerHTML = '';
    for (const [val, txt] of chips) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'chip-btn' + (keptSubfilter === val ? ' active' : '');
      b.textContent = txt;
      b.onclick = () => { keptSubfilter = val; visibleLimit = 60; renderTabs(); renderGallery(); renderDock(); };
      sub.appendChild(b);
    }
  } else {
    sub.classList.add('hidden');
  }

  renderReviewGroupBar();
}

function renderReviewGroupBar() {
  const bar = document.getElementById('reviewGroupBar');
  if (activeTab !== 'Revisar') {
    bar.classList.add('hidden');
    return;
  }
  const byReason = {};
  for (const it of itemsInActiveTab()) {
    byReason[it.reason_pt] = (byReason[it.reason_pt] || 0) + 1;
  }
  const entries = Object.entries(byReason).sort((a, b) => b[1] - a[1]);
  if (entries.length <= 1) {
    bar.classList.add('hidden');
    return;
  }
  bar.classList.remove('hidden');
  const activeReason = document.getElementById('reasonFilter').value;
  bar.innerHTML = '';
  for (const [reason, cnt] of entries.slice(0, 8)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'chip-btn' + (activeReason === reason ? ' active' : '');
    b.textContent = `${reason} (${cnt})`;
    b.onclick = () => {
      const sel = document.getElementById('reasonFilter');
      sel.value = sel.value === reason ? '' : reason;
      onReasonFilterChange();
    };
    bar.appendChild(b);
  }
}

function onReasonFilterChange() {
  visibleLimit = 60;
  renderReviewGroupBar();
  renderGallery();
  renderDock();
}

function itemsInActiveTab() {
  return classifiedItems.filter(it => {
    if (activeTab === 'Erros') return Boolean(it.error);
    if (activeTab === 'Mantidas') {
      if (!KEPT_CATS.includes(it.category)) return false;
      return keptSubfilter === 'all' || it.category === keptSubfilter;
    }
    return it.category === activeTab;
  });
}

function populateReasonFilter() {
  const sel = document.getElementById('reasonFilter');
  const prev = sel.value;
  const reasons = Array.from(new Set(itemsInActiveTab().map(i => i.reason_pt))).sort();
  sel.innerHTML = '<option value="">Filtrar por motivo</option>';
  for (const r of reasons) {
    const opt = document.createElement('option');
    opt.value = r;
    opt.textContent = r;
    sel.appendChild(opt);
  }
  if (reasons.includes(prev)) sel.value = prev;
}

function renderCardActionsHtml(it) {
  const isCopy = getActionMode() === 'copy';
  const includeLabel = isCopy ? 'Incluir na cópia' : 'Incluir na movimentação';
  const removeLabel = isCopy ? 'Retirar da cópia' : 'Retirar da movimentação';
  const resetBtn = it.is_manual
    ? `<button type="button" class="btn btn-sm btn-ghost" style="flex:0 0 auto" onclick="setManual([${it.id}], null)" title="Voltar ao automático">↺</button>`
    : '';

  if (it.category === 'Revisar') {
    return `
      <button type="button" class="btn btn-sm btn-keep" onclick="setManual([${it.id}], 'Fotos_Outros')">Manter como foto</button>
      <button type="button" class="btn btn-sm btn-danger" onclick="setManual([${it.id}], 'Prints_Mensagens')">${includeLabel}</button>
      ${resetBtn}
    `;
  }
  if (it.category === 'Prints_Mensagens') {
    return `
      <button type="button" class="btn btn-sm btn-keep" onclick="setManual([${it.id}], 'Fotos_Outros')">${removeLabel}</button>
      ${resetBtn}
    `;
  }
  return `
    <button type="button" class="btn btn-sm btn-danger" onclick="setManual([${it.id}], 'Prints_Mensagens')">${includeLabel}</button>
    ${resetBtn}
  `;
}

function renderGallery() {
  const reasonVal = document.getElementById('reasonFilter').value;
  const q = document.getElementById('searchInput').value.trim().toLowerCase();
  const sort = document.getElementById('sortSelect').value;

  filteredItems = itemsInActiveTab().filter(it => {
    if (reasonVal && it.reason_pt !== reasonVal) return false;
    if (q && !`${it.rel} ${it.reason_pt}`.toLowerCase().includes(q)) return false;
    return true;
  });

  if (sort === 'score_asc') filteredItems.sort((a, b) => a.score - b.score);
  else if (sort === 'score_desc') filteredItems.sort((a, b) => b.score - a.score);
  else if (sort === 'size_desc') filteredItems.sort((a, b) => b.file_size - a.file_size);

  const shown = filteredItems.slice(0, visibleLimit);
  document.getElementById('galleryMeta').textContent = `${shown.length} de ${filteredItems.length}`;

  const preserveGroupBtn = document.getElementById('btnPreserveGroup');
  if (activeTab === 'Revisar' && reasonVal && filteredItems.length > 0) {
    preserveGroupBtn.classList.remove('hidden');
    preserveGroupBtn.textContent = `Preservar este grupo (${filteredItems.length})`;
  } else {
    preserveGroupBtn.classList.add('hidden');
  }

  const grid = document.getElementById('galleryGrid');
  const empty = document.getElementById('galleryEmpty');
  grid.innerHTML = '';

  if (!filteredItems.length) {
    empty.classList.remove('hidden');
    if (activeTab === 'Prints_Mensagens' && !reasonVal && !q) {
      empty.innerHTML = `
        <strong>Nenhuma mensagem encontrada para limpeza</strong>
        <span class="meta">Todas as fotos foram mantidas ou enviadas para Revisar.</span>
        <button type="button" class="btn" onclick="switchToTab('Revisar')">Abrir Revisar</button>
      `;
    } else {
      empty.innerHTML = '<strong>Nenhuma imagem corresponde aos filtros atuais.</strong>';
    }
  } else {
    empty.classList.add('hidden');
  }

  shown.forEach((it, idx) => {
    const isSel = selectedIds.has(it.id);
    const conseq = getConsequenceInfo(it.category);
    const card = document.createElement('article');
    card.dataset.itemId = String(it.id);
    card.className = 'photo-card' + (isSel ? ' is-selected' : '') + (it.is_manual ? ' is-manual' : '');
    const thumbUrl = it.thumb ? `/thumb/${currentSession.session_id}/${it.thumb}` : '';

    card.innerHTML = `
      <label class="card-head">
        <span class="card-select-wrap">
          <input type="checkbox" ${isSel ? 'checked' : ''} onchange="toggleSelect(${it.id}, this.checked)" aria-label="Selecionar ${escapeHtml(it.name)}" />
          <span class="sel-text">${isSel ? 'Selecionada' : 'Selecionar'}</span>
        </span>
        ${it.is_manual ? '<span class="meta" style="color:var(--review)">Manual</span>' : `<span class="meta">${fmtBytes(it.file_size)}</span>`}
      </label>
      <button type="button" class="card-thumb-btn" onclick="openLightbox(${idx}, this)" aria-label="Ampliar ${escapeHtml(it.name)}">
        <img loading="lazy" src="${thumbUrl}" alt="${escapeHtml(it.name)}" />
      </button>
      <div class="card-foot">
        <div class="card-info-select" onclick="toggleSelectByInfo(${it.id})">
          <div class="card-consequence ${conseq.willMove ? 'conseq-move' : 'conseq-keep'}">${escapeHtml(conseq.text)}</div>
          <div class="card-reason" title="${escapeHtml(it.reason_pt)}">${escapeHtml(it.reason_pt)}</div>
          <div class="card-filename" title="${escapeHtml(it.rel)}">${escapeHtml(it.name)}</div>
        </div>
        <div class="card-actions">${renderCardActionsHtml(it)}</div>
      </div>
    `;
    grid.appendChild(card);
  });

  document.getElementById('btnLoadMore').classList.toggle('hidden', filteredItems.length <= visibleLimit);
  document.getElementById('btnSelectAllFiltered').classList.toggle('hidden', filteredItems.length <= visibleLimit);
}

function switchToTab(tab) {
  activeTab = tab;
  visibleLimit = 60;
  renderTabs();
  populateReasonFilter();
  renderGallery();
  renderDock();
}

function loadMore() {
  visibleLimit += 60;
  renderGallery();
}

function updateCardSelectionDOM(id) {
  const card = document.querySelector(`.photo-card[data-item-id="${id}"]`);
  if (!card) return;
  const isSel = selectedIds.has(id);
  card.classList.toggle('is-selected', isSel);
  const cb = card.querySelector('input[type="checkbox"]');
  if (cb && cb.checked !== isSel) cb.checked = isSel;
  const txt = card.querySelector('.sel-text');
  if (txt) txt.textContent = isSel ? 'Selecionada' : 'Selecionar';
}

function toggleSelect(id, checked) {
  if (checked) selectedIds.add(id); else selectedIds.delete(id);
  // Atualiza apenas este cartão e a barra (sem perder foco, teclado ou scroll).
  updateCardSelectionDOM(id);
  renderDock();
}

function toggleSelectByInfo(id) {
  toggleSelect(id, !selectedIds.has(id));
}

function selectVisible() {
  filteredItems.slice(0, visibleLimit).forEach(it => {
    selectedIds.add(it.id);
    updateCardSelectionDOM(it.id);
  });
  renderDock();
}

function selectAllFiltered() {
  filteredItems.forEach(it => {
    selectedIds.add(it.id);
    updateCardSelectionDOM(it.id);
  });
  renderDock();
}

function clearSelection() {
  const prev = Array.from(selectedIds);
  selectedIds.clear();
  prev.forEach(updateCardSelectionDOM);
  renderDock();
}

async function preserveFilteredGroup() {
  const ids = filteredItems.map(it => it.id);
  if (!ids.length) return;
  await setManual(ids, 'Fotos_Outros', `${ids.length} foto(s) do grupo preservadas como foto na origem.`);
}

function computePlanStats() {
  const byDest = {};
  let toMove = 0, toMoveBytes = 0, kept = 0, keptBytes = 0, blocked = 0;
  for (const it of classifiedItems) {
    const dest = (folderMap[it.category] || '').trim();
    if (dest) {
      if (it.error || !it.has_identity) {
        blocked++;
      } else {
        toMove++;
        toMoveBytes += it.file_size;
        if (!byDest[dest]) byDest[dest] = { count: 0, bytes: 0 };
        byDest[dest].count++;
        byDest[dest].bytes += it.file_size;
      }
    } else {
      kept++;
      keptBytes += it.file_size;
    }
  }
  return { byDest, toMove, toMoveBytes, kept, keptBytes, blocked };
}

function renderDock() {
  const editBar = document.getElementById('dockEditBar');
  const visibleIdSet = new Set(filteredItems.map(i => i.id));
  const hiddenSelCount = Array.from(selectedIds).filter(id => !visibleIdSet.has(id)).length;
  const isCopy = getActionMode() === 'copy';
  const nSel = selectedIds.size;

  if (nSel > 0) {
    editBar.classList.remove('hidden');
    document.getElementById('editSelectionLabel').textContent =
      `${nSel} selecionada(s). Escolha o que fazer.`;
    document.getElementById('hiddenSelectionNote').textContent =
      hiddenSelCount > 0 ? `(${hiddenSelCount} oculta(s) pelos filtros atuais)` : '';
    document.getElementById('btnBatchKeep').textContent = `Manter ${nSel} na origem`;
    document.getElementById('btnBatchMove').textContent = isCopy
      ? `Incluir ${nSel} na cópia`
      : `Incluir ${nSel} na movimentação`;
  } else {
    editBar.classList.add('hidden');
  }

  document.getElementById('btnUndoEditQuiet').classList.toggle('hidden', editHistory.length === 0);

  const stats = computePlanStats();
  const verb = isCopy ? 'copiadas' : 'movidas';
  document.getElementById('planSummaryText').textContent =
    `${stats.toMove} imagem(ns) serão ${verb} após confirmação (${fmtBytes(stats.toMoveBytes)})`;
  document.getElementById('planKeptText').textContent =
    `· ${stats.kept} mantidas na origem`;

  const blockedBySelection = nSel > 0;
  document.getElementById('confirmBlockHint').classList.toggle('hidden', !blockedBySelection);
  document.getElementById('btnOpenConfirm').disabled = isReclassifying || stats.toMove === 0 || blockedBySelection;
}

function showBatchFeedback(message) {
  const box = document.getElementById('batchFeedback');
  if (!message) {
    box.classList.add('hidden');
    return;
  }
  box.innerHTML = `${escapeHtml(message)} <button type="button" class="btn btn-sm btn-ghost" onclick="undoLastEdit()">Desfazer edição</button>`;
  box.classList.remove('hidden');
}

async function applyBatch(cat) {
  const ids = Array.from(selectedIds);
  if (!ids.length) return;
  const labelMap = {
    Fotos_Outros: `${ids.length} foto(s) mantida(s) na origem.`,
    Prints_Mensagens: `${ids.length} foto(s) incluída(s) na movimentação.`,
    Documentos: `${ids.length} foto(s) protegida(s) como documento.`,
    Revisar: `${ids.length} foto(s) enviada(s) para revisar.`,
  };
  const ok = await setManual(ids, cat, labelMap[cat] || '');
  if (ok) {
    selectedIds.clear();
    renderDock();
  }
}

async function setManual(ids, cat, feedbackMsg = '') {
  const prev = {};
  const nextOverrides = { ...overrides };
  for (const id of ids) {
    prev[String(id)] = overrides[String(id)];
    if (cat === null) delete nextOverrides[String(id)];
    else nextOverrides[String(id)] = cat;
  }

  try {
    const res = await api('/api/overrides', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: currentSession.session_id, overrides: nextOverrides }),
    });
    editHistory.push(prev);
    overrides = res.overrides || nextOverrides;
    await reclassifyFromServer(false);
    if (feedbackMsg) showBatchFeedback(feedbackMsg);
    return true;
  } catch (e) {
    // Não perde a seleção nem altera estado local se salvar falhar.
    alert(`Falha ao salvar alteração: ${e.message}`);
    return false;
  }
}

async function undoLastEdit() {
  const prev = editHistory[editHistory.length - 1];
  if (!prev) return;
  const nextOverrides = { ...overrides };
  for (const [k, v] of Object.entries(prev)) {
    if (v === undefined) delete nextOverrides[k];
    else nextOverrides[k] = v;
  }
  try {
    const res = await api('/api/overrides', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: currentSession.session_id, overrides: nextOverrides }),
    });
    editHistory.pop();
    overrides = res.overrides || nextOverrides;
    showBatchFeedback('');
    await reclassifyFromServer(false);
  } catch (e) {
    alert(`Falha ao desfazer: ${e.message}`);
  }
}

/* ================= LIGHTBOX À PROVA DE CONCORRÊNCIA ================= */
function revokeLightboxBlob() {
  if (lightboxBlobUrl) {
    URL.revokeObjectURL(lightboxBlobUrl);
    lightboxBlobUrl = null;
  }
}

function abortLightboxFetch() {
  if (lightboxAbortController) {
    lightboxAbortController.abort();
    lightboxAbortController = null;
  }
}

function renderLightboxActions(idx, item, classifyEnabled) {
  const isCopy = getActionMode() === 'copy';
  const includeLabel = isCopy ? 'Incluir na cópia' : 'Incluir na movimentação';
  const removeLabel = isCopy ? 'Retirar da cópia' : 'Retirar da movimentação';
  const disAttr = classifyEnabled ? '' : 'disabled';

  let actionButtons = '';
  if (item.category === 'Revisar') {
    actionButtons = `
      <button type="button" class="btn btn-keep" ${disAttr} onclick="lightboxAction(${item.id}, 'Fotos_Outros')">Manter como foto</button>
      <button type="button" class="btn btn-danger" ${disAttr} onclick="lightboxAction(${item.id}, 'Prints_Mensagens')">${includeLabel}</button>
    `;
  } else if (item.category === 'Prints_Mensagens') {
    actionButtons = `
      <button type="button" class="btn btn-keep" ${disAttr} onclick="lightboxAction(${item.id}, 'Fotos_Outros')">${removeLabel}</button>
    `;
  } else {
    actionButtons = `
      <button type="button" class="btn btn-danger" ${disAttr} onclick="lightboxAction(${item.id}, 'Prints_Mensagens')">${includeLabel}</button>
    `;
  }

  document.getElementById('lightboxActions').innerHTML = `
    <button type="button" class="btn" onclick="openLightbox(${idx - 1})" ${idx <= 0 ? 'disabled' : ''}>← Anterior</button>
    ${actionButtons}
    <button type="button" class="btn" onclick="openLightbox(${idx + 1})" ${idx >= filteredItems.length - 1 ? 'disabled' : ''}>Próxima →</button>
    <button type="button" class="btn btn-ghost" onclick="closeLightbox()">Fechar (Esc)</button>
  `;
}

function openLightbox(idx, triggerEl) {
  if (idx < 0 || idx >= filteredItems.length) return;
  if (triggerEl) lastFocusedBeforeLightbox = triggerEl;

  abortLightboxFetch();
  revokeLightboxBlob();

  const mySeq = ++lightboxReqSeq;
  const item = filteredItems[idx];
  lightboxOpen = true;
  lightboxIdx = idx;
  lightboxItemId = item.id;
  lightboxOriginalReady = false;

  const imgEl = document.getElementById('lightboxImg');
  const phEl = document.getElementById('lightboxPlaceholder');
  const statusEl = document.getElementById('lightboxStatus');

  // 1. Retira imediatamente a imagem anterior e mostra a miniatura local do item atual.
  const tClick = performance.now();
  imgEl.removeAttribute('src');
  if (item.thumb) {
    imgEl.src = `/thumb/${currentSession.session_id}/${item.thumb}`;
    imgEl.alt = item.name;
    imgEl.classList.remove('hidden');
    phEl.classList.add('hidden');
  } else {
    imgEl.classList.add('hidden');
    phEl.classList.remove('hidden');
  }
  const thumbMs = Math.round(performance.now() - tClick);

  const conseq = getConsequenceInfo(item.category);
  document.getElementById('lightboxCaption').textContent =
    `[${idx + 1}/${filteredItems.length}] ${item.rel} · ${item.reason_pt} · ${conseq.text} (${fmtBytes(item.file_size)})`;
  statusEl.textContent = 'Carregando original…';
  renderLightboxActions(idx, item, false);
  openModal('lightboxModal');

  // 2. Busca e decodifica o original fora da tela com cancelamento e validação de sequência.
  const controller = new AbortController();
  lightboxAbortController = controller;
  const origUrl = `/image/${currentSession.session_id}/${item.id}`;

  loadOriginalIntoLightbox(mySeq, idx, item, origUrl, controller, tClick, thumbMs);
}

async function loadOriginalIntoLightbox(mySeq, idx, item, origUrl, controller, tClick, thumbMs) {
  let tempUrl = null;
  try {
    const res = await fetch(origUrl, { signal: controller.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();

    if (mySeq !== lightboxReqSeq || !lightboxOpen || lightboxItemId !== item.id) return;

    tempUrl = URL.createObjectURL(blob);
    const offscreen = new Image();
    offscreen.src = tempUrl;
    if (typeof offscreen.decode === 'function') {
      await offscreen.decode();
    } else {
      await new Promise((resolve, reject) => {
        offscreen.onload = resolve;
        offscreen.onerror = () => reject(new Error('Falha ao decodificar imagem'));
      });
    }

    // Revalida sequência e item (inclusive A -> B -> A) antes de tocar no DOM.
    if (mySeq !== lightboxReqSeq || !lightboxOpen || lightboxItemId !== item.id) {
      URL.revokeObjectURL(tempUrl);
      return;
    }

    revokeLightboxBlob();
    lightboxBlobUrl = tempUrl;
    tempUrl = null;

    const imgEl = document.getElementById('lightboxImg');
    imgEl.src = lightboxBlobUrl;
    imgEl.alt = item.name;
    imgEl.classList.remove('hidden');
    document.getElementById('lightboxPlaceholder').classList.add('hidden');
    lightboxOriginalReady = true;

    const decodeMs = Math.round(performance.now() - tClick);
    window.__cmcMetrics.push({ item_id: item.id, thumb_ms: thumbMs, original_ms: decodeMs, ok: true });
    document.getElementById('lightboxStatus').textContent = '';
    renderLightboxActions(idx, item, true);
  } catch (err) {
    if (tempUrl) URL.revokeObjectURL(tempUrl);
    if (err && err.name === 'AbortError') return; // Cancelamento intencional.
    if (mySeq !== lightboxReqSeq || !lightboxOpen || lightboxItemId !== item.id) return;

    window.__cmcMetrics.push({ item_id: item.id, thumb_ms: thumbMs, ok: false, error: err.message });
    document.getElementById('lightboxStatus').innerHTML =
      `<span style="color:var(--error)">Falha ao carregar original (${escapeHtml(err.message)}).</span>` +
      `<button type="button" class="btn btn-sm" onclick="openLightbox(${idx})">Tentar novamente</button>`;
  }
}

async function lightboxAction(id, newCat) {
  if (!lightboxOriginalReady || lightboxItemId !== id) return;
  const mySeq = lightboxReqSeq;
  const prevIdx = lightboxIdx;

  const ok = await setManual([id], newCat);
  // Se o usuário fechou ou navegou para outra foto durante o save, não reabre nem troca a foto.
  if (!ok || mySeq !== lightboxReqSeq || !lightboxOpen) return;

  if (!filteredItems.length) {
    closeLightbox();
    return;
  }
  openLightbox(Math.min(prevIdx, filteredItems.length - 1));
}

function closeLightbox() {
  if (!lightboxOpen) return;
  lightboxOpen = false;
  lightboxReqSeq++;
  lightboxItemId = null;
  lightboxOriginalReady = false;
  abortLightboxFetch();
  revokeLightboxBlob();
  const imgEl = document.getElementById('lightboxImg');
  imgEl.removeAttribute('src');
  closeModal('lightboxModal');
  if (lastFocusedBeforeLightbox && typeof lastFocusedBeforeLightbox.focus === 'function') {
    lastFocusedBeforeLightbox.focus();
  }
}

document.addEventListener('keydown', e => {
  if (!lightboxOpen) return;
  if (e.key === 'Escape') closeLightbox();
  else if (e.key === 'ArrowLeft') openLightbox(lightboxIdx - 1);
  else if (e.key === 'ArrowRight') openLightbox(lightboxIdx + 1);
});

/* ================= CONFIRMAÇÃO E EXECUÇÃO ================= */
function openConfirmView() {
  if (isReclassifying || selectedIds.size > 0) return;
  document.getElementById('confirmTitle').textContent = 'Conferir movimentação';
  document.getElementById('confirmOrigin').textContent = currentSession.root;
  document.getElementById('confirmFormBox').classList.remove('hidden');
  document.getElementById('confirmResultBox').classList.add('hidden');
  renderConfirmMapGrid();
  renderConfirmSummary();
  showView('viewConfirm');
}

function backToReview() {
  showView('viewReview');
  renderGallery();
  renderDock();
}

function presetCleanMessages() {
  currentProfile = 'limpar_mensagens';
  folderMap = { Com_Rosto: '', Fotos_Outros: '', Documentos: '', Prints_Mensagens: 'Prints_Mensagens', Revisar: '' };
  renderConfirmMapGrid();
  renderConfirmSummary();
}

function presetOnlyPrintsAndReview() {
  currentProfile = 'personalizado';
  folderMap = { Com_Rosto: '', Fotos_Outros: '', Documentos: '', Prints_Mensagens: 'Prints_Mensagens', Revisar: 'Revisar' };
  renderConfirmMapGrid();
  renderConfirmSummary();
}

function presetSeparateFolders() {
  currentProfile = 'personalizado';
  folderMap = { Com_Rosto: 'Com_Rosto', Fotos_Outros: 'Fotos_Outros', Documentos: 'Documentos', Prints_Mensagens: 'Prints_Mensagens', Revisar: 'Revisar' };
  renderConfirmMapGrid();
  renderConfirmSummary();
}

function renderConfirmMapGrid() {
  const grid = document.getElementById('confirmMapGrid');
  grid.innerHTML = '';
  for (const cat of ALL_CATS) {
    const val = folderMap[cat] || '';
    const isKeep = !val;
    const cell = document.createElement('div');
    cell.className = 'map-cell' + (isKeep ? ' keep' : '');
    cell.innerHTML = `
      <label class="meta">${cat} ${isKeep ? '· mantida na origem' : '→ destino'}</label>
      <input type="text" class="input" value="${escapeHtml(val)}" placeholder="(vazio = manter na origem)"
        oninput="currentProfile='personalizado'; folderMap['${cat}']=this.value.trim(); renderConfirmSummary()" />
    `;
    grid.appendChild(cell);
  }
}

function renderConfirmSummary() {
  const stats = computePlanStats();
  const move = getActionMode() === 'move';
  const tbody = document.getElementById('confirmTableBody');
  tbody.innerHTML = '';

  for (const [dest, info] of Object.entries(stats.byDest)) {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><b>${escapeHtml(dest)}</b></td><td>${info.count} imagem(ns)</td><td>${fmtBytes(info.bytes)}</td>`;
    tbody.appendChild(tr);
  }

  const trKeep = document.createElement('tr');
  trKeep.innerHTML = `<td style="color:var(--keep)">Mantidas na origem</td><td>${stats.kept} imagem(ns)</td><td>${fmtBytes(stats.keptBytes)}</td>`;
  tbody.appendChild(trKeep);

  const warnBox = document.getElementById('confirmBlockedWarn');
  if (stats.blocked > 0) {
    warnBox.classList.remove('hidden');
    warnBox.textContent = `${stats.blocked} item(ns) com falha de leitura ou identidade incompleta serão bloqueados e não sairão da origem.`;
  } else {
    warnBox.classList.add('hidden');
  }

  document.getElementById('confirmSpaceNote').textContent = move
    ? 'Mover retira os arquivos selecionados da pasta de origem e os coloca em uma pasta separada e reversível. Nenhuma foto é apagada pelo painel.'
    : 'Copiar duplica os arquivos selecionados para teste e não libera espaço em disco.';

  const btn = document.getElementById('btnConfirmExecute');
  btn.textContent = `${move ? 'Mover' : 'Copiar'} ${stats.toMove} imagem(ns)`;
  btn.disabled = stats.toMove === 0;
}

async function executeConfirmedPlan() {
  const move = getActionMode() === 'move';
  const preserve = document.getElementById('preserveSubCheck').checked;
  const outDir = document.getElementById('outDirInput').value.trim();

  const decisions = classifiedItems
    .filter(it => !it.error && it.has_identity)
    .map(it => ({ id: it.id, category: it.category }));

  try {
    await api('/api/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: currentSession.session_id,
        decisions,
        folder_map: folderMap,
        move,
        preserve_subfolders: preserve,
        out_dir: outDir,
        params: getSliderParams(),
        overrides,
      }),
    });
    document.getElementById('analyzingTitle').textContent = move ? 'Movendo imagens' : 'Copiando imagens';
    document.getElementById('analyzingFolder').textContent = outDir || 'Pasta reversível ao lado da origem';
    showView('viewAnalyzing');
    startPolling();
  } catch (e) {
    alert(e.message);
  }
}

function renderExecuteResult(r) {
  showView('viewConfirm');
  document.getElementById('confirmTitle').textContent = r.stopped_early ? 'Execução interrompida' : 'Execução concluída';
  document.getElementById('confirmFormBox').classList.add('hidden');
  const box = document.getElementById('confirmResultBox');
  box.classList.remove('hidden');

  const errors = r.counts.Erro || 0;
  const kept = r.counts.Mantidas || 0;
  const pending = Math.max(0, (r.total || 0) - (r.processed || 0));
  const movedOrCopied = Math.max(0, (r.processed || 0) - kept - errors);
  const hasReversibleMove = r.bytes_moved > 0;

  const statusNotice = errors > 0
    ? `<div class="notice notice-error">${errors} arquivo(s) falharam e foram preservados na origem. Confira o registro.</div>`
    : (r.stopped_early
      ? `<div class="notice notice-warn">Parada concluída com segurança: ${pending} item(ns) ficaram pendentes na origem.</div>`
      : '<div class="notice notice-ok">Operação finalizada sem erros.</div>');

  const volumeRow = hasReversibleMove
    ? `<tr><td>Movidas</td><td>${movedOrCopied}</td><td>${fmtBytes(r.bytes_moved)} (pasta reversível)</td></tr>`
    : `<tr><td>Copiadas</td><td>${movedOrCopied}</td><td>${fmtBytes(r.bytes_copied)} (cópia não libera espaço)</td></tr>`;

  box.innerHTML = `
    ${statusNotice}
    <div class="stack-sm">
      <div class="meta">Destino: <code>${escapeHtml(r.out_dir)}</code></div>
      <div class="meta">Registro CSV: <code>${escapeHtml(r.csv_path)}</code></div>
    </div>
    <table class="summary-table">
      <thead><tr><th>Situação</th><th>Quantidade</th><th>Observação</th></tr></thead>
      <tbody>
        ${volumeRow}
        <tr><td>Mantidas na origem</td><td>${kept}</td><td>Intactas</td></tr>
        <tr><td>Pendentes</td><td>${pending}</td><td>Não iniciadas</td></tr>
        <tr><td>Falhas</td><td>${errors}</td><td>Bloqueadas sem perda</td></tr>
      </tbody>
    </table>
    <div class="row" style="justify-content:flex-end; margin-top:8px">
      <button type="button" class="btn" onclick="openFolder('${r.out_dir.replace(/\\/g, '\\\\')}')">Abrir pasta</button>
      ${hasReversibleMove ? `<button type="button" class="btn btn-danger" onclick="openUndoModal('${r.csv_path.replace(/\\/g, '\\\\')}')">Desfazer movimentação</button>` : ''}
      <button type="button" class="btn btn-primary" onclick="goHome()">Nova análise</button>
    </div>
  `;
}

/* ================= MODAIS AUXILIARES ================= */
function openModal(id) { document.getElementById(id).classList.remove('hidden'); }
function closeModal(id) { document.getElementById(id).classList.add('hidden'); }

async function openFolder(p) {
  await api('/api/open-folder', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: p }),
  });
}

async function openBrowser(targetInputId) {
  browseState.targetInputId = targetInputId;
  openModal('browseModal');
  await browseDir(document.getElementById(targetInputId).value.trim());
}

async function browseDir(p) {
  try {
    const data = await api('/api/browse?path=' + encodeURIComponent(p || ''));
    browseState = { ...browseState, current: data.current, parent: data.parent };
    document.getElementById('browseCurrent').textContent = data.current || 'Unidades';
    document.getElementById('btnUpDir').disabled = !data.current;
    const list = document.getElementById('browseList');
    list.innerHTML = '';
    for (const d of data.dirs) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dir-btn';
      btn.textContent = d.name;
      btn.onclick = () => browseDir(d.path);
      list.appendChild(btn);
    }
  } catch (e) { alert(e.message); }
}

function selectCurrentDir() {
  if (browseState.current) document.getElementById(browseState.targetInputId).value = browseState.current;
  closeModal('browseModal');
}

function openUndoModal(csvPath) {
  document.getElementById('undoCsvInput').value = csvPath || '';
  document.getElementById('undoResult').textContent = '';
  openModal('undoModal');
}

async function runUndo() {
  const csv_path = document.getElementById('undoCsvInput').value.trim();
  if (!csv_path) return;
  try {
    const data = await api('/api/undo', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv_path }),
    });
    document.getElementById('undoResult').textContent =
      `Concluído: ${data.result.restored} restaurado(s), ${data.result.skipped} ignorado(s), ${data.result.errors} erro(s).`;
  } catch (e) {
    document.getElementById('undoResult').textContent = 'Erro: ' + e.message;
  }
}

init();
