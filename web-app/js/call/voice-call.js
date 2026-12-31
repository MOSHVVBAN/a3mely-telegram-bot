// Floating "Talk or type" Voice Call controller (non-blocking HUD over the app).
// Reuses StudyAudioEngine for 16kHz PCM mic capture + 24kHz gapless playback + instant barge-in.
import { ensureSessionToken } from '../api.js';
import { getSessionToken, getUserName, getWsBase } from '../config.js';
import { StudyAudioEngine } from '../study/audio-engine.js';
import { setConnectionStatus, showToast } from '../ui.js';
import { executeVoiceCallAction } from './call-actions.js';
import { VoiceCallTracer } from './voice-trace.js';
import {
  appendCallCaption,
  buildVoiceCallHtml,
  buildVoiceCallWsUrl,
  finishCallCaptionTurn,
  setCallStatus,
  showCallFeedback,
  updateWaveBars,
} from './call-template.js';

let overlay = null, ws = null, audioEngine = null, tracer = null;
let isMuted = false, callMode = 'drive', isClosing = false, isReady = false, usingNativeMic = false;
let reconnectAttempts = 0, aiSpeakingUntil = 0;
let pingInterval = null, runningWatchdog = null, pillResizeObserver = null;
let aiTurnText = '', pendingCallText = '';
let onOnlineHandler = null, onOfflineHandler = null, onResumeMicHandler = null;
const SILENT_TEXT_REPLY = true;

function stopPing() {
  if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
  if (runningWatchdog) { clearTimeout(runningWatchdog); runningWatchdog = null; }
}
function armRunningWatchdog(ms = 18000) {
  if (runningWatchdog) clearTimeout(runningWatchdog);
  runningWatchdog = setTimeout(() => {
    runningWatchdog = null;
    const bar = overlay?.querySelector('#vc-pill-bar');
    if (bar?.classList.contains('is-running')) {
      bar.classList.remove('is-running');
      setCallStatus(overlay, isMuted ? 'المايك مكتوم' : '');
    }
  }, ms);
}
function clearRunningWatchdog() {
  if (runningWatchdog) { clearTimeout(runningWatchdog); runningWatchdog = null; }
}

function updateMicUi() {
  const btn = overlay?.querySelector('#vc-mic-btn');
  if (!btn) return;
  btn.classList.toggle('is-muted', isMuted);
  btn.title = isMuted ? 'تشغيل المايك' : 'كتم المايك';
}
function syncDesktopPillHeight() {
  if (!overlay || !window.pywebview?.api?.resize_call_pill) return;
  requestAnimationFrame(() => {
    if (!overlay) return;
    try { window.pywebview.api.resize_call_pill(Math.ceil(Math.max(overlay.scrollHeight, overlay.getBoundingClientRect().height)) + 22); } catch (_) {}
  });
}

