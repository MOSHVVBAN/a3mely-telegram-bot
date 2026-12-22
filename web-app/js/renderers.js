// Single-source-of-truth renderers for BiDi Arabic/English text, files, media, polls & link cards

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

export function renderFormattedText(container, text) {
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

export function renderAttachments(bubble, text, { images = [], files = [], polls = [], cards = [] } = {}) {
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
      const fname = f.filename || 'document.pdf';
      const ext = (fname.split('.').pop() || 'FILE').toUpperCase().slice(0, 5);

      if (f.kind === 'audio' && f.data_url) {
        const au = document.createElement('audio');
        au.controls = true;
        au.src = f.data_url;
        au.style.width = '100%';
        card.appendChild(au);
      } else if (f.kind === 'video' && f.data_url) {
        const vd = document.createElement('video');
        vd.controls = true;
        vd.src = f.data_url;
        vd.style.width = '100%';
        vd.style.borderRadius = '8px';
        card.appendChild(vd);
      }

      const infoRow = document.createElement('div');
      infoRow.className = 'file-card-row';
      infoRow.innerHTML = `
        <div class="file-card-info">
          <span class="file-badge">${ext}</span>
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
      infoRow.querySelector('.file-name').textContent = fname;
      const dl = infoRow.querySelector('a.file-card-btn');
      dl.href = f.data_url;
      dl.download = fname;
      infoRow.querySelector('.preview-btn').onclick = () => openFilePreview(f.data_url, f.mime);
      card.appendChild(infoRow);
      filesWrap.appendChild(card);
    });
    bubble.appendChild(filesWrap);
  }

  if (polls.length) {
    const pollsWrap = document.createElement('div');
    pollsWrap.className = 'msg-polls';
    polls.forEach((p) => {
      const box = document.createElement('div');
      box.className = 'poll-card';
      const q = document.createElement('div');
      q.className = 'poll-question';
      renderFormattedText(q, p.question);
      box.appendChild(q);

      const expEl = document.createElement('div');
      expEl.className = 'poll-explanation';
      expEl.style.display = 'none';

      const optsWrap = document.createElement('div');
      optsWrap.className = 'poll-options';
      (p.options || []).forEach((optText, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'poll-opt-btn';
        btn.textContent = optText;
        btn.onclick = () => {
          optsWrap.querySelectorAll('.poll-opt-btn').forEach((b, i) => {
            b.disabled = true;
            if (p.correct_option_id === i) b.classList.add('is-correct');
            else if (i === idx && p.correct_option_id !== null && p.correct_option_id !== undefined) {
              b.classList.add('is-wrong');
            }
          });
          if (p.explanation) {
            expEl.textContent = p.explanation;
            expEl.style.display = 'block';
          }
        };
        optsWrap.appendChild(btn);
      });
      box.append(optsWrap, expEl);
      pollsWrap.appendChild(box);
    });
    bubble.appendChild(pollsWrap);
  }

  cards.forEach((c) => {
    if (c.text && !String(text || '').includes(c.text.slice(0, 30))) {
      const p = document.createElement('div');
      p.style.marginTop = '8px';
      renderFormattedText(p, c.text);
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
}
