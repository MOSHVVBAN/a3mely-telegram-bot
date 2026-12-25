// Shared visual board controller for the A3MELY Live Study Room.
// Supports: uploading a lecture slide/image, screen sharing (getDisplayMedia),
// periodic compressed JPEG frame forwarding, and live transcript collection.

export class StudyBoardController {
  constructor({ mediaContainerEl, labelEl, onImageFrame, onScreenShareEnded }) {
    this.mediaEl = mediaContainerEl;
    this.labelEl = labelEl;
    this.onImageFrame = onImageFrame;
    this.onScreenShareEnded = onScreenShareEnded;

    this.screenStream = null;
    this.videoEl = null;
    this.frameTimer = null;
    this.lastLuma = null;
    this.transcript = [];
  }

  addTranscript(role, text) {
    const clean = String(text || '').trim();
    if (!clean) return;
    const last = this.transcript[this.transcript.length - 1];
    if (last && last.role === role) {
      const needsSpace =
        last.text &&
        !/[\s\n]$/.test(last.text) &&
        !/^[\s\n.,،؟?!:;)]/.test(clean);
      last.text += (needsSpace ? ' ' : '') + clean;
    } else {
      this.transcript.push({ role, text: clean });
    }
  }

  getTranscriptText() {
    return this.transcript
      .map((item) => `${item.role === 'user' ? 'الطالب' : 'اعملي'}: ${item.text}`)
      .join('\n');
  }

  clearTranscript() {
    this.transcript = [];
  }

  showImageFile(file) {
    if (!file) return Promise.resolve(false);
    this.stopScreenShare();
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || '');
        if (!dataUrl) { resolve(false); return; }
        const img = document.createElement('img');
        img.src = dataUrl;
        img.alt = file.name || 'slide';
        this.mediaEl.innerHTML = '';
        this.mediaEl.appendChild(img);
        if (this.labelEl) this.labelEl.textContent = `معروض الآن: ${file.name || 'صورة المحاضرة'}`;
        img.onload = () => { this._emitCompressedImage(img, true); resolve(true); };
        img.onerror = () => resolve(false);
      };
      reader.onerror = () => resolve(false);
      reader.readAsDataURL(file);
    });
  }

  resendCurrentFrame() {
    if (this.videoEl && this.videoEl.readyState >= 2) {
      this._emitCompressedImage(this.videoEl, true);
      return;
    }
    const img = this.mediaEl?.querySelector('img');
    if (img && img.complete && img.naturalWidth) this._emitCompressedImage(img, true);
  }

  async toggleScreenShare() {
    if (this.screenStream) {
      this.stopScreenShare();
      return false;
    }
    if (!navigator.mediaDevices?.getDisplayMedia) {
      throw new Error('المتصفح لا يدعم مشاركة الشاشة');
    }
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { max: 5 } },
      audio: false,
    });
    this.screenStream = stream;
    const video = document.createElement('video');
    video.srcObject = stream;
    video.autoplay = true;
    video.muted = true;
    video.playsInline = true;
    this.videoEl = video;

    this.mediaEl.innerHTML = '';
    this.mediaEl.appendChild(video);
    if (this.labelEl) this.labelEl.textContent = 'مشاركة الشاشة نشطة — اعملي شايف اللي قدامك';

    stream.getVideoTracks()[0]?.addEventListener('ended', () => {
      const hadStream = Boolean(this.screenStream);
      this.stopScreenShare();
      if (hadStream) this.onScreenShareEnded?.();
    });

    await video.play().catch(() => {});
    if (video.readyState < 2) {
      await new Promise((resolve) => {
        const done = () => resolve();
        video.addEventListener('loadeddata', done, { once: true });
        setTimeout(done, 1200);
      });
    }
    this._captureVideoFrame(true);
    this.frameTimer = setInterval(() => this._captureVideoFrame(false), 5000);
    return true;
  }

  stopScreenShare() {
    clearInterval(this.frameTimer);
    this.frameTimer = null;
    this.lastLuma = null;
    this.screenStream?.getTracks().forEach((t) => t.stop());
    this.screenStream = null;
    this.videoEl = null;
    if (this.labelEl && !this.mediaEl.querySelector('img')) {
      this.labelEl.textContent = 'السبورة / صفحة المحاضرة';
    }
  }

  _frameDiff(sourceEl) {
    const c = document.createElement('canvas');
    c.width = 32;
    c.height = 18;
    const g = c.getContext('2d', { willReadFrequently: true });
    g.drawImage(sourceEl, 0, 0, 32, 18);
    const d = g.getImageData(0, 0, 32, 18).data;
    const luma = new Uint8Array(32 * 18);
    for (let i = 0, j = 0; i < d.length; i += 4, j++) luma[j] = (d[i] * 3 + d[i + 1] * 6 + d[i + 2]) / 10;
    if (!this.lastLuma) return { changed: true, luma };
    let diff = 0;
    for (let i = 0; i < luma.length; i++) diff += Math.abs(luma[i] - this.lastLuma[i]);
    return { changed: diff / luma.length >= 4.0, luma };
  }

  _emitCompressedImage(sourceEl, force = true) {
    const w = sourceEl.naturalWidth || sourceEl.videoWidth || 0;
    const h = sourceEl.naturalHeight || sourceEl.videoHeight || 0;
    if (!w || !h) return;
    const { changed, luma } = this._frameDiff(sourceEl);
    if (!force && !changed) return;
    this.lastLuma = luma;
    const maxDim = force ? 720 : 640;
    const scale = Math.min(1, maxDim / Math.max(w, h));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    canvas.getContext('2d').drawImage(sourceEl, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', force ? 0.58 : 0.50);
    const base64 = dataUrl.split(',')[1] || '';
    if (!base64) return;
    this.onImageFrame?.(base64, 'image/jpeg');
  }

  _captureVideoFrame(force = false) {
    if (!this.videoEl || this.videoEl.readyState < 2) return;
    this._emitCompressedImage(this.videoEl, force);
  }

  destroy() {
    this.stopScreenShare();
  }
}
