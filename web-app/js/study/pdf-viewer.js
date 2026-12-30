// Lazy-loaded PDF.js lecture viewer with page navigation for the A3MELY Live Study Room.
// Renders the current page crisp on <canvas> and forwards compressed JPEG frames to Gemini
// whenever the user opens a PDF or flips to another page.

const PDFJS_VERSION = '3.11.174';
const PDFJS_BASE = `https://cdnjs.cloudflare.com/ajax/libs/pdf.js/${PDFJS_VERSION}`;
const PDFJS_CDN = `${PDFJS_BASE}/pdf.min.js`;
const PDFJS_WORKER = `${PDFJS_BASE}/pdf.worker.min.js`;
const PDFJS_CMAP_URL = `https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS_VERSION}/cmaps/`;
const PDFJS_STD_FONT_URL = `https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS_VERSION}/standard_fonts/`;

let pdfjsReadyPromise = null;

function loadPdfJs() {
  if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
  if (pdfjsReadyPromise) return pdfjsReadyPromise;
  pdfjsReadyPromise = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = PDFJS_CDN;
    s.async = true;
    s.onload = () => {
      if (window.pdfjsLib) {
        window.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER;
        resolve(window.pdfjsLib);
      } else {
        reject(new Error('PDF.js failed to load'));
      }
    };
    s.onerror = () => {
      pdfjsReadyPromise = null;
      reject(new Error('تعذر تحميل عارض ملفات PDF'));
    };
    document.head.appendChild(s);
  });
  return pdfjsReadyPromise;
}

export class StudyPdfViewer {
  constructor({ mediaEl, labelEl, onPageFrame, onPageNudge }) {
    this.mediaEl = mediaEl;
    this.labelEl = labelEl;
    this.onPageFrame = onPageFrame;
    this.onPageNudge = onPageNudge;

    this.pdfDoc = null;
    this.pageNum = 1;
    this.numPages = 0;
    this.fileName = '';
    this.canvasEl = null;
    this.pagerEl = null;
    this.rendering = false;
    this.pendingPage = null;
  }

  isActive() {
    return Boolean(this.pdfDoc);
  }

  async openFile(file) {
    if (!file) return;
    const pdfjsLib = await loadPdfJs();
    const buffer = await file.arrayBuffer();
    this.pdfDoc = await pdfjsLib.getDocument({
      data: buffer,
      cMapUrl: PDFJS_CMAP_URL,
      cMapPacked: true,
      standardFontDataUrl: PDFJS_STD_FONT_URL,
      useSystemFonts: false,
      disableFontFace: false,
      isEvalSupported: false,
    }).promise;
    this.numPages = this.pdfDoc.numPages || 1;
    this.pageNum = 1;
    this.zoom = 1.0;
    this.fileName = file.name || 'محاضرة.pdf';

    this._mountUi();
    await this.renderPage(1, { notifyTutor: true });
  }

  _mountUi() {
    this.mediaEl.innerHTML = '';
    const scrollWrap = document.createElement('div');
    scrollWrap.className = 'sr-pdf-scroll';
    const canvas = document.createElement('canvas');
    canvas.className = 'sr-pdf-canvas';
    canvas.dir = 'ltr';
    canvas.style.direction = 'ltr';
    this.canvasEl = canvas;
    scrollWrap.appendChild(canvas);
    this.mediaEl.appendChild(scrollWrap);

    const pager = document.createElement('div');
    pager.className = 'sr-pdf-pager';
    pager.innerHTML = `
      <button type="button" class="sr-pager-btn" data-act="prev" aria-label="الصفحة السابقة">السابقة</button>
      <span class="sr-pager-info" id="sr-pager-info">1 / ${this.numPages}</span>
      <button type="button" class="sr-pager-btn" data-act="next" aria-label="الصفحة التالية">التالية</button>
      <span class="sr-pager-sep"></span>
      <button type="button" class="sr-pager-btn" data-act="zoom-out" aria-label="تصغير">−</button>
      <span class="sr-pager-zoom" id="sr-pager-zoom">100%</span>
      <button type="button" class="sr-pager-btn" data-act="zoom-in" aria-label="تكبير">+</button>
    `;
    pager.querySelector('[data-act="prev"]')?.addEventListener('click', () => this.goPrev());
    pager.querySelector('[data-act="next"]')?.addEventListener('click', () => this.goNext());
    pager.querySelector('[data-act="zoom-out"]')?.addEventListener('click', () => this.setZoom(this.zoom - 0.15));
    pager.querySelector('[data-act="zoom-in"]')?.addEventListener('click', () => this.setZoom(this.zoom + 0.15));
    this.pagerEl = pager;
    this.mediaEl.appendChild(pager);
  }

