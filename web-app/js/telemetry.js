// Lightweight Client Telemetry, Global Error Catcher & Live Feature Flags
import { getApiBase, getSessionToken } from './config.js';

let featureFlags = {};
const eventQueue = [];
let flushTimer = null;

export function isFeatureEnabled(key) {
  if (!(key in featureFlags)) return true;
  return Boolean(featureFlags[key]);
}

function applyFeatureFlagsToDom() {
  document.querySelectorAll('[data-feature]').forEach((el) => {
    const key = el.dataset.feature;
    if (!key) return;
    el.style.display = isFeatureEnabled(key) ? '' : 'none';
  });
}

export function trackEvent(type, name, detail = '') {
  if (!name) return;
  eventQueue.push({
    type: String(type || 'click').slice(0, 24),
    name: String(name).slice(0, 80),
    detail: String(detail || '').slice(0, 300),
  });
  if (eventQueue.length >= 12) flushTelemetry();
}

export function flushTelemetry() {
  if (!eventQueue.length) return;
  const batch = eventQueue.splice(0, 30);
  const url = `${getApiBase()}/api/web/telemetry`;
  const headers = { 'Content-Type': 'application/json' };
  const tok = getSessionToken();
  if (tok) headers.Authorization = `Bearer ${tok}`;
  try {
    fetch(url, {
      method: 'POST',
      headers,
      body: JSON.stringify({ events: batch }),
      keepalive: true,
    }).catch(() => {});
  } catch (_) {}
}

export async function initTelemetryAndFlags() {
  try {
    const resp = await fetch(`${getApiBase()}/api/web/flags`);
    if (resp.ok) {
      const data = await resp.json();
      if (data?.ok && data.flags) {
        featureFlags = data.flags;
        applyFeatureFlagsToDom();
      }
    }
  } catch (_) {}

  document.addEventListener(
    'click',
    (e) => {
      const btn = e.target?.closest?.('button, [data-track]');
      if (!btn) return;
      const name = btn.dataset?.track || btn.id || btn.dataset?.nav || '';
      if (name) trackEvent('click', name);
    },
    { passive: true }
  );

  window.addEventListener('error', (e) => {
    trackEvent('error', e.message || 'js_error', `${e.filename || ''}:${e.lineno || 0}`);
  });
  window.addEventListener('unhandledrejection', (e) => {
    const msg = e.reason?.message || String(e.reason || 'unhandled_rejection');
    trackEvent('error', msg.slice(0, 80), '');
  });

  clearInterval(flushTimer);
  flushTimer = setInterval(flushTelemetry, 12000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flushTelemetry();
  });
  loadAdminTelemetryPanel();
}

export async function loadAdminTelemetryPanel() {
  const card = document.getElementById('admin-telemetry-card');
  const flagsHost = document.getElementById('admin-flags-list');
  const statsHost = document.getElementById('admin-stats-grid');
  const tok = getSessionToken();
  if (!card || !flagsHost || !statsHost || !tok) return;

  try {
    const resp = await fetch(`${getApiBase()}/api/web/telemetry/admin`, {
      headers: { Authorization: `Bearer ${tok}` },
    });
    if (!resp.ok) return;
    const data = await resp.json();
    if (!data?.ok) return;

    card.style.display = '';
    flagsHost.innerHTML = '';
    (data.flags || []).forEach((f) => {
      const row = document.createElement('label');
      row.className = 'admin-flag-row';
      const lbl = document.createElement('span');
      lbl.textContent = f.label || f.key;
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.checked = Boolean(f.enabled);
      chk.onchange = async () => {
        const nextVal = chk.checked;
        featureFlags[f.key] = nextVal;
        applyFeatureFlagsToDom();
        await fetch(`${getApiBase()}/api/web/telemetry/flag`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${tok}` },
          body: JSON.stringify({ key: f.key, enabled: nextVal }),
        }).catch(() => {});
      };
      row.append(lbl, chk);
      flagsHost.appendChild(row);
    });

    statsHost.innerHTML = '';
    const clicks = (data.top_clicks || []).slice(0, 6);
    const errs = (data.recent_errors || []).slice(0, 5);
    if (clicks.length) {
      const box = document.createElement('div');
      box.className = 'admin-stat-box';
      box.innerHTML = `<strong>أكثر الأزرار استخداماً</strong>` +
        clicks.map((c) => `<div class="admin-stat-line"><span>${c.name}</span><span>${c.hits}</span></div>`).join('');
      statsHost.appendChild(box);
    }
    if (errs.length) {
      const box = document.createElement('div');
      box.className = 'admin-stat-box';
      box.innerHTML = `<strong>آخر الأخطاء (${errs.length})</strong>` +
        errs.map((e) => `<div class="admin-stat-line"><span>${e.name}</span></div>`).join('');
      statsHost.appendChild(box);
    }
  } catch (_) {}
}
