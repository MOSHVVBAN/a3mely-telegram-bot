// Main controller for the A3MELY Normal Voice Call (ultra-low-latency multi-command call).
// Reuses StudyAudioEngine for 16kHz PCM mic capture + 24kHz gapless playback + instant barge-in.
import { getApiBase, getSessionToken, getUserName } from '../config.js';
import { StudyAudioEngine } from '../study/audio-engine.js';
import { showToast } from '../ui.js';
import { executeVoiceCallAction } from './call-actions.js';
import {
  appendCallCaption,
  buildVoiceCallHtml,
  buildVoiceCallWsUrl,
  finishCallCaptionTurn,
  formatCallSeconds,
  setCallStatus,
} from './call-template.js';

let overlay = null;
let ws = null;
let audioEngine = null;
let isMuted = false;
let isClosing = false;
let reconnectAttempts = 0;
let startedAt = 0;
let timerInterval = null;
let pingInterval = null;

function stopTimers() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (pingInterval) {
    clearInterval(pingInterval);
    pingInterval = null;
  }
}

function updateMicUi() {
  const btn = overlay?.querySelector('#vc-mic-btn');
  if (!btn) return;
  btn.classList.toggle('is-muted', isMuted);
  btn.title = isMuted ? 'تشغيل المايك' : 'كتم المايك';
}

function setOrbScale(rms) {
  const ring = overlay?.querySelector('#vc-orb-ring');
  if (!ring) return;
  const scale = 1 + Math.min(0.28, (rms || 0) * 3.2);
  ring.style.transform = `scale(${scale.toFixed(3)})`;
}

function connectSocket() {
  if (!overlay || isClosing) return;
  const token = getSessionToken();
  if (!token) {
    setCallStatus(overlay, 'يرجى تسجيل الدخول أولاً', true);
    return;
  }
  setCallStatus(overlay, reconnectAttempts > 0 ? 'جاري إعادة الاتصال...' : 'جاري الاتصال...');

  let socket;
  try {
    socket = new WebSocket(buildVoiceCallWsUrl(getApiBase(), token, getUserName()));
    ws = socket;
  } catch (_) {
    setCallStatus(overlay, 'تعذر فتح الاتصال الصوتي', true);
    return;
  }

  socket.onopen = () => {
    if (socket !== ws) return;
    reconnectAttempts = 0;
    if (pingInterval) clearInterval(pingInterval);
    pingInterval = setInterval(() => {
      if (ws === socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'ping' }));
      }
    }, 20000);
  };

  socket.onmessage = (ev) => {
    if (socket !== ws) return;
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch (_) {
      return;
    }
    const orb = overlay?.querySelector('#vc-orb-wrap');

    if (msg.type === 'ready') {
      setCallStatus(overlay, 'متصل — اتكلم الآن');
      return;
    }
    if (msg.type === 'audio' && msg.data) {
      orb?.classList.remove('is-running');
      audioEngine?.playPcmBase64(msg.data);
      return;
    }
    if (msg.type === 'interrupted') {
      audioEngine?.interruptPlayback();
      setCallStatus(overlay, 'بيستمعلك...');
      return;
    }
    if (msg.type === 'user_transcript' && msg.text) {
      appendCallCaption(overlay, 'user', msg.text);
      return;
    }
    if (msg.type === 'ai_transcript' && msg.text) {
      appendCallCaption(overlay, 'ai', msg.text);
      return;
    }
    if (msg.type === 'tools_running') {
      orb?.classList.add('is-running');
      const count = Number(msg.count || 1);
      setCallStatus(overlay, count > 1 ? `بينفذ ${count} أوامر مع بعض...` : 'بينفذ الأمر...');
      return;
    }
    if (msg.type === 'call_action') {
      executeVoiceCallAction(overlay, msg);
      return;
    }
    if (msg.type === 'turn_complete') {
      orb?.classList.remove('is-running');
      finishCallCaptionTurn(overlay);
      setCallStatus(overlay, isMuted ? 'المايك مكتوم' : 'جاهز — اتكلم الآن');
      return;
    }
    if (msg.type === 'error') {
      orb?.classList.remove('is-running');
      setCallStatus(overlay, msg.message || 'حدث خطأ مؤقت', true);
    }
  };

  socket.onclose = () => {
    if (socket !== ws) return;
    ws = null;
    if (isClosing || !overlay) return;
    if (reconnectAttempts < 3) {
      reconnectAttempts += 1;
      setTimeout(() => connectSocket(), 450 * reconnectAttempts);
    } else {
      setCallStatus(overlay, 'انقطع الاتصال الصوتي', true);
    }
  };

  socket.onerror = () => {
    if (socket !== ws) return;
    setCallStatus(overlay, 'مشكلة مؤقتة في الشبكة...', true);
  };
}