  async setZoom(nextZoom) {
    this.zoom = Math.max(0.6, Math.min(2.2, Math.round(nextZoom * 100) / 100));
    const zEl = this.pagerEl?.querySelector('#sr-pager-zoom');
    if (zEl) zEl.textContent = `${Math.round(this.zoom * 100)}%`;
    await this.renderPage(this.pageNum, { notifyTutor: false });
  }

  async renderPage(num, { notifyTutor = true } = {}) {
    if (!this.pdfDoc || !this.canvasEl) return;
    const target = Math.max(1, Math.min(this.numPages, num));
    if (this.rendering) {
      this.pendingPage = target;
      return;
    }
    this.rendering = true;
    this.pageNum = target;
    try {
      const page = await this.pdfDoc.getPage(target);
      const baseViewport = page.getViewport({ scale: 1 });
      const dpr = Math.min(2, Math.max(1.5, window.devicePixelRatio || 1));
      const availW = Math.max(540, (this.mediaEl.clientWidth || 960) - 40);
      const isLandscape = baseViewport.width > baseViewport.height;
      const baseScale = isLandscape
        ? Math.min(availW / baseViewport.width, ((this.mediaEl.clientHeight || 600) - 70) / baseViewport.height)
        : Math.min((availW * 0.88) / baseViewport.width, 1.55);
      const fitScale = Math.max(0.65, baseScale) * (this.zoom || 1.0);
      const viewport = page.getViewport({ scale: fitScale * dpr });

      this.canvasEl.width = Math.round(viewport.width);
      this.canvasEl.height = Math.round(viewport.height);
      this.canvasEl.style.width = `${Math.round(viewport.width / dpr)}px`;
      this.canvasEl.style.height = `${Math.round(viewport.height / dpr)}px`;
      const ctx = this.canvasEl.getContext('2d');
      ctx.direction = 'ltr';
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, this.canvasEl.width, this.canvasEl.height);
      await page.render({ canvasContext: ctx, viewport, intent: 'display' }).promise;

      const info = this.pagerEl?.querySelector('#sr-pager-info');
      if (info) info.textContent = `صفحة ${target} من ${this.numPages}`;
      const prevBtn = this.pagerEl?.querySelector('[data-act="prev"]');
      const nextBtn = this.pagerEl?.querySelector('[data-act="next"]');
      if (prevBtn) prevBtn.disabled = target <= 1;
      if (nextBtn) nextBtn.disabled = target >= this.numPages;
      if (this.labelEl) this.labelEl.textContent = `${this.fileName} — صفحة ${target}/${this.numPages}`;

      this._emitCanvasFrame();
      if (notifyTutor) {
        this.onPageNudge?.(target, this.numPages, this.fileName);
      }
    } finally {
      this.rendering = false;
      if (this.pendingPage !== null) {
        const next = this.pendingPage;
        this.pendingPage = null;
        await this.renderPage(next, { notifyTutor: true });
      }
    }
  }

  _emitCanvasFrame() {
    if (!this.canvasEl) return;
    const w = this.canvasEl.width;
    const h = this.canvasEl.height;
    if (!w || !h) return;
    const maxDim = 768;
    const scale = Math.min(1, maxDim / Math.max(w, h));
    const tmp = document.createElement('canvas');
    tmp.width = Math.round(w * scale);
    tmp.height = Math.round(h * scale);
    tmp.getContext('2d').drawImage(this.canvasEl, 0, 0, tmp.width, tmp.height);
    const dataUrl = tmp.toDataURL('image/jpeg', 0.65);
    const b64 = dataUrl.split(',')[1] || '';
    if (b64) this.onPageFrame?.(b64, 'image/jpeg');
  }

  resendCurrentPage() {
    if (this.pdfDoc && this.canvasEl) this._emitCanvasFrame();
  }

  navigate(action = 'next', page = null) {
    if (!this.pdfDoc) return false;
    const act = String(action || 'next').toLowerCase();
    if (act === 'next') {
      if (this.pageNum < this.numPages) { this.renderPage(this.pageNum + 1, { notifyTutor: true }); return true; }
      return false;
    }
    if (act === 'prev' || act === 'previous') {
      if (this.pageNum > 1) { this.renderPage(this.pageNum - 1, { notifyTutor: true }); return true; }
      return false;
    }
    if (act === 'goto' && page !== null && page !== undefined) {
      const target = Math.max(1, Math.min(this.numPages, Number(page) || 1));
      this.renderPage(target, { notifyTutor: true });
      return true;
    }
    return false;
  }

  goPrev() {
    if (this.pageNum > 1) this.renderPage(this.pageNum - 1, { notifyTutor: true });
  }

  goNext() {
    if (this.pageNum < this.numPages) this.renderPage(this.pageNum + 1, { notifyTutor: true });
  }

  destroy() {
    if (this.pdfDoc) {
      try {
        this.pdfDoc.destroy();
      } catch (_) {}
      this.pdfDoc = null;
    }
    this.canvasEl = null;
    this.pagerEl = null;
    this.numPages = 0;
    this.pageNum = 1;
  }
}
