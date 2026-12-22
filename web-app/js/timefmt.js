// Region-aware 12h / 24h time formatting (Single Source of Truth for DatePicker & Dashboard)

const TIMEZONE_12H_PREFIXES = [
  'Africa/Cairo',
  'Asia/Dubai',
  'Asia/Amman',
  'Asia/Beirut',
  'Asia/Baghdad',
  'Asia/Kuwait',
  'Asia/Qatar',
  'Asia/Bahrain',
  'America/',
  'Australia/',
  'Pacific/Auckland',
  'Asia/Manila',
  'Asia/Kolkata',
];

const TIMEZONE_24H_PREFIXES = [
  'Asia/Riyadh',
  'Europe/',
  'Asia/Tokyo',
  'Asia/Seoul',
  'Asia/Shanghai',
  'Asia/Singapore',
  'Africa/Casablanca',
  'Africa/Tunis',
  'Africa/Algiers',
];

export function detectUserTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Africa/Cairo';
  } catch (_) {
    return 'Africa/Cairo';
  }
}

export function is24HourClock() {
  const pref = localStorage.getItem('a3mely_clock_mode') || 'auto';
  if (pref === '24') return true;
  if (pref === '12') return false;

  const tz = detectUserTimeZone();
  if (TIMEZONE_24H_PREFIXES.some((p) => tz.startsWith(p))) return true;
  if (TIMEZONE_12H_PREFIXES.some((p) => tz.startsWith(p))) return false;

  try {
    const resolved = new Intl.DateTimeFormat(navigator.language || 'ar-EG', { hour: 'numeric' }).resolvedOptions();
    return resolved.hourCycle === 'h23' || resolved.hourCycle === 'h24' || resolved.hour12 === false;
  } catch (_) {
    return false;
  }
}

function pad(n) {
  return String(n).padStart(2, '0');
}

export function formatClockTime(hour24, minute) {
  const h = Number(hour24);
  const m = Number(minute);
  if (Number.isNaN(h) || Number.isNaN(m)) return '';
  if (is24HourClock()) {
    return `${pad(h)}:${pad(m)}`;
  }
  const isPM = h >= 12;
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${pad(h12)}:${pad(m)} ${isPM ? 'م' : 'ص'}`;
}

export function formatLocalDateTime(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  const m = s.match(/(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})/);
  if (!m) return s.slice(0, 16);
  const datePart = m[1];
  const timePart = formatClockTime(Number(m[2]), Number(m[3]));
  return `${datePart} · ${timePart}`;
}
