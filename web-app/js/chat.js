// Chat view controller: Gemini/Claude centered hero -> smooth active stream
import { fetchDashboard, sendChatMessage } from './api.js';
import { getUserName, QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { appendMessageToActiveThread, createNewThread } from './threads.js';
import { showToast, switchView } from './ui.js';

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
      <h2>${name ? `لنبدأ يا ${name}` : 'أهلاً بك في A3MELY'}</h2>
      <p>اطلب أي حاجة بالمصري — بحث، مهام، مصاريف، أو تفاعل مباشر مع مواقعك.</p>
    `;
    wrap.appendChild(hero);
    return;
  }

  body.classList.remove('is-empty');
  messages.forEach((m) =>
    appendBubble(m.role === 'user' ? 'user' : 'model', m.content, {
      images: m.images || [],
      cards: m.cards || [],
    })
  );
}

export function appendBubble(role, text, { images = [], cards = [] } = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  body?.classList.remove('is-empty');
  wrap.querySelector('.hero-greeting')?.remove();

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  bubble.textContent = text || '';

  if (role === 'model') {
    const av = document.createElement('img');
    av.className = 'model-avatar';
    av.src = '/assets/icon.png';
    av.alt = 'A3MELY';

    const modelWrap = document.createElement('div');
    modelWrap.className = 'msg-model-wrap';

    const head = document.createElement('div');
    head.className = 'msg-model-head';
    const nameEl = document.createElement('span');
    nameEl.className = 'msg-model-name';
    nameEl.textContent = 'A3MELY | اعملي';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'copy-reply-btn';
    copyBtn.textContent = 'نسخ';
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(bubble.textContent || '');
      showToast('تم نسخ الرد');
    };

    head.append(nameEl, copyBtn);
    modelWrap.append(head, bubble);
    row.append(av, modelWrap);
  } else {
    row.appendChild(bubble);
  }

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

  const userDisplay = rawText || 'صورة مرفقة';
  appendBubble('user', userDisplay);
  appendMessageToActiveThread('user', userDisplay);
  const thinkingBubble = appendBubble('model', 'جاري التفكير والتنفيذ...');

  const imgB64 = pendingImageBase64;
  const imgMime = pendingImageMime;
  clearAttachment();

  try {
    const res = await sendChatMessage({ message: text, imageBase64: imgB64, imageMime: imgMime });
    thinkingBubble?.closest('.msg-row')?.remove();
    const replyText = res.reply || (res.images?.length ? 'تم التقاط الصورة بنجاح.' : 'تم.');
    const imgs = res.images || [];
    const cards = res.cards || [];
    appendBubble('model', replyText, { images: imgs, cards });
    appendMessageToActiveThread('model', replyText, { images: imgs, cards });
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

export async function sendVoiceNote(audioBase64, audioMime = 'audio/webm') {
  if (sending || !audioBase64) return;
  const sendBtn = document.getElementById('send-btn');
  sending = true;
  if (sendBtn) sendBtn.disabled = true;

  const userBubble = appendBubble('user', 'رسالة صوتية...');
  const thinkingBubble = appendBubble('model', 'جاري سماع رسالتك وتنفيذها...');

  try {
    const res = await sendChatMessage({ message: '', audioBase64, audioMime });
    const spoken = (res.transcript || '').trim() || 'رسالة صوتية';
    if (userBubble) userBubble.textContent = spoken;
    appendMessageToActiveThread('user', spoken);

    thinkingBubble?.closest('.msg-row')?.remove();
    const replyText = res.reply || (res.images?.length ? 'تم التقاط الصورة بنجاح.' : 'تم.');
    const imgs = res.images || [];
    const cards = res.cards || [];
    appendBubble('model', replyText, { images: imgs, cards });
    appendMessageToActiveThread('model', replyText, { images: imgs, cards });
    fetchDashboard().then(renderDashboardData).catch(() => {});
  } catch (err) {
    if (thinkingBubble) {
      thinkingBubble.textContent = `تعذّر إرسال الصوت للسيرفر (${err.message}).`;
    }
  } finally {
    sending = false;
    if (sendBtn) sendBtn.disabled = false;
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
    createNewThread();
    switchView('chat');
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
