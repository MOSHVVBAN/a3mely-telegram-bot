// Multi-file attachments manager (compression, pre-upload progress, chips & preview)
import { uploadAttachmentFile } from './api.js';
import { openPreviewModal } from './preview-modal.js';
import { showToast } from './ui.js';

export const FILE_ACCEPT = 'image/*,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.md,.json';
const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
export const MAX_ATTACH_FILES = 3;

let pendingFiles = []; // [{ id, base64, previewUrl, mime, name, size, fileId, statusText, pct, uploading, uploadPromise, onProgressChange, cancelled, detached, abortCtrl }]

export function getPendingFiles() {
  return [...pendingFiles];
}

export function hasPendingUploads() {
  return pendingFiles.some((f) => Boolean(f.uploading));
}

function syncSendBtnForUploads(isSendingFn = null) {
  const sendBtn = document.getElementById('send-btn');
  if (!sendBtn) return;
  const currentlySending = typeof isSendingFn === 'function' ? isSendingFn() : sendBtn.classList.contains('is-streaming');
  if (!currentlySending) {
    // Never block Send while files upload — sending detaches them and continues upload in-chat!
    sendBtn.disabled = false;
  }
}

export function detachPendingFilesForSend() {
  const detached = pendingFiles.map((pf) => {
    pf.detached = true;
    return pf;
  });
  pendingFiles = [];
  ['image-file-input', 'gallery-file-input', 'camera-file-input'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
  const chipsHost = document.getElementById('attach-chips');
  if (chipsHost) chipsHost.innerHTML = '';
  document.getElementById('attach-preview')?.classList.remove('show');
  syncSendBtnForUploads();
  return detached;
}

export function clearAttachment() {
  pendingFiles.forEach((pf) => {
    pf.cancelled = true;
    try { pf.abortCtrl?.abort(); } catch (_) {}
    if (pf.previewUrl) {
      try { URL.revokeObjectURL(pf.previewUrl); } catch (_) {}
    }
  });
  pendingFiles = [];
  ['image-file-input', 'gallery-file-input', 'camera-file-input'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
  const chipsHost = document.getElementById('attach-chips');
  if (chipsHost) chipsHost.innerHTML = '';
  document.getElementById('attach-preview')?.classList.remove('show');
  syncSendBtnForUploads();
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
    if (isImg && (pf.base64 || pf.previewUrl)) {
      const th = document.createElement('img');
      th.className = 'attach-chip-thumb';
      th.src = pf.base64 || pf.previewUrl;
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
      pf.cancelled = true;
      try { pf.abortCtrl?.abort(); } catch (_) {}
      pendingFiles = pendingFiles.filter((x) => x.id !== pf.id);
      renderAttachChips();
      syncSendBtnForUploads();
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
  const input = document.getElementById('chat-input');
  const tempId = `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const abortCtrl = new AbortController();
  const isImg = String(rawFile.type || '').startsWith('image/');
  const previewUrl = isImg ? URL.createObjectURL(rawFile) : '';
  const entry = {
    id: tempId,
    name: rawFile.name || 'ملف مرفق',
    mime: rawFile.type || '',
    size: rawFile.size || 0,
    base64: '',
    previewUrl,
    fileId: '',
    pct: 0,
    statusText: '0%',
    uploading: true,
    uploadError: false,
    cancelled: false,
    detached: false,
    onProgressChange: null,
    uploadPromise: null,
    abortCtrl,
  };
  const isAlive = () => !abortCtrl.signal.aborted && !entry.cancelled;
  const notifyProgress = () => {
    if (!entry.detached) renderAttachChips();
    try { entry.onProgressChange?.(entry); } catch (_) {}
  };
  pendingFiles.push(entry);
  syncSendBtnForUploads(isSending);
  renderAttachChips();

  entry.uploadPromise = (async () => {
    try {
      const file = await compressImageIfNeeded(rawFile);
      if (!isAlive()) return entry;
      const localObj = await readFileAsDataUrl(file, (pct) => {
        if (!isAlive()) return;
        entry.pct = Math.round(pct * 0.25);
        entry.statusText = `${entry.pct}%`;
        notifyProgress();
      });
      if (!isAlive()) return entry;
      entry.base64 = localObj.base64;
      entry.mime = localObj.mime;
      entry.size = localObj.size;
      const up = await uploadAttachmentFile({
        fileBase64: localObj.base64,
        fileMime: localObj.mime,
        fileName: localObj.name,
        signal: abortCtrl.signal,
        onUploadProgress: (pct) => {
          if (!isAlive()) return;
          const totalPct = 25 + Math.round(pct * 0.75);
          entry.pct = totalPct;
          entry.statusText = totalPct < 100 ? `${totalPct}%` : 'جاهز';
          notifyProgress();
        },
      });
      if (!isAlive()) return entry;
      entry.fileId = up.file_id;
      entry.pct = 100;
      entry.uploading = false;
      const kb = Math.max(1, Math.round((localObj.size || 0) / 1024));
      const sizeTxt = kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} KB`;
      entry.statusText = `${sizeTxt} ✓`;
      notifyProgress();
      if (!entry.detached && suggestedPrompt && input && !input.value.trim()) {
        input.value = suggestedPrompt;
      }
      if (!entry.detached && (suggestedPrompt || rawFile.name?.startsWith('lens_'))) {
        input?.focus();
      }
      return entry;
    } catch (err) {
      entry.uploading = false;
      entry.uploadError = err?.name !== 'AbortError';
      if (err?.name !== 'AbortError' && isAlive()) {
        showToast('تعذّر رفع الملف — حاول مرة أخرى');
        if (!entry.detached) {
          pendingFiles = pendingFiles.filter((x) => x.id !== tempId);
          renderAttachChips();
        }
      }
      notifyProgress();
      return entry;
    } finally {
      entry.uploading = false;
      syncSendBtnForUploads(isSending);
    }
  })();

  await entry.uploadPromise;
}
