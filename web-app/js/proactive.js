// Universal Proactive Alerts, OS Notifications & Daily Digest preferences controller
import { ackProactiveAlert, fetchDigestPrefs, fetchProactiveAlerts, saveDigestPrefs } from './api.js';
import { triggerSend } from './chat.js';
import { detectUserTimeZone } from './timefmt.js';
import { showToast, switchView } from './ui.js';

let swReg = null;
const shownIds = new Set();

export async function initProactiveFeatures() {
  if ('serviceWorker' in navigator) {
    try {
      swReg = await navigator.serviceWorker.register('/sw.js');
    } catch (_) {}
  }
  bindNotificationToggle();
  bindDigestForm();
  checkProactiveAlerts();
}

function showOsNotification(alert) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  const opts = {
    body: alert.body || '',
    icon: '/assets/icon.png',
    badge: '/assets/icon.png',
    tag: `a3mely_${alert.id}`,
  };
  if (swReg?.showNotification) {
    swReg.showNotification(alert.title || 'A3MELY', opts).catch(() => {});
  } else {
    try {
      new Notification(alert.title || 'A3MELY', opts);
    } catch (_) {}
  }
}

function renderProactiveBanner(alert) {
  const host = document.getElementById('proactive-banner-host');
  if (!host || host.querySelector(`[data-alert-id="${alert.id}"]`)) return;

  const card = document.createElement('div');
  card.className = 'proactive-card';
  card.dataset.alertId = String(alert.id);

  const info = document.createElement('div');
  info.className = 'proactive-card-info';
  const title = document.createElement('strong');
  title.textContent = alert.title || 'تنبيه استباقي';
  const body = document.createElement('p');
  body.textContent = alert.body || '';
  info.append(title, body);

  const actions = document.createElement('div');
  actions.className = 'proactive-card-actions';

  if (alert.action_prompt) {
    const actBtn = document.createElement('button');
    actBtn.type = 'button';
    actBtn.className = 'primary-btn';
    actBtn.style.padding = '6px 12px';
    actBtn.style.fontSize = '12px';
    actBtn.textContent = alert.action_label || 'تنفيذ';
    actBtn.onclick = async () => {
      card.remove();
      ackProactiveAlert(alert.id).catch(() => {});
      switchView('chat');
      await triggerSend(alert.action_prompt);
    };
    actions.appendChild(actBtn);
  }

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'small-btn';
  closeBtn.textContent = 'تم';
  closeBtn.onclick = () => {
    card.remove();
    ackProactiveAlert(alert.id).catch(() => {});
  };
  actions.appendChild(closeBtn);

  card.append(info, actions);
  host.appendChild(card);
}

export async function checkProactiveAlerts() {
  try {
    const res = await fetchProactiveAlerts();
    if (!res?.ok || !Array.isArray(res.alerts)) return;
    res.alerts.forEach((a) => {
      if (shownIds.has(a.id)) return;
      shownIds.add(a.id);
      renderProactiveBanner(a);
      showOsNotification(a);
    });
  } catch (_) {}
}

function bindNotificationToggle() {
  const btn = document.getElementById('enable-notifs-btn');
  const badge = document.getElementById('notifs-status-badge');
  if (!btn) return;

  const sync = () => {
    if (!('Notification' in window)) {
      btn.style.display = 'none';
      if (badge) badge.textContent = 'غير مدعوم';
      return;
    }
    const perm = Notification.permission;
    const savedOn = localStorage.getItem('a3mely_notifs_enabled') === '1';
    if (perm === 'granted' && !savedOn) {
      localStorage.setItem('a3mely_notifs_enabled', '1');
    } else if (perm === 'denied') {
      localStorage.removeItem('a3mely_notifs_enabled');
    }
    if (badge) {
      badge.textContent = perm === 'granted' ? 'مفعّلة' : perm === 'denied' ? 'محظورة من المتصفح' : 'غير مفعّلة';
      badge.classList.toggle('is-linked', perm === 'granted');
    }
    btn.textContent = perm === 'granted' ? 'اختبار الإشعارات' : perm === 'denied' ? 'مفعّل من الإعدادات فقط' : 'تفعيل الإشعارات';
  };
  sync();
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) sync();
  });
  window.addEventListener('focus', sync);

  btn.addEventListener('click', async () => {
    if (!('Notification' in window)) return;
    if (Notification.permission === 'granted') {
      showOsNotification({
        id: `test_${Date.now()}`,
        title: 'A3MELY | اعملي',
        body: 'الإشعارات شغّالة تمام وهتوصلك حتى لو التبويب في الخلفية.',
      });
      showToast('تم إرسال إشعار تجريبي');
      return;
    }
    if (Notification.permission === 'denied') {
      showToast('الإشعارات محظورة من المتصفح — اضغط على أيقونة القفل جنب الرابط واسمح بيها');
      sync();
      return;
    }
    try {
      const perm = await Notification.requestPermission();
      sync();
      if (perm === 'granted') {
        localStorage.setItem('a3mely_notifs_enabled', '1');
        showToast('تم تفعيل إشعارات المتصفح والموبايل');
        showOsNotification({
          id: `welcome_${Date.now()}`,
          title: 'A3MELY | اعملي',
          body: 'تم تفعيل الإشعارات بنجاح.',
        });
      } else if (perm === 'denied') {
        showToast('تم رفض إذن الإشعارات — تقدر تفعّله من إعدادات المتصفح');
      } else {
        showToast('لم يتم تأكيد إذن الإشعارات — جرب تضغط «سماح» لما يظهر الطلب');
      }
    } catch (_) {
      sync();
      showToast('تعذر طلب إذن الإشعارات في هذا المتصفح');
    }
  });
}

async function bindDigestForm() {
  const toggle = document.getElementById('digest-enabled-toggle');
  const timeInput = document.getElementById('digest-time-input');
  const saveBtn = document.getElementById('digest-save-btn');
  if (!toggle || !timeInput || !saveBtn) return;

  try {
    const res = await fetchDigestPrefs();
    if (res?.ok && res.prefs) {
      toggle.checked = Boolean(res.prefs.enabled);
      timeInput.value = res.prefs.time_hhmm || '08:00';
    }
  } catch (_) {}

  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    try {
      await saveDigestPrefs({
        enabled: toggle.checked,
        timeHhmm: timeInput.value || '08:00',
        tzName: detectUserTimeZone(),
      });
      showToast(toggle.checked ? 'تم تفعيل الملخص اليومي الاستباقي' : 'تم إيقاف الملخص اليومي');
    } catch (_) {
      showToast('تعذّر حفظ إعدادات الملخص');
    } finally {
      saveBtn.disabled = false;
    }
  });
}
