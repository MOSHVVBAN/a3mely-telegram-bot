// Clean Email + Google Sign-In Modal (1-to-1 Unified Identity + EmailJS Password Reset).
import {
  confirmPasswordReset,
  fetchGoogleAuthConfig,
  loginWithEmail,
  loginWithGoogle,
  registerWithEmail,
  requestPasswordReset,
} from './api.js';
import { setEmailLinked } from './config.js';
import { syncDesktopAppAutoPair } from './devices.js';
import { showToast } from './ui.js';

let _gsiScriptPromise = null;

function loadGoogleGsiScript() {
  if (window.google?.accounts?.id) return Promise.resolve();
  if (_gsiScriptPromise) return _gsiScriptPromise;
  _gsiScriptPromise = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://accounts.google.com/gsi/client';
    s.async = true;
    s.defer = true;
    s.onload = () => resolve();
    s.onerror = () => reject(new Error('Google GSI script failed'));
    document.head.appendChild(s);
  });
  return _gsiScriptPromise;
}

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
    'position:fixed;inset:0;z-index:9600;background:rgba(0,0,0,0.52);backdrop-filter:blur(5px);' +
    'display:flex;align-items:center;justify-content:center;padding:16px;';

  backdrop.innerHTML = `
    <div role="dialog" aria-modal="true" aria-label="حساب A3MELY" style="width:min(400px,100%);background:var(--surface,#fff);color:var(--text-primary,#1C1917);border:1px solid var(--border-subtle,#E7E5E4);border-radius:16px;padding:22px;box-shadow:0 20px 50px rgba(0,0,0,0.25);">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
        <div style="display:flex;align-items:center;gap:8px;">
          <img src="/assets/icon.png" alt="A3MELY" width="26" height="26" style="border-radius:6px;" />
          <strong style="font-size:15px;">حساب A3MELY</strong>
        </div>
        <button type="button" id="am-close" class="ghost-icon-btn" aria-label="إغلاق">
          <svg class="ico" viewBox="0 0 24 24" width="16" height="16"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
      </div>

      <div id="am-google-wrap" style="display:none;flex-direction:column;gap:10px;margin-bottom:12px;">
        <div id="am-google-btn-host" style="display:flex;justify-content:center;min-height:40px;"></div>
        <div style="display:flex;align-items:center;gap:8px;color:var(--text-muted);font-size:11.5px;">
          <span style="flex:1;height:1px;background:var(--border-subtle);"></span>
          <span>أو بالبريد الإلكتروني</span>
          <span style="flex:1;height:1px;background:var(--border-subtle);"></span>
        </div>
      </div>

      <div class="email-auth-tabs" role="group" style="margin-bottom:14px;">
        <button type="button" id="am-tab-login" class="${mode === 'login' ? 'active' : ''}">تسجيل الدخول</button>
        <button type="button" id="am-tab-reg" class="${mode === 'register' ? 'active' : ''}">إنشاء حساب</button>
      </div>

      <form id="am-form" style="display:flex;flex-direction:column;gap:10px;">
        <input type="text" id="am-name" class="field-input" placeholder="الاسم (اختياري)" style="${mode === 'login' ? 'display:none;' : ''}" />
        <input type="email" id="am-email" class="field-input" placeholder="name@example.com" dir="ltr" required />
        <input type="password" id="am-pass" class="field-input" placeholder="كلمة المرور (6 أحرف على الأقل)" dir="ltr" minlength="6" required />
        <input type="text" id="am-reset-code" class="field-input" placeholder="رمز التحقق (6 أرقام)" dir="ltr" maxlength="6" style="display:none;" />
        <div id="am-msg" style="font-size:12.5px;min-height:18px;color:var(--text-secondary);"></div>
        <button type="submit" id="am-submit" class="primary-btn" style="width:100%;padding:10px;">
          ${mode === 'login' ? 'تسجيل الدخول' : 'إنشاء الحساب'}
        </button>
      </form>

      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;align-items:center;">
        <button type="button" id="am-forgot-btn" style="background:none;border:none;color:var(--text-muted);font-family:inherit;font-size:12px;cursor:pointer;text-decoration:underline;${mode === 'register' ? 'display:none;' : ''}">
          نسيت كلمة المرور؟
        </button>
        <button type="button" id="am-tg-opt" style="background:none;border:none;color:var(--text-muted);font-family:inherit;font-size:12px;cursor:pointer;text-decoration:underline;">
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
  const codeEl = backdrop.querySelector('#am-reset-code');
  const msgEl = backdrop.querySelector('#am-msg');
  const subBtn = backdrop.querySelector('#am-submit');
  const tabLogin = backdrop.querySelector('#am-tab-login');
  const tabReg = backdrop.querySelector('#am-tab-reg');
  const forgotBtn = backdrop.querySelector('#am-forgot-btn');
  const googleWrap = backdrop.querySelector('#am-google-wrap');
  const googleHost = backdrop.querySelector('#am-google-btn-host');

  const completeAuth = async (res, fallbackName, fallbackEmail, toastText) => {
    if (!res?.ok || !res.session_token) return;
    setEmailLinked(
      res.user_id,
      res.user_name || fallbackName || (fallbackEmail || '').split('@')[0],
      res.email || fallbackEmail || '',
      res.session_token,
      { telegramLinked: Boolean(res.telegram_linked) },
    );
    showToast(toastText);
    close();
    await onSuccess?.();
    syncDesktopAppAutoPair();
  };

  // Load Google Sign-In button asynchronously when configured on backend
  fetchGoogleAuthConfig()
    .then(async (cfg) => {
      if (!cfg?.enabled || !cfg.client_id || !googleWrap || !googleHost) return;
      await loadGoogleGsiScript();
      if (!document.body.contains(backdrop) || !window.google?.accounts?.id) return;
      googleWrap.style.display = 'flex';
      window.google.accounts.id.initialize({
        client_id: cfg.client_id,
        callback: async (response) => {
          if (!response?.credential) return;
          if (msgEl) {
            msgEl.style.color = 'var(--text-secondary)';
            msgEl.textContent = 'جاري تسجيل الدخول عبر Google...';
          }
          try {
            const res = await loginWithGoogle(response.credential);
            await completeAuth(res, res?.user_name, res?.email, 'تم تسجيل الدخول عبر Google بنجاح');
          } catch (err) {
            if (msgEl) {
              msgEl.style.color = 'var(--danger)';
              msgEl.textContent = err?.message || 'تعذر تسجيل الدخول عبر Google';
            }
          }
        },
      });
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      window.google.accounts.id.renderButton(googleHost, {
        theme: isDark ? 'filled_black' : 'outline',
        size: 'large',
        shape: 'pill',
        text: 'continue_with',
        width: 340,
        locale: 'ar',
      });
    })
    .catch(() => {});

  const setMode = (next) => {
    mode = next;
    tabLogin?.classList.toggle('active', mode === 'login');
    tabReg?.classList.toggle('active', mode === 'register');
    if (nameEl) nameEl.style.display = mode === 'register' ? '' : 'none';
    if (passEl) {
      passEl.style.display = mode === 'forgot' ? 'none' : '';
      passEl.required = mode !== 'forgot';
      passEl.placeholder = mode === 'reset' ? 'كلمة المرور الجديدة (6 أحرف على الأقل)' : 'كلمة المرور (6 أحرف على الأقل)';
    }
    if (codeEl) {
      codeEl.style.display = mode === 'reset' ? '' : 'none';
      codeEl.required = mode === 'reset';
    }
    if (forgotBtn) forgotBtn.style.display = mode === 'login' ? '' : 'none';
    if (subBtn) {
      subBtn.textContent =
        mode === 'login' ? 'تسجيل الدخول'
          : mode === 'register' ? 'إنشاء الحساب'
            : mode === 'forgot' ? 'إرسال رمز الاستعادة'
              : 'تعيين كلمة المرور الجديدة';
    }
    if (msgEl) msgEl.textContent = '';
  };

  tabLogin?.addEventListener('click', () => setMode('login'));
  tabReg?.addEventListener('click', () => setMode('register'));
  forgotBtn?.addEventListener('click', () => setMode('forgot'));

  backdrop.querySelector('#am-tg-opt')?.addEventListener('click', () => {
    close();
    onTelegram?.();
  });

  backdrop.querySelector('#am-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = (emailEl?.value || '').trim();
    const password = passEl?.value || '';
    const userName = (nameEl?.value || '').trim();
    const code = (codeEl?.value || '').trim();
    if (!email) return;
    if (subBtn) subBtn.disabled = true;
    if (msgEl) {
      msgEl.style.color = 'var(--text-secondary)';
      msgEl.textContent = 'جاري التحقق...';
    }
    try {
      if (mode === 'forgot') {
        const res = await requestPasswordReset(email);
        setMode('reset');
        if (msgEl) {
          msgEl.style.color = 'var(--text-secondary)';
          msgEl.textContent = res?.message || 'تم إرسال رمز التحقق إلى بريدك الإلكتروني.';
        }
        return;
      }
      if (mode === 'reset') {
        const res = await confirmPasswordReset({ email, code, newPassword: password });
        setMode('login');
        if (msgEl) {
          msgEl.style.color = 'var(--success)';
          msgEl.textContent = res?.message || 'تم تحديث كلمة المرور بنجاح.';
        }
        return;
      }
      if (!password) return;
      const res =
        mode === 'login'
          ? await loginWithEmail({ email, password })
          : await registerWithEmail({ email, password, userName });
      await completeAuth(
        res,
        userName,
        email,
        mode === 'login' ? 'تم تسجيل الدخول بنجاح' : 'تم إنشاء حسابك بنجاح',
      );
    } catch (err) {
      if (msgEl) {
        msgEl.style.color = 'var(--danger)';
        msgEl.textContent = err?.message || 'تحقق من البيانات وجرب تاني';
      }
    } finally {
      if (subBtn) subBtn.disabled = false;
    }
  });

  setTimeout(() => emailEl?.focus(), 60);
}
