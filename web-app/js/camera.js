// Smooth inline Split-Screen Camera Drawer (keeps Chat composer open below, Gemini style)
import { showToast } from './ui.js';

let stream = null;
let facingMode = 'environment';
let onCaptureCb = null;

export function initInlineCamera({ onCapture, fallbackInput }) {
  onCaptureCb = onCapture;
  const drawer = document.getElementById('camera-drawer');
  const chatSection = drawer?.closest('.view-container');
  const video = document.getElementById('camera-video');
  const shutterBtn = document.getElementById('camera-shutter-btn');
  const flipBtn = document.getElementById('camera-flip-btn');
  const closeBtn = document.getElementById('camera-close-btn');

  if (!drawer || !video) return { open: () => fallbackInput?.click(), close: () => {} };

  async function startStream() {
    stopStream();
    if (!navigator.mediaDevices?.getUserMedia) {
      fallbackInput?.click();
      return false;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: facingMode },
          width: { ideal: 1280 },
          height: { ideal: 720 },
        },
        audio: false,
      });
      video.srcObject = stream;
      video.classList.toggle('is-mirrored', facingMode === 'user');
      await video.play();
      drawer.classList.add('open');
      chatSection?.classList.add('is-camera-open');
      return true;
    } catch (_) {
      showToast('تعذّر فتح الكاميرا مباشرة — جاري فتح كاميرا الجهاز');
      fallbackInput?.click();
      return false;
    }
  }

  function stopStream() {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    if (video) video.srcObject = null;
  }

  function close() {
    drawer.classList.remove('open');
    chatSection?.classList.remove('is-camera-open');
    stopStream();
  }

  function capture() {
    if (!stream || !video.videoWidth) return;
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const ctx = canvas.getContext('2d');
    if (facingMode === 'user') {
      ctx.translate(canvas.width, 0);
      ctx.scale(-1, 1);
    }
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    drawer.classList.add('is-flashing');
    setTimeout(() => drawer.classList.remove('is-flashing'), 160);

    canvas.toBlob(
      (blob) => {
        if (!blob) return;
        const file = new File([blob], `camera_${Date.now()}.jpg`, { type: 'image/jpeg' });
        close();
        if (typeof onCaptureCb === 'function') onCaptureCb(file);
      },
      'image/jpeg',
      0.88
    );
  }

  shutterBtn?.addEventListener('click', capture);
  closeBtn?.addEventListener('click', close);
  flipBtn?.addEventListener('click', async () => {
    facingMode = facingMode === 'environment' ? 'user' : 'environment';
    await startStream();
  });

  return { open: startStream, close };
}
