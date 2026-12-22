// Slim Chat view controller: multi-file upload (Images/PDF/Word/Excel) + inline Edit & Resend
import { exportReplyExcel, exportReplyPdf, fetchDashboard, mutateTask, sendChatMessage, uploadAttachmentFile } from './api.js';
import { initInlineCamera } from './camera.js';
import { getUserName, QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { openPreviewModal } from './preview-modal.js';
import {
  buildModelActionBar,
  buildUserActionBar,
  renderAttachments,
  renderFormattedText,
} from './renderers.js';
import { startThinkingIndicator } from './thinking.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  deleteMessageAt,
  getActiveThread,
  setActiveThreadTitle,
  setMessageReactionAt,
  truncateActiveThreadFrom,
} from './threads.js';
import { confirmDialog, showToast, switchView } from './ui.js';

const FILE_ACCEPT = 'image/*,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.md,.json';
const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
const MAX_ATTACH_FILES = 3;

let pendingFiles = []; // [{ id, base64, mime, name, size, fileId, statusText, pct }]
let pendingUploadsCount = 0;
let sending = false;
let activeMode = 'chat';
let activeSuggestions = [...QUICK_PROMPTS];

export function setDynamicSuggestions(list) {
  if (Array.isArray(list) && list.length) {
    activeSuggestions = list.slice(0, 4);
    renderSuggestionsBar();
  }
}

function renderSuggestionsBar() {
  const sugWrap = document.getElementById('hero-suggestions');
  if (!sugWrap) return;
  sugWrap.innerHTML = '';
  activeSuggestions.forEach((raw) => {
    const clean = String(raw || '').replace(/^[^\u0600-\u06FFa-zA-Z0-9]+/, '').trim();
    if (!clean) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'suggest-pill';
    btn.textContent = clean;
    btn.onclick = () => triggerSend(clean);
    sugWrap.appendChild(btn);
  });
}

function compressImageIfNeeded(file, maxDim = 1280, quality = 0.78) {
  return new Promise((resolve) => {
    if (!file || !String(file.type || '').startsWith('image/') || file.size < 220 * 1024) {
      resolve(file);
      return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      let { width, height } = img;
      if (width <= maxDim && height <= maxDim && file.size < 450 * 1024) {
        resolve(file);
        return;
      }
      const scale = Math.min(1, maxDim / Math.max(width, height));
      width = Math.max(1, Math.round(width * scale));
      height = Math.max(1, Math.round(height * scale));
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      canvas.getContext('2d').drawImage(img, 0, 0, width, height);
      canvas.toBlob(
        (blob) => {
          if (blob && blob.size < file.size) {
            resolve(new File([blob], (file.name || 'photo').replace(/\.\w+$/, '.jpg'), { type: 'image/jpeg' }));
          } else {
            resolve(file);
          }
        },
        'image/jpeg',
        quality
      );
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(file);
    };
    img.src = url;
  });
}

