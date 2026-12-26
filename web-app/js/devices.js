// Telegram-free PC & Android Companion pairing UI inside Web App Settings.
import { getApiBase, getSessionToken, getUserId } from './config.js';
import { showToast } from './ui.js';

let _desktopAutoPairRunning = false;

export async function syncDesktopAppAutoPair() {
  const api = window.pywebview?.api;
  const token = getSessionToken();
  const uid = Number(getUserId() || 0);
  if (!api || !token || !uid || _desktopAutoPairRunning) return;
  _desktopAutoPairRunning = true;
  try {
    const pairedUid = Number((await api.get_paired_user_id?.()) || 0);
    if (pairedUid === uid) return;
    const resp = await fetch(`${getApiBase()}/api/web/devices/pair`, {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ device: 'pc', force_new: false }),
    });
    const data = await resp.json();
    if (resp.ok && data?.code) {
      const res = await api.auto_pair_with_code(String(data.code));
      if (res?.ok) {
        refreshWebDevicesStatus();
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

export async function refreshWebDevicesStatus() {
  const base = getApiBase();
  const pcDl = document.getElementById('dev-pc-download');
  const phDl = document.getElementById('dev-phone-download');
  if (pcDl) pcDl.href = '/download/a3mely-pc-agent.exe';
  if (phDl) phDl.href = '/download/a3mely-companion.apk';

  if (!getSessionToken()) return;
  try {
    const resp = await fetch(`${base}/api/web/devices/status`, { headers: authHeaders() });
    if (!resp.ok) return;
    const data = await resp.json();
    const d = data?.devices || {};
    setBadge('dev-pc-badge', d.pc_paired, d.pc_online, d.pc_name || 'الكمبيوتر');
    setBadge('dev-phone-badge', d.phone_paired, d.phone_online, d.phone_name || 'الموبايل');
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
}

export function initWebDevicesSettings() {
  const pcBtn = document.getElementById('dev-pc-pair-btn');
  const phBtn = document.getElementById('dev-phone-pair-btn');
  if (pcBtn && pcBtn.dataset.bound !== '1') {
    pcBtn.dataset.bound = '1';
    pcBtn.addEventListener('click', () => generatePairCode('pc', 'dev-pc-code-box'));
  }
  if (phBtn && phBtn.dataset.bound !== '1') {
    phBtn.dataset.bound = '1';
    phBtn.addEventListener('click', () => generatePairCode('phone', 'dev-phone-code-box'));
  }
  refreshWebDevicesStatus();
  initDesktopNativeFeel();
  syncDesktopAppAutoPair();
  window.addEventListener('pywebviewready', () => {
    initDesktopNativeFeel();
    syncDesktopAppAutoPair();
  });
  setTimeout(() => {
    initDesktopNativeFeel();
    syncDesktopAppAutoPair();
  }, 2500);
}
