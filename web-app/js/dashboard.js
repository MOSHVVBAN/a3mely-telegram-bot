// Dashboard views: Tasks, Reminders, Proactive Monitors & Structured Identity Dossier
import { fetchDashboard, mutateMonitor, mutateTask } from './api.js';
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
    const label = document.createElement('span');
    label.textContent = t.title || t.task || `#${t.id}`;
    const actions = document.createElement('div');
    actions.style.display = 'flex';
    actions.style.gap = '6px';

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
    row.append(label, actions);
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
    const txt = document.createElement('span');
    txt.textContent = `${r.text || r.message || ''} — ${r.remind_at || ''}`;
    row.appendChild(txt);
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
    const txt = document.createElement('span');
    txt.textContent = `${m.label || m.url} (كل ${m.interval_min} د)${m.condition_text ? ' — ' + m.condition_text : ''}`;
    const delBtn = document.createElement('button');
    delBtn.className = 'small-btn danger';
    delBtn.textContent = 'إيقاف';
    delBtn.onclick = async () => {
      await mutateMonitor({ action: 'delete', monitorId: m.id });
      showToast('تم إيقاف المراقبة');
      renderDashboardData(await fetchDashboard());
    };
    row.append(txt, delBtn);
    list.appendChild(row);
  });
}

export function bindDashboardForms() {
  const taskForm = document.getElementById('add-task-form');
  taskForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = document.getElementById('new-task-input');
    const title = (input?.value || '').trim();
    if (!title) return;
    await mutateTask({ action: 'add', title });
    input.value = '';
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
