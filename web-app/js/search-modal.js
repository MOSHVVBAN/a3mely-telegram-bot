// Full-width Command Search Modal across all thread titles and message contents
import { getAllThreads, selectThread } from './threads.js';
import { switchView } from './ui.js';

let sortMode = 'relevance'; // 'relevance' | 'recent'
let onPickCb = null;

function formatRelativeAr(tsMs) {
  const diffSec = Math.max(0, Math.floor((Date.now() - (Number(tsMs) || 0)) / 1000));
  if (diffSec < 60) return 'الآن';
  const min = Math.floor(diffSec / 60);
  if (min < 60) return min === 1 ? 'منذ دقيقة' : min === 2 ? 'منذ دقيقتين' : `منذ ${min} د`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return hr === 1 ? 'منذ ساعة' : hr === 2 ? 'منذ ساعتين' : `منذ ${hr} س`;
  const days = Math.floor(hr / 24);
  if (days === 1) return 'أمس';
  if (days === 2) return 'منذ يومين';
  if (days < 30) return `منذ ${days} يوم`;
  const months = Math.floor(days / 30);
  return months === 1 ? 'منذ شهر' : months === 2 ? 'منذ شهرين' : `منذ ${months} أشهر`;
}

function buildSnippet(text, queryLower) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  if (!queryLower) return clean.slice(0, 120) + (clean.length > 120 ? '…' : '');
  const idx = clean.toLowerCase().indexOf(queryLower);
  if (idx === -1) return clean.slice(0, 120) + (clean.length > 120 ? '…' : '');
  const start = Math.max(0, idx - 32);
  const end = Math.min(clean.length, idx + queryLower.length + 78);
  return `${start > 0 ? '…' : ''}${clean.slice(start, end).trim()}${end < clean.length ? '…' : ''}`;
}

function computeMatches(rawQuery) {
  const q = String(rawQuery || '').trim().toLowerCase();
  const all = getAllThreads();
  const hits = [];

  for (const t of all) {
    const title = String(t.title || 'محادثة');
    const titleLow = title.toLowerCase();
    const msgs = Array.isArray(t.messages) ? t.messages : [];
    const lastContent = msgs.length ? String(msgs[msgs.length - 1]?.content || '') : '';

    if (!q) {
      hits.push({
        thread: t,
        score: t.updatedAt || 0,
        snippet: buildSnippet(lastContent, ''),
      });
      continue;
    }

    let score = 0;
    if (titleLow.includes(q)) score += titleLow.startsWith(q) ? 10 : 6;
    let bestMsg = '';
    for (const m of msgs) {
      const c = String(m?.content || '');
      if (c.toLowerCase().includes(q)) {
        score += 3;
        if (!bestMsg) bestMsg = c;
      }
    }
    if (score > 0) {
      hits.push({
        thread: t,
        score,
        snippet: buildSnippet(bestMsg || lastContent, q),
      });
    }
  }

  hits.sort((a, b) => {
    if (sortMode === 'recent' || !q) return (b.thread.updatedAt || 0) - (a.thread.updatedAt || 0);
    if (b.score !== a.score) return b.score - a.score;
    return (b.thread.updatedAt || 0) - (a.thread.updatedAt || 0);
  });
  return hits;
}

export function initSearchModal(onPickThread) {
  onPickCb = onPickThread;
  const backdrop = document.getElementById('search-modal-backdrop');
  const input = document.getElementById('search-modal-input');
  const clearBtn = document.getElementById('search-modal-clear');
  const closeBtn = document.getElementById('search-modal-close');
  const sortBtn = document.getElementById('search-modal-sort');
  const listEl = document.getElementById('search-modal-results');
  const openBtn = document.getElementById('open-search-btn');

  if (!backdrop || !input || !listEl) return;

  const render = () => {
    const q = input.value || '';
    if (clearBtn) clearBtn.style.visibility = q ? 'visible' : 'hidden';
    if (sortBtn) sortBtn.textContent = sortMode === 'relevance' ? 'الأكثر صلة' : 'الأحدث';

    const items = computeMatches(q);
    listEl.innerHTML = '';

    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'sm-empty';
      empty.textContent = q.trim() ? 'لا توجد نتائج مطابقة لبحثك' : 'لا توجد محادثات بعد';
      listEl.appendChild(empty);
      return;
    }

    const frag = document.createDocumentFragment();
    items.forEach(({ thread: t, snippet }) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sm-item';

      const icon = document.createElement('span');
      icon.className = 'sm-item-ico';
      icon.innerHTML =
        '<svg class="ico" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';

      const body = document.createElement('div');
      body.className = 'sm-item-body';
      const titleEl = document.createElement('strong');
      titleEl.textContent = t.title || 'محادثة';
      const snipEl = document.createElement('p');
      snipEl.textContent = snippet || (t.archived ? 'محادثة مؤرشفة' : '');
      body.append(titleEl, snipEl);

      const timeEl = document.createElement('span');
      timeEl.className = 'sm-item-time';
      timeEl.textContent = formatRelativeAr(t.updatedAt);

      btn.append(icon, body, timeEl);
      btn.onclick = () => {
        close();
        const chosen = selectThread(t.id);
        switchView('chat');
        if (typeof onPickCb === 'function') onPickCb(chosen);
      };
      frag.appendChild(btn);
    });
    listEl.appendChild(frag);
  };

  const open = () => {
    backdrop.classList.add('open');
    render();
    setTimeout(() => input.focus(), 40);
  };

  const close = () => {
    backdrop.classList.remove('open');
  };

  openBtn?.addEventListener('click', open);
  closeBtn?.addEventListener('click', close);
  clearBtn?.addEventListener('click', () => {
    input.value = '';
    render();
    input.focus();
  });
  sortBtn?.addEventListener('click', () => {
    sortMode = sortMode === 'relevance' ? 'recent' : 'relevance';
    render();
  });
  input.addEventListener('input', render);
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) close();
  });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      open();
    } else if (e.key === 'Escape' && backdrop.classList.contains('open')) {
      close();
    }
  });
}
