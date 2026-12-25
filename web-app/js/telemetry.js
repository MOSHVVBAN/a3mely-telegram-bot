// Lightweight Client Telemetry, Global Error Catcher, Perf Metrics & Live Feature Flags
import { getApiBase, getSessionToken } from './config.js';

let featureFlags = {};
const eventQueue = [];
let flushTimer = null;
let adminBtnsBound = false;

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

export function trackPerf(name, durationMs, ok = true) {
  const ms = Math.max(0, Math.round(Number(durationMs) || 0));
  trackEvent('perf', name || 'request', `${ok ? 'ok' : 'err'}:${ms}`);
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

function makeKpiCard(label, value) {
  const box = document.createElement('div');
  box.className = 'admin-kpi-card';
  const valEl = document.createElement('strong');
  valEl.textContent = String(value);
  const lblEl = document.createElement('span');
  lblEl.textContent = label;
  box.append(valEl, lblEl);
  return box;
}

function bindAdminActions() {
  if (adminBtnsBound) return;
  adminBtnsBound = true;
  document.getElementById('admin-refresh-btn')?.addEventListener('click', () => {
    flushTelemetry();
    loadAdminTelemetryPanel();
  });
  document.getElementById('admin-clear-errors-btn')?.addEventListener('click', async () => {
    const tok = getSessionToken();
    if (!tok) return;
    try {
      const resp = await fetch(`${getApiBase()}/api/web/telemetry/errors/clear`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${tok}` },
      });
      if (resp.ok) loadAdminTelemetryPanel();
    } catch (_) {}
  });
}

function formatErrTime(tsSec) {
  const d = new Date((Number(tsSec) || 0) * 1000);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export async function loadAdminTelemetryPanel() {
  const card = document.getElementById('admin-telemetry-card');
  const kpiHost = document.getElementById('admin-kpi-grid');
  const flagsHost = document.getElementById('admin-flags-list');
  const statsHost = document.getElementById('admin-stats-grid');
  const emailBadge = document.getElementById('admin-email-badge');
  const tok = getSessionToken();
  if (!card || !flagsHost || !statsHost) return;
  if (!tok) {
    card.style.display = 'none';
    return;
  }

  try {
    const resp = await fetch(`${getApiBase()}/api/web/telemetry/admin`, {
      headers: { Authorization: `Bearer ${tok}` },
    });
    if (!resp.ok) {
      card.style.display = 'none';
      return;
    }
    const data = await resp.json();
    if (!data?.ok) {
      card.style.display = 'none';
      return;
    }

    bindAdminActions();
    card.style.display = '';
    if (emailBadge) emailBadge.textContent = String(data.admin_email || '');

    if (kpiHost) {
      kpiHost.innerHTML = '';
      const perf = data.perf || {};
      const apiUsage = data.api_usage || {};
      const avgMs = Number(perf.avg_latency_ms) || 0;
      const okRate = perf.chat_ok_rate ?? 100;
      const err24 = Number(perf.errors_24h) || 0;
      const users24 = Number(perf.active_users_24h) || 0;
      const apiCalls24 = Number(apiUsage.total_calls_24h) || 0;
      kpiHost.append(
        makeKpiCard('متوسط سرعة الرد', avgMs ? `${avgMs} ms` : '—'),
        makeKpiCard('نسبة النجاح (24س)', `${okRate}%`),
        makeKpiCard('الأخطاء (24س)', err24),
        makeKpiCard('المستخدمون النشطون (24س)', users24),
        makeKpiCard('طلبات الـ APIs (24س)', apiCalls24)
      );
    }

    flagsHost.innerHTML = '';
    (data.flags || []).forEach((f) => {
      const row = document.createElement('label');
      row.className = 'admin-flag-row';
      const lbl = document.createElement('span');
      lbl.textContent = String(f.label || f.key || '');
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
    const apiProviders = (data.api_usage?.providers || []).slice(0, 12);
    const apiBox = document.createElement('div');
    apiBox.className = 'admin-stat-box';
    const apiTitle = document.createElement('strong');
    apiTitle.textContent = 'استخدام الـ APIs (24س / 7أيام)';
    apiBox.appendChild(apiTitle);
    if (!apiProviders.length) {
      const empty = document.createElement('div');
      empty.className = 'admin-stat-line';
      empty.textContent = 'لا توجد طلبات API مسجّلة بعد';
      apiBox.appendChild(empty);
    } else {
      apiProviders.forEach((p) => {
        const line = document.createElement('div');
        line.className = 'admin-stat-line';
        const nm = document.createElement('span');
        nm.textContent = String(p.provider || '');
        const stat = document.createElement('span');
        const errPart = p.err_24h ? ` · خطأ ${p.err_24h}` : '';
        const msPart = p.avg_ms ? ` · ${p.avg_ms}ms` : '';
        stat.textContent = `${p.calls_24h} / ${p.calls_7d}${errPart}${msPart}`;
        line.append(nm, stat);
        apiBox.appendChild(line);
      });
    }
    statsHost.appendChild(apiBox);

    const clicks = (data.top_clicks || []).slice(0, 8);
    const errs = (data.recent_errors || []).slice(0, 10);

    const clicksBox = document.createElement('div');
    clicksBox.className = 'admin-stat-box';
    const clicksTitle = document.createElement('strong');
    clicksTitle.textContent = 'أكثر الأزرار استخداماً';
    clicksBox.appendChild(clicksTitle);
    if (!clicks.length) {
      const empty = document.createElement('div');
      empty.className = 'admin-stat-line';
      empty.textContent = 'لا توجد نقرات مسجّلة بعد';
      clicksBox.appendChild(empty);
    } else {
      clicks.forEach((c) => {
        const line = document.createElement('div');
        line.className = 'admin-stat-line';
        const nm = document.createElement('span');
        nm.textContent = String(c.name || '');
        const hits = document.createElement('span');
        hits.textContent = String(c.hits ?? 0);
        line.append(nm, hits);
        clicksBox.appendChild(line);
      });
    }
    statsHost.appendChild(clicksBox);

    const errsBox = document.createElement('div');
    errsBox.className = 'admin-stat-box';
    const errsTitle = document.createElement('strong');
    errsTitle.textContent = `آخر الأخطاء (${errs.length})`;
    errsBox.appendChild(errsTitle);
    if (!errs.length) {
      const empty = document.createElement('div');
      empty.className = 'admin-stat-line';
      empty.textContent = 'لا توجد أخطاء مسجّلة ✓';
      errsBox.appendChild(empty);
    } else {
      errs.forEach((e) => {
        const item = document.createElement('div');
        item.className = 'admin-err-item';
        const top = document.createElement('div');
        top.className = 'admin-stat-line';
        const nm = document.createElement('span');
        nm.textContent = String(e.name || 'error');
        const tm = document.createElement('span');
        tm.textContent = formatErrTime(e.created_at);
        top.append(nm, tm);
        item.appendChild(top);
        if (e.detail) {
          const det = document.createElement('div');
          det.className = 'admin-err-detail';
          det.textContent = String(e.detail).slice(0, 140);
          item.appendChild(det);
        }
        errsBox.appendChild(item);
      });
    }
    statsHost.appendChild(errsBox);
  } catch (_) {
    card.style.display = 'none';
  }
}
