'use strict';

/* PaperRead local workbench — vanilla JS, no build step. */

const $ = (id) => document.getElementById(id);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const enc = encodeURIComponent;

const STATUS_LABELS = {
  queued: '排队中',
  parsing: '解析 PDF',
  uploading: '上传论文',
  generating: '模型撰写',
  finalizing: '校验版式',
  done: '已完成',
  failed: '失败',
  paused: '已暂停',
  canceled: '已取消',
};
const ACTIVE = new Set(['queued', 'parsing', 'uploading', 'generating', 'finalizing']);
const STEP_ORDER = ['queued', 'parsing', 'uploading', 'generating', 'finalizing', 'done'];
const PROGRESS_STEPS = [
  ['parsing', '解析 PDF'],
  ['uploading', '上传论文'],
  ['generating', '模型撰写'],
  ['finalizing', '校验版式'],
];

const state = {
  runs: [],
  folders: [],
  collapsedFolders: new Set(),
  selectedRunIds: new Set(),
  selectionAnchorId: null,
  dragging: false,
  draggingRunIds: [],
  currentId: null,
  job: null,
  markdown: '',
  meta: null,
  renderWarnings: [],
  dirty: false,
  renderSeq: 0,
  saveSeq: 0,
  renderTimer: null,
  saveTimer: null,
  pollTimer: null,
  polling: false,
  settings: null,
  health: null,
  view: 'workbench',
  pendingReplace: null,
};
let toastTimer = null;
let crop = null;

/* ------------------------------------------------------------------ utils */
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function isActive(status) { return ACTIVE.has(status); }
function statusLabel(status) { return STATUS_LABELS[status] || status || ''; }

function fmtTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  const now = new Date();
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `今天 ${time}`;
  return `${d.getMonth() + 1}月${d.getDate()}日 ${time}`;
}

function fmtDuration(seconds) {
  const s = Number(seconds) || 0;
  if (s < 60) return `${Math.round(s)} 秒`;
  return `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`;
}

function toast(message, type = 'info', duration = 3600) {
  const el = $('toast');
  el.textContent = message;
  el.className = 'toast show' + (type === 'error' ? ' error' : '');
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => { if (!el.classList.contains('show')) el.hidden = true; }, 240);
  }, duration);
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: { ...(opts.headers || {}) } };
  const body = opts.body;
  if (body !== undefined && body !== null) {
    if (typeof body === 'string' || body instanceof Blob || body instanceof ArrayBuffer || body instanceof FormData) {
      init.body = body;
    } else {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `请求失败（HTTP ${res.status}）`);
    err.status = res.status;
    throw err;
  }
  return data;
}

async function copyText(text, label = '内容') {
  if (!text) { toast('没有可复制的内容', 'error'); return false; }
  try {
    await navigator.clipboard.writeText(text);
    toast(`${label}已复制`);
    return true;
  } catch (_) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      if (ok) { toast(`${label}已复制`); return true; }
    } catch (_) { /* fall through */ }
    toast('复制失败，请手动选择后复制', 'error');
    return false;
  }
}

/* ---------------------------------------------------------------- badges */
function updateBadges(data) {
  const cfg = (data && data.settings) || data || {};
  if (!cfg || !Object.keys(cfg).length) return;
  const model = cfg.model || 'deepseek-flash';
  const eff = cfg.thinking === false ? '思考关' : (cfg.reasoning_effort || 'high');
  $('modelBadge').textContent = `${model} · ${eff}`;
  const keyOk = !!cfg.api_key_configured;
  const kb = $('keyBadge');
  kb.textContent = keyOk ? 'API Key 已配置' : '未配置 API Key';
  kb.className = 'pill ' + (keyOk ? 'pill-ok' : 'pill-warn');
  if (state.view === 'settings') {
    $('keyHint').textContent = keyOk
      ? 'DeepSeek API Key 已配置（来自 .env）'
      : '未配置：请在项目根目录 .env 中设置 DEEPSEEK_API_KEY 并重启';
  }
}

async function refreshHealth() {
  try {
    const h = await api('/api/health');
    state.health = h;
    updateBadges(h);
  } catch (e) {
    $('keyBadge').textContent = '服务未连接';
    $('keyBadge').className = 'pill pill-err';
  }
}

/* ----------------------------------------------------------------- views */
function setView(view) {
  state.view = view;
  $$('.tab').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
  try {
    history.replaceState(null, '', view === 'settings' ? '#settings' : '#workbench');
  } catch (_) { /* ignore */ }
  if (view === 'settings') loadSettings();
  window.scrollTo({ top: 0 });
}

/* -------------------------------------------------------------- run list */
function folderKey(folderId) { return folderId || '__uncat__'; }

function readCollapsedFolders() {
  try {
    const raw = localStorage.getItem('paperread.collapsedFolders');
    const parsed = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed : []);
  } catch (_) {
    return new Set();
  }
}

function persistCollapsedFolders() {
  try {
    localStorage.setItem('paperread.collapsedFolders', JSON.stringify([...state.collapsedFolders]));
  } catch (_) { /* ignore */ }
}

function getVisibleRunIds() {
  const list = $('runList');
  if (!list) return [];
  return Array.from(list.querySelectorAll('.run-item'))
    .filter((el) => !el.closest('.folder-children[hidden]'))
    .map((el) => el.dataset.runId)
    .filter(Boolean);
}

function updateDragHint() {
  const hint = $('dragHint');
  if (!hint) return;
  const show = state.folders.length > 0 && state.runs.length > 0;
  hint.hidden = !show;
  if (!show) return;
  const visible = new Set(getVisibleRunIds());
  const count = [...state.selectedRunIds].filter((id) => visible.has(id)).length;
  hint.textContent = count > 1
    ? `已选 ${count} 篇论文：拖到文件夹即可移动`
    : '按住 Ctrl/⌘ 或 Shift 多选，再拖到文件夹';
}

function updateRunSelectionClasses() {
  const list = $('runList');
  if (!list) return;
  for (const el of list.querySelectorAll('.run-item')) {
    const selected = state.selectedRunIds.has(el.dataset.runId);
    el.classList.toggle('selected', selected);
    el.setAttribute('aria-selected', selected ? 'true' : 'false');
  }
  updateDragHint();
}

function pruneRunSelection() {
  const present = new Set(state.runs.map((r) => r.id));
  state.selectedRunIds = new Set([...state.selectedRunIds].filter((id) => present.has(id)));
  if (state.selectionAnchorId && !present.has(state.selectionAnchorId)) state.selectionAnchorId = null;
}

function pruneSelectionToVisible() {
  const visible = new Set(getVisibleRunIds());
  state.selectedRunIds = new Set([...state.selectedRunIds].filter((id) => visible.has(id)));
  if (state.selectionAnchorId && !visible.has(state.selectionAnchorId)) state.selectionAnchorId = null;
  updateRunSelectionClasses();
}

function clearRunSelection() {
  if (!state.selectedRunIds.size && !state.selectionAnchorId) return;
  state.selectedRunIds = new Set();
  state.selectionAnchorId = null;
  updateRunSelectionClasses();
}

function renderRunItem(r) {
  const title = r.title || r.filename || '未命名';
  const selected = state.selectedRunIds.has(r.id);
  const classes = ['run-item'];
  if (r.id === state.currentId) classes.push('active');
  if (selected) classes.push('selected');
  return `<div class="${classes.join(' ')}" role="button" tabindex="0" draggable="true" data-run-id="${escapeHtml(r.id)}" aria-label="打开 ${escapeHtml(title)}" aria-selected="${selected ? 'true' : 'false'}">
    <span class="run-dot status-${escapeHtml(r.status || '')}"></span>
    <span class="run-text">
      <span class="run-name">${escapeHtml(title)}</span>
      <span class="run-sub">${escapeHtml(r.filename || '')} · ${escapeHtml(fmtTime(r.created_at))}</span>
    </span>
    <span class="run-status">${escapeHtml(statusLabel(r.status))}</span>
    <button class="run-more" type="button" data-run-menu="${escapeHtml(r.id)}" title="更多操作" aria-label="更多操作">⋯</button>
  </div>`;
}

