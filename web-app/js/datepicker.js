// Sleek custom Obsidian/Linear-style Date & Time Picker popover (region-aware 12h / 24h)
import { formatClockTime, is24HourClock } from './timefmt.js';

const MONTHS_AR = [
  'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
  'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر',
];
const WEEKDAYS_AR = ['أح', 'إث', 'ثل', 'أر', 'خم', 'جم', 'سب'];

let selectedDate = null; // Date (local Y/M/D)
let viewYear = new Date().getFullYear();
let viewMonth = new Date().getMonth();
let hour24 = 18;
let minute = 0;

function pad(n) {
  return String(n).padStart(2, '0');
}

export function getSelectedDueISO() {
  if (!selectedDate) return '';
  const y = selectedDate.getFullYear();
  const m = pad(selectedDate.getMonth() + 1);
  const d = pad(selectedDate.getDate());
  return `${y}-${m}-${d} ${pad(hour24)}:${pad(minute)}`;
}

export function clearSelectedDue() {
  selectedDate = null;
  updateTriggerLabel();
}

function updateTriggerLabel() {
  const lbl = document.getElementById('dp-trigger-label');
  const clearBtn = document.getElementById('dp-clear-inline');
  if (!lbl) return;
  if (!selectedDate) {
    lbl.textContent = 'الموعد (اختياري)';
    if (clearBtn) clearBtn.style.display = 'none';
    return;
  }
  const day = selectedDate.getDate();
  const mon = MONTHS_AR[selectedDate.getMonth()];
  lbl.textContent = `${day} ${mon} · ${formatClockTime(hour24, minute)}`;
  if (clearBtn) clearBtn.style.display = 'inline-flex';
}

function renderCalendar(gridEl, titleEl) {
  if (!gridEl || !titleEl) return;
  titleEl.textContent = `${MONTHS_AR[viewMonth]} ${viewYear}`;
  gridEl.innerHTML = '';

  WEEKDAYS_AR.forEach((w) => {
    const h = document.createElement('span');
    h.className = 'dp-wd';
    h.textContent = w;
    gridEl.appendChild(h);
  });

  const firstDay = new Date(viewYear, viewMonth, 1).getDay();
  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
  const today = new Date();

  for (let i = 0; i < firstDay; i += 1) {
    const empty = document.createElement('span');
    empty.className = 'dp-day empty';
    gridEl.appendChild(empty);
  }

  for (let d = 1; d <= daysInMonth; d += 1) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'dp-day';
    btn.textContent = String(d);

    const isToday =
      d === today.getDate() && viewMonth === today.getMonth() && viewYear === today.getFullYear();
    const isSel =
      selectedDate &&
      d === selectedDate.getDate() &&
      viewMonth === selectedDate.getMonth() &&
      viewYear === selectedDate.getFullYear();

    if (isToday) btn.classList.add('is-today');
    if (isSel) btn.classList.add('is-selected');

    btn.onclick = () => {
      selectedDate = new Date(viewYear, viewMonth, d);
      renderCalendar(gridEl, titleEl);
      updateTriggerLabel();
    };
    gridEl.appendChild(btn);
  }
}

