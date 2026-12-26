// HTML template & UI helpers for the A3MELY Normal Voice Call overlay.

export function buildVoiceCallWsUrl(apiBase, token, userName = '') {
  const base = (apiBase || window.location.origin).replace(/\/+$/, '');
  const wsBase = base.replace(/^http:/i, 'ws:').replace(/^https:/i, 'wss:');
  const qs = new URLSearchParams({
    token: token || '',
    name: (userName || '').slice(0, 40),
  });
  return `${wsBase}/api/web/call/live?${qs.toString()}`;
}

export function buildVoiceCallHtml() {
  return `
    <header class="vc-topbar">
      <div class="vc-brand">
        <span class="vc-live-dot" id="vc-live-dot"></span>
        <span>مكالمة A3MELY السريعة</span>
      </div>
      <span class="vc-timer" id="vc-timer">00:00</span>
    </header>

    <main class="vc-stage">
      <div class="vc-orb-wrap" id="vc-orb-wrap">
        <div class="vc-orb-ring" id="vc-orb-ring"></div>
        <img src="/assets/icon.png" alt="A3MELY" class="vc-avatar" />
      </div>

      <div class="vc-status-pill" id="vc-status">جاري الاتصال...</div>
      <div class="vc-actions-feed" id="vc-actions-feed" aria-live="polite"></div>
      <div class="vc-captions" id="vc-captions" aria-live="polite"></div>
    </main>

    <form class="vc-text-bar" id="vc-text-form">
      <input type="text" class="vc-text-input" id="vc-text-input" placeholder="اكتب أمر أو رابط لو حابب..." autocomplete="off" />
      <button type="submit" class="vc-text-send">إرسال</button>
    </form>

    <footer class="vc-dock">
      <button type="button" class="vc-dock-btn" id="vc-mic-btn" title="كتم / تشغيل المايك" aria-label="المايك">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/>
          <path d="M19 10v2a7 7 0 0 1-14 0v-2"/>
          <line x1="12" y1="19" x2="12" y2="23"/>
          <line x1="8" y1="23" x2="16" y2="23"/>
        </svg>
      </button>

      <button type="button" class="vc-dock-btn" id="vc-text-toggle" title="كتابة أمر نصي" aria-label="كتابة أمر">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
        </svg>
      </button>

      <button type="button" class="vc-dock-btn is-hangup" id="vc-hangup-btn" title="إنهاء المكالمة" aria-label="إنهاء المكالمة">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.42 19.42 0 0 1-3.33-2.67m-2.67-3.34a19.79 19.79 0 0 1-3.07-8.63A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91"/>
          <line x1="23" y1="1" x2="1" y2="23"/>
        </svg>
      </button>
    </footer>
  `;
}

export function formatCallSeconds(totalSec) {
  const s = Math.max(0, Math.floor(totalSec));
  const mm = String(Math.floor(s / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return `${mm}:${ss}`;
}

export function setCallStatus(overlay, text, isErr = false) {
  const el = overlay?.querySelector('#vc-status');
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-err', !!isErr);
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
    while (box.children.length > 10) box.firstElementChild?.remove();
  }
  box.scrollTop = box.scrollHeight;
}
