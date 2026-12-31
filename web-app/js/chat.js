// Slim Chat view controller: live SSE streaming + Stop, message dispatch & composer wiring
import { fetchCloudThreadById, fetchDashboard, sendChatMessage, streamChatMessage } from './api.js';
import {
  clearAttachment,
  detachPendingFilesForSend,
  getPendingFiles,
  handleSelectedFile,
  MAX_ATTACH_FILES,
} from './attachments.js';
import { initInlineCamera } from './camera.js';
import { renderDashboardData } from './dashboard.js';
import { startThinkingIndicator } from './thinking.js';
import {
  appendMessageToThread,
  createNewThread,
  ensureActiveThread,
  getActiveThread,
  getThreadById,
  setThreadMessageReactionAt,
  setThreadTitle,
  updateThreadMessageContentAt,
} from './threads.js';
import { showToast, switchView } from './ui.js';
import { navigateTo, updateDocumentTitle } from './router.js';
import { initNetworkResilience, isLikelyNetworkError, queueAutoResumeOnOnline } from './net-resilience.js';
import { createChatQueue } from './chat-queue.js';
import { clearActiveQuote, consumeActiveQuote, initChatExtras } from './chat-extras.js';
import {
  getActivePersonaPrefix,
  refreshDynamicSuggestions,
  renderSuggestionsBar,
  setDynamicSuggestions,
  setSuggestionPickHandler,
} from './chat-suggestions.js';
import {
  appendBubble,
  applyReactionToBubble,
  attachVideoBadgesToBubble,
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
    sendBtn.disabled = false;
  }
}

function isViewingThread(threadId) {
  return Boolean(threadId && getActiveThread()?.id === threadId);
}

function finishModelResponse(thinkingBubble, res, originThreadId) {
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
  const targetThread = getThreadById(originThreadId) || getActiveThread();
  const msgIndex = (targetThread?.messages || []).length;
  appendMessageToThread(originThreadId, 'model', replyText, payload);
  if (res.suggested_title) {
    setThreadTitle(originThreadId, res.suggested_title);
    if (isViewingThread(originThreadId)) {
      updateDocumentTitle({ name: 'chat', threadId: originThreadId }, res.suggested_title);
    }
  }
  if (isViewingThread(originThreadId)) {
    appendBubble('model', replyText, { ...payload, msgIndex, ts: Date.now() });
    renderSuggestionsBar(getActiveThread()?.messages || []);
  }
  fetchDashboard().then(renderDashboardData).catch(() => {});
  refreshDynamicSuggestions().catch(() => {});
}

function getActiveThreadHistory(limit = 12) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  return cur.messages
    .slice(-limit)
    .filter((m) => m && typeof m.content === 'string' && m.content.trim())
    .map((m) => ({ role: m.role === 'user' ? 'user' : 'model', content: m.content.slice(0, 3500) }));
}

