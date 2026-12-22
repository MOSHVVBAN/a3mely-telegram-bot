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

export function confirmDialog({ title = 'تأكيد الحذف', message = '', confirmText = 'حذف', cancelText = 'إلغاء' } = {}) {
  return new Promise((resolve) => {
    document.getElementById('a3mely-confirm-backdrop')?.remove();
    const backdrop = document.createElement('div');
    backdrop.id = 'a3mely-confirm-backdrop';
    backdrop.className = 'modal-backdrop';

    const card = document.createElement('div');
    card.className = 'modal-card';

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

    const close = (val) => {
      backdrop.remove();
      resolve(val);
    };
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
  document.querySelectorAll('.view-container').forEach((v) => {
    v.classList.toggle('active', v.dataset.view === viewName);
  });
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.nav === viewName);
  });
  const titleEl = document.getElementById('topbar-title');
  if (titleEl) titleEl.textContent = VIEW_TITLES[viewName] || 'A3MELY';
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
