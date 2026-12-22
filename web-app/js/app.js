// Main entrypoint wiring navigation, voice, chat, dashboard & settings
import { checkHealth, fetchDashboard } from './api.js';
import { bindChatComposer, renderWelcomeAndHistory } from './chat.js';
import { getApiBase, getUserId, getUserName, setApiBase, setUserId, setUserName } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { closeDrawer, setConnectionStatus, showToast, switchView, toggleDrawer } from './ui.js';
import { initVoiceButton } from './voice.js';

async function loadInitialState() {
  try {
    const h = await checkHealth();
    setConnectionStatus(Boolean(h?.ok));
  } catch (_) {
    setConnectionStatus(false);
  }

  try {
    const dash = await fetchDashboard();
    if (dash?.ok) {
      renderDashboardData(dash);
      renderWelcomeAndHistory(dash.messages || []);
      return;
    }
  } catch (_) {
    // Offline fallback: still show welcome card cleanly
  }
  renderWelcomeAndHistory([]);
}

function bindSettingsForm() {
  const apiEl = document.getElementById('cfg-api-base');
  const uidEl = document.getElementById('cfg-user-id');
  const nameEl = document.getElementById('cfg-user-name');
  if (apiEl) apiEl.value = getApiBase();
  if (uidEl) uidEl.value = String(getUserId());
  if (nameEl) nameEl.value = getUserName();

  document.getElementById('settings-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    setApiBase(apiEl?.value);
    setUserId(uidEl?.value);
    setUserName(nameEl?.value);
    showToast('تم حفظ الإعدادات وتحديث الاتصال ✅');
    await loadInitialState();
  });
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.nav));
  });
  document.getElementById('menu-btn')?.addEventListener('click', toggleDrawer);
  document.getElementById('drawer-backdrop')?.addEventListener('click', closeDrawer);

  bindChatComposer();
  bindDashboardForms();
  bindSettingsForm();
  initVoiceButton(document.getElementById('voice-btn'), document.getElementById('chat-input'));
  loadInitialState();
});
