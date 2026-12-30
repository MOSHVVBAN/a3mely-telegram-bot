// User 5-Hour Rolling & Weekly Token Quota Card inside Settings.
import { getApiBase, getSessionToken } from './config.js';

function fmtNum(n) {
  try {
    return Number(n || 0).toLocaleString('en-US');
  } catch (_) {
    return String(n || 0);
  }
}

function renderBar(prefix, data) {
  const metaEl = document.getElementById(`${prefix}-meta`);
  const barEl = document.getElementById(`${prefix}-bar`);
  const remEl = document.getElementById(`${prefix}-rem`);
  const resetEl = document.getElementById(`${prefix}-reset`);
  if (!metaEl || !barEl || !remEl || !resetEl) return;

  const used = Number(data?.used || 0);
  const limit = Math.max(1, Number(data?.limit || 1));
  const rem = Math.max(0, Number(data?.remaining ?? (limit - used)));
  const pct = Math.min(100, Math.max(0, Number(data?.pct || 0)));

  metaEl.textContent = `${pct}% (${fmtNum(used)} / ${fmtNum(limit)})`;
  barEl.style.width = `${pct}%`;
  barEl.classList.toggle('is-warn', pct >= 75 && pct < 95);
  barEl.classList.toggle('is-full', pct >= 95);
  remEl.textContent = `المتبقي: ${fmtNum(rem)} توكن`;
  resetEl.textContent = data?.reset_label ? `يتجدد بعد ${data.reset_label}` : '';
}

export async function loadUserQuotaCard() {
  const card = document.getElementById('user-quota-card');
  if (!card) return;
  if (!getSessionToken()) {
    const m5 = document.getElementById('quota-5h-meta');
    const mw = document.getElementById('quota-wk-meta');
    if (m5) m5.textContent = 'سجّل دخولك لعرض رصيدك';
    if (mw) mw.textContent = '—';
    return;
  }
  try {
    const tok = getSessionToken();
    const resp = await fetch(`${getApiBase()}/api/web/quota`, {
      headers: tok ? { Authorization: `Bearer ${tok}` } : {},
    });
    if (!resp.ok) return;
    const body = await resp.json();
    const q = body?.quota;
    if (!q) return;
    const badge = document.getElementById('quota-unlimited-badge');
    if (badge) badge.style.display = q.is_unlimited ? '' : 'none';
    renderBar('quota-5h', q.window_5h);
    renderBar('quota-wk', q.weekly);
  } catch (_) {}
}

export function bindUserQuotaCard() {
  const btn = document.getElementById('quota-refresh-btn');
  if (btn && btn.dataset.bound !== '1') {
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => loadUserQuotaCard());
  }
}
