// Network Disconnect Auto-Resume & Low-Bandwidth Coordinator for A3MELY Web/Mobile/Desktop
import { showToast } from './ui.js';

const _pendingRetries = [];
let _initialized = false;

export function isLikelyNetworkError(err) {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return true;
  const msg = String(err?.message || err || '').toLowerCase();
  return (
    err?.name === 'TypeError' ||
    msg.includes('failed to fetch') ||
    msg.includes('network') ||
    msg.includes('load failed') ||
    msg.includes('stream ended') ||
    msg.includes('offline')
  );
}

export function initNetworkResilience() {
  if (_initialized || typeof window === 'undefined') return;
  _initialized = true;

  window.addEventListener('offline', () => {
    showToast('انقطع الإنترنت — سأكمل تلقائياً فور عودته');
  });

  window.addEventListener('online', () => {
    if (_pendingRetries.length > 0) {
      showToast('عاد الإنترنت — جاري استكمال الطلب تلقائياً...');
      const batch = _pendingRetries.splice(0, _pendingRetries.length);
      batch.forEach((fn) => {
        try {
          fn();
        } catch (_) {}
      });
    } else {
      showToast('عاد الاتصال بالإنترنت ✅');
    }
  });
}

/**
 * Queue a failed chat/command retry to execute automatically the instant internet returns.
 * If already back online after a brief blip, retries automatically after a short backoff.
 */
export function queueAutoResumeOnOnline(retryFn, bubbleEl = null) {
  initNetworkResilience();
  if (typeof retryFn !== 'function') return;

  if (bubbleEl) {
    bubbleEl.classList.remove('is-thinking');
    bubbleEl.textContent = 'انقطع الإنترنت — في انتظار عودة الاتصال لاستكمال الرد تلقائياً...';
  }

  let ran = false;
  const wrapped = () => {
    if (ran) return;
    ran = true;
    try {
      retryFn();
    } catch (_) {}
  };

  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    _pendingRetries.push(wrapped);
  } else {
    // Brief blip while navigator.onLine is still true: retry once after 2.2s
    _pendingRetries.push(wrapped);
    setTimeout(() => {
      const idx = _pendingRetries.indexOf(wrapped);
      if (idx >= 0 && (typeof navigator === 'undefined' || navigator.onLine !== false)) {
        _pendingRetries.splice(idx, 1);
        wrapped();
      }
    }, 2200);
  }
}
