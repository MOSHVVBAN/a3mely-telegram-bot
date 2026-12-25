// Samsung Notes–style interactive annotation canvas for the A3MELY Live Study Room.
// Supports:
// 1) User freehand drawing (Pen, Highlighter, Eraser, Colors, Undo, Clear) via Pointer Events (Mouse/Touch/Stylus)
// 2) Live human-like animated strokes from A3MELY (`draw_on_board` tool): circle, underline, arrow, highlight, text

import { exportAnnotatedBoardPng } from './board-export.js';
import { getRenderedMediaRect } from './media-rect.js';

export class StudyCanvasBoard {
  constructor({ hostEl, onExport }) {
    this.hostEl = hostEl;
    this.onExport = onExport;
    this.canvas = null;
    this.ctx = null;
    this.cursorEl = null;
    this.toolbarEl = null;

    this.tool = 'pen'; // pen | highlighter | eraser | view
    this.color = '#ec4899';
    this.drawing = false;
    this.strokes = []; // history for undo
    this.activeStroke = null;
    this.resizeObs = null;
    this.animQueue = Promise.resolve();
    this.fadeRafId = null;

    this._mount();
  }

  _mount() {
    if (!this.hostEl) return;

    const canvas = document.createElement('canvas');
    canvas.className = 'sr-draw-canvas';
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.hostEl.appendChild(canvas);

    const cursor = document.createElement('div');
    cursor.className = 'sr-pen-cursor';
    cursor.innerHTML = '<span>✎</span><span style="font-size:11px;font-weight:600">اعملي</span>';
    this.cursorEl = cursor;
    this.hostEl.appendChild(cursor);

    const bar = document.createElement('div');
    bar.className = 'sr-notes-bar';
    bar.innerHTML = `
      <button type="button" class="sr-nb-btn active" data-tool="pen" title="قلم">قلم</button>
      <button type="button" class="sr-nb-btn" data-tool="highlighter" title="هايلايتر">تظليل</button>
      <button type="button" class="sr-nb-btn" data-tool="eraser" title="ممحاة">مسح</button>
      <span class="sr-nb-sep"></span>
      <button type="button" class="sr-nb-color active" data-color="#ec4899" style="background:#ec4899" aria-label="وردي"></button>
      <button type="button" class="sr-nb-color" data-color="#eab308" style="background:#eab308" aria-label="أصفر"></button>
      <button type="button" class="sr-nb-color" data-color="#2563eb" style="background:#2563eb" aria-label="أزرق"></button>
      <button type="button" class="sr-nb-color" data-color="#16a34a" style="background:#16a34a" aria-label="أخضر"></button>
      <span class="sr-nb-sep"></span>
      <button type="button" class="sr-nb-btn" data-act="undo" title="تراجع">تراجع</button>
      <button type="button" class="sr-nb-btn" data-act="save" title="حفظ السبورة كصورة">حفظ</button>
      <button type="button" class="sr-nb-btn danger" data-act="clear" title="مسح الكل">تنظيف</button>
    `;
    this.toolbarEl = bar;
    this.hostEl.appendChild(bar);

    this._bindEvents();
    this._syncSize();
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObs = new ResizeObserver(() => this._syncSize());
      this.resizeObs.observe(this.hostEl);
    }
  }

  _syncSize() {
    if (!this.canvas || !this.hostEl) return;
    const rect = this.hostEl.getBoundingClientRect();
    const w = Math.max(1, Math.round(rect.width));
    const h = Math.max(1, Math.round(rect.height));
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (this.canvas.width === Math.round(w * dpr) && this.canvas.height === Math.round(h * dpr)) return;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.canvas.style.width = `${w}px`;
    this.canvas.style.height = `${h}px`;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.redrawAll();
  }

  _bindEvents() {
    this.toolbarEl.querySelectorAll('[data-tool]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.tool = btn.dataset.tool;
        this.toolbarEl.querySelectorAll('[data-tool]').forEach((b) => b.classList.toggle('active', b === btn));
      });
    });
    this.toolbarEl.querySelectorAll('[data-color]').forEach((dot) => {
      dot.addEventListener('click', () => {
        this.color = dot.dataset.color;
        this.toolbarEl.querySelectorAll('[data-color]').forEach((d) => d.classList.toggle('active', d === dot));
      });
    });
    this.toolbarEl.querySelector('[data-act="undo"]')?.addEventListener('click', () => this.undo());
    this.toolbarEl.querySelector('[data-act="save"]')?.addEventListener('click', () => {
      const ok = exportAnnotatedBoardPng({
        hostEl: this.hostEl,
        drawCanvas: this.canvas,
        filename: `a3mely-board-${Date.now()}.png`,
      });
      if (ok) this.onExport?.();
    });
    this.toolbarEl.querySelector('[data-act="clear"]')?.addEventListener('click', () => this.clear());

    const getPt = (e) => {
      const r = this.canvas.getBoundingClientRect();
      return { x: (e.clientX - r.left) / Math.max(1, r.width), y: (e.clientY - r.top) / Math.max(1, r.height) };
    };

    this.canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      this.canvas.setPointerCapture(e.pointerId);
      this.drawing = true;
      const pt = getPt(e);
      this.activeStroke = {
        type: 'freehand',
        tool: this.tool,
        color: this.color,
        points: [pt],
      };
    });

    this.canvas.addEventListener('pointermove', (e) => {
      if (!this.drawing || !this.activeStroke) return;
      const pt = getPt(e);
      this.activeStroke.points.push(pt);
      this.redrawAll();
      this._renderStroke(this.activeStroke);
    });

    const endDraw = () => {
      if (!this.drawing) return;
      this.drawing = false;
      if (this.activeStroke && this.activeStroke.points.length > 0) {
        this.strokes.push(this.activeStroke);
      }
      this.activeStroke = null;
      this.redrawAll();
    };
    this.canvas.addEventListener('pointerup', endDraw);
    this.canvas.addEventListener('pointercancel', endDraw);
  }

  _dims() {
    const r = this.hostEl.getBoundingClientRect();
    return { w: Math.max(1, r.width), h: Math.max(1, r.height) };
  }

  _renderStroke(s, progress = 1) {
    const ctx = this.ctx;
    const { w, h } = this._dims();
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    if (s.type === 'freehand') {
      if (s.tool === 'eraser') {
        ctx.globalCompositeOperation = 'destination-out';
        ctx.lineWidth = 22;
      } else if (s.tool === 'highlighter') {
        ctx.globalAlpha = 0.34;
        ctx.strokeStyle = s.color;
        ctx.lineWidth = 18;
      } else {
        ctx.strokeStyle = s.color;
        ctx.lineWidth = 3.2;
      }
      ctx.beginPath();
      s.points.forEach((p, idx) => {
        const px = p.x * w;
        const py = p.y * h;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
    } else if (s.type === 'ai') {
      const a = s.data;
      const mr = getRenderedMediaRect(this.hostEl);
      const x = mr.left + (a.x / 1000) * mr.width;
      const y = mr.top + (a.y / 1000) * mr.height;
      const x2 = mr.left + (a.x2 / 1000) * mr.width;
      const y2 = mr.top + (a.y2 / 1000) * mr.height;
      const r = (a.r / 1000) * Math.min(mr.width, mr.height);
      const bw = (a.w / 1000) * mr.width;
      const bh = (a.h / 1000) * mr.height;
      ctx.globalAlpha = s.fadeAlpha ?? 1;
      ctx.strokeStyle = a.color || '#ec4899';
      ctx.fillStyle = a.color || '#ec4899';

      if (a.shape === 'circle') {
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.ellipse(x, y, r * 1.12, r * 0.85, -0.06, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * progress);
        ctx.stroke();
      } else if (a.shape === 'underline') {
        ctx.lineWidth = 4.2;
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x + (x2 - x) * progress, y + (y2 - y) * progress);
        ctx.stroke();
      } else if (a.shape === 'arrow') {
        ctx.lineWidth = 3.8;
        const cx = x + (x2 - x) * progress;
        const cy = y + (y2 - y) * progress;
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.quadraticCurveTo((x + x2) / 2, Math.min(y, y2) - 24, cx, cy);
        ctx.stroke();
        if (progress > 0.92) {
          const ang = Math.atan2(y2 - y, x2 - x);
          ctx.beginPath();
          ctx.moveTo(x2, y2);
          ctx.lineTo(x2 - 12 * Math.cos(ang - 0.5), y2 - 12 * Math.sin(ang - 0.5));
          ctx.moveTo(x2, y2);
          ctx.lineTo(x2 - 12 * Math.cos(ang + 0.5), y2 - 12 * Math.sin(ang + 0.5));
          ctx.stroke();
        }
      } else if (s.data.shape === 'highlight') {
        const clampedX = Math.max(mr.left, Math.min(x, mr.left + mr.width - 12));
        const clampedY = Math.max(mr.top, Math.min(y, mr.top + mr.height - 16));
        const maxW = Math.max(12, mr.left + mr.width - clampedX);
        const maxH = Math.max(16, Math.min(mr.height * 0.24, mr.top + mr.height - clampedY));
        const hw = Math.min(maxW, Math.max(16, bw * progress));
        const hh = Math.min(maxH, Math.max(18, bh));
        const fade = s.fadeAlpha ?? 1;
        ctx.save();
        ctx.globalAlpha = 0.18 * fade;
        ctx.fillStyle = a.color || '#eab308';
        if (ctx.roundRect) {
          ctx.beginPath();
          ctx.roundRect(clampedX, clampedY, hw, hh, 8);
          ctx.fill();
        } else {
          ctx.fillRect(clampedX, clampedY, hw, hh);
        }
        ctx.globalAlpha = 0.45 * fade;
        ctx.lineWidth = 1.25;
        ctx.strokeStyle = a.color || '#eab308';
        if (ctx.roundRect) {
          ctx.beginPath();
          ctx.roundRect(clampedX, clampedY, hw, hh, 8);
          ctx.stroke();
        } else {
          ctx.strokeRect(clampedX, clampedY, hw, hh);
        }
        ctx.restore();
      }
      if (a.text && progress > 0.65) {
        const alpha = Math.min(1, (progress - 0.65) / 0.35);
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.font = 'bold 16px system-ui, -apple-system, sans-serif';
        const tx = Math.max(10, Math.min(w - 160, a.shape === 'arrow' ? x2 + 8 : x));
        const ty = Math.max(30, Math.min(h - 16, a.shape === 'circle' ? y - r - 10 : y - 10));
        const metrics = ctx.measureText(a.text);
        const padX = 10;
        const boxW = Math.min(w - tx - 8, metrics.width + padX * 2);
        const boxH = 28;
        const boxY = ty - 20;
        ctx.fillStyle = 'rgba(17, 24, 39, 0.88)';
        ctx.shadowColor = 'rgba(0, 0, 0, 0.32)';
        ctx.shadowBlur = 8;
        if (ctx.roundRect) {
          ctx.beginPath();
          ctx.roundRect(tx - padX / 2, boxY, boxW, boxH, 8);
          ctx.fill();
        } else {
          ctx.fillRect(tx - padX / 2, boxY, boxW, boxH);
        }
        ctx.shadowBlur = 0;
        ctx.strokeStyle = a.color || '#eab308';
        ctx.lineWidth = 2;
        ctx.stroke();
        ctx.fillStyle = '#ffffff';
        ctx.fillText(a.text, tx + padX / 2, ty - 1);
        ctx.restore();
      }
    }
    ctx.restore();
  }

  animateAnnotation(annotation) {
    if (!annotation || !this.canvas) return;
    this.animQueue = this.animQueue.then(
      () =>
        new Promise((resolve) => {
          const stroke = { type: 'ai', data: annotation, createdAt: performance.now(), ttlMs: 8500, fadeAlpha: 1 };
          // Keep at most 2 active AI highlights/annotations so the slide never gets cluttered
          const aiStrokes = this.strokes.filter((s) => s.type === 'ai');
          if (aiStrokes.length >= 2) {
            const oldest = aiStrokes[0];
            const idx = this.strokes.indexOf(oldest);
            if (idx >= 0) this.strokes.splice(idx, 1);
          }
          const duration = annotation.shape === 'text' ? 420 : 580;
          const start = performance.now();

          const step = (now) => {
            const t = Math.min(1, (now - start) / duration);
            this.redrawAll();
            this._renderStroke(stroke, t);

            // Show floating pen cursor following the stroke tip inside media rect
            if (this.cursorEl && t < 1) {
              const mr = getRenderedMediaRect(this.hostEl);
              let px = mr.left + (annotation.x / 1000) * mr.width;
              let py = mr.top + (annotation.y / 1000) * mr.height;
              if (annotation.shape === 'circle') {
                const r = (annotation.r / 1000) * Math.min(mr.width, mr.height);
                const ang = -Math.PI / 2 + Math.PI * 2 * t;
                px += Math.cos(ang) * r * 1.12;
                py += Math.sin(ang) * r * 0.85;
              } else if (annotation.shape === 'arrow' || annotation.shape === 'underline') {
                px += ((annotation.x2 - annotation.x) / 1000) * mr.width * t;
                py += ((annotation.y2 - annotation.y) / 1000) * mr.height * t;
              } else if (annotation.shape === 'highlight') {
                px += (annotation.w / 1000) * mr.width * t;
              }
              this.cursorEl.style.opacity = '1';
              this.cursorEl.style.border = `1.5px solid ${annotation.color || '#ec4899'}`;
              this.cursorEl.style.transform = `translate(${px}px, ${py - 28}px)`;
            }

            if (t < 1) {
              requestAnimationFrame(step);
            } else {
              if (this.cursorEl) this.cursorEl.style.opacity = '0';
              stroke.createdAt = performance.now();
              this.strokes.push(stroke);
              this.redrawAll();
              this._ensureFadeLoop();
              resolve();
            }
          };
          requestAnimationFrame(step);
        }),
    );
  }

  _ensureFadeLoop() {
    if (this.fadeRafId) return;
    const tick = (now) => {
      let hasAi = false;
      let changed = false;
      for (let i = this.strokes.length - 1; i >= 0; i--) {
        const s = this.strokes[i];
        if (s.type !== 'ai') continue;
        const age = now - (s.createdAt || now);
        const ttl = s.ttlMs || 8500;
        if (age >= ttl) {
          this.strokes.splice(i, 1);
          changed = true;
          continue;
        }
        hasAi = true;
        const fadeStart = ttl - 1400;
        if (age > fadeStart) {
          s.fadeAlpha = Math.max(0, 1 - (age - fadeStart) / 1400);
          changed = true;
        }
      }
      if (changed) this.redrawAll();
      if (hasAi) this.fadeRafId = requestAnimationFrame(tick);
      else this.fadeRafId = null;
    };
    this.fadeRafId = requestAnimationFrame(tick);
  }

  clearAiAnnotations() {
    const before = this.strokes.length;
    this.strokes = this.strokes.filter((s) => s.type !== 'ai');
    if (this.strokes.length !== before) this.redrawAll();
  }

  redrawAll() {
    if (!this.ctx || !this.canvas) return;
    const { w, h } = this._dims();
    this.ctx.clearRect(0, 0, w, h);
    for (const s of this.strokes) this._renderStroke(s, 1);
  }

  undo() {
    this.strokes.pop();
    this.redrawAll();
  }

  clear() {
    this.strokes = [];
    this.redrawAll();
  }

  destroy() {
    if (this.fadeRafId) { cancelAnimationFrame(this.fadeRafId); this.fadeRafId = null; }
    this.resizeObs?.disconnect();
    this.canvas?.remove();
    this.cursorEl?.remove();
    this.toolbarEl?.remove();
  }
}
