// Lightweight Client Telemetry, Global Error Catcher, Perf Metrics & Live Feature Flags
import { formatApiLabel, formatButtonLabel, groupFeatureFlags } from './admin-labels.js';
import { getApiBase, getSessionToken, getUserId } from './config.js';
import { formatClockTime } from './timefmt.js';
import { confirmDialog, showToast } from './ui.js';

const ADMIN_CACHE_KEY = 'a3mely_admin_panel_cache_v1';

let featureFlags = {};
let isAdminUser = false;
const eventQueue = [];
let flushTimer = null;
let adminBtnsBound = false;
let adminPanelLoading = false;

export function isCurrentUserAdmin() {
  return isAdminUser;
}

function applyAdminVisibilityToDom() {
  document.documentElement.dataset.isAdmin = isAdminUser ? '1' : '0';
  document.querySelectorAll('[data-admin-only]').forEach((el) => {
    el.style.display = isAdminUser ? '' : 'none';
  });
}

function renderOneTimeAdminClaimBox(status, tok) {
  const card = document.getElementById('admin-telemetry-card');
  if (!card) return;
  let box = document.getElementById('admin-claim-box');
  if (!status?.can_claim || (status.is_admin && status.admin_locked)) {
    box?.remove();
    return;
  }
  if (!box) {
    box = document.createElement('div');
    box.id = 'admin-claim-box';
    box.className = 'admin-stat-box';
    box.style.marginBottom = '10px';
    card.parentElement?.insertBefore(box, card);
  }
  box.innerHTML = '';
  const title = document.createElement('strong');
  title.textContent = status.is_admin ? 'تثبيت معرف الأدمن نهائياً' : 'تسجيل حساب الأدمن (مرة واحدة)';
  const desc = document.createElement('div');
  desc.className = 'admin-stat-line';
  desc.textContent = `معرف الحساب الحالي: ${status.uid || '—'} — اضغط مرة واحدة لتثبيته كأدمن دائم في النظام.`;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'primary-btn';
  btn.style.marginTop = '8px';
  btn.style.padding = '7px 14px';
  btn.style.fontSize = '12.5px';
  btn.textContent = 'تثبيت هذا الحساب كأدمن نهائياً';
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      const resp = await fetch(`${getApiBase()}/api/web/admin/claim`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${tok}` },
        body: JSON.stringify({ secret: '' }),
      });
      if (resp.ok) {
        box.remove();
        await loadAdminTelemetryPanel();
      } else {
        btn.disabled = false;
      }
    } catch (_) {
      btn.disabled = false;
    }
  };
  box.append(title, desc, btn);
}

export function isFeatureEnabled(key) {
  if (!(key in featureFlags)) return true;
  return Boolean(featureFlags[key]);
}

export function applyFeatureFlagsToDom() {
  document.querySelectorAll('[data-feature]').forEach((el) => {
    const key = el.dataset.feature;
    if (!key) return;
    el.classList.toggle('is-feature-hidden', !isFeatureEnabled(key));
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
    const ok = await confirmDialog({
      title: 'مسح سجل الأخطاء؟',
      message: 'سيتم حذف جميع الأخطاء المسجّلة في لوحة التتبع.',
      confirmText: 'مسح الأخطاء',
    });
    if (!ok) return;
    try {
      const resp = await fetch(`${getApiBase()}/api/web/telemetry/errors/clear`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${tok}` },
      });
      if (resp.ok) {
        showToast('تم مسح سجل الأخطاء');
        loadAdminTelemetryPanel();
      } else {
        showToast('تعذّر مسح سجل الأخطاء');
      }
    } catch (_) {
      showToast('تعذّر مسح سجل الأخطاء');
    }
  });
}

function formatErrTime(tsSec) {
  const d = new Date((Number(tsSec) || 0) * 1000);
  if (Number.isNaN(d.getTime())) return '';
  return formatClockTime(d.getHours(), d.getMinutes());
}

