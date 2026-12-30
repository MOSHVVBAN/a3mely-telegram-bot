// Unified Command Palette & Thread Search Modal (Ctrl+K) — quick actions + conversations
import { getAllThreads, selectThread } from './threads.js';
import { switchView } from './ui.js';

let sortMode = 'relevance';
let onPickCb = null;
let selectedIdx = 0;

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
  if (!queryLower) return clean.slice(0, 110) + (clean.length > 110 ? '…' : '');
  const idx = clean.toLowerCase().indexOf(queryLower);
  if (idx === -1) return clean.slice(0, 110) + (clean.length > 110 ? '…' : '');
  const start = Math.max(0, idx - 30);
  const end = Math.min(clean.length, idx + queryLower.length + 70);
  return `${start > 0 ? '…' : ''}${clean.slice(start, end).trim()}${end < clean.length ? '…' : ''}`;
}

function getQuickCommands(close) {
  return [
    {
      id: 'new-chat',
      title: 'محادثة جديدة',
      desc: 'ابدأ جلسة شات جديدة فوراً',
      keys: 'جديد محادثة شات new chat',
      badge: 'أمر',
      run: () => { close(); document.getElementById('new-chat-btn')?.click(); },
    },
    {
      id: 'voice-call',
      title: 'بدء مكالمة صوتية سريعة',
      desc: 'تحكم بالصوت في الكمبيوتر والموبايل',
      keys: 'مكالمة صوت تحكم call voice',
      badge: 'صوت',
      run: () => { close(); document.getElementById('open-voice-call-btn')?.click(); },
    },
    {
      id: 'study-room',
      title: 'فتح ميتنج مذاكرة لايف',
      desc: 'سبورة ذكية وشرح تفاعلي بالصوت',
      keys: 'مذاكرة ميتنج سبورة study room',
      badge: 'مذاكرة',
      run: () => { close(); document.getElementById('open-study-room-btn')?.click(); },
    },
    {
      id: 'devices-settings',
      title: 'إعدادات الأجهزة (اللاب والموبايل)',
      desc: 'حالة الاتصال والتحميل والربط',
      keys: 'اجهزة كمبيوتر لاب موبايل devices pc phone settings',
      badge: 'أجهزة',
      run: () => {
        close();
        switchView('settings');
        document.querySelector('#settings-tabs [data-settings-tab="devices"]')?.click();
      },
    },
    {
      id: 'toggle-theme',
      title: 'تبديل المظهر (فاتح / داكن)',
      desc: 'غيّر مظهر التطبيق فوراً',
      keys: 'مظهر داكن فاتح ثيم theme dark light',
      badge: 'مظهر',
      run: () => { close(); document.getElementById('theme-toggle-btn')?.click(); },
    },
  ];
}

function computeThreadMatches(rawQuery) {
  const q = String(rawQuery || '').trim().toLowerCase();
  const all = getAllThreads();
  const hits = [];

  for (const t of all) {
    const title = String(t.title || 'محادثة');
    const titleLow = title.toLowerCase();
    const msgs = Array.isArray(t.messages) ? t.messages : [];
    const lastContent = msgs.length ? String(msgs[msgs.length - 1]?.content || '') : '';

    if (!q) {
      hits.push({ thread: t, score: t.updatedAt || 0, snippet: buildSnippet(lastContent, '') });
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
      hits.push({ thread: t, score, snippet: buildSnippet(bestMsg || lastContent, q) });
    }
  }

  hits.sort((a, b) => {
    if (sortMode === 'recent' || !q) return (b.thread.updatedAt || 0) - (a.thread.updatedAt || 0);
    if (b.score !== a.score) return b.score - a.score;
    return (b.thread.updatedAt || 0) - (a.thread.updatedAt || 0);
  });
  return hits.slice(0, 25);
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
  input.placeholder = 'ابحث في المحادثات أو اكتب أمراً سريعاً... (Ctrl+K)';

  const close = () => backdrop.classList.remove('open');

  const syncSelection = () => {
    const items = [...listEl.querySelectorAll('.sm-item')];
    if (!items.length) return;
    selectedIdx = ((selectedIdx % items.length) + items.length) % items.length;
    items.forEach((el, i) => el.classList.toggle('is-selected', i === selectedIdx));
    items[selectedIdx]?.scrollIntoView({ block: 'nearest' });
  };

  const render = () => {
    const q = input.value || '';
    const qLow = q.trim().toLowerCase();
    if (clearBtn) clearBtn.style.visibility = q ? 'visible' : 'hidden';
    if (sortBtn) sortBtn.textContent = sortMode === 'relevance' ? 'الأكثر صلة' : 'الأحدث';

    listEl.innerHTML = '';
    selectedIdx = 0;

    const cmds = getQuickCommands(close).filter(
      (c) => !qLow || c.title.toLowerCase().includes(qLow) || c.desc.toLowerCase().includes(qLow) || c.keys.includes(qLow)
    );
    const threads = computeThreadMatches(q);

    if (!cmds.length && !threads.length) {
      const empty = document.createElement('div');
      empty.className = 'sm-empty';
      empty.textContent = qLow ? 'لا توجد أوامر أو محادثات مطابقة' : 'لا توجد محادثات بعد';
      listEl.appendChild(empty);
      return;
    }

    const frag = document.createDocumentFragment();
    if (cmds.length) {
      const sec = document.createElement('div');
      sec.className = 'sm-section-lbl';
      sec.textContent = 'أوامر سريعة';
      frag.appendChild(sec);
      cmds.forEach((c) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'sm-item sm-cmd-item';
        const icon = document.createElement('span');
        icon.className = 'sm-item-ico';
        icon.innerHTML = '<svg class="ico" viewBox="0 0 24 24"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>';
        const body = document.createElement('div');
        body.className = 'sm-item-body';
        const titleEl = document.createElement('strong');
        titleEl.textContent = c.title;
        const descEl = document.createElement('p');
        descEl.textContent = c.desc;
        body.append(titleEl, descEl);
        const badge = document.createElement('span');
        badge.className = 'sm-cmd-badge';
        badge.textContent = c.badge;
        btn.append(icon, body, badge);
        btn.onclick = c.run;
        frag.appendChild(btn);
      });
    }

    if (threads.length) {
      const sec = document.createElement('div');
      sec.className = 'sm-section-lbl';
      sec.textContent = 'المحادثات';
      frag.appendChild(sec);
      threads.forEach(({ thread: t, snippet }) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'sm-item';
        const icon = document.createElement('span');
        icon.className = 'sm-item-ico';
        icon.innerHTML = '<svg class="ico" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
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
    }
    listEl.appendChild(frag);
    syncSelection();
  };

  const open = () => {
    backdrop.classList.add('open');
    render();
    setTimeout(() => input.focus(), 40);
  };

  openBtn?.addEventListener('click', open);
  closeBtn?.addEventListener('click', close);
  clearBtn?.addEventListener('click', () => { input.value = ''; render(); input.focus(); });
  sortBtn?.addEventListener('click', () => { sortMode = sortMode === 'relevance' ? 'recent' : 'relevance'; render(); });
  input.addEventListener('input', render);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); selectedIdx += 1; syncSelection(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); selectedIdx -= 1; syncSelection(); }
    else if (e.key === 'Enter') {
      const sel = listEl.querySelector('.sm-item.is-selected');
      if (sel) { e.preventDefault(); sel.click(); }
    }
  });
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(); });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      open();
    } else if (e.key === 'Escape' && backdrop.classList.contains('open')) {
      close();
    }
  });
}
