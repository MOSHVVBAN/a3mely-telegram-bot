// Dynamic context-aware Thinking Progress Indicator (smooth steps + pulse dots + subtle shimmer)

function pickSteps({ text = '', fileCount = 0, hasImage = false, hasDoc = false, isVoice = false } = {}) {
  const low = String(text || '').toLowerCase();

  if (isVoice) {
    return ['بسمع رسالتك...', 'بحوّل الصوت لنص...', 'بفكّر في الرد...', 'بجهّزلك الإجابة...'];
  }
  if (fileCount >= 2) {
    return ['بقرأ الملفات المرفقة...', 'بقارن المحتوى والتفاصيل...', 'برصد الاختلافات والنقاط المهمة...', 'بجهّزلك النتيجة منظّمة...'];
  }
  if (hasImage) {
    return ['بشوف الصورة...', 'بحلّل التفاصيل والنصوص...', 'بفكّر في أنسب إجابة...', 'بكتبلك الرد...'];
  }
  if (hasDoc) {
    return ['بفتح الملف وبقرأه...', 'بحلّل الأفكار الرئيسية...', 'برتّب المعلومات...', 'بكتبلك الرد...'];
  }
  if (/https?:\/\/|سكرين|لقطة|screenshot|الموقع|افتح|ادخل|متصفح/.test(low)) {
    return ['بفتح الصفحة...', 'بتصفّح المحتوى...', 'بجمع المطلوب...', 'بجهّزلك النتيجة...'];
  }
  if (/\bpdf\b|\bexcel\b|\bxlsx\b|\bword\b|\bdocx\b|اعمل.*ملف|صدر.*ملف|حول.*ملف|جدول إكسل/.test(low)) {
    return ['بفهم المطلوب...', 'برتّب المحتوى والجداول...', 'ببني الملف بالتنسيق...', 'بجهّزهولك للتحميل...'];
  }
  if (/ابحث|سعر|أخبار|اخبار|النهارده|اليوم|آخر|اخر|مباراة|ماتش|دولار|ذهب|طقس|search|latest|news/.test(low)) {
    return ['بفهم سؤالك...', 'ببحث عن أحدث المعلومات...', 'براجع المصادر...', 'بلخّصلك النتيجة...'];
  }
  if (/كود|برمجة|خطأ|باج|bug|code|python|javascript|react|sql|api|error|fix/.test(low)) {
    return ['بحلّل الكود والفكرة...', 'بفكّر في أنظف حل...', 'براجع التفاصيل...', 'بكتبلك الحل...'];
  }
  if (/مهام|مهمة|تذكير|فكرني|موعد|مواعيد|امتحان|كويز|خطة|جدول|أولويات/.test(low)) {
    return ['براجع مهامك ومواعيدك...', 'برتّب الأولويات...', 'بجهّزلك خطة واضحة...'];
  }
  if (/قارن|فرق|الفرق|compare|vs/.test(low)) {
    return ['بحلّل العناصر...', 'بقارن المميزات والعيوب...', 'بجهّزلك مقارنة واضحة...'];
  }
  if (/اشرح|لخص|لخّص|ذاكر|محاضرة|معادلة|احسب/.test(low)) {
    return ['بقرأ الطلب بتركيز...', 'ببسّط الفكرة...', 'برتّب الشرح خطوة بخطوة...', 'بكتبلك الرد...'];
  }
  return ['لحظة معايا...', 'بفكّر في أفضل رد...', 'بصيغلك الإجابة...'];
}

export function startThinkingIndicator(bubbleEl, context = {}) {
  if (!bubbleEl) return null;
  const steps = pickSteps(context);
  let idx = 0;
  let elapsedSec = 0;

  bubbleEl.innerHTML = '';
  const row = document.createElement('div');
  row.className = 'thinking-row';

  const dots = document.createElement('span');
  dots.className = 'thinking-dots';
  dots.setAttribute('aria-hidden', 'true');
  dots.innerHTML = '<i></i><i></i><i></i>';

  const label = document.createElement('span');
  label.className = 'thinking-text';
  label.textContent = steps[0];

  const timerSpan = document.createElement('span');
  timerSpan.className = 'thinking-elapsed';

  row.append(dots, label, timerSpan);
  bubbleEl.appendChild(row);

  const stepTimer = setInterval(() => {
    if (!bubbleEl.isConnected) {
      clearInterval(stepTimer);
      clearInterval(clockTimer);
      return;
    }
    if (idx < steps.length - 1) {
      idx += 1;
      label.classList.add('is-swapping');
      setTimeout(() => {
        label.textContent = steps[idx];
        label.classList.remove('is-swapping');
      }, 150);
    }
  }, 2400);

  const clockTimer = setInterval(() => {
    if (!bubbleEl.isConnected) {
      clearInterval(stepTimer);
      clearInterval(clockTimer);
      return;
    }
    elapsedSec += 1;
    if (elapsedSec >= 6) {
      timerSpan.textContent = `${elapsedSec} ث`;
    }
  }, 1000);

  return () => {
    clearInterval(stepTimer);
    clearInterval(clockTimer);
  };
}
