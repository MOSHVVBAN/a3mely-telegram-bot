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
let _googleCfgPromise = null;
let _gsiInitialized = false;
let _gsiActiveCallback = null;

export function preloadGoogleAuthConfig() {
  if (!_googleCfgPromise) {
    _googleCfgPromise = fetchGoogleAuthConfig()
      .then((cfg) => {
        if (cfg?.enabled && cfg.client_id) {
          loadGoogleGsiScript().catch(() => {});
        }
        return cfg;
      })
      .catch(() => null);
  }
  return _googleCfgPromise;
}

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
  try { sessionStorage.removeItem('a3mely_active_view'); } catch (_) {}
  try { window.history.replaceState({}, '', '/'); } catch (_) {}
  window.location.reload();
}

export function openAuthModal(initialMode = 'login', { onSuccess, onTelegram } = {}) {
  document.getElementById('a3mely-auth-modal')?.remove();

  let mode = ['register', 'forgot', 'reset'].includes(initialMode) ? initialMode : 'login';
  const formOpenedAt = Date.now();
  let turnstileToken = '';
  const backdrop = document.createElement('div');
  backdrop.id = 'a3mely-auth-modal';
  backdrop.className = 'auth-modal-backdrop';

  backdrop.innerHTML = `
    <div role="dialog" aria-modal="true" aria-label="حساب A3MELY" class="auth-modal-dialog">
      <div class="auth-modal-head">
        <div class="auth-modal-brand">
          <img src="/assets/icon.png" alt="A3MELY" width="26" height="26" style="border-radius:6px;" />
          <strong>حساب A3MELY</strong>
        </div>
        <button type="button" id="am-close" class="ghost-icon-btn" aria-label="إغلاق">
          <svg class="ico" viewBox="0 0 24 24" width="16" height="16"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
      </div>

      <div id="am-google-wrap" class="auth-google-wrap">
        <div id="am-google-btn-host" class="auth-google-slot">
          <button type="button" id="am-google-fallback-btn" class="google-fallback-btn">
            <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
              <path fill="#4285F4" d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47a5.53 5.53 0 0 1-2.4 3.63v3.01h3.88c2.27-2.09 3.54-5.17 3.54-8.88z"/>
              <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.94-2.91l-3.88-3.01c-1.08.72-2.45 1.16-4.06 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.1A12 12 0 0 0 12 24z"/>
              <path fill="#FBBC05" d="M5.27 14.28A7.2 7.2 0 0 1 4.9 12c0-.79.14-1.56.37-2.28v-3.1H1.29A12 12 0 0 0 0 12c0 1.94.46 3.77 1.29 5.38l3.98-3.1z"/>
              <path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.29 6.62l3.98 3.1c.95-2.85 3.6-4.97 6.73-4.97z"/>
            </svg>
            <span>المواصلة باستخدام Google</span>
          </button>
        </div>
        <button type="button" id="am-tg-opt" class="telegram-auth-btn">
          <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="12" fill="#229ED9"/>
            <path fill="#fff" d="M17.47 7.18c.15-.64-.24-.92-.66-.76L5.56 10.76c-.76.3-.75.73-.13.92l2.88.9 6.68-4.21c.32-.2.6-.09.37.12l-5.41 4.88-.21 3.01c.3 0 .44-.14.61-.3l1.46-1.42 3.04 2.24c.56.31.96.15 1.1-.52l1.48-9.2z"/>
          </svg>
          <span>المواصلة باستخدام Telegram</span>
        </button>
        <div class="auth-or-divider">
          <span></span><span>أو بالبريد الإلكتروني</span><span></span>
        </div>
      </div>

      <div class="email-auth-tabs" role="group" style="margin-bottom:14px;">
        <button type="button" id="am-tab-login" class="${mode === 'login' ? 'active' : ''}">تسجيل الدخول</button>
        <button type="button" id="am-tab-reg" class="${mode === 'register' ? 'active' : ''}">إنشاء حساب</button>
      </div>

      <form id="am-form" class="auth-modal-form">
        <input type="text" id="am-hp-field" name="website" tabindex="-1" autocomplete="off" aria-hidden="true" style="position:absolute;left:-9999px;width:1px;height:1px;opacity:0;pointer-events:none;" />
        <input type="text" id="am-name" class="field-input" placeholder="الاسم (اختياري)" style="${mode === 'register' ? '' : 'display:none;'}" />
        <input type="email" id="am-email" class="field-input" placeholder="name@example.com" dir="ltr" required />
        <input type="password" id="am-pass" class="field-input" placeholder="${mode === 'login' ? 'كلمة المرور' : 'كلمة المرور (8 أحرف على الأقل: حروف وأرقام)'}" dir="rtl" minlength="${mode === 'login' ? '1' : '8'}" ${mode === 'forgot' ? 'style="display:none;"' : 'required'} />
        <input type="text" id="am-reset-code" class="field-input" placeholder="رمز التحقق (6 أرقام)" dir="ltr" maxlength="6" style="${mode === 'reset' ? '' : 'display:none;'}" />
        <div id="am-msg" style="font-size:12.5px;min-height:18px;color:var(--text-secondary);"></div>
        <button type="submit" id="am-submit" class="primary-btn" style="width:100%;padding:10px;">
          ${mode === 'login' ? 'تسجيل الدخول' : mode === 'register' ? 'إنشاء الحساب' : 'إرسال رمز الاستعادة'}
        </button>
      </form>

      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;align-items:center;${mode === 'register' ? 'display:none;' : ''}" id="am-footer-links">
        <button type="button" id="am-forgot-btn" style="background:none;border:none;color:var(--text-muted);font-family:inherit;font-size:12px;cursor:pointer;text-decoration:underline;${mode === 'register' ? 'display:none;' : ''}">
          نسيت كلمة المرور؟
        </button>
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);
  requestAnimationFrame(() => backdrop.classList.add('is-open'));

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

  const completeAuth = async (res, fallbackName, fallbackEmail, toastText, { clearGuestThreads = false } = {}) => {
    if (!res?.ok || !res.session_token) return;
    setEmailLinked(
      res.user_id,
      res.user_name || fallbackName || (fallbackEmail || '').split('@')[0],
      res.email || fallbackEmail || '',
      res.session_token,
      { telegramLinked: Boolean(res.telegram_linked), clearGuestThreads },
    );
    showToast(toastText);
    close();
    await onSuccess?.();
    syncDesktopAppAutoPair();
  };

  const initGoogleSignIn = async ({ promptOnFallback = false } = {}) => {
    try {
      const cfg = await preloadGoogleAuthConfig();
      if (cfg && cfg.enabled === false) {
        if (googleWrap) googleWrap.style.display = 'none';
        return;
      }
      if (!cfg?.client_id || !googleHost) return;
      await loadGoogleGsiScript();
      if (!document.body.contains(backdrop) || !window.google?.accounts?.id) return;
      _gsiActiveCallback = async (response) => {
        if (!response?.credential) return;
        if (msgEl) {
          msgEl.style.color = 'var(--text-secondary)';
          msgEl.textContent = 'جاري تسجيل الدخول عبر Google...';
        }
        try {
          const res = await loginWithGoogle(response.credential);
          await completeAuth(res, res?.user_name, res?.email, 'تم تسجيل الدخول عبر Google بنجاح', {
            clearGuestThreads: !res?.is_new_account,
          });
        } catch (err) {
          if (msgEl) {
            msgEl.style.color = 'var(--danger)';
            msgEl.textContent = err?.message || 'تعذر تسجيل الدخول عبر Google';
          }
        }
      };
      if (!_gsiInitialized) {
        _gsiInitialized = true;
        window.google.accounts.id.initialize({
          client_id: cfg.client_id,
          callback: (response) => {
            if (typeof _gsiActiveCallback === 'function') _gsiActiveCallback(response);
          },
        });
      }
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      requestAnimationFrame(() => {
        if (!document.body.contains(backdrop)) return;
        const rectW = Math.floor(googleHost.getBoundingClientRect().width || googleHost.clientWidth || 320);
        const btnWidth = Math.max(220, Math.min(rectW, 380));
        googleHost.querySelector('.auth-google-gsi-overlay')?.remove();
        const gsiLayer = document.createElement('div');
        gsiLayer.className = 'auth-google-gsi-overlay';
        googleHost.appendChild(gsiLayer);
        window.google.accounts.id.renderButton(gsiLayer, {
          theme: isDark ? 'filled_black' : 'outline',
          size: 'large',
          shape: 'rectangular',
          text: 'continue_with',
          width: btnWidth,
          locale: 'ar',
        });
      });
      if (promptOnFallback) {
        try { window.google.accounts.id.prompt(); } catch (_) {}
      }
    } catch (_) {
      if (promptOnFallback && msgEl) {
        msgEl.style.color = 'var(--text-secondary)';
        msgEl.textContent = 'جاري تحميل Google... تأكد من السماح بالنوافذ المنبثقة أو جرّب البريد الإلكتروني.';
      }
    }
  };

  backdrop.querySelector('#am-google-fallback-btn')?.addEventListener('click', () => {
    initGoogleSignIn({ promptOnFallback: true });
  });
  initGoogleSignIn();

  const setMode = (next) => {
    mode = next;
    tabLogin?.classList.toggle('active', mode === 'login');
    tabReg?.classList.toggle('active', mode === 'register');
    if (nameEl) nameEl.style.display = mode === 'register' ? '' : 'none';
    if (passEl) {
      passEl.style.display = mode === 'forgot' ? 'none' : '';
      passEl.required = mode !== 'forgot';
      passEl.minLength = mode === 'login' ? 1 : 8;
      passEl.placeholder =
        mode === 'login' ? 'كلمة المرور'
          : mode === 'reset' ? 'كلمة المرور الجديدة (8 أحرف على الأقل: حروف وأرقام)'
            : 'كلمة المرور (8 أحرف على الأقل: حروف وأرقام)';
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
          : await registerWithEmail({
              email,
              password,
              userName,
              hpField: backdrop.querySelector('#am-hp-field')?.value || '',
              formOpenedAt,
              turnstileToken,
            });
      await completeAuth(
        res,
        userName,
        email,
        mode === 'login' ? 'تم تسجيل الدخول بنجاح' : 'تم إنشاء حسابك بنجاح',
        { clearGuestThreads: mode === 'login' },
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
