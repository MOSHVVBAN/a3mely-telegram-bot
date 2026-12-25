// Main controller for the A3MELY Live Meeting Room (Google Meet / Zoom / Webex style).
// Orchestrates participant tiles, screen/slide presentation, collapsible chat drawer,
// circular bottom dock, StudyAudioEngine, StudyBoardController, and end-of-call recap.
import { getApiBase, getSessionToken, getUserName } from '../config.js';
import { renderWelcomeAndHistory } from '../chat.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  renderThreadsSidebar,
  setActiveThreadTitle,
} from '../threads.js';
import { showToast, switchView } from '../ui.js';
import { StudyAudioEngine } from './audio-engine.js';
import { StudyBoardController } from './board.js';
import { captureAnnotatedBoardDataUrl } from './board-export.js';
import { StudyCameraFeed } from './camera-feed.js';
import { StudyCanvasBoard } from './canvas-board.js';
import { StudyIdleGuard } from './idle-guard.js';
import { StudyLaserPointer } from './laser-pointer.js';
import { createModeMenuController, getModeLabel } from './mode-menu.js';
import { openNotebookSheetPrintView } from './notebook-export.js';
import { StudyPdfViewer } from './pdf-viewer.js';
import { StudyWhiteboard } from './whiteboard.js';

let overlayEl = null;
let ws = null;
let audioEngine = null;
let boardCtrl = null;
let cameraFeed = null;
let canvasBoard = null;
let idleGuard = null;
let laserPointer = null;
let modeMenuCtrl = null;
let pdfViewer = null;
let whiteboard = null;
let micStartPromise = null;
let keydownHandler = null;
let timerId = null;
let pingTimerId = null;
let greetTimerId = null;
let isClosingManually = false;
let currentFallbackAudio = null;
let reconnectAttempts = 0;
let reconnectTimerId = null;
let hasGreeted = false;
let activePresentation = 'none'; // none | screen | camera | pdf | image | notebook
let startedAt = 0;
let currentMode = 'explain';
let currentTopic = '';
let isMuted = false;
let userSpeakingTimer = null;

const ICONS = {
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>',
  micOff: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="1" y1="1" x2="23" y2="23"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6"/><path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2a7 7 0 0 1-.11 1.23"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>',
  screen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/><polyline points="9 10 12 7 15 10"/><line x1="12" y1="7" x2="12" y2="13"/></svg>',
  cam: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg>',
  image: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  board: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><line x1="7" y1="20" x2="17" y2="20"/><line x1="12" y1="16" x2="12" y2="20"/><line x1="7" y1="9" x2="13" y2="9"/><line x1="7" y1="12" x2="17" y2="12"/></svg>',
  hangup: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 9c-1.6 0-3.15.25-4.6.72v3.1c0 .39-.23.74-.56.9-.98.49-1.87 1.12-2.66 1.85-.18.18-.43.28-.7.28-.28 0-.53-.11-.71-.29L.29 13.08a.956.956 0 0 1-.29-.7c0-.28.11-.53.29-.71C3.34 8.78 7.46 7 12 7s8.66 1.78 11.71 4.67c.18.18.29.43.29.71 0 .28-.11.53-.29.71l-2.48 2.48c-.18.18-.43.29-.71.29-.27 0-.52-.11-.7-.28a11.27 11.27 0 0 0-2.67-1.85.996.996 0 0 1-.56-.9v-3.1C15.15 9.25 13.6 9 12 9z"/></svg>',
};

