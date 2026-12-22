// Chat view controller: messages, live status indicator, images & action cards
import { fetchDashboard, sendChatMessage } from './api.js';
import { QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { showToast } from './ui.js';

let pendingImageBase64 = null;
let pendingImageMime = null;
let sending = false;

export function renderWelcomeAndHistory(messages = []) {
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return;
  wrap.innerHTML = '';

  if (!messages.length) {
    const card = document.createElement('div');
    card.className = 'welcome-card';
    card.innerHTML = `
      <img src="/assets/logo.png" alt="A3MELY" />
      <h2>أهلاً بك في A3MELY | اعملي</h2>
      <p>مساعدك التنفيذي الذكي — اتكلم بالمصري، ابعت صور، أو خلّيه يتعامل على مواقعك أوتوماتيك.</p>
      <div class="quick-chips" id="quick-chips"></div>
    `;
    wrap.appendChild(card);
    const chipsEl = card.querySelector('#quick-chips');
    QUICK_PROMPTS.forEach((promptText) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'chip-btn';
      btn.textContent = promptText;
      btn.onclick = () => triggerSend(promptText.replace(/^[^\u0600-\u06FFa-zA-Z0-9]+/, '').trim());
      chipsEl.appendChild(btn);
    });
    return;
  }

  messages.forEach((m) => appendBubble(m.role === 'user' ? 'user' : 'model', m.content));
}

export function appendBubble(role, text, { images = [], cards = [] } = {}) {
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;
  wrap.querySelector('.welcome-card')?.remove();

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;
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
  const text = (overrideText !== null ? overrideText : input?.value || '').trim();
  if (!text && !pendingImageBase64) return;

  sending = true;
  if (sendBtn) sendBtn.disabled = true;
  if (input && overrideText === null) input.value = '';

  appendBubble('user', text || '📷 صورة مرفقة');
  const thinkingBubble = appendBubble('model', '⚡ شغّال على طلبك دلوقتي...');

  const imgB64 = pendingImageBase64;
  const imgMime = pendingImageMime;
  clearAttachment();

  try {
    const res = await sendChatMessage({ message: text, imageBase64: imgB64, imageMime: imgMime });
    thinkingBubble?.parentElement?.remove();
    appendBubble('model', res.reply || (res.images?.length ? '📸 تم التقاط الصورة بنجاح ✅' : 'تم ✅'), {
      images: res.images || [],
      cards: res.cards || [],
    });
    fetchDashboard().then(renderDashboardData).catch(() => {});
  } catch (err) {
    if (thinkingBubble) {
      thinkingBubble.textContent = `⚠️ تعذّر الاتصال بالسيرفر (${err.message}). تأكد إن السبيس شغّال أو راجع الرابط في الإعدادات.`;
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
      const prev = document.getElementById('attach-preview');
      const nameEl = document.getElementById('attach-name');
      if (nameEl) nameEl.textContent = file.name;
      prev?.classList.add('show');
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
