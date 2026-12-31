// Main controller for the A3MELY Live Meeting Room (Google Meet / Zoom / Webex style).
// Orchestrates participant tiles, screen/slide presentation, collapsible chat drawer,
// circular bottom dock, StudyAudioEngine, StudyBoardController, and end-of-call recap.
import { ensureSessionToken } from '../api.js';
import { getSessionToken, getUserName, getWsBase } from '../config.js';
import { applyFeatureFlagsToDom } from '../telemetry.js';
import { showToast } from '../ui.js';
import { StudyAudioEngine } from './audio-engine.js';
import { StudyBoardController } from './board.js';
import { captureAnnotatedBoardDataUrl } from './board-export.js';
import { StudyCameraFeed } from './camera-feed.js';
import { StudyCanvasBoard } from './canvas-board.js';
import { StudyIdleGuard } from './idle-guard.js';
import { StudyLaserPointer } from './laser-pointer.js';
import { createModeMenuController, getModeLabel } from './mode-menu.js';
import { StudyPdfViewer } from './pdf-viewer.js';
import { bindStudyRoomEvents, dispatchStudyServerMessage } from './room-events.js';
import { runStudyRecapFlow } from './room-recap.js';
import {
  appendRoomCaption as appendCaption,
  buildStudyRoomHtml,
  buildStudyWsUrl,
  formatTimerSeconds,
  markRoomPresenting as markPresenting,
  setRoomStatus as setStatus,
  switchRoomSideTab,
  syncRoomPresentationButtons,
} from './room-template.js';
import { StudyWhiteboard } from './whiteboard.js';

let overlayEl = null, ws = null, audioEngine = null, boardCtrl = null, cameraFeed = null;
let canvasBoard = null, idleGuard = null, laserPointer = null, modeMenuCtrl = null, pdfViewer = null;
let whiteboard = null, micStartPromise = null, keydownHandler = null, currentFallbackAudio = null;
let timerId = null, pingTimerId = null, greetTimerId = null, reconnectTimerId = null, userSpeakingTimer = null;
let isClosingManually = false, isSessionReady = false, hasGreeted = false, isMuted = true, micStarted = false;
let reconnectAttempts = 0, startedAt = 0;
let activePresentation = 'none'; // none | screen | camera | pdf | image | notebook
let currentMode = 'explain', currentTopic = '';

function stopFallbackAudio({ resetStatus = false } = {}) {
  if (!currentFallbackAudio) return;
  try {
    currentFallbackAudio.onended = currentFallbackAudio.onerror = null;
    currentFallbackAudio.pause();
    currentFallbackAudio.src = '';
  } catch (_) {}
  currentFallbackAudio = null;
  if (resetStatus && ws && ws.readyState === WebSocket.OPEN) setStatus('متصل الآن', 'live');
}

function ensureModal() {
  if (overlayEl) return overlayEl;
  const el = document.createElement('div');
  el.className = 'study-room-overlay';
  el.id = 'study-room-overlay';
  el.innerHTML = buildStudyRoomHtml(getUserName());
  document.body.appendChild(el);
  overlayEl = el;
  bindEvents(el);
  applyFeatureFlagsToDom();
  return el;
}

function sendWs(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
    return true;
  }
  if (payload?.type === 'text' && !isClosingManually) {
    showToast('الاتصال اتقطع — اضغط إعادة المحاولة');
  }
  return false;
}

function startTimer() {
  if (!startedAt) startedAt = Date.now();
  clearInterval(timerId);
  const el = document.getElementById('sr-timer');
  timerId = setInterval(() => {
    if (el) el.textContent = formatTimerSeconds(Math.floor((Date.now() - startedAt) / 1000));
  }, 1000);
}