function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function stopFallbackAudio({ resetStatus = false } = {}) {
  if (!currentFallbackAudio) return;
  try {
    currentFallbackAudio.onended = null;
    currentFallbackAudio.onerror = null;
    currentFallbackAudio.pause();
    currentFallbackAudio.src = '';
  } catch (_) {}
  currentFallbackAudio = null;
  if (resetStatus && ws && ws.readyState === WebSocket.OPEN) {
    setStatus('متصل الآن', 'live');
  }
}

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
  const userName = (getUserName() || 'أنت').trim();
  const userInit = (userName[0] || 'أ').toUpperCase();
  const safeUserName = escapeHtml(userName);
  const safeUserInit = escapeHtml(userInit);
  const el = document.createElement('div');
  el.className = 'study-room-overlay';
  el.id = 'study-room-overlay';
  el.innerHTML = `
    <div class="sr-body" id="sr-body">
      <div class="sr-stage" id="sr-stage">
        <div class="sr-error-bar" id="sr-error-bar">
          <span id="sr-error-text">تعذر الاتصال حالياً</span>
          <button type="button" id="sr-retry-btn">إعادة المحاولة</button>
        </div>

        <div class="sr-present-area" id="sr-present-area">
          <span class="sr-present-badge" id="sr-board-label">عرض الشاشة</span>
          <button type="button" class="sr-present-close" id="sr-present-close" title="إغلاق العرض">إغلاق العرض ×</button>
          <div id="sr-board-media" style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;"></div>
        </div>

        <div class="sr-tiles">
          <div class="sr-tile tutor" id="sr-tutor-tile">
            <div class="sr-status-pill" id="sr-status-pill">
              <span class="dot"></span>
              <span id="sr-state-label">جاري الانضمام...</span>
            </div>
            <div class="sr-avatar-ring">
              <div class="sr-avatar sr-avatar-brand" id="sr-tutor-avatar">
                <img src="/assets/icon.png" alt="A3MELY" />
              </div>
            </div>
            <div class="sr-tile-role">اعملي · مُدرس خاص</div>
            <div class="sr-tile-footer">
              <span>A3MELY</span>
              <span class="sr-eq" aria-hidden="true"><span></span><span></span><span></span></span>
            </div>
          </div>

          <div class="sr-tile student" id="sr-student-tile">
            <div class="sr-self-mute-badge" aria-label="المايك مكتوم">
              ${ICONS.micOff}
              <span>مكتوم</span>
            </div>
            <div class="sr-avatar-ring">
              <div class="sr-avatar" id="sr-student-avatar">${safeUserInit}</div>
            </div>
            <div class="sr-tile-role">أنت</div>
            <div class="sr-tile-footer">
              <span>${safeUserName}</span>
              <span class="sr-eq" aria-hidden="true"><span></span><span></span><span></span></span>
            </div>
          </div>
        </div>

        <div class="sr-quick-bar" id="sr-quick-bar">
          <button type="button" class="sr-quick-chip" id="sr-quick-pdf">رفع PDF المحاضرة</button>
          <button type="button" class="sr-quick-chip" id="sr-quick-screen">مشاركة الشاشة</button>
          <button type="button" class="sr-quick-chip" id="sr-quick-wb">فتح السبورة الذكية</button>
        </div>
      </div>

      <aside class="sr-side-panel" id="sr-side-panel">
        <div class="sr-side-head">
          <span id="sr-side-title">السبورة والرسائل</span>
          <button type="button" class="sr-side-close" id="sr-side-close" aria-label="إغلاق">×</button>
        </div>
        <div class="sr-side-tabs">
          <button type="button" class="sr-side-tab active" data-tab="whiteboard">الملاحظات والمعادلات</button>
          <button type="button" class="sr-side-tab" data-tab="chat">الرسائل والتفريغ</button>
        </div>
        <div class="sr-tab-pane active" data-pane="whiteboard">
          <div class="sr-wb-toolbar">
            <span>تتحدث تلقائي أثناء الشرح</span>
            <button type="button" class="sr-wb-clear" id="sr-wb-clear">مسح الكل</button>
          </div>
          <div class="sr-wb-empty" id="sr-wb-empty">أي معادلة أو قاعدة مهمة أو مقارنة اعملي بيشرحها هتتكتب هنا تلقائي قدامك.</div>
          <div class="sr-wb-list" id="sr-wb-list"></div>
        </div>
        <div class="sr-tab-pane" data-pane="chat">
          <div class="sr-captions" id="sr-captions"></div>
          <div class="sr-quick-text-row">
            <input type="text" id="sr-text-input" placeholder="اكتب سؤال جوه المكالمة..." />
            <button type="button" id="sr-text-send">إرسال</button>
          </div>
        </div>
      </aside>
    </div>

    <footer class="sr-dock" id="sr-controls">
      <div class="sr-dock-meta">
        <span class="sr-timer" id="sr-timer">00:00</span>
        <span class="sr-sep">|</span>
        <span class="sr-title" id="sr-title">جلسة مذاكرة</span>
      </div>

      <div class="sr-dock-center">
        <button type="button" class="sr-icon-btn" id="sr-mic-btn" title="كتم المايك">${ICONS.mic}</button>
        <button type="button" class="sr-icon-btn" id="sr-cam-btn" title="كاميرا لايف للكشكول">${ICONS.cam}</button>
        <button type="button" class="sr-icon-btn" id="sr-screen-btn" title="مشاركة الشاشة">${ICONS.screen}</button>
        <button type="button" class="sr-icon-btn" id="sr-upload-btn" title="رفع PDF أو صورة محاضرة">${ICONS.image}</button>
        <button type="button" class="sr-icon-btn" id="sr-wb-btn" title="فتح / إغلاق السبورة">${ICONS.board}<span class="sr-unread-dot"></span></button>
        <button type="button" class="sr-icon-btn" id="sr-chat-btn" title="الرسائل والتفريغ">${ICONS.chat}</button>
        <button type="button" class="sr-hangup-btn" id="sr-end-btn" title="إنهاء المكالمة وعرض الملخص">
          ${ICONS.hangup}
          <span>إنهاء</span>
        </button>
        <input type="file" id="sr-file-input" accept="image/*,application/pdf,.pdf" hidden />
        <input type="file" id="sr-file-img" accept="image/*" hidden />
        <input type="file" id="sr-file-cam" accept="image/*" capture="environment" hidden />
        <input type="file" id="sr-file-pdf" accept="application/pdf,.pdf" hidden />
        <div class="sr-attach-menu" id="sr-attach-menu" hidden>
          <button type="button" data-pick="cam">📸 تصوير بكاميرا</button>
          <button type="button" data-pick="img">🖼️ معرض الصور</button>
          <button type="button" data-pick="pdf">📄 ملف PDF</button>
        </div>
      </div>

      <div class="sr-dock-right" id="sr-mode-slot"></div>
    </footer>
  `;
  document.body.appendChild(el);
  overlayEl = el;
  bindEvents(el);
  return el;
}

