// Universal Lightbox Preview Modal for Images, PDFs & Documents (before send & inside chat)
let activeBlobUrl = null;
let modalEl = null;

function revokeActiveUrl() {
  if (activeBlobUrl) {
    try {
      URL.revokeObjectURL(activeBlobUrl);
    } catch (_) {}
    activeBlobUrl = null;
  }
}

function dataUrlToBlobUrl(dataUrl, mime = '') {
  const str = String(dataUrl || '');
  if (!str.startsWith('data:')) return str;
  const b64 = str.split(',')[1] || '';
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  const blob = new Blob([bytes], { type: mime || 'application/octet-stream' });
  activeBlobUrl = URL.createObjectURL(blob);
  return activeBlobUrl;
}

function ensureModal() {
  if (modalEl) return modalEl;
  const backdrop = document.createElement('div');
  backdrop.className = 'preview-modal-backdrop';
  backdrop.id = 'preview-modal-backdrop';
  backdrop.innerHTML = `
    <div class="preview-modal" role="dialog" aria-modal="true" aria-label="معاينة الملف">
      <div class="preview-head">
        <strong class="preview-title" id="preview-title" dir="ltr"></strong>
        <div class="preview-actions">
          <a class="small-btn" id="preview-open-tab" target="_blank" rel="noopener noreferrer">فتح</a>
          <a class="small-btn" id="preview-download" download>تحميل</a>
          <button type="button" class="sm-close-btn" id="preview-close-btn" title="إغلاق">
            <svg class="ico" viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          </button>
        </div>
      </div>
      <div class="preview-body" id="preview-body"></div>
    </div>
  `;
  const close = () => {
    backdrop.classList.remove('open');
    const body = backdrop.querySelector('#preview-body');
    if (body) body.innerHTML = '';
    revokeActiveUrl();
  };
  backdrop.querySelector('#preview-close-btn')?.addEventListener('click', close);
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) close();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && backdrop.classList.contains('open')) close();
  });
  document.body.appendChild(backdrop);
  modalEl = { backdrop, close };
  return modalEl;
}

export function openPreviewModal({ title = 'معاينة', dataUrl = '', mime = '', isImage = false } = {}) {
  if (!dataUrl) return;
  const { backdrop } = ensureModal();
  revokeActiveUrl();

  const titleEl = backdrop.querySelector('#preview-title');
  const bodyEl = backdrop.querySelector('#preview-body');
  const dlEl = backdrop.querySelector('#preview-download');
  const tabEl = backdrop.querySelector('#preview-open-tab');
  if (titleEl) titleEl.textContent = title || 'معاينة';

  const resolvedMime = String(mime || '').toLowerCase();
  const isPdf = resolvedMime.includes('pdf') || /\.pdf$/i.test(title);
  const imgMode = isImage || resolvedMime.startsWith('image/') || /^data:image\//i.test(dataUrl);

  let viewUrl = dataUrl;
  try {
    viewUrl = dataUrlToBlobUrl(dataUrl, resolvedMime || (isPdf ? 'application/pdf' : ''));
  } catch (_) {}

  if (dlEl) {
    dlEl.href = dataUrl;
    dlEl.download = title || 'file';
  }
  if (tabEl) {
    tabEl.href = viewUrl;
    tabEl.style.display = viewUrl ? '' : 'none';
  }

  if (bodyEl) {
    bodyEl.innerHTML = '';
    if (imgMode) {
      const im = document.createElement('img');
      im.className = 'preview-img';
      im.src = dataUrl;
      im.alt = title || 'Preview';
      bodyEl.appendChild(im);
    } else if (isPdf) {
      const frame = document.createElement('iframe');
      frame.className = 'preview-iframe';
      frame.src = viewUrl.includes('#') ? viewUrl : `${viewUrl}#navpanes=0&view=FitH`;
      frame.title = title || 'PDF Preview';
      bodyEl.appendChild(frame);
    } else {
      const box = document.createElement('div');
      box.className = 'preview-doc-fallback';
      const p = document.createElement('p');
      p.textContent = 'المعاينة المباشرة متاحة للصور وملفات PDF — يمكنك تحميل أو فتح هذا الملف:';
      const nm = document.createElement('strong');
      nm.dir = 'ltr';
      nm.textContent = title || 'document';
      box.append(p, nm);
      bodyEl.appendChild(box);
    }
  }
  backdrop.classList.add('open');
}