function readFileAsDataUrl(file, onProgress = null) {
  return new Promise((resolve, reject) => {
    if (!file) return reject(new Error('no file'));
    if (file.size > MAX_UPLOAD_BYTES) {
      showToast('حجم الملف أكبر من 15 ميجا');
      return reject(new Error('too large'));
    }
    const reader = new FileReader();
    reader.onprogress = (e) => {
      if (typeof onProgress === 'function' && e.lengthComputable && e.total > 0) {
        onProgress(Math.min(99, Math.round((e.loaded / e.total) * 100)));
      }
    };
    reader.onload = () => {
      if (typeof onProgress === 'function') onProgress(100);
      resolve({
        base64: String(reader.result || ''),
        mime: file.type || 'application/octet-stream',
        name: file.name || 'file',
        size: file.size || 0,
      });
    };
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

export function renderWelcomeAndHistory(messages = []) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  const sugWrap = document.getElementById('hero-suggestions');
  if (!wrap || !body) return;
  wrap.innerHTML = '';

  renderSuggestionsBar();

  if (!messages.length) {
    body.classList.add('is-empty');
    const name = getUserName();
    const hour = new Date().getHours();
    const timeGreeting = hour < 12 ? 'صباح الخير' : hour < 18 ? 'أهلاً بك' : 'مساء الخير';
    const headlines = name
      ? [
          `${timeGreeting}، ${name}`,
          `بماذا أساعدك اليوم يا ${name}؟`,
          `ما الذي نعمل عليه الآن يا ${name}؟`,
          `جاهز لأي فكرة أو مهمة يا ${name}`,
          `كيف يمكنني مساعدتك، ${name}؟`,
        ]
      : [
          `${timeGreeting} في A3MELY`,
          'بماذا أساعدك اليوم؟',
          'ما الذي نعمل عليه الآن؟',
          'جاهز لأي فكرة أو مهمة',
          'كيف يمكنني مساعدتك؟',
        ];
    const subtitles = [
      'اسأل، لخّص ملفاً، نظّم مهامك، أو ابحث عن أي معلومة.',
      'اكتب طلبك أو ارفع ملفاً أو صورة لنبدأ فوراً.',
      'مساعدك اليومي للكتابة، البحث، الدراسة، وتنظيم وقتك.',
    ];
    const hText = headlines[Math.floor(Math.random() * headlines.length)];
    const sText = subtitles[Math.floor(Math.random() * subtitles.length)];

    const hero = document.createElement('div');
    hero.className = 'hero-greeting';
    const h2 = document.createElement('h2');
    h2.textContent = hText;
    const p = document.createElement('p');
    p.textContent = sText;
    hero.append(h2, p);
    wrap.appendChild(hero);
    return;
  }

  body.classList.remove('is-empty');
  const frag = document.createDocumentFragment();
  messages.forEach((m, idx) => {
    const rowEl = appendBubble(m.role === 'user' ? 'user' : 'model', m.content, {
      images: m.images || [],
      files: m.files || [],
      polls: m.polls || [],
      cards: m.cards || [],
      reaction: m.reaction || '',
      msgIndex: idx,
      autoScroll: false,
      targetWrap: frag,
    });
    return rowEl;
  });
  wrap.appendChild(frag);
  // If user refreshed while the last turn had no reply yet, show a clean resume/retry bar instead of a dead chat
  if (!sending && messages.length && messages[messages.length - 1]?.role === 'user') {
    const lastUser = messages[messages.length - 1];
    const row = document.createElement('div');
    row.className = 'msg-row model';
    const av = document.createElement('img');
    av.className = 'model-avatar';
    av.src = '/assets/icon.png';
    av.alt = 'A3MELY';
    const bubble = document.createElement('div');
    bubble.className = 'msg-bubble';
    const bar = document.createElement('div');
    bar.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;';
    const txt = document.createElement('span');
    txt.textContent = 'لم يكتمل الرد — ربما تم تحديث الصفحة أثناء التنفيذ.';
    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.className = 'small-btn';
    retryBtn.textContent = 'إعادة الإرسال';
    retryBtn.onclick = () => {
      row.remove();
      resendOrphanUserMessage(lastUser?.content || '');
    };
    bar.append(txt, retryBtn);
    bubble.appendChild(bar);
    row.append(av, bubble);
    wrap.appendChild(row);
  }
  requestAnimationFrame(() => {
    wrap.scrollTop = wrap.scrollHeight;
  });
}

function openInlineEdit(row, origText, msgIndex) {
  if (sending || row.querySelector('.edit-box')) return;
  const origBubble = row.querySelector('.msg-user-wrap');
  if (!origBubble) return;
  origBubble.style.display = 'none';

  let editFile = null;
  const box = document.createElement('div');
  box.className = 'edit-box';

  const ta = document.createElement('textarea');
  ta.className = 'edit-textarea';
  ta.rows = Math.min(6, Math.max(2, origText.split('\n').length));
  ta.value = origText;

  const fileTag = document.createElement('div');
  fileTag.className = 'edit-file-tag';
  fileTag.style.display = 'none';

  const fileInput = document.createElement('input');
  fileInput.type = 'file';
  fileInput.accept = FILE_ACCEPT;
  fileInput.hidden = true;
  fileInput.onchange = async () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    try {
      editFile = await readFileAsDataUrl(f);
      fileTag.textContent = `مرفق: ${editFile.name}`;
      fileTag.style.display = 'inline-flex';
    } catch (_) {}
  };

  const actions = document.createElement('div');
  actions.className = 'edit-actions';

  const attachBtn = document.createElement('button');
  attachBtn.type = 'button';
  attachBtn.className = 'small-btn';
  attachBtn.textContent = 'إرفاق صورة / ملف';
  attachBtn.onclick = () => fileInput.click();

  const rightBtns = document.createElement('div');
  rightBtns.className = 'edit-actions-right';

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'small-btn';
  cancelBtn.textContent = 'إلغاء';
  cancelBtn.onclick = () => {
    box.remove();
    origBubble.style.display = '';
  };

  const saveBtn = document.createElement('button');
  saveBtn.type = 'button';
  saveBtn.className = 'primary-btn';
  saveBtn.style.padding = '6px 14px';
  saveBtn.style.fontSize = '12.5px';
  saveBtn.textContent = 'حفظ وإرسال';
  saveBtn.onclick = async () => {
    const updated = ta.value.trim();
    if (!updated && !editFile) return;
    const remaining = truncateActiveThreadFrom(msgIndex);
    renderWelcomeAndHistory(remaining);
    await sendTextWithAttachment(updated, editFile);
  };

  rightBtns.append(cancelBtn, saveBtn);
  actions.append(attachBtn, rightBtns);
  box.append(ta, fileTag, fileInput, actions);
  row.appendChild(box);
  ta.focus();
}

export function appendBubble(role, text, attachments = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  body?.classList.remove('is-empty');
  wrap.querySelector('.hero-greeting')?.remove();

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  const textBox = document.createElement('div');
  textBox.className = 'msg-text';
  if (attachments.smoothReveal && role === 'model' && text) {
    revealTextSmoothly(textBox, text, wrap);
  } else {
    renderFormattedText(textBox, text || '');
  }
  bubble.appendChild(textBox);

  if (role === 'model') {
    const av = document.createElement('img');
    av.className = 'model-avatar';
    av.src = '/assets/icon.png';
    av.alt = 'A3MELY';

    const modelWrap = document.createElement('div');
    modelWrap.className = 'msg-model-wrap';

    const head = document.createElement('div');
    head.className = 'msg-model-head';
    const nameEl = document.createElement('span');
    nameEl.className = 'msg-model-name';
    nameEl.textContent = 'A3MELY | اعملي';
    head.appendChild(nameEl);

    modelWrap.append(head, bubble);

    if (typeof attachments.msgIndex === 'number') {
      const idx = attachments.msgIndex;
      const bar = buildModelActionBar({
        onCopy: () => {
          navigator.clipboard?.writeText(text || textBox.innerText || '');
          showToast('تم نسخ الرد');
        },
        onExportPdf: async () => {
          const content = String(text || textBox.innerText || '').trim();
          if (!content) return;
          showToast('جاري تجهيز ملف الـ PDF...');
          try {
            const res = await exportReplyPdf({ content });
            if (res?.ok && res.data_url) {
              const a = document.createElement('a');
              a.href = res.data_url;
              a.download = res.filename || 'A3MELY_Export.pdf';
              document.body.appendChild(a);
              a.click();
              a.remove();
              showToast('تم تحميل ملف الـ PDF');
            }
          } catch (_) {
            showToast('تعذّر تصدير الـ PDF حالياً');
          }
        },
        onExportExcel: /\|[^|\n]+\|/.test(String(text || ''))
          ? async () => {
              const content = String(text || '').trim();
              showToast('جاري تجهيز ملف Excel...');
              try {
                const res = await exportReplyExcel({ content });
                if (res?.ok && res.data_url) {
                  const a = document.createElement('a');
                  a.href = res.data_url;
                  a.download = res.filename || 'A3MELY_Table.xlsx';
                  document.body.appendChild(a);
                  a.click();
                  a.remove();
                  showToast('تم تحميل ملف Excel');
                }
              } catch (_) {
                showToast('تعذّر تصدير الجدول');
              }
            }
          : null,
        onAddToTasks:
          (String(text || '').match(/^(?:\s*(?:[-*•]|\d+[.)]))\s+\S+/gm) || []).length >= 2
            ? async () => {
                const lines = String(text || '')
                  .split('\n')
                  .map((l) => l.trim())
                  .filter((l) => /^(?:[-*•]|\d+[.)])\s+\S+/.test(l))
                  .map((l) => l.replace(/^(?:[-*•]|\d+[.)])\s+/, '').replace(/\*\*/g, '').trim())
                  .filter(Boolean)
                  .slice(0, 8);
                if (!lines.length) return;
                showToast(`جاري إضافة ${lines.length} مهام...`);
                try {
                  await Promise.all(lines.map((title) => mutateTask({ action: 'add', title })));
                  fetchDashboard().then(renderDashboardData).catch(() => {});
                  showToast(`تمت إضافة ${lines.length} مهام إلى قائمتك`);
                } catch (_) {
                  showToast('تعذّر إضافة المهام');
                }
              }
            : null,
        onSpeak: () => toggleSpeakText(textBox.innerText || ''),
        onLike: () => showToast('شكراً لتقييمك'),
        onDislike: () => showToast('تم تسجيل ملاحظتك لتحسين الرد'),
        onRegenerate: async () => {
          if (sending) return;
          const msgs = getActiveThread()?.messages || [];
          let prevUserIdx = idx - 1;
          while (prevUserIdx >= 0 && msgs[prevUserIdx]?.role !== 'user') prevUserIdx -= 1;
          if (prevUserIdx < 0) return;
          const prevText = String(msgs[prevUserIdx].content || '').replace(/\n\[مرفق:[^\]]+\]$/, '').trim();
          const remaining = truncateActiveThreadFrom(prevUserIdx);
          renderWelcomeAndHistory(remaining);
          await sendTextWithAttachment(prevText, null);
        },
        onDelete: async () => {
          const ok = await confirmDialog({
            title: 'حذف الرد؟',
            message: 'سيتم حذف هذا الرد من المحادثة.',
            confirmText: 'حذف',
          });
          if (!ok) return;
          const remaining = deleteMessageAt(idx);
          renderWelcomeAndHistory(remaining);
          showToast('تم حذف الرد');
        },
      });
      modelWrap.appendChild(bar);
    }

    row.append(av, modelWrap);
  } else {
    const userWrap = document.createElement('div');
    userWrap.className = 'msg-user-wrap';
    userWrap.appendChild(bubble);

    if (attachments.reaction) {
      applyReactionToBubble(bubble, attachments.reaction);
    }

    if (typeof attachments.msgIndex === 'number') {
      const idx = attachments.msgIndex;
      const bar = buildUserActionBar({
        onEdit: () => openInlineEdit(row, text || '', idx),
        onCopy: () => {
          navigator.clipboard?.writeText(textBox.innerText || '');
          showToast('تم نسخ الرسالة');
        },
        onDelete: async () => {
          const ok = await confirmDialog({
            title: 'حذف الرسالة؟',
            message: 'سيتم حذف هذه الرسالة والرد المرتبط بها نهائياً.',
            confirmText: 'حذف',
          });
          if (!ok) return;
          const remaining = deleteMessageAt(idx, { includeReply: true });
          renderWelcomeAndHistory(remaining);
          showToast('تم حذف الرسالة والرد');
        },
      });
      userWrap.appendChild(bar);
    }
    row.appendChild(userWrap);
  }

  renderAttachments(bubble, text, {
    ...attachments,
    onUpdatePdf: async (nextText, docTitle) => {
      const res = await exportReplyPdf({ title: docTitle || '', content: nextText });
      return res;
    },
  });
  const host = attachments.targetWrap || wrap;
  host.appendChild(row);
  if (attachments.autoScroll !== false) {
    wrap.scrollTop = wrap.scrollHeight;
  }
  return bubble;
}

