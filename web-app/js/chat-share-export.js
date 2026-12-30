// Conversation Export (PDF / Markdown), Share Popover, and Branded Public Share View
import { shareConversation } from './api.js';
import { getActiveThread } from './threads.js';
import { showToast } from './ui.js';

function esc(str) {
  return String(str || '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function formatMsgPrintHtml(raw) {
  const tokens = [];
  const stash = (h) => {
    tokens.push(h);
    return `@@PRTOK${tokens.length - 1}@@`;
  };
  let src = String(raw || '').replace(/\r\n/g, '\n');
  src = src.replace(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
    const lbl = esc((lang || 'code').trim() || 'code').toUpperCase();
    const body = esc(String(code || '').replace(/\n$/, ''));
    return `\n${stash(`<div class="code-wrap" dir="ltr"><div class="code-lang">${lbl}</div><pre class="code-block"><code>${body}</code></pre></div>`)}\n`;
  });
  src = src.replace(/`([^`\n]+)`/g, (_, code) =>
    stash(`<code class="inline-code" dir="ltr">${esc(code)}</code>`)
  );
  const safe = esc(src);
  const html = safe
    .split('\n')
    .map((line) => {
      const t = line.trim();
      if (!t || /^-{3,}$/.test(t)) return '';
      if (/^@@PRTOK\d+@@$/.test(t)) return t;
      const styled = t
        .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
      if (/^#{1,4}\s+/.test(t)) return `<h3>${styled.replace(/^#{1,4}\s+/, '')}</h3>`;
      if (/^[-•*]\s+/.test(t)) return `<div class="li">${styled.replace(/^[-•*]\s+/, '')}</div>`;
      return `<p>${styled}</p>`;
    })
    .filter(Boolean)
    .join('');
  return html.replace(/@@PRTOK(\d+)@@/g, (_, i) => tokens[Number(i)] || '');
}