function connectSocket() {
  if (!overlay || isClosing) return;
  const token = getSessionToken();
  if (!token) {
    setCallStatus(overlay, 'يرجى تسجيل الدخول أولاً', true);
    return;
  }
  isReady = false;
  setCallStatus(overlay, reconnectAttempts > 0 ? 'جاري إعادة الاتصال...' : 'جاري الاتصال...');

  let socket;
  try {
    socket = new WebSocket(buildVoiceCallWsUrl(getWsBase(), token, getUserName(), callMode));
    ws = socket;
  } catch (_) {
    setCallStatus(overlay, 'تعذر فتح الاتصال الصوتي', true);
    return;
  }

  socket.onopen = () => {
    if (socket !== ws) return;
    reconnectAttempts = 0;
    setConnectionStatus(true);
    stopPing();
    pingInterval = setInterval(() => {
      if (ws === socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'ping' }));
      }
    }, 20000);
  };

  socket.onmessage = (ev) => {
    if (socket !== ws) return;
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    const bar = overlay?.querySelector('#vc-pill-bar');

    if (msg.type === 'ready') {
      isReady = true;
      setConnectionStatus(true);
      clearRunningWatchdog();
      bar?.classList.remove('is-running');
      setCallStatus(overlay, isMuted ? 'المايك مكتوم' : 'بيسمعك...');
      if (!isMuted && !usingNativeMic) audioEngine?.ensureMicAlive?.();
      if (pendingCallText && ws && ws.readyState === WebSocket.OPEN) {
        const queued = pendingCallText;
        pendingCallText = '';
        overlay?.querySelector('#vc-pill-bar')?.classList.add('is-running');
        setCallStatus(overlay, 'جاري التنفيذ...');
        const tid = tracer?.startTurn({ source: 'text', vadMs: 0, notifyServer: false }) || '';
        ws.send(JSON.stringify({ type: 'text', text: queued, trace_id: tid }));
      }
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'audio' && msg.data) {
      bar?.classList.remove('is-running');
      tracer?.onAudioOrReply();
      if (!SILENT_TEXT_REPLY) {
        const approxBytes = Math.floor((String(msg.data).length * 3) / 4);
        const chunkMs = Math.max(80, Math.round((approxBytes / 48000) * 1000));
        aiSpeakingUntil = Math.max(aiSpeakingUntil, Date.now()) + chunkMs;
        audioEngine?.playPcmBase64(msg.data);
      }
      return;
    }
    if (msg.type === 'interrupted') {
      aiSpeakingUntil = 0;
      aiTurnText = '';
      audioEngine?.interruptPlayback();
      setCallStatus(overlay, 'بيسمعك...');
      return;
    }
    if (msg.type === 'user_transcript' && msg.text) {
      tracer?.onUserTranscript();
      appendCallCaption(overlay, 'user', msg.text);
      return;
    }
    if (msg.type === 'ai_transcript' && msg.text) {
      tracer?.onAudioOrReply();
      const piece = String(msg.text || '');
      const needsSp = aiTurnText && !/[\s\n]$/.test(aiTurnText) && !/^[\s.,،؟!]/.test(piece);
      aiTurnText = (aiTurnText + (needsSp ? ' ' : '') + piece).trim();
      showCallFeedback(overlay, aiTurnText, false);
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'tools_running') {
      tracer?.onToolsRunning(msg.names);
      bar?.classList.add('is-running');
      setCallStatus(overlay, 'جاري التنفيذ...');
      armRunningWatchdog(22000);
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'tools_done') {
      clearRunningWatchdog();
      aiSpeakingUntil = 0;
      bar?.classList.remove('is-running');
      setCallStatus(overlay, isMuted ? 'المايك مكتوم' : '');
      if (!isMuted && !usingNativeMic) audioEngine?.ensureMicAlive?.();
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'call_progress') {
      const txt = String(msg.text || '').trim();
      if (txt) {
        bar?.classList.add('is-running');
        setCallStatus(overlay, txt.slice(0, 42));
        armRunningWatchdog(22000);
      } else {
        clearRunningWatchdog();
        bar?.classList.remove('is-running');
        setCallStatus(overlay, isMuted ? 'المايك مكتوم' : '');
      }
      return;
    }
    if (msg.type === 'call_action') {
      if (msg.exec_id) tracer?.onLocalActionReceived(msg.exec_id);
      executeVoiceCallAction(overlay, msg, (execId, ok, message, data) => {
        const execMs = tracer?.onLocalActionFinished(execId) || 0;
        if (!ok && message) showCallFeedback(overlay, message, true);
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'local_exec_result', exec_id: execId, ok, message, data: data || {}, exec_ms: execMs, trace_id: tracer?.getActiveTraceId() || '' }));
        }
      });
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'call_feedback' && msg.message) {
      tracer?.onAudioOrReply();
      showCallFeedback(overlay, msg.message, !msg.ok);
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'trace_summary') {
      tracer?.onServerSummary(msg);
      return;
    }
    if (msg.type === 'turn_complete') {
      tracer?.onTurnCompleteFallback();
      clearRunningWatchdog();
      aiSpeakingUntil = 0;
      bar?.classList.remove('is-running');
      finishCallCaptionTurn(overlay);
      if (aiTurnText) {
        showCallFeedback(overlay, aiTurnText, false);
        aiTurnText = '';
      }
      setCallStatus(overlay, isMuted ? 'المايك مكتوم' : '');
      if (!isMuted && !usingNativeMic) audioEngine?.ensureMicAlive?.();
      syncDesktopPillHeight();
      return;
    }
    if (msg.type === 'error') {
      bar?.classList.remove('is-running');
      setCallStatus(overlay, msg.message || 'حدث خطأ مؤقت', true);
    }
  };

  socket.onclose = () => {
    if (socket !== ws) return;
    ws = null;
    isReady = false;
    if (isClosing || !overlay) return;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      setCallStatus(overlay, 'في انتظار عودة الإنترنت...', true);
      return;
    }
    if (reconnectAttempts < 5) {
      reconnectAttempts += 1;
      setTimeout(() => connectSocket(), Math.min(4000, 500 * reconnectAttempts));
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
  isReady = false;
  stopPing();
  try {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'stop' }));
    ws?.close();
  } catch (_) {}
  ws = null;
  try { window.pywebview?.api?.stop_native_mic?.(); } catch (_) {}
  usingNativeMic = false;
  delete window.__a3melyOnNativeMic;
  try { audioEngine?.destroy(); } catch (_) {}
  audioEngine = null;
  tracer?.reset();
  tracer = null;
  try { pillResizeObserver?.disconnect(); } catch (_) {}
  pillResizeObserver = null;
  if (onOnlineHandler) { window.removeEventListener('online', onOnlineHandler); onOnlineHandler = null; }
  if (onOfflineHandler) { window.removeEventListener('offline', onOfflineHandler); onOfflineHandler = null; }
  if (onResumeMicHandler) {
    document.removeEventListener('visibilitychange', onResumeMicHandler);
    window.removeEventListener('focus', onResumeMicHandler);
    onResumeMicHandler = null;
  }
  pendingCallText = '';
  overlay?.remove();
  overlay = null;
  delete window.__a3melyCallText;
  delete window.__a3melyCallStop;
  delete window.__a3melyCallToggleMute;
  document.documentElement.classList.remove('desktop-pill-mode');
  document.body.classList.remove('desktop-pill-mode');
  try {
    window.pywebview?.api?.set_call_mode?.(false);
    window.A3melyAndroid?.setCallMode?.(false);
  } catch (_) {}
}

