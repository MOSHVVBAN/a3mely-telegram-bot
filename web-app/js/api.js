// Authenticated HTTP API client talking to A3MELY FastAPI backend (/api/web/*)
import {
  getApiBase,
  getSessionToken,
  getUserId,
  getUserName,
  isEmailLinked,
  isTelegramLinked,
  setGuestSession,
  setSessionToken,
} from './config.js';
import { trackPerf } from './telemetry.js';

let guestInitPromise = null;
let lastExpiredEventAt = 0;

function isAuthenticatedAccount() {
  return isEmailLinked() || isTelegramLinked();
}

function notifySessionExpired() {
  const now = Date.now();
  if (now - lastExpiredEventAt < 4000) return;
  lastExpiredEventAt = now;
  window.dispatchEvent(new CustomEvent('a3mely:session-expired'));
}

export async function ensureSessionToken() {
  const existing = getSessionToken();
  if (existing) return existing;
  if (!guestInitPromise) {
    guestInitPromise = (async () => {
      const resp = await fetch(`${getApiBase()}/api/web/guest`, { method: 'POST' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      if (data?.session_token && data?.user_id) {
        setGuestSession(data.user_id, data.session_token);
        return data.session_token;
      }
      return '';
    })().finally(() => {
      guestInitPromise = null;
    });
  }
  return guestInitPromise;
}

async function requestJson(path, options = {}, { requireAuth = true } = {}) {
  const url = `${getApiBase()}${path}`;
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (requireAuth) {
    const tok = await ensureSessionToken();
    if (tok) headers.Authorization = `Bearer ${tok}`;
  }
  let resp = await fetch(url, { ...options, headers });
  if (resp.status === 401 && requireAuth) {
    if (isAuthenticatedAccount()) {
      notifySessionExpired();
      throw new Error('انتهت صلاحية جلستك — يرجى إعادة تسجيل الدخول');
    }
    // Guest token expired or rotated: transparently refresh guest session once
    setSessionToken('');
    const freshTok = await ensureSessionToken();
    if (freshTok) {
      headers.Authorization = `Bearer ${freshTok}`;
      resp = await fetch(url, { ...options, headers });
    }
  }
  // Silent auto-retry for transient cold-start / restart errors (502/503/504)
  let retries = 0;
  while ((resp.status === 502 || resp.status === 503 || resp.status === 504) && retries < 2) {
    retries += 1;
    await new Promise((r) => setTimeout(r, 2500 * retries));
    resp = await fetch(url, { ...options, headers });
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errJson = await resp.json();
      if (errJson?.detail) detail = String(errJson.detail);
    } catch (_) {}
    throw new Error(detail);
  }
  return resp.json();
}

export async function checkHealth() {
  return requestJson('/api/web/health', {}, { requireAuth: false });
}

export async function startTelegramLink() {
  return requestJson('/api/web/link/start', { method: 'POST' }, { requireAuth: false });
}

export async function pollTelegramLink(code) {
  const tok = getSessionToken();
  return requestJson(
    `/api/web/link/poll?code=${encodeURIComponent(code)}`,
    tok ? { headers: { Authorization: `Bearer ${tok}` } } : {},
    { requireAuth: false },
  );
}

export async function fetchDashboard() {
  const name = encodeURIComponent(getUserName());
  return requestJson(`/api/web/dashboard?user_name=${name}`);
}

export async function uploadAttachmentFile({
  fileBase64,
  fileMime = '',
  fileName = 'file',
  onUploadProgress = null,
  signal = null,
}) {
  const sendOnce = (tok) =>
    new Promise((resolve, reject) => {
      if (signal?.aborted) {
        reject(new DOMException('Upload aborted', 'AbortError'));
        return;
      }
      const xhr = new XMLHttpRequest();
      const onAbort = () => {
        try { xhr.abort(); } catch (_) {}
      };
      signal?.addEventListener('abort', onAbort, { once: true });
      const cleanup = () => signal?.removeEventListener('abort', onAbort);

      xhr.open('POST', `${getApiBase()}/api/web/upload`);
      xhr.setRequestHeader('Content-Type', 'application/json');
      if (tok) xhr.setRequestHeader('Authorization', `Bearer ${tok}`);
      xhr.upload.onprogress = (e) => {
        if (typeof onUploadProgress === 'function' && e.lengthComputable && e.total > 0) {
          onUploadProgress(Math.min(100, Math.round((e.loaded / e.total) * 100)));
        }
      };
      xhr.onload = () => {
        cleanup();
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText));
          } catch (err) {
            reject(err);
          }
        } else {
          const err = new Error(`HTTP ${xhr.status}`);
          err.status = xhr.status;
          reject(err);
        }
      };
      xhr.onabort = () => {
        cleanup();
        reject(new DOMException('Upload aborted', 'AbortError'));
      };
      xhr.onerror = () => {
        cleanup();
        reject(new Error('Network error'));
      };
      xhr.send(JSON.stringify({ file_base64: fileBase64, file_mime: fileMime, file_name: fileName }));
    });

  const tok = await ensureSessionToken();
  try {
    return await sendOnce(tok);
  } catch (err) {
    if (err?.status === 401) {
      if (isAuthenticatedAccount()) {
        notifySessionExpired();
        throw new Error('انتهت صلاحية جلستك — يرجى إعادة تسجيل الدخول');
      }
      setSessionToken('');
      const freshTok = await ensureSessionToken();
      if (freshTok) return sendOnce(freshTok);
    }
    throw err;
  }
}

