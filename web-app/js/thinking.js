// Collapsible Live Agent Stepper Card (replaces static thinking text with live step trail)

function pickSteps({ text = '', fileCount = 0, hasImage = false, hasDoc = false, isVoice = false } = {}) {
  const low = String(text || '').toLowerCase();

  if (isVoice) return ['بسمع رسالتك...', 'بحوّل الصوت لنص...', 'بفكّر في الرد...', 'بجهّزلك الإجابة...'];
  if (fileCount >= 2) return ['بقرأ الملفات المرفقة...', 'بقارن المحتوى والتفاصيل...', 'برصد النقاط المهمة...', 'بجهّزلك النتيجة منظّمة...'];
  if (hasImage) return ['بشوف الصورة...', 'بحلّل التفاصيل والنصوص...', 'بفكّر في أنسب إجابة...', 'بكتبلك الرد...'];
  if (hasDoc) return ['بفتح الملف وبقرأه...', 'بحلّل الأفكار الرئيسية...', 'برتّب المعلومات...', 'بكتبلك الرد...'];
  if (/https?:\/\/|سكرين|لقطة|screenshot|الموقع|افتح|ادخل|متصفح/.test(low)) return ['بفتح الصفحة...', 'بتصفّح المحتوى...', 'بجمع المطلوب...', 'بجهّزلك النتيجة...'];
  if (/\bpdf\b|\bexcel\b|\bxlsx\b|\bword\b|\bdocx\b|اعمل.*ملف|صدر.*ملف|جدول إكسل/.test(low)) return ['بفهم المطلوب...', 'برتّب المحتوى والجداول...', 'ببني الملف بالتنسيق...', 'بجهّزهولك للتحميل...'];
  if (/ابحث|سعر|أخبار|اخبار|النهارده|اليوم|آخر|دولار|ذهب|طقس|search|latest|news/.test(low)) return ['بفهم سؤالك...', 'ببحث عن أحدث المعلومات...', 'براجع المصادر...', 'بلخّصلك النتيجة...'];
  if (/كود|برمجة|خطأ|باج|bug|code|python|javascript|react|sql|api|error|fix/.test(low)) return ['بحلّل الكود والفكرة...', 'بفكّر في أنظف حل...', 'براجع التفاصيل...', 'بكتبلك الحل...'];
  if (/مهام|مهمة|تذكير|فكرني|موعد|امتحان|كويز|خطة|جدول/.test(low)) return ['براجع مهامك ومواعيدك...', 'برتّب الأولويات...', 'بجهّزلك خطة واضحة...'];
  if (/قارن|فرق|الفرق|compare|vs/.test(low)) return ['بحلّل العناصر...', 'بقارن المميزات والعيوب...', 'بجهّزلك مقارنة واضحة...'];
  if (/اشرح|لخص|لخّص|ذاكر|محاضرة|معادلة|احسب/.test(low)) return ['بقرأ الطلب بتركيز...', 'ببسّط الفكرة...', 'برتّب الشرح خطوة بخطوة...', 'بكتبلك الرد...'];
  return ['لحظة معايا...', 'بفكّر في أفضل رد...', 'بصيغلك الإجابة...'];
}

export function startThinkingIndicator(bubbleEl, context = {}) {
  if (!bubbleEl) return null;
  const plannedSteps = pickSteps(context);
  let autoIdx = 0;
  let elapsedSec = 0;
  let sawLiveStep = false;

  bubbleEl.innerHTML = '';
  const details = document.createElement('details');
  details.className = 'agent-stepper';
  details.open = true;

  const summary = document.createElement('summary');
  summary.className = 'as-summary';

  const dots = document.createElement('span');
  dots.className = 'thinking-dots';
  dots.setAttribute('aria-hidden', 'true');
  dots.innerHTML = '<i></i><i></i><i></i>';

  const label = document.createElement('span');
  label.className = 'thinking-text';
  label.textContent = plannedSteps[0];

  const timerSpan = document.createElement('span');
  timerSpan.className = 'thinking-elapsed';

  const chev = document.createElement('span');
  chev.className = 'as-chev';
  chev.textContent = '▾';

  summary.append(dots, label, timerSpan, chev);

  const list = document.createElement('div');
  list.className = 'as-steps';

  const appendStepRow = (text) => {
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
  };

  appendStepRow(plannedSteps[0]);
  details.append(summary, list);
  bubbleEl.appendChild(details);

  const stepTimer = setInterval(() => {
    if (!bubbleEl.isConnected) {
      clearInterval(stepTimer);
      clearInterval(clockTimer);
      return;
    }
    if (!sawLiveStep && autoIdx < plannedSteps.length - 1) {
      autoIdx += 1;
      appendStepRow(plannedSteps[autoIdx]);
    }
  }, 2400);

  const clockTimer = setInterval(() => {
    if (!bubbleEl.isConnected) {
      clearInterval(stepTimer);
      clearInterval(clockTimer);
      return;
    }
    elapsedSec += 1;
    if (elapsedSec >= 3) {
      timerSpan.textContent = `${elapsedSec} ث`;
    }
  }, 1000);

  const stop = () => {
    clearInterval(stepTimer);
    clearInterval(clockTimer);
  };
  stop.pushStep = (liveText) => {
    const clean = String(liveText || '').trim();
    if (!clean) return;
    sawLiveStep = true;
    appendStepRow(clean);
  };
  return stop;
}
