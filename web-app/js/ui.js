// Navigation, sidebar collapse, mobile drawer, theme toggle & status indicator
const VIEW_TITLES = {
  chat: 'A3MELY | اعملي',
  tasks: 'المهام والتذكيرات',
  monitors: 'المراقبات الاستباقية',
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

export function switchView(viewName) {
  document.querySelectorAll('.view-container').forEach((v) => {
    v.classList.toggle('active', v.dataset.view === viewName);
  });
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.nav === viewName);
  });
  const titleEl = document.getElementById('topbar-title');
  if (titleEl) titleEl.textContent = VIEW_TITLES[viewName] || 'A3MELY';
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

export function initTheme() {
  const saved = localStorage.getItem('a3mely_theme') || 'light';
  document.documentElement.dataset.theme = saved;
  document.getElementById('theme-toggle-btn')?.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('a3mely_theme', next);
  });
}

export function setConnectionStatus(online) {
  const dot = document.getElementById('status-dot');
  const txt = document.getElementById('status-text');
  if (!dot || !txt) return;
  dot.className = `status-dot ${online ? 'online' : 'offline'}`;
  txt.textContent = online ? 'متصل' : 'غير متصل';
}