export async function sendChatMessage({
  message = '',
  threadId = null,
  fileId = null,
  fileIds = null,
  imageBase64 = null,
  imageMime = null,
  fileBase64 = null,
  fileMime = null,
  fileName = null,
  audioBase64 = null,
  audioMime = null,
  history = null,
  wantTitle = false,
  signal = null,
}) {
  const t0 = performance.now();
  try {
    const res = await requestJson('/api/web/chat', {
      method: 'POST',
      ...(signal ? { signal } : {}),
      body: JSON.stringify({
        user_id: getUserId(),
        user_name: getUserName(),
        message,
        thread_id: threadId,
        file_id: fileId,
        file_ids: fileIds,
        image_base64: imageBase64,
        image_mime: imageMime,
        file_base64: fileBase64,
        file_mime: fileMime,
        file_name: fileName,
        audio_base64: audioBase64,
        audio_mime: audioMime,
        history,
        want_title: wantTitle,
      }),
    });
    trackPerf('web_chat', performance.now() - t0, Boolean(res?.ok !== false));
    return res;
  } catch (err) {
    trackPerf('web_chat', performance.now() - t0, false);
    throw err;
  }
}

export async function streamChatMessage(
  {
    message = '',
    threadId = null,
    fileId = null,
    fileIds = null,
    imageBase64 = null,
    imageMime = null,
    fileBase64 = null,
    fileMime = null,
    fileName = null,
    audioBase64 = null,
    audioMime = null,
    history = null,
    wantTitle = false,
  },
  { signal = null, onEvent = null, idleTimeoutMs = 55000 } = {}
) {
  const t0 = performance.now();
  const tok = await ensureSessionToken();
  const headers = { 'Content-Type': 'application/json' };
  if (tok) headers.Authorization = `Bearer ${tok}`;
  const streamCtrl = new AbortController();
  let idleTimer = null, idleTimedOut = false;
  const clearIdle = () => { if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; } };
  const resetIdle = () => {
    clearIdle();
    if (idleTimeoutMs > 0) idleTimer = setTimeout(() => { idleTimedOut = true; streamCtrl.abort(); }, idleTimeoutMs);
  };
  const onExtAbort = () => streamCtrl.abort();
  if (signal?.aborted) streamCtrl.abort();
  else signal?.addEventListener('abort', onExtAbort, { once: true });
  resetIdle();

  const bodyStr = JSON.stringify({
    user_id: getUserId(),
    user_name: getUserName(),
    message,
    thread_id: threadId,
    file_id: fileId,
    file_ids: fileIds,
    image_base64: imageBase64,
    image_mime: imageMime,
    file_base64: fileBase64,
    file_mime: fileMime,
    file_name: fileName,
    audio_base64: audioBase64,
    audio_mime: audioMime,
    history,
    want_title: wantTitle,
  });

  try {
    let resp = await fetch(`${getApiBase()}/api/web/chat/stream`, { method: 'POST', headers, signal: streamCtrl.signal, body: bodyStr });
    resetIdle();
    if (resp.status === 401) {
      if (isAuthenticatedAccount()) {
        notifySessionExpired();
        throw new Error('انتهت صلاحية جلستك — يرجى إعادة تسجيل الدخول');
      }
      setSessionToken('');
      const freshTok = await ensureSessionToken();
      if (freshTok) {
        headers.Authorization = `Bearer ${freshTok}`;
        resp = await fetch(`${getApiBase()}/api/web/chat/stream`, { method: 'POST', headers, signal: streamCtrl.signal, body: bodyStr });
        resetIdle();
      }
    }
    if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

    const reader = resp.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '', finalDone = null;
    const processPart = (part) => {
      const line = part.split('\n').find((l) => l.startsWith('data:'));
      if (!line) return;
      try {
        const ev = JSON.parse(line.slice(5).trim());
        if (typeof onEvent === 'function') onEvent(ev);
        if (ev?.type === 'done') finalDone = ev;
      } catch (_) {}
    };

    while (true) {
      const { value, done } = await reader.read();
      resetIdle();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n\n');
      buffer = parts.pop() || '';
      for (const part of parts) processPart(part);
    }
    buffer += decoder.decode();
    if (buffer.trim()) processPart(buffer);
    trackPerf('web_chat_stream', performance.now() - t0, Boolean(finalDone && finalDone.ok !== false));
    return finalDone;
  } catch (err) {
    trackPerf('web_chat_stream', performance.now() - t0, false);
    if (idleTimedOut && !signal?.aborted) {
      const idleErr = new Error('انقطع تدفق الرد من السيرفر مؤقتاً — جرّب إعادة الإرسال.');
      idleErr.isIdleTimeout = true;
      throw idleErr;
    }
    throw err;
  } finally {
    clearIdle();
    signal?.removeEventListener('abort', onExtAbort);
  }
}

