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
      files: m.files || [],
      cards: m.cards || [],
    })
  );
}

const LTR_RUN_RE =
  /(https?:\/\/[^\s]+|\b\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\s*[-–]\s*\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\b|\b\d{1,4}[\/.-]\d{1,2}(?:[\/.-]\d{1,4})?\b|[A-Za-z][A-Za-z0-9_./:@#+\- ]*[A-Za-z0-9)_\/])/g;

function appendBidiInline(targetEl, rawSegment) {
  let lastIdx = 0;
  LTR_RUN_RE.lastIndex = 0;
  let match;
  while ((match = LTR_RUN_RE.exec(rawSegment)) !== null) {
    if (match.index > lastIdx) {
      targetEl.appendChild(document.createTextNode(rawSegment.slice(lastIdx, match.index)));
    }
    const span = document.createElement('span');
    span.className = 'ltr-span';
    span.setAttribute('dir', 'ltr');
    span.textContent = match[0];
    targetEl.appendChild(span);
    lastIdx = match.index + match[0].length;
  }
  if (lastIdx < rawSegment.length) {
    targetEl.appendChild(document.createTextNode(rawSegment.slice(lastIdx)));
  }
}

function renderFormattedText(container, text) {
  container.innerHTML = '';
  const lines = String(text || '').split('\n');
  lines.forEach((line) => {
    const lineEl = document.createElement('div');
    lineEl.className = 'msg-line';
    const hasArabic = /[\u0600-\u06FF]/.test(line);
    const hasLatin = /[A-Za-z]/.test(line);
    lineEl.setAttribute('dir', hasArabic ? 'rtl' : hasLatin ? 'ltr' : 'auto');
    if (!line.trim()) {
      lineEl.classList.add('is-blank');
      container.appendChild(lineEl);
      return;
    }
    const parts = line.split(/(\*\*[^*]+\*\*)/g);
    parts.forEach((p) => {
      if (p.startsWith('**') && p.endsWith('**') && p.length > 4) {
        const strong = document.createElement('strong');
        appendBidiInline(strong, p.slice(2, -2));
        lineEl.appendChild(strong);
      } else if (p) {
        appendBidiInline(lineEl, p);
      }
    });
    container.appendChild(lineEl);
  });
}

function openFilePreview(dataUrl, mime) {
  try {
    const b64 = dataUrl.split(',')[1] || '';
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    const blob = new Blob([bytes], { type: mime || 'application/pdf' });
    const url = URL.createObjectURL(blob);
    window.open(url, '_blank', 'noopener,noreferrer');
  } catch (_) {}
}

export function appendBubble(role, text, { images = [], files = [], cards = [] } = {}) {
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

  if (files.length) {
    const filesWrap = document.createElement('div');
    filesWrap.className = 'msg-files';
    files.forEach((f) => {
      const card = document.createElement('div');
      card.className = 'file-card';
      const isPdf = (f.filename || '').toLowerCase().endsWith('.pdf');
      card.innerHTML = `
        <div class="file-card-info">
          <span class="file-badge">${isPdf ? 'PDF' : 'FILE'}</span>
          <div class="file-meta">
            <span class="file-name" dir="ltr"></span>
            <span class="file-size">${f.size_kb ? `${f.size_kb} KB` : ''}</span>
          </div>
        </div>
        <div class="file-card-actions">
          <button type="button" class="file-card-btn preview-btn">معاينة</button>
          <a class="file-card-btn primary" download>تحميل</a>
        </div>
      `;
      card.querySelector('.file-name').textContent = f.filename || 'document.pdf';
      const dl = card.querySelector('a.file-card-btn');
      dl.href = f.data_url;
      dl.download = f.filename || 'document.pdf';
      card.querySelector('.preview-btn').onclick = () => openFilePreview(f.data_url, f.mime);
      filesWrap.appendChild(card);
    });
    bubble.appendChild(filesWrap);
  }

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
    const imgs = res.images || [];
    const files = res.files || [];
    const cards = res.cards || [];
    const replyText =
      res.reply ||
      (files.length ? 'تم تجهيز الملف بنجاح.' : imgs.length ? 'تم التقاط الصورة بنجاح.' : 'تم.');
    appendBubble('model', replyText, { images: imgs, files, cards });
    appendMessageToActiveThread('model', replyText, { images: imgs, files, cards });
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
    if (userBubble) renderFormattedText(userBubble.querySelector('.msg-text') || userBubble, spoken);
    appendMessageToActiveThread('user', spoken);

    thinkingBubble?.closest('.msg-row')?.remove();
    const imgs = res.images || [];
    const files = res.files || [];
    const cards = res.cards || [];
    const replyText =
      res.reply ||
      (files.length ? 'تم تجهيز الملف بنجاح.' : imgs.length ? 'تم التقاط الصورة بنجاح.' : 'تم.');
    appendBubble('model', replyText, { images: imgs, files, cards });
    appendMessageToActiveThread('model', replyText, { images: imgs, files, cards });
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