function setStatus(label, kind = 'idle') {
  const txt = document.getElementById('sr-state-label');
  const pill = document.getElementById('sr-status-pill');
  const errBar = document.getElementById('sr-error-bar');
  const errText = document.getElementById('sr-error-text');
  if (txt) txt.textContent = label;
  if (pill) {
    pill.classList.remove('live', 'err', 'connecting');
    if (kind === 'live' || kind === 'speaking') pill.classList.add('live');
    if (kind === 'connecting') pill.classList.add('connecting');
    if (kind === 'err') pill.classList.add('err');
  }
  if (errBar) {
    errBar.classList.toggle('show', kind === 'err');
    if (kind === 'err' && errText) errText.textContent = label;
  }
  document.getElementById('sr-tutor-tile')?.classList.toggle('speaking', kind === 'speaking');
}

function appendCaption(role, text, appendToLast = false) {
  const box = document.getElementById('sr-captions');
  if (!box || !text) return;
  if (appendToLast && box.lastElementChild?.dataset.role === role) {
    const prev = box.lastElementChild.textContent || '';
    const needsSpace =
      prev &&
      !/[\s\n]$/.test(prev) &&
      !/^[\s\n.,،؟?!:;)]/.test(text);
    box.lastElementChild.textContent = prev + (needsSpace ? ' ' : '') + text;
  } else {
    const line = document.createElement('div');
    line.className = `sr-cap-line ${role}`;
    line.dataset.role = role;
    line.textContent = text.trimStart();
    box.appendChild(line);
  }
  box.scrollTop = box.scrollHeight;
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
  isClosingManually = true;
  stopFallbackAudio();
  reconnectAttempts = 0;
  clearTimeout(reconnectTimerId);
  reconnectTimerId = null;
  clearInterval(timerId);
  timerId = null;
  clearInterval(pingTimerId);
  pingTimerId = null;
  clearTimeout(greetTimerId);
  greetTimerId = null;
  hasGreeted = false;
  activePresentation = 'none';
  clearTimeout(userSpeakingTimer);
  userSpeakingTimer = null;
  idleGuard?.stop();
  idleGuard = null;
  modeMenuCtrl?.destroy();
  modeMenuCtrl = null;
  micStartPromise = null;
  if (keydownHandler) {
    document.removeEventListener('keydown', keydownHandler);
    keydownHandler = null;
  }
  if (ws) {
    try {
      ws.close();
    } catch (_) {}
    ws = null;
  }
  audioEngine?.destroy();
  audioEngine = null;
  pdfViewer?.destroy();
  pdfViewer = null;
  cameraFeed?.stop();
  cameraFeed = null;
  laserPointer?.destroy();
  laserPointer = null;
  canvasBoard?.destroy();
  canvasBoard = null;
  boardCtrl?.destroy();
}

function markPresenting(active) {
  document.getElementById('sr-present-area')?.classList.toggle('has-media', Boolean(active));
  document.getElementById('sr-stage')?.classList.toggle('presenting', Boolean(active));
}

function switchSideTab(tabName) {
  const el = overlayEl;
  if (!el) return;
  el.querySelectorAll('.sr-side-tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === tabName));
  el.querySelectorAll('.sr-tab-pane').forEach((p) => p.classList.toggle('active', p.dataset.pane === tabName));
  if (tabName === 'whiteboard') el.querySelector('#sr-wb-btn')?.classList.remove('has-unread');
}

function syncPresentationButtons(mode) {
  overlayEl?.querySelector('#sr-screen-btn')?.classList.toggle('active', mode === 'screen');
  overlayEl?.querySelector('#sr-cam-btn')?.classList.toggle('active', mode === 'camera');
  overlayEl?.querySelector('#sr-wb-btn')?.classList.toggle('active', mode === 'notebook');
  overlayEl?.querySelector('#sr-upload-btn')?.classList.toggle('active', mode === 'pdf' || mode === 'image');
}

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
  if (notify && prev === 'screen') {
    sendWs({ type: 'text', text: '[الطالب أوقف مشاركة الشاشة]' });
  }
}

