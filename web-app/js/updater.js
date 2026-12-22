// Automatic zero-manual-refresh deploy detector for Vercel Web App
import { showToast } from './ui.js';

let initialSignature = '';
let checking = false;

function isUserBusy() {
  if (document.querySelector('.edit-box')) return true;
  if (document.getElementById('composer-card')?.classList.contains('is-recording')) return true;
  if (document.getElementById('camera-drawer')?.classList.contains('open')) return true;
  if (document.getElementById('send-btn')?.disabled) return true;
  const inputVal = (document.getElementById('chat-input')?.value || '').trim();
  return Boolean(inputVal);
}

async function fetchPageSignature() {
  const resp = await fetch(`/index.html?t=${Date.now()}`, { cache: 'no-store' });
  if (!resp.ok) return '';
  const etag = resp.headers.get('etag') || resp.headers.get('last-modified') || '';
  if (etag) return etag;
  const text = await resp.text();
  return `${text.length}:${text.slice(0, 120)}`;
}

async function checkForNewDeploy() {
  if (checking || document.visibilityState !== 'visible') return;
  checking = true;
  try {
    const sig = await fetchPageSignature();
    if (!sig) return;
    if (!initialSignature) {
      initialSignature = sig;
      return;
    }
    if (sig !== initialSignature && !isUserBusy()) {
      showToast('تم تحديث الموقع — جاري تحميل النسخة الجديدة...');
      setTimeout(() => window.location.reload(), 900);
    }
  } catch (_) {
    // Ignore transient network errors
  } finally {
    checking = false;
  }
}

export function startAutoUpdateWatcher() {
  checkForNewDeploy();
  setInterval(checkForNewDeploy, 30000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') checkForNewDeploy();
  });
  window.addEventListener('focus', checkForNewDeploy);
}
