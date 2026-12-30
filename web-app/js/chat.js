// Slim Chat view controller: live SSE streaming + Stop, message dispatch & composer wiring
import { fetchDashboard, sendChatMessage, streamChatMessage } from './api.js';
import {
  clearAttachment,
  getPendingFiles,
  handleSelectedFile,
  hasPendingUploads,
  MAX_ATTACH_FILES,
} from './attachments.js';
import { initInlineCamera } from './camera.js';
import { renderDashboardData } from './dashboard.js';
import { startThinkingIndicator } from './thinking.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  getActiveThread,
  setActiveThreadTitle,
  setMessageReactionAt,
} from './threads.js';
import { showToast, switchView } from './ui.js';
import { initNetworkResilience, isLikelyNetworkError, queueAutoResumeOnOnline } from './net-resilience.js';
import { createChatQueue } from './chat-queue.js';
import { clearActiveQuote, consumeActiveQuote, initChatExtras } from './chat-extras.js';
import {
  getActivePersonaPrefix,
  renderSuggestionsBar,
  setDynamicSuggestions,
  setSuggestionPickHandler,
} from './chat-suggestions.js';
import {
  appendBubble,
  applyReactionToBubble,
  configureBubbleHooks,
  renderFriendlyErrorBubble,
  renderWelcomeAndHistory,
} from './chat-bubbles.js';

export { setDynamicSuggestions, renderWelcomeAndHistory, appendBubble };

initNetworkResilience();

const SEND_ICON_HTML =
  '<svg class="ico" viewBox="0 0 24 24"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>';
const STOP_ICON_HTML =
  '<svg class="ico" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/></svg>';

let sending = false;
let activeAbort = null;

const chatQueue = createChatQueue({
  isSending: () => sending,
  abortCurrent: () => activeAbort?.abort(),
  onDispatch: (text, files) => sendTextWithAttachment(text, files),
});

setSuggestionPickHandler((clean) => triggerSend(clean));
configureBubbleHooks({
  isSending: () => sending,
  onSendWithAttachment: (text, files) => sendTextWithAttachment(text, files),
  onResendOrphan: (text) => resendOrphanUserMessage(text),
});

function setSendButtonMode(mode) {
  const sendBtn = document.getElementById('send-btn');
  if (!sendBtn) return;
  if (mode === 'stop') {
    sendBtn.innerHTML = STOP_ICON_HTML;
    sendBtn.title = 'إيقاف الرد';
    sendBtn.classList.add('is-streaming');
    sendBtn.disabled = false;
  } else {
    sendBtn.innerHTML = SEND_ICON_HTML;
    sendBtn.title = 'إرسال';
    sendBtn.classList.remove('is-streaming');
    sendBtn.disabled = hasPendingUploads();
  }
}

function finishModelResponse(thinkingBubble, res) {
  thinkingBubble?.closest('.msg-row')?.remove();
  const payload = {
    images: res.images || [],
    files: res.files || [],
    polls: res.polls || [],
    cards: res.cards || [],
  };
  const replyText =
    res.reply ||
    (payload.files.length
      ? 'تم تجهيز الملف بنجاح.'
      : payload.images.length
        ? 'تم التقاط الصورة بنجاح.'
        : payload.polls.length
          ? 'جهزتلك الأسئلة — اختار إجابتك:'
          : 'تم.');
  const msgIndex = (getActiveThread()?.messages || []).length;
  appendBubble('model', replyText, { ...payload, msgIndex });
  appendMessageToActiveThread('model', replyText, payload);
  if (res.suggested_title) setActiveThreadTitle(res.suggested_title);
  renderSuggestionsBar(getActiveThread()?.messages || []);
  fetchDashboard().then(renderDashboardData).catch(() => {});
}

function getActiveThreadHistory(limit = 12) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  return cur.messages
    .slice(-limit)
    .filter((m) => m && typeof m.content === 'string' && m.content.trim())
    .map((m) => ({ role: m.role === 'user' ? 'user' : 'model', content: m.content.slice(0, 3500) }));
}

