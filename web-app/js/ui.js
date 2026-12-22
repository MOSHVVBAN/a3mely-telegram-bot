// Navigation, mobile drawer, toast notifications & status indicator
const VIEW_TITLES = {
  chat: 'المحادثة الذكية',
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
  toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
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
  document.getElementById('sidebar')?.classList.toggle('open');
  document.getElementById('drawer-backdrop')?.classList.toggle('open');
}

export function closeDrawer() {
  document.getElementById('sidebar')?.classList.remove('open');
  document.getElementById('drawer-backdrop')?.classList.remove('open');
}

export function setConnectionStatus(online) {
  const dot = document.getElementById('status-dot');
  const txt = document.getElementById('status-text');
  if (!dot || !txt) return;
  dot.className = `status-dot ${online ? 'online' : 'offline'}`;
  txt.textContent = online ? 'متصل بالسيرفر السحابي' : 'السيرفر غير متصل حالياً';
}
