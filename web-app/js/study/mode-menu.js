// Custom Meet/Webex-style upward mode picker for the A3MELY Live Study Room.
// Replaces the ugly native browser <select> dropdown in the bottom dock.

const MODE_OPTIONS = [
  {
    id: 'explain',
    label: 'شرح تفاعلي',
    hint: 'نفهم الفكرة خطوة بخطوة',
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>',
  },
  {
    id: 'quiz',
    label: 'امتحان شفوي',
    hint: 'سؤال بسؤال وتقييم فوري',
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  },
  {
    id: 'review',
    label: 'مراجعة سريعة',
    hint: 'أهم القواعد قبل الامتحان',
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
  },
];

const CHEVRON_SVG =
  '<svg class="sr-mode-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="18 15 12 9 6 15"/></svg>';
const CHECK_SVG =
  '<svg class="sr-mode-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';

export function getModeLabel(modeId) {
  return MODE_OPTIONS.find((m) => m.id === modeId)?.label || 'شرح تفاعلي';
}

export function createModeMenuController({ containerEl, initialMode = 'explain', onChange }) {
  if (!containerEl) return { setValue() {}, destroy() {} };

  let current = MODE_OPTIONS.some((m) => m.id === initialMode) ? initialMode : 'explain';
  let open = false;

  containerEl.innerHTML = `
    <div class="sr-mode-wrap" id="sr-mode-wrap">
      <button type="button" class="sr-mode-trigger" id="sr-mode-trigger" aria-haspopup="listbox" aria-expanded="false">
        <span class="sr-mode-trigger-ico"></span>
        <span class="sr-mode-trigger-label"></span>
        ${CHEVRON_SVG}
      </button>
      <div class="sr-mode-menu" id="sr-mode-menu" role="listbox">
        ${MODE_OPTIONS.map(
          (opt) => `
          <button type="button" class="sr-mode-item" role="option" data-mode="${opt.id}">
            <span class="sr-mode-item-ico">${opt.icon}</span>
            <span class="sr-mode-item-text">
              <strong>${opt.label}</strong>
              <small>${opt.hint}</small>
            </span>
            ${CHECK_SVG}
          </button>`,
        ).join('')}
      </div>
    </div>
  `;

  const wrap = containerEl.querySelector('#sr-mode-wrap');
  const trigger = containerEl.querySelector('#sr-mode-trigger');
  const triggerIco = containerEl.querySelector('.sr-mode-trigger-ico');
  const triggerLbl = containerEl.querySelector('.sr-mode-trigger-label');
  const menu = containerEl.querySelector('#sr-mode-menu');

  const syncUi = () => {
    const active = MODE_OPTIONS.find((m) => m.id === current) || MODE_OPTIONS[0];
    if (triggerIco) triggerIco.innerHTML = active.icon;
    if (triggerLbl) triggerLbl.textContent = active.label;
    menu?.querySelectorAll('.sr-mode-item').forEach((btn) => {
      const isActive = btn.dataset.mode === current;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-selected', String(isActive));
    });
  };

  const setOpen = (next) => {
    open = Boolean(next);
    wrap?.classList.toggle('open', open);
    trigger?.setAttribute('aria-expanded', String(open));
  };

  trigger?.addEventListener('click', (e) => {
    e.stopPropagation();
    setOpen(!open);
  });

  menu?.querySelectorAll('.sr-mode-item').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const nextMode = btn.dataset.mode || 'explain';
      const changed = nextMode !== current;
      current = nextMode;
      syncUi();
      setOpen(false);
      if (changed) onChange?.(current, getModeLabel(current));
    });
  });

  const onDocClick = (e) => {
    if (open && wrap && !wrap.contains(e.target)) setOpen(false);
  };
  const onKeyDown = (e) => {
    if (open && e.key === 'Escape') setOpen(false);
  };
  document.addEventListener('click', onDocClick);
  document.addEventListener('keydown', onKeyDown);

  syncUi();

  return {
    setValue(modeId) {
      if (MODE_OPTIONS.some((m) => m.id === modeId)) {
        current = modeId;
        syncUi();
      }
    },
    destroy() {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onKeyDown);
    },
  };
}
