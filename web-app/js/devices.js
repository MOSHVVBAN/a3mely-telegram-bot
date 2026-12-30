// Telegram-free PC & Android Companion pairing UI inside Web App Settings.
import { getApiBase, getSessionToken, getUserId } from './config.js';
import { showToast } from './ui.js';

let _desktopAutoPairRunning = false;
let _lastForcePairAt = 0;

export async function syncDesktopAppAutoPair(opts = {}) {
  const { force = false } = opts || {};
  const api = window.pywebview?.api;
  const token = getSessionToken();
  const uid = Number(getUserId() || 0);
  if (!api || !token || !uid || _desktopAutoPairRunning) return;
  if (force && Date.now() - _lastForcePairAt < 60_000) return;
  _desktopAutoPairRunning = true;
  if (force) _lastForcePairAt = Date.now();
  try {
    const pairedUid = Number((await api.get_paired_user_id?.()) || 0);
    if (!force && pairedUid === uid) return;
    const isTauri = Boolean(window.__A3MELY_TAURI__);
    const resp = await fetch(`${getApiBase()}/api/web/devices/pair`, {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ device: 'pc', force_new: !!force, auto_ticket: isTauri }),
    });
    const data = await resp.json();
    if (resp.ok && data?.code) {
      const res = await api.auto_pair_with_code(String(data.code));
      if (res?.ok) {
        setTimeout(() => refreshWebDevicesStatus({ skipAutoPair: true }), 450);
      }
    }
  } catch (_) {
  } finally {
    _desktopAutoPairRunning = false;
  }
}

