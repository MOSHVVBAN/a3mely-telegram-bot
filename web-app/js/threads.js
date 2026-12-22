// Cloud-synced multi-conversation thread manager (Laptop + Mobile via Telegram link)
import { syncCloudThread } from './api.js';

const STORAGE_KEY = 'a3mely_web_threads_v1';
const ACTIVE_KEY = 'a3mely_active_thread_id';

let threads = [];
let activeThreadId = null;

function pushThreadToCloud(thread) {
  if (!thread || !thread.id) return;
  syncCloudThread({ action: 'upsert', thread }).catch(() => {});
}

export function mergeCloudThreads(cloudThreads = [], { pushLocalOnly = true } = {}) {
  if (!Array.isArray(cloudThreads) || !cloudThreads.length) {
    if (pushLocalOnly && threads.length) {
      syncCloudThread({ action: 'bulk_merge', threads: threads.slice(0, 15) }).catch(() => {});
    }
    return { changed: false, activeUpdated: false };
  }
  const byId = new Map();
  threads.forEach((t) => byId.set(t.id, t));
  const localOnly = [];
  let changed = false;
  let activeUpdated = false;

  cloudThreads.forEach((ct) => {
    const loc = byId.get(ct.id);
    const isNewer =
      !loc ||
      (ct.updatedAt || 0) > (loc.updatedAt || 0) ||
      (ct.messages?.length || 0) !== (loc.messages?.length || 0) && (ct.updatedAt || 0) >= (loc.updatedAt || 0);
    if (isNewer) {
      byId.set(ct.id, ct);
      changed = true;
      if (ct.id === activeThreadId) activeUpdated = true;
    }
  });

  if (pushLocalOnly) {
    threads.forEach((t) => {
      if (!cloudThreads.some((ct) => ct.id === t.id)) localOnly.push(t);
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
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
    threads = Array.isArray(raw) ? raw : [];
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

export function createNewThread() {
  persistActiveId(null);
  renderThreadsSidebar();
}

export function ensureActiveThread(firstUserMsg = '') {
  let cur = getActiveThread();
  if (!cur) {
    cur = {
      id: `t_${Date.now()}`,
      title: (firstUserMsg || 'محادثة جديدة').trim().slice(0, 42),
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

export function appendMessageToActiveThread(role, content, { images = [], files = [], polls = [], cards = [] } = {}) {
  const cur = ensureActiveThread(role === 'user' ? content : '');
  cur.messages.push({ role, content, images, files, polls, cards, ts: Date.now() });
  if (cur.messages.length === 1 && role === 'user' && content) {
    cur.title = content.trim().slice(0, 42);
  }
  cur.updatedAt = Date.now();
  threads = [cur, ...threads.filter((t) => t.id !== cur.id)];
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(cur);
}

export function setActiveThreadTitle(newTitle) {
  const cur = getActiveThread();
  const clean = String(newTitle || '').trim().slice(0, 60);
  if (!cur || !clean) return;
  cur.title = clean;
  cur.updatedAt = Date.now();
  saveAll();
  renderThreadsSidebar();
  pushThreadToCloud(cur);
}

export function setMessageReactionAt(msgIndex, reaction) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages) || !reaction) return;
  if (typeof msgIndex === 'number' && msgIndex >= 0 && msgIndex < cur.messages.length) {
    cur.messages[msgIndex].reaction = reaction;
    saveAll();
    pushThreadToCloud(cur);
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
  if (!list) return;
  list.innerHTML = '';

  if (!threads.length) {
    const empty = document.createElement('div');
    empty.className = 'thread-empty';
    empty.textContent = 'ابدأ أول محادثة وهتتحفظ هنا تلقائياً';
    list.appendChild(empty);
    return;
  }

  threads.forEach((t) => {
    const row = document.createElement('div');
    row.className = `thread-item ${t.id === activeThreadId ? 'active' : ''}`;

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'thread-title-btn';
    btn.textContent = t.title || 'محادثة';
    btn.onclick = () => {
      const chosen = selectThread(t.id);
      if (onSelectCb) onSelectCb(chosen);
    };

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'thread-del-btn';
    del.title = 'حذف المحادثة';
    del.textContent = '×';
    del.onclick = (e) => {
      e.stopPropagation();
      const next = deleteThread(t.id);
      if (onSelectCb) onSelectCb(next);
    };

    row.append(btn, del);
    list.appendChild(row);
  });
}
