// Chat view controller: Gemini/Claude centered hero -> smooth active stream
import { fetchDashboard, sendChatMessage } from './api.js';
import { getUserName, QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { showToast } from './ui.js';

let pendingImageBase64 = null;
let pendingImageMime = null;
let sending = false;
let activeMode = 'chat';

export function renderWelcomeAndHistory(messages = []) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  const sugWrap = document.getElementById('hero-suggestions');
  if (!wrap || !body) return;
  wrap.innerHTML = '';

  if (sugWrap) {
    sugWrap.innerHTML = '';
    QUICK_PROMPTS.forEach((raw) => {
      const clean = raw.replace(/^[^\u0600-\u06FFa-zA-Z0-9]+/, '').trim();
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'suggest-pill';
      btn.textContent = clean;
      btn.onclick = () => triggerSend(clean);
      sugWrap.appendChild(btn);
    });
  }

  if (!messages.length) {
    body.classList.add('is-empty');
    const name = getUserName();
    const hero = document.createElement('div');
    hero.className = 'hero-greeting';
    hero.innerHTML = `
      <img src="/assets/icon.png" alt="A3MELY" class="hero-logo-badge" />
      <h2>لنبدأ يا ${name}</h2>
      <p>اطلب أي حاجة بالمصري — بحث، مهام، مصاريف، أو تفاعل مباشر مع مواقعك.</p>
    `;
    wrap.appendChild(hero);
    return;
  }

  body.classList.remove('is-empty');
  messages.forEach((m) => appendBubble(m.role === 'user' ? 'user' : 'model', m.content));
}

export function appendBubble(role, text, { images = [], cards = [] } = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  body?.classList.remove('is-empty');
  wrap.querySelector('.hero-greeting')?.remove();

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;

  if (role === 'model') {
    const av = document.createElement('img');
    av.className = 'model-avatar';
    av.src = '/assets/icon.png';
    av.alt = 'A3MELY';
    row.appendChild(av);
  }

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  bubble.textContent = text || '';

  images.forEach((img) => {
    const im = document.createElement('img');
    im.className = 'msg-shot';
    im.src = img.data_url;
    im.alt = img.caption || 'Screenshot';
    bubble.appendChild(im);
  });

  cards.forEach((c) => {
    if (c.text && !text.includes(c.text.slice(0, 30))) {
      const p = document.createElement('div');
      p.style.marginTop = '8px';
      p.textContent = c.text;
      bubble.appendChild(p);
    }
    if (c.buttons?.length) {
      const linksWrap = document.createElement('div');
      linksWrap.className = 'msg-action-links';
      c.buttons.forEach((b) => {
        const a = document.createElement('a');
        a.className = 'action-link-btn';
        a.href = b.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.textContent = b.text || 'فتح الرابط';
        linksWrap.appendChild(a);
      });
      bubble.appendChild(linksWrap);
    }
  });

  row.appendChild(bubble);
  wrap.appendChild(row);
  wrap.scrollTop = wrap.scrollHeight;
  return bubble;
}

export async function triggerSend(overrideText = null) {
  if (sending) return;
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  if (!rawText && !pendingImageBase64) return;

  const text = activeMode === 'agent' && rawText && !rawText.includes('متصفح')
    ? `${rawText}`
    : rawText;

  sending = true;
  if (sendBtn) sendBtn.disabled = true;
  if (input && overrideText === null) input.value = '';

  appendBubble('user', rawText || 'صورة مرفقة');
  const thinkingBubble = appendBubble('model', 'جاري التفكير والتنفيذ...');

  const imgB64 = pendingImageBase64;
  const imgMime = pendingImageMime;
  clearAttachment();

  try {
    const res = await sendChatMessage({ message: text, imageBase64: imgB64, imageMime: imgMime });
    thinkingBubble?.parentElement?.remove();
    appendBubble('model', res.reply || (res.images?.length ? 'تم التقاط الصورة بنجاح.' : 'تم.'), {
      images: res.images || [],
      cards: res.cards || [],
    });
    fetchDashboard().then(renderDashboardData).catch(() => {});
  } catch (err) {
    if (thinkingBubble) {
      thinkingBubble.textContent = `تعذّر الاتصال بالسيرفر (${err.message}). تأكد إن السيرفر يعمل من الإعدادات.`;
    }
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
    input?.focus();
  }
}

export function bindChatComposer() {
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const fileInput = document.getElementById('image-file-input');
  const attachBtn = document.getElementById('attach-btn');
  const clearBtn = document.getElementById('clear-attach-btn');

  document.querySelectorAll('[data-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeMode = btn.dataset.mode || 'chat';
      document.querySelectorAll('[data-mode]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  document.getElementById('new-chat-btn')?.addEventListener('click', () => {
    renderWelcomeAndHistory([]);
    input?.focus();
  });

  sendBtn?.addEventListener('click', () => triggerSend());
  input?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      triggerSend();
    }
  });

  attachBtn?.addEventListener('click', () => fileInput?.click());
  clearBtn?.addEventListener('click', clearAttachment);

  fileInput?.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      showToast('حجم الصورة أكبر من 5 ميجا');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      pendingImageBase64 = String(reader.result || '');
      pendingImageMime = file.type || 'image/jpeg';
      const nameEl = document.getElementById('attach-name');
      if (nameEl) nameEl.textContent = file.name;
      document.getElementById('attach-preview')?.classList.add('show');
    };
    reader.readAsDataURL(file);
  });
}

function clearAttachment() {
  pendingImageBase64 = null;
  pendingImageMime = null;
  const fileInput = document.getElementById('image-file-input');
  if (fileInput) fileInput.value = '';
  document.getElementById('attach-preview')?.classList.remove('show');
}