async function runStreamingTurn({ payload, thinkingBubble, thinkingCtx, userBubble, msgIndex, retry }) {
  const stopThinking = startThinkingIndicator(thinkingBubble, thinkingCtx);
  const controller = new AbortController();
  activeAbort = controller;
  setSendButtonMode('stop');

  const scrollWrap = document.getElementById('chat-messages');
  let streamedText = '';
  let streamBox = null;
  let rafPending = false;
  let sawAnyEvent = false;
  let thinkingActive = true;

  const endThinking = () => {
    if (!thinkingActive) return;
    thinkingActive = false;
    stopThinking?.();
  };

  const paintStream = () => {
    rafPending = false;
    if (!streamBox) return;
    streamBox.textContent = streamedText;
    if (scrollWrap) scrollWrap.scrollTop = scrollWrap.scrollHeight;
  };

  const onEvent = (ev) => {
    sawAnyEvent = true;
    if (ev.type === 'reaction' && ev.reaction) {
      applyReactionToBubble(userBubble, ev.reaction);
      setMessageReactionAt(msgIndex, ev.reaction);
    } else if (ev.type === 'status' && ev.text) {
      stopThinking?.pushStep?.(ev.text);
    } else if (ev.type === 'delta' && ev.text) {
      if (!streamBox) {
        endThinking();
        thinkingBubble.innerHTML = '';
        streamBox = document.createElement('div');
        streamBox.className = 'msg-text is-streaming';
        thinkingBubble.appendChild(streamBox);
      }
      streamedText += ev.text;
      if (!rafPending) {
        rafPending = true;
        requestAnimationFrame(paintStream);
      }
    }
  };

  try {
    const done = await streamChatMessage(payload, { signal: controller.signal, onEvent });
    if (!done) throw new Error('stream ended without result');
    endThinking();
    if (done.reaction && !userBubble?.querySelector('.msg-reaction-pill')) {
      applyReactionToBubble(userBubble, done.reaction);
      setMessageReactionAt(msgIndex, done.reaction);
    }
    finishModelResponse(thinkingBubble, done);
  } catch (err) {
    endThinking();
    if (controller.signal.aborted) {
      thinkingBubble?.closest('.msg-row')?.remove();
      const partial = streamedText.trim();
      const stoppedText = partial ? `${partial}\n\n— تم إيقاف الرد —` : 'تم إيقاف الرد.';
      const idx = (getActiveThread()?.messages || []).length;
      appendBubble('model', stoppedText, { msgIndex: idx });
      appendMessageToActiveThread('model', stoppedText);
    } else if (!sawAnyEvent) {
      try {
        const res = await sendChatMessage(payload);
        if (res.reaction) {
          applyReactionToBubble(userBubble, res.reaction);
          setMessageReactionAt(msgIndex, res.reaction);
        }
        finishModelResponse(thinkingBubble, res);
      } catch (fallbackErr) {
        if (isLikelyNetworkError(fallbackErr)) queueAutoResumeOnOnline(retry, thinkingBubble);
        else renderFriendlyErrorBubble(thinkingBubble, retry);
      }
    } else if (isLikelyNetworkError(err)) {
      queueAutoResumeOnOnline(retry, thinkingBubble);
    } else {
      renderFriendlyErrorBubble(thinkingBubble, retry);
    }
  } finally {
    activeAbort = null;
  }
}