function authHeaders() {
  const token = getSessionToken();
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

function setBadge(id, paired, online, name) {
  const el = document.getElementById(id);
  if (!el) return;
  if (online) {
    el.textContent = `متصل الآن (${name})`;
    el.className = 'status-badge linked';
  } else if (paired) {
    el.textContent = `مربوط — أوفلاين (${name})`;
    el.className = 'status-badge';
  } else {
    el.textContent = 'غير مربوط';
    el.className = 'status-badge';
  }
}

export async function refreshWebDevicesStatus(opts = {}) {
  const { skipAutoPair = false } = opts || {};
  const base = getApiBase();
  const hasDesktopBridge = Boolean(window.pywebview?.api?.execute_local_command);
  const pcDl = document.getElementById('dev-pc-download');
  const phDl = document.getElementById('dev-phone-download');
  const bust = Date.now();
  if (pcDl) {
    pcDl.href = `/download/a3mely-pc-agent.exe?t=${bust}`;
    if (pcDl.dataset.bustBound !== '1') {
      pcDl.dataset.bustBound = '1';
      pcDl.addEventListener('click', () => { pcDl.href = `/download/a3mely-pc-agent.exe?t=${Date.now()}`; });
    }
  }
  if (phDl) {
    phDl.href = `/download/a3mely-companion.apk?t=${bust}`;
    if (phDl.dataset.bustBound !== '1') {
      phDl.dataset.bustBound = '1';
      phDl.addEventListener('click', () => { phDl.href = `/download/a3mely-companion.apk?t=${Date.now()}`; });
    }
  }

  if (!getSessionToken()) {
    if (hasDesktopBridge) {
      const el = document.getElementById('dev-pc-badge');
      if (el) {
        el.textContent = 'متصل محلياً (سجّل دخولك للمزامنة)';
        el.className = 'status-badge linked';
      }
    }
    return;
  }
  try {
    const resp = await fetch(`${base}/api/web/devices/status`, { headers: authHeaders() });
    if (!resp.ok) return;
    const data = await resp.json();
    const d = data?.devices || {};
    const pcOnlineFinal = Boolean(hasDesktopBridge || d.pc_online);
    const phoneOnlineFinal = Boolean(window.A3melyAndroid?.executeLocalAction || d.phone_online);
    const phoneNameFinal = d.phone_name || 'الموبايل';
    const rawPcName = (d.pc_name && d.pc_name !== 'الكمبيوتر' && d.pc_name.toLowerCase() !== phoneNameFinal.toLowerCase())
      ? d.pc_name
      : '';
    const pcNameFinal = rawPcName || (hasDesktopBridge ? 'تطبيق الكمبيوتر' : 'الكمبيوتر');
    if (hasDesktopBridge && !d.pc_online) {
      setBadge('dev-pc-badge', true, true, pcNameFinal);
      if (!skipAutoPair) {
        syncDesktopAppAutoPair({ force: true });
      }
    } else {
      setBadge('dev-pc-badge', d.pc_paired, d.pc_online, pcNameFinal);
    }
    const pcPairedFinal = Boolean(d.pc_paired || hasDesktopBridge);
    const phonePairedFinal = Boolean(d.phone_paired || window.A3melyAndroid?.executeLocalAction);

    // Logical Download/Update button visibility:
    // - Not installed/paired -> show Download
    // - Installed & update available -> show Update + one-time alert
    // - Installed & up-to-date -> hide Download completely
    if (pcDl) {
      if (!pcPairedFinal) {
        pcDl.style.display = '';
        pcDl.className = 'small-btn';
        pcDl.textContent = 'تحميل للويندوز';
      } else if (d.pc_update_available) {
        pcDl.style.display = '';
        pcDl.className = 'primary-btn';
        pcDl.textContent = `تحديث للويندوز (v${d.latest_pc_version})`;
        const k = `a3mely_pc_upd_seen_${d.latest_pc_version}`;
        if (!localStorage.getItem(k)) {
          localStorage.setItem(k, '1');
          showToast(`يتوفر تحديث جديد لتطبيق الكمبيوتر — يمكنك التحديث من الإعدادات`);
        }
      } else {
        pcDl.style.display = 'none';
      }
    }
    if (phDl) {
      if (!phonePairedFinal) {
        phDl.style.display = '';
        phDl.className = 'small-btn';
        phDl.textContent = 'تحميل للأندرويد';
      } else if (d.phone_update_available) {
        phDl.style.display = '';
        phDl.className = 'primary-btn';
        phDl.textContent = `تحديث للأندرويد (v${d.latest_phone_version}.0)`;
        const k = `a3mely_ph_upd_seen_${d.latest_phone_version}`;
        if (!localStorage.getItem(k)) {
          localStorage.setItem(k, '1');
          showToast(`يتوفر تحديث جديد لتطبيق الموبايل (v${d.latest_phone_version}.0) — اضغط تحديث من الإعدادات`);
        }
      } else {
        phDl.style.display = 'none';
      }
    }

    setBadge('dev-phone-badge', d.phone_paired, phoneOnlineFinal, phoneNameFinal);
    window.dispatchEvent(new CustomEvent('a3mely:devices-status', {
      detail: {
        pcOnline: pcOnlineFinal,
        phoneOnline: phoneOnlineFinal,
        pcName: pcNameFinal,
        phoneName: phoneNameFinal,
        pcPaired: pcPairedFinal,
        phonePaired: phonePairedFinal,
      },
    }));
  } catch (_) {}
}

async function generatePairCode(device, boxId) {
  const base = getApiBase();
  const box = document.getElementById(boxId);
  if (box) {
    box.style.display = 'flex';
    box.textContent = 'جاري إنشاء كود الربط...';
  }
  try {
    const resp = await fetch(`${base}/api/web/devices/pair`, {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ device, force_new: false }),
    });
    const data = await resp.json();
    if (!resp.ok || !data?.code) {
      if (box) box.textContent = 'تعذر إنشاء الكود، جرب مرة أخرى.';
      return;
    }
    const code = String(data.code);
    if (box) {
      box.innerHTML = '';
      const label = document.createElement('span');
      label.textContent = 'كود الربط (صالح 10 دقائق): ';
      const strong = document.createElement('strong');
      strong.dir = 'ltr';
      strong.style.letterSpacing = '2px';
      strong.textContent = code;
      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'small-btn';
      copyBtn.textContent = 'نسخ';
      copyBtn.onclick = async () => {
        try {
          await navigator.clipboard?.writeText(code);
          showToast(`تم نسخ الكود: ${code}`);
        } catch (_) {}
      };
      box.append(label, strong, copyBtn);
    }
  } catch (_) {
    if (box) box.textContent = 'تعذر الاتصال بالسيرفر.';
  }
}

