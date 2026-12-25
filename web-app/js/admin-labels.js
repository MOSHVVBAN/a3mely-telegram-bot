// Human-readable Arabic labels for Admin Telemetry (buttons, APIs, and error sources).

export const BUTTON_LABELS = {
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
  'open-settings-btn': 'فتح الإعدادات',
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

export function formatButtonLabel(rawId) {
  const key = String(rawId || '').trim();
  return BUTTON_LABELS[key] || key || 'زر غير مسمى';
}

export function formatApiLabel(provider) {
  const key = String(provider || '').trim();
  return API_LABELS[key] || key || 'API';
}
