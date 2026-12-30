// Human-readable Arabic labels for Admin Telemetry (buttons, APIs, and error sources).

export const BUTTON_LABELS = {
  'open-voice-call-btn': 'فتح المكالمة الصوتية السريعة',
  'open-study-room-btn': 'فتح ميتنج المذاكرة',
  'sr-screen-btn': 'مشاركة الشاشة (المذاكرة)',
  'sr-quick-screen': 'اختصار مشاركة الشاشة',
  'sr-mic-btn': 'تشغيل/كتم المايك (المذاكرة)',
  'sr-cam-btn': 'كاميرا الكشكول (المذاكرة)',
  'sr-wb-btn': 'السبورة الذكية (المذاكرة)',
  'sr-quick-wb': 'اختصار السبورة الذكية',
  'sr-upload-btn': 'رفع PDF/صورة (المذاكرة)',
  'sr-quick-pdf': 'اختصار رفع PDF',
  'sr-chat-btn': 'فتح رسائل الميتنج',
  'sr-end-btn': 'إنهاء ميتنج المذاكرة',
  'sr-close-overlay': 'إغلاق ملخص المذاكرة',
  'sr-export-notebook': 'تصدير Notebook PDF',
  'sr-copy-recap': 'نسخ ملخص المذاكرة',
  'sr-open-chat': 'فتح الملخص في الشات',
  'sr-present-close': 'إغلاق العرض (الشاشة/PDF)',
  'new-chat-btn': 'محادثة جديدة',
  'send-btn': 'إرسال رسالة',
  'attach-btn': 'إرفاق ملف أو صورة',
  'voice-btn': 'إدخال صوتي (الشات)',
  'sidebar-settings-btn': 'فتح الإعدادات',
  'enable-notifs-btn': 'تفعيل/اختبار الإشعارات',
  'digest-save-btn': 'حفظ إعدادات الملخص اليومي',
  'tg-link-btn': 'ربط تيليجرام',
  'admin-refresh-btn': 'تحديث لوحة الأدمن',
  'admin-clear-errors-btn': 'مسح الأخطاء',
  'toggle-archived-btn': 'عرض الأرشيف',
};

export const API_LABELS = {
  self_hosted_llm: 'موديل اعملي الذاتي (Qwen LoRA)',
  self_hosted_vision: 'قراءة الشاشة الذاتية (Qwen2.5-VL)',
  self_hosted_stt: 'تحويل الصوت محلياً (Whisper)',
  gemini_live: 'صوت المذاكرة اللايف (Gemini Live)',
  voice_live_call: 'المكالمة الصوتية السريعة (Gemini Live)',
  gemini_vision: 'قراءة الشاشة والصور (Gemini Vision)',
  gemini_tts: 'نطق صوتي بديل (Gemini TTS)',
  gemini_stt: 'تحويل الصوت لنص (Gemini STT)',
  groq_chat: 'شات سريع وملخصات (Groq)',
  groq_stt: 'تحويل الصوت لنص (Groq Whisper)',
  study_recap: 'ملخص جلسة المذاكرة (Recap)',
  elevenlabs_tts: 'نطق صوتي (ElevenLabs)',
  edge_tts: 'نطق صوتي احتياطي (Edge TTS)',
  web_chat: 'محادثات الويب (Web Chat)',
};

export const FLAG_GROUPS = [
  {
    id: 'models',
    title: 'الموديلات الذاتية والتدريب',
    keys: ['self_hosted_llm', 'self_hosted_vision', 'self_hosted_stt', 'auto_distill_training'],
  },
  {
    id: 'study',
    title: 'المكالمات اللايف والمذاكرة',
    keys: ['voice_live_call', 'study_live_room', 'study_screen_share', 'study_camera', 'study_whiteboard', 'study_pdf_upload'],
  },
  {
    id: 'chat',
    title: 'أدوات الشات والمدخلات',
    keys: ['camera_lens', 'voice_input', 'file_attachments', 'web_search_sources', 'share_chat'],
  },
  {
    id: 'productivity',
    title: 'الإشعارات والتصدير والمهام',
    keys: ['proactive_alerts', 'daily_digest', 'pdf_export', 'excel_export', 'add_to_tasks'],
  },
];

export function groupFeatureFlags(flags = []) {
  const byKey = new Map();
  (flags || []).forEach((f) => { if (f?.key) byKey.set(f.key, f); });
  const used = new Set();
  const sections = FLAG_GROUPS.map((g) => {
    const items = g.keys.map((k) => byKey.get(k)).filter(Boolean);
    items.forEach((f) => used.add(f.key));
    return { id: g.id, title: g.title, items };
  }).filter((s) => s.items.length > 0);
  const rest = (flags || []).filter((f) => f?.key && !used.has(f.key));
  if (rest.length) sections.push({ id: 'other', title: 'إعدادات أخرى', items: rest });
  return sections;
}

export function formatButtonLabel(rawId) {
  const key = String(rawId || '').trim();
  return BUTTON_LABELS[key] || key || 'زر غير مسمى';
}

export function formatApiLabel(provider) {
  const key = String(provider || '').trim();
  return API_LABELS[key] || key || 'API';
}
