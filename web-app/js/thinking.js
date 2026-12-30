// Live Agent Activity Indicator — shows ONLY real backend steps (zero fake timer steps!)

function pickInitialLabel({ text = '', fileCount = 0, hasImage = false, hasDoc = false, isVoice = false } = {}) {
  const low = String(text || '').toLowerCase();
  if (isVoice) return 'جاري تحويل الصوت...';
  if (fileCount >= 2) return 'جاري قراءة الملفات...';
  if (hasImage) return 'جاري تحليل الصورة...';
  if (hasDoc) return 'جاري قراءة الملف...';
  if (/https?:\/\/|سكرين|لقطة|screenshot|الموقع|افتح|ادخل|متصفح/.test(low)) return 'جاري فتح المطلوب...';
  if (/\bpdf\b|\bexcel\b|\bxlsx\b|\bword\b|\bdocx\b/.test(low)) return 'جاري تجهيز الملف...';
  if (/ابحث|سعر|أخبار|اخبار|النهارده|اليوم|آخر|دولار|ذهب|طقس|search|latest|news/.test(low)) return 'جاري البحث...';
  return 'جاري التفكير...';
}

export function startThinkingIndicator(bubbleEl, context = {}) {
  if (!bubbleEl) return null;
  const initialLabel = pickInitialLabel(context);
  let elapsedSec = 0;
  let realStepsCount = 0;

  bubbleEl.innerHTML = '';
  const details = document.createElement('details');
  details.className = 'agent-stepper is-minimal';
  details.open = false;

  const summary = document.createElement('summary');
  summary.className = 'as-summary';

  const dots = document.createElement('span');
  dots.className = 'thinking-dots';
  dots.setAttribute('aria-hidden', 'true');
  dots.innerHTML = '<i></i><i></i><i></i>';

  const label = document.createElement('span');
  label.className = 'thinking-text';
  label.textContent = initialLabel;

  const timerSpan = document.createElement('span');
  timerSpan.className = 'thinking-elapsed';

  const chev = document.createElement('span');
  chev.className = 'as-chev';
  chev.textContent = '▾';
  chev.style.display = 'none';

  summary.append(dots, label, timerSpan, chev);

  const list = document.createElement('div');
  list.className = 'as-steps';
  list.style.display = 'none';

  const appendRealStep = (text) => {
    const clean = String(text || '').trim();
    if (!clean) return;
    const prevActive = list.querySelector('.as-step.is-active');
    if (prevActive) {
      if (prevActive.dataset.txt === clean) return;
      prevActive.classList.remove('is-active');
      prevActive.classList.add('is-done');
      const iconEl = prevActive.querySelector('.as-step-ico');
      if (iconEl) iconEl.textContent = '✓';
    }
    const row = document.createElement('div');
    row.className = 'as-step is-active';
    row.dataset.txt = clean;
    const ico = document.createElement('span');
    ico.className = 'as-step-ico';
    ico.textContent = '⟳';
    const txt = document.createElement('span');
    txt.textContent = clean;
    row.append(ico, txt);
    list.appendChild(row);
    label.textContent = clean;

    realStepsCount += 1;
    if (realStepsCount >= 2) {
      details.classList.remove('is-minimal');
      chev.style.display = '';
      list.style.display = '';
      details.open = true;
    }
  };

  details.append(summary, list);
  bubbleEl.appendChild(details);

  const clockTimer = setInterval(() => {
    if (!bubbleEl.isConnected) {
      clearInterval(clockTimer);
      return;
    }
    elapsedSec += 1;
    if (elapsedSec >= 3) {
      timerSpan.textContent = `${elapsedSec} ث`;
    }
  }, 1000);

  const stop = () => {
    clearInterval(clockTimer);
  };
  stop.pushStep = (liveText) => {
    appendRealStep(liveText);
  };
  return stop;
}
