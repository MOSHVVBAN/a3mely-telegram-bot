// Compact Floating "Talk or type" Pill HUD template & caption helpers for A3MELY Voice Call.

export function buildVoiceCallWsUrl(apiBase, token, userName = '', mode = 'drive') {
  const base = (apiBase || window.location.origin).replace(/\/+$/, '');
  const wsBase = base.replace(/^http:/i, 'ws:').replace(/^https:/i, 'wss:');
  const qs = new URLSearchParams({
    token: token || '',
    name: (userName || '').slice(0, 40),
  });
  if (mode === 'guide') qs.set('mode', 'guide');
  if (window.pywebview?.api?.execute_local_command) {
    qs.set('desktop', '1');
  } else if (window.A3melyAndroid?.executeLocalAction) {
    qs.set('android', '1');
  }
  return `${wsBase}/api/web/call/live?${qs.toString()}`;
}

export function buildVoiceCallHtml() {
  return `
    <div class="vc-orb-stack pywebview-drag-region" id="vc-pill-bar" data-tauri-drag-region>
      <button type="button" class="vc-ai-orb" id="vc-mic-btn" title="كتم / تشغيل المايك" aria-label="المايك">
        <span class="vc-orb-glow"></span>
        <svg class="vc-orb-mark" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M5.5 3.8L19.6 11.2c.8.4.8 1.5 0 1.9l-6.1 2.7-2.7 6.1c-.4.8-1.5.8-1.9 0L3.8 5.5c-.4-.9.7-2.1 1.7-1.7z"/>
        </svg>
      </button>
      <div class="vc-capsule" data-tauri-drag-region>
        <form class="vc-capsule-form" id="vc-text-form">
          <input
            type="text"
            class="vc-capsule-input"
            id="vc-text-input"
            placeholder="بيسمعك..."
            autocomplete="off"
          />
        </form>
        <button type="button" class="vc-mode-btn" id="vc-mode-btn" title="تبديل بين وضع نفّذ (تحكم تلقائي) ووضع وجّهني (إرشاد فقط)">نفّذ</button>
        <button type="button" class="vc-mini-btn" id="vc-size-btn" title="تصغير / تكبير" aria-label="تصغير">–</button>
        <button type="button" class="vc-stop-btn" id="vc-hangup-btn" title="إيقاف المكالمة" aria-label="إيقاف">
          <span class="vc-stop-sq"></span>
        </button>
      </div>
      <div class="vc-feedback-toast" id="vc-feedback-toast" aria-live="assertive"></div>
    </div>

    <div class="vc-float-meta">
      <div class="vc-actions-feed" id="vc-actions-feed" aria-live="polite"></div>
      <div class="vc-captions" id="vc-captions" aria-live="polite"></div>
    </div>
  `;
}

export function setCallStatus(overlay, text, isErr = false) {
  const input = overlay?.querySelector('#vc-text-input');
  if (input) {
    input.placeholder = text || 'بيسمعك...';
    input.classList.toggle('is-err', !!isErr);
  }
  try { window.A3melyAndroid?.updateCallStatus?.(text || 'بيسمعك...', !!isErr); } catch (_) {}
}

let _feedbackTimer = null;
export function showCallFeedback(overlay, text, isErr = false) {
  const el = overlay?.querySelector('#vc-feedback-toast');
  const clean = String(text || '').trim();
  try {
    if (clean) window.A3melyAndroid?.updateCallStatus?.(clean.slice(0, 48), !!isErr);
  } catch (_) {}
  if (!el) return;
  if (!clean) {
    el.classList.remove('is-visible', 'is-err');
    el.textContent = '';
    return;
  }
  el.textContent = clean.slice(0, 140);
  el.classList.toggle('is-err', !!isErr);
  el.classList.add('is-visible');
  clearTimeout(_feedbackTimer);
  _feedbackTimer = setTimeout(() => {
    el.classList.remove('is-visible');
  }, isErr ? 6500 : 3500);
}

export function updateWaveBars(overlay, rms) {
  const orb = overlay?.querySelector('#vc-mic-btn');
  if (!orb) return;
  const level = Math.min(1, (rms || 0) * 12);
  const scale = (1 + level * 0.16).toFixed(3);
  orb.style.setProperty('--orb-scale', scale);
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