function renderFolderBlock(folderId, name, runs, isReal) {
  const key = folderKey(folderId);
  const collapsed = state.collapsedFolders.has(key);
  const children = runs.length
    ? runs.map(renderRunItem).join('')
    : `<div class="folder-empty">${isReal ? '空文件夹' : '暂无未分类论文'}</div>`;
  return `<div class="folder-block" data-folder-block="${escapeHtml(key)}">
    <div class="folder-head">
      <button class="folder-toggle" type="button" data-folder-toggle="${escapeHtml(key)}" aria-expanded="${collapsed ? 'false' : 'true'}">
        <span class="folder-caret">${collapsed ? '▸' : '▾'}</span>
        <span class="folder-name">${escapeHtml(name)}</span>
        <span class="folder-count">${runs.length}</span>
      </button>
      ${isReal ? `<button class="folder-more" type="button" data-folder-menu="${escapeHtml(folderId)}" title="文件夹操作" aria-label="文件夹操作">⋯</button>` : ''}
    </div>
    <div class="folder-children"${collapsed ? ' hidden' : ''}>${children}</div>
  </div>`;
}

function renderRunList() {
  const container = $('runList');
  if (!state.runs.length && !state.folders.length) {
    container.innerHTML = '<div class="run-empty">还没有论文。把 PDF 拖进来，或点右上角“＋ 论文”。</div>';
    updateDragHint();
    return;
  }
  const known = new Set(state.folders.map((f) => f.id));
  const groups = state.folders.map((folder) => renderFolderBlock(
    folder.id,
    folder.name,
    state.runs.filter((r) => r.folder_id === folder.id),
    true,
  ));
  const uncategorized = state.runs.filter((r) => !r.folder_id || !known.has(r.folder_id));
  if (uncategorized.length || state.folders.length) {
    groups.push(renderFolderBlock('', '未分类', uncategorized, false));
  }
  container.innerHTML = groups.join('');
  updateDragHint();
}

async function refreshRuns() {
  try {
    const data = await api('/api/runs');
    state.runs = data.runs || [];
    state.folders = data.folders || [];
    pruneRunSelection();
    if (!state.dragging) renderRunList();
  } catch (e) {
    // polling errors are transient; don't spam the user
    console.warn('refreshRuns failed', e);
  }
}

/* --------------------------------------------------------------- folders */
function closeItemMenu() {
  const menu = $('itemMenu');
  if (!menu || menu.hidden) return;
  menu.hidden = true;
  menu.innerHTML = '';
  delete menu.dataset.runId;
  delete menu.dataset.folderId;
}

