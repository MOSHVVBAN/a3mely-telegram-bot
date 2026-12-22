// Identity Dossier renderer inside Settings (Tasks & Monitors run naturally inside Chat)
import { renderFormattedText } from './renderers.js';

export function renderDashboardData(data = {}) {
  renderDossier(data.dossier || '');
}

function renderDossier(rawDossier) {
  const container = document.getElementById('dossier-list');
  if (!container) return;
  container.innerHTML = '';

  const lines = String(rawDossier || '')
    .split('\n')
    .map((l) => l.replace(/^[•\-*]\s*/, '').trim())
    .filter(Boolean);

  if (!lines.length) {
    const empty = document.createElement('div');
    empty.className = 'dossier-empty';
    empty.textContent = 'لسه مفيش بيانات محفوظة — ابدأ اتكلم مع اعملي وهيتعرّف عليك تلقائياً.';
    container.appendChild(empty);
    return;
  }

  lines.forEach((line) => {
    const colonIdx = line.indexOf(':');
    const label = colonIdx > 0 ? line.slice(0, colonIdx).trim() : 'معلومة';
    const value = colonIdx > 0 ? line.slice(colonIdx + 1).trim() : line;
    if (!value) return;

    const row = document.createElement('div');
    row.className = 'dossier-row';

    const lblEl = document.createElement('span');
    lblEl.className = 'dossier-label';
    lblEl.textContent = label;

    const valWrap = document.createElement('div');
    valWrap.className = 'dossier-value';

    if (label.includes('المواقع') || label.includes('المراقبات')) {
      const chips = document.createElement('div');
      chips.className = 'dossier-chips';
      const uniqueItems = [...new Set(value.split(/[،,]/).map((s) => s.trim()).filter(Boolean))];
      uniqueItems.forEach((item) => {
        const chip = document.createElement('span');
        chip.className = 'dossier-chip';
        chip.textContent = item;
        chips.appendChild(chip);
      });
      valWrap.appendChild(chips);
    } else {
      renderFormattedText(valWrap, value);
    }

    row.append(lblEl, valWrap);
    container.appendChild(row);
  });
}

export function bindDashboardForms() {
  // Chat-first UI: tasks & proactive monitors are managed naturally through chat.
}
