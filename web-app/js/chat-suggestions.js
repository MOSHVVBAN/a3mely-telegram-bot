// Persona Mode Chip & Dynamic Personalized Hero Suggestions
import { fetchDynamicSuggestions } from './api.js';
import { QUICK_PROMPTS } from './config.js';
import { showToast } from './ui.js';

const SUGG_CACHE_KEY = 'a3mely_suggestions_cache_v1';

const PERSONA_MODES = [
  { id: 'general', label: 'عام', prefix: '' },
  { id: 'coder', label: 'مبرمج', prefix: '[أسلوب مبرمج محترف: اكتب كوداً نظيفاً ومباشراً بدون إطالة] ' },
  { id: 'study', label: 'مذاكرة', prefix: '[أسلوب مذاكرة وشرح مبسّط: اشرح خطوة بخطوة بمثال عملي] ' },
  { id: 'brief', label: 'مختصر', prefix: '[أسلوب مختصر جداً: أجب في أقل عدد ممكن من السطور المباشرة] ' },
];

let activePersonaIdx = 0;
try {
  const savedP = localStorage.getItem('a3mely_persona_mode') || 'general';
  const foundIdx = PERSONA_MODES.findIndex((p) => p.id === savedP);
  if (foundIdx >= 0) activePersonaIdx = foundIdx;
} catch (_) {}

let activeSuggestions = QUICK_PROMPTS.slice(0, 4);
try {
  const cached = JSON.parse(localStorage.getItem(SUGG_CACHE_KEY) || 'null');
  if (Array.isArray(cached) && cached.length >= 2) activeSuggestions = cached.slice(0, 4);
} catch (_) {}
let onPickSuggestionCb = null;

export async function refreshDynamicSuggestions() {
  try {
    const res = await fetchDynamicSuggestions();
    if (Array.isArray(res?.suggestions) && res.suggestions.length >= 2) {
      activeSuggestions = res.suggestions.slice(0, 4);
      try { localStorage.setItem(SUGG_CACHE_KEY, JSON.stringify(activeSuggestions)); } catch (_) {}
      renderSuggestionsBar();
    }
  } catch (_) {}
}

export function setSuggestionPickHandler(fn) {
  onPickSuggestionCb = fn;
}

export function getActivePersonaPrefix() {
  return (PERSONA_MODES[activePersonaIdx] || PERSONA_MODES[0]).prefix || '';
}

function syncPersonaChip() {
  const btn = document.getElementById('persona-mode-btn');
  if (!btn) return;
  const cur = PERSONA_MODES[activePersonaIdx] || PERSONA_MODES[0];
  btn.textContent = cur.label;
  btn.classList.toggle('is-active', cur.id !== 'general');
}

export function bindPersonaChip() {
  const btn = document.getElementById('persona-mode-btn');
  if (!btn || btn.dataset.bound === '1') {
    syncPersonaChip();
    return;
  }
  btn.dataset.bound = '1';
  syncPersonaChip();
  btn.addEventListener('click', () => {
    activePersonaIdx = (activePersonaIdx + 1) % PERSONA_MODES.length;
    const cur = PERSONA_MODES[activePersonaIdx];
    try { localStorage.setItem('a3mely_persona_mode', cur.id); } catch (_) {}
    syncPersonaChip();
    showToast(`أسلوب الرد: ${cur.label}`);
  });
}

export function setDynamicSuggestions(list) {
  if (Array.isArray(list) && list.length >= 2) {
    activeSuggestions = list.slice(0, 4);
    renderSuggestionsBar();
    bindPersonaChip();
  }
}

function buildContextualSuggestions(messages = []) {
  const recent = (messages || []).slice(-4).map((m) => String(m?.content || '')).join('\n');
  const lower = recent.toLowerCase();
  const hasCode = /```|`[^`]+`|\b(java|python|class|function|const|def |sql|html|css|c\+\+|react|oop|polymorphism|abstraction)\b/i.test(recent);
  const hasStudy = /(ملخص مذاكرة|أهم اللي اتشرح|مراجعة سريعة|امتحان|محاضرة|كويز|سؤال|معادلة|قانون)/.test(recent);
  const hasPdfOrFile = /(\.pdf|ملف pdf|تقرير|ملخص|سلايد|مذكرة)/i.test(recent);
  const hasDevice = /(موبايل|واتساب|بطارية|لقطة شاشة|كمبيوتر|اللاب|منبه|تطبيق|شاشة)/.test(recent);
  const hasSearch = /(أخبار|مصادر|أسعار|دولار|الطقس|بحث|أحدث)/.test(recent);

  if (hasStudy && hasCode) {
    return [
      'اعمل مثال كود تطبيقي جديد على اللي اتشرح',
      'اختبرني بـ 3 أسئلة امتحان على النقط دي',
      'بسّط أصعب نقطة هنا بفرق عملي واضح',
    ];
  }
  if (hasCode) {
    return [
      'اشرح الكود ده سطر بسطر ببساطة',
      'اديني مثال عملي تاني أو حالة edge case',
      'إيه الأخطاء الشائعة في الموضوع ده؟',
    ];
  }
  if (hasStudy) {
    return [
      'اختبرني بكويز سريع من 4 أسئلة على الملخص',
      'بسّط النقط اللي كانت محتاجة إعادة',
      'لخّص أهم القواعد في نقط سريعة قبل الامتحان',
    ];
  }
  if (hasPdfOrFile) {
    return [
      'لخّص المحتوى ده في نقط مركزة',
      'طلّع أهم الأسئلة المتوقعة من الملف',
      'حوّل الكلام ده لجدول مقارنة منظم',
    ];
  }
  if (hasDevice) {
    return [
      'افحص حالة الجهاز والبطارية دلوقتي',
      'خد لقطة شاشة جديدة للتأكد',
      'اعملي الخطوة اللي بعدها على الجهاز',
    ];
  }
  if (hasSearch || lower.includes('http')) {
    return [
      'هات تفاصيل أكتر عن آخر نقطة',
      'لخّص الخلاصة في 3 نقط سريعة',
      'قارن بين الخيارات المتاحة هنا',
    ];
  }
  return [
    'فصّل النقطة الأخيرة بمثال عملي',
    'لخّص كلامنا في نقط مختصرة',
    'إيه الخطوة العملية اللي أعملها دلوقتي؟',
  ];
}

export function renderSuggestionsBar(messages = null) {
  const sugWrap = document.getElementById('hero-suggestions');
  if (!sugWrap) return;
  const body = document.getElementById('chat-view-body');
  const isEmpty = body ? body.classList.contains('is-empty') : !(messages && messages.length);
  sugWrap.innerHTML = '';
  sugWrap.classList.remove('is-contextual');
  if (!isEmpty) {
    sugWrap.style.display = 'none';
    return;
  }
  sugWrap.style.display = '';
  const items = activeSuggestions;
  items.forEach((raw) => {
    const clean = String(raw || '').replace(/^[^\u0600-\u06FFa-zA-Z0-9]+/, '').trim();
    if (!clean) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'suggest-pill';
    btn.textContent = clean;
    btn.onclick = () => onPickSuggestionCb?.(clean);
    sugWrap.appendChild(btn);
  });
}