function preparePresentationSlot(nextMode, labelText = '') {
  // Strictly mutually exclusive: tear down every previous media/canvas before activating the new one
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

function bindEvents(el) {
  el.querySelectorAll('.sr-side-tab').forEach((tab) => {
    tab.addEventListener('click', () => switchSideTab(tab.dataset.tab));
  });
  el.querySelector('#sr-wb-clear')?.addEventListener('click', () => whiteboard?.clear());

  el.querySelector('#sr-mic-btn')?.addEventListener('click', (e) => {
    isMuted = !isMuted;
    audioEngine?.setMuted(isMuted);
    e.currentTarget.classList.toggle('muted', isMuted);
    e.currentTarget.innerHTML = isMuted ? ICONS.micOff : ICONS.mic;
    e.currentTarget.title = isMuted ? 'تشغيل المايك' : 'كتم المايك';
    el.querySelector('#sr-student-tile')?.classList.toggle('is-muted', isMuted);
    if (isMuted) {
      clearTimeout(userSpeakingTimer);
      el.querySelector('#sr-student-tile')?.classList.remove('speaking');
      const sAv = el.querySelector('#sr-student-avatar');
      if (sAv) sAv.style.transform = 'scale(1)';
    }
    idleGuard?.touch();
  });

  el.querySelector('#sr-cam-btn')?.addEventListener('click', async () => {
    idleGuard?.touch();
    if (activePresentation === 'camera') {
      closePresentation();
      return;
    }
    try {
      preparePresentationSlot('camera', 'كاميرا الكشكول المباشرة');
      await cameraFeed?.start();
      sendWs({ type: 'text', text: '[الطالب فتح الكاميرا على الكشكول/الورقة — بص على الصورة وراجع معاه خطوة بخطوة]' });
    } catch (err) {
      closePresentation();
      showToast(err?.message || 'تعذر تشغيل الكاميرا');
    }
  });

  if (!navigator.mediaDevices?.getDisplayMedia) {
    el.querySelector('#sr-screen-btn')?.style.setProperty('display', 'none', 'important');
    el.querySelector('#sr-quick-screen')?.style.setProperty('display', 'none', 'important');
  }
  el.querySelector('#sr-screen-btn')?.addEventListener('click', async () => {
    idleGuard?.touch();
    if (activePresentation === 'screen') {
      closePresentation({ notify: true });
      return;
    }
    try {
      preparePresentationSlot('screen', 'مشاركة الشاشة نشطة');
      const active = await boardCtrl?.toggleScreenShare();
      if (!active) {
        closePresentation();
        return;
      }
      sendWs({
        type: 'text',
        text: '[الطالب بدأ مشاركة الشاشة الآن — بص على الصور اللي بتوصلك كل ثانيتين واشرح له وظلّل واكتب فوق الشاشة بـ draw_on_board لما تحتاج]',
      });
    } catch (err) {
      closePresentation();
      showToast(err?.message || 'تعذر مشاركة الشاشة');
    }
  });

  const fileInput = el.querySelector('#sr-file-input');
  const attachMenu = el.querySelector('#sr-attach-menu');
  const fileImg = el.querySelector('#sr-file-img');
  const fileCam = el.querySelector('#sr-file-cam');
  const filePdf = el.querySelector('#sr-file-pdf');
  const handleSelectedFile = async (file) => {
    if (!file) return;
    idleGuard?.touch();
    const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name || '');
    if (isPdf) {
      preparePresentationSlot('pdf', file.name || 'ملف المحاضرة');
      try {
        showToast('جاري فتح ملف المحاضرة...');
        await pdfViewer?.openFile(file);
      } catch (err) {
        showToast(err?.message || 'تعذر فتح ملف PDF');
        closePresentation();
      }
    } else {
      preparePresentationSlot('image', file.name || 'صورة المحاضرة');
      boardCtrl?.showImageFile(file);
      sendWs({
        type: 'text',
        text: `[الطالب رفع صورة محاضرة "${file.name || 'slide'}" — بص عليها واشرح له منها وظلّل النقط المهمة بـ draw_on_board]`,
      });
    }
  };
  el.querySelector('#sr-upload-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    idleGuard?.touch();
    if (attachMenu) attachMenu.hidden = !attachMenu.hidden;
  });
  attachMenu?.addEventListener('click', (e) => {
    const pick = e.target.closest('button')?.dataset?.pick;
    if (!pick) return;
    attachMenu.hidden = true;
    if (pick === 'cam') fileCam?.click();
    else if (pick === 'img') fileImg?.click();
    else if (pick === 'pdf') filePdf?.click();
  });
  el.addEventListener('click', (e) => {
    if (attachMenu && !attachMenu.hidden && !e.target.closest('#sr-attach-menu, #sr-upload-btn')) {
      attachMenu.hidden = true;
    }
  });
  [fileInput, fileImg, fileCam, filePdf].forEach((inp) => {
    inp?.addEventListener('change', async () => {
      const f = inp.files?.[0];
      inp.value = '';
      await handleSelectedFile(f);
    });
  });

  const sidePanel = el.querySelector('#sr-side-panel');
  const chatBtn = el.querySelector('#sr-chat-btn');
  const wbBtn = el.querySelector('#sr-wb-btn');
  const openDrawer = (tabName) => {
    const alreadyOpen = sidePanel?.classList.contains('open');
    const isSameTab = el.querySelector(`.sr-side-tab[data-tab="${tabName}"]`)?.classList.contains('active');
    if (alreadyOpen && isSameTab) {
      sidePanel?.classList.remove('open');
      chatBtn?.classList.remove('active');
      return;
    }
    sidePanel?.classList.add('open');
    switchSideTab(tabName);
    chatBtn?.classList.toggle('active', tabName === 'chat' || tabName === 'whiteboard');
  };
  chatBtn?.addEventListener('click', () => openDrawer('chat'));
  wbBtn?.addEventListener('click', () => {
    if (activePresentation === 'notebook') closePresentation();
    else openBlankNotebookBoard();
  });
  el.querySelector('#sr-present-close')?.addEventListener('click', () => closePresentation({ notify: true }));
  el.querySelector('#sr-quick-pdf')?.addEventListener('click', () => fileInput?.click());
  el.querySelector('#sr-quick-screen')?.addEventListener('click', () => el.querySelector('#sr-screen-btn')?.click());
  el.querySelector('#sr-quick-wb')?.addEventListener('click', () => openBlankNotebookBoard());
  el.querySelector('#sr-side-close')?.addEventListener('click', () => {
    sidePanel?.classList.remove('open');
    chatBtn?.classList.remove('active');
  });

  keydownHandler = (e) => {
    if (!pdfViewer?.isActive()) return;
    if (e.target && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === 'ArrowLeft') pdfViewer.goNext();
    if (e.key === 'ArrowRight') pdfViewer.goPrev();
  };
  document.addEventListener('keydown', keydownHandler);

  const sendText = () => {
    const input = el.querySelector('#sr-text-input');
    const val = (input?.value || '').trim();
    if (!val) return;
    input.value = '';
    appendCaption('user', val);
    boardCtrl?.addTranscript('user', val);
    idleGuard?.touch();
    stopFallbackAudio({ resetStatus: true });
    audioEngine?.interruptPlayback?.();
    sendWs({ type: 'text', text: val });
  };
  el.querySelector('#sr-text-send')?.addEventListener('click', sendText);
  el.querySelector('#sr-text-input')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') sendText();
  });

  el.querySelector('#sr-retry-btn')?.addEventListener('click', () => {
    reconnectAttempts = 0;
    clearTimeout(reconnectTimerId);
    reconnectTimerId = null;
    connectLive();
  });
  el.querySelector('#sr-end-btn')?.addEventListener('click', () => {
    if (el.querySelector('.sr-confirm-backdrop')) return;
    const modal = document.createElement('div');
    modal.className = 'sr-confirm-backdrop';
    modal.innerHTML = `
      <div class="sr-confirm-card" role="dialog" aria-modal="true">
        <h4>إنهاء جلسة المذاكرة؟</h4>
        <p>هيتم حفظ ملخص الجلسة والأسئلة تلقائياً قبل الخروج.</p>
        <div class="sr-confirm-actions">
          <button type="button" class="sr-confirm-cancel">كمّل مذاكرة</button>
          <button type="button" class="sr-confirm-end">إنهاء الآن</button>
        </div>
      </div>
    `;
    modal.querySelector('.sr-confirm-cancel')?.addEventListener('click', () => modal.remove());
    modal.querySelector('.sr-confirm-end')?.addEventListener('click', () => {
      modal.remove();
      finishAndShowRecap();
    });
    modal.addEventListener('click', (e) => {
      if (e.target === modal) modal.remove();
    });
    el.appendChild(modal);
  });
}

