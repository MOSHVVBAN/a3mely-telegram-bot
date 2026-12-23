// Main controller for the A3MELY Live Study Room (AI Tutor Meeting).
// Orchestrates modal UI, WebSocket session, StudyAudioEngine, StudyBoardController, and end-of-call recap.
import { getApiBase, getSessionToken } from '../config.js';
import { showToast } from '../ui.js';
import { StudyAudioEngine } from './audio-engine.js';
import { StudyBoardController } from './board.js';

let overlayEl = null;
let ws = null;
let audioEngine = null;
let boardCtrl = null;
let timerId = null;
let startedAt = 0;
let currentMode = 'explain';
let currentTopic = '';
let isMuted = false;

function buildWsUrl(mode, topic) {
  const base = getApiBase().replace(/^http/i, 'ws');
  const params = new URLSearchParams({
    token: getSessionToken() || '',
    mode: mode || 'explain',
    topic: (topic || '').slice(0, 140),
  });
  return `${base}/api/web/study/live?${params.toString()}`;
}

function ensureModal() {
  if (overlayEl) return overlayEl;
  const el = document.createElement('div');
  el.className = 'study-room-overlay';
  el.id = 'study-room-overlay';
  el.innerHTML = `
    <div class="sr-header">
      <div class="sr-title-group">
        <span class="sr-live-dot" id="sr-live-dot"></span>
        <span class="sr-title" id="sr-title">غرفة المذاكرة اللايف</span>
        <span class="sr-timer" id="sr-timer">00:00</span>
      </div>
      <div class="sr-modes" id="sr-modes">
        <button type="button" class="sr-mode-btn active" data-mode="explain">شرح تفاعلي</button>
        <button type="button" class="sr-mode-btn" data-mode="quiz">امتحان شفوي</button>
        <button type="button" class="sr-mode-btn" data-mode="review">مراجعة سريعة</button>
      </div>
      <button type="button" class="sr-ctrl-btn danger" id="sr-end-btn">إنهاء والملخص</button>
    </div>

    <div class="sr-stage" id="sr-stage">
      <section class="sr-board-panel">
        <div class="sr-board-head">
          <span id="sr-board-label">السبورة / صفحة المحاضرة</span>
          <span>JPG / PNG / Screen</span>
        </div>
        <div class="sr-board-media" id="sr-board-media">
          <div class="sr-board-empty">
            ارفع صورة صفحة من المحاضرة أو اعمل مشاركة للشاشة، واعملي هيشوفها ويشرحلك منها خطوة بخطوة.
            <input type="text" class="sr-topic-input" id="sr-topic-input" placeholder="موضوع الجلسة (مثلاً: Algorithms - Lecture 3)" />
          </div>
        </div>
      </section>

      <section class="sr-tutor-panel">
        <div class="sr-orb-wrap">
          <div class="sr-orb" id="sr-orb"></div>
          <div class="sr-state-label" id="sr-state-label">جاهز نبدأ المذاكرة</div>
        </div>
        <div class="sr-captions" id="sr-captions"></div>
        <div class="sr-quick-text-row">
          <input type="text" id="sr-text-input" placeholder="أو اكتب سؤال سريع جوه الميتنج..." />
          <button type="button" id="sr-text-send">إرسال</button>
        </div>
      </section>
    </div>

    <div class="sr-controls" id="sr-controls">
      <button type="button" class="sr-ctrl-btn" id="sr-mic-btn">كتم المايك</button>
      <button type="button" class="sr-ctrl-btn" id="sr-screen-btn">مشاركة الشاشة</button>
      <button type="button" class="sr-ctrl-btn" id="sr-upload-btn">رفع صورة / سلايد</button>
      <input type="file" id="sr-file-input" accept="image/*" hidden />
    </div>
  `;
  document.body.appendChild(el);
  overlayEl = el;
  bindEvents(el);
  return el;
}

function setStatus(label, mode = 'active') {
  const txt = document.getElementById('sr-state-label');
  const dot = document.getElementById('sr-live-dot');
  const orb = document.getElementById('sr-orb');
  if (txt) txt.textContent = label;
  if (dot) {
    dot.classList.remove('active', 'speaking');
    if (mode === 'active') dot.classList.add('active');
    if (mode === 'speaking') dot.classList.add('speaking');
  }
  if (orb) {
    orb.classList.toggle('speaking', mode === 'speaking');
    orb.classList.toggle('muted', isMuted);
  }
}

