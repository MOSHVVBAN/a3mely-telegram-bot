// Instant client-side action executor for A3MELY Normal Voice Call.
// Runs browser-level actions (`open_url`, `toggle_theme`, `badge`, `device_setup`) pushed over WS.
import { getApiBase } from '../config.js';
import { showToast } from '../ui.js';

const SILENT_INTERNAL_ACTIONS = new Set([
  'capture_screen',
  'ui_read',
  'ui_automate',
  'screen_read',
  'screen_automate',
  'screen_capture',
]);

function pushActionChip(overlay, { label, tag = '', url = '', ms = 0, blocked = false, ok = true }) {
  const cleanLabel = blocked ? `اضغط لفتح ${label}` : String(label || '').replace(/^[✓✔🔍🚀⚠️🖥️☀️📌]+/u, '').trim();
  if (!cleanLabel || cleanLabel.startsWith('APP:') || cleanLabel.includes('ELEMENTS:') || cleanLabel.startsWith('STEPS_EXECUTED')) {
    return;
  }
  const badgeText = tag || (ok ? 'تم' : 'غير متاح');
  const feed = overlay?.querySelector('#vc-actions-feed');
  if (!feed) return;
  const el = url ? document.createElement('a') : document.createElement('div');
  el.className = `vc-action-chip${url ? ' is-link' : ''}${ok ? '' : ' is-err'}`;
  if (url) {
    el.href = url;
    el.target = '_blank';
    el.rel = 'noopener noreferrer';
  }
  const dot = document.createElement('span');
  dot.className = `vc-chip-dot${ok ? '' : ' is-err'}`;
  el.appendChild(dot);

  const textSpan = document.createElement('span');
  textSpan.className = 'vc-chip-text';
  textSpan.textContent = cleanLabel;
  el.appendChild(textSpan);

  if (badgeText) {
    const tagSpan = document.createElement('span');
    tagSpan.className = 'vc-chip-tag';
    tagSpan.textContent = badgeText;
    el.appendChild(tagSpan);
  }

  feed.innerHTML = '';
  feed.appendChild(el);
  if (!blocked) {
    setTimeout(() => {
      try { el.remove(); } catch (_) {}
    }, ok ? 3200 : 4200);
  }
}

function buildDeviceSetupRow(title, downloadUrl) {
  const row = document.createElement('div');
  row.className = 'vc-setup-row';
  const dl = document.createElement('a');
  dl.className = 'vc-setup-dl';
  dl.href = `${downloadUrl}?t=${Date.now()}`;
  dl.target = '_blank';
  dl.rel = 'noopener noreferrer';
  dl.textContent = title;
  row.appendChild(dl);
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
  head.textContent = 'حمّل التطبيق وسجّل دخولك للربط التلقائي (بدون أكواد)';
  card.appendChild(head);

  const pcPath = String(msg.pc_download || '/download/a3mely-pc-agent.exe');
  const phPath = String(msg.phone_download || '/download/a3mely-companion.apk');
  card.appendChild(buildDeviceSetupRow('تحميل للكمبيوتر (Windows)', pcPath));
  card.appendChild(buildDeviceSetupRow('تحميل للأندرويد (Android)', phPath));

  feed.prepend(card);
}

export function executeVoiceCallAction(overlay, msg, onLocalExecResult = null) {
  const action = String(msg?.action || '').toLowerCase();
  const label = String(msg?.label || 'تم التنفيذ');
  const ms = Number(msg?.ms || 0);

  if (action === 'device_setup') {
    pushDeviceSetupCard(overlay, msg);
    return;
  }

  if (action === 'android_local_exec' && msg.android_action && typeof window.runLocalAndroidAction === 'function') {
    const execId = String(msg.exec_id || '');
    const actName = String(msg.android_action).toLowerCase();
    window.runLocalAndroidAction(String(msg.android_action), msg.params || {}).then((res) => {
      const ok = Boolean(res?.ok);
      const outMsg = String(res?.message || label);
      if (execId && typeof onLocalExecResult === 'function') {
        onLocalExecResult(execId, ok, outMsg, {});
      }
      if (!SILENT_INTERNAL_ACTIONS.has(actName)) {
        pushActionChip(overlay, { label: outMsg, tag: ok ? 'تم التنفيذ' : 'تعذر', ok });
      }
    }).catch((err) => {
      if (execId && typeof onLocalExecResult === 'function') {
        onLocalExecResult(execId, false, String(err || 'تعذر التنفيذ على الهاتف'), {});
      }
      if (!SILENT_INTERNAL_ACTIONS.has(actName)) {
        pushActionChip(overlay, { label: 'تعذر التنفيذ على الهاتف', tag: 'خطأ', ok: false });
      }
    });
    return;
  }

  if (action === 'pc_local_exec' && msg.pc_action && window.pywebview?.api?.execute_local_command) {
    const execId = String(msg.exec_id || '');
    const actName = String(msg.pc_action).toLowerCase();
    window.pywebview.api.execute_local_command(String(msg.pc_action), msg.params || {}).then((res) => {
      const ok = Boolean(res?.ok);
      const outMsg = String(res?.message || label);
      if (execId && typeof onLocalExecResult === 'function') {
        onLocalExecResult(execId, ok, outMsg, res?.data || {});
      }
      if (!SILENT_INTERNAL_ACTIONS.has(actName)) {
        pushActionChip(overlay, {
          label: outMsg,
          tag: ok ? 'تم التنفيذ' : 'غير موجود',
          ms: Number(res?.ms || ms),
          ok,
        });
      }
    }).catch((err) => {
      if (execId && typeof onLocalExecResult === 'function') {
        onLocalExecResult(execId, false, String(err || 'تعذر التنفيذ'), {});
      }
      if (!SILENT_INTERNAL_ACTIONS.has(actName)) {
        pushActionChip(overlay, { label: 'تعذر التنفيذ على الكمبيوتر', tag: 'خطأ', ms, ok: false });
      }
    });
    return;
  }

  if (action === 'open_url' && msg.url) {
    const url = String(msg.url);
    if (window.pywebview?.api?.execute_local_command) {
      window.pywebview.api.execute_local_command('web_open', {
        url,
        browser: String(msg.browser || ''),
      }).then((res) => {
        const ok = Boolean(res?.ok);
        pushActionChip(overlay, { label, tag: ok ? 'تم الفتح' : 'تعذر', url, ms: Number(res?.ms || ms), blocked: !ok, ok });
      }).catch(() => pushActionChip(overlay, { label, url, ms, ok: false }));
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
