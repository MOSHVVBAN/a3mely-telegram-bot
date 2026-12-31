// Clean percentage-only 5-Hour Rolling & Weekly Usage Cards + Pro Upgrade Modal inside Settings.
import { getApiBase, getSessionToken } from './config.js';
import { showToast } from './ui.js';

const AR_MONTHS = [
  'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
  'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر',
];

const PLANS_CACHE_KEY = 'a3mely_billing_plans_cache_v1';
let _plansLoaded = false;
let _lastQuota = null;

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

function formatArExpiry(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.getDate()} ${AR_MONTHS[d.getMonth()] || ''} ${d.getFullYear()}`;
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

function renderPlanHeader(q) {
  const badgeEl = document.getElementById('quota-plan-badge');
  const expEl = document.getElementById('quota-plan-expiry');
  const pendEl = document.getElementById('quota-pending-badge');
  const btnLbl = document.getElementById('open-upgrade-modal-label');
  const modalPend = document.getElementById('upg-pending-banner');

  const isPro = String(q?.plan || 'free').toLowerCase() === 'pro';
  if (badgeEl) {
    badgeEl.textContent = isPro ? 'Pro' : 'Free';
    badgeEl.classList.toggle('is-pro', isPro);
  }
  if (expEl) {
    if (q?.is_unlimited) {
      expEl.textContent = 'حساب المالك — غير محدود';
    } else if (isPro && q?.expires_at) {
      expEl.textContent = `سارية حتى ${formatArExpiry(q.expires_at)}`;
    } else if (isPro) {
      expEl.textContent = 'باقة Pro مفعّلة';
    } else {
      expEl.textContent = 'الباقة المجانية · حدود استخدام يومية وأسبوعية';
    }
  }
  if (btnLbl) {
    btnLbl.textContent = isPro ? 'تمديد Pro' : 'ترقية لـ Pro';
  }
  const pend = q?.pending_request || null;
  if (pendEl) pendEl.style.display = pend ? '' : 'none';
  if (modalPend) {
    if (pend) {
      modalPend.style.display = '';
      modalPend.textContent = `لديك طلب ترقية قيد المراجعة (#${pend.id}) — سيتم التفعيل فور تأكيد الإيصال.`;
    } else {
      modalPend.style.display = 'none';
      modalPend.textContent = '';
    }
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
    _lastQuota = q;
    const badge = document.getElementById('quota-unlimited-badge');
    if (badge) badge.style.display = q.is_unlimited ? '' : 'none';
    renderPlanHeader(q);
    renderUsageCard('quota-5h', q.window_5h, { includeDate: false });
    renderUsageCard('quota-wk', q.weekly, { includeDate: true });
  } catch (_) {}
}

function applyBillingPlansToDom(data) {
  if (!data || typeof data !== 'object') return;
  const amtEl = document.getElementById('upg-price-amount');
  const perEl = document.getElementById('upg-price-period');
  const chipEl = document.getElementById('upg-price-chip');
  const instaEl = document.getElementById('upg-instapay-val');
  const vfEl = document.getElementById('upg-vfcash-val');
  if (amtEl && data.pro_price_egp) amtEl.textContent = `${data.pro_price_egp} جنيه`;
  if (perEl) perEl.textContent = `/ ${data.duration_days || 30} يوم`;
  if (chipEl) chipEl.textContent = `رصيد استخدام أكبر ${data.multiplier || 5}x`;
  if (instaEl) instaEl.textContent = data.instapay_handle || 'غير محدد حالياً';
  if (vfEl) vfEl.textContent = data.vodafone_cash_number || 'غير محدد حالياً';
}

