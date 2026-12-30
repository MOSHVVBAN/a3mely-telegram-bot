// Shared SVG icons, HTML escaping, and DOM template builder for the A3MELY Live Study Room.

export const ICONS = {
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>',
  micOff: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="1" y1="1" x2="23" y2="23"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6"/><path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2a7 7 0 0 1-.11 1.23"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>',
  screen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/><polyline points="9 10 12 7 15 10"/><line x1="12" y1="7" x2="12" y2="13"/></svg>',
  cam: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg>',
  image: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  board: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><line x1="7" y1="20" x2="17" y2="20"/><line x1="12" y1="16" x2="12" y2="20"/><line x1="7" y1="9" x2="13" y2="9"/><line x1="7" y1="12" x2="17" y2="12"/></svg>',
  hangup: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 9c-1.6 0-3.15.25-4.6.72v3.1c0 .39-.23.74-.56.9-.98.49-1.87 1.12-2.66 1.85-.18.18-.43.28-.7.28-.28 0-.53-.11-.71-.29L.29 13.08a.956.956 0 0 1-.29-.7c0-.28.11-.53.29-.71C3.34 8.78 7.46 7 12 7s8.66 1.78 11.71 4.67c.18.18.29.43.29.71 0 .28-.11.53-.29.71l-2.48 2.48c-.18.18-.43.29-.71.29-.27 0-.52-.11-.7-.28a11.27 11.27 0 0 0-2.67-1.85.996.996 0 0 1-.56-.9v-3.1C15.15 9.25 13.6 9 12 9z"/></svg>',
};

export function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

export function buildStudyRoomHtml(rawUserName) {
  const userName = (rawUserName || 'أنت').trim();
  const userInit = (userName[0] || 'أ').toUpperCase();
  const safeUserName = escapeHtml(userName);
  const safeUserInit = escapeHtml(userInit);

  return `
    <div class="sr-body" id="sr-body">
      <div class="sr-stage" id="sr-stage">
        <div class="sr-error-bar" id="sr-error-bar">
          <span id="sr-error-text">تعذر الاتصال حالياً</span>
          <button type="button" id="sr-retry-btn">إعادة المحاولة</button>
        </div>

        <div class="sr-present-area" id="sr-present-area">
          <div class="sr-present-bar">
            <span class="sr-present-badge" id="sr-board-label">عرض الشاشة</span>
            <div class="sr-present-actions">
              <button type="button" class="sr-present-expand" id="sr-present-expand" title="تكبير العرض">تكبير العرض ⤢</button>
              <button type="button" class="sr-present-close" id="sr-present-close" title="إغلاق العرض">إغلاق ×</button>
            </div>
          </div>
          <div id="sr-board-media" class="sr-board-media"></div>
        </div>

        <div class="sr-tiles">
          <div class="sr-tile tutor" id="sr-tutor-tile">
            <div class="sr-status-pill" id="sr-status-pill">
              <span class="dot"></span>
              <span id="sr-state-label">جاري الانضمام...</span>
            </div>
            <div class="sr-avatar-ring">
              <div class="sr-avatar sr-avatar-brand" id="sr-tutor-avatar">
                <img src="/assets/icon.png" alt="A3MELY" />
              </div>
            </div>
            <div class="sr-tile-role">اعملي · مُدرس خاص</div>
            <div class="sr-tile-footer">
              <span>A3MELY</span>
              <span class="sr-eq" aria-hidden="true"><span></span><span></span><span></span></span>
            </div>
          </div>

          <div class="sr-tile student is-muted" id="sr-student-tile">
            <div class="sr-self-mute-badge" aria-label="المايك مكتوم">
              ${ICONS.micOff}
              <span>مكتوم</span>
            </div>
            <div class="sr-avatar-ring">
              <div class="sr-avatar" id="sr-student-avatar">${safeUserInit}</div>
            </div>
            <div class="sr-tile-role">أنت</div>
            <div class="sr-tile-footer">
              <span>${safeUserName}</span>
              <span class="sr-eq" aria-hidden="true"><span></span><span></span><span></span></span>
            </div>
          </div>
        </div>

        <div class="sr-quick-bar" id="sr-quick-bar">
          <button type="button" class="sr-quick-chip" id="sr-quick-pdf" data-feature="study_pdf_upload">رفع PDF المحاضرة</button>
          <button type="button" class="sr-quick-chip" id="sr-quick-screen" data-feature="study_screen_share">مشاركة الشاشة</button>
        </div>
      </div>

      <aside class="sr-side-panel" id="sr-side-panel">
        <div class="sr-side-head">
          <span id="sr-side-title">الملاحظات والرسائل</span>
          <button type="button" class="sr-side-close" id="sr-side-close" aria-label="إغلاق">×</button>
        </div>
        <div class="sr-side-tabs">
          <button type="button" class="sr-side-tab active" data-tab="whiteboard">الملاحظات والأكواد</button>
          <button type="button" class="sr-side-tab" data-tab="chat">الشات والتفريغ</button>
        </div>
        <div class="sr-tab-pane active" data-pane="whiteboard">
          <div class="sr-wb-toolbar">
            <span>تتحدث تلقائياً أثناء الشرح</span>
            <button type="button" class="sr-wb-clear" id="sr-wb-clear">مسح الكل</button>
          </div>
          <div class="sr-wb-empty" id="sr-wb-empty">أي معادلة أو قاعدة مهمة أو مثال كود اعملي بيشرحه هيتكتب هنا منظم تلقائياً قدامك.</div>
          <div class="sr-wb-list" id="sr-wb-list"></div>
        </div>
        <div class="sr-tab-pane" data-pane="chat">
          <div class="sr-captions" id="sr-captions"></div>
          <div class="sr-quick-text-row">
            <input type="text" id="sr-text-input" placeholder="اكتب سؤال جوه المكالمة..." />
            <button type="button" id="sr-text-send">إرسال</button>
          </div>
        </div>
      </aside>
    </div>

    <footer class="sr-dock" id="sr-controls">
      <div class="sr-dock-meta">
        <span class="sr-timer" id="sr-timer">00:00</span>
        <span class="sr-sep">|</span>
        <span class="sr-title" id="sr-title">جلسة مذاكرة</span>
      </div>

      <div class="sr-dock-center">
        <button type="button" class="sr-icon-btn muted" id="sr-mic-btn" title="تشغيل المايك">${ICONS.micOff}</button>
        <button type="button" class="sr-icon-btn" id="sr-cam-btn" data-feature="study_camera" title="كاميرا لايف للكشكول">${ICONS.cam}</button>
        <button type="button" class="sr-icon-btn" id="sr-screen-btn" data-feature="study_screen_share" title="مشاركة الشاشة">${ICONS.screen}</button>
        <button type="button" class="sr-icon-btn" id="sr-upload-btn" data-feature="study_pdf_upload" title="رفع PDF أو صورة محاضرة">${ICONS.image}</button>
        <button type="button" class="sr-icon-btn" id="sr-wb-btn" data-feature="study_whiteboard" title="الملاحظات والأكواد">${ICONS.board}<span class="sr-unread-dot"></span></button>
        <button type="button" class="sr-icon-btn" id="sr-chat-btn" title="الشات والتفريغ">${ICONS.chat}</button>
        <button type="button" class="sr-hangup-btn" id="sr-end-btn" title="إنهاء المكالمة وعرض الملخص">
          ${ICONS.hangup}
          <span>إنهاء</span>
        </button>
        <input type="file" id="sr-file-input" accept="image/*,application/pdf,.pdf" hidden />
        <input type="file" id="sr-file-img" accept="image/*" hidden />
        <input type="file" id="sr-file-cam" accept="image/*" capture="environment" hidden />
        <input type="file" id="sr-file-pdf" accept="application/pdf,.pdf" hidden />
        <div class="sr-attach-menu" id="sr-attach-menu" hidden>
          <button type="button" data-pick="cam">تصوير بكاميرا</button>
          <button type="button" data-pick="img">معرض الصور</button>
          <button type="button" data-pick="pdf">ملف PDF</button>
        </div>
      </div>

      <div class="sr-dock-right" id="sr-mode-slot"></div>
    </footer>
  `;
}

