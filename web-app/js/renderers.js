// Single-source-of-truth renderers for BiDi Arabic/English text, files, media, previews, sources & polls
import { openPreviewModal } from './preview-modal.js';
import { openArtifactDrawer } from './artifacts-drawer.js';

const INLINE_TOKEN_RE =
  /(\$(?!\s)([^$\n]+?)(?<!\s)\$|\\\((.+?)\\\)|https?:\/\/[^\s]+|\b\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\s*[-–]\s*\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\b|\b\d{1,4}[\/.-]\d{1,2}(?:[\/.-]\d{1,4})?\b|[A-Za-z][A-Za-z0-9_./:@#+\-,;?!'"()\[\]|=^*% ]*[A-Za-z0-9)_\/?!.\]'"])/g;

function detectDir(text) {
  const s = String(text || '');
  const hasAr = /[\u0600-\u06FF]/.test(s);
  const hasLa = /[A-Za-z]/.test(s);
  return hasAr ? 'rtl' : hasLa ? 'ltr' : 'auto';
}

function normalizePollQuestion(raw) {
  const s = String(raw || '').trim();
  const m = s.match(/^س\s*(\d+)\s*[:.\-–]\s*([\s\S]+)$/);
  if (m && !/[\u0600-\u06FF]/.test(m[2]) && /[A-Za-z]/.test(m[2])) {
    return `${m[1]}. ${m[2].trim()}`;
  }
  return s;
}

function appendBidiInline(targetEl, rawSegment) {
  let lastIdx = 0;
  INLINE_TOKEN_RE.lastIndex = 0;
  let match;
  while ((match = INLINE_TOKEN_RE.exec(rawSegment)) !== null) {
    if (match.index > lastIdx) {
      targetEl.appendChild(document.createTextNode(rawSegment.slice(lastIdx, match.index)));
    }
    const inlineTex = match[2] !== undefined ? match[2] : match[3];
    if (inlineTex !== undefined && window.katex) {
      const mSpan = document.createElement('span');
      mSpan.className = 'math-inline';
      mSpan.setAttribute('dir', 'ltr');
      try {
        window.katex.render(inlineTex, mSpan, { displayMode: false, throwOnError: false });
      } catch (_) {
        mSpan.textContent = match[0];
      }
      targetEl.appendChild(mSpan);
    } else {
      const span = document.createElement('span');
      span.className = 'ltr-span';
      span.setAttribute('dir', 'ltr');
      span.textContent = match[0];
      targetEl.appendChild(span);
    }
    lastIdx = match.index + match[0].length;
  }
  if (lastIdx < rawSegment.length) {
    targetEl.appendChild(document.createTextNode(rawSegment.slice(lastIdx)));
  }
}

function appendTableCellContent(el, rawCell) {
  const clean = String(rawCell || '').trim();
  el.setAttribute('dir', detectDir(clean));
  const lines = clean.split(/<br\s*\/?>/gi);
  lines.forEach((part, idx) => {
    if (idx > 0) el.appendChild(document.createElement('br'));
    const seg = part.trim();
    if (seg) appendRichInline(el, seg);
  });
}

function appendMarkdownTable(container, rows) {
  if (rows.length < 2) return false;
  const parseCells = (ln) =>
    ln
      .trim()
      .replace(/^\|/, '')
      .replace(/\|$/, '')
      .split('|')
      .map((c) => c.trim());

  const sepCells = parseCells(rows[1]);
  if (!sepCells.every((c) => /^:?-{2,}:?$/.test(c))) return false;

  const wrap = document.createElement('div');
  wrap.className = 'msg-table-wrap';
  const tbl = document.createElement('table');
  tbl.className = 'msg-table';

  const thead = document.createElement('thead');
  const htr = document.createElement('tr');
  parseCells(rows[0]).forEach((h) => {
    const th = document.createElement('th');
    appendTableCellContent(th, h);
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  tbl.appendChild(thead);

  const tbody = document.createElement('tbody');
  rows.slice(2).forEach((r) => {
    const tr = document.createElement('tr');
    parseCells(r).forEach((cell) => {
      const td = document.createElement('td');
      appendTableCellContent(td, cell);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  container.appendChild(wrap);
  return true;
}

function renderPlainLines(container, textChunk) {
  const lines = String(textChunk || '').split('\n');
  let tableBuf = [];
  const flushTable = () => {
    if (!tableBuf.length) return;
    if (!appendMarkdownTable(container, tableBuf)) {
      tableBuf.forEach((rawLine) => renderSingleLine(container, rawLine));
    }
    tableBuf = [];
  };

  lines.forEach((line) => {
    const trimmed = line.trim();
    if (trimmed.startsWith('|') && trimmed.endsWith('|') && trimmed.length >= 3) {
      tableBuf.push(trimmed);
      return;
    }
    flushTable();
    renderSingleLine(container, line);
  });
  flushTable();
}

function appendRichInline(targetEl, rawText) {
  const parts = String(rawText || '').split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g);
  parts.forEach((p) => {
    if (!p) return;
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2) {
      const codeEl = document.createElement('code');
      codeEl.className = 'msg-inline-code';
      codeEl.setAttribute('dir', 'ltr');
      codeEl.textContent = p.slice(1, -1);
      targetEl.appendChild(codeEl);
    } else if (p.startsWith('**') && p.endsWith('**') && p.length > 4) {
      const strong = document.createElement('strong');
      appendRichInline(strong, p.slice(2, -2));
      targetEl.appendChild(strong);
    } else if (p.startsWith('*') && p.endsWith('*') && p.length > 2 && !p.startsWith('* ')) {
      const em = document.createElement('em');
      appendRichInline(em, p.slice(1, -1));
      targetEl.appendChild(em);
    } else {
      appendBidiInline(targetEl, p);
    }
  });
}

function renderSingleLine(container, line) {
  const trimmed = line.trim();
  if (/^-{3,}$/.test(trimmed)) {
    const hr = document.createElement('hr');
    hr.className = 'msg-hr';
    container.appendChild(hr);
    return;
  }
  const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
  if (headingMatch) {
    const level = Math.min(headingMatch[1].length, 3);
    const hEl = document.createElement('div');
    hEl.className = `msg-line msg-h${level}`;
    const content = headingMatch[2].trim();
    hEl.setAttribute('dir', detectDir(content));
    appendRichInline(hEl, content);
    container.appendChild(hEl);
    return;
  }

  const lineEl = document.createElement('div');
  lineEl.className = 'msg-line';
  if (!trimmed) {
    lineEl.classList.add('is-blank');
    container.appendChild(lineEl);
    return;
  }

  const bulletMatch = line.match(/^(\s*)([-•*]|\d+\.)\s+(.+)$/);
  if (bulletMatch) {
    const indentSpaces = bulletMatch[1].length;
    const marker = bulletMatch[2];
    const body = bulletMatch[3];
    const isNested = indentSpaces >= 2;
    const isNum = /^\d+\.$/.test(marker);
    lineEl.classList.add(isNum ? 'msg-num-item' : 'msg-bullet-item');
    if (isNested) lineEl.classList.add('is-nested');
    lineEl.setAttribute('dir', detectDir(body));
    if (isNum) {
      const numSpan = document.createElement('span');
      numSpan.className = 'msg-num-marker';
      numSpan.textContent = `${marker} `;
      lineEl.appendChild(numSpan);
    }
    appendRichInline(lineEl, body);
    container.appendChild(lineEl);
    return;
  }

  lineEl.setAttribute('dir', detectDir(line));
  appendRichInline(lineEl, line);
  container.appendChild(lineEl);
}

function renderLinesAndMathBlocks(container, chunk) {
  const normalizedChunk = String(chunk || '')
    .replace(/\\\[([\s\S]*?)\\\]/g, (_, inner) => `$$${inner.trim()}$$`)
    .replace(/\\\(([^\n]+?)\\\)/g, (_, inner) => `$${inner.trim()}$`);
  const mathBlockRe = /\$\$([\s\S]*?)\$\$/g;
  let lastIdx = 0;
  let m;
  while ((m = mathBlockRe.exec(normalizedChunk)) !== null) {
    if (m.index > lastIdx) {
      renderPlainLines(container, normalizedChunk.slice(lastIdx, m.index));
    }
    const box = document.createElement('div');
    box.className = 'msg-math-block';
    box.setAttribute('dir', 'ltr');
    const tex = m[1].trim();
    if (window.katex) {
      try {
        window.katex.render(tex, box, { displayMode: true, throwOnError: false });
      } catch (_) {
        box.textContent = tex;
      }
    } else {
      box.textContent = tex;
    }
    container.appendChild(box);
    lastIdx = m.index + m[0].length;
  }
  if (lastIdx < normalizedChunk.length) {
    renderPlainLines(container, normalizedChunk.slice(lastIdx));
  }
}

export function renderFormattedText(container, text) {
  container.innerHTML = '';
  const raw = String(text || '');
  const fenceRe = /```([a-zA-Z0-9_+#.-]*)[ \t]*\r?\n([\s\S]*?)```/g;
  let lastIdx = 0;
  let match;
  while ((match = fenceRe.exec(raw)) !== null) {
    if (match.index > lastIdx) {
      renderLinesAndMathBlocks(container, raw.slice(lastIdx, match.index));
    }
    const lang = (match[1] || 'code').trim() || 'code';
    const codeText = match[2].replace(/\n$/, '');
    const lineCount = codeText.split('\n').length;
    const isPreviewable = /^(html|htm|svg)$/i.test(lang) || /^<!doctype html|^<html|^<svg[\s>]/i.test(codeText.trim());

    const wrap = document.createElement('div');
    wrap.className = 'msg-code-wrap';

    const bar = document.createElement('div');
    bar.className = 'msg-code-bar';
    bar.setAttribute('dir', 'ltr');

    const langSpan = document.createElement('span');
    langSpan.className = 'msg-code-lang';
    langSpan.textContent = lang.toUpperCase();

    const acts = document.createElement('div');
    acts.className = 'msg-code-acts';

    if (isPreviewable || lineCount >= 6) {
      const prevBtn = document.createElement('button');
      prevBtn.type = 'button';
      prevBtn.className = 'msg-code-btn is-accent';
      prevBtn.textContent = isPreviewable ? 'معاينة ↗' : 'عرض جانبي ↗';
      prevBtn.onclick = () => openArtifactDrawer({ code: codeText, lang });
      acts.appendChild(prevBtn);
    }

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'msg-code-btn';
    copyBtn.textContent = 'نسخ';
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(codeText);
        copyBtn.textContent = 'تم ✓';
        setTimeout(() => { copyBtn.textContent = 'نسخ'; }, 1400);
      } catch (_) {}
    };
    acts.appendChild(copyBtn);
    bar.append(langSpan, acts);

    const pre = document.createElement('pre');
    pre.className = 'msg-code';
    pre.setAttribute('dir', 'ltr');
    const code = document.createElement('code');
    code.textContent = codeText;
    pre.appendChild(code);

    wrap.append(bar, pre);
    container.appendChild(wrap);
    lastIdx = match.index + match[0].length;
  }
  if (lastIdx < raw.length) {
    renderLinesAndMathBlocks(container, raw.slice(lastIdx));
  }
}

function extractSources(rawText) {
  const re = /https?:\/\/[^\s<>)\]]+/gi;
  const seen = new Set();
  const list = [];
  let m;
  while ((m = re.exec(String(rawText || ''))) !== null) {
    const url = m[0].replace(/[.,;:!?،؛]+$/, '');
    if (seen.has(url)) continue;
    seen.add(url);
    try {
      const u = new URL(url);
      list.push({ url, host: u.hostname.replace(/^www\./, '') });
    } catch (_) {}
    if (list.length >= 8) break;
  }
  return list;
}

export function renderAttachments(bubble, text, { images = [], files = [], polls = [], cards = [], onUpdatePdf = null } = {}) {
  images.forEach((img) => {
    if (!img?.data_url) {
      const chip = document.createElement('div');
      chip.className = 'user-file-chip';
      const badge = document.createElement('span');
      badge.className = 'file-badge';
      badge.textContent = 'IMG';
      const nameEl = document.createElement('span');
      nameEl.className = 'file-name';
      nameEl.textContent = img?.caption || 'صورة محفوظة للجلسة السابقة';
      chip.append(badge, nameEl);
      bubble.appendChild(chip);
      return;
    }
    const im = document.createElement('img');
    im.className = 'msg-shot is-clickable';
    im.src = img.data_url;
    im.alt = img.caption || 'Screenshot';
    im.title = 'اضغط للمعاينة بالحجم الكامل';
    im.onclick = () => openPreviewModal({ title: img.caption || 'صورة', dataUrl: img.data_url, isImage: true });
    bubble.appendChild(im);
  });

  if (files.length) {
    const filesWrap = document.createElement('div');
    filesWrap.className = 'msg-files';
    files.forEach((f) => {
      const fname = f.filename || 'document.pdf';
      const ext = (fname.split('.').pop() || 'FILE').toUpperCase().slice(0, 5);
      if (f.is_user_chip) {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'user-file-chip is-clickable';
        chip.title = 'اضغط للمعاينة';
        const badge = document.createElement('span');
        badge.className = 'file-badge';
        badge.textContent = ext;
        const nameEl = document.createElement('span');
        nameEl.className = 'file-name';
        nameEl.setAttribute('dir', 'ltr');
        nameEl.textContent = fname;
        chip.append(badge, nameEl);
        if (f.data_url) {
          chip.onclick = () => openPreviewModal({ title: fname, dataUrl: f.data_url, mime: f.mime });
        }
        filesWrap.appendChild(chip);
        return;
      }
      const card = document.createElement('div');
      card.className = 'file-card';

      if (f.kind === 'audio' && f.data_url) {
        const au = document.createElement('audio');
        au.controls = true;
        au.src = f.data_url;
        au.style.width = '100%';
        card.appendChild(au);
      } else if (f.kind === 'video' && f.data_url) {
        const vd = document.createElement('video');
        vd.controls = true;
        vd.src = f.data_url;
        vd.style.width = '100%';
        vd.style.borderRadius = '8px';
        card.appendChild(vd);
      }

      const infoRow = document.createElement('div');
      infoRow.className = 'file-card-row';

      const info = document.createElement('div');
      info.className = 'file-card-info';
      const badge = document.createElement('span');
      badge.className = 'file-badge';
      badge.textContent = ext;

      const meta = document.createElement('div');
      meta.className = 'file-meta';
      const nameSpan = document.createElement('span');
      nameSpan.className = 'file-name';
      nameSpan.textContent = fname;
      const sizeSpan = document.createElement('span');
      sizeSpan.className = 'file-size';
      sizeSpan.textContent = f.size_kb ? `${f.size_kb} KB` : '';
      meta.append(nameSpan, sizeSpan);
      info.append(badge, meta);

      const actions = document.createElement('div');
      actions.className = 'file-card-actions';
      const prevBtn = document.createElement('button');
      prevBtn.type = 'button';
      prevBtn.className = 'file-card-btn preview-btn';
      prevBtn.textContent = 'معاينة';
      prevBtn.onclick = () =>
        openPreviewModal({
          title: fname,
          dataUrl: f.data_url,
          mime: f.mime,
          sourceText: text || '',
          onUpdatePdf,
        });

      const hasDataUrl = String(f.data_url || '').startsWith('data:');
      if (hasDataUrl) {
        const dl = document.createElement('a');
        dl.className = 'file-card-btn primary';
        dl.textContent = 'تحميل';
        dl.href = f.data_url;
        dl.download = fname;
        actions.append(prevBtn, dl);
      } else {
        actions.append(prevBtn);
      }

      infoRow.append(info, actions);
      card.appendChild(infoRow);
      filesWrap.appendChild(card);
    });
    bubble.appendChild(filesWrap);
  }

  if (polls.length) {
    const pollsWrap = document.createElement('div');
    pollsWrap.className = 'msg-polls';
    polls.forEach((p) => {
      const box = document.createElement('div');
      box.className = 'poll-card';
      const q = document.createElement('div');
      q.className = 'poll-question';
      renderFormattedText(q, normalizePollQuestion(p.question));
      box.appendChild(q);

      const expEl = document.createElement('div');
      expEl.className = 'poll-explanation';
      expEl.style.display = 'none';

      const optsWrap = document.createElement('div');
      optsWrap.className = 'poll-options';
      (p.options || []).forEach((optText, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'poll-opt-btn';
        btn.setAttribute('dir', detectDir(optText));
        appendBidiInline(btn, optText);
        btn.onclick = () => {
          optsWrap.querySelectorAll('.poll-opt-btn').forEach((b, i) => {
            b.disabled = true;
            if (p.correct_option_id === i) b.classList.add('is-correct');
            else if (i === idx && p.correct_option_id !== null && p.correct_option_id !== undefined) {
              b.classList.add('is-wrong');
            }
          });
          if (p.explanation) {
            renderFormattedText(expEl, p.explanation);
            expEl.style.display = 'block';
          }
        };
        optsWrap.appendChild(btn);
      });
      box.append(optsWrap, expEl);
      pollsWrap.appendChild(box);
    });
    bubble.appendChild(pollsWrap);
  }

  cards.forEach((c) => {
    if (c.text && !String(text || '').includes(c.text.slice(0, 30))) {
      const p = document.createElement('div');
      p.style.marginTop = '8px';
      renderFormattedText(p, c.text);
      bubble.appendChild(p);
    }
    if (c.buttons?.length) {
      const linksWrap = document.createElement('div');
      linksWrap.className = 'msg-action-links';
      c.buttons.forEach((b) => {
        const rawUrl = String(b.url || '').trim();
        if (!/^https?:\/\//i.test(rawUrl)) return;
        const a = document.createElement('a');
        a.className = 'action-link-btn';
        a.href = rawUrl;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.textContent = b.text || 'فتح الرابط';
        linksWrap.appendChild(a);
      });
      bubble.appendChild(linksWrap);
    }
  });

  // Clean collapsible Sources tray whenever a reply cites real web URLs
  const sources = extractSources(text);
  if (sources.length) {
    const wrap = document.createElement('details');
    wrap.className = 'msg-sources-wrap';
    const sum = document.createElement('summary');
    sum.className = 'msg-sources-summary';
    sum.textContent = `المصادر (${sources.length})`;
    const list = document.createElement('div');
    list.className = 'msg-sources-list';
    sources.forEach((s) => {
      const a = document.createElement('a');
      a.className = 'source-pill';
      a.href = s.url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.dir = 'ltr';
      a.textContent = s.host;
      list.appendChild(a);
    });
    wrap.append(sum, list);
    bubble.appendChild(wrap);
  }
}

const ICONS = {
  copy: '<svg class="ico" viewBox="0 0 24 24"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  edit: '<svg class="ico" viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  trash: '<svg class="ico" viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/></svg>',
  speak: '<svg class="ico" viewBox="0 0 24 24"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>',
  thumbUp: '<svg class="ico" viewBox="0 0 24 24"><path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2h0a3.13 3.13 0 0 1 3 3.88Z"/></svg>',
  thumbDown: '<svg class="ico" viewBox="0 0 24 24"><path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22h0a3.13 3.13 0 0 1-3-3.88Z"/></svg>',
  regen: '<svg class="ico" viewBox="0 0 24 24"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>',
  pdf: '<svg class="ico" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="12" y1="18" x2="12" y2="12"/><polyline points="9 15 12 18 15 15"/></svg>',
  excel: '<svg class="ico" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/><line x1="9" y1="9" x2="9" y2="21"/></svg>',
  tasks: '<svg class="ico" viewBox="0 0 24 24"><polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>',
};

function makeIconBtn(svgHtml, title, onClick, extraClass = '') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `msg-icon-btn ${extraClass}`.trim();
  b.title = title;
  b.setAttribute('aria-label', title);
  b.innerHTML = svgHtml;
  b.onclick = onClick;
  return b;
}

export function buildUserActionBar({ onEdit, onCopy, onDelete }) {
  const bar = document.createElement('div');
  bar.className = 'msg-actions-bar user-actions';
  if (onEdit) bar.appendChild(makeIconBtn(ICONS.edit, 'تعديل', onEdit));
  if (onCopy) bar.appendChild(makeIconBtn(ICONS.copy, 'نسخ', onCopy));
  if (onDelete) bar.appendChild(makeIconBtn(ICONS.trash, 'حذف', onDelete, 'danger'));
  return bar;
}

export function buildModelActionBar({
  onCopy,
  onExportPdf,
  onExportExcel,
  onAddToTasks,
  onSpeak,
  onLike,
  onDislike,
  onRegenerate,
  onDelete,
}) {
  const bar = document.createElement('div');
  bar.className = 'msg-actions-bar model-actions';
  if (onCopy) bar.appendChild(makeIconBtn(ICONS.copy, 'نسخ الرد', onCopy));
  if (onExportPdf) bar.appendChild(makeIconBtn(ICONS.pdf, 'تصدير PDF', onExportPdf));
  if (onExportExcel) bar.appendChild(makeIconBtn(ICONS.excel, 'تصدير Excel', onExportExcel));
  if (onAddToTasks) bar.appendChild(makeIconBtn(ICONS.tasks, 'أضف للمهام', onAddToTasks));
  if (onSpeak) bar.appendChild(makeIconBtn(ICONS.speak, 'قراءة صوتية', onSpeak));
  if (onLike || onDislike) {
    let upBtn = null;
    let downBtn = null;
    const hideVoteBtns = () => {
      upBtn?.remove();
      downBtn?.remove();
    };
    if (onLike) {
      upBtn = makeIconBtn(ICONS.thumbUp, 'رد ممتاز', () => {
        hideVoteBtns();
        onLike();
      }, 'like-btn');
      bar.appendChild(upBtn);
    }
    if (onDislike) {
      downBtn = makeIconBtn(ICONS.thumbDown, 'رد غير دقيق', () => {
        hideVoteBtns();
        onDislike();
      }, 'dislike-btn');
      bar.appendChild(downBtn);
    }
  }
  if (onRegenerate) bar.appendChild(makeIconBtn(ICONS.regen, 'إعادة التوليد', onRegenerate));
  if (onDelete) bar.appendChild(makeIconBtn(ICONS.trash, 'حذف', onDelete, 'danger'));
  return bar;
}