function closeVoiceCall() {
  isClosing = true;
  stopTimers();
  try {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'stop' }));
    }
    ws?.close();
  } catch (_) {}
  ws = null;
  try {
    audioEngine?.destroy();
  } catch (_) {}
  audioEngine = null;
  overlay?.remove();
  overlay = null;
  document.body.style.overflow = '';
}

async function openVoiceCall() {
  if (overlay) return;
  if (!getSessionToken()) {
    showToast('سجّل دخولك أولاً لبدء المكالمة');
    return;
  }

  isClosing = false;
  isMuted = false;
  reconnectAttempts = 0;

  overlay = document.createElement('div');
  overlay.className = 'vc-overlay';
  overlay.id = 'vc-overlay';
  overlay.innerHTML = buildVoiceCallHtml();
  document.body.appendChild(overlay);
  document.body.style.overflow = 'hidden';

  audioEngine = new StudyAudioEngine({
    onPcmChunk: (b64) => {
      if (ws && ws.readyState === WebSocket.OPEN && !isMuted) {
        ws.send(JSON.stringify({ type: 'audio', data: b64 }));
      }
    },
    onLevel: (rms) => setOrbScale(rms),
    onSpeakingChange: (speaking) => {
      overlay?.querySelector('#vc-orb-wrap')?.classList.toggle('is-speaking', !!speaking);
      if (speaking) setCallStatus(overlay, 'اعملي بيتكلم...');
    },
  });
  audioEngine.unlockAudio();

  // Start WebSocket and Microphone concurrently for zero perceived startup lag
  connectSocket();
  audioEngine.startMic().catch(() => {
    isMuted = true;
    updateMicUi();
    setCallStatus(overlay, 'المايك غير متاح — يمكنك الكتابة', true);
    overlay?.querySelector('#vc-text-form')?.classList.add('open');
  });

  startedAt = Date.now();
  timerInterval = setInterval(() => {
    const el = overlay?.querySelector('#vc-timer');
    if (el) el.textContent = formatCallSeconds((Date.now() - startedAt) / 1000);
  }, 1000);

  overlay.querySelector('#vc-mic-btn')?.addEventListener('click', () => {
    isMuted = !isMuted;
    audioEngine?.setMuted(isMuted);
    updateMicUi();
    setCallStatus(overlay, isMuted ? 'المايك مكتوم' : 'جاهز — اتكلم الآن');
  });

  overlay.querySelector('#vc-text-toggle')?.addEventListener('click', () => {
    const form = overlay?.querySelector('#vc-text-form');
    form?.classList.toggle('open');
    if (form?.classList.contains('open')) {
      overlay?.querySelector('#vc-text-input')?.focus();
    }
  });

  overlay.querySelector('#vc-text-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const input = overlay?.querySelector('#vc-text-input');
    const txt = (input?.value || '').trim();
    if (!txt || !ws || ws.readyState !== WebSocket.OPEN) return;
    audioEngine?.interruptPlayback();
    ws.send(JSON.stringify({ type: 'text', text: txt }));
    appendCallCaption(overlay, 'user', txt);
    input.value = '';
  });

  overlay.querySelector('#vc-hangup-btn')?.addEventListener('click', () => closeVoiceCall());
}

export function initVoiceCallButton(btnId = 'open-voice-call-btn') {
  const btn = document.getElementById(btnId);
  if (!btn || btn.dataset.vcBound === '1') return;
  btn.dataset.vcBound = '1';
  btn.addEventListener('click', () => openVoiceCall());
}
