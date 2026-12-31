// Cloud-synced multi-conversation thread manager (Laptop + Mobile via Telegram link)
import { syncCloudThread } from './api.js';
import { confirmDialog } from './ui.js';

const STORAGE_KEY = 'a3mely_web_threads_v1';
const ACTIVE_KEY = 'a3mely_active_thread_id';
const DELETED_KEY = 'a3mely_deleted_thread_ids_v1';

export function sanitizeThreadTitle(raw, maxLen = 44) {
  let s = String(raw || '').replace(/[\r\n\t]+/g, ' ');
  s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
  s = s.replace(/[*_`~#>]+/g, ' ').replace(/["'«»“”‘’]+/g, '').replace(/\s+/g, ' ').trim();
  s = s.replace(/^(?:[-•●▪▫*+]|\d+[.)])\s+/, '').replace(/^[\s.,،:;!\-_/*~`#)\]}\u200f\u200e]+/, '');
  s = s.replace(/[\s.,،:;!؟?\-_/*~`#(\[{\u200f\u200e]+$/, '');
  if (s.length > maxLen) {
    const cut = s.slice(0, maxLen + 1);
    const sp = cut.lastIndexOf(' ');
    s = sp >= Math.max(8, Math.floor(maxLen / 3)) ? cut.slice(0, sp) : s.slice(0, maxLen);
    s = s.replace(/[\s.,،:;!؟?\-_/*~`#(\[{\u200f\u200e]+$/, '');
  }
  return s.trim() || 'محادثة جديدة';
}

let threads = [];
let activeThreadId = null;
let showArchived = false;
let deletedIdsSet = new Set();

function loadDeletedIds() {
  try {
    const raw = JSON.parse(localStorage.getItem(DELETED_KEY) || '[]');
    deletedIdsSet = new Set(Array.isArray(raw) ? raw.map(String) : []);
  } catch (_) {
    deletedIdsSet = new Set();
  }
}

function saveDeletedIds() {
  try {
    localStorage.setItem(DELETED_KEY, JSON.stringify(Array.from(deletedIdsSet).slice(-120)));
  } catch (_) {}
}

export function getAllThreads() {
  return threads;
}

export function toggleShowArchived() {
  showArchived = !showArchived;
  renderThreadsSidebar();
  return showArchived;
}

export function togglePinThread(id) {
  const t = threads.find((x) => x.id === id);
  if (!t) return;
  t.pinned = !t.pinned;
  t.updatedAt = Date.now();
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(t);
  return t.pinned;
}

export function toggleArchiveThread(id) {
  const t = threads.find((x) => x.id === id);
  if (!t) return;
  t.archived = !t.archived;
  if (t.archived) t.pinned = false;
  t.updatedAt = Date.now();
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(t);
  return t.archived;
}

function pushThreadToCloud(thread) {
  if (!thread || !thread.id) return;
  syncCloudThread({ action: 'upsert', thread }).catch(() => {});
}

export function mergeCloudThreads(cloudThreads = [], { pushLocalOnly = true, deletedIds = [] } = {}) {
  loadDeletedIds();
  let changed = false;
  let activeUpdated = false;

  if (Array.isArray(deletedIds) && deletedIds.length) {
    deletedIds.forEach((did) => {
      if (did) deletedIdsSet.add(String(did));
    });
    saveDeletedIds();
  }

  // Prune any locally cached threads that are known deleted on this device or server
  const beforeLen = threads.length;
  threads = threads.filter((t) => !deletedIdsSet.has(String(t.id)));
  if (threads.length !== beforeLen) {
    changed = true;
    if (activeThreadId && deletedIdsSet.has(String(activeThreadId))) {
      persistActiveId(null);
      activeUpdated = true;
    }
  }

  if (!Array.isArray(cloudThreads) || !cloudThreads.length) {
    if (changed) {
      saveAll();
      renderThreadsSidebar();
    }
    if (pushLocalOnly && threads.length) {
      syncCloudThread({ action: 'bulk_merge', threads: threads.slice(0, 15) }).catch(() => {});
    }
    return { changed, activeUpdated };
  }
  const byId = new Map();
  threads.forEach((t) => byId.set(t.id, t));
  const localOnly = [];

  cloudThreads.forEach((ct) => {
    if (!ct || !ct.id) return;
    if (deletedIdsSet.has(String(ct.id))) {
      // Ensure server finishes deleting if previous request was interrupted on refresh
      syncCloudThread({ action: 'delete', threadId: ct.id }).catch(() => {});
      return;
    }
    const loc = byId.get(ct.id);
    const isNewer =
      !loc ||
      (ct.updatedAt || 0) > (loc.updatedAt || 0) ||
      ((ct.messages?.length || 0) !== (loc.messages?.length || 0) && (ct.updatedAt || 0) >= (loc.updatedAt || 0));
    if (isNewer) {
      byId.set(ct.id, ct);
      changed = true;
      if (ct.id === activeThreadId) activeUpdated = true;
    }
  });

  if (pushLocalOnly) {
    threads.forEach((t) => {
      if (!deletedIdsSet.has(String(t.id)) && !cloudThreads.some((ct) => ct.id === t.id)) localOnly.push(t);
    });
  }

  if (changed) {
    threads = Array.from(byId.values()).sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
    saveAll();
    renderThreadsSidebar();
  }
  if (localOnly.length) {
    syncCloudThread({ action: 'bulk_merge', threads: localOnly.slice(0, 10) }).catch(() => {});
  }
  return { changed, activeUpdated };
}

function persistActiveId(id) {
  activeThreadId = id || null;
  try {
    localStorage.setItem(ACTIVE_KEY, activeThreadId || '');
  } catch (_) {}
}

function loadAll() {
  loadDeletedIds();
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
    threads = Array.isArray(raw) ? raw.filter((t) => t && !deletedIdsSet.has(String(t.id))) : [];
  } catch (_) {
    threads = [];
  }
}

function compactMessagesForStorage(msgs) {
  return (msgs || []).map((m) => ({
    ...m,
    images: (m.images || []).map((im) =>
      String(im.data_url || '').length > 48000 ? { ...im, data_url: '' } : im
    ),
    files: (m.files || []).map((f) =>
      String(f.data_url || '').length > 48000 ? { ...f, data_url: '' } : f
    ),
  }));
}

function saveAll() {
  try {
    const compact = threads.slice(0, 30).map((t) => ({
      ...t,
      messages: compactMessagesForStorage(t.messages),
    }));
    localStorage.setItem(STORAGE_KEY, JSON.stringify(compact));
  } catch (_) {
    try {
      const slim = threads.slice(0, 15).map((t) => ({
        ...t,
        messages: (t.messages || []).map((m) => ({ ...m, images: [], files: [] })),
      }));
      localStorage.setItem(STORAGE_KEY, JSON.stringify(slim));
    } catch (__) {}
  }
}

export function initThreads() {
  loadAll();
  const savedId = localStorage.getItem(ACTIVE_KEY);
  if (savedId && threads.some((t) => t.id === savedId)) {
    activeThreadId = savedId;
  } else {
    activeThreadId = null;
  }
  return threads;
}

export function getActiveThread() {
  return threads.find((t) => t.id === activeThreadId) || null;
}

export function getThreadById(id) {
  if (!id) return null;
  return threads.find((t) => t.id === id) || null;
}

export function createNewThread() {
  persistActiveId(null);
  renderThreadsSidebar();
}

function makeCleanInitialTitle(rawMsg) {
  let s = String(rawMsg || '').replace(/https?:\/\/\S+/gi, '').replace(/\s+/g, ' ').trim();
  s = s.replace(/^(?:أنا|انا)?\s*(?:عايزك|عايز|محتاجك|محتاج|ممكن|لو سمحت|من فضلك|يا اعملي|اعملي|اعمل|قولي|قوللي|ابعتلي|هاتلي)\s+/i, '').trim();
  if (!s) return 'محادثة جديدة';
  if (s.length <= 24) return s;
  const cut = s.slice(0, 24).replace(/\s+\S*$/, '').trim();
  return cut.length >= 8 ? cut : s.slice(0, 24).trim();
}

export function ensureActiveThread(firstUserMsg = '') {
  let cur = getActiveThread();
  if (!cur) {
    cur = {
      id: `t_${Date.now()}`,
      title: makeCleanInitialTitle(firstUserMsg),
      messages: [],
      updatedAt: Date.now(),
    };
    threads.unshift(cur);
    persistActiveId(cur.id);
    saveAll();
    renderThreadsSidebar();
  }
  return cur;
}

export function appendMessageToThread(threadId, role, content, { images = [], files = [], polls = [], cards = [] } = {}) {
  const target = (threadId && getThreadById(threadId)) || ensureActiveThread(role === 'user' ? content : '');
  target.messages.push({ role, content, images, files, polls, cards, ts: Date.now() });
  if (target.messages.length === 1 && role === 'user' && content) {
    target.title = makeCleanInitialTitle(content);
  }
  target.updatedAt = Date.now();
  threads = [target, ...threads.filter((t) => t.id !== target.id)];
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(target);
  return target;
}

export function appendMessageToActiveThread(role, content, attachments = {}) {
  const cur = ensureActiveThread(role === 'user' ? content : '');
  return appendMessageToThread(cur.id, role, content, attachments);
}

export function renameThread(id, newTitle) {
  const t = threads.find((x) => x.id === id);
  const clean = String(newTitle || '').replace(/\s+/g, ' ').trim().slice(0, 48);
  if (!t || !clean || clean === t.title) return false;
  t.title = clean;
  t.updatedAt = Date.now();
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(t);
  return true;
}

export function setThreadTitle(threadId, newTitle) {
  const target = threadId ? getThreadById(threadId) : getActiveThread();
  const clean = String(newTitle || '').replace(/\s+/g, ' ').trim().slice(0, 32);
  if (!target || !clean) return;
  target.title = clean;
  target.updatedAt = Date.now();
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(target);
}

export function setActiveThreadTitle(newTitle) {
  setThreadTitle(activeThreadId, newTitle);
}

export function setThreadMessageReactionAt(threadId, msgIndex, reaction) {
  const target = threadId ? getThreadById(threadId) : getActiveThread();
  if (!target || !Array.isArray(target.messages) || !reaction) return;
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex < target.messages.length) {
    target.messages[msgIndex].reaction = reaction;
    saveAll();
    pushThreadToCloud(target);
  }
}

export function setMessageReactionAt(msgIndex, reaction) {
  setThreadMessageReactionAt(activeThreadId, msgIndex, reaction);
}

export function setThreadMessageFeedbackAt(threadId, msgIndex, feedback) {
  const target = threadId ? getThreadById(threadId) : getActiveThread();
  if (!target || !Array.isArray(target.messages) || !feedback) return;
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex < target.messages.length) {
    target.messages[msgIndex].feedback = feedback;
    saveAll();
    pushThreadToCloud(target);
  }
}

export function updateThreadMessageContentAt(threadId, msgIndex, newContent) {
  const target = threadId ? getThreadById(threadId) : getActiveThread();
  const clean = String(newContent || '').trim();
  if (!target || !Array.isArray(target.messages) || !clean) return;
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex < target.messages.length) {
    target.messages[msgIndex].content = clean;
    target.updatedAt = Date.now();
    saveAll();
    renderThreadsSidebar();
    pushThreadToCloud(target);
  }
}

export function deleteMessageAt(msgIndex, { includeReply = false } = {}) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex < cur.messages.length) {
    let deleteCount = 1;
    if (
      includeReply &&
      cur.messages[msgIndex]?.role === 'user' &&
      cur.messages[msgIndex + 1]?.role !== 'user' &&
      msgIndex + 1 < cur.messages.length
    ) {
      deleteCount = 2;
    }
    cur.messages.splice(msgIndex, deleteCount);
    // If deleting the last/only message leaves the chat empty, close & remove the chat itself
    if (cur.messages.length === 0) {
      deleteThread(cur.id);
      return [];
    }
    cur.updatedAt = Date.now();
    saveAll();
    renderThreadsSidebar();
    pushThreadToCloud(cur);
  }
  return cur.messages;
}

export function truncateActiveThreadFrom(msgIndex) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex <= cur.messages.length) {
    cur.messages = cur.messages.slice(0, msgIndex);
    cur.updatedAt = Date.now();
    saveAll();
    renderThreadsSidebar();
    pushThreadToCloud(cur);
  }
  return cur.messages;
}

export function deleteThread(id) {
  if (!id) return getActiveThread();
  loadDeletedIds();
  deletedIdsSet.add(String(id));
  saveDeletedIds();
  threads = threads.filter((t) => t.id !== id);
  if (activeThreadId === id) {
    persistActiveId(null);
  }
  saveAll();
  renderThreadsSidebar();
  syncCloudThread({ action: 'delete', threadId: id }).catch(() => {});
  return getActiveThread();
}

export function selectThread(id) {
  persistActiveId(id);
  renderThreadsSidebar();
  return getActiveThread();
}

let onSelectCb = null;
export function setThreadSelectHandler(cb) {
  onSelectCb = cb;
}

export function renderThreadsSidebar() {
  const list = document.getElementById('threads-list');
  const archBtn = document.getElementById('toggle-archived-btn');
  if (!list) return;
  list.innerHTML = '';

  const archivedCount = threads.filter((t) => t.archived).length;
  if (archBtn) {
    archBtn.classList.toggle('active', showArchived);
    archBtn.textContent = showArchived ? 'النشطة' : archivedCount ? `الأرشيف (${archivedCount})` : 'الأرشيف';
    archBtn.style.display = archivedCount || showArchived ? '' : 'none';
  }

  if (!threads.length) {
    const empty = document.createElement('div');
    empty.className = 'thread-empty';
    empty.textContent = 'ابدأ أول محادثة وهتتحفظ هنا تلقائياً';
    list.appendChild(empty);
    return;
  }

  const matched = threads
    .filter((t) => (showArchived ? Boolean(t.archived) : !t.archived))
    .map((t) => ({ thread: t, snippet: '' }));

  if (!matched.length) {
    const empty = document.createElement('div');
    empty.className = 'thread-empty';
    empty.textContent = showArchived ? 'لا توجد محادثات مؤرشفة' : 'لا توجد محادثات نشطة';
    list.appendChild(empty);
    return;
  }

  const renderGroup = (label, items) => {
    if (!items.length) return;
    if (label) {
      const lbl = document.createElement('div');
      lbl.className = 'threads-group-label';
      lbl.textContent = label;
      list.appendChild(lbl);
    }
    items.forEach(({ thread: t, snippet }) => {
      const row = document.createElement('div');
      row.className = `thread-item ${t.id === activeThreadId ? 'active' : ''} ${t.pinned ? 'is-pinned' : ''}`;

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'thread-title-btn';
      const titleRow = document.createElement('span');
      titleRow.className = 'thread-title-row';
      titleRow.innerHTML = '<svg class="ico thread-ico" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
      const titleSpan = document.createElement('span');
      titleSpan.className = 'thread-title-text';
      titleSpan.setAttribute('dir', 'auto');
      const cleanTitle = sanitizeThreadTitle(t.title || 'محادثة');
      titleSpan.textContent = cleanTitle;
      titleSpan.title = cleanTitle;
      titleRow.appendChild(titleSpan);
      btn.appendChild(titleRow);
      if (snippet) {
        const sn = document.createElement('span');
        sn.className = 'thread-snippet';
        sn.textContent = snippet;
        btn.appendChild(sn);
      }

      const startInlineRename = () => {
        if (row.classList.contains('is-renaming')) return;
        row.classList.add('is-renaming');
        const input = document.createElement('input');
        input.type = 'text';
        input.className = 'thread-rename-input';
        input.value = t.title || '';
        input.maxLength = 48;
        input.setAttribute('dir', 'auto');
        let finished = false;
        const finish = (commit) => {
          if (finished) return;
          finished = true;
          row.classList.remove('is-renaming');
          if (!commit || !renameThread(t.id, input.value)) {
            renderThreadsSidebar();
          }
        };
        input.onkeydown = (ev) => {
          if (ev.key === 'Enter') { ev.preventDefault(); finish(true); }
          else if (ev.key === 'Escape') { ev.preventDefault(); finish(false); }
        };
        input.onblur = () => finish(true);
        btn.replaceWith(input);
        input.focus();
        input.select();
      };

      btn.onclick = () => {
        if (t.id === activeThreadId) {
          const chatView = document.querySelector('.view-container[data-view="chat"]');
          if (chatView && !chatView.classList.contains('active') && onSelectCb) {
            onSelectCb(t);
          }
          return;
        }
        const chosen = selectThread(t.id);
        if (onSelectCb) onSelectCb(chosen);
      };
      btn.ondblclick = (e) => {
        e.stopPropagation();
        startInlineRename();
      };

      const actions = document.createElement('div');
      actions.className = 'thread-row-actions';

      const renameBtn = document.createElement('button');
      renameBtn.type = 'button';
      renameBtn.className = 'thread-act-btn';
      renameBtn.title = 'تغيير الاسم';
      renameBtn.innerHTML =
        '<svg class="ico" viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>';
      renameBtn.onclick = (e) => {
        e.stopPropagation();
        startInlineRename();
      };
      actions.appendChild(renameBtn);

      if (!t.archived) {
        const pinBtn = document.createElement('button');
        pinBtn.type = 'button';
        pinBtn.className = `thread-act-btn ${t.pinned ? 'is-on' : ''}`;
        pinBtn.title = t.pinned ? 'إلغاء التثبيت' : 'تثبيت فوق';
        pinBtn.innerHTML =
          '<svg class="ico" viewBox="0 0 24 24"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>';
        pinBtn.onclick = (e) => {
          e.stopPropagation();
          togglePinThread(t.id);
        };
        actions.appendChild(pinBtn);
      }

      const archAct = document.createElement('button');
      archAct.type = 'button';
      archAct.className = 'thread-act-btn';
      archAct.title = t.archived ? 'إرجاع للنشطة' : 'أرشفة';
      archAct.innerHTML =
        '<svg class="ico" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="5" rx="2"/><path d="M4 9v9a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/></svg>';
      archAct.onclick = (e) => {
        e.stopPropagation();
        toggleArchiveThread(t.id);
      };
      actions.appendChild(archAct);

      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'thread-act-btn danger';
      del.title = 'حذف المحادثة';
      del.innerHTML =
        '<svg class="ico" viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
      del.onclick = async (e) => {
        e.stopPropagation();
        const ok = await confirmDialog({
          title: 'حذف المحادثة؟',
          message: `سيتم حذف «${(t.title || 'المحادثة').slice(0, 40)}» نهائياً.`,
          confirmText: 'حذف',
        });
        if (!ok) return;
        const next = deleteThread(t.id);
        if (onSelectCb) onSelectCb(next);
      };
      actions.appendChild(del);

      row.append(btn, actions);
      list.appendChild(row);
    });
  };

  if (showArchived) {
    renderGroup(`المؤرشفة (${matched.length})`, matched);
  } else {
    const pinnedItems = matched.filter((x) => x.thread.pinned);
    const recentItems = matched.filter((x) => !x.thread.pinned);
    renderGroup(pinnedItems.length ? 'مثبّتة' : '', pinnedItems);
    renderGroup(pinnedItems.length ? 'الأخيرة' : '', recentItems);
  }
}