function connectLive() {
  isClosingManually = false;
  clearInterval(pingTimerId);
  pingTimerId = null;
  if (ws) {
    const oldWs = ws;
    ws = null;
    oldWs.onmessage = null;
    oldWs.onerror = null;
    oldWs.onclose = null;
    try {
      oldWs.close();
    } catch (_) {}
  }
  setStatus('جاري الانضمام للمكالمة...', 'connecting');
  if (!micStartPromise && audioEngine) {
    micStartPromise = audioEngine.startMic().catch(() => null);
  }
  let socket;
  try {
    socket = new WebSocket(buildWsUrl(currentMode, currentTopic));
    ws = socket;
  } catch (_) {
    setStatus('تعذر الاتصال بغرفة المذاكرة حالياً', 'err');
    return;
  }

  socket.onmessage = async (event) => {
    if (socket !== ws) return;
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (_) {
      return;
    }
    if (msg.type === 'ready') {
      reconnectAttempts = 0;
      clearTimeout(reconnectTimerId);
      reconnectTimerId = null;
      startTimer();
      idleGuard?.start();
      clearInterval(pingTimerId);
      pingTimerId = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'ping' }));
        }
      }, 20_000);
      const micRes = micStartPromise ? await micStartPromise : null;
      setStatus(micRes === null ? 'متصل بدون مايك' : 'متصل الآن', 'live');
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
      }
      return;
    }
    if (msg.type === 'audio' && msg.data) {
      stopFallbackAudio();
      audioEngine?.playPcmBase64(msg.data);
    } else if (msg.type === 'audio_mp3' && msg.data) {
      try {
        stopFallbackAudio();
        audioEngine?.interruptPlayback?.();
        const a = new Audio(`data:${msg.mime || 'audio/mpeg'};base64,${msg.data}`);
        currentFallbackAudio = a;
        setStatus('يتحدث الآن', 'speaking');
        a.onended = () => {
          if (currentFallbackAudio === a) {
            currentFallbackAudio = null;
            setStatus('متصل الآن', 'live');
          }
        };
        a.onerror = () => {
          if (currentFallbackAudio === a) {
            currentFallbackAudio = null;
            setStatus('متصل الآن', 'live');
          }
        };
        a.play().catch(() => {
          if (currentFallbackAudio === a) {
            currentFallbackAudio = null;
            setStatus('متصل الآن', 'live');
          }
        });
      } catch (_) {}
    } else if (msg.type === 'laser' && msg.point) {
      if (overlayEl?.querySelector('#sr-present-area')?.classList.contains('has-media')) {
        laserPointer?.point(msg.point);
      }
    } else if (msg.type === 'weak_point' && msg.concept) {
      showToast(`سجّلت للمراجعة الجاية: ${msg.concept}`);
    } else if (msg.type === 'mastered' && msg.concept) {
      showToast(`ممتاز! تم إتقان: ${msg.concept}`);
    } else if (msg.type === 'draw' && msg.annotation) {
      if (!overlayEl?.querySelector('#sr-present-area')?.classList.contains('has-media')) {
        openBlankNotebookBoard();
      }
      canvasBoard?.animateAnnotation(msg.annotation);
    } else if (msg.type === 'whiteboard' && msg.item) {
      whiteboard?.addItem(msg.item);
      const panelOpen = overlayEl?.querySelector('#sr-side-panel')?.classList.contains('open');
      const wbActive = overlayEl?.querySelector('.sr-side-tab[data-tab="whiteboard"]')?.classList.contains('active');
      if (!panelOpen || !wbActive) {
        overlayEl?.querySelector('#sr-wb-btn')?.classList.add('has-unread');
      }
    } else if (msg.type === 'user_text' && msg.text) {
      appendCaption('user', msg.text, true);
      boardCtrl?.addTranscript('user', msg.text);
      idleGuard?.touch();
    } else if (msg.type === 'text' && msg.text) {
      appendCaption('tutor', msg.text, true);
      boardCtrl?.addTranscript('tutor', msg.text);
    } else if (msg.type === 'transcript' && msg.text) {
      const role = msg.role === 'user' ? 'user' : 'tutor';
      appendCaption(role, msg.text, true);
      boardCtrl?.addTranscript(role, msg.text);
      if (role === 'user') idleGuard?.touch();
    } else if (msg.type === 'interrupted') {
      stopFallbackAudio();
      audioEngine?.interruptPlayback();
      setStatus('متصل الآن', 'live');
    } else if (msg.type === 'timeout') {
      showToast(msg.message || 'انتهى وقت الجلسة');
      finishAndShowRecap();
    } else if (msg.type === 'error') {
      setStatus(msg.message || 'انقطع الاتصال بغرفة المذاكرة', 'err');
    }
  };

  socket.onerror = () => {
    if (socket !== ws) return;
    setStatus('تعذر الاتصال بغرفة المذاكرة حالياً', 'err');
  };

  socket.onclose = (ev) => {
    if (socket !== ws) return;
    clearInterval(pingTimerId);
    pingTimerId = null;
    if (isClosingManually) return;
    if (reconnectAttempts < 3) {
      reconnectAttempts += 1;
      const delayMs = 1200 * reconnectAttempts;
      setStatus(`جاري إعادة الاتصال تلقائياً (${reconnectAttempts}/3)...`, 'connecting');
      clearTimeout(reconnectTimerId);
      reconnectTimerId = setTimeout(() => {
        if (!isClosingManually) connectLive();
      }, delayMs);
      return;
    }
    const code = ev?.code ? ` (${ev.code})` : '';
    setStatus(`انقطع الاتصال بغرفة المذاكرة${code} — اضغط إعادة المحاولة`, 'err');
  };
}

