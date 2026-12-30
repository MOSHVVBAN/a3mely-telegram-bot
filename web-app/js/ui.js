// Navigation, sidebar collapse, mobile drawer, theme toggle & status indicator
const VIEW_TITLES = {
  chat: 'A3MELY | اعملي',
  settings: 'الهوية والإعدادات',
};

let toastTimer = null;

export function showToast(msg) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2500);
}

export function confirmDialog({ title = 'تأكيد الحذف', message = '', confirmText = 'حذف', cancelText = 'إلغاء' } = {}) {
  return new Promise((resolve) => {
    document.getElementById('a3mely-confirm-backdrop')?.remove();
    const backdrop = document.createElement('div');
    backdrop.id = 'a3mely-confirm-backdrop';
    backdrop.className = 'modal-backdrop';

    const card = document.createElement('div');
    card.className = 'modal-card';
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-label', title);

    const h3 = document.createElement('h3');
    h3.textContent = title;
    const p = document.createElement('p');
    p.textContent = message;

    const actions = document.createElement('div');
    actions.className = 'modal-actions';

    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'small-btn';
    cancelBtn.textContent = cancelText;

    const okBtn = document.createElement('button');
    okBtn.type = 'button';
    okBtn.className = 'modal-danger-btn';
    okBtn.textContent = confirmText;

    const onKeyDown = (e) => {
      if (e.key === 'Escape') close(false);
    };
    const close = (val) => {
      document.removeEventListener('keydown', onKeyDown);
      backdrop.remove();
      resolve(val);
    };
    document.addEventListener('keydown', onKeyDown);
    cancelBtn.onclick = () => close(false);
    okBtn.onclick = () => close(true);
    backdrop.onclick = (e) => {
      if (e.target === backdrop) close(false);
    };

    actions.append(cancelBtn, okBtn);
    card.append(h3, p, actions);
    backdrop.appendChild(card);
    document.body.appendChild(backdrop);
  });
}

export function switchView(viewName) {
  delete document.documentElement.dataset.initialView;
  document.querySelectorAll('.view-container').forEach((v) => {
    v.classList.toggle('active', v.dataset.view === viewName);
  });
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.nav === viewName);
  });
  const titleEl = document.getElementById('topbar-title');
  if (titleEl) titleEl.textContent = VIEW_TITLES[viewName] || 'A3MELY';
  try { sessionStorage.setItem('a3mely_active_view', viewName); } catch (_) {}
  window.dispatchEvent(new CustomEvent('a3mely:viewchange', { detail: { view: viewName } }));
  closeDrawer();
}

export function toggleDrawer() {
  if (window.innerWidth > 860) {
    document.getElementById('app-shell')?.classList.toggle('sidebar-collapsed');
    return;
  }
  document.getElementById('sidebar')?.classList.toggle('open');
  document.getElementById('drawer-backdrop')?.classList.toggle('open');
}

export function closeDrawer() {
  document.getElementById('sidebar')?.classList.remove('open');
  document.getElementById('drawer-backdrop')?.classList.remove('open');
}

const MOON_ICO_HTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
const SUN_ICO_HTML =
  '<circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/>';

export function setTheme(mode) {
  const next = mode === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('a3mely_theme', next); } catch (_) {}
  document.querySelectorAll('[data-theme-choice]').forEach((b) => {
    b.classList.toggle('active', b.dataset.themeChoice === next);
  });
  const ico = document.getElementById('theme-ico');
  if (ico) ico.innerHTML = next === 'dark' ? SUN_ICO_HTML : MOON_ICO_HTML;
}

export function initTheme() {
  const saved = localStorage.getItem('a3mely_theme') || 'light';
  setTheme(saved);
  document.getElementById('theme-toggle-btn')?.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    setTheme(next);
  });
}

let _healthRetryTimer = null;
let _healthRetryCount = 0;

export function setConnectionStatus(online) {
  const dot = document.getElementById('status-dot');
  const txt = document.getElementById('status-text');
  if (!dot || !txt) return;
  dot.className = `status-dot ${online ? 'online' : 'offline'}`;
  txt.textContent = online ? 'متصل' : 'غير متصل';
  dot.closest('.conn-status-pill')?.classList.toggle('is-offline', !online);
  if (online) {
    _healthRetryCount = 0;
    if (_healthRetryTimer) { clearTimeout(_healthRetryTimer); _healthRetryTimer = null; }
  } else if (typeof navigator !== 'undefined' && navigator.onLine !== false && _healthRetryCount < 8 && !_healthRetryTimer) {
    _healthRetryTimer = setTimeout(async () => {
      _healthRetryTimer = null;
      _healthRetryCount += 1;
      try {
        const res = await fetch('/health', { cache: 'no-store' });
        if (res.ok) { setConnectionStatus(true); return; }
      } catch (_) {}
      setConnectionStatus(false);
    }, 6000);
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('online', () => setConnectionStatus(true));
  window.addEventListener('offline', () => setConnectionStatus(false));
}
