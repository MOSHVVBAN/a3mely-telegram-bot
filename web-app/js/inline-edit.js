// Inline edit & resend controller for user messages
import { FILE_ACCEPT, readFileAsDataUrl } from './attachments.js';
import { truncateActiveThreadFrom } from './threads.js';

export function openInlineEdit(row, origText, msgIndex, { isSending, onResend, onRenderHistory }) {
  if (isSending() || row.querySelector('.edit-box')) return;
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
    onRenderHistory(remaining);
    await onResend(updated, editFile ? [editFile] : []);
  };

  rightBtns.append(cancelBtn, saveBtn);
  actions.append(attachBtn, rightBtns);
  box.append(ta, fileTag, fileInput, actions);
  row.appendChild(box);
  ta.focus();
}
