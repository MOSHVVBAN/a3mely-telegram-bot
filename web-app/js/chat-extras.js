// Universal Chat UX Enhancements: Select-to-Quote ("اسأل عن الجزء ده") & Floating Scroll-to-Bottom Button

let activeQuoteText = '';
let quoteBtnEl = null;

function ensureQuoteBar() {
  let bar = document.getElementById('chat-quote-bar');
  if (bar) return bar;
  const card = document.getElementById('composer-card');
  const input = document.getElementById('chat-input');
  if (!card || !input) return null;
  bar = document.createElement('div');
  bar.id = 'chat-quote-bar';
  bar.className = 'chat-quote-bar';
  bar.hidden = true;
  bar.innerHTML = `
    <span class="chat-quote-ico" aria-hidden="true">❝</span>
    <span class="chat-quote-text" id="chat-quote-text"></span>
    <button type="button" class="queue-item-btn is-rm" id="chat-quote-clear" title="إلغاء الاقتباس">×</button>
  `;
  card.insertBefore(bar, input);
  bar.querySelector('#chat-quote-clear')?.addEventListener('click', clearActiveQuote);
  return bar;
}

export function setActiveQuote(text) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim().slice(0, 420);
  if (!clean) {
    clearActiveQuote();
    return;
  }
  activeQuoteText = clean;
  const bar = ensureQuoteBar();
  const txt = document.getElementById('chat-quote-text');
  if (txt) txt.textContent = clean;
  if (bar) bar.hidden = false;
  const input = document.getElementById('chat-input');
  input?.focus();
}

export function clearActiveQuote() {
  activeQuoteText = '';
  const bar = document.getElementById('chat-quote-bar');
  if (bar) bar.hidden = true;
}

export function consumeActiveQuote() {
  const q = activeQuoteText;
  clearActiveQuote();
  return q;
}

function hideFloatingQuoteBtn() {
  if (quoteBtnEl) quoteBtnEl.hidden = true;
}

function initSelectToQuote() {
  const wrap = document.getElementById('chat-messages');
  if (!wrap || wrap.dataset.quoteBound === '1') return;
  wrap.dataset.quoteBound = '1';

  quoteBtnEl = document.createElement('button');
  quoteBtnEl.type = 'button';
  quoteBtnEl.className = 'select-quote-pop';
  quoteBtnEl.hidden = true;
  quoteBtnEl.textContent = 'اسأل عن الجزء ده ↩';
  document.body.appendChild(quoteBtnEl);

  let selectedCandidate = '';
  quoteBtnEl.addEventListener('mousedown', (e) => e.preventDefault());
  quoteBtnEl.addEventListener('click', () => {
    if (selectedCandidate) setActiveQuote(selectedCandidate);
    hideFloatingQuoteBtn();
    try { window.getSelection()?.removeAllRanges(); } catch (_) {}
  });

  const updateSelectionPop = () => {
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || !sel.rangeCount) {
      hideFloatingQuoteBtn();
      return;
    }
    const text = sel.toString().replace(/\s+/g, ' ').trim();
    if (text.length < 4 || text.length > 600) {
      hideFloatingQuoteBtn();
      return;
    }
    const range = sel.getRangeAt(0);
    const common = range.commonAncestorContainer;
    const el = common.nodeType === 1 ? common : common.parentElement;
    if (!el || !el.closest('#chat-messages .msg-row.model .msg-bubble')) {
      hideFloatingQuoteBtn();
      return;
    }
    const rect = range.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) {
      hideFloatingQuoteBtn();
      return;
    }
    selectedCandidate = text;
    quoteBtnEl.hidden = false;
    const popW = quoteBtnEl.offsetWidth || 138;
    const left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.left + rect.width / 2 - popW / 2));
    const top = Math.max(58, rect.top - 42);
    quoteBtnEl.style.left = `${Math.round(left)}px`;
    quoteBtnEl.style.top = `${Math.round(top)}px`;
  };

  let selTimer = null;
  document.addEventListener('mouseup', () => {
    clearTimeout(selTimer);
    selTimer = setTimeout(updateSelectionPop, 30);
  });
  document.addEventListener('selectionchange', () => {
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed) hideFloatingQuoteBtn();
  });
  wrap.addEventListener('scroll', hideFloatingQuoteBtn, { passive: true });
}

function initScrollToBottomButton() {
  const wrap = document.getElementById('chat-messages');
  const body = document.getElementById('chat-view-body');
  if (!wrap || !body || body.dataset.scrollBtnBound === '1') return;
  body.dataset.scrollBtnBound = '1';

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.id = 'scroll-bottom-btn';
  btn.className = 'scroll-bottom-btn';
  btn.title = 'الانتقال لآخر رسالة';
  btn.setAttribute('aria-label', 'الانتقال لآخر رسالة');
  btn.innerHTML = '<svg class="ico" viewBox="0 0 24 24"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/></svg>';
  btn.hidden = true;
  body.appendChild(btn);

  const syncVisibility = () => {
    if (body.classList.contains('is-empty')) {
      btn.hidden = true;
      return;
    }
    const distFromBottom = wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight;
    btn.hidden = distFromBottom < 160;
  };

  btn.addEventListener('click', () => {
    wrap.scrollTo({ top: wrap.scrollHeight, behavior: 'smooth' });
  });
  wrap.addEventListener('scroll', syncVisibility, { passive: true });
  new MutationObserver(syncVisibility).observe(wrap, { childList: true, subtree: true });
}

export function initChatExtras() {
  initSelectToQuote();
  initScrollToBottomButton();
}
