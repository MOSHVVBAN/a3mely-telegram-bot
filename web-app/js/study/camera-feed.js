// Optional live camera feed controller for the A3MELY Live Study Room.
// Defaults to the rear camera (`environment`) so students can point at their notebook
// while A3MELY watches and reviews their handwritten steps in real time.

export class StudyCameraFeed {
  constructor({ mediaEl, labelEl, onFrame }) {
    this.mediaEl = mediaEl;
    this.labelEl = labelEl;
    this.onFrame = onFrame;

    this.stream = null;
    this.videoEl = null;
    this.frameTimer = null;
    this.lastLuma = null;
  }

  isActive() {
    return Boolean(this.stream);
  }

  async start() {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('المتصفح لا يدعم تشغيل الكاميرا');
    }
    this.stop();
    const stream = await navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1280 },
        height: { ideal: 720 },
      },
      audio: false,
    });
    this.stream = stream;

    const video = document.createElement('video');
    video.srcObject = stream;
    video.autoplay = true;
    video.muted = true;
    video.playsInline = true;
    video.style.maxWidth = '100%';
    video.style.maxHeight = '100%';
    video.style.objectFit = 'contain';
    this.videoEl = video;

    this.mediaEl.innerHTML = '';
    this.mediaEl.appendChild(video);
    if (this.labelEl) this.labelEl.textContent = 'الكاميرا لايف — وجّهها على الكشكول';

    await video.play().catch(() => {});
    this._capture(true);
    this.frameTimer = setInterval(() => this._capture(false), 4500);
    return true;
  }

  _capture(force = false) {
    const v = this.videoEl;
    if (!v || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return;
    const probe = document.createElement('canvas');
    probe.width = 32;
    probe.height = 18;
    const pg = probe.getContext('2d', { willReadFrequently: true });
    pg.drawImage(v, 0, 0, 32, 18);
    const pd = pg.getImageData(0, 0, 32, 18).data;
    const luma = new Uint8Array(32 * 18);
    for (let i = 0, j = 0; i < pd.length; i += 4, j++) luma[j] = (pd[i] * 3 + pd[i + 1] * 6 + pd[i + 2]) / 10;
    if (!force && this.lastLuma) {
      let diff = 0;
      for (let i = 0; i < luma.length; i++) diff += Math.abs(luma[i] - this.lastLuma[i]);
      if (diff / luma.length < 6.5) return;
    }
    this.lastLuma = luma;
    const maxDim = 640;
    const scale = Math.min(1, maxDim / Math.max(v.videoWidth, v.videoHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(v.videoWidth * scale);
    canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext('2d').drawImage(v, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.55);
    const b64 = dataUrl.split(',')[1] || '';
    if (b64) this.onFrame?.(b64, 'image/jpeg');
  }

  resendCurrentFrame() {
    this.lastLuma = null;
    this._capture(true);
  }

  stop() {
    clearInterval(this.frameTimer);
    this.frameTimer = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.videoEl = null;
  }
}