function cleanupSession() {
  isClosingManually = true;
  isSessionReady = false;
  startedAt = 0;
  stopFallbackAudio();
  reconnectAttempts = 0;
  clearTimeout(reconnectTimerId); reconnectTimerId = null;
  clearInterval(timerId); timerId = null;
  clearInterval(pingTimerId); pingTimerId = null;
  clearTimeout(greetTimerId); greetTimerId = null;
  clearTimeout(userSpeakingTimer); userSpeakingTimer = null;
  hasGreeted = false;
  activePresentation = 'none';
  idleGuard?.stop(); idleGuard = null;
  modeMenuCtrl?.destroy(); modeMenuCtrl = null;
  micStartPromise = null; micStarted = false; isMuted = true;
  if (keydownHandler) { document.removeEventListener('keydown', keydownHandler); keydownHandler = null; }
  if (ws) { try { ws.close(); } catch (_) {} ws = null; }
  audioEngine?.destroy(); audioEngine = null;
  pdfViewer?.destroy(); pdfViewer = null;
  cameraFeed?.stop(); cameraFeed = null;
  laserPointer?.destroy(); laserPointer = null;
  canvasBoard?.destroy(); canvasBoard = null;
  boardCtrl?.destroy();
}

const switchSideTab = (tabName) => switchRoomSideTab(overlayEl, tabName);
const syncPresentationButtons = (mode) => syncRoomPresentationButtons(overlayEl, mode);

function closePresentation({ notify = false } = {}) {
  const prev = activePresentation;
  activePresentation = 'none';
  sendWs({ type: 'clear_media' });
  const presentArea = document.getElementById('sr-present-area');
  const media = document.getElementById('sr-board-media');
  pdfViewer?.destroy();
  cameraFeed?.stop();
  boardCtrl?.stopScreenShare();
  canvasBoard?.clear();
  if (media) media.innerHTML = '';
  presentArea?.classList.remove('notebook-bg');
  syncPresentationButtons('none');
  markPresenting(false);
  if (notify && prev === 'screen') sendWs({ type: 'text', text: '[الطالب أوقف مشاركة الشاشة]' });
}

function preparePresentationSlot(nextMode, labelText = '') {
  pdfViewer?.destroy();
  cameraFeed?.stop();
  boardCtrl?.stopScreenShare();
  canvasBoard?.clear();
  const presentArea = document.getElementById('sr-present-area');
  const media = document.getElementById('sr-board-media');
  const label = document.getElementById('sr-board-label');
  if (media) media.innerHTML = '';
  presentArea?.classList.toggle('notebook-bg', nextMode === 'notebook');
  if (label && labelText) label.textContent = labelText;
  activePresentation = nextMode;
  syncPresentationButtons(nextMode);
  markPresenting(nextMode !== 'none');
}

function openBlankNotebookBoard() {
  preparePresentationSlot('notebook', 'سبورة الكتابة والرسم');
  idleGuard?.touch();
}

function hasStudentSpoken() {
  return (boardCtrl?.transcript || []).some((m) => m.role === 'user' && String(m.text || '').trim().length >= 2);
}

function bindEvents(el) {
  bindStudyRoomEvents(el, {
    switchSideTab,
    canGenerateRecap: () => Boolean(hasStudentSpoken() && (boardCtrl?.getTranscriptText?.()?.length || 0) >= 180),
    getWhiteboard: () => whiteboard,
    getCameraFeed: () => cameraFeed,
    getBoardCtrl: () => boardCtrl,
    getPdfViewer: () => pdfViewer,
    getActivePresentation: () => activePresentation,
    preparePresentationSlot,
    closePresentation,
    openBlankNotebookBoard,
    sendWs,
    touchIdle: () => idleGuard?.touch(),
    toggleMuted: async () => {
      if (isMuted) {
        if (!isSessionReady) {
          showToast('ثانية واحدة لحد ما المكالمة تتصل...');
          return true;
        }
        if (!micStarted && audioEngine) {
          try {
            if (!micStartPromise) micStartPromise = audioEngine.startMic();
            await micStartPromise;
            micStarted = true;
          } catch (_) {
            micStartPromise = null;
            showToast('تعذر تشغيل المايك — اسمح بالإذن من المتصفح');
            return true;
          }
        }
        isMuted = false;
        audioEngine?.unlockAudio?.();
        audioEngine?.setMuted(false);
        setStatus('متصل الآن', 'live');
        return false;
      }
      isMuted = true;
      audioEngine?.setMuted(true);
      return true;
    },
    clearUserSpeakingUi: () => clearTimeout(userSpeakingTimer),
    setKeydownHandler: (fn) => { keydownHandler = fn; },
    onSendText: (val) => {
      appendCaption('user', val);
      boardCtrl?.addTranscript('user', val);
      idleGuard?.touch();
      audioEngine?.unlockAudio?.();
      stopFallbackAudio({ resetStatus: true });
      audioEngine?.interruptPlayback?.();
      sendWs({ type: 'text', text: val });
    },
    onRetry: () => {
      reconnectAttempts = 0;
      clearTimeout(reconnectTimerId);
      reconnectTimerId = null;
      audioEngine.unlockAudio();
  connectLive();
    },
    onEndSession: finishAndShowRecap,
    onQuickExit: closeStudyRoom,
  });
}