function appendCaption(role, text, appendToLast = false) {
  const box = document.getElementById('sr-captions');
  if (!box || !text) return;
  if (appendToLast && box.lastElementChild?.dataset.role === role) {
    box.lastElementChild.textContent += text;
  } else {
    const line = document.createElement('div');
    line.className = `sr-cap-line ${role}`;
    line.dataset.role = role;
    line.textContent = text;
    box.appendChild(line);
  }
  box.scrollTop = box.scrollHeight;
}

function sendWs(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
  }
}

function startTimer() {
  startedAt = Date.now();
  clearInterval(timerId);
  const el = document.getElementById('sr-timer');
  timerId = setInterval(() => {
    if (!el) return;
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    const mm = String(Math.floor(sec / 60)).padStart(2, '0');
    const ss = String(sec % 60).padStart(2, '0');
    el.textContent = `${mm}:${ss}`;
  }, 1000);
}

function cleanupSession() {
  clearInterval(timerId);
  timerId = null;
  if (ws) {
    try {
      ws.close();
    } catch (_) {}
    ws = null;
  }
  audioEngine?.destroy();
  audioEngine = null;
  boardCtrl?.destroy();
}

function bindEvents(el) {
  el.querySelectorAll('.sr-mode-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      el.querySelectorAll('.sr-mode-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      currentMode = btn.dataset.mode || 'explain';
      if (ws && ws.readyState === WebSocket.OPEN) {
        sendWs({ type: 'text', text: `[تحويل وضع الجلسة إلى: ${btn.textContent}]` });
      }
    });
  });

  el.querySelector('#sr-mic-btn')?.addEventListener('click', (e) => {
    isMuted = !isMuted;
    audioEngine?.setMuted(isMuted);
    e.currentTarget.classList.toggle('muted', isMuted);
    e.currentTarget.textContent = isMuted ? 'تشغيل المايك' : 'كتم المايك';
    setStatus(isMuted ? 'المايك مكتوم' : 'اسمعك... اتكلم براحتك', isMuted ? 'idle' : 'active');
  });

  el.querySelector('#sr-screen-btn')?.addEventListener('click', async (e) => {
    try {
      const active = await boardCtrl?.toggleScreenShare();
      e.currentTarget.classList.toggle('active', Boolean(active));
      e.currentTarget.textContent = active ? 'إيقاف الشاشة' : 'مشاركة الشاشة';
    } catch (err) {
      showToast(err?.message || 'تعذر مشاركة الشاشة');
    }
  });

  const fileInput = el.querySelector('#sr-file-input');
  el.querySelector('#sr-upload-btn')?.addEventListener('click', () => fileInput?.click());
  fileInput?.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (file) boardCtrl?.showImageFile(file);
    fileInput.value = '';
  });

  const sendText = () => {
    const input = el.querySelector('#sr-text-input');
    const val = (input?.value || '').trim();
    if (!val) return;
    input.value = '';
    appendCaption('user', val);
    boardCtrl?.addTranscript('user', val);
    sendWs({ type: 'text', text: val });
  };
  el.querySelector('#sr-text-send')?.addEventListener('click', sendText);
  el.querySelector('#sr-text-input')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') sendText();
  });

  el.querySelector('#sr-end-btn')?.addEventListener('click', () => finishAndShowRecap());
}