function formatRecapHtml(raw) {
  const esc = String(raw || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return esc
    .split('\n')
    .map((line) => {
      const t = line.trim();
      if (!t || /^-{3,}$/.test(t)) return '';
      if (/^#{1,4}\s+/.test(t)) {
        return `<h4 style="margin:14px 0 6px;font-size:15px;color:#111827">${t.replace(/^#{1,4}\s+/, '')}</h4>`;
      }
      const styled = t
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*\n]+)\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code style="background:#f3f4f6;padding:1px 6px;border-radius:5px;font-size:12.5px;direction:ltr;display:inline-block">$1</code>');
      if (/^[-•*]\s+/.test(t)) {
        return `<div class="sr-recap-bullet">${styled.replace(/^[-•*]\s+/, '')}</div>`;
      }
      if (/^\d+\.\s+/.test(t)) {
        return `<div class="sr-recap-num">${styled}</div>`;
      }
      return `<p style="margin:6px 0">${styled}</p>`;
    })
    .filter(Boolean)
    .join('');
}

async function finishAndShowRecap() {
  const transcript = boardCtrl?.getTranscriptText() || '';
  const topic = (currentTopic || 'جلسة مذاكرة').trim();
  const savedCards = (whiteboard?.items || []).slice();
  const presentArea = document.getElementById('sr-present-area');
  const boardSnapshot =
    presentArea?.classList.contains('has-media') && canvasBoard?.canvas
      ? captureAnnotatedBoardDataUrl({ hostEl: presentArea, drawCanvas: canvasBoard.canvas })
      : '';
  cleanupSession();

  const body = document.getElementById('sr-body');
  const controls = document.getElementById('sr-controls');
  if (controls) controls.style.display = 'none';
  const hasStudentTurn = (boardCtrl?.transcript || []).some((m) => m.role === 'user' && String(m.text || '').trim().length >= 2);
  if (body && hasStudentTurn && transcript.length >= 40) {
    body.innerHTML = `<div class="sr-recap-box"><strong>جاري تجهيز ملخص المكالمة...</strong></div>`;
    try {
      const resp = await fetch(`${getApiBase()}/api/web/study/recap`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${getSessionToken()}`,
        },
        body: JSON.stringify({ topic, mode: currentMode, transcript }),
      });
      const data = await resp.json().catch(() => ({}));
      const text = (data?.recap || '').trim();
      if (!resp.ok || !text) {
        const errMsg = data?.detail || 'تعذر إنشاء ملخص الجلسة حالياً.';
        body.innerHTML = `
          <div class="sr-recap-box">
            <h3 style="margin-top:0">ملخص جلسة المذاكرة</h3>
            <p style="margin:0 0 14px;color:#d93025;font-weight:600">${escapeHtml(errMsg)}</p>
            <div class="sr-recap-actions">
              <button type="button" class="sr-recap-btn primary" id="sr-close-overlay">إغلاق</button>
            </div>
          </div>
        `;
        body.querySelector('#sr-close-overlay')?.addEventListener('click', closeStudyRoom);
        return;
      }
      // Auto-save real recap & quiz as a permanent Thread in the sidebar
      try {
        const threadTitle = `ملخص مذاكرة: ${topic}`.slice(0, 48);
        const thread = createNewThread();
        setActiveThreadTitle(threadTitle);
        appendMessageToActiveThread('user', `ملخص جلسة المذاكرة (${topic})`);
        appendMessageToActiveThread('assistant', text);
        renderThreadsSidebar();
        renderWelcomeAndHistory(thread?.messages || []);
        showToast('تم حفظ الملخص والكويز في محادثاتك');
      } catch (_) {}

      body.innerHTML = `
        <div class="sr-recap-box">
          <h3 style="margin-top:0">ملخص جلسة المذاكرة</h3>
          <p style="margin:0 0 12px;font-size:12.5px;color:#188038;font-weight:600">تم حفظ الملخص والكويز تلقائياً في قائمة المحادثات.</p>
          <div class="sr-recap-content" style="direction:rtl;text-align:right;line-height:1.8;font-size:14px">${formatRecapHtml(text)}</div>
          <div class="sr-recap-actions">
            <button type="button" class="sr-recap-btn" id="sr-export-notebook">تصدير Notebook PDF</button>
            <button type="button" class="sr-recap-btn" id="sr-copy-recap">نسخ</button>
            <button type="button" class="sr-recap-btn" id="sr-open-chat">فتح في الشات</button>
            <button type="button" class="sr-recap-btn primary" id="sr-close-overlay">إغلاق</button>
          </div>
        </div>
      `;
      body.querySelector('#sr-export-notebook')?.addEventListener('click', () => {
        openNotebookSheetPrintView({
          topic,
          dateStr: new Date().toLocaleDateString('ar-EG', { dateStyle: 'medium' }),
          boardDataUrl: boardSnapshot,
          cards: savedCards,
          recap: text,
        });
      });
      body.querySelector('#sr-copy-recap')?.addEventListener('click', () => {
        navigator.clipboard?.writeText(text).catch(() => {});
        showToast('تم نسخ ملخص الجلسة');
      });
      body.querySelector('#sr-open-chat')?.addEventListener('click', () => {
        closeStudyRoom();
        switchView('chat');
      });
      body.querySelector('#sr-close-overlay')?.addEventListener('click', closeStudyRoom);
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
    showToast('سجّل أو ابدأ الجلسة الأول عشان تنضم للمكالمة');
    return;
  }
  currentMode = mode;
  currentTopic = topic;
  isMuted = false;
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
    onScreenShareEnded: () => {
      if (activePresentation === 'screen') {
        closePresentation({ notify: true });
      }
    },
  });

  cameraFeed = new StudyCameraFeed({
    mediaEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onFrame: (base64, mime) => {
      sendWs({ type: 'image', data: base64, mime });
    },
  });

  canvasBoard = new StudyCanvasBoard({
    hostEl: el.querySelector('#sr-present-area'),
    onExport: () => showToast('تم حفظ صورة السبورة بالرسومات'),
  });

  laserPointer = new StudyLaserPointer({
    hostEl: el.querySelector('#sr-present-area'),
  });

  pdfViewer = new StudyPdfViewer({
    mediaEl: el.querySelector('#sr-board-media'),
    labelEl: el.querySelector('#sr-board-label'),
    onPageFrame: (base64, mime) => {
      if (activePresentation === 'pdf') sendWs({ type: 'image', data: base64, mime });
    },
    onPageNudge: (page, total, fileName) => {
      if (activePresentation !== 'pdf') return;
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
      el.querySelector('#sr-side-panel')?.classList.add('open');
      switchSideTab('whiteboard');
      el.querySelector('#sr-wb-btn')?.classList.add('active');
      el.querySelector('#sr-chat-btn')?.classList.remove('active');
    },
  });

  const avatarEl = el.querySelector('#sr-tutor-avatar');
  const studentAvatarEl = el.querySelector('#sr-student-avatar');
  const studentTileEl = el.querySelector('#sr-student-tile');
  idleGuard = new StudyIdleGuard({
    nudgeMs: 90_000,
    warnMs: 180_000,
    endMs: 300_000,
    onNudge: () => {
      sendWs({
        type: 'text',
        text: '[الطالب ساكت بقاله حوالي دقيقة ونصف — اسأله بلطف واختصار لسه معاك ولا تحب أكمّل معاك؟]',
      });
    },
    onWarn: () => {
      showToast('لو مفيش تفاعل هقفل المكالمة تلقائياً بعد دقيقتين');
      sendWs({
        type: 'text',
        text: '[الطالب لسه ساكت — فكّره بلطف إن لو مشغول هتقفل المكالمة بعد شوية، واسأله لو لسه موجود]',
      });
    },
    onTimeout: () => {
      showToast('تم إنهاء المكالمة تلقائياً لعدم وجود تفاعل');
      finishAndShowRecap();
    },
  });

  audioEngine = new StudyAudioEngine({
    onPcmChunk: (b64) => sendWs({ type: 'audio', data: b64 }),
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
        if (studentAvatarEl) {
          const scale = isTalking ? 1 + Math.min(0.12, rms * 1.15) : 1;
          studentAvatarEl.style.transform = `scale(${scale.toFixed(3)})`;
        }
        return;
      }
      if (!avatarEl) return;
      const scale = 1 + Math.min(0.14, rms * 1.1);
      avatarEl.style.transform = `scale(${scale.toFixed(3)})`;
    },
    onSpeakingChange: (speaking) => {
      setStatus(speaking ? 'يتحدث الآن' : 'متصل الآن', speaking ? 'speaking' : 'live');
    },
  });

  connectLive();
}

export function initStudyRoomButton(btnId = 'open-study-room-btn') {
  const btn = document.getElementById(btnId);
  if (btn) btn.addEventListener('click', () => openStudyRoom());
}
