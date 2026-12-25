// Full-session Notebook Sheet exporter (Print / Save as PDF A4 RTL sheet).
// Bundles: annotated slide/whiteboard snapshot + formula/rule cards + recap & quiz.

const KIND_LABELS = {
  formula: 'معادلة',
  rule: 'قاعدة مهمة',
  comparison: 'مقارنة',
  note: 'ملاحظة',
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

export function buildNotebookHtml({ topic, dateStr, boardDataUrl, cards = [], recap = '' }) {
  const cardsHtml = cards.length
    ? cards
        .map((c) => {
          const kind = KIND_LABELS[c.kind] ? c.kind : 'note';
          const math = c.latex ? `<div class="math" dir="ltr">$$${esc(c.latex)}$$</div>` : '';
          return `
            <div class="card ${kind}">
              <div class="card-head">
                <span class="tag">${KIND_LABELS[kind]}</span>
                <strong>${esc(c.title || 'ملاحظة')}</strong>
              </div>
              ${math}
              ${c.content ? `<p>${esc(c.content)}</p>` : ''}
            </div>
          `;
        })
        .join('')
    : '';

  const slideHtml = boardDataUrl
    ? `<section><h2>السبورة / السلايد بالرسومات</h2><img class="board-img" src="${boardDataUrl}" alt="Annotated board" /></section>`
    : '';

  const cardsSection = cardsHtml ? `<section><h2>كروت المعادلات والملاحظات</h2>${cardsHtml}</section>` : '';

  return `<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <title>Notebook Sheet — ${esc(topic || 'جلسة مذاكرة')}</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" />
  <style>
    @page { size: A4; margin: 16mm; }
    * { box-sizing: border-box; }
    body {
      margin: 0 auto;
      max-width: 820px;
      padding: 24px;
      font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
      color: #1e293b;
      line-height: 1.75;
      background: #fff;
    }
    header {
      border-bottom: 3px solid #1a73e8;
      padding-bottom: 12px;
      margin-bottom: 20px;
    }
    h1 { margin: 0 0 4px; font-size: 22px; color: #0f172a; }
    .meta { font-size: 12.5px; color: #64748b; }
    h2 {
      margin: 22px 0 10px;
      font-size: 15.5px;
      color: #1a73e8;
      border-bottom: 1px solid #dbeafe;
      padding-bottom: 4px;
    }
    .board-img {
      width: 100%;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      display: block;
    }
    .card {
      border: 1px solid #e2e8f0;
      border-right: 4px solid #1a73e8;
      border-radius: 8px;
      padding: 10px 14px;
      margin-bottom: 10px;
      page-break-inside: avoid;
      background: #f8fafc;
    }
    .card.rule { border-right-color: #16a34a; background: #f0fdf4; }
    .card.comparison { border-right-color: #ea580c; background: #fff7ed; }
    .card-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
    .tag {
      font-size: 11px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(26,115,232,0.12);
      color: #174ea6;
    }
    .card p { margin: 4px 0 0; white-space: pre-wrap; font-size: 13.5px; }
    .math { margin: 6px 0; text-align: center; font-size: 14px; }
    .recap {
      white-space: pre-wrap;
      font-size: 14px;
      line-height: 1.85;
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 14px 16px;
    }
    footer {
      margin-top: 26px;
      padding-top: 8px;
      border-top: 1px solid #e2e8f0;
      font-size: 11.5px;
      color: #64748b;
      display: flex;
      justify-content: space-between;
    }
    @media print {
      body { padding: 0; }
      .no-print { display: none; }
    }
  </style>
</head>
<body>
  <header>
    <h1>${esc(topic || 'ملخص جلسة المذاكرة')}</h1>
    <div class="meta">A3MELY Study Notebook · ${esc(dateStr || '')}</div>
  </header>
  ${slideHtml}
  ${cardsSection}
  <section>
    <h2>الملخص والكويز السريع</h2>
    <div class="recap">${esc(recap || '')}</div>
  </section>
  <footer>
    <span>تم إنشاؤه من غرفة المذاكرة اللايف — A3MELY</span>
    <span>صفحة مراجعة جاهزة للطباعة</span>
  </footer>
  <script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script>
    window.addEventListener('load', () => {
      document.querySelectorAll('.math').forEach((el) => {
        const raw = el.textContent.replace(/^\\$\\$|\\$\\$$/g, '').trim();
        if (window.katex && raw) {
          try { window.katex.render(raw, el, { displayMode: true, throwOnError: false }); } catch (_) {}
        }
      });
      const recapEl = document.querySelector('.recap');
      if (recapEl && window.katex?.renderToString) {
        const renderTex = (tex, display) => {
          try {
            const out = window.katex.renderToString(tex.trim(), { displayMode: display, throwOnError: false });
            return display ? '<div dir="ltr" style="text-align:center;margin:6px 0">' + out + '</div>' : '<span dir="ltr" style="display:inline-block">' + out + '</span>';
          } catch (_) { return tex; }
        };
        recapEl.innerHTML = recapEl.innerHTML
          .replace(/\\\\\\[([\\s\\S]+?)\\\\\\]/g, (_, m) => renderTex(m, true))
          .replace(/\\$\\$([\\s\\S]+?)\\$\\$/g, (_, m) => renderTex(m, true))
          .replace(/\\\\\\(([\\s\\S]+?)\\\\\\)/g, (_, m) => renderTex(m, false))
          .replace(/\\$(?!\\s)([^$\\n]+?)(?<!\\s)\\$/g, (_, m) => renderTex(m, false));
      }
      setTimeout(() => window.print(), 350);
    });
  </script>
</body>
</html>`;
}

export function openNotebookSheetPrintView(payload) {
  const html = buildNotebookHtml(payload);
  const win = window.open('', '_blank', 'noopener,noreferrer');
  if (win) {
    win.document.open();
    win.document.write(html);
    win.document.close();
    return true;
  }
  // Fallback when popups are blocked: download standalone HTML notebook
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `a3mely-notebook-${Date.now()}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  return true;
}