export async function runLocalPcAction(action, params = {}) {
  const api = window.pywebview?.api;
  if (!api?.execute_local_command) {
    return { ok: false, local: false, message: 'Desktop bridge unavailable', data: {}, ms: 0 };
  }
  try {
    const res = await api.execute_local_command(String(action || ''), params || {});
    return { local: true, ...(res || { ok: false, message: '', data: {}, ms: 0 }) };
  } catch (err) {
    return { ok: false, local: true, message: String(err || ''), data: {}, ms: 0 };
  }
}

function initDesktopNativeFeel() {
  if (!window.pywebview?.api) return;
  document.documentElement.classList.add('is-desktop-app');
  if (!window.__a3melyCtxGuard) {
    window.__a3melyCtxGuard = true;
    document.addEventListener('contextmenu', (e) => {
      const tag = (e.target?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || window.getSelection?.()?.toString()) return;
      e.preventDefault();
    });
  }
  const pcDl = document.getElementById('dev-pc-download');
  const pcPair = document.getElementById('dev-pc-pair-btn');
  if (pcDl) pcDl.style.display = 'none';
  if (pcPair) pcPair.style.display = 'none';
  initDesktopSettingsCard();
}

async function initDesktopSettingsCard() {
  const api = window.pywebview?.api;
  const card = document.getElementById('desktop-app-settings-card');
  if (!api?.get_desktop_settings || !card) return;
  try {
    const st = await api.get_desktop_settings();
    if (!st?.trusted) return;
    card.style.display = '';
    const verEl = document.getElementById('desktop-app-version-label');
    if (verEl && st.version) verEl.textContent = `الإصدار v${st.version} • اختصار الفتح: Ctrl+Shift+A • تحليل الشاشة: Alt+Space`;
    const wsEl = document.getElementById('desktop-workspace-path');
    if (wsEl && st.workspace_dir) wsEl.textContent = st.workspace_dir;

    const stToggle = document.getElementById('desktop-startup-toggle');
    const prToggle = document.getElementById('desktop-privacy-toggle');
    const cbToggle = document.getElementById('desktop-clipboard-toggle');
    if (stToggle) stToggle.checked = !!st.startup_enabled;
    if (prToggle) prToggle.checked = !!st.privacy_mode;
    if (cbToggle) cbToggle.checked = !!st.clipboard_watch;

    if (card.dataset.bound !== '1') {
      card.dataset.bound = '1';
      stToggle?.addEventListener('change', async () => {
        const res = await api.set_startup_enabled?.(stToggle.checked);
        if (res?.message) showToast(res.message);
      });
      prToggle?.addEventListener('change', async () => {
        await api.set_privacy_mode?.(prToggle.checked);
        showToast(prToggle.checked ? 'تم تفعيل وضع الخصوصية 🔒' : 'تم إيقاف وضع الخصوصية');
      });
      cbToggle?.addEventListener('change', async () => {
        await api.set_clipboard_watch?.(cbToggle.checked);
        showToast(cbToggle.checked ? 'تم تفعيل مراقب الحافظة الذكي' : 'تم إيقاف مراقب الحافظة');
      });
      document.getElementById('desktop-workspace-btn')?.addEventListener('click', () => {
        api.pick_workspace_folder?.();
      });
      document.getElementById('desktop-update-btn')?.addEventListener('click', async () => {
        showToast('جاري التحقق من التحديثات...');
        const res = await api.check_update?.(true);
        if (res?.message) showToast(res.message);
      });
    }
  } catch (_) {}
}

