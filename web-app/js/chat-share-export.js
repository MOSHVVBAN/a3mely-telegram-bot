// Conversation Export (Real PDF via backend / Markdown), Share Popover, and Branded Public Share View
import { exportReplyPdf, shareConversation } from './api.js';
import { getActiveThread } from './threads.js';
import { showToast } from './ui.js';

const SHARE_ICONS = {
  link: '<svg class="ico" viewBox="0 0 24 24"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>',
  pdf: '<svg class="ico" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>',
  md: '<svg class="ico" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
};

function esc(str) {
  return String(str || '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function stripEmojisForPdf(text) {
  return String(text || '')
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\uFE0F]/gu, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

function buildConversationMarkdown(title, messages, { forPdf = false } = {}) {
  const cleanTitle = (title || 'محادثة A3MELY').trim();
  const lines = forPdf ? [] : [`# ${cleanTitle}`, ''];
  (messages || []).forEach((m) => {
    const isUser = m.role === 'user';
    const who = isUser ? 'رسالتك' : 'رد اعملي (A3MELY)';
    const rawBody = String(m.content || '').trim();
    const body = forPdf ? stripEmojisForPdf(rawBody) : rawBody;
    lines.push(`## ${who}`, '', body, '', '---', '');
  });
  return lines.join('\n');
}

export function exportConversationMarkdown(title, messages) {
  if (!messages?.length) {
    showToast('ابدأ محادثة أولاً لتصديرها');
    return;
  }
  const cleanTitle = (title || 'محادثة A3MELY').trim();
  const md = buildConversationMarkdown(cleanTitle, messages);
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${cleanTitle.replace(/[\\/:*?"<>|]+/g, '_').slice(0, 48) || 'a3mely-chat'}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  showToast('تم تحميل المحادثة بصيغة Markdown');
}

export async function exportConversationPdf(title, messages) {
  if (!messages?.length) {
    showToast('ابدأ محادثة أولاً لتصديرها');
    return;
  }
  const cleanTitle = (title || 'محادثة A3MELY').trim();
  const content = buildConversationMarkdown(cleanTitle, messages, { forPdf: true });
  showToast('جاري تجهيز ملف الـ PDF...');
  try {
    const res = await exportReplyPdf({ title: cleanTitle, content });
    if (res?.ok && res.data_url) {
      const a = document.createElement('a');
      a.href = res.data_url;
      a.download = res.filename || `${cleanTitle.replace(/[\\/:*?"<>|]+/g, '_').slice(0, 44) || 'A3MELY_Chat'}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      showToast('تم تحميل ملف الـ PDF');
      return;
    }
    showToast('تعذّر إنشاء ملف الـ PDF حالياً');
  } catch (_) {
    showToast('تعذّر إنشاء ملف الـ PDF حالياً');
  }
}

export function bindShareAndExportMenu() {
  const btn = document.getElementById('share-chat-btn');
  if (!btn || btn.dataset.menuBound === '1') return;
  btn.dataset.menuBound = '1';

  const pop = document.createElement('div');
  pop.className = 'share-export-popover';
  pop.hidden = true;
  pop.innerHTML = `
    <button type="button" data-act="link">${SHARE_ICONS.link}<span>نسخ رابط مشاركة عام</span></button>
    <button type="button" data-act="pdf">${SHARE_ICONS.pdf}<span>تصدير المحادثة PDF</span></button>
    <button type="button" data-act="md">${SHARE_ICONS.md}<span>تحميل Markdown (.md)</span></button>
  `;
  document.body.appendChild(pop);

  const closePop = () => { pop.hidden = true; };

  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    const open = pop.hidden;
    if (!open) { closePop(); return; }
    const rect = btn.getBoundingClientRect();
    pop.hidden = false;
    const popW = pop.offsetWidth || 210;
    const left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.left));
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(rect.bottom + 8)}px`;
  });

  document.addEventListener('click', (e) => {
    if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) closePop();
  });

  pop.addEventListener('click', async (e) => {
    const act = e.target.closest('button')?.dataset?.act;
    if (!act) return;
    closePop();
    const cur = getActiveThread();
    if (!cur || !cur.messages?.length) {
      showToast('ابدأ محادثة أولاً لمشاركتها أو تصديرها');
      return;
    }
    if (act === 'pdf') {
      await exportConversationPdf(cur.title, cur.messages);
    } else if (act === 'md') {
      exportConversationMarkdown(cur.title, cur.messages);
    } else if (act === 'link') {
      try {
        const res = await shareConversation({ title: cur.title || 'محادثة A3MELY', messages: cur.messages });
        if (res?.ok && res.share_id) {
          const shareUrl = `${window.location.origin}/s/${encodeURIComponent(res.share_id)}`;
          await navigator.clipboard?.writeText(shareUrl);
          showToast('تم نسخ رابط المشاركة العام');
        }
      } catch (_) {
        showToast('تعذّر إنشاء رابط المشاركة');
      }
    }
  });
}

export function renderPublicShareBanner(shared, { onForkThread, onStartFresh } = {}) {
  const wrap = document.getElementById('chat-messages');
  if (!wrap || !shared) return;
  wrap.querySelector('.public-share-banner')?.remove();

  const card = document.createElement('div');
  card.className = 'public-share-banner';
  card.innerHTML = `
    <div class="psb-main">
      <img src="/assets/icon.png" alt="A3MELY" class="psb-logo" width="38" height="38" />
      <div class="psb-info">
        <span class="psb-badge">محادثة مشتركة عبر A3MELY</span>
        <h3>${esc(shared.title || 'محادثة A3MELY')}</h3>
      </div>
    </div>
    <div class="psb-actions">
      <button type="button" class="primary-btn psb-fork">كمّل على المحادثة دي</button>
      <button type="button" class="small-btn psb-pdf">تصدير PDF</button>
      <button type="button" class="small-btn psb-fresh">محادثة جديدة</button>
    </div>
  `;
  card.querySelector('.psb-fork')?.addEventListener('click', () => {
    card.remove();
    onForkThread?.(shared);
  });
  card.querySelector('.psb-pdf')?.addEventListener('click', () => {
    exportConversationPdf(shared.title, shared.messages || []);
  });
  card.querySelector('.psb-fresh')?.addEventListener('click', () => {
    card.remove();
    onStartFresh?.();
  });
  wrap.prepend(card);
}
