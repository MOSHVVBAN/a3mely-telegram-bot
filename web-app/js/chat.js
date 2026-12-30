// Slim Chat view controller: live SSE streaming + Stop, message rendering & composer wiring
import { exportReplyExcel, exportReplyPdf, fetchDashboard, mutateTask, sendChatMessage, streamChatMessage } from './api.js';
import {
  clearAttachment,
  getPendingFiles,
  handleSelectedFile,
  hasPendingUploads,
  MAX_ATTACH_FILES,
} from './attachments.js';
import { initInlineCamera } from './camera.js';
import { getUserName, QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { openInlineEdit } from './inline-edit.js';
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
import { initNetworkResilience, isLikelyNetworkError, queueAutoResumeOnOnline } from './net-resilience.js';

initNetworkResilience();

const SEND_ICON_HTML =
  '<svg class="ico" viewBox="0 0 24 24"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>';
const STOP_ICON_HTML = '<svg class="ico" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/></svg>';

const PERSONA_MODES = [
  { id: 'general', label: 'عام', prefix: '' },
  { id: 'coder', label: 'مبرمج', prefix: '[أسلوب مبرمج محترف: اكتب كوداً نظيفاً ومباشراً بدون إطالة] ' },
  { id: 'study', label: 'مذاكرة', prefix: '[أسلوب مذاكرة وشرح مبسّط: اشرح خطوة بخطوة بمثال عملي] ' },
  { id: 'brief', label: 'مختصر', prefix: '[أسلوب مختصر جداً: أجب في أقل عدد ممكن من السطور المباشرة] ' },
];
let activePersonaIdx = 0;
try {
  const savedP = localStorage.getItem('a3mely_persona_mode') || 'general';
  const foundIdx = PERSONA_MODES.findIndex((p) => p.id === savedP);
  if (foundIdx >= 0) activePersonaIdx = foundIdx;
} catch (_) {}

function syncPersonaChip() {
  const btn = document.getElementById('persona-mode-btn');
  if (!btn) return;
  const cur = PERSONA_MODES[activePersonaIdx] || PERSONA_MODES[0];
  btn.textContent = cur.label;
  btn.classList.toggle('is-active', cur.id !== 'general');
}

function bindPersonaChip() {
  const btn = document.getElementById('persona-mode-btn');
  if (!btn || btn.dataset.bound === '1') return;
  btn.dataset.bound = '1';
  syncPersonaChip();
  btn.addEventListener('click', () => {
    activePersonaIdx = (activePersonaIdx + 1) % PERSONA_MODES.length;
    const cur = PERSONA_MODES[activePersonaIdx];
    try { localStorage.setItem('a3mely_persona_mode', cur.id); } catch (_) {}
    syncPersonaChip();
    showToast(`أسلوب الرد: ${cur.label}`);
  });
}

let sending = false;
let activeAbort = null;
const messageQueue = [];
let pendingInterruptItem = null;
let pendingChoiceItem = null;

function hideQueueChoiceBar() {
  pendingChoiceItem = null;
  const bar = document.getElementById('queue-choice-bar');
  if (bar) bar.hidden = true;
}

function showQueueChoiceBar(item) {
  pendingChoiceItem = item;
  const bar = document.getElementById('queue-choice-bar');
  const lbl = document.getElementById('queue-choice-label');
  if (!bar) {
    enqueueItem(item.text, item.files);
    return;
  }
  const preview = (item.text || 'مرفق').slice(0, 38);
  if (lbl) lbl.textContent = `اعملي شغال حالياً — تحب تعمل إيه في «${preview}»؟`;
  bar.hidden = false;
}

function syncBusySendActions() {
  if (!sending && pendingChoiceItem) {
    const item = pendingChoiceItem;
    hideQueueChoiceBar();
    sendTextWithAttachment(item.text, item.files || []);
  }
}

function renderQueueTray() {
  const tray = document.getElementById('chat-queue-tray');
  if (!tray) return;
  if (!messageQueue.length) {
    tray.hidden = true;
    tray.innerHTML = '';
    return;
  }
  tray.hidden = false;
  tray.innerHTML = '';
  const head = document.createElement('div');
  head.className = 'queue-tray-head';
  head.textContent = `في الطابور (${messageQueue.length}) — هيتبعت بالترتيب أول ما يخلص`;
  tray.appendChild(head);

  messageQueue.forEach((item, i) => {
    const row = document.createElement('div');
    row.className = 'queue-item';
    const num = document.createElement('span');
    num.className = 'queue-num';
    num.textContent = String(i + 1);
    const txt = document.createElement('span');
    txt.className = 'queue-text';
    txt.textContent = item.text || (item.files?.length ? `[مرفق: ${item.files.map((f) => f.name).join(' + ')}]` : 'رسالة');

    const nowBtn = document.createElement('button');
    nowBtn.type = 'button';
    nowBtn.className = 'queue-item-btn is-now';
    nowBtn.textContent = 'وقّف وابعت دلوقتي';
    nowBtn.onclick = () => {
      const idx = messageQueue.findIndex((x) => x.id === item.id);
      if (idx >= 0) messageQueue.splice(idx, 1);
      renderQueueTray();
      interruptAndSendItem(item);
    };

    const rmBtn = document.createElement('button');
    rmBtn.type = 'button';
    rmBtn.className = 'queue-item-btn is-rm';
    rmBtn.title = 'إزالة من الطابور';
    rmBtn.textContent = '×';
    rmBtn.onclick = () => {
      const idx = messageQueue.findIndex((x) => x.id === item.id);
      if (idx >= 0) messageQueue.splice(idx, 1);
      renderQueueTray();
    };

    row.append(num, txt, nowBtn, rmBtn);
    tray.appendChild(row);
  });
}

function enqueueItem(text, files = []) {
  messageQueue.push({ id: `q_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, text, files });
  renderQueueTray();
  syncBusySendActions();
  showToast(`أُضيفت للطابور (${messageQueue.length}) — تقدر توقّف وتبعتها فوراً في أي وقت`);
}

function interruptAndSendItem(item) {
  if (!item) return;
  if (sending && activeAbort) {
    pendingInterruptItem = item;
    activeAbort.abort();
    showToast('جاري إيقاف الرد الحالي وإرسال طلبك...');
    return;
  }
  sendTextWithAttachment(item.text, item.files || []);
}

function drainMessageQueueIfReady() {
  if (sending) return;
  const next = pendingInterruptItem || messageQueue.shift() || null;
  pendingInterruptItem = null;
  renderQueueTray();
  syncBusySendActions();
  if (next) {
    setTimeout(() => sendTextWithAttachment(next.text, next.files || []), 60);
  }
}
let activeSuggestions = [...QUICK_PROMPTS];

export function setDynamicSuggestions(list) {
  if (Array.isArray(list) && list.length) {
    activeSuggestions = list.slice(0, 4);
    renderSuggestionsBar();
  bindPersonaChip();
  }
}

function buildContextualSuggestions(messages = []) {
  const recent = (messages || []).slice(-4).map((m) => String(m?.content || '')).join('\n');
  const lower = recent.toLowerCase();
  const hasCode = /```|`[^`]+`|\b(java|python|class|function|const|def |sql|html|css|c\+\+|react|oop|polymorphism|abstraction)\b/i.test(recent);
  const hasStudy = /(ملخص مذاكرة|أهم اللي اتشرح|مراجعة سريعة|امتحان|محاضرة|كويز|سؤال|معادلة|قانون)/.test(recent);
  const hasPdfOrFile = /(\.pdf|ملف pdf|تقرير|ملخص|سلايد|مذكرة)/i.test(recent);
  const hasDevice = /(موبايل|واتساب|بطارية|لقطة شاشة|كمبيوتر|اللاب|منبه|تطبيق|شاشة)/.test(recent);
  const hasSearch = /(أخبار|مصادر|أسعار|دولار|الطقس|بحث|أحدث)/.test(recent);

  if (hasStudy && hasCode) {
    return [
      'اعمل مثال كود تطبيقي جديد على اللي اتشرح',
      'اختبرني بـ 3 أسئلة امتحان على النقط دي',
      'بسّط أصعب نقطة هنا بفرق عملي واضح',
    ];
  }
  if (hasCode) {
    return [
      'اشرح الكود ده سطر بسطر ببساطة',
      'اديني مثال عملي تاني أو حالة edge case',
      'إيه الأخطاء الشائعة في الموضوع ده؟',
    ];
  }
  if (hasStudy) {
    return [
      'اختبرني بكويز سريع من 4 أسئلة على الملخص',
      'بسّط النقط اللي كانت محتاجة إعادة',
      'لخّص أهم القواعد في نقط سريعة قبل الامتحان',
    ];
  }
  if (hasPdfOrFile) {
    return [
      'لخّص المحتوى ده في نقط مركزة',
      'طلّع أهم الأسئلة المتوقعة من الملف',
      'حوّل الكلام ده لجدول مقارنة منظم',
    ];
  }
  if (hasDevice) {
    return [
      'افحص حالة الجهاز والبطارية دلوقتي',
      'خد لقطة شاشة جديدة للتأكد',
      'اعملي الخطوة اللي بعدها على الجهاز',
    ];
  }
  if (hasSearch || lower.includes('http')) {
    return [
      'هات تفاصيل أكتر عن آخر نقطة',
      'لخّص الخلاصة في 3 نقط سريعة',
      'قارن بين الخيارات المتاحة هنا',
    ];
  }
  return [
    'فصّل النقطة الأخيرة بمثال عملي',
    'لخّص كلامنا في نقط مختصرة',
    'إيه الخطوة العملية اللي أعملها دلوقتي؟',
  ];
}

function renderSuggestionsBar(messages = null) {
  const sugWrap = document.getElementById('hero-suggestions');
  if (!sugWrap) return;
  const body = document.getElementById('chat-view-body');
  const isEmpty = body ? body.classList.contains('is-empty') : !(messages && messages.length);
  const items = isEmpty
    ? activeSuggestions
    : buildContextualSuggestions(messages || getActiveThread()?.messages || []);
  sugWrap.innerHTML = '';
  sugWrap.classList.toggle('is-contextual', !isEmpty);
  items.forEach((raw) => {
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

let cachedHeroGreeting = null;

export function renderWelcomeAndHistory(messages = []) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap || !body) return;
  wrap.innerHTML = '';

  renderSuggestionsBar();
  bindPersonaChip();

  if (!messages.length) {
    body.classList.add('is-empty');
    const name = getUserName();
    if (!cachedHeroGreeting || cachedHeroGreeting.name !== name) {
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
      cachedHeroGreeting = {
        name,
        headline: headlines[Math.floor(Math.random() * headlines.length)],
        subtitle: subtitles[Math.floor(Math.random() * subtitles.length)],
      };
    }
    const hero = document.createElement('div');
    hero.className = 'hero-greeting';

    const topRow = document.createElement('div');
    topRow.className = 'hero-top-row';
    const logoImg = document.createElement('img');
    logoImg.src = '/assets/icon.png';
    logoImg.alt = 'A3MELY';
    logoImg.className = 'hero-logo-badge';
    logoImg.width = 46;
    logoImg.height = 46;

    const textCol = document.createElement('div');
    textCol.className = 'hero-text-col';
    const h2 = document.createElement('h2');
    h2.textContent = cachedHeroGreeting.headline;
    const p = document.createElement('p');
    p.textContent = cachedHeroGreeting.subtitle;
    textCol.append(h2, p);

    topRow.append(logoImg, textCol);
    hero.appendChild(topRow);
    wrap.appendChild(hero);
    renderSuggestionsBar([]);
    return;
  }

  cachedHeroGreeting = null;
  body.classList.remove('is-empty');
  renderSuggestionsBar(messages);
  const frag = document.createDocumentFragment();
  messages.forEach((m, idx) => {
    appendBubble(m.role === 'user' ? 'user' : 'model', m.content, {
      images: m.images || [],
      files: m.files || [],
      polls: m.polls || [],
      cards: m.cards || [],
      reaction: m.reaction || '',
      msgIndex: idx,
      autoScroll: false,
      targetWrap: frag,
    });
  });
  wrap.appendChild(frag);

  // Refresh happened mid-turn: show a clean resend bar instead of a dead chat
  if (!sending && messages[messages.length - 1]?.role === 'user') {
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

async function downloadExport(promise, fallbackName, okMsg, failMsg) {
  try {
    const res = await promise;
    if (res?.ok && res.data_url) {
      const a = document.createElement('a');
      a.href = res.data_url;
      a.download = res.filename || fallbackName;
      document.body.appendChild(a);
      a.click();
      a.remove();
      showToast(okMsg);
    }
  } catch (_) {
    showToast(failMsg);
  }
}

function extractListItems(text) {
  return String(text || '')
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => /^(?:[-*•]|\d+[.)])\s+\S+/.test(l))
    .map((l) => l.replace(/^(?:[-*•]|\d+[.)])\s+/, '').replace(/\*\*/g, '').trim())
    .filter(Boolean)
    .slice(0, 8);
}

export function appendBubble(role, text, attachments = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  const wasEmpty = body?.classList.contains('is-empty');
  body?.classList.remove('is-empty');
  wrap.querySelector('.hero-greeting')?.remove();
  cachedHeroGreeting = null;
  if (wasEmpty) renderSuggestionsBar([{ role, content: text }]);

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  const textBox = document.createElement('div');
  textBox.className = 'msg-text';
  renderFormattedText(textBox, text || '');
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
      const listItems = extractListItems(text);
      const bar = buildModelActionBar({
        onCopy: () => {
          navigator.clipboard?.writeText(text || textBox.innerText || '');
          showToast('تم نسخ الرد');
        },
        onExportPdf: () => {
          const content = String(text || textBox.innerText || '').trim();
          if (!content) return;
          showToast('جاري تجهيز ملف الـ PDF...');
          return downloadExport(exportReplyPdf({ content }), 'A3MELY_Export.pdf', 'تم تحميل ملف الـ PDF', 'تعذّر تصدير الـ PDF حالياً');
        },
        onExportExcel: /\|[^|\n]+\|/.test(String(text || ''))
          ? () => {
              showToast('جاري تجهيز ملف Excel...');
              return downloadExport(
                exportReplyExcel({ content: String(text || '').trim() }),
                'A3MELY_Table.xlsx',
                'تم تحميل ملف Excel',
                'تعذّر تصدير الجدول'
              );
            }
          : null,
        onAddToTasks:
          listItems.length >= 2
            ? async () => {
                showToast(`جاري إضافة ${listItems.length} مهام...`);
                try {
                  await Promise.all(listItems.map((title) => mutateTask({ action: 'add', title })));
                  fetchDashboard().then(renderDashboardData).catch(() => {});
                  showToast(`تمت إضافة ${listItems.length} مهام إلى قائمتك`);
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
          await sendTextWithAttachment(prevText, []);
        },
        onDelete: null,
      });
      modelWrap.appendChild(bar);
    }

    row.append(av, modelWrap);
  } else {
    const userWrap = document.createElement('div');
    userWrap.className = 'msg-user-wrap';
    userWrap.appendChild(bubble);

    if (attachments.reaction) applyReactionToBubble(bubble, attachments.reaction);

    if (typeof attachments.msgIndex === 'number') {
      const idx = attachments.msgIndex;
      const bar = buildUserActionBar({
        onEdit: () =>
          openInlineEdit(row, text || '', idx, {
            isSending: () => sending,
            onResend: sendTextWithAttachment,
            onRenderHistory: renderWelcomeAndHistory,
          }),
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
          renderWelcomeAndHistory(deleteMessageAt(idx, { includeReply: true }));
          showToast('تم حذف الرسالة والرد');
        },
      });
      userWrap.appendChild(bar);
    }
    row.appendChild(userWrap);
  }

  renderAttachments(bubble, text, {
    ...attachments,
    onUpdatePdf: async (nextText, docTitle) => exportReplyPdf({ title: docTitle || '', content: nextText }),
  });
  (attachments.targetWrap || wrap).appendChild(row);
  if (attachments.autoScroll !== false) wrap.scrollTop = wrap.scrollHeight;
  return bubble;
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

function finishModelResponse(thinkingBubble, res, { alreadyStreamed = false } = {}) {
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
  void alreadyStreamed;
}

function getActiveThreadHistory(limit = 12) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  return cur.messages
    .slice(-limit)
    .filter((m) => m && typeof m.content === 'string' && m.content.trim())
    .map((m) => ({ role: m.role === 'user' ? 'user' : 'model', content: m.content.slice(0, 3500) }));
}

/** Runs one chat turn with live SSE streaming + Stop; gracefully falls back to the classic JSON endpoint. */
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
    finishModelResponse(thinkingBubble, done, { alreadyStreamed: Boolean(streamBox) });
  } catch (err) {
    endThinking();
    if (controller.signal.aborted) {
      // User pressed Stop: keep whatever was generated so far
      thinkingBubble?.closest('.msg-row')?.remove();
      const partial = streamedText.trim();
      const stoppedText = partial ? `${partial}\n\n— تم إيقاف الرد —` : 'تم إيقاف الرد.';
      const idx = (getActiveThread()?.messages || []).length;
      appendBubble('model', stoppedText, { msgIndex: idx });
      appendMessageToActiveThread('model', stoppedText);
    } else if (!sawAnyEvent) {
      // Older server / proxy without SSE: fall back to classic request transparently
      try {
        const res = await sendChatMessage(payload);
        if (res.reaction) {
          applyReactionToBubble(userBubble, res.reaction);
          setMessageReactionAt(msgIndex, res.reaction);
        }
        finishModelResponse(thinkingBubble, res);
      } catch (fallbackErr) {
        if (isLikelyNetworkError(fallbackErr)) {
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

  const curPersona = PERSONA_MODES[activePersonaIdx] || PERSONA_MODES[0];
  const outgoingMessage = rawText && curPersona.prefix ? `${curPersona.prefix}${rawText}` : rawText;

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
      thinkingCtx: {
        text: rawText,
        fileCount: list.length,
        hasImage: userImages.length > 0,
        hasDoc: userFiles.length > 0,
      },
      userBubble,
      msgIndex,
      retry: () => sendTextWithAttachment(rawText, list),
    });
  } finally {
    sending = false;
    setSendButtonMode('send');
    syncBusySendActions();
    input?.focus();
    drainMessageQueueIfReady();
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
  }
}

export async function triggerSend(overrideText = null, { mode = 'auto' } = {}) {
  const input = document.getElementById('chat-input');
  const rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  const files = getPendingFiles();
  if (!rawText && !files.length) return;
  if (input && overrideText === null) input.value = '';
  clearAttachment();
  if (sending) {
    const item = { id: `q_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, text: rawText, files };
    if (mode === 'interrupt') {
      hideQueueChoiceBar();
      interruptAndSendItem(item);
    } else if (mode === 'queue') {
      hideQueueChoiceBar();
      enqueueItem(rawText, files);
    } else {
      showQueueChoiceBar(item);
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
    finishModelResponse(thinkingBubble, res);
  } catch (_) {
    stopThinking?.();
    renderFriendlyErrorBubble(thinkingBubble, () => sendVoiceNote(audioBase64, audioMime));
  } finally {
    sending = false;
    setSendButtonMode('send');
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
  const isSending = () => sending;

  document.getElementById('new-chat-btn')?.addEventListener('click', () => {
    messageQueue.length = 0;
    pendingInterruptItem = null;
    hideQueueChoiceBar();
    renderQueueTray();
    activeAbort?.abort();
    createNewThread();
    switchView('chat');
    renderWelcomeAndHistory([]);
    input?.focus();
  });

  const isTouchMobile =
    window.matchMedia?.('(pointer: coarse)')?.matches ||
    /Mobi|Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');

  document.getElementById('queue-choice-wait')?.addEventListener('click', () => {
    const item = pendingChoiceItem;
    hideQueueChoiceBar();
    if (item) enqueueItem(item.text, item.files || []);
  });
  document.getElementById('queue-choice-now')?.addEventListener('click', () => {
    const item = pendingChoiceItem;
    hideQueueChoiceBar();
    if (item) interruptAndSendItem(item);
  });
  document.getElementById('queue-choice-cancel')?.addEventListener('click', () => {
    const item = pendingChoiceItem;
    hideQueueChoiceBar();
    if (item?.text && input && !input.value.trim()) {
      input.value = item.text;
      input.focus();
    }
  });

  sendBtn?.addEventListener('click', () => {
    if (sending && activeAbort) {
      activeAbort.abort();
      return;
    }
    triggerSend();
  });
  input?.addEventListener('keydown', (e) => {
    // On touch keyboards Enter inserts a newline instead of accidentally sending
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
