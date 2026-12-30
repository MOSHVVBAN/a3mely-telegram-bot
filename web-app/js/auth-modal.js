// Clean Email-First Login / Sign Up Modal (zero Telegram requirement, optional Telegram link).
import { loginWithEmail, registerWithEmail } from './api.js';
import { setEmailLinked } from './config.js';
import { syncDesktopAppAutoPair } from './devices.js';
import { showToast } from './ui.js';

export function logoutCurrentAccount() {
  const keys = [
    'a3mely_session_token',
    'a3mely_user_id',
    'a3mely_user_name',
    'a3mely_tg_linked',
    'a3mely_email_linked',
    'a3mely_email',
    'a3mely_is_admin',
    'a3mely_web_threads_v1',
    'a3mely_active_thread_id',
    'a3mely_deleted_thread_ids_v1',
    'a3mely_admin_panel_cache_v1',
  ];
  keys.forEach((k) => {
    try { localStorage.removeItem(k); } catch (_) {}
  });
  window.location.reload();
}

export function openAuthModal(initialMode = 'login', { onSuccess, onTelegram } = {}) {
  document.getElementById('a3mely-auth-modal')?.remove();

  let mode = initialMode === 'register' ? 'register' : 'login';
  const backdrop = document.createElement('div');
  backdrop.id = 'a3mely-auth-modal';
  backdrop.style.cssText =
    'position:fixed;inset:0;z-index:9600;background:rgba(15,23,42,0.45);backdrop-filter:blur(6px);' +
    'display:flex;align-items:center;justify-content:center;padding:16px;';

  backdrop.innerHTML = `
    <div role="dialog" aria-modal="true" aria-label="حساب A3MELY" style="width:min(400px,100%);background:var(--bg-surface,#fff);color:var(--text-primary,#111827);border:1px solid var(--border,#e5e7eb);border-radius:16px;padding:22px;box-shadow:0 20px 50px rgba(0,0,0,0.2);">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
        <div style="display:flex;align-items:center;gap:8px;">
          <img src="/assets/icon.png" alt="A3MELY" width="26" height="26" style="border-radius:6px;" />
          <strong style="font-size:15px;">حساب A3MELY</strong>
        </div>
        <button type="button" id="am-close" class="ghost-icon-btn" aria-label="إغلاق">✕</button>
      </div>

      <div class="email-auth-tabs" role="group" style="margin-bottom:14px;">
        <button type="button" id="am-tab-login" class="${mode === 'login' ? 'active' : ''}">تسجيل الدخول</button>
        <button type="button" id="am-tab-reg" class="${mode === 'register' ? 'active' : ''}">إنشاء حساب</button>
      </div>

      <form id="am-form" style="display:flex;flex-direction:column;gap:10px;">
        <input type="text" id="am-name" class="field-input" placeholder="الاسم (اختياري)" style="${mode === 'login' ? 'display:none;' : ''}" />
        <input type="email" id="am-email" class="field-input" placeholder="name@example.com" dir="ltr" required />
        <input type="password" id="am-pass" class="field-input" placeholder="كلمة المرور (6 أحرف على الأقل)" dir="ltr" minlength="6" required />
        <div id="am-msg" style="font-size:12.5px;min-height:18px;color:var(--text-secondary,#4b5563);"></div>
        <button type="submit" id="am-submit" class="primary-btn" style="width:100%;padding:10px;">
          ${mode === 'login' ? 'تسجيل الدخول' : 'إنشاء الحساب'}
        </button>
      </form>

      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border,#e5e7eb);display:flex;flex-direction:column;gap:8px;align-items:center;">
        <button type="button" id="am-forgot-btn" style="background:none;border:none;color:var(--text-muted,#6b7280);font-family:inherit;font-size:12px;cursor:pointer;text-decoration:underline;${mode === 'register' ? 'display:none;' : ''}">
          نسيت كلمة المرور؟
        </button>
        <button type="button" id="am-tg-opt" style="background:none;border:none;color:var(--text-muted,#6b7280);font-family:inherit;font-size:12px;cursor:pointer;text-decoration:underline;">
          أو المتابعة عبر تيليجرام (اختياري)
        </button>
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  const onKeyDown = (e) => {
    if (e.key === 'Escape') close();
  };
  const close = () => {
    document.removeEventListener('keydown', onKeyDown);
    backdrop.remove();
  };
  document.addEventListener('keydown', onKeyDown);
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(); });
  backdrop.querySelector('#am-close')?.addEventListener('click', close);

  const nameEl = backdrop.querySelector('#am-name');
  const emailEl = backdrop.querySelector('#am-email');
  const passEl = backdrop.querySelector('#am-pass');
  const msgEl = backdrop.querySelector('#am-msg');
  const subBtn = backdrop.querySelector('#am-submit');
  const tabLogin = backdrop.querySelector('#am-tab-login');
  const tabReg = backdrop.querySelector('#am-tab-reg');
  const forgotBtn = backdrop.querySelector('#am-forgot-btn');

  const setMode = (next) => {
    mode = next;
    tabLogin?.classList.toggle('active', mode === 'login');
    tabReg?.classList.toggle('active', mode === 'register');
    if (nameEl) nameEl.style.display = mode === 'login' ? 'none' : '';
    if (forgotBtn) forgotBtn.style.display = mode === 'login' ? '' : 'none';
    if (subBtn) subBtn.textContent = mode === 'login' ? 'تسجيل الدخول' : 'إنشاء الحساب';
    if (msgEl) msgEl.textContent = '';
  };
  tabLogin?.addEventListener('click', () => setMode('login'));
  tabReg?.addEventListener('click', () => setMode('register'));
  forgotBtn?.addEventListener('click', () => {
    if (msgEl) {
      msgEl.style.color = 'var(--text-secondary,#4b5563)';
      msgEl.textContent = 'لو حسابك مربوط بتيليجرام، سجّل الدخول عبر تيليجرام بالأسفل لاسترجاع الوصول لحسابك.';
    }
  });

  backdrop.querySelector('#am-tg-opt')?.addEventListener('click', () => {
    close();
    onTelegram?.();
  });

  backdrop.querySelector('#am-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = (emailEl?.value || '').trim();
    const password = passEl?.value || '';
    const userName = (nameEl?.value || '').trim();
    if (!email || !password) return;
    if (subBtn) subBtn.disabled = true;
    if (msgEl) msgEl.textContent = 'جاري التحقق...';
    try {
      const res =
        mode === 'login'
          ? await loginWithEmail({ email, password })
          : await registerWithEmail({ email, password, userName });
      if (res?.ok && res.session_token) {
        setEmailLinked(res.user_id, res.user_name || userName || email.split('@')[0], res.email || email, res.session_token, {
          telegramLinked: Boolean(res.telegram_linked),
        });
        showToast(mode === 'login' ? 'تم تسجيل الدخول بنجاح' : 'تم إنشاء حسابك بنجاح');
        close();
        await onSuccess?.();
        syncDesktopAppAutoPair();
      }
    } catch (err) {
      if (msgEl) {
        msgEl.style.color = '#dc2626';
        msgEl.textContent = err?.message || 'تحقق من البريد أو كلمة المرور وجرب تاني';
      }
    } finally {
      if (subBtn) subBtn.disabled = false;
    }
  });

  setTimeout(() => emailEl?.focus(), 60);
}
