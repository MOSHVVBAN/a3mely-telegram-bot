// Live Smart Notes & Code Cards renderer for the A3MELY Study Room.
// Receives structured items from Gemini's `write_whiteboard` tool call and renders
// clean cards with Markdown, LTR-isolated code blocks, and KaTeX math support.
import { formatRecapHtml } from './room-recap.js';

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

export class StudyWhiteboard {
  constructor({ listEl, emptyEl, onFirstWrite }) {
    this.listEl = listEl;
    this.emptyEl = emptyEl;
    this.onFirstWrite = onFirstWrite;
    this.items = [];
  }

  addItem(item) {
    if (!item || !this.listEl) return;
    const isFirst = this.items.length === 0;
    this.items.push(item);
    if (this.emptyEl) this.emptyEl.style.display = 'none';

    const kind = KIND_LABELS[item.kind] ? item.kind : 'note';
    const card = document.createElement('div');
    card.className = `sr-wb-card kind-${kind}`;

    const head = document.createElement('div');
    head.className = 'sr-wb-card-head';
    head.innerHTML = `<span class="sr-wb-tag">${KIND_LABELS[kind]}</span><strong>${esc(item.title || 'ملاحظة')}</strong>`;
    card.appendChild(head);

    if (item.latex) {
      const mathBox = document.createElement('div');
      mathBox.className = 'sr-wb-math';
      mathBox.setAttribute('dir', 'ltr');
      if (window.katex?.render) {
        try {
          window.katex.render(item.latex, mathBox, { displayMode: true, throwOnError: false });
        } catch (_) {
          mathBox.textContent = item.latex;
        }
      } else {
        mathBox.textContent = item.latex;
      }
      card.appendChild(mathBox);
    }

    if (item.content) {
      const body = document.createElement('div');
      body.className = 'sr-wb-body';
      body.innerHTML = formatRecapHtml(item.content);
      card.appendChild(body);
    }

    this.listEl.appendChild(card);
    this.listEl.scrollTop = this.listEl.scrollHeight;

    if (isFirst) this.onFirstWrite?.(item);
  }

  clear() {
    this.items = [];
    if (this.listEl) this.listEl.innerHTML = '';
    if (this.emptyEl) this.emptyEl.style.display = '';
  }

  getCount() {
    return this.items.length;
  }
}