export function setRoomStatus(label, kind = 'idle') {
  const txt = document.getElementById('sr-state-label');
  const pill = document.getElementById('sr-status-pill');
  const errBar = document.getElementById('sr-error-bar');
  const errText = document.getElementById('sr-error-text');
  if (txt) txt.textContent = label;
  if (pill) {
    pill.classList.remove('live', 'err', 'connecting');
    if (kind === 'live' || kind === 'speaking') pill.classList.add('live');
    if (kind === 'connecting') pill.classList.add('connecting');
    if (kind === 'err') pill.classList.add('err');
  }
  if (errBar) {
    errBar.classList.toggle('show', kind === 'err');
    if (kind === 'err' && errText) errText.textContent = label;
  }
  document.getElementById('sr-tutor-tile')?.classList.toggle('speaking', kind === 'speaking');
}

function formatLiveChatHtml(raw) {
  const tokens = [];
  const stash = (h) => {
    tokens.push(h);
    return `@@SRLT${tokens.length - 1}@@`;
  };
  let src = String(raw || '').replace(/\r\n/g, '\n');
  src = src.replace(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
    const lbl = escapeHtml((lang || 'code').trim() || 'code').toUpperCase();
    const body = escapeHtml(String(code || '').replace(/\n$/, ''));
    return `\n${stash(`<div class="sr-chat-code-wrap" dir="ltr"><div class="sr-chat-code-lang">${lbl}</div><pre class="sr-chat-code"><code>${body}</code></pre></div>`)}\n`;
  });
  src = src.replace(/`([^`\n]+)`/g, (_, code) =>
    stash(`<code class="sr-chat-inline-code" dir="ltr">${escapeHtml(code)}</code>`)
  );
  const renderMath = (tex, display) => {
    if (window.katex?.renderToString) {
      try {
        const out = window.katex.renderToString(tex.trim(), { displayMode: display, throwOnError: false });
        return display ? `<div dir="ltr" style="margin:6px 0;text-align:center;overflow-x:auto">${out}</div>` : `<span dir="ltr" style="display:inline-block">${out}</span>`;
      } catch (_) {}
    }
    return `<code class="sr-chat-inline-code" dir="ltr">${escapeHtml(tex.trim())}</code>`;
  };
  src = src
    .replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => stash(renderMath(m, true)))
    .replace(/\$(?!\s)([^$\n]+?)(?<!\s)\$/g, (_, m) => stash(renderMath(m, false)));

  const safe = escapeHtml(src);
  const splitLongParagraph = (textLine) => {
    if (textLine.length < 150 || /@@SRLT\d+@@/.test(textLine)) return [textLine];
    const sents = textLine.match(/[^.؟!?]+[.؟!?]+(?:\s+|$)|[^.؟!?]+$/g);
    if (!sents || sents.length <= 2) return [textLine];
    const chunks = [];
    for (let i = 0; i < sents.length; i += 2) {
      chunks.push(sents.slice(i, i + 2).join('').trim());
    }
    return chunks.filter(Boolean);
  };
  const html = safe
    .split('\n')
    .flatMap((line) => {
      const t = line.trim();
      if (!t) return [];
      if (/^@@SRLT\d+@@$/.test(t)) return [t];
      if (/^[-•*]\s+/.test(t)) {
        const styled = t.replace(/^[-•*]\s+/, '')
          .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
          .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
        return [`<div class="sr-chat-li">${styled}</div>`];
      }
      return splitLongParagraph(t).map((para) => {
        const styled = para
          .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
          .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
        return `<div class="sr-chat-p">${styled}</div>`;
      });
    })
    .filter(Boolean)
    .join('');
  return html.replace(/@@SRLT(\d+)@@/g, (_, i) => tokens[Number(i)] || '');
}

export function appendRoomCaption(role, text, appendToLast = false) {
  const box = document.getElementById('sr-captions');
  if (!box || !text) return;
  const senderLabel = role === 'user' ? 'أنت' : 'اعملي';
  const now = Date.now();
  const last = box.lastElementChild;
  const canMerge =
    appendToLast &&
    last?.dataset.role === role &&
    now - Number(last.dataset.ts || 0) < 3500;
  if (canMerge) {
    const prev = last.dataset.raw || '';
    const needsSpace = prev && !/[\s\n]$/.test(prev) && !/^[\s\n.,،؟?!:;)]/.test(text);
    const full = prev + (needsSpace ? ' ' : '') + text;
    last.dataset.raw = full;
    last.dataset.ts = String(now);
    const bodyEl = last.querySelector('.sr-cap-body');
    if (bodyEl) bodyEl.innerHTML = formatLiveChatHtml(full);
  } else {
    const clean = text.trimStart();
    const line = document.createElement('div');
    line.className = `sr-cap-line ${role}`;
    line.dataset.role = role;
    line.dataset.raw = clean;
    line.dataset.ts = String(now);
    line.innerHTML = `<div class="sr-cap-sender">${senderLabel}</div><div class="sr-cap-body">${formatLiveChatHtml(clean)}</div>`;
    box.appendChild(line);
  }
  box.scrollTop = box.scrollHeight;
}

export function markRoomPresenting(active) {
  const stage = document.getElementById('sr-stage');
  document.getElementById('sr-present-area')?.classList.toggle('has-media', Boolean(active));
  stage?.classList.toggle('presenting', Boolean(active));
  if (!active) {
    stage?.classList.remove('is-expanded');
    const expBtn = document.getElementById('sr-present-expand');
    if (expBtn) expBtn.textContent = 'تكبير العرض ⤢';
  }
}

export function switchRoomSideTab(overlayEl, tabName) {
  if (!overlayEl) return;
  overlayEl.querySelectorAll('.sr-side-tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === tabName));
  overlayEl.querySelectorAll('.sr-tab-pane').forEach((p) => p.classList.toggle('active', p.dataset.pane === tabName));
  if (tabName === 'whiteboard') overlayEl.querySelector('#sr-wb-btn')?.classList.remove('has-unread');
}

export function syncRoomPresentationButtons(overlayEl, mode) {
  overlayEl?.querySelector('#sr-screen-btn')?.classList.toggle('active', mode === 'screen');
  overlayEl?.querySelector('#sr-cam-btn')?.classList.toggle('active', mode === 'camera');
  overlayEl?.querySelector('#sr-wb-btn')?.classList.toggle('active', mode === 'notebook');
  overlayEl?.querySelector('#sr-upload-btn')?.classList.toggle('active', mode === 'pdf' || mode === 'image');
}

export function formatTimerSeconds(sec) {
  return `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
}

export function buildStudyWsUrl(apiBase, token, mode, topic) {
  const base = String(apiBase || window.location.origin).replace(/\/+$/, '').replace(/^http/i, 'ws');
  const params = new URLSearchParams({
    token: token || '',
    mode: mode || 'explain',
    topic: (topic || '').slice(0, 140),
  });
  return `${base}/api/web/study/live?${params.toString()}`;
}
