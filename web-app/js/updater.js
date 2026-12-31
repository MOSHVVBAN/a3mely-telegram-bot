// Automatic zero-manual-refresh deploy detector + Mobile/WebView Pull-to-Refresh
import { showToast } from './ui.js';

let initialSignature = '';
let checking = false;
let failStreak = 0;
let nextAllowedCheckAt = 0;

function isUserBusy() {
  if (document.getElementById('vc-overlay')) return true;
  if (document.getElementById('study-room-overlay')) return true;
  if (document.querySelector('.edit-box')) return true;
  if (document.getElementById('composer-card')?.classList.contains('is-recording')) return true;
  if (document.getElementById('camera-drawer')?.classList.contains('open')) return true;
  const sendBtn = document.getElementById('send-btn');
  if (sendBtn?.disabled || sendBtn?.classList.contains('is-streaming')) return true;
  const queueTray = document.getElementById('chat-queue-tray');
  if (queueTray && !queueTray.hidden) return true;
  const inputVal = (document.getElementById('chat-input')?.value || '').trim();
  return Boolean(inputVal);
}

function initBeforeUnloadGuard() {
  if (window.__a3melyUnloadBound) return;
  window.__a3melyUnloadBound = true;
  window.addEventListener('beforeunload', (e) => {
    const hasCriticalWork =
      Boolean(document.getElementById('vc-overlay')) ||
      Boolean(document.getElementById('study-room-overlay')) ||
      Boolean(document.getElementById('send-btn')?.classList.contains('is-streaming')) ||
      Boolean(document.getElementById('chat-queue-tray') && !document.getElementById('chat-queue-tray').hidden);
    if (!hasCriticalWork) return;
    e.preventDefault();
    e.returnValue = '';
  });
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

async function checkForNewDeploy({ force = false } = {}) {
  if (checking || document.hidden || (typeof navigator !== 'undefined' && !navigator.onLine)) return;
  if (!force && Date.now() < nextAllowedCheckAt) return;
  checking = true;
  try {
    const sig = await fetchPageSignature();
    if (!sig || sig === '|') {
      failStreak = Math.min(failStreak + 1, 5);
      nextAllowedCheckAt = Date.now() + Math.min(600_000, 30_000 * Math.pow(2, failStreak));
      return;
    }
    failStreak = 0;
    nextAllowedCheckAt = 0;
    if (!initialSignature) {
      initialSignature = sig;
      return;
    }
    if (sig !== initialSignature && !isUserBusy()) {
      showToast('تم تحديث التطبيق — جاري تحميل النسخة الجديدة...');
      setTimeout(() => performCleanReload(), 700);
    }
  } catch (_) {
    failStreak = Math.min(failStreak + 1, 5);
    nextAllowedCheckAt = Date.now() + Math.min(600_000, 30_000 * Math.pow(2, failStreak));
  } finally {
    checking = false;
  }
}

function initPullToRefresh() {
  if (window.__a3melyPtrBound) return;
  window.__a3melyPtrBound = true;

  let startX = 0;
  let startY = 0;
  let pulling = false;
  let triggered = false;

  const badge = document.createElement('div');
  badge.id = 'a3mely-ptr-badge';
  badge.style.cssText = [
    'position:fixed', 'top:10px', 'left:50%', 'transform:translate(-50%,-60px)',
    'z-index:9999', 'padding:6px 14px', 'border-radius:999px',
    'background:rgba(15,23,42,0.92)', 'color:#fff', 'font-size:12px', 'font-weight:700',
    'box-shadow:0 6px 20px rgba(0,0,0,0.22)', 'pointer-events:none',
    'transition:transform 0.16s ease,opacity 0.16s ease', 'opacity:0',
  ].join(';');
  badge.textContent = '↓ اسحب للأسفل للتحديث';
  document.body.appendChild(badge);

  const isTargetAtTop = (target) => {
    let el = target && target.nodeType === 1 ? target : null;
    while (el && el !== document.body) {
      if (el.scrollHeight > el.clientHeight + 2 && el.scrollTop > 2) return false;
      el = el.parentElement;
    }
    const winTop = (window.scrollY || document.documentElement.scrollTop || 0) <= 2;
    return winTop;
  };

  document.addEventListener('touchstart', (e) => {
    const t = e.touches[0];
    if (
      e.touches.length !== 1 ||
      isUserBusy() ||
      !t ||
      t.clientY > 220 ||
      e.target?.closest?.('.sidebar, .composer-card, .modal-card, .search-modal, .sr-recap-box, .dev-quick-popover') ||
      !isTargetAtTop(e.target)
    ) {
      pulling = false;
      return;
    }
    startX = t.clientX;
    startY = t.clientY;
    pulling = true;
    triggered = false;
  }, { passive: true });

  document.addEventListener('touchmove', (e) => {
    if (!pulling || e.touches.length !== 1) return;
    const t = e.touches[0];
    const dy = t.clientY - startY;
    const dx = Math.abs(t.clientX - startX);
    if (dy <= 0 || dx > dy * 0.45) {
      if (dx > 24 || dy < -10) pulling = false;
      badge.style.opacity = '0';
      badge.style.transform = 'translate(-50%,-60px)';
      triggered = false;
      return;
    }
    if (dy < 45) {
      badge.style.opacity = '0';
      badge.style.transform = 'translate(-50%,-60px)';
      triggered = false;
      return;
    }
    if (!isTargetAtTop(e.target)) {
      pulling = false;
      triggered = false;
      badge.style.opacity = '0';
      return;
    }
    const progress = Math.min(1, (dy - 45) / 110);
    badge.style.opacity = String(progress);
    badge.style.transform = `translate(-50%, ${Math.round(progress * 42 - 12)}px)`;
    triggered = dy >= 155;
    badge.textContent = triggered ? '↻ اترك للتحديث الآن' : '↓ اسحب أكتر للتحديث';
  }, { passive: true });

  document.addEventListener('touchend', () => {
    if (!pulling) return;
    pulling = false;
    if (triggered) {
      badge.textContent = '↻ جاري التحديث...';
      badge.style.opacity = '1';
      badge.style.transform = 'translate(-50%, 14px)';
      setTimeout(() => performCleanReload(), 220);
    } else {
      badge.style.opacity = '0';
      badge.style.transform = 'translate(-50%,-60px)';
    }
  }, { passive: true });
}

export function startAutoUpdateWatcher() {
  initBeforeUnloadGuard();
  initPullToRefresh();
  checkForNewDeploy();
  setInterval(() => checkForNewDeploy(), 300000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && navigator.onLine) checkForNewDeploy();
  });
  window.addEventListener('focus', () => {
    if (!document.hidden && navigator.onLine) checkForNewDeploy();
  });
  window.addEventListener('online', () => {
    failStreak = 0;
    nextAllowedCheckAt = 0;
    checkForNewDeploy({ force: true });
  });
}