function positionItemMenu(menu, anchor) {
  menu.hidden = false;
  const rect = anchor.getBoundingClientRect();
  const menuRect = menu.getBoundingClientRect();
  const margin = 8;
  let left = rect.right - menuRect.width;
  left = Math.max(margin, Math.min(left, window.innerWidth - menuRect.width - margin));
  let top = rect.bottom + 4;
  if (top + menuRect.height > window.innerHeight - margin) {
    top = rect.top - menuRect.height - 4;
  }
  top = Math.max(margin, Math.min(top, window.innerHeight - menuRect.height - margin));
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

function openRunMenu(anchor, runId) {
  const run = state.runs.find((r) => r.id === runId);
  if (!run) return;
  const menu = $('itemMenu');
  const currentFolder = run.folder_id || '';
  const items = ['<div class="menu-label">移动到</div>'];
  items.push(`<button type="button" class="menu-item${currentFolder ? '' : ' checked'}" data-move-run="${escapeHtml(run.id)}" data-folder-id="" role="menuitem"><span class="menu-check">${currentFolder ? '' : '✓'}</span>未分类</button>`);
  for (const folder of state.folders) {
    const checked = currentFolder === folder.id;
    items.push(`<button type="button" class="menu-item${checked ? ' checked' : ''}" data-move-run="${escapeHtml(run.id)}" data-folder-id="${escapeHtml(folder.id)}" role="menuitem"><span class="menu-check">${checked ? '✓' : ''}</span>${escapeHtml(folder.name)}</button>`);
  }
  if (!state.folders.length) {
    items.push('<div class="menu-note">还没有文件夹，点上方“＋ 文件夹”新建。</div>');
  }
  items.push('<div class="menu-sep"></div>');
  if (isActive(run.status)) {
    items.push('<div class="menu-note">任务进行中，暂停或取消后才能删除。</div>');
  } else {
    items.push(`<button type="button" class="menu-item danger" data-delete-run="${escapeHtml(run.id)}" role="menuitem">删除论文</button>`);
  }
  menu.dataset.runId = run.id;
  delete menu.dataset.folderId;
  menu.innerHTML = items.join('');
  positionItemMenu(menu, anchor);
}

function openFolderMenu(anchor, folderId) {
  const folder = state.folders.find((f) => f.id === folderId);
  if (!folder) return;
  const menu = $('itemMenu');
  menu.dataset.folderId = folderId;
  delete menu.dataset.runId;
  menu.innerHTML = `<button type="button" class="menu-item" data-folder-action="rename" role="menuitem">重命名文件夹</button>
    <button type="button" class="menu-item danger" data-folder-action="delete" role="menuitem">删除文件夹</button>`;
  positionItemMenu(menu, anchor);
}

async function createFolder() {
  const name = window.prompt('新建文件夹\n请输入文件夹名称（不超过 40 个字）：');
  if (name === null) return;
  try {
    await api('/api/folders', { method: 'POST', body: { name } });
    await refreshRuns();
    toast('文件夹已创建');
  } catch (e) {
    toast('创建文件夹失败：' + e.message, 'error');
  }
}

async function renameFolder(folderId) {
  const folder = state.folders.find((f) => f.id === folderId);
  if (!folder) return;
  const name = window.prompt('重命名文件夹', folder.name);
  if (name === null || name.trim() === folder.name) return;
  try {
    await api(`/api/folders/${enc(folderId)}`, { method: 'PATCH', body: { name } });
    await refreshRuns();
    toast('文件夹已重命名');
  } catch (e) {
    toast('重命名失败：' + e.message, 'error');
  }
}

async function deleteFolder(folderId) {
  const folder = state.folders.find((f) => f.id === folderId);
  if (!folder) return;
  if (!window.confirm(`删除文件夹「${folder.name}」？\n\n其中的论文会移到“未分类”，不会被删除。`)) return;
  try {
    await api(`/api/folders/${enc(folderId)}`, { method: 'DELETE' });
    state.collapsedFolders.delete(folderId);
    persistCollapsedFolders();
    await refreshRuns();
    toast('文件夹已删除，论文已移到未分类');
  } catch (e) {
    toast('删除文件夹失败：' + e.message, 'error');
  }
}

async function moveRunsToFolder(runIds, folderId) {
  closeItemMenu();
  const target = folderId || null;
  const ids = [...new Set(runIds || [])].filter((id) => state.runs.some((r) => r.id === id));
  const changed = ids.filter((id) => {
    const run = state.runs.find((r) => r.id === id);
    return run && (run.folder_id || null) !== target;
  });
  if (!changed.length) return;
  try {
    const results = await Promise.allSettled(changed.map((id) => api(`/api/runs/${enc(id)}/folder`, {
      method: 'POST',
      body: { folder_id: target },
    })));
    const succeeded = [];
    const failed = [];
    results.forEach((result, index) => {
      if (result.status === 'fulfilled') succeeded.push(changed[index]);
      else failed.push({ id: changed[index], reason: result.reason });
    });
    if (succeeded.includes(state.currentId) && state.job) state.job.folder_id = target;
    if (succeeded.length && target) {
      state.collapsedFolders.delete(target);
      persistCollapsedFolders();
    }
    await refreshRuns();
    if (succeeded.length) {
      const folder = target ? state.folders.find((f) => f.id === target) : null;
      if (folder) {
        toast(succeeded.length > 1 ? `已将 ${succeeded.length} 篇移到「${folder.name}」` : `已移到「${folder.name}」`);
      } else {
        toast(succeeded.length > 1 ? `已将 ${succeeded.length} 篇移到未分类` : '已移到未分类');
      }
    }
    if (failed.length) {
      if (!succeeded.length) throw failed[0].reason;
      toast(`已移动 ${succeeded.length} 篇，另有 ${failed.length} 篇失败：${failed[0].reason.message}`, 'error', 5000);
    }
  } catch (e) {
    toast('移动失败：' + e.message, 'error');
  }
}

async function moveRunToFolder(runId, folderId) {
  return moveRunsToFolder([runId], folderId);
}

/* ---------------------------------------------------------- drag & drop */
function beginRunDrag(e) {
  const item = e.target.closest('.run-item');
  if (!item || !e.dataTransfer) return;
  if (e.target.closest('button')) {
    e.preventDefault();
    return;
  }
  const id = item.dataset.runId;
  if (!id) return;
  let ids;
  if (state.selectedRunIds.has(id)) {
    const visible = new Set(getVisibleRunIds());
    ids = [...state.selectedRunIds].filter((rid) => visible.has(rid));
    if (!ids.length) ids = [id];
  } else {
    state.selectedRunIds = new Set([id]);
    state.selectionAnchorId = id;
    updateRunSelectionClasses();
    ids = [id];
  }
  state.dragging = true;
  state.draggingRunIds = ids;
  closeItemMenu();
  e.dataTransfer.effectAllowed = 'move';
  e.dataTransfer.setData('text/plain', ids.join(','));
  e.dataTransfer.setData('application/x-paperread-run-ids', JSON.stringify(ids));
  const list = $('runList');
  if (list) {
    for (const rid of ids) {
      const el = list.querySelector(`.run-item[data-run-id="${CSS.escape(rid)}"]`);
      if (el) el.classList.add('dragging');
    }
  }
  document.body.classList.add('is-dragging-runs');
}

function overRunDrop(e) {
  if (!state.dragging || !state.draggingRunIds.length) return;
  const block = e.target.closest('.folder-block');
  if (!block) return;
  e.preventDefault();
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
  for (const el of $('runList').querySelectorAll('.folder-block.drag-over')) {
    if (el !== block) el.classList.remove('drag-over');
  }
  block.classList.add('drag-over');
}

function leaveRunDrop(e) {
  const block = e.target.closest('.folder-block');
  if (!block) return;
  const next = e.relatedTarget;
  if (!(next instanceof Node) || !block.contains(next)) {
    block.classList.remove('drag-over');
  }
}

function dropOnFolder(e) {
  if (!state.dragging || !state.draggingRunIds.length) return;
  const block = e.target.closest('.folder-block');
  if (!block) return;
  e.preventDefault();
  const ids = state.draggingRunIds.slice();
  const targetKey = block.dataset.folderBlock || '';
  const folderId = targetKey === '__uncat__' ? null : targetKey;
  for (const el of $('runList').querySelectorAll('.folder-block.drag-over')) {
    el.classList.remove('drag-over');
  }
  moveRunsToFolder(ids, folderId);
}

function endRunDrag() {
  document.body.classList.remove('is-dragging-runs');
  const list = $('runList');
  if (list) {
    list.querySelectorAll('.run-item.dragging').forEach((el) => el.classList.remove('dragging'));
    list.querySelectorAll('.folder-block.drag-over').forEach((el) => el.classList.remove('drag-over'));
  }
  state.dragging = false;
  state.draggingRunIds = [];
  renderRunList();
}

function clearCurrentSelection() {
  clearTimeout(state.renderTimer);
  clearTimeout(state.saveTimer);
  state.renderSeq += 1;
  state.saveSeq += 1;
  state.currentId = null;
  state.job = null;
  state.markdown = '';
  state.meta = null;
  state.renderWarnings = [];
  state.dirty = false;
  state.selectedRunIds = new Set();
  state.selectionAnchorId = null;
  $('jobView').hidden = true;
  $('emptyState').hidden = false;
  $('jobError').hidden = true;
  $('jobNotice').hidden = true;
  $('jobWarnings').hidden = true;
  $('editor').value = '';
  renderRunList();
}

async function deleteRun(runId) {
  closeItemMenu();
  const run = state.runs.find((r) => r.id === runId);
  if (!run) return;
  if (isActive(run.status)) {
    toast('任务进行中，请先暂停或取消', 'error');
    return;
  }
  const title = run.title || run.filename || '未命名';
  const ok = window.confirm(
    `删除论文「${title}」？\n\n会同时删除本地保存的 PDF、图片、稿件和生成记录，无法恢复。`,
  );
  if (!ok) return;
  const wasCurrent = state.currentId === runId;
  try {
    await api(`/api/runs/${enc(runId)}`, { method: 'DELETE' });
    await refreshRuns();
    if (wasCurrent) {
      clearCurrentSelection();
      if (state.runs.length) await selectRun(state.runs[0].id);
    }
    stopPollingIfIdle();
    toast('论文已删除');
  } catch (e) {
    toast('删除失败：' + e.message, 'error');
    await refreshRuns();
  }
}

/* ---------------------------------------------------------------- chrome */
function renderSteps(status) {
  const cur = STEP_ORDER.indexOf(status);
  $('progressSteps').innerHTML = PROGRESS_STEPS.map(([st, label]) => {
    const idx = STEP_ORDER.indexOf(st);
    const cls = cur > idx ? 'done' : (cur === idx ? 'active' : '');
    return `<span class="pstep ${cls}">${label}</span>`;
  }).join('');
}

function updateWarnings() {
  const job = state.job;
  const all = [];
  const add = (x) => { if (x && !all.includes(x)) all.push(x); };
  if (job) (job.warnings || []).forEach(add);
  if (job && job.status === 'done') (state.renderWarnings || []).forEach(add);
  const box = $('jobWarnings');
  if (!all.length) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  box.hidden = false;
  box.innerHTML = '<strong>需要留意</strong><ul>' + all.map((w) => `<li>${escapeHtml(w)}</li>`).join('') + '</ul>';
}

function updateChrome() {
  const job = state.job;
  if (!job) return;
  $('emptyState').hidden = true;
  $('jobView').hidden = false;

  $('jobFilename').textContent = job.filename || '';
  const titleFallback = job.status === 'done'
    ? '（未命名文章）'
    : (['failed', 'paused', 'canceled'].includes(job.status) ? '（尚未生成文章）' : '正在生成…');
  $('jobTitle').textContent = job.title || titleFallback;
  const chip = $('jobStatus');
  chip.textContent = statusLabel(job.status);
  chip.className = 'status-chip status-' + (job.status || '');
  $('jobDuration').textContent = job.duration_s != null ? `用时 ${fmtDuration(job.duration_s)}` : '';

  const active = isActive(job.status);
  const paused = job.status === 'paused';
  const canceled = job.status === 'canceled';
  $('jobProgress').hidden = !active;
  if (active) {
    const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
    $('progressMessage').textContent = job.message || '处理中…';
    $('progressPct').textContent = `${pct}%`;
    $('progressFill').style.width = `${pct}%`;
    renderSteps(job.status);
  }

  const failed = job.status === 'failed';
  $('jobError').hidden = !failed;
  if (failed) {
    $('jobError').innerHTML = '<strong>生成失败</strong>' + escapeHtml(job.error || '未知错误');
  }

  $('pauseBtn').hidden = !active;
  $('pauseBtn').disabled = !active || !!job.pause_requested || !!job.cancel_requested;
  $('pauseBtn').textContent = job.pause_requested ? '正在暂停…' : '暂停';
  $('resumeBtn').hidden = !paused;
  $('resumeBtn').disabled = false;
  $('cancelTaskBtn').hidden = !(active || paused);
  $('cancelTaskBtn').disabled = !!job.cancel_requested;
  $('cancelTaskBtn').textContent = job.cancel_requested ? '正在取消…' : '取消任务';

  let notice = '';
  if (paused) {
    notice = '任务已暂停。点击“继续”后，会重新解析 PDF，并重新请求模型生成（暂停前未完成的生成不会保留）。';
  } else if (canceled) {
    notice = '任务已取消。可以点击“重新生成”，或在上方论文目录中删除这篇论文。';
  } else if (active && job.cancel_requested) {
    notice = '正在取消：等待当前步骤停止…';
  } else if (active && job.pause_requested) {
    notice = '正在暂停：等待当前步骤停止…';
  }
  $('jobNotice').hidden = !notice;
  $('jobNotice').textContent = notice;

  const done = job.status === 'done';
  $('copyWechatBtn').hidden = !done;
  $('downloadHtmlBtn').hidden = !done;
  $('downloadImagesBtn').hidden = !done;
  $('regenBtn').hidden = !(done || failed || canceled);
  $('regenBtn').disabled = false;
  $('workspace').hidden = !done;
  updateWarnings();
}

function updateMetaPanel() {
  const meta = state.meta || {};
  $('metaTitle').textContent = meta.title || '—';
  $('metaAuthor').textContent = meta.author || '—';
  $('metaDigest').textContent = meta.digest || '—';
  $('metaLink').textContent = meta.original_url || '—';
}

function updateUsedBadges() {
  const used = new Set((state.meta && state.meta.used_figures) || []);
  $$('#figureGrid .figure-card').forEach((card) => {
    const n = Number(card.dataset.fig);
    const flag = card.querySelector('.used-flag');
    if (!flag) return;
    const isUsed = used.has(n);
    flag.textContent = isUsed ? '正文已使用' : '正文未使用';
    flag.classList.toggle('unused', !isUsed);
  });
}

/* -------------------------------------------------------------- workspace */
function enterWorkspace() {
  clearTimeout(state.renderTimer);
  clearTimeout(state.saveTimer);
  state.renderSeq += 1;
  state.saveSeq += 1;
  state.renderWarnings = [];
  state.meta = null;
  state.dirty = false;
  $('editor').value = state.markdown || '';
  $('saveState').textContent = '';
  $('downloadImagesBtn').href = `/api/runs/${enc(state.currentId)}/images.zip`;
  renderFigurePanel();
  renderCoverPanel();
  updateMetaPanel();
  updateChrome();
  scheduleRender(true);
}

function renderFigurePanel() {
  const job = state.job;
  const grid = $('figureGrid');
  const figs = (job && job.figures) || [];
  if (!figs.length) {
    grid.innerHTML = '<div class="figures-empty">没有自动识别到正文图（Fig. N）。如果论文中有图，可能是扫描版或图注格式特殊；正文仍可生成，但这一版暂不支持手动新增图片。</div>';
    $('figureCount').textContent = '';
    return;
  }
  const used = new Set((state.meta && state.meta.used_figures) || []);
  const id = enc(state.currentId);
  const v = enc((job && job.updated_at) || Date.now());
  grid.innerHTML = figs.map((fig) => {
    const n = Number(fig.number);
    const isUsed = used.has(n);
    const src = `/api/runs/${id}/figures/${n}?v=${v}`;
    const caption = fig.caption || '';
    const shortCap = caption.length > 150 ? caption.slice(0, 150) + '…' : (caption || '（无图注）');
    return `<div class="figure-card" data-fig="${n}">
      <div class="figure-thumb"><img loading="lazy" src="${src}" alt="图${n}" /></div>
      <div class="figure-body">
        <div class="figure-head"><strong>图${n}</strong><span>第${Number(fig.page) || '?'}页 · ${Number(fig.width) || 0}×${Number(fig.height) || 0}</span></div>
        <div class="figure-caption" title="${escapeHtml(caption)}">${escapeHtml(shortCap)}</div>
        <div class="figure-flags"><span class="used-flag ${isUsed ? '' : 'unused'}">${isUsed ? '正文已使用' : '正文未使用'}</span></div>
        <div class="figure-actions">
          <button type="button" class="mini-btn" data-fig-action="replace" data-n="${n}">替换</button>
          <button type="button" class="mini-btn" data-fig-action="recrop" data-n="${n}">重新裁剪</button>
          <button type="button" class="mini-btn" data-fig-action="insert" data-n="${n}">插入正文</button>
        </div>
      </div>
    </div>`;
  }).join('');
  $('figureCount').textContent = `${figs.length} 张`;
}

function renderCoverPanel() {
  const job = state.job;
  const cover = job && job.cover;
  const figs = (job && job.figures) || [];
  const panel = $('coverPanel');
  if (!cover || !cover.file) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const id = enc(state.currentId);
  const v = enc(job.updated_at || Date.now());
  $('coverImg').src = `/api/runs/${id}/cover.jpg?v=${v}`;
  $('coverInfo').textContent = `${cover.width || '?'}×${cover.height || '?'} · 来源：图${cover.source_figure ?? '?'}`;
  const sel = $('coverSource');
  sel.innerHTML = figs.map((f) => {
    const n = Number(f.number);
    return `<option value="${n}" ${n === Number(cover.source_figure) ? 'selected' : ''}>封面来源：图${n}</option>`;
  }).join('');
  $('downloadCoverBtn').href = `/api/runs/${id}/cover.jpg?v=${Date.now()}`;
  $('downloadCoverBtn').setAttribute('download', '封面.jpg');
  $('downloadImagesBtn').href = `/api/runs/${id}/images.zip`;
}

function applyAssetJob(job) {
  if (!job) return;
  state.job = job;
  updateChrome();
  renderFigurePanel();
  renderCoverPanel();
  scheduleRender(true);
}

/* --------------------------------------------------------------- preview */
function scheduleRender(immediate = false) {
  clearTimeout(state.renderTimer);
  state.renderTimer = setTimeout(renderNow, immediate ? 0 : 220);
}

async function renderNow() {
  if (!state.currentId || !state.job || state.job.status !== 'done') return;
  const id = state.currentId;
  const md = $('editor').value;
  const seq = ++state.renderSeq;
  try {
    const res = await api(`/api/runs/${enc(id)}/render`, { method: 'POST', body: { markdown: md } });
    if (seq !== state.renderSeq || state.currentId !== id) return;
    state.meta = res.meta || {};
    state.renderWarnings = res.warnings || [];
    $('previewTitle').textContent = state.meta.title || '（未填写题目）';
    $('previewBody').innerHTML = res.html || '';
    updateMetaPanel();
    updateUsedBadges();
    updateWarnings();
  } catch (e) {
    if (seq === state.renderSeq && state.currentId === id) {
      toast('预览渲染失败：' + e.message, 'error');
    }
  }
}

/* ---------------------------------------------------------------- autosave */
function scheduleSave() {
  if (!state.job || state.job.status !== 'done') return;
  state.dirty = true;
  $('saveState').textContent = '编辑中…';
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(saveNow, 800);
}

async function saveNow() {
  if (!state.currentId || !state.job || state.job.status !== 'done') return;
  if (!state.dirty) return;
  const id = state.currentId;
  const md = $('editor').value;
  const seq = ++state.saveSeq;
  state.dirty = false;
  try {
    const res = await api(`/api/runs/${enc(id)}/markdown`, { method: 'POST', body: { markdown: md } });
    if (state.currentId !== id) return;
    if (!state.dirty) {
      $('saveState').textContent = '已保存 ' + new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }
    if (res && res.title) {
      const run = state.runs.find((r) => r.id === id);
      if (run && run.title !== res.title) {
        run.title = res.title;
        renderRunList();
      }
    }
  } catch (e) {
    if (state.currentId === id) {
      state.dirty = true;
      $('saveState').textContent = '保存失败';
      toast('自动保存失败：' + e.message, 'error');
    }
  }
}

async function flushSave() {
  clearTimeout(state.saveTimer);
  if (state.dirty) await saveNow();
}

/* ------------------------------------------------------------------ runs */
function toggleRunSelection(id) {
  const next = new Set(state.selectedRunIds);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  state.selectedRunIds = next;
  state.selectionAnchorId = id;
  updateRunSelectionClasses();
}

function selectRunRange(id) {
  const ids = getVisibleRunIds();
  const anchor = state.selectionAnchorId || state.currentId;
  const start = ids.indexOf(anchor);
  const end = ids.indexOf(id);
  if (start === -1 || end === -1) {
    state.selectedRunIds = new Set([id]);
    state.selectionAnchorId = id;
  } else {
    const [lo, hi] = start <= end ? [start, end] : [end, start];
    state.selectedRunIds = new Set(ids.slice(lo, hi + 1));
  }
  updateRunSelectionClasses();
}

async function selectRun(id) {
  const alreadyOpen = state.currentId === id && !!state.job;
  const alreadySelected = state.selectedRunIds.size === 1 && state.selectedRunIds.has(id);
  state.selectedRunIds = new Set([id]);
  state.selectionAnchorId = id;
  if (alreadyOpen) {
    if (!alreadySelected) updateRunSelectionClasses();
    return;
  }
  await flushSave();
  clearTimeout(state.renderTimer);
  clearTimeout(state.saveTimer);
  state.renderSeq += 1;
  state.saveSeq += 1;
  state.currentId = id;
  state.job = null;
  state.markdown = '';
  state.meta = null;
  state.renderWarnings = [];
  renderRunList();
  try {
    const data = await api(`/api/runs/${enc(id)}`);
    if (state.currentId !== id) return;
    state.job = data.job;
    state.markdown = data.markdown || '';
    updateChrome();
    if (state.job.status === 'done') enterWorkspace();
    if (isActive(state.job.status)) ensurePolling();
    stopPollingIfIdle();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []).filter((f) => /\.pdf$/i.test(f.name) || f.type === 'application/pdf');
  if (!files.length) {
    toast('请选择 PDF 文件', 'error');
    return;
  }
  await flushSave();
  const newIds = [];
  for (const f of files) {
    try {
      const res = await api('/api/runs', {
        method: 'POST',
        body: f,
        headers: { 'Content-Type': 'application/pdf', 'X-Filename': enc(f.name) },
      });
      if (res && res.id) newIds.push(res.id);
    } catch (e) {
      toast(`「${f.name}」提交失败：${e.message}`, 'error', 5000);
    }
  }
  $('fileInput').value = '';
  if (!newIds.length) return;
  await refreshRuns();
  await selectRun(newIds[0]);
  ensurePolling();
  toast(newIds.length > 1 ? `已提交 ${newIds.length} 篇论文，会逐篇生成` : '已提交，开始生成…');
}

async function regenerate() {
  if (!state.currentId) return;
  if (!window.confirm('重新生成一篇新的文章？当前这篇和它的编辑不会被改动。')) return;
  await flushSave();
  try {
    const res = await api(`/api/runs/${enc(state.currentId)}/regenerate`, { method: 'POST', body: {} });
    await refreshRuns();
    await selectRun(res.id);
    ensurePolling();
    toast('已提交重新生成');
  } catch (e) {
    toast('重新生成失败：' + e.message, 'error');
  }
}

async function taskAction(action) {
  if (!state.currentId || !state.job) return;
  const job = state.job;
  if (action === 'pause') {
    if (!isActive(job.status) || job.pause_requested || job.cancel_requested) return;
    if (job.status !== 'queued') {
      const ok = window.confirm('暂停会中止当前正在进行的步骤；点击“继续”后会重新解析 PDF，并重新请求模型生成。\n\n是否暂停？');
      if (!ok) return;
    }
  } else if (action === 'resume') {
    if (job.status !== 'paused') return;
  } else if (action === 'cancel') {
    if (!(isActive(job.status) || job.status === 'paused') || job.cancel_requested) return;
    const ok = window.confirm('取消当前任务？\n\n已保存的本地解析结果会保留；已取消的任务可以重新生成或删除。');
    if (!ok) return;
  } else {
    return;
  }
  const id = state.currentId;
  try {
    const res = await api(`/api/runs/${enc(id)}/${action}`, { method: 'POST', body: {} });
    if (state.currentId === id && res.job) {
      state.job = res.job;
      updateChrome();
    }
    await refreshRuns();
    if (action === 'resume') {
      ensurePolling();
      toast('已继续，排队中…');
    } else if (state.job && !isActive(state.job.status)) {
      stopPollingIfIdle();
      toast(action === 'pause' ? '已暂停' : '已取消');
    } else {
      ensurePolling();
      toast(action === 'pause' ? '正在暂停…' : '正在取消…');
    }
  } catch (e) {
    toast('操作失败：' + e.message, 'error');
    await refreshRuns();
  }
}

/* ---------------------------------------------------------------- polling */
function ensurePolling() {
  if (!state.pollTimer) state.pollTimer = setInterval(pollTick, 1500);
}

function stopPollingIfIdle() {
  const active = state.runs.some((r) => isActive(r.status)) || (state.job && isActive(state.job.status));
  if (!active && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function pollTick() {
  if (state.polling) return;
  state.polling = true;
  try {
    await refreshRuns();
    const id = state.currentId;
    if (id && state.job && isActive(state.job.status)) {
      const data = await api(`/api/runs/${enc(id)}`);
      if (state.currentId !== id) return;
      const newJob = data.job;
      const wasActive = isActive(state.job.status);
      state.job = newJob;
      if (isActive(newJob.status)) {
        updateChrome();
      } else {
        updateChrome();
        if (newJob.status === 'done' && wasActive) {
          state.markdown = data.markdown || '';
          enterWorkspace();
        }
      }
    }
  } catch (e) {
    console.warn('poll failed', e);
  } finally {
    state.polling = false;
    stopPollingIfIdle();
  }
}

/* -------------------------------------------------------- copy / download */
async function writeRich(html, text) {
  try {
    if (navigator.clipboard && window.ClipboardItem) {
      await navigator.clipboard.write([new ClipboardItem({
        'text/html': new Blob([html], { type: 'text/html' }),
        'text/plain': new Blob([text], { type: 'text/plain' }),
      })]);
      return true;
    }
  } catch (e) {
    console.warn('clipboard.write failed', e);
  }
  try {
    const holder = document.createElement('div');
    holder.setAttribute('contenteditable', 'true');
    holder.style.cssText = 'position:fixed;left:-9999px;top:0;width:677px;opacity:0;pointer-events:none;background:#fff;';
    holder.innerHTML = html;
    document.body.appendChild(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    const ok = document.execCommand('copy');
    sel.removeAllRanges();
    holder.remove();
    if (ok) return true;
  } catch (e) {
    console.warn('fallback copy failed', e);
  }
  return false;
}

function openFallback(html) {
  $('fallbackContent').innerHTML = html;
  $('fallbackModal').hidden = false;
  setTimeout(selectFallback, 80);
}

function selectFallback() {
  const content = $('fallbackContent');
  content.focus();
  const range = document.createRange();
  range.selectNodeContents(content);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

async function copyToWechat() {
  if (!state.job || state.job.status !== 'done') return;
  const btn = $('copyWechatBtn');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = '准备中…';
  try {
    const res = await api(`/api/runs/${enc(state.currentId)}/clipboard`, {
      method: 'POST',
      body: { markdown: $('editor').value },
    });
    const ok = await writeRich(res.html || '', res.text || '');
    if (ok) {
      toast('正文已复制：到公众号后台正文里粘贴。标题、作者、摘要、原文链接在下方“公众号字段”逐个复制，封面用“下载封面”上传。', 'info', 6500);
    } else {
      openFallback(res.html || '');
    }
  } catch (e) {
    toast('复制失败：' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function downloadHtml() {
  if (!state.job || state.job.status !== 'done') return;
  try {
    const res = await api(`/api/runs/${enc(state.currentId)}/export`, {
      method: 'POST',
      body: { markdown: $('editor').value },
    });
    const blob = new Blob([res.html || ''], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = res.filename || '推文.html';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast('已下载 HTML（图片已内嵌，可直接打开查看）');
  } catch (e) {
    toast('下载失败：' + e.message, 'error');
  }
}

/* --------------------------------------------------------------- settings */
async function loadSettings() {
  try {
    const data = await api('/api/settings');
    state.settings = data;
    const cfg = data.settings || {};
    $('setAuthor').value = cfg.author || '';
    $('setAccount').value = cfg.account_name || '';
    $('setModel').value = cfg.model || '';
    $('setEffort').value = cfg.reasoning_effort || 'high';
    $('setThinking').checked = cfg.thinking !== false;
    $('promptEditor').value = data.prompt || '';
    $('contractView').textContent = data.technical_contract || '';
    $('promptState').textContent = '';
    $('settingsState').textContent = '';
    updateBadges(data);
  } catch (e) {
    toast('读取设置失败：' + e.message, 'error');
  }
}

async function savePrompt() {
  const text = $('promptEditor').value;
  if (!text.trim()) { toast('Prompt 不能为空', 'error'); return; }
  $('promptState').textContent = '保存中…';
  try {
    const res = await api('/api/settings', { method: 'POST', body: { prompt: text } });
    state.settings = res;
    $('promptState').textContent = '已保存，下一次生成生效';
    toast('Prompt 已保存');
    updateBadges(res);
  } catch (e) {
    $('promptState').textContent = '保存失败';
    toast(e.message, 'error');
  }
}

async function restorePrompt() {
  if (!window.confirm('恢复初始 Prompt？当前 prompt.txt 会先备份，再替换成最初提供的版本。')) return;
  try {
    const res = await api('/api/prompt/restore', { method: 'POST', body: {} });
    state.settings = res;
    $('promptEditor').value = res.prompt || '';
    $('promptState').textContent = '已恢复初始版本';
    toast('已恢复初始 Prompt');
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function saveSettings() {
  const body = {
    author: $('setAuthor').value.trim(),
    account_name: $('setAccount').value.trim(),
    model: $('setModel').value.trim(),
    thinking: $('setThinking').checked,
    reasoning_effort: $('setEffort').value,
  };
  $('settingsState').textContent = '保存中…';
  try {
    const res = await api('/api/settings', { method: 'POST', body });
    state.settings = res;
    updateBadges(res);
    $('settingsState').textContent = '已保存';
    toast('设置已保存');
  } catch (e) {
    $('settingsState').textContent = '保存失败';
    toast(e.message, 'error');
  }
}

/* ------------------------------------------------------------ figure ops */
function currentFigure(n) {
  return ((state.job && state.job.figures) || []).find((f) => Number(f.number) === Number(n));
}

function openFigureCrop(n) {
  const fig = currentFigure(n);
  if (!fig) return;
  let initial = null;
  if (Array.isArray(fig.bbox) && Array.isArray(fig.page_size) && fig.bbox.length >= 4 && fig.page_size.length >= 2) {
    const [x0, y0, x1, y1] = fig.bbox;
    const [pw, ph] = fig.page_size;
    if (pw && ph) initial = { x: x0 / pw, y: y0 / ph, w: (x1 - x0) / pw, h: (y1 - y0) / ph };
  }
  const page = Number(fig.page) || 1;
  openCropModal({
    kind: 'figure',
    number: Number(n),
    page,
    imageUrl: `/api/runs/${enc(state.currentId)}/pages/${page}?v=${Date.now()}`,
    aspect: null,
    initialRect: initial,
  });
}

function openCoverCrop() {
  const cover = state.job && state.job.cover;
  const figs = (state.job && state.job.figures) || [];
  if (!cover || !figs.length) return;
  const n = Number(cover.source_figure || figs[0].number);
  const initial = (cover.rect && Array.isArray(cover.rect) && cover.rect.length === 4 && Number(cover.source_figure) === n)
    ? { x: cover.rect[0], y: cover.rect[1], w: cover.rect[2] - cover.rect[0], h: cover.rect[3] - cover.rect[1] }
    : null;
  openCropModal({
    kind: 'cover',
    number: n,
    imageUrl: `/api/runs/${enc(state.currentId)}/figures/${n}?v=${Date.now()}`,
    aspect: 2.35,
    initialRect: initial,
  });
}

function insertFigureMarker(n) {
  const md = $('editor').value;
  const re = new RegExp('\\[\\[\\s*FIG\\s*[:：]\\s*' + Number(n) + '\\s*(?:\\||\\]\\])', 'i');
  if (re.test(md)) {
    toast(`正文里已经引用了图${n}`);
    return;
  }
  const fig = currentFigure(n);
  let cap = (fig && fig.caption) || '';
  cap = cap.replace(/^\s*(?:Fig\.?|Figure)\s*\d+\s*[|:：.]\s*/i, '').replace(/\s+/g, ' ').trim();
  const firstSentence = cap.split(/(?<=[.。!?！？])\s/)[0] || cap;
  cap = firstSentence.length > 36 ? firstSentence.slice(0, 36) + '…' : firstSentence;
  cap = cap.replace(/\]\]/g, '').replace(/\|/g, '｜').replace(/\n/g, ' ');
  const marker = `\n[[FIG:${Number(n)}|${cap}]]\n`;
  const ta = $('editor');
  const start = ta.selectionStart ?? md.length;
  const end = ta.selectionEnd ?? md.length;
  ta.value = md.slice(0, start) + marker + md.slice(end);
  ta.focus();
  const pos = start + marker.length;
  ta.setSelectionRange(pos, pos);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  toast(`已插入图${n}（图注可在编辑器里改）`);
}

async function replaceFigure(n, file) {
  if (!file) return;
  try {
    const res = await api(`/api/runs/${enc(state.currentId)}/figures/${n}/replace`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': file.type || 'application/octet-stream', 'X-Filename': enc(file.name || 'image.png') },
    });
    applyAssetJob(res.job);
    toast(`图${n} 已替换`);
  } catch (e) {
    toast('替换失败：' + e.message, 'error');
  }
}

/* ----------------------------------------------------------- crop modal */
function defaultCoverRect(nw, nh, aspect) {
  if (!nw || !nh) return { x: 0, y: 0, w: 1, h: 1 };
  if (nw / nh >= aspect) {
    const w = (nh * aspect) / nw;
    return { x: (1 - w) / 2, y: 0, w, h: 1 };
  }
  const h = Math.min(1, (nw / aspect) / nh);
  return { x: 0, y: 0, w: 1, h };
}

function setCropRect(rect) {
  if (!crop) return;
  const x = Math.max(0, Math.min(1, Number(rect.x) || 0));
  const y = Math.max(0, Math.min(1, Number(rect.y) || 0));
  const w = Math.max(0, Math.min(1 - x, Number(rect.w) || 0));
  const h = Math.max(0, Math.min(1 - y, Number(rect.h) || 0));
  crop.rect = { x, y, w, h };
  const box = $('cropBox');
  if (w <= 0 || h <= 0) {
    box.hidden = true;
    $('cropSaveBtn').disabled = true;
    return;
  }
  box.hidden = false;
  box.style.left = `${x * 100}%`;
  box.style.top = `${y * 100}%`;
  box.style.width = `${w * 100}%`;
  box.style.height = `${h * 100}%`;
  $('cropInfo').textContent = `选区 ${Math.round(x * 100)}%, ${Math.round(y * 100)}%，宽 ${Math.round(w * 100)}% × 高 ${Math.round(h * 100)}%`;
  $('cropSaveBtn').disabled = !(w >= 0.02 && h >= 0.02);
}

function openCropModal(opts) {
  crop = { ...opts, rect: null };
  $('cropTitle').textContent = opts.kind === 'figure' ? `重新裁剪 · 图${opts.number}` : '调整公众号封面';
  $('cropHint').textContent = opts.aspect
    ? `按住鼠标拖出选区，比例固定为 ${opts.aspect}:1。`
    : '按住鼠标拖出要保留的区域；也可以直接应用原来的选区。';
  $('cropBox').hidden = true;
  $('cropSaveBtn').disabled = true;
  $('cropInfo').textContent = '';
  const img = $('cropImg');
  img.onload = () => {
    if (!crop) return;
    let rect = opts.initialRect || null;
    if (!rect && opts.kind === 'cover' && opts.aspect) {
      rect = defaultCoverRect(img.naturalWidth, img.naturalHeight, opts.aspect);
    }
    if (rect) setCropRect(rect);
    else $('cropInfo').textContent = '在图片上拖出选区';
  };
  img.onerror = () => {
    if (crop) $('cropHint').textContent = '图片加载失败，请关闭窗口后重试。';
  };
  $('cropModal').hidden = false;
  img.removeAttribute('src');
  img.src = opts.imageUrl;
}

function closeCrop() {
  $('cropModal').hidden = true;
  crop = null;
  $('cropImg').removeAttribute('src');
  $('cropBox').hidden = true;
}

function beginCropDrag(e) {
  if (!crop) return;
  if (e.button !== undefined && e.button !== 0) return;
  e.preventDefault();
  const stage = $('cropStage');
  const bounds = stage.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const sx = clamp((e.clientX - bounds.left) / bounds.width);
  const sy = clamp((e.clientY - bounds.top) / bounds.height);
  let moved = false;
  const onMove = (ev) => {
    if (!crop) return;
    const cx = clamp((ev.clientX - bounds.left) / bounds.width);
    const cy = clamp((ev.clientY - bounds.top) / bounds.height);
    const dx = cx - sx;
    const dy = cy - sy;
    if (Math.abs(dx) < 0.004 && Math.abs(dy) < 0.004 && !moved) return;
    moved = true;
    let rect;
    if (crop.aspect) {
      const maxW = dx >= 0 ? 1 - sx : sx;
      const maxH = dy >= 0 ? 1 - sy : sy;
      let w = Math.abs(dx);
      let h = Math.abs(dy);
      if (w / Math.max(h, 1e-9) > crop.aspect) h = w / crop.aspect; else w = h * crop.aspect;
      const scale = Math.min(1, maxW / Math.max(w, 1e-9), maxH / Math.max(h, 1e-9));
      w *= scale;
      h *= scale;
      rect = { x: dx >= 0 ? sx : sx - w, y: dy >= 0 ? sy : sy - h, w, h };
    } else {
      rect = {
        x: Math.min(sx, cx),
        y: Math.min(sy, cy),
        w: Math.abs(dx),
        h: Math.abs(dy),
      };
    }
    setCropRect(rect);
  };
  const onUp = () => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

async function saveCrop() {
  if (!crop || !crop.rect) return;
  const x = crop.rect.x;
  const y = crop.rect.y;
  const w = crop.rect.w;
  const h = crop.rect.h;
  const rect = [x, y, x + w, y + h];
  const id = state.currentId;
  const kind = crop.kind;
  const number = crop.number;
  const page = crop.page;
  const btn = $('cropSaveBtn');
  btn.disabled = true;
  try {
    let res;
    if (kind === 'figure') {
      res = await api(`/api/runs/${enc(id)}/figures/${number}/recrop`, {
        method: 'POST',
        body: { page, rect },
      });
    } else {
      res = await api(`/api/runs/${enc(id)}/cover`, {
        method: 'POST',
        body: { source_figure: number, rect },
      });
    }
    closeCrop();
    if (state.currentId !== id) return;
    applyAssetJob(res.job);
    toast(kind === 'figure' ? `图${number} 已重新裁剪` : '封面裁剪已更新');
  } catch (e) {
    btn.disabled = false;
    toast('裁剪失败：' + e.message, 'error');
  }
}

/* ----------------------------------------------------------------- events */
function bindEvents() {
  $$('.tab').forEach((btn) => btn.addEventListener('click', () => setView(btn.dataset.view)));

  // upload buttons / dropzone
  $('newRunBtn').addEventListener('click', () => $('fileInput').click());
  $('newFolderBtn').addEventListener('click', createFolder);
  $('pickFileBtn').addEventListener('click', (e) => { e.stopPropagation(); $('fileInput').click(); });
  $('dropzone').addEventListener('click', () => $('fileInput').click());
  $('dropzone').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('fileInput').click(); }
  });
  $('fileInput').addEventListener('change', (e) => {
    const files = e.target.files;
    uploadFiles(files);
    $('fileInput').value = '';
  });
  ['dragenter', 'dragover'].forEach((ev) => {
    $('dropzone').addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      $('dropzone').classList.add('dragover');
    });
  });
  ['dragleave', 'dragend'].forEach((ev) => {
    $('dropzone').addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      $('dropzone').classList.remove('dragover');
    });
  });
  $('dropzone').addEventListener('drop', (e) => {
    e.preventDefault();
    e.stopPropagation();
    $('dropzone').classList.remove('dragover');
    if (e.dataTransfer && e.dataTransfer.files) uploadFiles(e.dataTransfer.files);
  });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());

  // run list (delegated)
  $('runList').addEventListener('click', (e) => {
    const more = e.target.closest('[data-run-menu]');
    if (more) {
      e.stopPropagation();
      openRunMenu(more, more.dataset.runMenu);
      return;
    }
    const folderMore = e.target.closest('[data-folder-menu]');
    if (folderMore) {
      e.stopPropagation();
      openFolderMenu(folderMore, folderMore.dataset.folderMenu);
      return;
    }
    const toggle = e.target.closest('[data-folder-toggle]');
    if (toggle) {
      const key = toggle.dataset.folderToggle;
      if (state.collapsedFolders.has(key)) state.collapsedFolders.delete(key);
      else state.collapsedFolders.add(key);
      persistCollapsedFolders();
      renderRunList();
      pruneSelectionToVisible();
      return;
    }
    const item = e.target.closest('.run-item');
    if (item && item.dataset.runId) {
      const id = item.dataset.runId;
      if (e.shiftKey) selectRunRange(id);
      else if (e.ctrlKey || e.metaKey) toggleRunSelection(id);
      else selectRun(id);
    }
  });
  $('runList').addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const item = e.target;
    if (!item.classList || !item.classList.contains('run-item')) return;
    e.preventDefault();
    selectRun(item.dataset.runId);
  });
  $('runList').addEventListener('scroll', closeItemMenu, { passive: true });
  $('runList').addEventListener('dragstart', beginRunDrag);
  $('runList').addEventListener('dragover', overRunDrop);
  $('runList').addEventListener('dragleave', leaveRunDrop);
  $('runList').addEventListener('drop', dropOnFolder);
  $('runList').addEventListener('dragend', endRunDrag);

  // item popover menu
  $('itemMenu').addEventListener('click', (e) => {
    const menu = $('itemMenu');
    const moveBtn = e.target.closest('[data-move-run]');
    if (moveBtn) {
      moveRunToFolder(moveBtn.dataset.moveRun, moveBtn.dataset.folderId || null);
      return;
    }
    const deleteBtn = e.target.closest('[data-delete-run]');
    if (deleteBtn) {
      deleteRun(deleteBtn.dataset.deleteRun);
      return;
    }
    const folderAction = e.target.closest('[data-folder-action]');
    if (folderAction) {
      const folderId = menu.dataset.folderId;
      const action = folderAction.dataset.folderAction;
      closeItemMenu();
      if (!folderId) return;
      if (action === 'rename') renameFolder(folderId);
      else if (action === 'delete') deleteFolder(folderId);
    }
  });
  document.addEventListener('click', (e) => {
    if (e.target.closest('#itemMenu')) return;
    if (e.target.closest('[data-run-menu]') || e.target.closest('[data-folder-menu]')) return;
    closeItemMenu();
  });
  window.addEventListener('resize', closeItemMenu);

  // editor
  $('editor').addEventListener('input', () => {
    if (!state.job || state.job.status !== 'done') return;
    scheduleSave();
    scheduleRender();
  });

  // job actions
  $('pauseBtn').addEventListener('click', () => taskAction('pause'));
  $('resumeBtn').addEventListener('click', () => taskAction('resume'));
  $('cancelTaskBtn').addEventListener('click', () => taskAction('cancel'));
  $('copyWechatBtn').addEventListener('click', copyToWechat);
  $('downloadHtmlBtn').addEventListener('click', downloadHtml);
  $('regenBtn').addEventListener('click', regenerate);

  // meta copy buttons (delegated)
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-copy-meta]');
    if (!btn) return;
    const key = btn.dataset.copyMeta;
    const val = state.meta ? state.meta[key] : '';
    if (!val) { toast('还没有内容，请检查题目或文献信息', 'error'); return; }
    copyText(val, btn.textContent.trim());
  });

  // figure actions (delegated)
  $('figureGrid').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-fig-action]');
    if (!btn) return;
    const n = Number(btn.dataset.n);
    const action = btn.dataset.figAction;
    if (action === 'insert') insertFigureMarker(n);
    else if (action === 'replace') {
      state.pendingReplace = n;
      $('figureReplaceInput').value = '';
      $('figureReplaceInput').click();
    } else if (action === 'recrop') openFigureCrop(n);
  });
  $('figureReplaceInput').addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    const n = state.pendingReplace;
    e.target.value = '';
    state.pendingReplace = null;
    if (file && n) await replaceFigure(n, file);
  });

  // cover
  $('coverSource').addEventListener('change', async (e) => {
    const n = Number(e.target.value);
    if (!n || !state.currentId) return;
    try {
      const res = await api(`/api/runs/${enc(state.currentId)}/cover`, {
        method: 'POST',
        body: { source_figure: n },
      });
      applyAssetJob(res.job);
      toast('封面来源已更换');
    } catch (err) {
      toast('更换封面来源失败：' + err.message, 'error');
    }
  });
  $('coverCropBtn').addEventListener('click', openCoverCrop);

  // settings
  $('savePromptBtn').addEventListener('click', savePrompt);
  $('restorePromptBtn').addEventListener('click', restorePrompt);
  $('saveSettingsBtn').addEventListener('click', saveSettings);
  $('shutdownBtn').addEventListener('click', async () => {
    if (!window.confirm('退出 PaperRead 服务？退出后这个页面不能再加载内容，需要时请重新双击桌面的 PaperRead 图标。')) return;
    const btn = $('shutdownBtn');
    btn.disabled = true;
    $('shutdownState').textContent = '正在退出…';
    try {
      await api('/api/shutdown', { method: 'POST', body: {} });
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      document.body.innerHTML = '<div class="shutdown-screen"><img class="brand-logo" src="/assets/logo.svg" width="46" height="46" alt="" aria-hidden="true" /><h1>PaperRead 已停止</h1><p>可以关闭这个页面；需要时再双击桌面的 PaperRead 图标。</p></div>';
    } catch (e) {
      btn.disabled = false;
      $('shutdownState').textContent = e.message;
      toast(e.message, 'error');
    }
  });

  // modals close
  $$('[data-close]').forEach((btn) => btn.addEventListener('click', () => {
    const id = btn.dataset.close;
    if (id === 'cropModal') closeCrop();
    else {
      const modal = $(id);
      if (modal) modal.hidden = true;
      if (id === 'fallbackModal') $('fallbackContent').innerHTML = '';
    }
  }));
  ['cropModal', 'fallbackModal'].forEach((id) => {
    $(id).addEventListener('click', (e) => {
      if (e.target !== $(id)) return;
      if (id === 'cropModal') closeCrop();
      else { $(id).hidden = true; $('fallbackContent').innerHTML = ''; }
    });
  });
  $('fallbackSelectBtn').addEventListener('click', selectFallback);
  window.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    closeItemMenu();
    if (!$('cropModal').hidden) {
      closeCrop();
      return;
    }
    if (!$('fallbackModal').hidden) {
      $('fallbackModal').hidden = true;
      $('fallbackContent').innerHTML = '';
      return;
    }
    clearRunSelection();
  });

  // crop interactions
  $('cropStage').addEventListener('mousedown', beginCropDrag);
  $('cropSaveBtn').addEventListener('click', saveCrop);

  // best-effort save when closing the tab
  window.addEventListener('beforeunload', () => {
    if (!state.dirty || !state.currentId || !state.job || state.job.status !== 'done') return;
    try {
      const payload = JSON.stringify({ markdown: $('editor').value });
      navigator.sendBeacon(`/api/runs/${enc(state.currentId)}/markdown`, new Blob([payload], { type: 'application/json' }));
    } catch (_) { /* ignore */ }
  });
}

/* ------------------------------------------------------------------- init */
async function init() {
  state.collapsedFolders = readCollapsedFolders();
  bindEvents();
  if (location.hash === '#settings') setView('settings');
  await refreshHealth();
  await refreshRuns();
  if (state.runs.length) {
    await selectRun(state.runs[0].id);
    if (state.runs.some((r) => isActive(r.status))) ensurePolling();
  } else {
    stopPollingIfIdle();
  }
}

init();