function renderAdminPanelData(data, tok, { card, kpiHost, flagsHost, statsHost, emailBadge }) {
  isAdminUser = true;
  applyAdminVisibilityToDom();
  bindAdminActions();
  const activeTab = document.querySelector('#settings-tabs .active')?.dataset.settingsTab;
  card.style.display = activeTab === 'admin' ? '' : 'none';
  if (emailBadge) {
    const idTag = data.admin_uid ? `ID: ${data.admin_uid}` : '';
    emailBadge.textContent = [data.admin_email, idTag].filter(Boolean).join(' · ');
  }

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
  groupFeatureFlags(data.flags || []).forEach((section) => {
    const groupEl = document.createElement('div');
    groupEl.className = 'admin-flag-group';
    const head = document.createElement('div');
    head.className = 'admin-flag-group-title';
    head.textContent = section.title;
    const grid = document.createElement('div');
    grid.className = 'admin-flag-group-grid';
    section.items.forEach((f) => {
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
        f.enabled = nextVal;
        applyFeatureFlagsToDom();
        try { localStorage.setItem(ADMIN_CACHE_KEY, JSON.stringify(data)); } catch (_) {}
        try {
          const liveTok = getSessionToken() || tok;
          const res = await fetch(`${getApiBase()}/api/web/telemetry/flag`, {
            method: 'POST',
            keepalive: true,
            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${liveTok}` },
            body: JSON.stringify({ key: f.key, enabled: nextVal }),
          });
          const j = await res.json().catch(() => ({}));
          if (!res.ok || !j?.ok) throw new Error('save_failed');
          showToast(nextVal ? `تم تفعيل: ${f.label || f.key}` : `تم إيقاف: ${f.label || f.key}`);
        } catch (_) {
          chk.checked = !nextVal;
          featureFlags[f.key] = !nextVal;
          f.enabled = !nextVal;
          applyFeatureFlagsToDom();
          showToast('تعذّر حفظ حالة الزر — جرّب تاني');
        }
      };
      row.append(lbl, chk);
      grid.appendChild(row);
    });
    groupEl.append(head, grid);
    flagsHost.appendChild(groupEl);
  });

  statsHost.innerHTML = '';
  const apiProviders = (data.api_usage?.providers || []).slice(0, 12);
  const apiBox = document.createElement('div');
  apiBox.className = 'admin-stat-box';
  const apiTitle = document.createElement('strong');
  apiTitle.textContent = 'تفاصيل استخدام الـ APIs';
  apiBox.appendChild(apiTitle);
  if (!apiProviders.length) {
    const empty = document.createElement('div');
    empty.className = 'admin-stat-line';
    empty.textContent = 'لا توجد طلبات API مسجّلة بعد';
    apiBox.appendChild(empty);
  } else {
    apiProviders.forEach((p) => {
      const item = document.createElement('div');
      item.className = 'admin-err-item';
      const top = document.createElement('div');
      top.className = 'admin-stat-line';
      const nm = document.createElement('span');
      nm.style.fontWeight = '600';
      nm.textContent = formatApiLabel(p.provider);
      const countEl = document.createElement('span');
      countEl.textContent = `اليوم: ${p.calls_24h} · الأسبوع: ${p.calls_7d}`;
      top.append(nm, countEl);
      item.appendChild(top);

      const sub = document.createElement('div');
      sub.className = 'admin-err-detail';
      const parts = [`ناجح: ${p.ok_24h}`];
      if (p.err_24h) parts.push(`فشل: ${p.err_24h}`);
      if (p.avg_ms) parts.push(`السرعة: ${p.avg_ms} ms`);
      sub.textContent = parts.join('  |  ');
      item.appendChild(sub);
      apiBox.appendChild(item);
    });
  }
  statsHost.appendChild(apiBox);

  const clicks = (data.top_clicks || []).slice(0, 10);
  const errs = (data.recent_errors || []).slice(0, 10);

  const clicksBox = document.createElement('div');
  clicksBox.className = 'admin-stat-box';
  const clicksTitle = document.createElement('strong');
  clicksTitle.textContent = 'أكثر الميزات استخداماً';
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
      nm.textContent = formatButtonLabel(c.name);
      const hits = document.createElement('span');
      hits.textContent = `${c.hits ?? 0} مرة`;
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
}

export async function loadAdminTelemetryPanel() {
  if (adminPanelLoading) return;
  const card = document.getElementById('admin-telemetry-card');
  const kpiHost = document.getElementById('admin-kpi-grid');
  const flagsHost = document.getElementById('admin-flags-list');
  const statsHost = document.getElementById('admin-stats-grid');
  const emailBadge = document.getElementById('admin-email-badge');
  const tok = getSessionToken();
  if (!card || !flagsHost || !statsHost) return;
  if (!tok) {
    isAdminUser = false;
    applyAdminVisibilityToDom();
    card.style.display = 'none';
    return;
  }
  adminPanelLoading = true;

  const els = { card, kpiHost, flagsHost, statsHost, emailBadge };
  // Instant 0ms paint from local cache ONLY when cached admin_uid matches the active user
  try {
    const cached = JSON.parse(localStorage.getItem(ADMIN_CACHE_KEY) || 'null');
    const curUid = Number(getUserId() || 0);
    if (cached?.ok && Array.isArray(cached.flags) && curUid > 0 && Number(cached.admin_uid || 0) === curUid) {
      renderAdminPanelData(cached, tok, els);
    } else if (cached) {
      localStorage.removeItem(ADMIN_CACHE_KEY);
    }
  } catch (_) {}

  try {
    const [meResp, resp] = await Promise.all([
      fetch(`${getApiBase()}/api/web/admin/me`, { headers: { Authorization: `Bearer ${tok}` } }),
      fetch(`${getApiBase()}/api/web/telemetry/admin`, { headers: { Authorization: `Bearer ${tok}` } }),
    ]);

    if (meResp.ok) {
      const meData = await meResp.json().catch(() => ({}));
      isAdminUser = Boolean(meData?.is_admin);
      applyAdminVisibilityToDom();
      renderOneTimeAdminClaimBox(meData, tok);
      if (!isAdminUser) {
        localStorage.removeItem(ADMIN_CACHE_KEY);
        card.style.display = 'none';
        return;
      }
    }

    if (!resp.ok) {
      isAdminUser = false;
      applyAdminVisibilityToDom();
      card.style.display = 'none';
      return;
    }
    const data = await resp.json();
    if (!data?.ok) {
      isAdminUser = false;
      applyAdminVisibilityToDom();
      card.style.display = 'none';
      return;
    }

    try {
      localStorage.setItem(ADMIN_CACHE_KEY, JSON.stringify(data));
    } catch (_) {}
    renderAdminPanelData(data, tok, els);
  } catch (_) {
    if (!card.style.display) return;
    card.style.display = 'none';
  } finally {
    adminPanelLoading = false;
  }
}
