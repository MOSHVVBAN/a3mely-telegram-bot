/* Compact Notice Bar helpers: clean Arabic reminder text + neutral SVG icons (no emojis). */

const AR_MONTHS = [
  'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
  'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر',
];

function formatArabicDays(n) {
  const num = Number(n);
  if (!Number.isFinite(num) || num <= 0) return 'اليوم';
  if (num === 1) return 'يوم';
  if (num === 2) return 'يومين';
  if (num >= 3 && num <= 10) return `${num} أيام`;
  return `${num} يوماً`;
}

function formatArabicIsoDate(iso) {
  const m = String(iso || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return iso;
  const monthIdx = Number(m[2]) - 1;
  const day = Number(m[3]);
  if (monthIdx < 0 || monthIdx > 11 || !day) return iso;
  return `${day} ${AR_MONTHS[monthIdx]}`;
}

function cleanReminderSegment(raw) {
  return String(raw || '')
    .replace(/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/gu, '')
    .replace(/\s+/g, ' ')
    .trim();
}

export function formatProactiveNotice(alert) {
  let title = cleanReminderSegment(alert?.title || '');
  let body = cleanReminderSegment(alert?.body || '');

  // Normalize redundant titles like "تذكير: تذكير" or generic "تذكير"
  title = title.replace(/^(?:تذكير\s*[:：\-–]\s*)+/i, '').trim();
  if (/^(?:تذكير|تنبيه|تنبيه استباقي|reminder)$/i.test(title)) {
    title = '';
  }

  // Strip redundant leading "تذكير:" / "تذكير " from body
  body = body.replace(/^(?:تذكير\s*[:：\-–]\s*)+/i, '').trim();

  // Convert legacy exam reminder format:
  // "تذكير مذاكرة قبل «Math 3» (2027-01-05) بـ 5 يوم — note"
  const legacyExam = body.match(
    /^(?:تذكير\s+)?مذاكرة\s+قبل\s+[«"']?([^»"'(]+?)[»"']?\s*\((\d{4}-\d{2}-\d{2})\)\s*بـ\s*(\d+)\s*(?:يوم|أيام|يوماً)(?:\s*[—\-·]\s*(.+))?$/i,
  );
  if (legacyExam) {
    const subj = legacyExam[1].trim();
    const dateAr = formatArabicIsoDate(legacyExam[2]);
    const daysAr = formatArabicDays(legacyExam[3]);
    const note = legacyExam[4] ? ` · ${legacyExam[4].trim()}` : '';
    body = `مذاكرة ${subj} · بعد ${daysAr} (${dateAr})${note}`;
  } else {
    // General fallback: humanize raw YYYY-MM-DD dates & fix "N يوم" Arabic pluralization
    body = body
      .replace(/^تذكير\s+(?=مذاكرة)/i, '')
      .replace(/\b(\d{4}-\d{2}-\d{2})\b/g, (_, d) => formatArabicIsoDate(d))
      .replace(/بـ\s*(\d+)\s*يوم(?![\u0600-\u06FF])/g, (_, n) => `بعد ${formatArabicDays(n)}`)
      .replace(/باقي\s*(\d+)\s*يوم(?![\u0600-\u06FF])/g, (_, n) => `باقي ${formatArabicDays(n)}`);
  }

  if (title && body && !body.startsWith(title)) {
    return `${title} · ${body}`;
  }
  return body || title || 'تذكير جديد';
}

export function createBellIcon() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'proactive-bell-icon');
  svg.setAttribute('width', '15');
  svg.setAttribute('height', '15');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const p1 = document.createElementNS(ns, 'path');
  p1.setAttribute('d', 'M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9');
  const p2 = document.createElementNS(ns, 'path');
  p2.setAttribute('d', 'M13.73 21a2 2 0 0 1-3.46 0');
  svg.append(p1, p2);
  return svg;
}

export function createCheckIcon() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const poly = document.createElementNS(ns, 'polyline');
  poly.setAttribute('points', '20 6 9 17 4 12');
  svg.appendChild(poly);
  return svg;
}
