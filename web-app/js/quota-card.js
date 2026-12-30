// Clean percentage-only 5-Hour Rolling & Weekly Usage Cards inside Settings.
import { getApiBase, getSessionToken } from './config.js';

const AR_MONTHS = [
  'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
  'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر',
];

function formatArClock(tsSec) {
  const d = new Date(Number(tsSec || 0) * 1000);
  if (Number.isNaN(d.getTime())) return '';
  let h = d.getHours();
  const m = String(d.getMinutes()).padStart(2, '0');
  const suffix = h >= 12 ? 'م' : 'ص';
  h = h % 12 || 12;
  return `${h}:${m} ${suffix}`;
}

function formatArDateClock(tsSec) {
  const d = new Date(Number(tsSec || 0) * 1000);
  if (Number.isNaN(d.getTime())) return '';
  const day = d.getDate();
  const month = AR_MONTHS[d.getMonth()] || '';
  return `${day} ${month} عند الساعة ${formatArClock(tsSec)}`;
}

function renderUsageCard(prefix, data, { includeDate = false } = {}) {
  const pctEl = document.getElementById(`${prefix}-pct`);
  const barEl = document.getElementById(`${prefix}-bar`);
  const resetEl = document.getElementById(`${prefix}-reset`);
  if (!pctEl || !barEl || !resetEl) return;

  const pctRaw = Math.min(100, Math.max(0, Number(data?.pct || 0)));
  const pctInt = Math.round(pctRaw);

  pctEl.textContent = `تم استخدام ${pctInt}%`;
  barEl.style.width = `${pctRaw}%`;
  barEl.classList.toggle('is-warn', pctRaw >= 75 && pctRaw < 95);
  barEl.classList.toggle('is-full', pctRaw >= 95);

  const ts = Number(data?.reset_at_ts || 0);
  if (ts > 0) {
    resetEl.textContent = includeDate
      ? `سيتجدّد في ${formatArDateClock(ts)}`
      : `سيتجدّد عند الساعة ${formatArClock(ts)}`;
  } else if (data?.reset_label) {
    resetEl.textContent = `سيتجدّد بعد ${data.reset_label}`;
  } else {
    resetEl.textContent = '';
  }
}

export async function loadUserQuotaCard() {
  const card = document.getElementById('user-quota-card');
  if (!card) return;
  const tok = getSessionToken();
  if (!tok) {
    const r5 = document.getElementById('quota-5h-reset');
    const rw = document.getElementById('quota-wk-reset');
    if (r5) r5.textContent = 'سجّل دخولك لمتابعة استخدامك';
    if (rw) rw.textContent = '—';
    return;
  }
  try {
    const resp = await fetch(`${getApiBase()}/api/web/quota`, {
      headers: { Authorization: `Bearer ${tok}` },
    });
    if (!resp.ok) return;
    const body = await resp.json();
    const q = body?.quota;
    if (!q) return;
    const badge = document.getElementById('quota-unlimited-badge');
    if (badge) badge.style.display = q.is_unlimited ? '' : 'none';
    renderUsageCard('quota-5h', q.window_5h, { includeDate: false });
    renderUsageCard('quota-wk', q.weekly, { includeDate: true });
  } catch (_) {}
}

export function bindUserQuotaCard() {
  // Usage cards auto-refresh on Settings open; no manual refresh button needed.
}