async function runStreamingTurn({ payload, thinkingBubble, thinkingCtx, userBubble, msgIndex, originThreadId, retry }) {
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
    if (!streamBox || !streamBox.isConnected) return;
    streamBox.textContent = streamedText;
    if (scrollWrap && isViewingThread(originThreadId)) scrollWrap.scrollTop = scrollWrap.scrollHeight;
  };

  const onEvent = (ev) => {
    sawAnyEvent = true;
    if (ev.type === 'reaction' && ev.reaction) {
      if (userBubble?.isConnected && isViewingThread(originThreadId)) {
        applyReactionToBubble(userBubble, ev.reaction);
      }
      setThreadMessageReactionAt(originThreadId, msgIndex, ev.reaction);
    } else if (ev.type === 'thread_title_updated' && ev.title) {
      const targetTid = ev.thread_id || originThreadId;
      setThreadTitle(targetTid, ev.title);
      if (isViewingThread(targetTid)) {
        updateDocumentTitle({ name: 'chat', threadId: targetTid }, ev.title);
      }
    } else if (ev.type === 'video_ready' && Array.isArray(ev.videos) && ev.videos.length) {
      if (userBubble?.isConnected && isViewingThread(originThreadId)) {
        attachVideoBadgesToBubble(userBubble, ev.videos);
      }
    } else if (ev.type === 'status' && (ev.label || ev.text)) {
      stopThinking?.pushStep?.(ev.label || ev.text);
    } else if (ev.type === 'delta' && ev.text) {
      if (!streamBox && thinkingBubble?.isConnected) {
        endThinking();
        thinkingBubble.innerHTML = '';
        streamBox = document.createElement('div');
        streamBox.className = 'msg-text is-streaming';
        thinkingBubble.appendChild(streamBox);
      }
      streamedText += ev.text;
      if (streamBox && !rafPending) {
        rafPending = true;
        requestAnimationFrame(paintStream);
      }
    }
  };

  try {
    const done = await streamChatMessage(payload, { signal: controller.signal, onEvent });
    if (!done) throw new Error('stream ended without result');
    endThinking();
    if (done.reaction) {
      if (userBubble?.isConnected && isViewingThread(originThreadId) && !userBubble.querySelector('.msg-reaction-pill')) {
        applyReactionToBubble(userBubble, done.reaction);
      }
      setThreadMessageReactionAt(originThreadId, msgIndex, done.reaction);
    }
    finishModelResponse(thinkingBubble, done, originThreadId);
  } catch (err) {
    endThinking();
    if (controller.signal.aborted) {
      thinkingBubble?.closest('.msg-row')?.remove();
      const partial = streamedText.trim();
      const stoppedText = partial ? `${partial}\n\n— تم إيقاف الرد —` : 'تم إيقاف الرد.';
      const targetThread = getThreadById(originThreadId) || getActiveThread();
      const idx = (targetThread?.messages || []).length;
      appendMessageToThread(originThreadId, 'model', stoppedText);
      if (isViewingThread(originThreadId)) {
        appendBubble('model', stoppedText, { msgIndex: idx });
      }
    } else if (err?.isIdleTimeout) {
      renderFriendlyErrorBubble(thinkingBubble, retry);
    } else if (!sawAnyEvent) {
      try {
        const res = await sendChatMessage({ ...payload, signal: controller.signal });
        if (res.reaction) {
          if (userBubble?.isConnected && isViewingThread(originThreadId)) {
            applyReactionToBubble(userBubble, res.reaction);
          }
          setThreadMessageReactionAt(originThreadId, msgIndex, res.reaction);
        }
        finishModelResponse(thinkingBubble, res, originThreadId);
      } catch (fallbackErr) {
        if (controller.signal.aborted) {
          thinkingBubble?.closest('.msg-row')?.remove();
        } else if (isLikelyNetworkError(fallbackErr)) {
          queueAutoResumeOnOnline(retry, thinkingBubble);
        } else {
          renderFriendlyErrorBubble(thinkingBubble, retry);
        }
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
  if (sending) return;
  const list = Array.isArray(filesList) ? filesList.filter(Boolean) : [];
  if (!rawText && !list.length) return;
  const input = document.getElementById('chat-input');

  const historyPayload = getActiveThreadHistory(12);
  const userImages = list
    .filter((f) => f.mime?.startsWith('image/') && (f.base64 || f.previewUrl))
    .map((f) => ({ data_url: f.base64 || f.previewUrl, caption: f.name }));
  const userFiles = list
    .filter((f) => !f.mime?.startsWith('image/'))
    .map((f) => ({ filename: f.name, mime: f.mime, data_url: f.base64, size_kb: Math.max(0, Math.round((f.size || 0) / 1024)), is_user_chip: true }));

  const fallbackLabel = list.map((f) => f.name).join(' + ');
  const originThread = ensureActiveThread(rawText || `[مرفق: ${fallbackLabel}]`);
  const originThreadId = originThread.id;
  const isFirstTurn = !originThread.messages?.length;
  if (isFirstTurn) {
    navigateTo({ name: 'chat', threadId: originThreadId }, { replace: true, title: originThread.title });
  }
  const msgIndex = (originThread.messages || []).length;

  const userBubble = appendBubble('user', rawText, { msgIndex, images: userImages, files: userFiles });
  appendMessageToThread(originThreadId, 'user', rawText || `[مرفق: ${fallbackLabel}]`, { images: userImages, files: userFiles });

  const prefix = getActivePersonaPrefix();
  const outgoingMessage = rawText && prefix ? `${prefix}${rawText}` : rawText;
  const thinkingCtx = { text: rawText, fileCount: list.length, hasImage: userImages.length > 0, hasDoc: userFiles.length > 0 };

  const buildPayloadFromList = () => {
    const readyList = list.filter((f) => !f.uploadError && !f.cancelled);
    const firstObj = readyList[0] || null;
    const firstIsImg = Boolean(firstObj?.mime?.startsWith('image/'));
    const uploadedIds = readyList.map((f) => f.fileId).filter(Boolean);
    return {
      message: outgoingMessage,
      threadId: originThreadId,
      fileId: uploadedIds.length === 1 ? uploadedIds[0] : null,
      fileIds: uploadedIds.length ? uploadedIds : null,
      imageBase64: !uploadedIds.length && firstIsImg ? firstObj.base64 : null,
      imageMime: !uploadedIds.length && firstIsImg ? firstObj.mime : null,
      fileBase64: !uploadedIds.length && firstObj ? firstObj.base64 : null,
      fileMime: firstObj ? firstObj.mime : null,
      fileName: firstObj ? firstObj.name : null,
      history: historyPayload,
      wantTitle: isFirstTurn,
    };
  };

  let activeAssistantEl = null;

  const recoverOrRetry = async () => {
    try {
      const res = await fetchCloudThreadById(originThreadId);
      const msgs = res?.thread?.messages;
      if (Array.isArray(msgs) && msgs.length > msgIndex + 1) {
        const last = msgs[msgs.length - 1];
        if (last && last.role === 'model' && (last.content || last.files?.length || last.images?.length)) {
          finishModelResponse(
            activeAssistantEl,
            {
              reply: last.content || '',
              images: last.images || [],
              files: last.files || [],
              polls: last.polls || [],
              cards: last.cards || [],
              suggested_title: res.thread.title || '',
            },
            originThreadId,
          );
          activeAssistantEl = null;
          return;
        }
      }
    } catch (_) {}
    await executeAttempt();
  };

  const executeAttempt = async () => {
    if (sending) return;
    sending = true;
    const thinkingBubble =
      activeAssistantEl && activeAssistantEl.isConnected
        ? activeAssistantEl
        : isViewingThread(originThreadId)
          ? appendBubble('model', '')
          : null;
    activeAssistantEl = thinkingBubble;
    if (thinkingBubble?.isConnected) {
      thinkingBubble.textContent = '';
    }
    try {
      const inflight = list.filter((f) => f.uploading && f.uploadPromise);
      if (inflight.length) {
        setSendButtonMode('stop');
        const uploadAbort = new AbortController();
        activeAbort = uploadAbort;
        uploadAbort.signal.addEventListener('abort', () => {
          inflight.forEach((f) => {
            f.cancelled = true;
            try { f.abortCtrl?.abort(); } catch (_) {}
          });
        });
        const renderUploadPct = () => {
          if (!thinkingBubble?.isConnected) return;
          const avg = Math.round(list.reduce((s, f) => s + (Number(f.pct) || 0), 0) / Math.max(1, list.length));
          thinkingBubble.textContent = `جاري رفع المرفقات (${Math.min(99, avg)}%)...`;
        };
        renderUploadPct();
        inflight.forEach((f) => { f.onProgressChange = renderUploadPct; });
        await Promise.allSettled(inflight.map((f) => f.uploadPromise));
        inflight.forEach((f) => { f.onProgressChange = null; });
        activeAbort = null;
        if (uploadAbort.signal.aborted) {
          thinkingBubble?.closest('.msg-row')?.remove();
          activeAssistantEl = null;
          return;
        }
        if (!rawText && !list.some((f) => f.fileId || f.base64)) {
          if (thinkingBubble?.isConnected) thinkingBubble.textContent = 'تعذّر رفع المرفقات — حاول مرة أخرى.';
          return;
        }
        if (thinkingBubble?.isConnected) thinkingBubble.textContent = '';
      }

      const payload = buildPayloadFromList();
      await runStreamingTurn({
        payload,
        thinkingBubble,
        thinkingCtx,
        userBubble,
        msgIndex,
        originThreadId,
        retry: () => recoverOrRetry(),
      });
    } finally {
      sending = false;
      setSendButtonMode('send');
      input?.focus();
      chatQueue.drainIfReady();
    }
  };

  await executeAttempt();
}

async function resendOrphanUserMessage(rawText) {
  const clean = String(rawText || '').trim();
  if (!clean || sending) return;
  const originThread = ensureActiveThread(clean);
  const originThreadId = originThread.id;
  const historyPayload = getActiveThreadHistory(12).slice(0, -1);
  const msgIndex = Math.max(0, (originThread.messages || []).length - 1);

  let activeAssistantEl = null;

  const recoverOrRetry = async () => {
    try {
      const res = await fetchCloudThreadById(originThreadId);
      const msgs = res?.thread?.messages;
      if (Array.isArray(msgs) && msgs.length > msgIndex + 1) {
        const last = msgs[msgs.length - 1];
        if (last && last.role === 'model' && (last.content || last.files?.length || last.images?.length)) {
          finishModelResponse(
            activeAssistantEl,
            {
              reply: last.content || '',
              images: last.images || [],
              files: last.files || [],
              polls: last.polls || [],
              cards: last.cards || [],
              suggested_title: res.thread.title || '',
            },
            originThreadId,
          );
          activeAssistantEl = null;
          return;
        }
      }
    } catch (_) {}
    await executeAttempt();
  };

  const executeAttempt = async () => {
    if (sending) return;
    sending = true;
    const thinkingBubble =
      activeAssistantEl && activeAssistantEl.isConnected
        ? activeAssistantEl
        : isViewingThread(originThreadId)
          ? appendBubble('model', '')
          : null;
    activeAssistantEl = thinkingBubble;
    if (thinkingBubble?.isConnected) {
      thinkingBubble.textContent = '';
    }
    try {
      await runStreamingTurn({
        payload: { message: clean, threadId: originThreadId, history: historyPayload },
        thinkingBubble,
        thinkingCtx: { text: clean },
        userBubble: null,
        msgIndex,
        originThreadId,
        retry: () => recoverOrRetry(),
      });
    } finally {
      sending = false;
      setSendButtonMode('send');
      chatQueue.drainIfReady();
    }
  };

  await executeAttempt();
}

export async function triggerSend(overrideText = null, { mode = 'auto' } = {}) {
  const input = document.getElementById('chat-input');
  let rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  const files = detachPendingFilesForSend();
  if (!rawText && !files.length) return;
  if (typeof window.__a3melyPendingShareFork === 'function') {
    const forkFn = window.__a3melyPendingShareFork;
    window.__a3melyPendingShareFork = null;
    forkFn();
  }
  const quoted = overrideText === null ? consumeActiveQuote() : '';
  if (quoted) {
    rawText = `بخصوص الجزء ده:\n«${quoted}»\n\n${rawText}`;
  }
  if (input && overrideText === null) {
    input.value = '';
    autoGrowComposer(input);
  }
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
  if (typeof window.__a3melyPendingShareFork === 'function') {
    const forkFn = window.__a3melyPendingShareFork;
    window.__a3melyPendingShareFork = null;
    forkFn();
  }
  const historyPayload = getActiveThreadHistory(12);
  const originThread = ensureActiveThread('رسالة صوتية');
  const originThreadId = originThread.id;
  const msgIndex = (originThread.messages || []).length;
  const userBubble = appendBubble('user', 'رسالة صوتية', { msgIndex });
  appendMessageToThread(originThreadId, 'user', 'رسالة صوتية');

  const executeVoiceAttempt = async () => {
    if (sending) return;
    sending = true;
    const controller = new AbortController();
    activeAbort = controller;
    setSendButtonMode('stop');
    const thinkingBubble = isViewingThread(originThreadId) ? appendBubble('model', '') : null;
    const stopThinking = startThinkingIndicator(thinkingBubble, { isVoice: true });
    try {
      const res = await sendChatMessage({
        message: '',
        threadId: originThreadId,
        audioBase64,
        audioMime,
        history: historyPayload,
        signal: controller.signal,
      });
      stopThinking?.();
      if (res.transcript) {
        updateThreadMessageContentAt(originThreadId, msgIndex, res.transcript);
        if (userBubble?.isConnected && isViewingThread(originThreadId)) {
          const tb = userBubble.querySelector('.msg-text');
          if (tb) tb.textContent = res.transcript;
        }
      }
      if (res.reaction) {
        if (userBubble?.isConnected && isViewingThread(originThreadId)) {
          applyReactionToBubble(userBubble, res.reaction);
        }
        setThreadMessageReactionAt(originThreadId, msgIndex, res.reaction);
      }
      finishModelResponse(thinkingBubble, res, originThreadId);
    } catch (err) {
      stopThinking?.();
      if (controller.signal.aborted) {
        thinkingBubble?.closest('.msg-row')?.remove();
      } else if (isLikelyNetworkError(err)) {
        queueAutoResumeOnOnline(() => executeVoiceAttempt(), thinkingBubble);
      } else {
        renderFriendlyErrorBubble(thinkingBubble, () => executeVoiceAttempt());
      }
    } finally {
      activeAbort = null;
      sending = false;
      setSendButtonMode('send');
      chatQueue.drainIfReady();
    }
  };

  await executeVoiceAttempt();
}

function autoGrowComposer(el) {
  if (!el) return;
  el.style.height = 'auto';
  const maxH = 240;
  const nextH = Math.min(el.scrollHeight, maxH);
  el.style.height = `${Math.max(36, nextH)}px`;
  el.style.overflowY = el.scrollHeight > maxH ? 'auto' : 'hidden';
}

export function bindChatComposer() {
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const attachBtn = document.getElementById('attach-btn');
  const attachPop = document.getElementById('attach-popover');
  const cameraInput = document.getElementById('camera-file-input');
  const galleryInput = document.getElementById('gallery-file-input');
  const docInput = document.getElementById('image-file-input');
  const cardEl = document.getElementById('composer-card');
  const isSending = () => sending;

  chatQueue.bindChoiceControls(input);
  initChatExtras();

  document.getElementById('new-chat-btn')?.addEventListener('click', () => {
    window.__a3melyPendingShareFork = null;
    chatQueue.clearAll();
    clearActiveQuote();
    activeAbort?.abort();
    createNewThread();
    switchView('chat');
    navigateTo('/');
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
  input?.addEventListener('input', () => autoGrowComposer(input));
  input?.addEventListener('paste', () => requestAnimationFrame(() => autoGrowComposer(input)));
  autoGrowComposer(input);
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
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const kind = btn.dataset.pick;
      attachPop.classList.remove('open');
      if (kind === 'camera') {
        inlineCam.open();
      } else if (kind === 'gallery' && galleryInput) {
        galleryInput.value = '';
        galleryInput.click();
      } else if (docInput) {
        docInput.value = '';
        docInput.click();
      }
    });
  });
  document.addEventListener('click', (e) => {
    if (attachPop && !attachPop.contains(e.target) && !attachBtn?.contains(e.target)) {
      attachPop.classList.remove('open');
    }
  });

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
