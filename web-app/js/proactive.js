// Universal Proactive Alerts, OS Notifications, Opt-In Banner & Daily Digest controller
import { ackProactiveAlert, fetchDigestPrefs, fetchProactiveAlerts, saveDigestPrefs } from './api.js';
import { getApiBase, getSessionToken } from './config.js';
import { triggerSend } from './chat.js';
import { detectUserTimeZone } from './timefmt.js';
import { showToast, switchView } from './ui.js';
import { createBellIcon, createCheckIcon, formatProactiveNotice } from './proactive-format.js';

let swReg = null;
let pollTimer = null;
let pollFailStreak = 0;
const BASE_POLL_MS = 30_000;
const MAX_POLL_MS = 300_000;
const shownIds = new Set();
const NOTIF_DISMISS_KEY = 'a3mely_notif_prompt_dismissed_at';

export async function initProactiveFeatures() {
  if ('serviceWorker' in navigator) {
    try {
      swReg = await navigator.serviceWorker.register('/sw.js');
    } catch (_) {}
  }
  bindNotificationToggle();
  bindDigestForm();
  maybeRenderNotifOptInBanner();
  checkProactiveAlerts();
  startProactivePollLoop();
}

function scheduleNextProactivePoll() {
  clearTimeout(pollTimer);
  const delay = Math.min(MAX_POLL_MS, BASE_POLL_MS * Math.pow(2, pollFailStreak));
  pollTimer = setTimeout(async () => {
    if (!navigator.onLine || document.hidden || !getSessionToken()) {
      scheduleNextProactivePoll();
      return;
    }
    await checkProactiveAlerts();
    scheduleNextProactivePoll();
  }, delay);
}

function startProactivePollLoop() {
  scheduleNextProactivePoll();
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && navigator.onLine && getSessionToken()) checkProactiveAlerts();
  });
  window.addEventListener('focus', () => {
    if (!document.hidden && navigator.onLine && getSessionToken()) checkProactiveAlerts();
  });
  window.addEventListener('online', () => {
    pollFailStreak = 0;
    if (!document.hidden && getSessionToken()) checkProactiveAlerts();
    scheduleNextProactivePoll();
  });
}

function showOsNotification(alert) {
  const title = alert.title || 'A3MELY | اعملي';
  const body = alert.body || '';
  if (window.pywebview?.api?.show_notification) {
    try {
      window.pywebview.api.show_notification(title, body);
      return;
    } catch (_) {}
  }
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  const opts = {
    body,
    icon: '/assets/icon.png',
    badge: '/assets/icon.png',
    tag: `a3mely_${alert.id}`,
    requireInteraction: alert.kind === 'admin_error' || alert.kind === 'reminder',
  };
  const fallbackWindowNotif = () => {
    try {
      const n = new Notification(title, opts);
      n.onclick = () => {
        window.focus();
        n.close();
      };
    } catch (_) {}
  };
  if (swReg?.active && swReg?.showNotification) {
    swReg.showNotification(title, opts).catch(fallbackWindowNotif);
  } else {
    fallbackWindowNotif();
  }
}

function maybeRenderNotifOptInBanner() {
  if (window.pywebview?.api?.show_notification) return;
  if (!('Notification' in window) || Notification.permission !== 'default') return;
  const dismissedAt = Number(localStorage.getItem(NOTIF_DISMISS_KEY) || 0);
  if (dismissedAt && Date.now() - dismissedAt < 7 * 86400 * 1000) return;

  const host = document.getElementById('proactive-banner-host');
  if (!host || host.querySelector('#notif-optin-banner')) return;

  const card = document.createElement('div');
  card.className = 'proactive-card';
  card.id = 'notif-optin-banner';

  const info = document.createElement('div');
  info.className = 'proactive-card-info';
  const title = document.createElement('strong');
  title.textContent = 'تفعيل الإشعارات';
  const body = document.createElement('p');
  body.textContent = 'فعّل الإشعارات عشان توصلك تذكيراتك وتنبيهاتك أول بأول حتى لو الصفحة في الخلفية.';
  info.append(title, body);

  const actions = document.createElement('div');
  actions.className = 'proactive-card-actions';

  const enableBtn = document.createElement('button');
  enableBtn.type = 'button';
  enableBtn.className = 'primary-btn';
  enableBtn.style.padding = '6px 12px';
  enableBtn.style.fontSize = '12px';
  enableBtn.textContent = 'تفعيل الإشعارات';
  enableBtn.onclick = async () => {
    try {
      const perm = await Notification.requestPermission();
      window.dispatchEvent(new Event('focus'));
      if (perm === 'granted') {
        localStorage.setItem('a3mely_notifs_enabled', '1');
        card.remove();
        showToast('تم تفعيل الإشعارات بنجاح');
        showOsNotification({
          id: `welcome_${Date.now()}`,
          title: 'A3MELY | اعملي',
          body: 'الإشعارات شغّالة وهتوصلك أول بأول.',
        });
      } else {
        localStorage.setItem(NOTIF_DISMISS_KEY, String(Date.now()));
        card.remove();
        showToast('تقدر تفعّل الإشعارات لاحقاً من الإعدادات');
      }
    } catch (_) {
      card.remove();
    }
  };

  const dismissBtn = document.createElement('button');
  dismissBtn.type = 'button';
  dismissBtn.className = 'small-btn';
  dismissBtn.textContent = 'لاحقاً';
  dismissBtn.onclick = () => {
    localStorage.setItem(NOTIF_DISMISS_KEY, String(Date.now()));
    card.remove();
  };

  actions.append(enableBtn, dismissBtn);
  card.append(info, actions);
  host.prepend(card);
}