function playFallbackMp3(b64Data, mime) {
  try {
    stopFallbackAudio();
    audioEngine?.interruptPlayback?.();
    const a = new Audio(`data:${mime};base64,${b64Data}`);
    currentFallbackAudio = a;
    setStatus('يتحدث الآن', 'speaking');
    const done = () => {
      if (currentFallbackAudio === a) { currentFallbackAudio = null; setStatus('متصل الآن', 'live'); }
    };
    a.onended = done;
    a.onerror = done;
    a.play().catch(done);
  } catch (_) {}
}

function handleServerMessage(msg) {
  dispatchStudyServerMessage(msg, {
    stopFallbackAudio,
    playFallbackMp3,
    getAudioEngine: () => audioEngine,
    getLaserPointer: () => laserPointer,
    getCanvasBoard: () => canvasBoard,
    getBoardCtrl: () => boardCtrl,
    getPdfViewer: () => pdfViewer,
    hasMedia: () => Boolean(overlayEl?.querySelector('#sr-present-area')?.classList.contains('has-media')),
    openBlankNotebookBoard,
    onWhiteboardItem: (item) => {
      whiteboard?.addItem(item);
      const panelOpen = overlayEl?.querySelector('#sr-side-panel')?.classList.contains('open');
      const wbActive = overlayEl?.querySelector('.sr-side-tab[data-tab="whiteboard"]')?.classList.contains('active');
      if (!panelOpen || !wbActive) overlayEl?.querySelector('#sr-wb-btn')?.classList.add('has-unread');
    },
    appendCaption,
    touchIdle: () => idleGuard?.touch(),
    setStatus,
    onEndSession: finishAndShowRecap,
    onQuickExit: closeStudyRoom,
  });
}

function connectLive() {
  isClosingManually = false;
  isSessionReady = false;
  clearInterval(pingTimerId);
  pingTimerId = null;
  if (ws) {
    const oldWs = ws;
    ws = null;
    oldWs.onmessage = oldWs.onerror = oldWs.onclose = null;
    try { oldWs.close(); } catch (_) {}
  }
  setStatus('جاري الانضمام للمكالمة...', 'connecting');

  let socket;
  try {
    socket = new WebSocket(buildStudyWsUrl(getWsBase(), getSessionToken(), currentMode, currentTopic));
    ws = socket;
  } catch (_) {
    setStatus('تعذر الاتصال بغرفة المذاكرة حالياً', 'err');
    return;
  }

  socket.onmessage = async (event) => {
    if (socket !== ws) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch (_) { return; }
    if (msg.type === 'ready') {
      isSessionReady = true;
      reconnectAttempts = 0;
      clearTimeout(reconnectTimerId);
      reconnectTimerId = null;
      startTimer();
      idleGuard?.start();
      clearInterval(pingTimerId);
      pingTimerId = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'ping' }));
      }, 20_000);
      setStatus('متصل الآن', 'live');
      if (!hasGreeted) {
        hasGreeted = true;
        clearTimeout(greetTimerId);
        greetTimerId = setTimeout(() => {
          if (!ws || ws.readyState !== WebSocket.OPEN) return;
          const topicHint = currentTopic ? ` وموضوع الجلسة "${currentTopic}"` : '';
          sendWs({
            type: 'text',
            text: `[المكالمة بدأت للتو${topicHint} في وضع "${getModeLabel(currentMode)}" — ابادر أنت بالكلام فوراً: سلّم على الطالب بود وبطبيعية في جملة قصيرة أو جملتين واسأله تحب نبدأ بإيه النهارده]`,
          });
        }, 450);
      } else if (activePresentation === 'pdf') {
        pdfViewer?.resendCurrentPage?.();
      } else if (activePresentation === 'camera') {
        cameraFeed?.resendCurrentFrame?.();
      } else if (activePresentation !== 'none') {
        boardCtrl?.resendCurrentFrame?.();
      }
      return;
    }
    handleServerMessage(msg);
  };

  socket.onerror = () => { if (socket === ws) setStatus('تعذر الاتصال بغرفة المذاكرة حالياً', 'err'); };
  socket.onclose = (ev) => {
    if (socket !== ws) return;
    isSessionReady = false;
    clearInterval(pingTimerId);
    pingTimerId = null;
    if (isClosingManually) return;
    if (reconnectAttempts < 3) {
      reconnectAttempts += 1;
      setStatus(`جاري إعادة الاتصال تلقائياً (${reconnectAttempts}/3)...`, 'connecting');
      clearTimeout(reconnectTimerId);
      reconnectTimerId = setTimeout(() => { if (!isClosingManually) connectLive(); }, 1200 * reconnectAttempts);
      return;
    }
    setStatus(`انقطع الاتصال بغرفة المذاكرة${ev?.code ? ` (${ev.code})` : ''} — اضغط إعادة المحاولة`, 'err');
  };
}

