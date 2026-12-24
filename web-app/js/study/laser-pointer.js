import { getRenderedMediaRect } from './media-rect.js';

// Live glowing red laser pointer overlay for the A3MELY Study Room.
// Smoothly glides across the slide/PDF/camera view like a professor's laser pointer,
// with an optional short floating label, and fades out automatically after ~2.4s.

export class StudyLaserPointer {
  constructor({ hostEl }) {
    this.hostEl = hostEl;
    this.dotEl = null;
    this.labelEl = null;
    this.fadeTimer = null;
    this.rafId = null;

    this._mount();
  }

  _mount() {
    if (!this.hostEl) return;
    const dot = document.createElement('div');
    dot.className = 'sr-laser-dot';
    dot.innerHTML = '<span class="sr-laser-label"></span>';
    this.dotEl = dot;
    this.labelEl = dot.querySelector('.sr-laser-label');
    this.hostEl.appendChild(dot);
  }

  point({ x = 500, y = 500, x2 = null, y2 = null, label = '' } = {}) {
    if (!this.hostEl || !this.dotEl) return;
    clearTimeout(this.fadeTimer);
    cancelAnimationFrame(this.rafId);

    const mr = getRenderedMediaRect(this.hostEl);
    const sx = mr.left + (Math.max(0, Math.min(1000, Number(x) || 500)) / 1000) * mr.width;
    const sy = mr.top + (Math.max(0, Math.min(1000, Number(y) || 500)) / 1000) * mr.height;
    const hasSweep = x2 !== null && x2 !== undefined && y2 !== null && y2 !== undefined;
    const ex = hasSweep ? mr.left + (Math.max(0, Math.min(1000, Number(x2) || x)) / 1000) * mr.width : sx;
    const ey = hasSweep ? mr.top + (Math.max(0, Math.min(1000, Number(y2) || y)) / 1000) * mr.height : sy;

    if (this.labelEl) {
      this.labelEl.textContent = label || '';
      this.labelEl.style.display = label ? 'inline-block' : 'none';
    }

    this.dotEl.classList.add('active');
    const start = performance.now();
    const duration = hasSweep ? 900 : 120;

    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      // Ease-out cubic glide
      const ease = 1 - Math.pow(1 - t, 3);
      const px = sx + (ex - sx) * ease;
      const py = sy + (ey - sy) * ease;
      this.dotEl.style.transform = `translate(${px}px, ${py}px)`;
      if (t < 1) this.rafId = requestAnimationFrame(step);
    };
    this.rafId = requestAnimationFrame(step);

    this.fadeTimer = setTimeout(() => {
      this.dotEl?.classList.remove('active');
    }, 2400);
  }

  destroy() {
    clearTimeout(this.fadeTimer);
    cancelAnimationFrame(this.rafId);
    this.dotEl?.remove();
    this.dotEl = null;
    this.labelEl = null;
  }
}
