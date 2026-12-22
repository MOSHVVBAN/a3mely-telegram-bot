// Dashboard views: Tasks, Reminders, Proactive Monitors & Compact User Dossier
import { fetchDashboard, mutateMonitor, mutateTask } from './api.js';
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

  const dossierEl = document.getElementById('dossier-text');
  if (dossierEl) {
    dossierEl.textContent = data.dossier || 'لسه مفيش بيانات محفوظة — ابدأ اتكلم مع اعملي وهيتعرّف عليك تلقائياً.';
  }
}

function renderTasks(tasks) {
  const list = document.getElementById('tasks-list');
  if (!list) return;
  if (!tasks.length) {
    list.innerHTML = '<div class="list-row"><span>مفيش مهام مفتوحة حالياً ✨</span></div>';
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
    doneBtn.textContent = 'تم ✅';
    doneBtn.onclick = async () => {
      await mutateTask({ action: 'complete', taskId: t.id });
      showToast('تم إنهاء المهمة ✅');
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
    list.innerHTML = '<div class="list-row"><span>مفيش تذكيرات قادمة حالياً.</span></div>';
    return;
  }
  list.innerHTML = '';
  reminders.forEach((r) => {
    const row = document.createElement('div');
    row.className = 'list-row';
    const txt = document.createElement('span');
    txt.textContent = `⏰ ${r.text || r.message || ''} — ${r.remind_at || ''}`;
    row.appendChild(txt);
    list.appendChild(row);
  });
}

function renderMonitors(monitors) {
  const list = document.getElementById('monitors-list');
  if (!list) return;
  if (!monitors.length) {
    list.innerHTML = '<div class="list-row"><span>مفيش مراقبات استباقية شغّالة حالياً.</span></div>';
    return;
  }
  list.innerHTML = '';
  monitors.forEach((m) => {
    const row = document.createElement('div');
    row.className = 'list-row';
    const txt = document.createElement('span');
    txt.textContent = `🔔 ${m.label || m.url} (كل ${m.interval_min} د)${m.condition_text ? ' — ' + m.condition_text : ''}`;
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
    showToast('تمت إضافة المهمة ✅');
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
    showToast('🔔 تم تفعيل المراقب الاستباقي');
    renderDashboardData(await fetchDashboard());
  });
}