async function finishAndShowRecap() {
  const transcript = boardCtrl?.getTranscriptText() || '';
  const hasStudentTurn = hasStudentSpoken();
  const topic = (currentTopic || 'جلسة مذاكرة').trim();
  const savedCards = (whiteboard?.items || []).slice();
  const presentArea = document.getElementById('sr-present-area');
  const boardSnapshot =
    presentArea?.classList.contains('has-media') && canvasBoard?.canvas
      ? captureAnnotatedBoardDataUrl({ hostEl: presentArea, drawCanvas: canvasBoard.canvas })
      : '';
  cleanupSession();

  await runStudyRecapFlow({
    body: document.getElementById('sr-body'),
    controls: document.getElementById('sr-controls'),
    topic,
    mode: currentMode,
    transcript,
    hasStudentTurn,
    savedCards,
    boardSnapshot,
    onClose: closeStudyRoom,
  });
}

export function closeStudyRoom() {
  cleanupSession();
  if (overlayEl) {
    overlayEl.classList.remove('open');
    overlayEl.remove();
    overlayEl = null;
  }
  window.dispatchEvent(new CustomEvent('a3mely:study-close'));
}

export async function openStudyRoom({ mode = 'explain', topic = '' } = {}) {
  if (!getSessionToken()) {
    try {
      await ensureSessionToken();
    } catch (_) {}
  }
  if (!getSessionToken()) {
    showToast('سجّل أو ابدأ الجلسة الأول عشان تنضم للمكالمة');
    return;
  }
  currentMode = mode;
  currentTopic = topic;
  isMuted = true;
  micStarted = false;
  activePresentation = 'none';

  const el = ensureModal();
  el.classList.add('open');
  const titleEl = el.querySelector('#sr-title');
  if (titleEl) titleEl.textContent = topic || 'جلسة مذاكرة';
  modeMenuCtrl = createModeMenuController({
    containerEl: el.querySelector('#sr-mode-slot'),
    initialMode: currentMode,
    onChange: (nextMode, label) => {
      currentMode = nextMode;
      idleGuard?.touch();
      sendWs({ type: 'text', text: `[تحويل وضع الجلسة إلى: ${label}]` });
    },
  });

  boardCtrl = new StudyBoardController({
    mediaContainerEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onImageFrame: (base64, mime) => sendWs({ type: 'image', data: base64, mime }),
    onScreenShareEnded: () => { if (activePresentation === 'screen') closePresentation({ notify: true }); },
  });
  cameraFeed = new StudyCameraFeed({
    mediaEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onFrame: (base64, mime) => sendWs({ type: 'image', data: base64, mime }),
  });
  canvasBoard = new StudyCanvasBoard({
    hostEl: el.querySelector('#sr-present-area'),
    onExport: () => showToast('تم حفظ صورة السبورة بالرسومات'),
  });
  laserPointer = new StudyLaserPointer({ hostEl: el.querySelector('#sr-present-area') });
  pdfViewer = new StudyPdfViewer({
    mediaEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onPageFrame: (base64, mime) => { if (activePresentation === 'pdf') sendWs({ type: 'image', data: base64, mime }); },
    onPageNudge: (page, total, fileName) => {
      if (activePresentation !== 'pdf') return;
      canvasBoard?.clearAiAnnotations?.();
      stopFallbackAudio({ resetStatus: true });
      audioEngine?.interruptPlayback?.();
      sendWs({
        type: 'text',
        text: `[انتقال فوري للصفحة الجديدة: الطالب قلّب الآن إلى صفحة ${page} من ${total} في ملف المحاضرة "${fileName}" — أوقف كلامك عن الصفحة السابقة وركّز فوراً على الصورة الجديدة المرفقة]`,
      });
    },
  });
  whiteboard = new StudyWhiteboard({
    listEl: el.querySelector('#sr-wb-list'),
    emptyEl: el.querySelector('#sr-wb-empty'),
    onFirstWrite: () => {
      if (window.innerWidth > 900) {
        el.querySelector('#sr-side-panel')?.classList.add('open');
        switchSideTab('whiteboard');
      } else {
        el.querySelector('#sr-wb-btn')?.classList.add('has-unread');
        showToast('اعملي كتب ملاحظة جديدة في لوحة المعادلات');
      }
    },
  });

  const avatarEl = el.querySelector('#sr-tutor-avatar');
  const studentAvatarEl = el.querySelector('#sr-student-avatar');
  const studentTileEl = el.querySelector('#sr-student-tile');
  idleGuard = new StudyIdleGuard({
    nudgeMs: 90_000,
    warnMs: 180_000,
    endMs: 300_000,
    onNudge: () => { if (isSessionReady) sendWs({ type: 'text', text: '[الطالب ساكت بقاله حوالي دقيقة ونصف — اسأله بلطف واختصار لسه معاك ولا تحب أكمّل معاك؟]' }); },
    onWarn: () => {
      if (!isSessionReady) return;
      showToast('لو مفيش تفاعل هقفل المكالمة تلقائياً بعد دقيقتين');
      sendWs({ type: 'text', text: '[الطالب لسه ساكت — فكّره بلطف إن لو مشغول هتقفل المكالمة بعد شوية، واسأله لو لسه موجود]' });
    },
    onTimeout: () => { showToast('تم إنهاء المكالمة تلقائياً لعدم وجود تفاعل'); finishAndShowRecap(); },
  });

  audioEngine = new StudyAudioEngine({
    onPcmChunk: (b64) => { if (isSessionReady && !isMuted) sendWs({ type: 'audio', data: b64 }); },
    onLevel: (rms, who) => {
      if (who === 'user') {
        const isTalking = !isMuted && rms > 0.022;
        if (isTalking) {
          idleGuard?.touch();
          studentTileEl?.classList.add('speaking');
          clearTimeout(userSpeakingTimer);
          userSpeakingTimer = setTimeout(() => {
            studentTileEl?.classList.remove('speaking');
            if (studentAvatarEl) studentAvatarEl.style.transform = 'scale(1)';
          }, 280);
        }
        if (studentAvatarEl) studentAvatarEl.style.transform = `scale(${(isTalking ? 1 + Math.min(0.12, rms * 1.15) : 1).toFixed(3)})`;
        return;
      }
      if (avatarEl) avatarEl.style.transform = `scale(${(1 + Math.min(0.14, rms * 1.1)).toFixed(3)})`;
    },
    onSpeakingChange: (speaking) => {
      idleGuard?.touch();
      if (!isSessionReady) return;
      setStatus(speaking ? 'يتحدث الآن' : 'متصل الآن', speaking ? 'speaking' : 'live');
    },
  });

  audioEngine.unlockAudio();
  window.dispatchEvent(new CustomEvent('a3mely:study-open'));
  connectLive();
}

export function initStudyRoomButton(btnId = 'open-study-room-btn') {
  const btn = document.getElementById(btnId);
  if (btn) btn.addEventListener('click', () => openStudyRoom());
}
