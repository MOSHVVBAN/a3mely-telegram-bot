// Instant client-side action executor for A3MELY Normal Voice Call.
// Runs browser-level actions (`open_url`, `toggle_theme`, `badge`) pushed over WS in <5ms.
import { showToast } from '../ui.js';

function pushActionChip(overlay, { label, url = '', ms = 0, blocked = false }) {
  const feed = overlay?.querySelector('#vc-actions-feed');
  if (!feed) return;
  const el = url ? document.createElement('a') : document.createElement('span');
  el.className = `vc-action-chip${url ? ' is-link' : ''}`;
  if (url) {
    el.href = url;
    el.target = '_blank';
    el.rel = 'noopener noreferrer';
  }
  const textSpan = document.createElement('span');
  textSpan.textContent = blocked ? `اضغط لفتح ${label}` : `✓ ${label}`;
  el.appendChild(textSpan);
  if (ms > 0) {
    const msSpan = document.createElement('span');
    msSpan.className = 'vc-action-ms';
    msSpan.textContent = `${ms}ms`;
    el.appendChild(msSpan);
  }
  feed.prepend(el);
  while (feed.children.length > 8) feed.lastElementChild?.remove();
}

export function executeVoiceCallAction(overlay, msg) {
  const action = String(msg?.action || '').toLowerCase();
  const label = String(msg?.label || 'تم التنفيذ');
  const ms = Number(msg?.ms || 0);

  if (action === 'open_url' && msg.url) {
    const url = String(msg.url);
    let win = null;
    try {
      win = window.open(url, '_blank', 'noopener,noreferrer');
    } catch (_) {
      win = null;
    }
    const blocked = !win;
    pushActionChip(overlay, { label, url, ms, blocked });
    if (blocked) {
      showToast(`المتصفح منع النافذة المنبثقة — اضغط على "${label}" لفتحه`);
    }
    return;
  }

  if (action === 'toggle_theme') {
    document.getElementById('theme-toggle-btn')?.click();
    pushActionChip(overlay, { label, ms });
    return;
  }

  if (action === 'badge') {
    pushActionChip(overlay, { label, url: msg.url ? String(msg.url) : '', ms });
    return;
  }

  if (label) {
    pushActionChip(overlay, { label, ms });
  }
}
