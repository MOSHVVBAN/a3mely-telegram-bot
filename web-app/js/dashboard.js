// Extra User Dossier renderer inside Settings (hides completely when only duplicating user's name)
import { renderFormattedText } from './renderers.js';

export function renderDashboardData(data = {}) {
  renderDossier(data.dossier || '');
}

function renderDossier(rawDossier) {
  const card = document.getElementById('dossier-settings-card');
  const container = document.getElementById('dossier-list');
  if (!container) return;
  container.innerHTML = '';

  const rows = String(rawDossier || '')
    .split('\n')
    .map((l) => l.replace(/^[•\-*]\s*/, '').trim())
    .filter(Boolean)
    .map((line) => {
      const colonIdx = line.indexOf(':');
      const label = colonIdx > 0 ? line.slice(0, colonIdx).trim() : 'معلومة';
      const value = colonIdx > 0 ? line.slice(colonIdx + 1).trim() : line;
      return { label, value };
    })
    // User's name is already shown & editable in the Settings Header Card — never duplicate it.
    .filter(({ label, value }) => Boolean(value) && label !== 'الاسم' && label.toLowerCase() !== 'user');

  if (!rows.length) {
    if (card) card.style.display = 'none';
    return;
  }

  if (card) {
    const activeTab = document.querySelector('#settings-tabs .active')?.dataset?.settingsTab || 'general';
    card.style.display = activeTab === 'general' ? '' : 'none';
  }

  rows.forEach(({ label, value }) => {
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
