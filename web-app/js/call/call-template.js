// Compact Floating "Talk or type" Pill HUD template & caption helpers for A3MELY Voice Call.

export function buildVoiceCallWsUrl(apiBase, token, userName = '') {
  const base = (apiBase || window.location.origin).replace(/\/+$/, '');
  const wsBase = base.replace(/^http:/i, 'ws:').replace(/^https:/i, 'wss:');
  const qs = new URLSearchParams({
    token: token || '',
    name: (userName || '').slice(0, 40),
  });
  if (window.pywebview?.api?.execute_local_command) {
    qs.set('desktop', '1');
  }
  return `${wsBase}/api/web/call/live?${qs.toString()}`;
}

export function buildVoiceCallHtml() {
  return `
    <div class="vc-pill-bar pywebview-drag-region" id="vc-pill-bar">
      <img src="/assets/icon.png" alt="A3MELY" class="vc-pill-avatar" />
      <form class="vc-pill-form" id="vc-text-form">
        <input
          type="text"
          class="vc-pill-input"
          id="vc-text-input"
          placeholder="اتكلم أو اكتب أمرك..."
          autocomplete="off"
        />
      </form>
      <button type="button" class="vc-wave-btn" id="vc-mic-btn" title="كتم / تشغيل المايك" aria-label="المايك">
        <span></span><span></span><span></span><span></span>
      </button>
      <button type="button" class="vc-stop-btn" id="vc-hangup-btn" title="إيقاف المكالمة" aria-label="إيقاف">
        <span class="vc-stop-sq"></span>
      </button>
    </div>

    <div class="vc-float-meta">
      <div class="vc-status-pill" id="vc-status">جاري الاتصال...</div>
      <div class="vc-actions-feed" id="vc-actions-feed" aria-live="polite"></div>
      <div class="vc-captions" id="vc-captions" aria-live="polite"></div>
    </div>
  `;
}

export function setCallStatus(overlay, text, isErr = false) {
  const el = overlay?.querySelector('#vc-status');
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-err', !!isErr);
}

export function updateWaveBars(overlay, rms) {
  const bars = overlay?.querySelectorAll('#vc-mic-btn span');
  if (!bars || !bars.length) return;
  const level = Math.min(1, (rms || 0) * 14);
  const mults = [0.65, 1.0, 0.85, 0.55];
  bars.forEach((bar, i) => {
    const h = Math.round(6 + level * 14 * mults[i % mults.length]);
    bar.style.height = `${h}px`;
  });
}

export function finishCallCaptionTurn(overlay) {
  const box = overlay?.querySelector('#vc-captions');
  const last = box?.lastElementChild;
  if (last) last.dataset.sealed = '1';
}

export function appendCallCaption(overlay, speaker, text) {
  const box = overlay?.querySelector('#vc-captions');
  if (!box || !text) return;
  const isAi = speaker === 'ai';
  const last = box.lastElementChild;
  if (last && last.dataset.speaker === speaker && last.dataset.sealed !== '1') {
    const cur = last.textContent || '';
    const needsSpace = cur && !/[\s\n]$/.test(cur) && !/^[\s.,،؟!]/.test(text);
    last.textContent = cur + (needsSpace ? ' ' : '') + text;
  } else {
    const line = document.createElement('div');
    line.className = `vc-cap-line ${isAi ? 'is-ai' : 'is-user'}`;
    line.dataset.speaker = speaker;
    line.textContent = text.trimStart();
    box.appendChild(line);
    while (box.children.length > 6) box.firstElementChild?.remove();
  }
  box.scrollTop = box.scrollHeight;
}