function renderProactiveBanner(alert) {
  const host = document.getElementById('proactive-banner-host');
  if (!host || host.querySelector(`[data-alert-id="${alert.id}"]`)) return;

  const cleanText = formatProactiveNotice(alert);
  const card = document.createElement('div');
  card.className = 'proactive-card proactive-notice-bar';
  card.dataset.alertId = String(alert.id);

  const lead = document.createElement('button');
  lead.type = 'button';
  lead.className = 'proactive-notice-main';
  lead.title = 'اضغط للمساعدة السريعة';
  const textSpan = document.createElement('span');
  textSpan.className = 'proactive-notice-text';
  textSpan.textContent = cleanText;
  lead.append(createBellIcon(), textSpan);
  lead.onclick = () => {
    switchView('chat');
    const input = document.getElementById('chat-input');
    if (input) {
      input.value = alert.action_prompt || `ساعدني بخصوص: ${cleanText}`;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.focus();
    }
  };

  const actions = document.createElement('div');
  actions.className = 'proactive-card-actions';

  if (alert.action_prompt) {
    const actBtn = document.createElement('button');
    actBtn.type = 'button';
    actBtn.className = 'proactive-ghost-btn proactive-ghost-primary';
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
  closeBtn.className = 'proactive-ghost-btn';
  closeBtn.title = 'تم';
  closeBtn.setAttribute('aria-label', 'تم');
  const label = document.createElement('span');
  label.textContent = 'تم';
  closeBtn.append(createCheckIcon(), label);
  closeBtn.onclick = () => {
    card.remove();
    ackProactiveAlert(alert.id).catch(() => {});
  };
  actions.appendChild(closeBtn);

  card.append(lead, actions);
  host.appendChild(card);
}

export async function checkProactiveAlerts() {
  if (!navigator.onLine || document.hidden || !getSessionToken()) return;
  try {
    const res = await fetchProactiveAlerts();
    pollFailStreak = 0;
    if (!res?.ok || !Array.isArray(res.alerts)) return;
    res.alerts.forEach((a) => {
      if (shownIds.has(a.id)) return;
      shownIds.add(a.id);
      renderProactiveBanner(a);
      showOsNotification(a);
    });
  } catch (_) {
    pollFailStreak = Math.min(pollFailStreak + 1, 4);
  }
}

function bindNotificationToggle() {
  const btn = document.getElementById('enable-notifs-btn');
  const badge = document.getElementById('notifs-status-badge');
  if (!btn) return;

  const sync = () => {
    if (window.pywebview?.api?.show_notification) {
      document.getElementById('notif-optin-banner')?.remove();
      localStorage.setItem('a3mely_notifs_enabled', '1');
      if (badge) {
        badge.textContent = 'مفعّلة (ويندوز)';
        badge.classList.add('is-linked');
      }
      btn.style.display = '';
      btn.textContent = 'اختبار الإشعارات';
      return;
    }
    if (window.A3melyAndroid?.executeLocalAction) {
      document.getElementById('notif-optin-banner')?.remove();
      if (badge) {
        badge.textContent = 'تطبيق الموبايل';
        badge.classList.add('is-linked');
      }
      btn.style.display = '';
      btn.textContent = 'اختبار الإشعارات';
      return;
    }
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
    if (perm !== 'default') {
      document.getElementById('notif-optin-banner')?.remove();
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

  const pushToPairedDevices = async () => {
    try {
      const token = getSessionToken();
      if (!token) return null;
      const r = await fetch(`${getApiBase()}/api/web/proactive/test-push`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!r.ok) return null;
      const d = await r.json();
      return d?.sent || null;
    } catch (_) {
      return null;
    }
  };

  btn.addEventListener('click', async () => {
    if (window.pywebview?.api?.show_notification) {
      window.pywebview.api.show_notification('A3MELY | اعملي', 'إشعارات ويندوز شغّالة تمام وهتوصلك أول بأول.');
      const sent = await pushToPairedDevices();
      showToast(sent?.phone ? 'تم إرسال إشعار للكمبيوتر والموبايل' : 'تم إرسال إشعار ويندوز تجريبي');
      return;
    }
    if (window.A3melyAndroid?.executeLocalAction) {
      showToast('جاري إرسال إشعار تجريبي...');
      const sent = await pushToPairedDevices();
      if (sent?.phone && sent?.pc) {
        showToast('وصل الإشعار للموبايل والكمبيوتر بنجاح');
      } else if (sent?.phone) {
        showToast('وصل الإشعار للموبايل بنجاح');
      } else {
        showToast('لم يصل الإشعار — تأكد من تحديث تطبيق الموبايل (v82+) والسماح بالإشعارات من إعدادات الهاتف');
      }
      return;
    }
    if (!('Notification' in window)) {
      const sent = await pushToPairedDevices();
      showToast(sent?.pc || sent?.phone ? 'تم إرسال إشعار لأجهزتك المربوطة' : 'اربط موبايلك أو الكمبيوتر لاستقبال إشعارات الخلفية');
      return;
    }
    if (Notification.permission === 'granted') {
      showOsNotification({
        id: `test_${Date.now()}`,
        title: 'A3MELY | اعملي',
        body: 'الإشعارات شغّالة تمام وهتوصلك حتى لو الموقع مقفول.',
      });
      const sent = await pushToPairedDevices();
      const targets = [sent?.phone ? 'الموبايل' : '', sent?.pc ? 'الكمبيوتر' : ''].filter(Boolean).join(' و');
      showToast(targets ? `تم إرسال إشعار تجريبي إلى ${targets}` : 'تم إرسال إشعار تجريبي');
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
