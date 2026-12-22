// Multi-file attachments manager (compression, pre-upload progress, chips & preview)
import { uploadAttachmentFile } from './api.js';
import { openPreviewModal } from './preview-modal.js';
import { showToast } from './ui.js';

export const FILE_ACCEPT = 'image/*,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.md,.json';
const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
export const MAX_ATTACH_FILES = 3;

let pendingFiles = []; // [{ id, base64, mime, name, size, fileId, statusText, pct }]
let pendingUploadsCount = 0;

export function getPendingFiles() {
  return [...pendingFiles];
}

export function hasPendingUploads() {
  return pendingUploadsCount > 0;
}

export function clearAttachment() {
  pendingFiles = [];
  pendingUploadsCount = 0;
  const fileInput = document.getElementById('image-file-input');
  if (fileInput) fileInput.value = '';
  const chipsHost = document.getElementById('attach-chips');
  if (chipsHost) chipsHost.innerHTML = '';
  document.getElementById('attach-preview')?.classList.remove('show');
}

export function compressImageIfNeeded(file, maxDim = 1280, quality = 0.78) {
  return new Promise((resolve) => {
    if (!file || !String(file.type || '').startsWith('image/') || file.size < 220 * 1024) {
      resolve(file);
      return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      let { width, height } = img;
      if (width <= maxDim && height <= maxDim && file.size < 450 * 1024) {
        resolve(file);
        return;
      }
      const scale = Math.min(1, maxDim / Math.max(width, height));
      width = Math.max(1, Math.round(width * scale));
      height = Math.max(1, Math.round(height * scale));
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      canvas.getContext('2d').drawImage(img, 0, 0, width, height);
      canvas.toBlob(
        (blob) => {
          if (blob && blob.size < file.size) {
            resolve(new File([blob], (file.name || 'photo').replace(/\.\w+$/, '.jpg'), { type: 'image/jpeg' }));
          } else {
            resolve(file);
          }
        },
        'image/jpeg',
        quality
      );
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(file);
    };
    img.src = url;
  });
}

export function readFileAsDataUrl(file, onProgress = null) {
  return new Promise((resolve, reject) => {
    if (!file) return reject(new Error('no file'));
    if (file.size > MAX_UPLOAD_BYTES) {
      showToast('حجم الملف أكبر من 15 ميجا');
      return reject(new Error('too large'));
    }
    const reader = new FileReader();
    reader.onprogress = (e) => {
      if (typeof onProgress === 'function' && e.lengthComputable && e.total > 0) {
        onProgress(Math.min(99, Math.round((e.loaded / e.total) * 100)));
      }
    };
    reader.onload = () => {
      if (typeof onProgress === 'function') onProgress(100);
      resolve({
        base64: String(reader.result || ''),
        mime: file.type || 'application/octet-stream',
        name: file.name || 'file',
        size: file.size || 0,
      });
    };
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

export function renderAttachChips() {
  const previewEl = document.getElementById('attach-preview');
  const chipsHost = document.getElementById('attach-chips');
  if (!previewEl || !chipsHost) return;
  chipsHost.innerHTML = '';
  if (!pendingFiles.length) {
    previewEl.classList.remove('show');
    return;
  }
  pendingFiles.forEach((pf) => {
    const chip = document.createElement('div');
    chip.className = 'attach-chip is-clickable';
    chip.title = 'اضغط للمعاينة';
    const isImg = Boolean(pf.mime?.startsWith('image/'));
    const top = document.createElement('div');
    top.className = 'attach-chip-top';
    if (isImg && pf.base64) {
      const th = document.createElement('img');
      th.className = 'attach-chip-thumb';
      th.src = pf.base64;
      th.alt = pf.name || 'image';
      top.appendChild(th);
    }
    const nm = document.createElement('span');
    nm.className = 'attach-chip-name';
    nm.dir = 'ltr';
    nm.textContent = pf.name || 'ملف';
    const st = document.createElement('span');
    st.className = 'attach-chip-status';
    st.textContent = pf.statusText || '';
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'small-btn danger';
    rm.style.padding = '0 6px';
    rm.textContent = '✕';
    rm.onclick = (e) => {
      e.stopPropagation();
      pendingFiles = pendingFiles.filter((x) => x.id !== pf.id);
      renderAttachChips();
    };
    top.append(nm, st, rm);
    chip.appendChild(top);
    chip.onclick = () => {
      if (pf.base64) {
        openPreviewModal({ title: pf.name, dataUrl: pf.base64, mime: pf.mime, isImage: isImg });
      }
    };
    if (pf.pct < 100) {
      const track = document.createElement('div');
      track.className = 'attach-progress-track';
      const fill = document.createElement('div');
      fill.className = 'attach-progress-fill';
      fill.style.width = `${pf.pct}%`;
      track.appendChild(fill);
      chip.appendChild(track);
    }
    chipsHost.appendChild(chip);
  });
  previewEl.classList.add('show');
}

export async function handleSelectedFile(rawFile, { suggestedPrompt = '', isSending = () => false } = {}) {
  if (!rawFile) return;
  if (pendingFiles.length >= MAX_ATTACH_FILES) {
    showToast(`يمكن إرفاق حتى ${MAX_ATTACH_FILES} ملفات معاً`);
    return;
  }
  document.getElementById('attach-popover')?.classList.remove('open');
  const sendBtn = document.getElementById('send-btn');
  const input = document.getElementById('chat-input');
  const tempId = `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const entry = {
    id: tempId,
    name: rawFile.name || 'ملف مرفق',
    mime: rawFile.type || '',
    size: rawFile.size || 0,
    base64: '',
    fileId: '',
    pct: 0,
    statusText: '0%',
  };
  pendingFiles.push(entry);
  pendingUploadsCount += 1;
  if (sendBtn && !isSending()) sendBtn.disabled = true;
  renderAttachChips();

  try {
    const file = await compressImageIfNeeded(rawFile);
    const localObj = await readFileAsDataUrl(file, (pct) => {
      entry.pct = Math.round(pct * 0.25);
      entry.statusText = `${entry.pct}%`;
      renderAttachChips();
    });
    entry.base64 = localObj.base64;
    entry.mime = localObj.mime;
    entry.size = localObj.size;
    const up = await uploadAttachmentFile({
      fileBase64: localObj.base64,
      fileMime: localObj.mime,
      fileName: localObj.name,
      onUploadProgress: (pct) => {
        const totalPct = 25 + Math.round(pct * 0.75);
        entry.pct = totalPct;
        entry.statusText = totalPct < 100 ? `${totalPct}%` : 'جاهز';
        renderAttachChips();
      },
    });
    entry.fileId = up.file_id;
    entry.pct = 100;
    const kb = Math.max(1, Math.round((localObj.size || 0) / 1024));
    const sizeTxt = kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} KB`;
    entry.statusText = `${sizeTxt} ✓`;
    renderAttachChips();
    if (suggestedPrompt && input && !input.value.trim()) {
      input.value = suggestedPrompt;
    }
    if (suggestedPrompt || rawFile.name?.startsWith('lens_')) {
      input?.focus();
    }
  } catch (_) {
    showToast('تعذّر رفع الملف — حاول مرة أخرى');
    pendingFiles = pendingFiles.filter((x) => x.id !== tempId);
    renderAttachChips();
  } finally {
    pendingUploadsCount = Math.max(0, pendingUploadsCount - 1);
    if (sendBtn && !isSending() && pendingUploadsCount === 0) sendBtn.disabled = false;
  }
}