export async function prefetchBillingPlans() {
  try {
    const cached = JSON.parse(localStorage.getItem(PLANS_CACHE_KEY) || 'null');
    if (cached && cached.ok) applyBillingPlansToDom(cached);
  } catch (_) {}
  try {
    const resp = await fetch(`${getApiBase()}/api/web/billing/plans`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (!data?.ok) return;
    _plansLoaded = true;
    applyBillingPlansToDom(data);
    try { localStorage.setItem(PLANS_CACHE_KEY, JSON.stringify(data)); } catch (_) {}
  } catch (_) {}
}

function syncTransferMethodPanels(method) {
  document.querySelectorAll('[data-method-panel]').forEach((row) => {
    row.hidden = row.getAttribute('data-method-panel') !== method;
  });
}

function openUpgradeModal() {
  const backdrop = document.getElementById('upgrade-modal-backdrop');
  if (!backdrop) return;
  backdrop.classList.add('open');
  if (_lastQuota) renderPlanHeader(_lastQuota);
  const curMethod = document.getElementById('upg-method')?.value || 'instapay';
  syncTransferMethodPanels(curMethod);
  if (!_plansLoaded) prefetchBillingPlans();
}

function closeUpgradeModal() {
  const backdrop = document.getElementById('upgrade-modal-backdrop');
  if (backdrop) backdrop.classList.remove('open');
}

export function bindUserQuotaCard() {
  const openBtn = document.getElementById('open-upgrade-modal-btn');
  const closeBtn = document.getElementById('upgrade-modal-close');
  const backdrop = document.getElementById('upgrade-modal-backdrop');
  const form = document.getElementById('upg-receipt-form');
  const feedback = document.getElementById('upg-feedback');
  const submitBtn = document.getElementById('upg-submit-btn');

  const infoBtn = document.getElementById('quota-info-btn');
  const infoPopover = document.getElementById('quota-info-popover');
  if (infoBtn && infoPopover && !infoBtn.dataset.bound) {
    infoBtn.dataset.bound = '1';
    infoBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const willOpen = !infoPopover.classList.contains('open');
      infoPopover.classList.toggle('open', willOpen);
      infoBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
    document.addEventListener('click', (ev) => {
      if (!infoPopover.classList.contains('open')) return;
      if (!infoPopover.contains(ev.target) && ev.target !== infoBtn) {
        infoPopover.classList.remove('open');
        infoBtn.setAttribute('aria-expanded', 'false');
      }
    });
  }

  if (openBtn && !openBtn.dataset.bound) {
    openBtn.dataset.bound = '1';
    openBtn.addEventListener('click', () => {
      if (!getSessionToken()) {
        showToast('سجّل دخولك أولاً للترقية إلى Pro');
        return;
      }
      openUpgradeModal();
    });
  }

  if (closeBtn && !closeBtn.dataset.bound) {
    closeBtn.dataset.bound = '1';
    closeBtn.addEventListener('click', closeUpgradeModal);
  }

  if (backdrop && !backdrop.dataset.bound) {
    backdrop.dataset.bound = '1';
    backdrop.addEventListener('click', (ev) => {
      if (ev.target === backdrop) closeUpgradeModal();
    });
  }

  document.querySelectorAll('.billing-copy-btn').forEach((btn) => {
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', async () => {
      const targetId = btn.getAttribute('data-copy-target');
      const val = document.getElementById(targetId || '')?.textContent?.trim() || '';
      if (!val || val === '—' || val === 'غير محدد حالياً') return;
      try {
        await navigator.clipboard.writeText(val);
        showToast('تم النسخ بنجاح');
      } catch (_) {}
    });
  });

  const methodSeg = document.getElementById('upg-method-seg');
  const methodHidden = document.getElementById('upg-method');
  if (methodSeg && !methodSeg.dataset.bound) {
    methodSeg.dataset.bound = '1';
    methodSeg.querySelectorAll('.billing-method-opt').forEach((btn) => {
      btn.addEventListener('click', () => {
        const val = btn.getAttribute('data-method') || 'instapay';
        if (methodHidden) methodHidden.value = val;
        syncTransferMethodPanels(val);
        methodSeg.querySelectorAll('.billing-method-opt').forEach((b) => {
          const isAct = b === btn;
          b.classList.toggle('active', isAct);
          b.setAttribute('aria-checked', isAct ? 'true' : 'false');
        });
      });
    });
  }

  const fileInputEl = document.getElementById('upg-receipt-file');
  const fileLabelEl = document.getElementById('upg-file-label');
  const dropzoneEl = document.getElementById('upg-dropzone');
  if (fileInputEl && !fileInputEl.dataset.bound) {
    fileInputEl.dataset.bound = '1';
    fileInputEl.addEventListener('change', () => {
      const f = fileInputEl.files?.[0];
      if (fileLabelEl) fileLabelEl.textContent = f ? f.name : 'اضغط لاختيار صورة الإيصال (PNG / JPG)';
      if (dropzoneEl) dropzoneEl.classList.toggle('has-file', Boolean(f));
    });
  }

  if (form && !form.dataset.bound) {
    form.dataset.bound = '1';
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const tok = getSessionToken();
      if (!tok) {
        if (feedback) feedback.textContent = 'سجّل دخولك أولاً.';
        return;
      }
      const fileInput = document.getElementById('upg-receipt-file');
      const methodEl = document.getElementById('upg-method');
      const refEl = document.getElementById('upg-sender-ref');
      const file = fileInput?.files?.[0];
      if (!file) {
        if (feedback) feedback.textContent = 'يرجى اختيار صورة الإيصال أولاً.';
        return;
      }
      const fd = new FormData();
      fd.append('plan', 'pro');
      fd.append('method', methodEl?.value || 'instapay');
      fd.append('sender_ref', (refEl?.value || '').trim());
      fd.append('receipt', file);

      if (submitBtn) submitBtn.disabled = true;
      if (feedback) feedback.textContent = 'جاري رفع وفحص الإيصال...';
      try {
        const resp = await fetch(`${getApiBase()}/api/web/billing/submit-receipt`, {
          method: 'POST',
          headers: { Authorization: `Bearer ${tok}` },
          body: fd,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data?.ok) {
          if (feedback) feedback.textContent = data?.detail || 'تعذر إرسال الإيصال، حاول مرة أخرى.';
          return;
        }
        if (feedback) feedback.textContent = data.message || 'تم استلام الإيصال بنجاح وهو قيد المراجعة.';
        form.reset();
        if (fileLabelEl) fileLabelEl.textContent = 'اضغط لاختيار صورة الإيصال (PNG / JPG)';
        if (dropzoneEl) dropzoneEl.classList.remove('has-file');
        showToast('تم إرسال إيصال الترقية للمراجعة');
        await loadUserQuotaCard();
      } catch (_) {
        if (feedback) feedback.textContent = 'حدث خطأ في الاتصال، حاول مرة أخرى.';
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }
}
