// Automatic zero-manual-refresh deploy detector + Mobile/WebView Pull-to-Refresh
import { showToast } from './ui.js';

let initialSignature = '';
let checking = false;

function isUserBusy() {
  if (document.getElementById('vc-overlay')) return true;
  if (document.getElementById('study-room-overlay')) return true;
  if (document.querySelector('.edit-box')) return true;
  if (document.getElementById('composer-card')?.classList.contains('is-recording')) return true;
  if (document.getElementById('camera-drawer')?.classList.contains('open')) return true;
  if (document.getElementById('send-btn')?.disabled) return true;
  const inputVal = (document.getElementById('chat-input')?.value || '').trim();
  return Boolean(inputVal);
}

async function fetchPageSignature() {
  const ts = Date.now();
  const [verResp, idxResp] = await Promise.all([
    fetch(`/version.json?t=${ts}`, { cache: 'no-store' }).catch(() => null),
    fetch(`/index.html?t=${ts}`, { method: 'HEAD', cache: 'no-store' }).catch(() => null),
  ]);
  let ver = '';
  if (verResp && verResp.ok) {
    const data = await verResp.json().catch(() => null);
    ver = String(data?.version || '');
  }
  const etag = idxResp?.headers?.get('etag') || idxResp?.headers?.get('last-modified') || idxResp?.headers?.get('content-length') || '';
  return `${ver}|${etag}`.trim();
}

async function performCleanReload() {
  try {
    if ('caches' in window) {
      const keys = await caches.keys();
      await Promise.all(keys.map((k) => caches.delete(k)));
    }
  } catch (_) {}
  window.location.reload();
}

async function checkForNewDeploy() {
  if (checking || document.visibilityState !== 'visible' || (typeof navigator !== 'undefined' && navigator.onLine === false)) return;
  checking = true;
  try {
    const sig = await fetchPageSignature();
    if (!sig || sig === '|') return;
    if (!initialSignature) {
      initialSignature = sig;
      return;
    }
    if (sig !== initialSignature && !isUserBusy()) {
      showToast('تم تحديث التطبيق — جاري تحميل النسخة الجديدة...');
      setTimeout(() => performCleanReload(), 700);
    }
  } catch (_) {
    // Ignore transient network errors
  } finally {
    checking = false;
  }
}

function initPullToRefresh() {
  if (window.__a3melyPtrBound) return;
  window.__a3melyPtrBound = true;

  let startY = 0;
  let pulling = false;
  let triggered = false;

  const badge = document.createElement('div');
  badge.id = 'a3mely-ptr-badge';
  badge.style.cssText = [
    'position:fixed', 'top:10px', 'left:50%', 'transform:translate(-50%,-60px)',
    'z-index:9999', 'padding:6px 14px', 'border-radius:999px',
    'background:rgba(24,24,27,0.92)', 'color:#fff', 'font-size:12px', 'font-weight:700',
    'box-shadow:0 6px 20px rgba(0,0,0,0.22)', 'pointer-events:none',
    'transition:transform 0.16s ease,opacity 0.16s ease', 'opacity:0',
  ].join(';');
  badge.textContent = '↓ اسحب للتحديث';
  document.body.appendChild(badge);

  const atTop = () => {
    const scroller = document.getElementById('chat-messages') || document.querySelector('.chat-messages');
    const innerTop = scroller ? scroller.scrollTop <= 2 : true;
    const winTop = (window.scrollY || document.documentElement.scrollTop || 0) <= 2;
    return innerTop && winTop;
  };

  document.addEventListener('touchstart', (e) => {
    if (e.touches.length !== 1 || isUserBusy() || !atTop()) {
      pulling = false;
      return;
    }
    startY = e.touches[0].clientY;
    pulling = true;
    triggered = false;
  }, { passive: true });

  document.addEventListener('touchmove', (e) => {
    if (!pulling || e.touches.length !== 1) return;
    const dy = e.touches[0].clientY - startY;
    if (dy <= 14) {
      badge.style.opacity = '0';
      badge.style.transform = 'translate(-50%,-60px)';
      return;
    }
    if (!atTop()) {
      pulling = false;
      badge.style.opacity = '0';
      return;
    }
    const clamped = Math.min(dy, 110);
    badge.style.opacity = String(Math.min(1, clamped / 65));
    badge.style.transform = `translate(-50%, ${Math.round(clamped * 0.45 - 12)}px)`;
    triggered = dy >= 78;
    badge.textContent = triggered ? '↻ اترك للتحديث الآن' : '↓ اسحب للتحديث';
  }, { passive: true });

  document.addEventListener('touchend', () => {
    if (!pulling) return;
    pulling = false;
    if (triggered) {
      badge.textContent = '↻ جاري التحديث...';
      badge.style.opacity = '1';
      badge.style.transform = 'translate(-50%, 10px)';
      setTimeout(() => performCleanReload(), 220);
    } else {
      badge.style.opacity = '0';
      badge.style.transform = 'translate(-50%,-60px)';
    }
  }, { passive: true });
}

export function startAutoUpdateWatcher() {
  initPullToRefresh();
  checkForNewDeploy();
  setInterval(checkForNewDeploy, 300000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') checkForNewDeploy();
  });
  window.addEventListener('focus', checkForNewDeploy);
}