async function finishAndShowRecap() {
  const transcript = boardCtrl?.getTranscriptText() || '';
  const topicInput = document.getElementById('sr-topic-input');
  const topic = (topicInput?.value || currentTopic || 'جلسة مذاكرة').trim();
  cleanupSession();

  const stage = document.getElementById('sr-stage');
  const controls = document.getElementById('sr-controls');
  if (controls) controls.style.display = 'none';
  if (stage && transcript.length >= 12) {
    stage.style.display = 'flex';
    stage.innerHTML = `<div class="sr-recap-box"><strong>جاري تجهيز ملخص الميتنج والكويز السريع...</strong></div>`;
    try {
      const resp = await fetch(`${getApiBase()}/api/web/study/recap`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${getSessionToken()}`,
        },
        body: JSON.stringify({ topic, mode: currentMode, transcript }),
      });
      const data = await resp.json();
      const text = data.recap || 'تم إنهاء الجلسة.';
      stage.innerHTML = `
        <div class="sr-recap-box">
          <h3 style="margin-top:0">ملخص جلسة المذاكرة</h3>
          <pre style="white-space:pre-wrap;font-family:inherit;margin:0">${text.replace(/</g, '&lt;')}</pre>
          <div class="sr-recap-actions">
            <button type="button" class="sr-ctrl-btn" id="sr-copy-recap">نسخ الملخص</button>
            <button type="button" class="sr-ctrl-btn active" id="sr-close-overlay">إغلاق</button>
          </div>
        </div>
      `;
      stage.querySelector('#sr-copy-recap')?.addEventListener('click', () => {
        navigator.clipboard?.writeText(text).catch(() => {});
        showToast('تم نسخ ملخص الجلسة');
      });
      stage.querySelector('#sr-close-overlay')?.addEventListener('click', closeStudyRoom);
      return;
    } catch (_) {
      showToast('تعذر تجهيز الملخص حالياً');
    }
  }
  closeStudyRoom();
}

export function closeStudyRoom() {
  cleanupSession();
  if (overlayEl) {
    overlayEl.classList.remove('open');
    overlayEl.remove();
    overlayEl = null;
  }
}

export async function openStudyRoom({ mode = 'explain', topic = '' } = {}) {
  if (!getSessionToken()) {
    showToast('سجّل أو ابدأ الجلسة الأول عشان تفتح غرفة المذاكرة');
    return;
  }
  currentMode = mode;
  currentTopic = topic;
  isMuted = false;

  const el = ensureModal();
  el.classList.add('open');
  const titleEl = el.querySelector('#sr-title');
  if (titleEl) titleEl.textContent = topic ? `مذاكرة: ${topic}` : 'غرفة المذاكرة اللايف';

  boardCtrl = new StudyBoardController({
    mediaContainerEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onImageFrame: (base64, mime) => sendWs({ type: 'image', data: base64, mime }),
  });

  const orbEl = el.querySelector('#sr-orb');
  audioEngine = new StudyAudioEngine({
    onPcmChunk: (b64) => sendWs({ type: 'audio', data: b64 }),
    onLevel: (rms) => {
      if (!orbEl) return;
      const scale = 1 + Math.min(0.28, rms * 2.1);
      orbEl.style.transform = `scale(${scale.toFixed(3)})`;
    },
    onSpeakingChange: (speaking) => {
      setStatus(speaking ? 'اعملي بيشرح...' : 'اسمعك... اتكلم براحتك', speaking ? 'speaking' : 'active');
    },
  });

  setStatus('جاري الاتصال بغرفة المذاكرة...', 'idle');
  try {
    ws = new WebSocket(buildWsUrl(currentMode, currentTopic));
  } catch (_) {
    setStatus('تعذر فتح الاتصال الصوتي', 'idle');
    return;
  }

  ws.onmessage = async (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (_) {
      return;
    }
    if (msg.type === 'ready') {
      startTimer();
      try {
        await audioEngine.startMic();
        setStatus('متصل — ابدأ اتكلم أو ارفع صفحة المحاضرة', 'active');
      } catch (_) {
        setStatus('متصل بدون مايك (اسمح بالمايك أو اكتب سؤالك)', 'active');
      }
      return;
    }
    if (msg.type === 'audio' && msg.data) {
      audioEngine?.playPcmBase64(msg.data);
    } else if (msg.type === 'text' && msg.text) {
      appendCaption('tutor', msg.text, true);
      boardCtrl?.addTranscript('tutor', msg.text);
    } else if (msg.type === 'interrupted') {
      audioEngine?.interruptPlayback();
      setStatus('وقفت — قوللي إيه سؤالك', 'active');
    } else if (msg.type === 'timeout') {
      showToast(msg.message || 'انتهى وقت الجلسة');
      finishAndShowRecap();
    } else if (msg.type === 'error') {
      showToast(msg.message || 'مشكلة في الاتصال الصوتي');
      setStatus(msg.message || 'انقطع الاتصال', 'idle');
    }
  };

  ws.onerror = () => {
    setStatus('تعذر الاتصال بغرفة المذاكرة حالياً', 'idle');
  };
}

export function initStudyRoomButton(btnId = 'open-study-room-btn') {
  const btn = document.getElementById(btnId);
  if (btn) btn.addEventListener('click', () => openStudyRoom());
}