const _androidPending = new Map();
let _androidSeq = 0;

if (typeof window !== 'undefined') {
  window.__a3melyAndroidResult = (reqId, payload) => {
    const entry = _androidPending.get(reqId);
    if (!entry) return;
    _androidPending.delete(reqId);
    clearTimeout(entry.timer);
    entry.resolve(payload || { ok: false, message: 'No response' });
  };
}

export function hasAndroidAppBridge() {
  return !!(window.A3melyAndroid && typeof window.A3melyAndroid.executeLocalAction === 'function');
}

export function runLocalAndroidAction(action, params = {}) {
  if (!hasAndroidAppBridge()) return Promise.resolve(null);
  return new Promise((resolve) => {
    const reqId = `andr_${Date.now()}_${++_androidSeq}`;
    const timer = setTimeout(() => {
      _androidPending.delete(reqId);
      resolve({ ok: false, message: 'انتهى وقت التنفيذ المحلي على الهاتف.' });
    }, 6000);
    _androidPending.set(reqId, { resolve, timer });
    try {
      window.A3melyAndroid.executeLocalAction(reqId, String(action || ''), JSON.stringify(params || {}));
    } catch (_) {
      clearTimeout(timer);
      _androidPending.delete(reqId);
      resolve(null);
    }
  });
}

if (typeof window !== 'undefined') {
  window.runLocalAndroidAction = runLocalAndroidAction;
  window.__a3melyAndroidPairResult = (res) => {
    if (res?.message) showToast(res.message);
    if (res?.ok) {
      refreshWebDevicesStatus();
      initAndroidNativeFeel();
    }
  };
}

let _androidAutoPairBusy = false;

export async function triggerAndroidAutoPair(silent = false) {
  if (!hasAndroidAppBridge() || typeof window.A3melyAndroid.autoPairWithCode !== 'function') return;
  if (_androidAutoPairBusy) return;
  _androidAutoPairBusy = true;
  try {
    const res = await fetch(`${getApiBase()}/api/web/devices/pair`, {
      method: 'POST',
      headers: { ...authHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ device: 'phone', force_new: true }),
    });
    const data = await res.json();
    if (data?.ok && data?.code) {
      window.A3melyAndroid.autoPairWithCode(String(data.code));
    } else if (!silent) {
      showToast(data?.message || 'سجّل الدخول أولاً لتفعيل الربط التلقائي.');
    }
  } catch (_) {
    if (!silent) showToast('تعذر الاتصال بالسيرفر حالياً.');
  } finally {
    _androidAutoPairBusy = false;
  }
}