export function initDatePicker() {
  const trigger = document.getElementById('dp-trigger');
  const popover = document.getElementById('dp-popover');
  const clearInline = document.getElementById('dp-clear-inline');
  if (!trigger || !popover) return;

  popover.innerHTML = `
    <div class="dp-presets">
      <button type="button" class="dp-preset" data-days="0">اليوم</button>
      <button type="button" class="dp-preset" data-days="1">غداً</button>
      <button type="button" class="dp-preset" data-days="3">بعد 3 أيام</button>
      <button type="button" class="dp-preset" data-days="7">الأسبوع الجاي</button>
    </div>
    <div class="dp-head">
      <button type="button" class="dp-nav" id="dp-prev" aria-label="الشهر السابق">‹</button>
      <strong class="dp-month-title" id="dp-month-title"></strong>
      <button type="button" class="dp-nav" id="dp-next" aria-label="الشهر التالي">›</button>
    </div>
    <div class="dp-grid" id="dp-grid"></div>
    <div class="dp-time-row">
      <span class="dp-time-label">الوقت</span>
      <div class="dp-time-controls" dir="ltr">
        <select id="dp-hour" class="dp-select"></select>
        <span>:</span>
        <select id="dp-min" class="dp-select"></select>
        <div class="dp-ampm">
          <button type="button" id="dp-am">ص</button>
          <button type="button" id="dp-pm" class="active">م</button>
        </div>
      </div>
    </div>
    <div class="dp-footer">
      <button type="button" class="small-btn" id="dp-clear">مسح</button>
      <button type="button" class="primary-btn dp-confirm" id="dp-done">تأكيد</button>
    </div>
  `;

  const gridEl = popover.querySelector('#dp-grid');
  const titleEl = popover.querySelector('#dp-month-title');
  const hourSel = popover.querySelector('#dp-hour');
  const minSel = popover.querySelector('#dp-min');
  const amBtn = popover.querySelector('#dp-am');
  const pmBtn = popover.querySelector('#dp-pm');

  const use24 = is24HourClock();
  const ampmWrap = popover.querySelector('.dp-ampm');
  if (ampmWrap) ampmWrap.style.display = use24 ? 'none' : 'inline-flex';

  const curIsPM = hour24 >= 12;
  const curH12 = hour24 % 12 === 0 ? 12 : hour24 % 12;

  if (use24) {
    for (let h = 0; h < 24; h += 1) {
      const o = document.createElement('option');
      o.value = String(h);
      o.textContent = pad(h);
      if (h === hour24) o.selected = true;
      hourSel.appendChild(o);
    }
  } else {
    for (let h = 1; h <= 12; h += 1) {
      const o = document.createElement('option');
      o.value = String(h);
      o.textContent = pad(h);
      if (h === curH12) o.selected = true;
      hourSel.appendChild(o);
    }
    amBtn.classList.toggle('active', !curIsPM);
    pmBtn.classList.toggle('active', curIsPM);
  }

  for (let m = 0; m < 60; m += 5) {
    const o = document.createElement('option');
    o.value = String(m);
    o.textContent = pad(m);
    if (m === minute) o.selected = true;
    minSel.appendChild(o);
  }

  const syncFrom12 = () => {
    const h12 = Number(hourSel.value);
    const pm = pmBtn.classList.contains('active');
    hour24 = pm ? (h12 === 12 ? 12 : h12 + 12) : (h12 === 12 ? 0 : h12);
  };

  hourSel.onchange = () => {
    if (use24) hour24 = Number(hourSel.value);
    else syncFrom12();
    if (!selectedDate) selectedDate = new Date();
    updateTriggerLabel();
  };
  minSel.onchange = () => {
    minute = Number(minSel.value);
    if (!selectedDate) selectedDate = new Date();
    updateTriggerLabel();
  };
  amBtn.onclick = () => {
    amBtn.classList.add('active');
    pmBtn.classList.remove('active');
    syncFrom12();
    if (selectedDate) updateTriggerLabel();
  };
  pmBtn.onclick = () => {
    pmBtn.classList.add('active');
    amBtn.classList.remove('active');
    syncFrom12();
    if (selectedDate) updateTriggerLabel();
  };

  popover.querySelectorAll('.dp-preset').forEach((b) => {
    b.onclick = () => {
      const days = Number(b.dataset.days || 0);
      const d = new Date();
      d.setDate(d.getDate() + days);
      selectedDate = new Date(d.getFullYear(), d.getMonth(), d.getDate());
      viewYear = selectedDate.getFullYear();
      viewMonth = selectedDate.getMonth();
      renderCalendar(gridEl, titleEl);
      updateTriggerLabel();
    };
  });

  popover.querySelector('#dp-prev').onclick = () => {
    viewMonth -= 1;
    if (viewMonth < 0) { viewMonth = 11; viewYear -= 1; }
    renderCalendar(gridEl, titleEl);
  };
  popover.querySelector('#dp-next').onclick = () => {
    viewMonth += 1;
    if (viewMonth > 11) { viewMonth = 0; viewYear += 1; }
    renderCalendar(gridEl, titleEl);
  };

  popover.querySelector('#dp-clear').onclick = () => {
    clearSelectedDue();
    renderCalendar(gridEl, titleEl);
    popover.classList.remove('open');
  };
  popover.querySelector('#dp-done').onclick = () => {
    if (!selectedDate) selectedDate = new Date();
    updateTriggerLabel();
    popover.classList.remove('open');
  };

  clearInline?.addEventListener('click', (e) => {
    e.stopPropagation();
    clearSelectedDue();
    renderCalendar(gridEl, titleEl);
  });

  trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    const isOpen = popover.classList.toggle('open');
    if (isOpen) renderCalendar(gridEl, titleEl);
  });

  document.addEventListener('click', (e) => {
    if (!popover.contains(e.target) && !trigger.contains(e.target)) {
      popover.classList.remove('open');
    }
  });
}
