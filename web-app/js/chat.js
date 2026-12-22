// Slim Chat view controller (uses renderers.js as single source of truth for display)
import { fetchDashboard, sendChatMessage } from './api.js';
import { getUserName, QUICK_PROMPTS } from './config.js';
import { renderDashboardData } from './dashboard.js';
import { renderAttachments, renderFormattedText } from './renderers.js';
import { appendMessageToActiveThread, createNewThread, getActiveThread } from './threads.js';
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
      <p>اطلب أي حاجة بالمصري — بحث، مهام، مصاريف، ملفات، أو تفاعل مباشر مع مواقعك.</p>
    `;
    wrap.appendChild(hero);
    return;
  }

  body.classList.remove('is-empty');
  messages.forEach((m) =>
    appendBubble(m.role === 'user' ? 'user' : 'model', m.content, {
      images: m.images || [],
      files: m.files || [],
      polls: m.polls || [],
      cards: m.cards || [],
    })
  );
}

export function appendBubble(role, text, attachments = {}) {
  const body = document.getElementById('chat-view-body');
  const wrap = document.getElementById('chat-messages');
  if (!wrap) return null;

  body?.classList.remove('is-empty');
  wrap.querySelector('.hero-greeting')?.remove();

  const row = document.createElement('div');
  row.className = `msg-row ${role}`;

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  const textBox = document.createElement('div');
  textBox.className = 'msg-text';
  renderFormattedText(textBox, text || '');
  bubble.appendChild(textBox);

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
      navigator.clipboard?.writeText(textBox.innerText || '');
      showToast('تم نسخ الرد');
    };

    head.append(nameEl, copyBtn);
    modelWrap.append(head, bubble);
    row.append(av, modelWrap);
  } else {
    row.appendChild(bubble);
  }

  renderAttachments(bubble, text, attachments);
  wrap.appendChild(row);
  wrap.scrollTop = wrap.scrollHeight;
  return bubble;
}

function renderModelResponse(thinkingBubble, res) {
  thinkingBubble?.closest('.msg-row')?.remove();
  const payload = {
    images: res.images || [],
    files: res.files || [],
    polls: res.polls || [],
    cards: res.cards || [],
  };
  const replyText =
    res.reply ||
    (payload.files.length
      ? 'تم تجهيز الملف بنجاح.'
      : payload.images.length
        ? 'تم التقاط الصورة بنجاح.'
        : payload.polls.length
          ? 'جهزتلك الأسئلة — اختار إجابتك:'
          : 'تم.');
  appendBubble('model', replyText, payload);
  appendMessageToActiveThread('model', replyText, payload);
  fetchDashboard().then(renderDashboardData).catch(() => {});
}

function getActiveThreadHistory(limit = 12) {
  const cur = getActiveThread();
  if (!cur || !Array.isArray(cur.messages)) return [];
  return cur.messages
    .slice(-limit)
    .filter((m) => m && typeof m.content === 'string' && m.content.trim())
    .map((m) => ({ role: m.role === 'user' ? 'user' : 'model', content: m.content.slice(0, 3500) }));
}

export async function triggerSend(overrideText = null) {
  if (sending) return;
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('send-btn');
  const rawText = (overrideText !== null ? overrideText : input?.value || '').trim();
  if (!rawText && !pendingImageBase64) return;

  sending = true;
  if (sendBtn) sendBtn.disabled = true;
  if (input && overrideText === null) input.value = '';

  const historyPayload = getActiveThreadHistory(12);
  const userDisplay = rawText || 'صورة مرفقة';
  appendBubble('user', userDisplay);
  appendMessageToActiveThread('user', userDisplay);
  const thinkingBubble = appendBubble('model', 'جاري التفكير والتنفيذ...');

  const imgB64 = pendingImageBase64;
  const imgMime = pendingImageMime;
  clearAttachment();

  try {
    const res = await sendChatMessage({
      message: rawText,
      imageBase64: imgB64,
      imageMime: imgMime,
      history: historyPayload,
    });
    renderModelResponse(thinkingBubble, res);
  } catch (err) {
    if (thinkingBubble) {
      thinkingBubble.textContent = `تعذّر الاتصال بالسيرفر (${err.message}).`;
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

  const historyPayload = getActiveThreadHistory(12);
  const userBubble = appendBubble('user', 'رسالة صوتية...');
  const thinkingBubble = appendBubble('model', 'جاري سماع رسالتك وتنفيذها...');

  try {
    const res = await sendChatMessage({ message: '', audioBase64, audioMime, history: historyPayload });
    const spoken = (res.transcript || '').trim() || 'رسالة صوتية';
    if (userBubble) renderFormattedText(userBubble.querySelector('.msg-text') || userBubble, spoken);
    appendMessageToActiveThread('user', spoken);
    renderModelResponse(thinkingBubble, res);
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
