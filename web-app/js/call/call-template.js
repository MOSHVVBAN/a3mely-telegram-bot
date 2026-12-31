// Sleek Freefall-style Floating Control Pill HUD template & caption helpers for A3MELY Voice Call.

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
    <div class="vc-pill-bar pywebview-drag-region" id="vc-pill-bar" data-tauri-drag-region>
      <div class="vc-drag-grip" data-tauri-drag-region title="اسحب لتحريك الشريط" aria-hidden="true">⋮⋮</div>
      <button type="button" class="vc-mic-btn" id="vc-mic-btn" title="كتم / تشغيل المايك" aria-label="المايك">
        <svg class="vc-mic-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="9" y="2" width="6" height="12" rx="3"/>
          <path d="M5 10a7 7 0 0 0 14 0"/>
          <line x1="12" y1="17" x2="12" y2="21"/>
        </svg>
      </button>
      <form class="vc-capsule-form" id="vc-text-form">
        <input
          type="text"
          class="vc-capsule-input"
          id="vc-text-input"
          placeholder="اتكلم أو اكتب أمر..."
          autocomplete="off"
        />
      </form>
      <button type="button" class="vc-mode-btn" id="vc-mode-btn" title="تبديل بين وضع نفّذ (تحكم تلقائي) ووضع وجّهني (إرشاد فقط)">نفّذ</button>
      <button type="button" class="vc-stop-btn" id="vc-hangup-btn" title="إنهاء الأوامر الصوتية" aria-label="إنهاء">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true">
          <line x1="18" y1="6" x2="6" y2="18"/>
          <line x1="6" y1="6" x2="18" y2="18"/>
        </svg>
      </button>
    </div>

    <div class="vc-feedback-toast" id="vc-feedback-toast" aria-live="assertive"></div>
    <div class="vc-float-meta">
      <div class="vc-actions-feed" id="vc-actions-feed" aria-live="polite"></div>
      <div class="vc-captions" id="vc-captions" aria-live="polite"></div>
    </div>
  `;
}

export function setCallStatus(overlay, text, isErr = false) {
  const input = overlay?.querySelector('#vc-text-input');
  if (input) {
    input.placeholder = text || 'اتكلم أو اكتب أمر...';
    input.classList.toggle('is-err', !!isErr);
  }
  try { window.A3melyAndroid?.updateCallStatus?.(text || 'بيسمعك...', !!isErr); } catch (_) {}
}

let _feedbackTimer = null;
export function showCallFeedback(overlay, text, isErr = false) {
  const el = overlay?.querySelector('#vc-feedback-toast');
  const clean = String(text || '').trim();
  if (!clean || clean.startsWith('APP:') || clean.includes('ELEMENTS:') || clean.startsWith('STEPS_EXECUTED')) {
    return;
  }
  const isQuestion = /[?؟]/.test(clean);
  try {
    window.A3melyAndroid?.showCallFeedback?.(clean.slice(0, 150), !!isErr);
  } catch (_) {}
  if (!el) return;
  el.textContent = clean.slice(0, 180);
  el.classList.toggle('is-err', !!isErr);
  el.classList.toggle('is-question', !isErr && isQuestion);
  el.classList.add('is-visible');
  clearTimeout(_feedbackTimer);
  _feedbackTimer = setTimeout(() => {
    el.classList.remove('is-visible', 'is-question');
  }, isErr ? 5500 : (isQuestion ? 10000 : 4200));
}

export function updateWaveBars(overlay, rms) {
  const btn = overlay?.querySelector('#vc-mic-btn');
  if (!btn) return;
  const level = Math.min(1, (rms || 0) * 12);
  btn.style.setProperty('--orb-scale', (1 + level * 0.14).toFixed(3));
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
    while (box.children.length > 3) box.firstElementChild?.remove();
  }
  box.scrollTop = box.scrollHeight;
}
