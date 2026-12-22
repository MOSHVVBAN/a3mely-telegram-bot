// Dashboard views: Structured Tasks (due/priority), BiDi Reminders, Monitors & Identity Dossier
import { deleteReminder, fetchDashboard, mutateMonitor, mutateTask } from './api.js';
import { clearSelectedDue, getSelectedDueISO, initDatePicker } from './datepicker.js';
import { renderFormattedText } from './renderers.js';
import { showToast } from './ui.js';

export function renderDashboardData(data) {
  const tasks = data.tasks || [];
  const reminders = data.reminders || [];
  const monitors = data.monitors || [];

  const tBadge = document.getElementById('badge-tasks');
  const mBadge = document.getElementById('badge-monitors');
  if (tBadge) tBadge.textContent = String(tasks.length);
  if (mBadge) mBadge.textContent = String(monitors.length);

  renderTasks(tasks);
  renderReminders(reminders);
  renderMonitors(monitors);
  renderDossier(data.dossier || '');
}

function formatRunAt(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  const m = s.match(/(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
  if (m) return `${m[1]} · ${m[2]}`;
  return s.slice(0, 16);
}

function renderDossier(rawDossier) {
  const container = document.getElementById('dossier-list');
  if (!container) return;
  container.innerHTML = '';

  const lines = String(rawDossier || '')
    .split('\n')
    .map((l) => l.replace(/^[•\-*]\s*/, '').trim())
    .filter(Boolean);

  if (!lines.length) {
    const empty = document.createElement('div');
    empty.className = 'dossier-empty';
    empty.textContent = 'لسه مفيش بيانات محفوظة — ابدأ اتكلم مع اعملي وهيتعرّف عليك تلقائياً.';
    container.appendChild(empty);
    return;
  }

  lines.forEach((line) => {
    const colonIdx = line.indexOf(':');
    const label = colonIdx > 0 ? line.slice(0, colonIdx).trim() : 'معلومة';
    const value = colonIdx > 0 ? line.slice(colonIdx + 1).trim() : line;
    if (!value) return;

    const row = document.createElement('div');
    row.className = 'dossier-row';

    const lblEl = document.createElement('span');
    lblEl.className = 'dossier-label';
    lblEl.textContent = label;

    const valWrap = document.createElement('div');
    valWrap.className = 'dossier-value';

    if (label.includes('المواقع') || label.includes('المراقبات')) {
      const chips = document.createElement('div');
      chips.className = 'dossier-chips';
      const uniqueItems = [...new Set(value.split(/[،,]/).map((s) => s.trim()).filter(Boolean))];
      uniqueItems.forEach((item) => {
        const chip = document.createElement('span');
        chip.className = 'dossier-chip';
        chip.textContent = item;
        chips.appendChild(chip);
      });
      valWrap.appendChild(chips);
    } else {
      renderFormattedText(valWrap, value);
    }

    row.append(lblEl, valWrap);
    container.appendChild(row);
  });
}

function renderTasks(tasks) {
  const list = document.getElementById('tasks-list');
  if (!list) return;
  if (!tasks.length) {
    list.innerHTML = '<div class="list-row"><span style="color:var(--text-muted)">مفيش مهام مفتوحة حالياً.</span></div>';
    return;
  }
  list.innerHTML = '';
  tasks.forEach((t) => {
    const row = document.createElement('div');
    row.className = 'list-row';

    const body = document.createElement('div');
    body.className = 'row-content';

    let rawTitle = String(t.title || t.task || `#${t.id}`).trim();
    let prioLabel = '';
    let prioCls = '';
    if (rawTitle.startsWith('[عاجل]')) {
      prioLabel = 'عاجل';
      prioCls = 'urgent';
      rawTitle = rawTitle.replace('[عاجل]', '').trim();
    } else if (rawTitle.startsWith('[مهم]')) {
      prioLabel = 'مهم';
      prioCls = 'high';
      rawTitle = rawTitle.replace('[مهم]', '').trim();
    }

    const titleEl = document.createElement('div');
    renderFormattedText(titleEl, rawTitle);
    body.appendChild(titleEl);

    const dueFmt = formatRunAt(t.due_date);
    if (prioLabel || dueFmt) {
      const pills = document.createElement('div');
      pills.className = 'task-meta-pills';
      if (prioLabel) {
        const p = document.createElement('span');
        p.className = `prio-badge ${prioCls}`;
        p.textContent = prioLabel;
        pills.appendChild(p);
      }
      if (dueFmt) {
        const d = document.createElement('span');
        d.className = 'due-badge';
        d.setAttribute('dir', 'ltr');
        d.textContent = dueFmt;
        pills.appendChild(d);
      }
      body.appendChild(pills);
    }

    const actions = document.createElement('div');
    actions.style.display = 'flex';
    actions.style.gap = '6px';
    actions.style.flexShrink = '0';

    const doneBtn = document.createElement('button');
    doneBtn.className = 'small-btn';
    doneBtn.textContent = 'تم';
    doneBtn.onclick = async () => {
      await mutateTask({ action: 'complete', taskId: t.id });
      showToast('تم إنهاء المهمة');
      renderDashboardData(await fetchDashboard());
    };

    const delBtn = document.createElement('button');
    delBtn.className = 'small-btn danger';
    delBtn.textContent = 'حذف';
    delBtn.onclick = async () => {
      await mutateTask({ action: 'delete', taskId: t.id });
      showToast('تم حذف المهمة');
      renderDashboardData(await fetchDashboard());
    };

    actions.append(doneBtn, delBtn);
    row.append(body, actions);
    list.appendChild(row);
  });
}

function renderReminders(reminders) {
  const list = document.getElementById('reminders-list');
  if (!list) return;
  if (!reminders.length) {
    list.innerHTML = '<div class="list-row"><span style="color:var(--text-muted)">مفيش تذكيرات قادمة حالياً.</span></div>';
    return;
  }
  list.innerHTML = '';
  reminders.forEach((r) => {
    const row = document.createElement('div');
    row.className = 'list-row';

    const body = document.createElement('div');
    body.className = 'row-content';

    const cleanTxt = String(r.text || r.message || '')
      .replace(/^[^\u0600-\u06FFa-zA-Z0-9(«]+/, '')
      .trim();
    const txtEl = document.createElement('div');
    renderFormattedText(txtEl, cleanTxt);
    body.appendChild(txtEl);

    const when = formatRunAt(r.run_at || r.remind_at) || (r.cron_expr ? 'متكرر' : '');
    if (when) {
      const pills = document.createElement('div');
      pills.className = 'task-meta-pills';
      const badge = document.createElement('span');
      badge.className = 'due-badge';
      badge.setAttribute('dir', 'ltr');
      badge.textContent = when;
      pills.appendChild(badge);
      body.appendChild(pills);
    }

    const delBtn = document.createElement('button');
    delBtn.className = 'small-btn danger';
    delBtn.textContent = 'إلغاء';
    delBtn.style.flexShrink = '0';
    delBtn.onclick = async () => {
      await deleteReminder(r.id);
      showToast('تم إلغاء التذكير');
      renderDashboardData(await fetchDashboard());
    };

    row.append(body, delBtn);
    list.appendChild(row);
  });
}

function renderMonitors(monitors) {
  const list = document.getElementById('monitors-list');
  if (!list) return;
  if (!monitors.length) {
    list.innerHTML = '<div class="list-row"><span style="color:var(--text-muted)">مفيش مراقبات استباقية شغّالة حالياً.</span></div>';
    return;
  }
  list.innerHTML = '';
  monitors.forEach((m) => {
    const row = document.createElement('div');
    row.className = 'list-row';
    const body = document.createElement('div');
    body.className = 'row-content';
    const line = `${m.label || m.url} (كل ${m.interval_min} د)${m.condition_text ? ' — ' + m.condition_text : ''}`;
    renderFormattedText(body, line);

    const delBtn = document.createElement('button');
    delBtn.className = 'small-btn danger';
    delBtn.textContent = 'إيقاف';
    delBtn.style.flexShrink = '0';
    delBtn.onclick = async () => {
      await mutateMonitor({ action: 'delete', monitorId: m.id });
      showToast('تم إيقاف المراقبة');
      renderDashboardData(await fetchDashboard());
    };
    row.append(body, delBtn);
    list.appendChild(row);
  });
}

export function bindDashboardForms() {
  initDatePicker();

  let selectedPriority = 'normal';
  const prioWrap = document.getElementById('task-prio-seg');
  prioWrap?.querySelectorAll('button[data-prio]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selectedPriority = btn.dataset.prio || 'normal';
      prioWrap.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  const taskForm = document.getElementById('add-task-form');
  taskForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = document.getElementById('new-task-input');
    const title = (input?.value || '').trim();
    if (!title) return;
    await mutateTask({
      action: 'add',
      title,
      dueDate: getSelectedDueISO(),
      priority: selectedPriority,
    });
    input.value = '';
    clearSelectedDue();
    selectedPriority = 'normal';
    prioWrap?.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.prio === 'normal'));
    showToast('تمت إضافة المهمة');
    renderDashboardData(await fetchDashboard());
  });

  const monForm = document.getElementById('add-monitor-form');
  monForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const urlEl = document.getElementById('mon-url');
    const lblEl = document.getElementById('mon-label');
    const condEl = document.getElementById('mon-cond');
    const url = (urlEl?.value || '').trim();
    if (!url) return;
    await mutateMonitor({
      action: 'create',
      url,
      label: (lblEl?.value || '').trim(),
      condition: (condEl?.value || '').trim(),
      intervalMin: 15,
    });
    urlEl.value = '';
    lblEl.value = '';
    condEl.value = '';
    showToast('تم تفعيل المراقب الاستباقي');
    renderDashboardData(await fetchDashboard());
  });
}