export function initAndroidNativeFeel() {
  const card = document.getElementById('android-app-settings-card');
  if (!card) return;
  if (!hasAndroidAppBridge()) {
    card.style.display = 'none';
    return;
  }
  card.style.display = 'block';
  try {
    const info = JSON.parse(window.A3melyAndroid.getDeviceInfo?.() || '{}');
    const verEl = document.getElementById('android-app-version-label');
    if (verEl && info.ver) verEl.textContent = `تطبيق A3MELY للأندرويد v${info.ver}.0`;
    const ovToggle = document.getElementById('android-overlay-toggle');
    if (ovToggle) ovToggle.checked = !!info.overlay_enabled;
    const accSt = document.getElementById('android-accessibility-status');
    const accBtn = document.getElementById('android-accessibility-btn');
    if (accSt) {
      accSt.textContent = info.accessibility_enabled
        ? '🟢 مفعّل — A3MELY يقدر يقرأ ويتحكم في أي تطبيق على هاتفك'
        : 'فعّل هذه الصلاحية مرة واحدة ليتمكن A3MELY من الضغط والكتابة داخل أي تطبيق';
    }
    if (accBtn) accBtn.textContent = info.accessibility_enabled ? 'مفعّل ✓' : 'تفعيل';
    const bgEl = document.getElementById('android-bg-status');
    if (bgEl) {
      bgEl.textContent = info.paired
        ? (info.battery_unrestricted
            ? '🟢 متصل في الخلفية تلقائياً (يعمل حتى والشاشة مقفولة)'
            : '🟡 متصل — افتح الصلاحيات واستثنِ التطبيق من توفير البطارية للعمل والشاشة مقفولة')
        : 'جاري المزامنة التلقائية مع حسابك...';
    }
    const pairBtn = document.getElementById('android-autopair-btn');
    if (pairBtn) pairBtn.textContent = info.paired ? 'مزامنة الآن' : 'ربط تلقائي الآن';
    if (!info.paired && getSessionToken()) {
      triggerAndroidAutoPair(true);
    }

    if (card.dataset.bound !== '1') {
      card.dataset.bound = '1';
      accBtn?.addEventListener('click', () => {
        window.A3melyAndroid.openAccessibilitySettings?.();
        setTimeout(initAndroidNativeFeel, 2000);
      });
      ovToggle?.addEventListener('change', () => {
        window.A3melyAndroid.toggleFloatingOverlay?.(!!ovToggle.checked);
        setTimeout(initAndroidNativeFeel, 800);
      });
      pairBtn?.addEventListener('click', () => triggerAndroidAutoPair(false));
      document.getElementById('android-permissions-btn')?.addEventListener('click', () => {
        window.A3melyAndroid.openCompanionSettings?.();
      });
    }
  } catch (_) {}
}

let _activeSettingsTab = 'general';

export function applySettingsTab(tabName) {
  _activeSettingsTab = tabName || 'general';
  document.querySelectorAll('#settings-tabs [data-settings-tab]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.settingsTab === _activeSettingsTab);
  });
  document.querySelectorAll('[data-settings-panel]').forEach((panel) => {
    const target = panel.dataset.settingsPanel;
    if (panel.id === 'desktop-app-settings-card') {
      panel.style.display = target === _activeSettingsTab && Boolean(window.pywebview?.api?.get_desktop_settings) ? 'block' : 'none';
      return;
    }
    if (panel.id === 'android-app-settings-card') {
      panel.style.display = target === _activeSettingsTab && hasAndroidAppBridge() ? 'block' : 'none';
      return;
    }
    if (panel.id === 'admin-telemetry-card') {
      const isAdminTabVisible = document.querySelector('#settings-tabs [data-settings-tab="admin"]')?.style.display !== 'none';
      panel.style.display = target === _activeSettingsTab && isAdminTabVisible ? 'block' : 'none';
      return;
    }
    panel.style.display = target === _activeSettingsTab ? '' : 'none';
  });
}

export function initWebDevicesSettings() {
  const tabsEl = document.getElementById('settings-tabs');
  if (tabsEl && tabsEl.dataset.bound !== '1') {
    tabsEl.dataset.bound = '1';
    tabsEl.querySelectorAll('[data-settings-tab]').forEach((btn) => {
      btn.addEventListener('click', () => applySettingsTab(btn.dataset.settingsTab));
    });
  }
  applySettingsTab(_activeSettingsTab);
  refreshWebDevicesStatus();
  initDesktopNativeFeel();
  initAndroidNativeFeel();
  syncDesktopAppAutoPair();
  window.addEventListener('pywebviewready', () => {
    initDesktopNativeFeel();
    refreshWebDevicesStatus();
    syncDesktopAppAutoPair();
    applySettingsTab(_activeSettingsTab);
  });
  window.addEventListener('a3melyandroidready', () => {
    initAndroidNativeFeel();
    refreshWebDevicesStatus();
    applySettingsTab(_activeSettingsTab);
  });
  setTimeout(() => {
    initDesktopNativeFeel();
    initAndroidNativeFeel();
    refreshWebDevicesStatus();
    syncDesktopAppAutoPair();
    applySettingsTab(_activeSettingsTab);
  }, 2500);
}
