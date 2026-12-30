// 1-click annotated whiteboard / slide PNG exporter for the A3MELY Live Study Room.
// Composites the visible background (ruled notebook, PDF canvas, image slide, or live video frame)
// together with the drawing overlay canvas into a single crisp downloadable PNG.

export function captureAnnotatedBoardDataUrl({ hostEl, drawCanvas }) {
  if (!hostEl || !drawCanvas) return '';
  const rect = hostEl.getBoundingClientRect();
  const w = Math.max(1, Math.round(rect.width));
  const h = Math.max(1, Math.round(rect.height));

  const out = document.createElement('canvas');
  out.width = w;
  out.height = h;
  const ctx = out.getContext('2d');

  // 1) Base background (ruled notebook or dark stage)
  const isNotebook = hostEl.classList.contains('notebook-bg');
  ctx.fillStyle = isNotebook ? '#ffffff' : '#17181a';
  ctx.fillRect(0, 0, w, h);

  if (isNotebook) {
    ctx.strokeStyle = '#edf1f7';
    ctx.lineWidth = 1;
    for (let x = 0; x < w; x += 28) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = 0; y < h; y += 28) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
  }

  // 2) Draw underlying slide media (PDF canvas inside .sr-pdf-scroll, image, or video frame)
  const media = hostEl.querySelector('#sr-board-media canvas, #sr-board-media img, #sr-board-media video');
  if (media) {
    const mRect = media.getBoundingClientRect();
    const dx = mRect.left - rect.left;
    const dy = mRect.top - rect.top;
    try {
      ctx.drawImage(media, dx, dy, mRect.width, mRect.height);
    } catch (_) {
      // Cross-origin tainted media fallback: still export drawing layer
    }
  }

  // 3) Composite the Samsung Notes drawing layer
  ctx.drawImage(drawCanvas, 0, 0, w, h);
  try {
    return out.toDataURL('image/png');
  } catch (_) {
    return '';
  }
}

export function exportAnnotatedBoardPng({ hostEl, drawCanvas, filename = 'a3mely-study-board.png' }) {
  const dataUrl = captureAnnotatedBoardDataUrl({ hostEl, drawCanvas });
  if (!dataUrl) return false;
  const link = document.createElement('a');
  link.download = filename;
  link.href = dataUrl;
  document.body.appendChild(link);
  link.click();
  link.remove();
  return true;
}