async function sendTextWithAttachment(rawText, filesList = []) {
  if (sending || hasPendingUploads()) return;
  const list = Array.isArray(filesList) ? filesList.filter(Boolean) : [];
  if (!rawText && !list.length) return;
  const input = document.getElementById('chat-input');

  sending = true;
  const historyPayload = getActiveThreadHistory(12);
  const msgIndex = (getActiveThread()?.messages || []).length;
  const userImages = list
    .filter((f) => f.mime?.startsWith('image/') && f.base64)
    .map((f) => ({ data_url: f.base64, caption: f.name }));
  const userFiles = list
    .filter((f) => !f.mime?.startsWith('image/'))
    .map((f) => ({ filename: f.name, mime: f.mime, data_url: f.base64, size_kb: 0, is_user_chip: true }));

  const firstObj = list[0] || null;
  const firstIsImg = Boolean(firstObj?.mime?.startsWith('image/'));
  const uploadedIds = list.map((f) => f.fileId).filter(Boolean);
  const isFirstTurn = !getActiveThread()?.messages?.length;

  const userBubble = appendBubble('user', rawText, { msgIndex, images: userImages, files: userFiles });
  const fallbackLabel = list.map((f) => f.name).join(' + ');
  appendMessageToActiveThread('user', rawText || `[مرفق: ${fallbackLabel}]`, { images: userImages, files: userFiles });
  const thinkingBubble = appendBubble('model', '');

  const prefix = getActivePersonaPrefix();
  const outgoingMessage = rawText && prefix ? `${prefix}${rawText}` : rawText;

  try {
    await runStreamingTurn({
      payload: {
        message: outgoingMessage,
        threadId: getActiveThread()?.id || null,
        fileId: uploadedIds.length === 1 ? uploadedIds[0] : null,
        fileIds: uploadedIds.length ? uploadedIds : null,
        imageBase64: !uploadedIds.length && firstIsImg ? firstObj.base64 : null,
        imageMime: !uploadedIds.length && firstIsImg ? firstObj.mime : null,
        fileBase64: !uploadedIds.length && firstObj ? firstObj.base64 : null,
        fileMime: firstObj ? firstObj.mime : null,
        fileName: firstObj ? firstObj.name : null,
        history: historyPayload,
        wantTitle: isFirstTurn,
      },
      thinkingBubble,
      thinkingCtx: { text: rawText, fileCount: list.length, hasImage: userImages.length > 0, hasDoc: userFiles.length > 0 },
      userBubble,
      msgIndex,
      retry: () => sendTextWithAttachment(rawText, list),
    });
  } finally {
    sending = false;
    setSendButtonMode('send');
    input?.focus();
    chatQueue.drainIfReady();
  }
}

async function resendOrphanUserMessage(rawText) {
  const clean = String(rawText || '').trim();
  if (!clean || sending) return;
  sending = true;
  const historyPayload = getActiveThreadHistory(12).slice(0, -1);
  const msgIndex = Math.max(0, (getActiveThread()?.messages || []).length - 1);
  const thinkingBubble = appendBubble('model', '');
  try {
    await runStreamingTurn({
      payload: { message: clean, threadId: getActiveThread()?.id || null, history: historyPayload },
      thinkingBubble,
      thinkingCtx: { text: clean },
      userBubble: null,
      msgIndex,
      retry: () => resendOrphanUserMessage(clean),
    });
  } finally {
    sending = false;
    setSendButtonMode('send');
    chatQueue.drainIfReady();
  }
}

