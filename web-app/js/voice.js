// Universal MediaRecorder voice capture -> sends audio to unified A3MELY server STT/Agent
// Works reliably across Chrome, Edge, Brave, Firefox, Safari, Desktop & Mobile (zero SpeechAPI flakiness)
import { sendVoiceNote } from './chat.js';
import { showToast } from './ui.js';

let mediaRecorder = null;
let mediaStream = null;
let chunks = [];
let isRecording = false;
let cancelled = false;
let timerHandle = null;
let startedAt = 0;

export function initVoiceButton(btnEl) {
  const cardEl = document.getElementById('composer-card');
  const liveTextEl = document.getElementById('voice-live-text');
  const timerEl = document.getElementById('voice-timer');
  const cancelBtn = document.getElementById('voice-cancel-btn');
  const doneBtn = document.getElementById('voice-done-btn');

  if (!btnEl || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    if (btnEl) btnEl.style.display = 'none';
    return;
  }

  btnEl.addEventListener('click', () => {
    if (isRecording) {
      finishRecording(false);
      return;
    }
    startRecording(btnEl, cardEl, liveTextEl, timerEl);
  });

  cancelBtn?.addEventListener('click', () => finishRecording(true));
  doneBtn?.addEventListener('click', () => finishRecording(false));
}

function pickSupportedMime() {
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  for (const mime of candidates) {
    if (MediaRecorder.isTypeSupported?.(mime)) return mime;
  }
  return '';
}

async function startRecording(btnEl, cardEl, liveTextEl, timerEl) {
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (_) {
    showToast('لم يتم الوصول للميكروفون — تأكد من توصيله والسماح به للموقع');
    return;
  }

  chunks = [];
  cancelled = false;
  isRecording = true;
  startedAt = Date.now();

  const mime = pickSupportedMime();
  mediaRecorder = mime ? new MediaRecorder(mediaStream, { mimeType: mime }) : new MediaRecorder(mediaStream);

  mediaRecorder.ondataavailable = (e) => {
    if (e.data && e.data.size > 0) chunks.push(e.data);
  };

  mediaRecorder.onstop = () => {
    const recMime = (mediaRecorder?.mimeType || mime || 'audio/webm').split(';')[0];
    const recordedChunks = chunks.slice();
    cleanupUI(btnEl, cardEl, liveTextEl, timerEl);

    if (cancelled || !recordedChunks.length) return;
    const blob = new Blob(recordedChunks, { type: recMime });
    if (blob.size < 600) return;

    const reader = new FileReader();
    reader.onload = () => {
      const b64 = String(reader.result || '');
      if (b64) sendVoiceNote(b64, recMime);
    };
    reader.readAsDataURL(blob);
  };

  btnEl.classList.add('recording');
  cardEl?.classList.add('is-recording');
  if (liveTextEl) liveTextEl.textContent = 'جاري التسجيل... اضغط ✓ للإرسال';
  if (timerEl) timerEl.textContent = '0:00';

  clearInterval(timerHandle);
  timerHandle = setInterval(() => {
    if (!timerEl) return;
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    const mm = Math.floor(sec / 60);
    const ss = String(sec % 60).padStart(2, '0');
    timerEl.textContent = `${mm}:${ss}`;
    if (sec >= 90) finishRecording(false);
  }, 400);

  mediaRecorder.start(250);
}

function finishRecording(shouldCancel) {
  if (!isRecording) return;
  cancelled = shouldCancel;
  try {
    if (mediaRecorder && mediaRecorder.state !== 'inactive') {
      mediaRecorder.stop();
    }
  } catch (_) {}
}

function cleanupUI(btnEl, cardEl, liveTextEl, timerEl) {
  isRecording = false;
  clearInterval(timerHandle);
  timerHandle = null;
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
  mediaRecorder = null;
  chunks = [];
  btnEl?.classList.remove('recording');
  cardEl?.classList.remove('is-recording');
  if (liveTextEl) liveTextEl.textContent = 'جاري الاستماع...';
  if (timerEl) timerEl.textContent = '0:00';
}
