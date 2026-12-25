// End-of-session recap fetcher, formatter, sidebar thread auto-saver, and Notebook PDF exporter.
import { getApiBase, getSessionToken } from '../config.js';
import { renderWelcomeAndHistory } from '../chat.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  renderThreadsSidebar,
  setActiveThreadTitle,
} from '../threads.js';
import { showToast, switchView } from '../ui.js';
import { openNotebookSheetPrintView } from './notebook-export.js';
import { escapeHtml } from './room-template.js';

export function formatRecapHtml(raw) {
  const esc = String(raw || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return esc
    .split('\n')
    .map((line) => {
      const t = line.trim();
      if (!t || /^-{3,}$/.test(t)) return '';
      if (/^#{1,4}\s+/.test(t)) {
        return `<h4 style="margin:14px 0 6px;font-size:15px;color:#111827">${t.replace(/^#{1,4}\s+/, '')}</h4>`;
      }
      const styled = t
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*\n]+)\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code style="background:#f3f4f6;padding:1px 6px;border-radius:5px;font-size:12.5px;direction:ltr;display:inline-block">$1</code>');
      if (/^[-•*]\s+/.test(t)) {
        return `<div class="sr-recap-bullet">${styled.replace(/^[-•*]\s+/, '')}</div>`;
      }
      if (/^\d+\.\s+/.test(t)) {
        return `<div class="sr-recap-num">${styled}</div>`;
      }
      return `<p style="margin:6px 0">${styled}</p>`;
    })
    .filter(Boolean)
    .join('');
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
  if (!body || !hasStudentTurn || transcript.length < 40) {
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
    const text = (data?.recap || '').trim();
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
      const threadTitle = `ملخص مذاكرة: ${topic}`.slice(0, 48);
      const thread = createNewThread();
      setActiveThreadTitle(threadTitle);
      appendMessageToActiveThread('user', `ملخص جلسة المذاكرة (${topic})`);
      appendMessageToActiveThread('assistant', text);
      renderThreadsSidebar();
      renderWelcomeAndHistory(thread?.messages || []);
      showToast('تم حفظ الملخص والكويز في محادثاتك');
    } catch (_) {}

    body.innerHTML = `
      <div class="sr-recap-box">
        <h3 style="margin-top:0">ملخص جلسة المذاكرة</h3>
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
        topic,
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
