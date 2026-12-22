// Clean HTTP API client talking to A3MELY FastAPI backend (/api/web/*)
import { getApiBase, getUserId, getUserName } from './config.js';

async function requestJson(path, options = {}) {
  const url = `${getApiBase()}${path}`;
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return resp.json();
}

export async function checkHealth() {
  return requestJson('/api/web/health');
}

export async function startTelegramLink() {
  return requestJson('/api/web/link/start', { method: 'POST' });
}

export async function pollTelegramLink(code) {
  return requestJson(`/api/web/link/poll?code=${encodeURIComponent(code)}`);
}

export async function fetchDashboard() {
  const uid = getUserId();
  const name = encodeURIComponent(getUserName());
  return requestJson(`/api/web/dashboard?user_id=${uid}&user_name=${name}`);
}

export async function sendChatMessage({
  message = '',
  imageBase64 = null,
  imageMime = null,
  fileBase64 = null,
  fileMime = null,
  fileName = null,
  audioBase64 = null,
  audioMime = null,
  history = null,
}) {
  return requestJson('/api/web/chat', {
    method: 'POST',
    body: JSON.stringify({
      user_id: getUserId(),
      user_name: getUserName(),
      message,
      image_base64: imageBase64,
      image_mime: imageMime,
      file_base64: fileBase64,
      file_mime: fileMime,
      file_name: fileName,
      audio_base64: audioBase64,
      audio_mime: audioMime,
      history,
    }),
  });
}

export async function mutateTask({ action, title = '', taskId = 0 }) {
  return requestJson('/api/web/tasks', {
    method: 'POST',
    body: JSON.stringify({
      user_id: getUserId(),
      action,
      title,
      task_id: taskId,
    }),
  });
}

export async function mutateMonitor({ action, url = '', label = '', condition = '', intervalMin = 15, monitorId = 0 }) {
  return requestJson('/api/web/monitors', {
    method: 'POST',
    body: JSON.stringify({
      user_id: getUserId(),
      action,
      url,
      label,
      condition,
      interval_min: intervalMin,
      monitor_id: monitorId,
    }),
  });
}
