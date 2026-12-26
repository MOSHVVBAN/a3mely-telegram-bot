// Instant client-side action executor for A3MELY Normal Voice Call.
// Runs browser-level actions (`open_url`, `toggle_theme`, `badge`, `device_setup`) pushed over WS.
import { getApiBase } from '../config.js';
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
  feed.prepend(el);
  while (feed.children.length > 3) feed.lastElementChild?.remove();
  if (!blocked) {
    setTimeout(() => {
      try { el.remove(); } catch (_) {}
    }, 3500);
  }
}

function buildDeviceSetupRow(title, downloadUrl, code) {
  const row = document.createElement('div');
  row.className = 'vc-setup-row';
  const dl = document.createElement('a');
  dl.className = 'vc-setup-dl';
  dl.href = downloadUrl;
  dl.target = '_blank';
  dl.rel = 'noopener noreferrer';
  dl.textContent = title;
  row.appendChild(dl);

  if (code) {
    const codeBtn = document.createElement('button');
    codeBtn.type = 'button';
    codeBtn.className = 'vc-setup-code';
    codeBtn.title = 'اضغط لنسخ كود الربط';
    codeBtn.innerHTML = `<span>الكود:</span> <strong dir="ltr">${code}</strong>`;
    codeBtn.onclick = async () => {
      try {
        await navigator.clipboard?.writeText(code);
        showToast(`تم نسخ كود الربط: ${code}`);
      } catch (_) {}
    };
    row.appendChild(codeBtn);
  }
  return row;
}

function pushDeviceSetupCard(overlay, msg) {
  const feed = overlay?.querySelector('#vc-actions-feed');
  if (!feed) return;
  feed.querySelector('.vc-setup-card')?.remove();

  const card = document.createElement('div');
  card.className = 'vc-setup-card';

  const head = document.createElement('div');
  head.className = 'vc-setup-title';
  head.textContent = 'ربط جهازك لفتح التطبيقات مباشرة (بدون تيليجرام)';
  card.appendChild(head);

  const pcPath = String(msg.pc_download || '/download/a3mely-pc-agent.exe');
  const phPath = String(msg.phone_download || '/download/a3mely-companion.apk');
  card.appendChild(buildDeviceSetupRow('تحميل للكمبيوتر (.exe)', pcPath, String(msg.pc_code || '')));
  card.appendChild(buildDeviceSetupRow('تحميل للأندرويد (.apk)', phPath, String(msg.phone_code || '')));

  feed.prepend(card);
}

export function executeVoiceCallAction(overlay, msg) {
  const action = String(msg?.action || '').toLowerCase();
  const label = String(msg?.label || 'تم التنفيذ');
  const ms = Number(msg?.ms || 0);

  if (action === 'device_setup') {
    pushDeviceSetupCard(overlay, msg);
    return;
  }

  if (action === 'pc_local_exec' && msg.pc_action && window.pywebview?.api?.execute_local_command) {
    window.pywebview.api.execute_local_command(String(msg.pc_action), msg.params || {}).then((res) => {
      pushActionChip(overlay, { label: res?.message || label, ms: Number(res?.ms || ms) });
    }).catch(() => pushActionChip(overlay, { label, ms }));
    return;
  }

  if (action === 'open_url' && msg.url) {
    const url = String(msg.url);
    if (window.pywebview?.api?.execute_local_command) {
      window.pywebview.api.execute_local_command('web_open', {
        url,
        browser: String(msg.browser || ''),
      }).then((res) => {
        pushActionChip(overlay, { label, url, ms: Number(res?.ms || ms), blocked: !res?.ok });
      }).catch(() => pushActionChip(overlay, { label, url, ms }));
      return;
    }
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