export function exportConversationMarkdown(title, messages) {
  if (!messages?.length) {
    showToast('ابدأ محادثة أولاً لتصديرها');
    return;
  }
  const cleanTitle = (title || 'محادثة A3MELY').trim();
  const lines = [`# ${cleanTitle}`, '', `> تم التصدير من A3MELY | اعملي — ${new Date().toLocaleDateString('ar-EG')}`, ''];
  messages.forEach((m) => {
    const who = m.role === 'user' ? 'أنت' : 'A3MELY';
    lines.push(`## ${who}`, '', String(m.content || '').trim(), '', '---', '');
  });
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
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

export function exportConversationPdf(title, messages) {
  if (!messages?.length) {
    showToast('ابدأ محادثة أولاً لتصديرها');
    return;
  }
  const cleanTitle = (title || 'محادثة A3MELY').trim();
  const dateStr = new Date().toLocaleDateString('ar-EG', { dateStyle: 'medium' });
  const bodyHtml = messages
    .map((m) => {
      const isUser = m.role === 'user';
      return `<article class="turn ${isUser ? 'user' : 'model'}">
        <div class="who">${isUser ? 'أنت' : 'A3MELY | اعملي'}</div>
        <div class="content">${formatMsgPrintHtml(m.content || '')}</div>
      </article>`;
    })
    .join('');

  const html = `<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <title>${esc(cleanTitle)} — A3MELY</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" />
  <style>
    @page { size: A4; margin: 15mm; }
    * { box-sizing: border-box; }
    body { margin: 0 auto; max-width: 820px; padding: 24px; font-family: 'Segoe UI', Tahoma, Arial, sans-serif; color: #0f172a; line-height: 1.75; background: #fff; }
    header { display: flex; align-items: center; justify-content: space-between; border-bottom: 3px solid #0070f3; padding-bottom: 12px; margin-bottom: 20px; }
    h1 { margin: 0; font-size: 20px; color: #0f172a; }
    .meta { font-size: 12px; color: #64748b; }
    .turn { margin-bottom: 14px; padding: 12px 14px; border-radius: 10px; border: 1px solid #e2e8f0; page-break-inside: avoid; }
    .turn.user { background: #eff6ff; border-right: 4px solid #0070f3; }
    .turn.model { background: #f8fafc; border-right: 4px solid #14b8a6; }
    .who { font-size: 11.5px; font-weight: 800; color: #0070f3; margin-bottom: 4px; }
    .turn.model .who { color: #0d9488; }
    h3 { margin: 10px 0 4px; font-size: 14.5px; }
    p { margin: 5px 0; font-size: 13.5px; }
    .li { position: relative; padding-right: 12px; margin: 3px 0; font-size: 13.5px; }
    .li::before { content: '•'; position: absolute; right: 0; color: #0070f3; font-weight: 700; }
    .inline-code { direction: ltr; unicode-bidi: isolate; display: inline-block; background: #e2e8f0; padding: 0 5px; border-radius: 4px; font-family: monospace; font-size: 12px; }
    .code-wrap { direction: ltr; text-align: left; margin: 8px 0; border-radius: 8px; overflow: hidden; background: #0b1120; page-break-inside: avoid; }
    .code-lang { padding: 4px 10px; font-size: 10.5px; font-weight: 700; color: #38bdf8; background: #111b30; }
    .code-block { margin: 0; padding: 10px 12px; font-family: monospace; font-size: 12px; color: #e2e8f0; white-space: pre-wrap; word-break: break-word; }
    footer { margin-top: 24px; padding-top: 8px; border-top: 1px solid #e2e8f0; font-size: 11px; color: #64748b; display: flex; justify-content: space-between; }
    @media print { body { padding: 0; } }
  </style>
</head>
<body>
  <header>
    <div><h1>${esc(cleanTitle)}</h1><div class="meta">A3MELY | اعملي · ${esc(dateStr)}</div></div>
  </header>
  ${bodyHtml}
  <footer><span>تم التصدير من A3MELY</span><span>${messages.length} رسائل</span></footer>
  <script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script>
    window.addEventListener('load', () => {
      if (window.katex?.renderToString) {
        const renderTex = (tex, display) => {
          try { return window.katex.renderToString(tex.trim(), { displayMode: display, throwOnError: false }); }
          catch (_) { return tex; }
        };
        document.querySelectorAll('.content').forEach((el) => {
          const stash = [];
          const safe = el.innerHTML.replace(/<(pre|code)\\b[^>]*>[\\s\\S]*?<\\/\\1>/gi, (m) => { stash.push(m); return '@@CS' + (stash.length - 1) + '@@'; });
          el.innerHTML = safe
            .replace(/\\$\\$([\\s\\S]+?)\\$\\$/g, (_, m) => '<div dir="ltr" style="text-align:center;margin:6px 0">' + renderTex(m, true) + '</div>')
            .replace(/\\$(?!\\s)([^$\\n]+?)(?<!\\s)\\$/g, (_, m) => '<span dir="ltr">' + renderTex(m, false) + '</span>')
            .replace(/@@CS(\\d+)@@/g, (_, i) => stash[Number(i)] || '');
        });
      }
      setTimeout(() => window.print(), 300);
    });
  </script>
</body>
</html>`;

  const win = window.open('', '_blank', 'noopener,noreferrer');
  if (win) {
    win.document.open();
    win.document.write(html);
    win.document.close();
    return;
  }
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `a3mely-chat-${Date.now()}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

export function bindShareAndExportMenu() {
  const btn = document.getElementById('share-chat-btn');
  if (!btn || btn.dataset.menuBound === '1') return;
  btn.dataset.menuBound = '1';

  const pop = document.createElement('div');
  pop.className = 'share-export-popover';
  pop.hidden = true;
  pop.innerHTML = `
    <button type="button" data-act="link"><span>🔗</span><span>نسخ رابط مشاركة عام</span></button>
    <button type="button" data-act="pdf"><span>📄</span><span>تصدير المحادثة PDF</span></button>
    <button type="button" data-act="md"><span>📝</span><span>تحميل Markdown (.md)</span></button>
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
      exportConversationPdf(cur.title, cur.messages);
    } else if (act === 'md') {
      exportConversationMarkdown(cur.title, cur.messages);
    } else if (act === 'link') {
      try {
        const res = await shareConversation({ title: cur.title || 'محادثة A3MELY', messages: cur.messages });
        if (res?.ok && res.share_id) {
          const shareUrl = `${window.location.origin}/?share=${res.share_id}`;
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
