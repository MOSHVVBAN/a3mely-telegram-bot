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
    this.lastFrameSig = '';
    this.lastFrameSentAt = 0;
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
    this._capture();
    this.frameTimer = setInterval(() => this._capture(), 2800);
    return true;
  }

  _capture() {
    const v = this.videoEl;
    if (!v || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return;
    const maxDim = 960;
    const scale = Math.min(1, maxDim / Math.max(v.videoWidth, v.videoHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(v.videoWidth * scale);
    canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext('2d').drawImage(v, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.72);
    const b64 = dataUrl.split(',')[1] || '';
    if (!b64) return;
    const sig = `${b64.length}:${b64.slice(0, 64)}:${b64.slice(-64)}`;
    const now = Date.now();
    if (sig === this.lastFrameSig && now - this.lastFrameSentAt < 10_000) return;
    this.lastFrameSig = sig;
    this.lastFrameSentAt = now;
    this.onFrame?.(b64, 'image/jpeg');
  }

  resendCurrentFrame() {
    this.lastFrameSig = '';
    this._capture();
  }

  stop() {
    clearInterval(this.frameTimer);
    this.frameTimer = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.videoEl = null;
  }
}
