// Smooth inline Split-Screen Camera Drawer with Lens Chips, Hardware/Digital Zoom & Pinch-to-Zoom
import { showToast } from './ui.js';

let stream = null;
let videoTrack = null;
let facingMode = 'environment';
let onCaptureCb = null;
let openToken = 0;
let activeCloseFn = null;
let lifecycleBound = false;

let currentZoom = 1;
let minZoom = 1;
let maxZoom = 4;
let hardwareZoom = false;
let pinchStartDist = 0;
let pinchStartZoom = 1;

export function initInlineCamera({ onCapture, fallbackInput }) {
  onCaptureCb = onCapture;
  const drawer = document.getElementById('camera-drawer');
  const chatSection = drawer?.closest('.view-container');
  const video = document.getElementById('camera-video');
  const lensStrip = document.getElementById('camera-lens-strip');
  const shutterBtn = document.getElementById('camera-shutter-btn');
  const flipBtn = document.getElementById('camera-flip-btn');
  const closeBtn = document.getElementById('camera-close-btn');

  if (!drawer || !video) return { open: () => fallbackInput?.click(), close: () => {} };

  function updateVideoTransform() {
    const mirror = facingMode === 'user' ? -1 : 1;
    const scale = hardwareZoom ? 1 : currentZoom;
    video.style.transform = `scaleX(${mirror}) scale(${scale})`;
  }

  function renderLensChips() {
    if (!lensStrip) return;
    lensStrip.innerHTML = '';
    const presets = minZoom < 0.9 ? [0.5, 1, 2, 3] : [1, 2, 3];
    const valid = presets.filter((z) => z >= minZoom - 0.05 && z <= maxZoom + 0.05);
    if (!valid.length) valid.push(1, 2);

    valid.forEach((z) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'cam-lens-btn';
      btn.dataset.zoom = String(z);
      btn.textContent = z < 1 ? '.5×' : `${z}×`;
      btn.onclick = () => applyZoom(z);
      lensStrip.appendChild(btn);
    });
    syncActiveLensChip();
  }

  function syncActiveLensChip() {
    if (!lensStrip) return;
    let closestBtn = null;
    let bestDiff = Infinity;
    lensStrip.querySelectorAll('.cam-lens-btn').forEach((btn) => {
      const z = Number(btn.dataset.zoom || 1);
      const diff = Math.abs(z - currentZoom);
      if (diff < bestDiff) {
        bestDiff = diff;
        closestBtn = btn;
      }
      btn.classList.remove('active');
    });
    if (closestBtn) {
      closestBtn.classList.add('active');
      const presetZ = Number(closestBtn.dataset.zoom || 1);
      // Display live exact zoom (e.g. 1.7×) when pinching between presets
      const isCustom = Math.abs(currentZoom - presetZ) >= 0.12;
      closestBtn.textContent = isCustom ? `${currentZoom.toFixed(1)}×` : presetZ < 1 ? '.5×' : `${presetZ}×`;
    }
  }

  async function applyZoom(target) {
    const clamped = Math.max(minZoom, Math.min(maxZoom, Number(target) || 1));
    currentZoom = clamped;
    if (hardwareZoom && videoTrack?.applyConstraints) {
      try {
        await videoTrack.applyConstraints({ advanced: [{ zoom: clamped }] });
      } catch (_) {
        hardwareZoom = false;
      }
    }
    updateVideoTransform();
    syncActiveLensChip();
  }

  async function startStream() {
    const myToken = ++openToken;
    stopStream();
    if (document.hidden) return false;
    if (!navigator.mediaDevices?.getUserMedia) {
      fallbackInput?.click();
      return false;
    }
    try {
      const nextStream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: facingMode },
          width: { ideal: 1024 },
          height: { ideal: 768 },
        },
        audio: false,
      });
      // If user closed the drawer, switched views, or backgrounded the page while waiting for permission/stream, stop immediately!
      if (myToken !== openToken || document.hidden) {
        nextStream.getTracks().forEach((t) => t.stop());
        return false;
      }
      stream = nextStream;
      videoTrack = stream.getVideoTracks()[0] || null;

      // Detect real optical/hardware zoom capabilities when available
      hardwareZoom = false;
      minZoom = 1;
      maxZoom = 4;
      currentZoom = 1;
      const caps = videoTrack?.getCapabilities?.();
      if (caps && typeof caps.zoom === 'object' && caps.zoom.max > caps.zoom.min) {
        hardwareZoom = true;
        minZoom = Math.max(0.5, Number(caps.zoom.min) || 1);
        maxZoom = Math.min(8, Number(caps.zoom.max) || 4);
        currentZoom = Math.max(minZoom, Math.min(maxZoom, 1));
      }

      video.srcObject = stream;
      updateVideoTransform();
      renderLensChips();
      await video.play();
      if (myToken !== openToken || document.hidden) {
        close();
        return false;
      }
      drawer.classList.add('open');
      chatSection?.classList.add('is-camera-open');
      return true;
    } catch (_) {
      if (myToken !== openToken || document.hidden) return false;
      showToast('تعذّر فتح الكاميرا مباشرة — جاري فتح كاميرا الجهاز');
      fallbackInput?.click();
      return false;
    }
  }

  function stopStream() {
    if (video?.srcObject && typeof video.srcObject.getTracks === 'function') {
      video.srcObject.getTracks().forEach((t) => t.stop());
    }
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    videoTrack = null;
    if (video) {
      try {
        video.pause();
      } catch (_) {}
      video.srcObject = null;
    }
  }

  function close() {
    openToken += 1;
    drawer.classList.remove('open');
    chatSection?.classList.remove('is-camera-open');
    stopStream();
  }

  function capture() {
    if (!stream || !video.videoWidth) return;
    const vw = video.videoWidth;
    const vh = video.videoHeight;
    const canvas = document.createElement('canvas');
    canvas.width = vw;
    canvas.height = vh;
    const ctx = canvas.getContext('2d');

    // Crop source frame to match digital zoom (hardware zoom is already cropped in video feed)
    const cropFactor = hardwareZoom ? 1 : Math.max(1, currentZoom);
    const sw = vw / cropFactor;
    const sh = vh / cropFactor;
    const sx = (vw - sw) / 2;
    const sy = (vh - sh) / 2;

    if (facingMode === 'user') {
      ctx.translate(canvas.width, 0);
      ctx.scale(-1, 1);
    }
    ctx.drawImage(video, sx, sy, sw, sh, 0, 0, vw, vh);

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
      0.78
    );
  }

  // Smooth two-finger pinch-to-zoom on mobile
  video.addEventListener(
    'touchstart',
    (e) => {
      if (e.touches.length === 2) {
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        pinchStartDist = Math.hypot(dx, dy);
        pinchStartZoom = currentZoom;
      }
    },
    { passive: true }
  );
  video.addEventListener(
    'touchmove',
    (e) => {
      if (e.touches.length === 2 && pinchStartDist > 0) {
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        const dist = Math.hypot(dx, dy);
        applyZoom(pinchStartZoom * (dist / pinchStartDist));
      }
    },
    { passive: true }
  );
  video.addEventListener(
    'touchend',
    () => {
      pinchStartDist = 0;
    },
    { passive: true }
  );

  shutterBtn?.addEventListener('click', capture);
  closeBtn?.addEventListener('click', close);
  flipBtn?.addEventListener('click', async () => {
    facingMode = facingMode === 'environment' ? 'user' : 'environment';
    await startStream();
  });

  // Auto-release camera hardware whenever app is backgrounded, closed, frozen, or switched to another view
  activeCloseFn = close;
  if (!lifecycleBound) {
    lifecycleBound = true;
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) activeCloseFn?.();
    });
    window.addEventListener('pagehide', () => activeCloseFn?.());
    window.addEventListener('beforeunload', () => activeCloseFn?.());
    document.addEventListener('freeze', () => activeCloseFn?.());
    window.addEventListener('a3mely:viewchange', (e) => {
      if (e.detail?.view && e.detail.view !== 'chat') activeCloseFn?.();
    });
  }

  return { open: startStream, close };
}
