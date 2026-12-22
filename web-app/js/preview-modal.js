// Custom A3MELY Lightbox Preview Modal with native PDF.js canvas viewer (no ugly dark browser chrome!)
const PDFJS_URL = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.min.js';
const PDFJS_WORKER_URL = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js';

let activeBlobUrl = null;
let modalEl = null;
let pdfjsLoadPromise = null;
let activePdfDoc = null;
let activeScale = 1.15;
let renderSeq = 0;
let activeEditCtx = null; // { title, sourceText, onUpdatePdf }

function loadPdfJs() {
  if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
  if (!pdfjsLoadPromise) {
    pdfjsLoadPromise = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = PDFJS_URL;
      s.async = true;
      s.onload = () => {
        if (window.pdfjsLib) {
          window.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
          resolve(window.pdfjsLib);
        } else {
          reject(new Error('pdfjs unavailable'));
        }
      };
      s.onerror = () => reject(new Error('pdfjs load failed'));
      document.head.appendChild(s);
    }).catch((err) => {
      pdfjsLoadPromise = null;
      throw err;
    });
  }
  return pdfjsLoadPromise;
}

function revokeActiveUrl() {
  if (activeBlobUrl) {
    try {
      URL.revokeObjectURL(activeBlobUrl);
    } catch (_) {}
    activeBlobUrl = null;
  }
}

