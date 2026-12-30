// End-of-session recap fetcher, formatter, sidebar thread auto-saver, and Notebook PDF exporter.
import { getApiBase, getSessionToken } from '../config.js';
import { renderWelcomeAndHistory } from '../chat.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  getActiveThread,
  renderThreadsSidebar,
  setActiveThreadTitle,
} from '../threads.js';
import { showToast, switchView } from '../ui.js';
import { openNotebookSheetPrintView } from './notebook-export.js';
import { escapeHtml } from './room-template.js';

function renderLatexToHtml(tex, displayMode) {
  const cleanTex = String(tex || '').trim();
  if (!cleanTex) return '';
  if (window.katex?.renderToString) {
    try {
      const rendered = window.katex.renderToString(cleanTex, {
        displayMode: Boolean(displayMode),
        throwOnError: false,
      });
      return displayMode
        ? `<div class="sr-math-block" dir="ltr" style="margin:8px 0;text-align:center;overflow-x:auto">${rendered}</div>`
        : `<span class="sr-math-inline" dir="ltr" style="display:inline-block;vertical-align:middle;margin:0 2px">${rendered}</span>`;
    } catch (_) {}
  }
  const fallback = escapeHtml(cleanTex.replace(/\\[,;:!]/g, ' ').replace(/\\quad/g, '  '));
  return displayMode
    ? `<div dir="ltr" style="margin:8px 0;text-align:center;font-family:monospace">${fallback}</div>`
    : `<span dir="ltr" style="font-family:monospace">${fallback}</span>`;
}

function normalizeLatexDelimiters(raw) {
  return String(raw || '')
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `\n$$${m.trim()}$$\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => `$${m.trim()}$`);
}

export function formatRecapHtml(raw) {
  const tokens = [];
  const stash = (htmlStr) => {
    const idx = tokens.length;
    tokens.push(htmlStr);
    return `@@SRTOK${idx}@@`;
  };
  const stashMath = (tex, displayMode) => stash(renderLatexToHtml(tex, displayMode));

  let src = String(raw || '').replace(/\r\n/g, '\n').replace(/<br\s*\/?>/gi, '\n');

  // 1. Stash fenced code blocks FIRST so their contents are never mangled by math/markdown regexes
  src = src.replace(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
    const label = escapeHtml((lang || 'code').trim() || 'code').toUpperCase();
    const body = escapeHtml(String(code || '').replace(/\n$/, ''));
    return `\n${stash(
      `<div class="sr-recap-code-wrap" dir="ltr"><div class="sr-recap-code-lang">${label}</div><pre class="sr-recap-code"><code>${body}</code></pre></div>`
    )}\n`;
  });

  // 2. Stash inline code BEFORE math & bold/italic so `*`, `$`, `<T>` inside backticks stay intact & LTR-isolated
  src = src.replace(/`([^`\n]+)`/g, (_, code) =>
    stash(`<code class="sr-recap-inline-code" dir="ltr">${escapeHtml(code)}</code>`)
  );

  // 3. Stash LaTeX math
  src = src
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => stashMath(m, true))
    .replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => stashMath(m, true))
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => stashMath(m, false))
    .replace(/\$(?!\s)([^$\n]+?)(?<!\s)\$/g, (_, m) => stashMath(m, false));

  const esc = src
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');

  const html = esc
    .split('\n')
    .map((line) => {
      const t = line.trim();
      if (!t || /^-{3,}$/.test(t)) return '';
      if (/^@@SRTOK\d+@@$/.test(t)) return t;
      const styled = t
        .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
      if (/^#{1,4}\s+/.test(t)) {
        return `<h4 class="sr-recap-heading">${styled.replace(/^#{1,4}\s+/, '')}</h4>`;
      }
      const bulletMatch = line.match(/^(\s*)[-•*]\s+(.+)$/);
      if (bulletMatch) {
        const isNested = bulletMatch[1].length >= 2;
        const bodyStyled = bulletMatch[2]
          .trim()
          .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
          .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
        return `<div class="sr-recap-bullet${isNested ? ' is-nested' : ''}">${bodyStyled}</div>`;
      }
      if (/^\d+\.\s+/.test(t)) {
        return `<div class="sr-recap-num">${styled}</div>`;
      }
      return `<p style="margin:6px 0">${styled}</p>`;
    })
    .filter(Boolean)
    .join('');

  return html.replace(/@@SRTOK(\d+)@@/g, (_, i) => tokens[Number(i)] || '');
}

export async function runStudyRecapFlow({
  body,
  controls,
  topic,
  mode,
  transcript,
  hasStudentTurn,
  savedCards,
  boardSnapshot,
  onClose,
}) {
  if (controls) controls.style.display = 'none';
  if (!body || !hasStudentTurn || transcript.length < 180) {
    onClose();
    return;
  }

  body.innerHTML = `<div class="sr-recap-box"><strong>جاري تجهيز ملخص المكالمة...</strong></div>`;
  try {
    const resp = await fetch(`${getApiBase()}/api/web/study/recap`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${getSessionToken()}`,
      },
      body: JSON.stringify({ topic, mode, transcript }),
    });
    const data = await resp.json().catch(() => ({}));
    if (data?.skip) {
      onClose();
      return;
    }
    const text = (data?.recap || '').trim();
    const rawTitle = (data?.title || '').trim();
    const baseTitle = rawTitle || (topic && topic !== 'جلسة مذاكرة' ? topic : 'ملخص مذاكرة');
    const displayTitle = baseTitle.length <= 28
      ? baseTitle
      : (baseTitle.slice(0, 28).replace(/\s+\S*$/, '').trim() || baseTitle.slice(0, 28).trim());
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
      body.querySelector('#sr-close-overlay')?.addEventListener('click', onClose);
      return;
    }

    try {
      createNewThread();
      appendMessageToActiveThread('user', `ملخص مذاكرة: ${displayTitle}`);
      appendMessageToActiveThread('assistant', normalizeLatexDelimiters(text));
      setActiveThreadTitle(displayTitle);
      const savedThread = getActiveThread();
      renderThreadsSidebar();
      renderWelcomeAndHistory(savedThread?.messages || []);
      showToast('تم حفظ الملخص والكويز في محادثاتك');
    } catch (_) {}

    body.innerHTML = `
      <div class="sr-recap-box">
        <h3 style="margin-top:0">${escapeHtml(displayTitle)}</h3>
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
        topic: displayTitle,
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
      onClose();
      switchView('chat');
    });
    body.querySelector('#sr-close-overlay')?.addEventListener('click', onClose);
  } catch (_) {
    showToast('تعذر تجهيز الملخص حالياً');
    onClose();
  }
}
