// Live Artifacts Side Drawer — interactive sandboxed HTML/SVG preview + code copy/download
import { showToast } from './ui.js';

let drawerEl = null;
let backdropEl = null;
let currentArtifact = null;

const EXT_MAP = {
  html: 'html', htm: 'html', svg: 'svg', css: 'css',
  js: 'js', javascript: 'js', ts: 'ts', typescript: 'ts',
  py: 'py', python: 'py', json: 'json', sql: 'sql',
  md: 'md', markdown: 'md', sh: 'sh', bash: 'sh', rs: 'rs', java: 'java',
};

function canLivePreview(lang, code) {
  const l = String(lang || '').toLowerCase();
  if (l === 'html' || l === 'htm' || l === 'svg') return true;
  const trimmed = String(code || '').trim();
  return /^<!doctype html|^<html|^<svg[\s>]/i.test(trimmed);
}

function buildSrcdoc(lang, code) {
  const l = String(lang || '').toLowerCase();
  const trimmed = String(code || '').trim();
  if (l === 'svg' || /^<svg[\s>]/i.test(trimmed)) {
    return `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#fafafa;padding:16px;box-sizing:border-box}svg{max-width:100%;height:auto}</style></head><body>${trimmed}</body></html>`;
  }
  return trimmed;
}

function ensureDrawer() {
  if (drawerEl) return;
  backdropEl = document.createElement('div');
  backdropEl.className = 'art-backdrop';
  backdropEl.addEventListener('click', closeArtifactDrawer);

  drawerEl = document.createElement('aside');
  drawerEl.className = 'art-drawer';
  drawerEl.setAttribute('aria-label', 'معاينة الكود والمحتوى');
  drawerEl.innerHTML = `
    <div class="art-head">
      <div class="art-head-title">
        <span class="art-lang-badge" id="art-lang-badge">CODE</span>
        <strong id="art-title">معاينة</strong>
      </div>
      <div class="art-head-actions">
        <div class="art-tabs" id="art-tabs">
          <button type="button" class="art-tab active" data-tab="preview">معاينة</button>
          <button type="button" class="art-tab" data-tab="code">الكود</button>
        </div>
        <button type="button" class="art-btn" id="art-copy-btn" title="نسخ">نسخ</button>
        <button type="button" class="art-btn" id="art-dl-btn" title="تحميل ملف">تحميل</button>
        <button type="button" class="art-btn" id="art-fs-btn" title="ملء الشاشة">⛶</button>
        <button type="button" class="art-btn art-close" id="art-close-btn" title="إغلاق">✕</button>
      </div>
    </div>
    <div class="art-body">
      <iframe class="art-iframe" id="art-iframe" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
      <pre class="art-code" id="art-code" dir="ltr"><code></code></pre>
    </div>
  `;

  document.body.append(backdropEl, drawerEl);

  drawerEl.querySelector('#art-close-btn')?.addEventListener('click', closeArtifactDrawer);
  drawerEl.querySelector('#art-fs-btn')?.addEventListener('click', () => {
    drawerEl?.classList.toggle('is-fullscreen');
  });
  drawerEl.querySelector('#art-copy-btn')?.addEventListener('click', async () => {
    if (!currentArtifact) return;
    try {
      await navigator.clipboard.writeText(currentArtifact.code);
      showToast('تم نسخ الكود ✅');
    } catch (_) {
      showToast('تعذر النسخ');
    }
  });
  drawerEl.querySelector('#art-dl-btn')?.addEventListener('click', () => {
    if (!currentArtifact) return;
    const ext = EXT_MAP[currentArtifact.lang.toLowerCase()] || 'txt';
    const blob = new Blob([currentArtifact.code], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `a3mely-artifact.${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  drawerEl.querySelectorAll('.art-tab').forEach((tab) => {
    tab.addEventListener('click', () => setArtifactTab(tab.dataset.tab));
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drawerEl?.classList.contains('open')) closeArtifactDrawer();
  });
}

function setArtifactTab(tab) {
  if (!drawerEl) return;
  const iframe = drawerEl.querySelector('#art-iframe');
  const codePre = drawerEl.querySelector('#art-code');
  drawerEl.querySelectorAll('.art-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  if (tab === 'preview') {
    if (iframe) iframe.style.display = 'block';
    if (codePre) codePre.style.display = 'none';
  } else {
    if (iframe) iframe.style.display = 'none';
    if (codePre) codePre.style.display = 'block';
  }
}

export function openArtifactDrawer({ code = '', lang = 'text', title = '' } = {}) {
  ensureDrawer();
  const cleanLang = String(lang || 'text').trim() || 'text';
  currentArtifact = { code: String(code || ''), lang: cleanLang };

  const badge = drawerEl.querySelector('#art-lang-badge');
  const titleEl = drawerEl.querySelector('#art-title');
  const tabsEl = drawerEl.querySelector('#art-tabs');
  const iframe = drawerEl.querySelector('#art-iframe');
  const codeEl = drawerEl.querySelector('#art-code code');

  if (badge) badge.textContent = cleanLang.toUpperCase();
  if (titleEl) titleEl.textContent = title || (canLivePreview(cleanLang, code) ? 'معاينة تفاعلية' : 'عرض الكود');
  if (codeEl) codeEl.textContent = currentArtifact.code;

  const previewable = canLivePreview(cleanLang, currentArtifact.code);
  if (tabsEl) tabsEl.style.display = previewable ? 'inline-flex' : 'none';
  if (previewable && iframe) {
    iframe.srcdoc = buildSrcdoc(cleanLang, currentArtifact.code);
    setArtifactTab('preview');
  } else {
    if (iframe) iframe.srcdoc = '';
    setArtifactTab('code');
  }

  drawerEl.classList.remove('is-fullscreen');
  backdropEl.classList.add('open');
  drawerEl.classList.add('open');
}

export function closeArtifactDrawer() {
  const iframe = drawerEl?.querySelector('#art-iframe');
  if (iframe) iframe.srcdoc = '';
  drawerEl?.classList.remove('open', 'is-fullscreen');
  backdropEl?.classList.remove('open');
}
