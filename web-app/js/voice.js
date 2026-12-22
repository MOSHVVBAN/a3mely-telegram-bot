// Modern inline Voice-First Arabic SpeechRecognition with live waveform & interim transcript
import { showToast } from './ui.js';

let recognition = null;
let isRecording = false;
let cancelled = false;
let finalText = '';
let interimText = '';
let timerHandle = null;
let startedAt = 0;

export function initVoiceButton(btnEl, inputEl) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const cardEl = document.getElementById('composer-card');
  const liveTextEl = document.getElementById('voice-live-text');
  const timerEl = document.getElementById('voice-timer');
  const cancelBtn = document.getElementById('voice-cancel-btn');
  const doneBtn = document.getElementById('voice-done-btn');

  if (!SR || !btnEl || !inputEl) {
    if (btnEl) btnEl.style.display = 'none';
    return;
  }

  recognition = new SR();
  recognition.lang = 'ar-EG';
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;

  recognition.onresult = (event) => {
    let fin = '';
    let intr = '';
    for (let i = 0; i < event.results.length; i += 1) {
      const seg = event.results[i][0]?.transcript || '';
      if (event.results[i].isFinal) fin += `${seg} `;
      else intr += seg;
    }
    finalText = fin.trim();
    interimText = intr.trim();
    const preview = [finalText, interimText].filter(Boolean).join(' ').trim();
    if (liveTextEl) liveTextEl.textContent = preview || 'جاري الاستماع...';
  };

  recognition.onerror = (e) => {
    if (e?.error !== 'aborted' && e?.error !== 'no-speech') {
      showToast('تأكد من السماح بإذن الميكروفون في المتصفح');
    }
    stopUI(btnEl, cardEl, liveTextEl, timerEl);
  };

  recognition.onend = () => {
    const combined = [finalText, interimText].filter(Boolean).join(' ').trim();
    if (!cancelled && combined) {
      inputEl.value = inputEl.value ? `${inputEl.value.trim()} ${combined}` : combined;
      inputEl.focus();
    }
    stopUI(btnEl, cardEl, liveTextEl, timerEl);
  };

  btnEl.addEventListener('click', () => {
    if (isRecording) {
      finishRecording();
      return;
    }
    startRecording(btnEl, cardEl, liveTextEl, timerEl);
  });

  cancelBtn?.addEventListener('click', () => {
    cancelled = true;
    try { recognition.abort(); } catch (_) {}
    stopUI(btnEl, cardEl, liveTextEl, timerEl);
  });

  doneBtn?.addEventListener('click', () => {
    cancelled = false;
    finishRecording();
  });
}

function startRecording(btnEl, cardEl, liveTextEl, timerEl) {
  isRecording = true;
  cancelled = false;
  finalText = '';
  interimText = '';
  startedAt = Date.now();
  btnEl.classList.add('recording');
  cardEl?.classList.add('is-recording');
  if (liveTextEl) liveTextEl.textContent = 'جاري الاستماع...';
  if (timerEl) timerEl.textContent = '0:00';

  clearInterval(timerHandle);
  timerHandle = setInterval(() => {
    if (!timerEl) return;
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    const mm = Math.floor(sec / 60);
    const ss = String(sec % 60).padStart(2, '0');
    timerEl.textContent = `${mm}:${ss}`;
  }, 400);

  try {
    recognition.start();
  } catch (_) {
    stopUI(btnEl, cardEl, liveTextEl, timerEl);
  }
}

function finishRecording() {
  try { recognition.stop(); } catch (_) {}
}

function stopUI(btnEl, cardEl, liveTextEl, timerEl) {
  isRecording = false;
  clearInterval(timerHandle);
  timerHandle = null;
  btnEl?.classList.remove('recording');
  cardEl?.classList.remove('is-recording');
  if (liveTextEl) liveTextEl.textContent = 'جاري الاستماع...';
  if (timerEl) timerEl.textContent = '0:00';
}