function dataUrlToBytes(dataUrl) {
  const b64 = String(dataUrl || '').split(',')[1] || '';
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

function dataUrlToBlobUrl(dataUrl, mime = '') {
  const str = String(dataUrl || '');
  if (!str.startsWith('data:')) return str;
  const bytes = dataUrlToBytes(str);
  const blob = new Blob([bytes], { type: mime || 'application/octet-stream' });
  activeBlobUrl = URL.createObjectURL(blob);
  return activeBlobUrl;
}

async function renderPdfPages(hostEl, zoomLabel) {
  if (!activePdfDoc || !hostEl) return;
  const seq = ++renderSeq;
  hostEl.innerHTML = '';
  if (zoomLabel) zoomLabel.textContent = `${Math.round(activeScale * 100)}%`;

  const containerWidth = Math.max(300, hostEl.clientWidth - 40);
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  for (let p = 1; p <= activePdfDoc.numPages; p += 1) {
    if (seq !== renderSeq) return;
    const page = await activePdfDoc.getPage(p);
    const baseVp = page.getViewport({ scale: 1 });
    const fitScale = Math.min(1.6, containerWidth / baseVp.width);
    const vp = page.getViewport({ scale: fitScale * activeScale });

    const card = document.createElement('div');
    card.className = 'pdf-page-sheet';
    const canvas = document.createElement('canvas');
    canvas.width = Math.floor(vp.width * dpr);
    canvas.height = Math.floor(vp.height * dpr);
    canvas.style.width = `${Math.floor(vp.width)}px`;
    canvas.style.height = `${Math.floor(vp.height)}px`;

    const badge = document.createElement('span');
    badge.className = 'pdf-page-num';
    badge.textContent = `${p} / ${activePdfDoc.numPages}`;

    card.append(canvas, badge);
    hostEl.appendChild(card);

    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    await page.render({ canvasContext: ctx, viewport: vp }).promise;
  }
}

function ensureModal() {
  if (modalEl) return modalEl;
  const backdrop = document.createElement('div');
  backdrop.className = 'preview-modal-backdrop';
  backdrop.id = 'preview-modal-backdrop';
  backdrop.innerHTML = `
    <div class="preview-modal" role="dialog" aria-modal="true" aria-label="معاينة الملف">
      <div class="preview-head">
        <div class="preview-title-group">
          <strong class="preview-title" id="preview-title" dir="ltr"></strong>
          <span class="preview-page-count" id="preview-page-count"></span>
        </div>
        <div class="preview-actions">
          <div class="preview-zoom-bar" id="preview-zoom-bar" style="display:none;">
            <button type="button" class="pz-btn" id="pz-out" title="تصغير">−</button>
            <span class="pz-label" id="pz-label">100%</span>
            <button type="button" class="pz-btn" id="pz-in" title="تكبير">+</button>
          </div>
          <button type="button" class="small-btn" id="preview-edit-btn" style="display:none;">تعديل النص</button>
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
    renderSeq += 1;
    backdrop.classList.remove('open');
    const body = backdrop.querySelector('#preview-body');
    if (body) body.innerHTML = '';
    activePdfDoc?.destroy?.();
    activePdfDoc = null;
    revokeActiveUrl();
  };

  backdrop.querySelector('#pz-out')?.addEventListener('click', () => {
    if (!activePdfDoc) return;
    activeScale = Math.max(0.65, Math.round((activeScale - 0.15) * 100) / 100);
    renderPdfPages(backdrop.querySelector('#preview-pages'), backdrop.querySelector('#pz-label'));
  });
  backdrop.querySelector('#pz-in')?.addEventListener('click', () => {
    if (!activePdfDoc) return;
    activeScale = Math.min(2.0, Math.round((activeScale + 0.15) * 100) / 100);
    renderPdfPages(backdrop.querySelector('#preview-pages'), backdrop.querySelector('#pz-label'));
  });
  backdrop.querySelector('#preview-edit-btn')?.addEventListener('click', () => {
    if (!activeEditCtx) return;
    const bodyEl = backdrop.querySelector('#preview-body');
    if (!bodyEl) return;
    bodyEl.innerHTML = '';
    const wrap = document.createElement('div');
    wrap.className = 'preview-editor-wrap';
    const ta = document.createElement('textarea');
    ta.className = 'preview-editor-ta';
    ta.value = activeEditCtx.sourceText || '';
    const foot = document.createElement('div');
    foot.className = 'preview-editor-foot';
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'small-btn';
    cancelBtn.textContent = 'إلغاء';
    cancelBtn.onclick = () => openPreviewModal({ ...activeEditCtx, isImage: false });
    const saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.className = 'primary-btn';
    saveBtn.textContent = 'تحديث الـ PDF';
    saveBtn.onclick = async () => {
      const nextText = ta.value.trim();
      if (!nextText || typeof activeEditCtx.onUpdatePdf !== 'function') return;
      saveBtn.disabled = true;
      saveBtn.textContent = 'جاري التحديث...';
      try {
        const updated = await activeEditCtx.onUpdatePdf(nextText, activeEditCtx.title);
        if (updated?.data_url) {
          openPreviewModal({
            title: updated.filename || activeEditCtx.title,
            dataUrl: updated.data_url,
            mime: 'application/pdf',
            sourceText: nextText,
            onUpdatePdf: activeEditCtx.onUpdatePdf,
          });
        }
      } finally {
        saveBtn.disabled = false;
      }
    };
    foot.append(cancelBtn, saveBtn);
    wrap.append(ta, foot);
    bodyEl.appendChild(wrap);
  });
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

export async function openPreviewModal({
  title = 'معاينة',
  dataUrl = '',
  mime = '',
  isImage = false,
  sourceText = '',
  onUpdatePdf = null,
} = {}) {
  const { backdrop } = ensureModal();
  revokeActiveUrl();
  activePdfDoc?.destroy?.();
  activePdfDoc = null;
  activeScale = 1.0;

  const titleEl = backdrop.querySelector('#preview-title');
  const countEl = backdrop.querySelector('#preview-page-count');
  const zoomBar = backdrop.querySelector('#preview-zoom-bar');
  const zoomLabel = backdrop.querySelector('#pz-label');
  const editBtn = backdrop.querySelector('#preview-edit-btn');
  const bodyEl = backdrop.querySelector('#preview-body');
  const dlEl = backdrop.querySelector('#preview-download');
  const tabEl = backdrop.querySelector('#preview-open-tab');
  if (titleEl) titleEl.textContent = title || 'معاينة';
  if (countEl) countEl.textContent = '';
  if (zoomBar) zoomBar.style.display = 'none';

  // If dataUrl was stripped from localStorage after refresh, regenerate on the fly when possible
  if (!dataUrl && sourceText && typeof onUpdatePdf === 'function') {
    backdrop.classList.add('open');
    if (bodyEl) bodyEl.innerHTML = '<div class="preview-loading">جاري تجهيز المعاينة...</div>';
    try {
      const regen = await onUpdatePdf(sourceText, title);
      if (regen?.data_url) {
        return openPreviewModal({
          title: regen.filename || title,
          dataUrl: regen.data_url,
          mime: 'application/pdf',
          sourceText,
          onUpdatePdf,
        });
      }
    } catch (_) {}
    if (bodyEl) bodyEl.innerHTML = '<div class="preview-loading">تعذّر فتح المعاينة حالياً.</div>';
    return;
  }
  if (!dataUrl) {
    backdrop.classList.add('open');
    if (bodyEl) bodyEl.innerHTML = '<div class="preview-loading">المعاينة غير متاحة لهذا الملف بعد إعادة التحميل.</div>';
    return;
  }

  const resolvedMime = String(mime || '').toLowerCase();
  const isPdf = resolvedMime.includes('pdf') || /\.pdf$/i.test(title);
  const imgMode = isImage || resolvedMime.startsWith('image/') || /^data:image\//i.test(dataUrl);
  activeEditCtx = isPdf && sourceText && typeof onUpdatePdf === 'function' ? { title, dataUrl, mime, sourceText, onUpdatePdf } : null;
  if (editBtn) editBtn.style.display = activeEditCtx ? '' : 'none';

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

  backdrop.classList.add('open');
  if (!bodyEl) return;
  bodyEl.innerHTML = '';

  if (imgMode) {
    const im = document.createElement('img');
    im.className = 'preview-img';
    im.src = dataUrl;
    im.alt = title || 'Preview';
    bodyEl.appendChild(im);
    return;
  }

  if (isPdf) {
    const pagesHost = document.createElement('div');
    pagesHost.className = 'pdf-pages-host';
    pagesHost.id = 'preview-pages';
    pagesHost.innerHTML = '<div class="preview-loading">جاري تجهيز الصفحات...</div>';
    bodyEl.appendChild(pagesHost);

    try {
      const pdfjs = await Promise.race([
        loadPdfJs(),
        new Promise((_, rej) => setTimeout(() => rej(new Error('pdfjs timeout')), 2200)),
      ]);
      const src = dataUrl.startsWith('data:') ? { data: dataUrlToBytes(dataUrl) } : viewUrl;
      activePdfDoc = await Promise.race([
        pdfjs.getDocument(src).promise,
        new Promise((_, rej) => setTimeout(() => rej(new Error('pdf parse timeout')), 3500)),
      ]);
      if (countEl) countEl.textContent = `${activePdfDoc.numPages} صفحة`;
      if (zoomBar) zoomBar.style.display = 'inline-flex';
      await renderPdfPages(pagesHost, zoomLabel);
    } catch (_) {
      pagesHost.innerHTML = '';
      const frame = document.createElement('iframe');
      frame.className = 'preview-iframe';
      frame.src = viewUrl.includes('#') ? viewUrl : `${viewUrl}#navpanes=0&view=FitH`;
      frame.title = title || 'PDF Preview';
      pagesHost.appendChild(frame);
    }
    return;
  }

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