export async function mutateTask({ action, title = '', dueDate = '', priority = '', taskId = 0 }) {
  return requestJson('/api/web/tasks', {
    method: 'POST',
    body: JSON.stringify({
      user_id: getUserId(),
      action,
      title,
      due_date: dueDate,
      priority,
      task_id: taskId,
    }),
  });
}

export async function exportReplyPdf({ title = '', content = '' }) {
  return requestJson('/api/web/export-pdf', {
    method: 'POST',
    body: JSON.stringify({ title, content }),
  });
}

export async function exportReplyExcel({ title = '', content = '' }) {
  return requestJson('/api/web/export-excel', {
    method: 'POST',
    body: JSON.stringify({ title, content }),
  });
}

export async function shareConversation({ title = '', messages = [] }) {
  return requestJson('/api/web/share', {
    method: 'POST',
    body: JSON.stringify({ title, messages }),
  });
}

export async function fetchSharedConversation(shareId) {
  return requestJson(`/api/web/share/${encodeURIComponent(shareId)}`, {}, { requireAuth: false });
}

export async function fetchCloudThreads() {
  return requestJson('/api/web/threads');
}

export async function fetchCloudThreadById(threadId) {
  if (!threadId) return null;
  return requestJson(`/api/web/threads/${encodeURIComponent(String(threadId))}`);
}

export async function syncCloudThread({ action = 'upsert', thread = null, threadId = '', threads = null }) {
  return requestJson('/api/web/threads/sync', {
    method: 'POST',
    keepalive: action === 'delete',
    body: JSON.stringify({ action, thread, thread_id: threadId, threads }),
  });
}

export async function registerWithEmail({
  email,
  password,
  userName = '',
  hpField = '',
  formOpenedAt = 0,
  turnstileToken = '',
}) {
  return requestJson(
    '/api/web/auth/register',
    {
      method: 'POST',
      body: JSON.stringify({
        email,
        password,
        user_name: userName,
        hp_field: hpField,
        form_opened_at: formOpenedAt,
        turnstile_token: turnstileToken,
      }),
    },
    { requireAuth: Boolean(getSessionToken()) && !isEmailLinked() }
  );
}

export async function loginWithEmail({ email, password }) {
  return requestJson(
    '/api/web/auth/login',
    {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    },
    { requireAuth: false }
  );
}

export async function updateProfileName(userName) {
  return requestJson('/api/web/auth/profile', {
    method: 'POST',
    body: JSON.stringify({ user_name: String(userName || '').trim().slice(0, 40) }),
  });
}

export async function changeEmailPassword({ currentPassword, newPassword }) {
  return requestJson('/api/web/auth/change-password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
}

export async function fetchGoogleAuthConfig() {
  return requestJson('/api/web/auth/google/config', { method: 'GET' }, { requireAuth: false });
}

export async function loginWithGoogle(credential) {
  const tok = String(credential || '').trim();
  return requestJson(
    '/api/web/auth/google',
    { method: 'POST', body: JSON.stringify({ credential: tok, id_token: tok }) },
    { requireAuth: false },
  );
}

export async function requestPasswordReset(email) {
  return requestJson(
    '/api/web/auth/forgot-password',
    { method: 'POST', body: JSON.stringify({ email }) },
    { requireAuth: false },
  );
}

export async function confirmPasswordReset({ email, code, newPassword }) {
  return requestJson(
    '/api/web/auth/reset-password',
    { method: 'POST', body: JSON.stringify({ email, code, new_password: newPassword }) },
    { requireAuth: false },
  );
}

export async function fetchDynamicSuggestions() {
  return requestJson('/api/web/suggestions');
}

export async function fetchProactiveAlerts() {
  return requestJson('/api/web/proactive/alerts');
}

export async function ackProactiveAlert(alertId) {
  return requestJson('/api/web/proactive/alerts/ack', {
    method: 'POST',
    body: JSON.stringify({ alert_id: alertId }),
  });
}

export async function fetchDigestPrefs() {
  return requestJson('/api/web/proactive/digest');
}

export async function saveDigestPrefs({ enabled, timeHhmm = '08:00', tzName = 'UTC' }) {
  return requestJson('/api/web/proactive/digest', {
    method: 'POST',
    body: JSON.stringify({ enabled: Boolean(enabled), time_hhmm: timeHhmm, tz_name: tzName }),
  });
}
