// Main entrypoint wiring navigation, theme, voice, chat, dashboard & settings
import { checkHealth, fetchDashboard } from './api.js';
import { bindChatComposer, renderWelcomeAndHistory } from './chat.js';
import { getApiBase, getUserId, getUserName, setApiBase, setUserId, setUserName } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { getActiveThread, initThreads, renderThreadsSidebar, setThreadSelectHandler } from './threads.js';
import { closeDrawer, initTheme, setConnectionStatus, showToast, switchView, toggleDrawer } from './ui.js';
import { initVoiceButton } from './voice.js';

function syncUserBadge() {
  const name = getUserName();
  const nameEl = document.getElementById('sidebar-user-name');
  const avEl = document.getElementById('user-avatar');
  if (nameEl) nameEl.textContent = name;
  if (avEl) avEl.textContent = (name.trim()[0] || 'A').toUpperCase();
}

async function loadInitialState() {
  syncUserBadge();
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
      const localThread = getActiveThread();
      if (localThread?.messages?.length) {
        renderWelcomeAndHistory(localThread.messages);
      } else {
        renderWelcomeAndHistory(dash.messages || []);
      }
      return;
    }
  } catch (_) {
    // Offline fallback: still show saved local thread or clean hero composer
  }
  renderWelcomeAndHistory(getActiveThread()?.messages || []);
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
    showToast('تم حفظ الإعدادات وتحديث الاتصال');
    await loadInitialState();
  });
}

document.addEventListener('DOMContentLoaded', () => {
  initTheme();
  initThreads();
  setThreadSelectHandler((thread) => {
    switchView('chat');
    renderWelcomeAndHistory(thread?.messages || []);
  });
  renderThreadsSidebar();
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      switchView(btn.dataset.nav);
    });
  });
  document.getElementById('menu-btn')?.addEventListener('click', toggleDrawer);
  document.getElementById('collapse-sidebar-btn')?.addEventListener('click', toggleDrawer);
  document.getElementById('drawer-backdrop')?.addEventListener('click', closeDrawer);

  bindChatComposer();
  bindDashboardForms();
  bindSettingsForm();
  initVoiceButton(document.getElementById('voice-btn'), document.getElementById('chat-input'));
  loadInitialState();
});