async function openVoiceCall() {
  if (overlay) { closeVoiceCall(); return; }
  if (!getSessionToken()) { try { await ensureSessionToken(); } catch (_) {} }
  if (!getSessionToken()) { showToast('سجّل دخولك أولاً لبدء الأوامر الصوتية'); return; }

  isClosing = false; isMuted = false; isReady = false; callMode = 'drive'; usingNativeMic = false;
  let micReady = false; reconnectAttempts = 0;

  overlay = document.createElement('div');
  overlay.className = 'vc-overlay';
  overlay.id = 'vc-overlay';
  overlay.innerHTML = buildVoiceCallHtml();
  document.body.appendChild(overlay);

  // Inside A3MELY Desktop App: morph the native window into a transparent Always-On-Top floating pill over ALL apps!
  if (window.pywebview?.api?.set_call_mode) {
    document.documentElement.classList.add('desktop-pill-mode');
    document.body.classList.add('desktop-pill-mode');
    try {
      window.pywebview.api.set_call_mode(true);
    } catch (_) {}
    if (typeof ResizeObserver !== 'undefined') {
      pillResizeObserver = new ResizeObserver(() => syncDesktopPillHeight());
      pillResizeObserver.observe(overlay);
    }
    syncDesktopPillHeight();
  } else if (window.A3melyAndroid?.setCallMode) {
    try { window.A3melyAndroid.setCallMode(true); } catch (_) {}
  }

  tracer = new VoiceCallTracer((payload) => {
    if (ws && ws.readyState === WebSocket.OPEN && isReady) ws.send(JSON.stringify(payload));
  });
  audioEngine = new StudyAudioEngine({
    silenceGate: true,
    onPcmChunk: (b64) => {
      if (ws && ws.readyState === WebSocket.OPEN && isReady && !isMuted) {
        ws.send(JSON.stringify({ type: 'audio', data: b64 }));
      }
    },
    onLevel: (rms) => updateWaveBars(overlay, rms),
    onSpeechEnd: (vadMs) => tracer?.startTurn({ source: 'voice', vadMs, notifyServer: true }),
    onSpeakingChange: (speaking) => {
      overlay?.querySelector('#vc-pill-bar')?.classList.toggle('is-speaking', !!speaking);
    },
  });
  audioEngine.unlockAudio();

  connectSocket();
  onOnlineHandler = () => {
    if (isClosing || !overlay || (ws && ws.readyState === WebSocket.OPEN)) return;
    reconnectAttempts = 0; setCallStatus(overlay, 'عاد الإنترنت — جاري الاتصال...'); connectSocket();
  };
  onOfflineHandler = () => { if (!isClosing && overlay) setCallStatus(overlay, 'في انتظار عودة الإنترنت...', true); };
  window.addEventListener('online', onOnlineHandler);
  window.addEventListener('offline', onOfflineHandler);
  onResumeMicHandler = () => {
    if (isClosing || !overlay || isMuted || document.visibilityState === 'hidden') return;
    if (!usingNativeMic) audioEngine?.ensureMicAlive?.();
  };
  document.addEventListener('visibilitychange', onResumeMicHandler);
  window.addEventListener('focus', onResumeMicHandler);
  const tryStartMic = async () => {
    // Primary: Chromium/WebView2 WebRTC getUserMedia (full hardware AEC, noise suppression, AGC — same as Chrome/Edge!)
    try {
      await audioEngine.startMic();
      usingNativeMic = false;
      micReady = true;
      isMuted = false;
      updateMicUi();
      setCallStatus(overlay, '');
      return;
    } catch (webErr) {
      // Fallback inside Desktop App: Native Rust WASAPI mic if WebView2 getUserMedia is blocked
      if (window.pywebview?.api?.start_native_mic) {
        window.__a3melyOnNativeMic = (chunk) => {
          if (!chunk || isClosing) return;
          if (chunk.err) {
            micReady = false;
            usingNativeMic = false;
            isMuted = true;
            updateMicUi();
            setCallStatus(overlay, String(chunk.err), true);
            return;
          }
          if (isMuted) return;
          const rms = Number(chunk.rms || 0);
          if (Date.now() < aiSpeakingUntil + 220 && rms < 0.24) {
            updateWaveBars(overlay, 0);
            return;
          }
          updateWaveBars(overlay, rms);
          tracer?.onNativeMicRms(rms);
          if (chunk.b64 && isReady && ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'audio', data: chunk.b64 }));
          }
        };
        try {
          const res = await window.pywebview.api.start_native_mic();
          if (res?.ok) {
            usingNativeMic = true;
            micReady = true;
            isMuted = false;
            updateMicUi();
            setCallStatus(overlay, '');
            return;
          }
        } catch (_) {}
        delete window.__a3melyOnNativeMic;
        usingNativeMic = false;
      }
      micReady = false;
      isMuted = true;
      updateMicUi();
      const reason = webErr?.name === 'NotAllowedError'
        ? 'اسمح بالمايك من إعدادات الخصوصية في ويندوز'
        : (webErr?.name === 'NotFoundError' ? 'لا يوجد مايك متصل بالجهاز' : 'اضغط على أيقونة الصوت لتفعيل المايك');
      setCallStatus(overlay, reason, true);
    }
  };
  tryStartMic();

  const pillStack = overlay.querySelector('#vc-pill-bar');
  let didDrag = false;
  if (pillStack && !window.pywebview?.api?.set_call_mode) {
    let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
    pillStack.addEventListener('pointerdown', (e) => {
      if (e.target.closest('input, #vc-hangup-btn, #vc-mode-btn')) return;
      dragging = true; didDrag = false; sx = e.clientX; sy = e.clientY;
      const rect = overlay.getBoundingClientRect(); ox = rect.left; oy = rect.top;
      pillStack.setPointerCapture?.(e.pointerId);
    });
    pillStack.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - sx, dy = e.clientY - sy;
      if (Math.hypot(dx, dy) > 6) didDrag = true;
      if (!didDrag) return;
      overlay.style.left = `${Math.max(8, Math.min(window.innerWidth - 60, ox + dx))}px`;
      overlay.style.top = `${Math.max(8, Math.min(window.innerHeight - 60, oy + dy))}px`;
      overlay.style.transform = 'none';
    });
    const endDrag = () => { dragging = false; };
    pillStack.addEventListener('pointerup', endDrag);
    pillStack.addEventListener('pointercancel', endDrag);
  }
  overlay.querySelector('#vc-mode-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    callMode = callMode === 'drive' ? 'guide' : 'drive';
    const btn = e.currentTarget;
    btn.textContent = callMode === 'guide' ? 'وجّهني' : 'نفّذ';
    btn.classList.toggle('is-guide', callMode === 'guide');
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'set_mode', mode: callMode }));
    showCallFeedback(overlay, callMode === 'guide' ? 'وضع وجّهني: سأشرح لك بدون لمس الجهاز' : 'وضع نفّذ: التحكم التلقائي مفعّل', false);
  });
  overlay.querySelector('#vc-mic-btn')?.addEventListener('click', () => {
    if (didDrag) { didDrag = false; return; }
    if (pillStack?.classList.contains('is-mini')) { pillStack.classList.remove('is-mini'); syncDesktopPillHeight(); return; }
    if (!micReady) { tryStartMic(); return; }
    isMuted = !isMuted;
    if (usingNativeMic) {
      window.pywebview?.api?.set_native_mic_muted?.(isMuted);
    } else {
      audioEngine?.setMuted(isMuted);
    }
    updateMicUi();
    setCallStatus(overlay, isMuted ? 'المايك مكتوم' : '');
  });

  const sendCallText = (txt) => {
    const clean = String(txt || '').trim();
    if (!clean) return;
    if (!ws || ws.readyState !== WebSocket.OPEN || !isReady) {
      pendingCallText = clean;
      setCallStatus(overlay, !ws || ws.readyState !== WebSocket.OPEN ? 'جاري الاتصال لإرسال الأمر...' : 'جاري تجهيز الاتصال...');
      if ((!ws || ws.readyState > WebSocket.OPEN) && (typeof navigator === 'undefined' || navigator.onLine !== false)) {
        reconnectAttempts = 0;
        connectSocket();
      }
      return;
    }
    audioEngine?.interruptPlayback();
    overlay?.querySelector('#vc-pill-bar')?.classList.add('is-running');
    setCallStatus(overlay, 'جاري التنفيذ...');
    armRunningWatchdog(18000);
    const traceId = tracer?.startTurn({ source: 'text', vadMs: 0, notifyServer: false }) || '';
    ws.send(JSON.stringify({ type: 'text', text: clean, trace_id: traceId }));
    appendCallCaption(overlay, 'user', clean);
    syncDesktopPillHeight();
  };

  window.__a3melyCallText = (txt) => sendCallText(txt);
  window.__a3melyCallStop = () => closeVoiceCall();
  window.__a3melyCallToggleMute = () => {
    if (!micReady) { tryStartMic(); return; }
    isMuted = !isMuted;
    if (usingNativeMic) window.pywebview?.api?.set_native_mic_muted?.(isMuted);
    else audioEngine?.setMuted(isMuted);
    updateMicUi();
  };

  overlay.querySelector('#vc-text-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const input = overlay?.querySelector('#vc-text-input');
    sendCallText(input?.value || '');
    if (input) input.value = '';
  });

  overlay.querySelector('#vc-hangup-btn')?.addEventListener('click', () => closeVoiceCall());
}

export function initVoiceCallButton(btnId = 'open-voice-call-btn') {
  const btn = document.getElementById(btnId);
  if (!btn || btn.dataset.vcBound === '1') return;
  btn.dataset.vcBound = '1';
  btn.addEventListener('click', () => openVoiceCall());
  window.addEventListener('pagehide', () => { if (overlay) closeVoiceCall(); });
}