export async function triggerSend(overrideText = null, { mode = 'auto' } = {}) {
  const input = document.getElementById('chat-input');
  let rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  const files = getPendingFiles();
  if (!rawText && !files.length) return;
  const quoted = overrideText === null ? consumeActiveQuote() : '';
  if (quoted) {
    rawText = `بخصوص الجزء ده:\n«${quoted}»\n\n${rawText}`;
  }
  if (input && overrideText === null) input.value = '';
  clearAttachment();
  if (sending) {
    const item = { id: `q_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, text: rawText, files };
    if (mode === 'interrupt') {
      chatQueue.hideQueueChoiceBar();
      chatQueue.interruptAndSendItem(item);
    } else if (mode === 'queue') {
      chatQueue.hideQueueChoiceBar();
      chatQueue.enqueueItem(rawText, files);
    } else {
      chatQueue.showQueueChoiceBar(item);
    }
    return;
  }
  await sendTextWithAttachment(rawText, files);
}

export async function sendVoiceNote(audioBase64, audioMime = 'audio/webm') {
  if (sending || !audioBase64) return;
  const sendBtn = document.getElementById('send-btn');
  sending = true;
  if (sendBtn) sendBtn.disabled = true;
  const historyPayload = getActiveThreadHistory(12);
  const msgIndex = (getActiveThread()?.messages || []).length;
  const userBubble = appendBubble('user', 'رسالة صوتية', { msgIndex });
  appendMessageToActiveThread('user', 'رسالة صوتية');
  const thinkingBubble = appendBubble('model', '');
  const stopThinking = startThinkingIndicator(thinkingBubble, { isVoice: true });
  try {
    const res = await sendChatMessage({
      message: '',
      threadId: getActiveThread()?.id || null,
      audioBase64,
      audioMime,
      history: historyPayload,
    });
    stopThinking?.();
    if (res.transcript && userBubble) {
      const tb = userBubble.querySelector('.msg-text');
      if (tb) tb.textContent = res.transcript;
    }
    if (res.reaction) {
      applyReactionToBubble(userBubble, res.reaction);
      setMessageReactionAt(msgIndex, res.reaction);
    }
    finishModelResponse(thinkingBubble, res);
  } catch (_) {
    stopThinking?.();
    renderFriendlyErrorBubble(thinkingBubble, () => sendVoiceNote(audioBase64, audioMime));
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
    chatQueue.drainIfReady();
  }
}

export function bindChatComposer() {
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const attachBtn = document.getElementById('attach-btn');
  const attachPop = document.getElementById('attach-popover');
  const cameraInput = document.getElementById('camera-file-input');
  const galleryInput = document.getElementById('gallery-file-input');
  const docInput = document.getElementById('image-file-input');
  const clearBtn = document.getElementById('clear-attach-btn');
  const cardEl = document.getElementById('composer-card');
  const isSending = () => sending;

  chatQueue.bindChoiceControls(input);
  initChatExtras();

  document.getElementById('new-chat-btn')?.addEventListener('click', () => {
    chatQueue.clearAll();
    clearActiveQuote();
    activeAbort?.abort();
    createNewThread();
    switchView('chat');
    renderWelcomeAndHistory([]);
    input?.focus();
  });

  const isTouchMobile =
    window.matchMedia?.('(pointer: coarse)')?.matches ||
    /Mobi|Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');

  sendBtn?.addEventListener('click', () => {
    if (sending && activeAbort) {
      activeAbort.abort();
      return;
    }
    triggerSend();
  });
  input?.addEventListener('keydown', (e) => {
    if (isTouchMobile || e.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      triggerSend();
    }
  });

  const inlineCam = initInlineCamera({
    onCapture: (file, meta = {}) => {
      if (meta.auto) showToast('تم التقاط الصورة — اكتب سؤالك أو اضغط إرسال');
      handleSelectedFile(file, { suggestedPrompt: meta.prompt || '', isSending });
    },
    fallbackInput: cameraInput,
  });

  attachBtn?.addEventListener('click', (e) => {
    e.stopPropagation();
    attachPop?.classList.toggle('open');
  });
  attachPop?.querySelectorAll('[data-pick]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const kind = btn.dataset.pick;
      attachPop.classList.remove('open');
      if (kind === 'camera') inlineCam.open();
      else if (kind === 'gallery') galleryInput?.click();
      else docInput?.click();
    });
  });
  document.addEventListener('click', (e) => {
    if (attachPop && !attachPop.contains(e.target) && !attachBtn?.contains(e.target)) {
      attachPop.classList.remove('open');
    }
  });

  clearBtn?.addEventListener('click', clearAttachment);
  [cameraInput, galleryInput, docInput].forEach((inp) => {
    inp?.addEventListener('change', () => {
      const files = Array.from(inp.files || []).slice(0, MAX_ATTACH_FILES - getPendingFiles().length);
      inp.value = '';
      files.forEach((f) => handleSelectedFile(f, { isSending }));
    });
  });

  input?.addEventListener('paste', (e) => {
    const items = e.clipboardData?.items || [];
    for (const it of items) {
      if (it.kind === 'file') {
        const f = it.getAsFile();
        if (f) {
          e.preventDefault();
          handleSelectedFile(f, { isSending });
          break;
        }
      }
    }
  });

  if (cardEl) {
    cardEl.addEventListener('dragover', (e) => {
      e.preventDefault();
      cardEl.classList.add('is-dragover');
    });
    cardEl.addEventListener('dragleave', () => cardEl.classList.remove('is-dragover'));
    cardEl.addEventListener('drop', (e) => {
      e.preventDefault();
      cardEl.classList.remove('is-dragover');
      const files = Array.from(e.dataTransfer?.files || []).slice(0, MAX_ATTACH_FILES - getPendingFiles().length);
      files.forEach((f) => handleSelectedFile(f, { isSending }));
    });
  }
}