function revealTextSmoothly(containerEl, fullText, scrollWrap) {
  const words = String(fullText || '').split(/(\s+)/);
  if (words.length <= 8) {
    renderFormattedText(containerEl, fullText);
    return;
  }
  let pos = 0;
  const stepSize = Math.max(2, Math.ceil(words.length / 42));
  const tick = () => {
    if (!containerEl.isConnected) return;
    pos = Math.min(words.length, pos + stepSize);
    if (pos >= words.length) {
      renderFormattedText(containerEl, fullText);
      if (scrollWrap) scrollWrap.scrollTop = scrollWrap.scrollHeight;
      return;
    }
    containerEl.textContent = words.slice(0, pos).join('');
    if (scrollWrap) scrollWrap.scrollTop = scrollWrap.scrollHeight;
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

function renderFriendlyErrorBubble(bubbleEl, onRetry) {
  if (!bubbleEl) return;
  bubbleEl.innerHTML = '';
  const wrap = document.createElement('div');
  wrap.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;';
  const msg = document.createElement('span');
  msg.textContent = 'لحظة واحدة — الخدمة بتعيد التجهيز حالياً. جرّب تاني بعد ثواني.';
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'small-btn';
  btn.textContent = 'إعادة المحاولة';
  btn.onclick = () => {
    bubbleEl.closest('.msg-row')?.remove();
    onRetry?.();
  };
  wrap.append(msg, btn);
  bubbleEl.appendChild(wrap);
}

function applyReactionToBubble(bubbleEl, emoji) {
  if (!bubbleEl || !emoji) return;
  bubbleEl.querySelector('.msg-reaction-pill')?.remove();
  const pill = document.createElement('span');
  pill.className = 'msg-reaction-pill';
  pill.textContent = emoji;
  pill.title = 'تفاعل اعملي';
  bubbleEl.appendChild(pill);
}

function toggleSpeakText(text) {
  if (!window.speechSynthesis) {
    showToast('القراءة الصوتية غير مدعومة في هذا المتصفح');
    return;
  }
  if (window.speechSynthesis.speaking) {
    window.speechSynthesis.cancel();
    return;
  }
  const clean = String(text || '').trim();
  if (!clean) return;
  const u = new SpeechSynthesisUtterance(clean);
  u.lang = /[\u0600-\u06FF]/.test(clean) ? 'ar-EG' : 'en-US';
  window.speechSynthesis.speak(u);
}

function renderModelResponse(thinkingBubble, res) {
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
  appendBubble('model', replyText, { ...payload, msgIndex, smoothReveal: true });
  appendMessageToActiveThread('model', replyText, payload);
  if (res.suggested_title) {
    setActiveThreadTitle(res.suggested_title);
  }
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

async function sendTextWithAttachment(rawText, filesList = []) {
  if (sending || pendingUploadsCount > 0) return;
  const list = Array.isArray(filesList) ? filesList.filter(Boolean) : [];
  if (!rawText && !list.length) return;
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');

  sending = true;
  if (sendBtn) sendBtn.disabled = true;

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
  appendMessageToActiveThread('user', rawText || `[مرفق: ${fallbackLabel}]`, {
    images: userImages,
    files: userFiles,
  });
  const thinkingBubble = appendBubble('model', '');
  const stopThinking = startThinkingIndicator(thinkingBubble, {
    text: rawText,
    fileCount: list.length,
    hasImage: userImages.length > 0,
    hasDoc: userFiles.length > 0,
  });

  try {
    const res = await sendChatMessage({
      message: rawText,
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
    });
    if (res.reaction) {
      applyReactionToBubble(userBubble, res.reaction);
      setMessageReactionAt(msgIndex, res.reaction);
    }
    stopThinking?.();
    renderModelResponse(thinkingBubble, res);
  } catch (err) {
    stopThinking?.();
    renderFriendlyErrorBubble(thinkingBubble, () => sendTextWithAttachment(rawText, list));
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
    input?.focus();
  }
}

async function resendOrphanUserMessage(rawText) {
  const clean = String(rawText || '').trim();
  if (!clean || sending) return;
  const sendBtn = document.getElementById('send-btn');
  sending = true;
  if (sendBtn) sendBtn.disabled = true;

  const historyPayload = getActiveThreadHistory(12).slice(0, -1);
  const thinkingBubble = appendBubble('model', '');
  const stopThinking = startThinkingIndicator(thinkingBubble, { text: clean });
  try {
    const res = await sendChatMessage({
      message: clean,
      threadId: getActiveThread()?.id || null,
      history: historyPayload,
    });
    stopThinking?.();
    renderModelResponse(thinkingBubble, res);
  } catch (_) {
    stopThinking?.();
    renderFriendlyErrorBubble(thinkingBubble, () => resendOrphanUserMessage(clean));
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
  }
}

export async function triggerSend(overrideText = null) {
  const input = document.getElementById('chat-input');
  const rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  if (!rawText && !pendingFiles.length) return;
  if (input && overrideText === null) input.value = '';
  const filesCopy = [...pendingFiles];
  clearAttachment();
  await sendTextWithAttachment(rawText, filesCopy);
}

export async function sendVoiceNote(audioBase64, audioMime = 'audio/webm') {
  if (sending || !audioBase64) return;
  const sendBtn = document.getElementById('send-btn');
  sending = true;
  if (sendBtn) sendBtn.disabled = true;

  const historyPayload = getActiveThreadHistory(12);
  const msgIndex = (getActiveThread()?.messages || []).length;
  const userBubble = appendBubble('user', 'رسالة صوتية...', { msgIndex });
  const thinkingBubble = appendBubble('model', '');
  const stopThinking = startThinkingIndicator(thinkingBubble, { isVoice: true });

  try {
    const res = await sendChatMessage({ message: '', audioBase64, audioMime, history: historyPayload });
    const spoken = (res.transcript || '').trim() || 'رسالة صوتية';
    if (userBubble) renderFormattedText(userBubble.querySelector('.msg-text') || userBubble, spoken);
    appendMessageToActiveThread('user', spoken);
    if (res.reaction) {
      applyReactionToBubble(userBubble, res.reaction);
      setMessageReactionAt(msgIndex, res.reaction);
    }
    stopThinking?.();
    renderModelResponse(thinkingBubble, res);
  } catch (err) {
    stopThinking?.();
    renderFriendlyErrorBubble(thinkingBubble, () => sendVoiceNote(audioBase64, audioMime));
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
  }
}

export function bindChatComposer() {
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const cardEl = document.getElementById('composer-card');
  const cameraInput = document.getElementById('camera-file-input');
  const galleryInput = document.getElementById('gallery-file-input');
  const docInput = document.getElementById('image-file-input');
  const attachBtn = document.getElementById('attach-btn');
  const attachPop = document.getElementById('attach-popover');
  const clearBtn = document.getElementById('clear-attach-btn');

  document.querySelectorAll('[data-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeMode = btn.dataset.mode || 'chat';
      document.querySelectorAll('[data-mode]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  document.getElementById('new-chat-btn')?.addEventListener('click', () => {
    createNewThread();
    switchView('chat');
    renderWelcomeAndHistory([]);
    input?.focus();
  });

  const isTouchMobile =
    window.matchMedia?.('(pointer: coarse)')?.matches ||
    /Mobi|Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');

  sendBtn?.addEventListener('click', () => triggerSend());
  input?.addEventListener('keydown', (e) => {
    // On mobile/touch keyboards, Enter inserts a new line instead of accidentally sending
    if (isTouchMobile || e.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      triggerSend();
    }
  });

  const renderAttachChips = () => {
    const previewEl = document.getElementById('attach-preview');
    const chipsHost = document.getElementById('attach-chips');
    if (!previewEl || !chipsHost) return;
    chipsHost.innerHTML = '';
    if (!pendingFiles.length) {
      previewEl.classList.remove('show');
      return;
    }
    pendingFiles.forEach((pf) => {
      const chip = document.createElement('div');
      chip.className = 'attach-chip is-clickable';
      chip.title = 'اضغط للمعاينة';
      const isImg = Boolean(pf.mime?.startsWith('image/'));
      const top = document.createElement('div');
      top.className = 'attach-chip-top';
      if (isImg && pf.base64) {
        const th = document.createElement('img');
        th.className = 'attach-chip-thumb';
        th.src = pf.base64;
        th.alt = pf.name || 'image';
        top.appendChild(th);
      }
      const nm = document.createElement('span');
      nm.className = 'attach-chip-name';
      nm.dir = 'ltr';
      nm.textContent = pf.name || 'ملف';
      const st = document.createElement('span');
      st.className = 'attach-chip-status';
      st.textContent = pf.statusText || '';
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'small-btn danger';
      rm.style.padding = '0 6px';
      rm.textContent = '✕';
      rm.onclick = (e) => {
        e.stopPropagation();
        pendingFiles = pendingFiles.filter((x) => x.id !== pf.id);
        renderAttachChips();
      };
      top.append(nm, st, rm);
      chip.appendChild(top);
      chip.onclick = () => {
        if (pf.base64) {
          openPreviewModal({ title: pf.name, dataUrl: pf.base64, mime: pf.mime, isImage: isImg });
        }
      };
      if (pf.pct < 100) {
        const track = document.createElement('div');
        track.className = 'attach-progress-track';
        const fill = document.createElement('div');
        fill.className = 'attach-progress-fill';
        fill.style.width = `${pf.pct}%`;
        track.appendChild(fill);
        chip.appendChild(track);
      }
      chipsHost.appendChild(chip);
    });
    previewEl.classList.add('show');
  };

  const handleSelectedFile = async (rawFile, { suggestedPrompt = '' } = {}) => {
    if (!rawFile) return;
    if (pendingFiles.length >= MAX_ATTACH_FILES) {
      showToast(`يمكن إرفاق حتى ${MAX_ATTACH_FILES} ملفات معاً`);
      return;
    }
    attachPop?.classList.remove('open');
    const tempId = `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const entry = {
      id: tempId,
      name: rawFile.name || 'ملف مرفق',
      mime: rawFile.type || '',
      size: rawFile.size || 0,
      base64: '',
      fileId: '',
      pct: 0,
      statusText: '0%',
    };
    pendingFiles.push(entry);
    pendingUploadsCount += 1;
    if (sendBtn) sendBtn.disabled = true;
    renderAttachChips();

    try {
      const file = await compressImageIfNeeded(rawFile);
      const localObj = await readFileAsDataUrl(file, (pct) => {
        entry.pct = Math.round(pct * 0.25);
        entry.statusText = `${entry.pct}%`;
        renderAttachChips();
      });
      entry.base64 = localObj.base64;
      entry.mime = localObj.mime;
      entry.size = localObj.size;
      const up = await uploadAttachmentFile({
        fileBase64: localObj.base64,
        fileMime: localObj.mime,
        fileName: localObj.name,
        onUploadProgress: (pct) => {
          const totalPct = 25 + Math.round(pct * 0.75);
          entry.pct = totalPct;
          entry.statusText = totalPct < 100 ? `${totalPct}%` : 'جاهز';
          renderAttachChips();
        },
      });
      entry.fileId = up.file_id;
      entry.pct = 100;
      const kb = Math.max(1, Math.round((localObj.size || 0) / 1024));
      const sizeTxt = kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} KB`;
      entry.statusText = `${sizeTxt} ✓`;
      renderAttachChips();
      // NEVER auto-send or overwrite the user's text! Only prefill an editable hint if the user chose a specific mode & box is empty.
      if (suggestedPrompt && input && !input.value.trim()) {
        input.value = suggestedPrompt;
      }
      if (suggestedPrompt || rawFile.name?.startsWith('lens_')) {
        input?.focus();
      }
    } catch (_) {
      showToast('تعذّر رفع الملف — حاول مرة أخرى');
      pendingFiles = pendingFiles.filter((x) => x.id !== tempId);
      renderAttachChips();
    } finally {
      pendingUploadsCount = Math.max(0, pendingUploadsCount - 1);
      if (sendBtn && !sending && pendingUploadsCount === 0) sendBtn.disabled = false;
    }
  };

  // Dedicated inline Split-Screen Camera Drawer with Smart Lens capture (always attaches so user can type freely!)
  const inlineCam = initInlineCamera({
    onCapture: (file, meta = {}) => {
      if (meta.auto) showToast('تم التقاط الصورة — اكتب سؤالك أو اضغط إرسال');
      handleSelectedFile(file, { suggestedPrompt: meta.prompt || '' });
    },
    fallbackInput: cameraInput,
  });

  // Dedicated mobile-friendly attachment menu (Inline Camera / Photo Gallery / Documents)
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
      const files = Array.from(inp.files || []).slice(0, MAX_ATTACH_FILES - pendingFiles.length);
      inp.value = '';
      files.forEach((f) => handleSelectedFile(f));
    });
  });

  // Clipboard image paste support (Ctrl+V / Mobile Paste)
  input?.addEventListener('paste', (e) => {
    const items = e.clipboardData?.items || [];
    for (const it of items) {
      if (it.kind === 'file') {
        const f = it.getAsFile();
        if (f) {
          e.preventDefault();
          handleSelectedFile(f);
          break;
        }
      }
    }
  });

  // Drag & drop support for desktop (supports dropping 2-3 files together to compare!)
  if (cardEl) {
    cardEl.addEventListener('dragover', (e) => {
      e.preventDefault();
      cardEl.classList.add('is-dragover');
    });
    cardEl.addEventListener('dragleave', () => cardEl.classList.remove('is-dragover'));
    cardEl.addEventListener('drop', (e) => {
      e.preventDefault();
      cardEl.classList.remove('is-dragover');
      const files = Array.from(e.dataTransfer?.files || []).slice(0, MAX_ATTACH_FILES - pendingFiles.length);
      files.forEach((f) => handleSelectedFile(f));
    });
  }
}

function clearAttachment() {
  pendingFiles = [];
  pendingUploadsCount = 0;
  const fileInput = document.getElementById('image-file-input');
  if (fileInput) fileInput.value = '';
  const chipsHost = document.getElementById('attach-chips');
  if (chipsHost) chipsHost.innerHTML = '';
  document.getElementById('attach-preview')?.classList.remove('show');
}
