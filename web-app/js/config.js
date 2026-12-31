// Runtime configuration & local user persistence for A3MELY Web App.
// All HTTP API & /download/* requests use same-origin Vercel rewrites (zero backend URL exposure).
const DEFAULT_API_BASE = '';
// WebSocket upgrades require a WS-capable origin (replace with your Cloudflare Worker URL to hide WS too).
const DEFAULT_WS_BASE = 'https://moshvvban-a3mely-bot.hf.space';

export function getApiBase() {
  const saved = (localStorage.getItem('a3mely_api_base') || '').trim();
  if (saved && saved.includes('hf.space')) {
    localStorage.removeItem('a3mely_api_base');
    return DEFAULT_API_BASE;
  }
  return (saved || DEFAULT_API_BASE).replace(/\/+$/, '');
}

export function getWsBase() {
  const saved = (localStorage.getItem('a3mely_ws_base') || '').trim();
  return (saved || DEFAULT_WS_BASE).replace(/\/+$/, '');
}

export function setApiBase(url) {
  const clean = (url || DEFAULT_API_BASE).trim().replace(/\/+$/, '');
  if (clean) localStorage.setItem('a3mely_api_base', clean);
  else localStorage.removeItem('a3mely_api_base');
  return clean;
}

export function getUserId() {
  let raw = localStorage.getItem('a3mely_user_id');
  if (!raw) {
    raw = String(Math.floor(10000000 + Math.random() * 89999999));
    localStorage.setItem('a3mely_user_id', raw);
  }
  return Number(raw) || 1001;
}

export function setUserId(id) {
  const num = Number(String(id || '').replace(/\D+/g, ''));
  if (num > 0) {
    localStorage.setItem('a3mely_user_id', String(num));
    return num;
  }
  return getUserId();
}

export function getUserName() {
  return localStorage.getItem('a3mely_user_name') || '';
}

export function setUserName(name) {
  const clean = (name || '').trim().slice(0, 40);
  if (clean) localStorage.setItem('a3mely_user_name', clean);
  else localStorage.removeItem('a3mely_user_name');
  return clean;
}

export function getSessionToken() {
  return localStorage.getItem('a3mely_session_token') || '';
}

export function setSessionToken(token) {
  const clean = String(token || '').trim();
  if (clean) localStorage.setItem('a3mely_session_token', clean);
  else localStorage.removeItem('a3mely_session_token');
  return clean;
}

export function isTelegramLinked() {
  return localStorage.getItem('a3mely_tg_linked') === '1' && Boolean(getSessionToken());
}

export function getLinkedEmail() {
  return localStorage.getItem('a3mely_email') || '';
}

export function isEmailLinked() {
  return Boolean(getLinkedEmail()) && Boolean(getSessionToken());
}

function clearLocalAccountCachesIfSwitching(nextUserId, { forceClearGuest = false } = {}) {
  const nextNum = Number(String(nextUserId || '').replace(/\D+/g, ''));
  const prevRaw = localStorage.getItem('a3mely_user_id');
  const prevNum = Number(prevRaw || 0);
  const wasAuthenticated = Boolean(localStorage.getItem('a3mely_email') || localStorage.getItem('a3mely_tg_linked') === '1');
  if ((wasAuthenticated || forceClearGuest) && nextNum > 0 && prevNum !== nextNum) {
    [
      'a3mely_web_threads_v1',
      'a3mely_active_thread_id',
      'a3mely_deleted_thread_ids_v1',
      'a3mely_admin_panel_cache_v1',
    ].forEach((k) => {
      try { localStorage.removeItem(k); } catch (_) {}
    });
  }
}

export function setTelegramLinked(userId, userName, sessionToken = '', opts = {}) {
  clearLocalAccountCachesIfSwitching(userId, { forceClearGuest: Boolean(opts?.clearGuestThreads) });
  setUserId(userId);
  if (userName) setUserName(userName);
  if (sessionToken) setSessionToken(sessionToken);
  localStorage.setItem('a3mely_tg_linked', '1');
  if (typeof opts?.email === 'string') {
    const cleanEmail = opts.email.trim().toLowerCase();
    if (cleanEmail) localStorage.setItem('a3mely_email', cleanEmail);
    else localStorage.removeItem('a3mely_email');
  }
}

export function setEmailLinked(userId, userName, email, sessionToken = '', opts = {}) {
  clearLocalAccountCachesIfSwitching(userId, { forceClearGuest: Boolean(opts?.clearGuestThreads) });
  setUserId(userId);
  if (userName) setUserName(userName);
  if (sessionToken) setSessionToken(sessionToken);
  if (email) localStorage.setItem('a3mely_email', String(email).trim().toLowerCase());
  if (typeof opts?.telegramLinked === 'boolean') {
    if (opts.telegramLinked) localStorage.setItem('a3mely_tg_linked', '1');
    else localStorage.removeItem('a3mely_tg_linked');
  }
}

export function syncAccountIdentityFromServer(acct) {
  if (!acct || !getSessionToken()) return;
  if (Number(acct.user_id || 0) > 0) setUserId(acct.user_id);
  if (acct.user_name && String(acct.user_name).trim()) {
    setUserName(String(acct.user_name).trim());
  }
  if (typeof acct.telegram_linked === 'boolean') {
    if (acct.telegram_linked) localStorage.setItem('a3mely_tg_linked', '1');
    else localStorage.removeItem('a3mely_tg_linked');
  }
  if (typeof acct.email === 'string') {
    const cleanEmail = acct.email.trim().toLowerCase();
    if (cleanEmail) localStorage.setItem('a3mely_email', cleanEmail);
    else localStorage.removeItem('a3mely_email');
  }
}

export function setGuestSession(userId, sessionToken) {
  setUserId(userId);
  setSessionToken(sessionToken);
  localStorage.removeItem('a3mely_tg_linked');
  localStorage.removeItem('a3mely_email');
}

export const QUICK_PROMPTS = [
  'لخّص ملف PDF أو مستند واستخرج أهم النقاط',
  'ابحث عن أحدث الأخبار والمعلومات من الويب',
  'ساعدني في تنظيم خطة يومي ومهامي',
  'اكتب مسودة رسالة أو تقرير احترافي',
];
