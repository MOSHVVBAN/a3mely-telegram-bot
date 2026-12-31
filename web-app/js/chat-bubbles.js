// Chat Message Bubbles, Welcome Hero, Exports, Reactions & Speech Helpers
import { exportReplyExcel, exportReplyPdf, fetchDashboard, mutateTask } from './api.js';
import { getUserName } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { openInlineEdit } from './inline-edit.js';
import {
  buildModelActionBar,
  buildUserActionBar,
  renderAttachments,
  renderFormattedText,
} from './renderers.js';
import { deleteMessageAt, getActiveThread, setThreadMessageFeedbackAt, truncateActiveThreadFrom } from './threads.js';
import { trackEvent } from './telemetry.js';
import { formatClockTime } from './timefmt.js';
import { confirmDialog, showToast } from './ui.js';
import { bindPersonaChip, renderSuggestionsBar } from './chat-suggestions.js';

let cachedHeroGreeting = null;
let bubbleHooks = {
  isSending: () => false,
  onSendWithAttachment: async () => {},
  onResendOrphan: async () => {},
};

export function configureBubbleHooks(hooks = {}) {
  bubbleHooks = { ...bubbleHooks, ...hooks };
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

export function applyReactionToBubble(bubbleEl, emoji) {
  if (!bubbleEl || !emoji) return;
  bubbleEl.querySelector('.msg-reaction-pill')?.remove();
  const pill = document.createElement('span');
  pill.className = 'msg-reaction-pill';
  pill.textContent = emoji;
  pill.title = 'تفاعل اعملي';
  bubbleEl.appendChild(pill);
}

export function renderFriendlyErrorBubble(bubbleEl, onRetry) {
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

function syncShareButtonVisibility(hasMessages) {
  const btn = document.getElementById('share-chat-btn');
  if (btn) btn.hidden = !hasMessages;
  const topbar = document.querySelector('.topbar');
  if (topbar && !hasMessages) topbar.classList.remove('is-scrolled');
}

let _scrollBound = false;
function bindTopbarScrollShadow(wrap) {
  if (_scrollBound || !wrap) return;
  _scrollBound = true;
  wrap.addEventListener('scroll', () => {
    const topbar = document.querySelector('.topbar');
    if (topbar) topbar.classList.toggle('is-scrolled', wrap.scrollTop > 8);
  }, { passive: true });
}

export function renderWelcomeAndHistory(messages = []) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap || !body) return;
  bindTopbarScrollShadow(wrap);
  wrap.innerHTML = '';

  renderSuggestionsBar();
  bindPersonaChip();

  if (!messages.length) {
    syncShareButtonVisibility(false);
    body.classList.add('is-empty');
    const name = getUserName();
    if (!cachedHeroGreeting || cachedHeroGreeting.name !== name) {
      const hour = new Date().getHours();
      const timeGreeting = hour < 12 ? 'صباح الخير' : hour < 18 ? 'أهلاً بك' : 'مساء الخير';
      const headlines = name
        ? [
            { before: `${timeGreeting}، `, after: '' },
            { before: 'بماذا أساعدك اليوم يا ', after: '؟' },
            { before: 'ما الذي نعمل عليه الآن يا ', after: '؟' },
            { before: 'جاهز لأي فكرة أو مهمة يا ', after: '' },
            { before: 'كيف يمكنني مساعدتك، ', after: '؟' },
          ]
        : [
            { before: `${timeGreeting} في A3MELY`, after: '' },
            { before: 'بماذا أساعدك اليوم؟', after: '' },
            { before: 'ما الذي نعمل عليه الآن؟', after: '' },
            { before: 'جاهز لأي فكرة أو مهمة', after: '' },
            { before: 'كيف يمكنني مساعدتك؟', after: '' },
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
    const h2 = document.createElement('h2');
    h2.setAttribute('dir', 'rtl');
    const hl = cachedHeroGreeting.headline;
    if (cachedHeroGreeting.name && typeof hl === 'object') {
      h2.append(document.createTextNode(hl.before));
      const nameSpan = document.createElement('span');
      nameSpan.setAttribute('dir', 'ltr');
      nameSpan.style.unicodeBidi = 'isolate';
      nameSpan.textContent = cachedHeroGreeting.name;
      h2.append(nameSpan);
      if (hl.after) h2.append(document.createTextNode(hl.after));
    } else {
      h2.textContent = typeof hl === 'object' ? hl.before : String(hl || '');
    }
    const p = document.createElement('p');
    p.textContent = cachedHeroGreeting.subtitle;
    hero.append(h2, p);
    wrap.appendChild(hero);
    renderSuggestionsBar([]);
    return;
  }

  cachedHeroGreeting = null;
  body.classList.remove('is-empty');
  syncShareButtonVisibility(true);
  renderSuggestionsBar(messages);
  const frag = document.createDocumentFragment();
  messages.forEach((m, idx) => {
    appendBubble(m.role === 'user' ? 'user' : 'model', m.content, {
      images: m.images || [],
      files: m.files || [],
      polls: m.polls || [],
      cards: m.cards || [],
      reaction: m.reaction || '',
      feedback: m.feedback || '',
      ts: m.ts || 0,
      msgIndex: idx,
      autoScroll: false,
      targetWrap: frag,
    });
  });
  wrap.appendChild(frag);

  if (!bubbleHooks.isSending() && messages[messages.length - 1]?.role === 'user') {
    const lastUser = messages[messages.length - 1];
    const row = document.createElement('div');
    row.className = 'msg-row model';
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
      bubbleHooks.onResendOrphan(lastUser?.content || '');
    };
    bar.append(txt, retryBtn);
    bubble.appendChild(bar);
    row.append(bubble);
    wrap.appendChild(row);
  }
  requestAnimationFrame(() => {
    wrap.scrollTop = wrap.scrollHeight;
  });
}

export function attachVideoBadgesToBubble(bubble, videos = []) {
  if (!bubble || !Array.isArray(videos) || !videos.length) return;
  let host = bubble.querySelector('.video-badges-row');
  if (!host) {
    host = document.createElement('div');
    host.className = 'video-badges-row';
    bubble.prepend(host);
  }
  host.innerHTML = '';
  videos.forEach((v) => {
    const chip = document.createElement('span');
    chip.className = 'video-badge-chip';
    chip.innerHTML = '<svg class="ico" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg>';
    const lbl = document.createElement('span');
    lbl.textContent = String(v?.name || 'فيديو Google Drive').slice(0, 42);
    chip.appendChild(lbl);
    host.appendChild(chip);
  });
}

export function appendBubble(role, text, attachments = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  const wasEmpty = body?.classList.contains('is-empty');
  body?.classList.remove('is-empty');
  syncShareButtonVisibility(true);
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
  if (role === 'user' && /https?:\/\/drive(?:\.usercontent)?\.google\.com\//i.test(text || '')) {
    attachVideoBadgesToBubble(bubble, [{ name: 'فيديو Google Drive' }]);
  }
  bubble.appendChild(textBox);

  if (role === 'model') {
    const modelWrap = document.createElement('div');
    modelWrap.className = 'msg-model-wrap';
    const head = document.createElement('div');
    head.className = 'msg-model-head';
    const nameEl = document.createElement('span');
    nameEl.className = 'msg-model-name';
    nameEl.textContent = 'A3MELY';
    head.appendChild(nameEl);
    if (attachments.ts) {
      const d = new Date(Number(attachments.ts));
      if (!Number.isNaN(d.getTime())) {
        const tmEl = document.createElement('span');
        tmEl.className = 'msg-time-label';
        tmEl.dataset.ts = String(attachments.ts);
        tmEl.textContent = formatClockTime(d.getHours(), d.getMinutes());
        head.appendChild(tmEl);
      }
    }
    modelWrap.append(head, bubble);

    if (typeof attachments.msgIndex === 'number') {
      const idx = attachments.msgIndex;
      const listItems = extractListItems(text);
      const alreadyVoted = Boolean(attachments.feedback);
      const snippet = String(text || '').replace(/\s+/g, ' ').trim().slice(0, 120);
      const bar = buildModelActionBar({
        onCopy: async () => {
          try {
            await navigator.clipboard.writeText(text || textBox.innerText || '');
            showToast('تم نسخ الرد');
          } catch (_) {
            showToast('تعذّر نسخ الرد');
          }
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
        onLike: alreadyVoted
          ? null
          : () => {
              const tid = getActiveThread()?.id || '';
              setThreadMessageFeedbackAt(tid, idx, 'like');
              trackEvent('feedback', 'reply_like', snippet);
              showToast('شكراً لتقييمك');
            },
        onDislike: alreadyVoted
          ? null
          : () => {
              const tid = getActiveThread()?.id || '';
              setThreadMessageFeedbackAt(tid, idx, 'dislike');
              trackEvent('feedback', 'reply_dislike', snippet);
              showToast('تم تسجيل ملاحظتك لتحسين الرد');
            },
        onRegenerate: async () => {
          if (bubbleHooks.isSending()) return;
          const msgs = getActiveThread()?.messages || [];
          let prevUserIdx = idx - 1;
          while (prevUserIdx >= 0 && msgs[prevUserIdx]?.role !== 'user') prevUserIdx -= 1;
          if (prevUserIdx < 0) return;
          const prevText = String(msgs[prevUserIdx].content || '').replace(/\n\[مرفق:[^\]]+\]$/, '').trim();
          const remaining = truncateActiveThreadFrom(prevUserIdx);
          renderWelcomeAndHistory(remaining);
          await bubbleHooks.onSendWithAttachment(prevText, []);
        },
        onDelete: null,
      });
      modelWrap.appendChild(bar);
    }
    row.append(modelWrap);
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
            isSending: bubbleHooks.isSending,
            onResend: bubbleHooks.onSendWithAttachment,
            onRenderHistory: renderWelcomeAndHistory,
          }),
        onCopy: async () => {
          try {
            await navigator.clipboard.writeText(textBox.innerText || '');
            showToast('تم نسخ الرسالة');
          } catch (_) {
            showToast('تعذّر نسخ الرسالة');
          }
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
