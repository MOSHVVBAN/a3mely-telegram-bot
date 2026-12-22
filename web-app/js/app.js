// Main entrypoint wiring navigation, theme, 1-click Telegram link, voice, chat & dashboard
import { checkHealth, fetchDashboard, pollTelegramLink, startTelegramLink } from './api.js';
import { bindChatComposer, renderWelcomeAndHistory } from './chat.js';
import { getUserName, isTelegramLinked, setTelegramLinked } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { getActiveThread, initThreads, renderThreadsSidebar, setThreadSelectHandler } from './threads.js';
import { closeDrawer, initTheme, setConnectionStatus, showToast, switchView, toggleDrawer } from './ui.js';
import { initVoiceButton } from './voice.js';

let linkPollTimer = null;

function syncUserBadge() {
  const linked = isTelegramLinked();
  const name = getUserName() || (linked ? 'حسابك' : 'حساب زائر');
  const nameEl = document.getElementById('sidebar-user-name');
  const avEl = document.getElementById('user-avatar');
  const statusEl = document.getElementById('tg-link-status');
  const btnEl = document.getElementById('tg-link-btn');
  if (nameEl) nameEl.textContent = name;
  if (avEl) avEl.textContent = (name.trim()[0] || 'A').toUpperCase();
  if (statusEl) statusEl.textContent = linked ? `تم الربط بنجاح (${name})` : '';
  if (btnEl) btnEl.textContent = linked ? 'إعادة ربط حساب تيليجرام' : 'ربط حساب تيليجرام الآن';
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
    // Offline fallback
  }
  renderWelcomeAndHistory(getActiveThread()?.messages || []);
}

function bindTelegramLink() {
  const btn = document.getElementById('tg-link-btn');
  const statusEl = document.getElementById('tg-link-status');
  btn?.addEventListener('click', async () => {
    btn.disabled = true;
    if (statusEl) statusEl.textContent = 'جاري تجهيز رابط الربط...';
    try {
      const res = await startTelegramLink();
      if (!res?.ok || !res.telegram_url) throw new Error('failed');
      window.open(res.telegram_url, '_blank', 'noopener,noreferrer');
      if (statusEl) statusEl.textContent = 'اضغط Start في تيليجرام — جاري انتظار التأكيد...';

      clearInterval(linkPollTimer);
      let tries = 0;
      linkPollTimer = setInterval(async () => {
        tries += 1;
        if (tries > 120) {
          clearInterval(linkPollTimer);
          btn.disabled = false;
          if (statusEl) statusEl.textContent = 'انتهى وقت الانتظار — جرب تاني.';
          return;
        }
        try {
          const p = await pollTelegramLink(res.code);
          if (p?.linked && p.user_id) {
            clearInterval(linkPollTimer);
            setTelegramLinked(p.user_id, p.user_name || 'حسابي');
            btn.disabled = false;
            showToast(`تم ربط حساب ${p.user_name || 'تيليجرام'} بنجاح`);
            await loadInitialState();
          }
        } catch (_) {}
      }, 2000);
    } catch (_) {
      btn.disabled = false;
      if (statusEl) statusEl.textContent = 'تعذّر تجهيز رابط الربط حالياً.';
    }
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
  bindTelegramLink();
  initVoiceButton(document.getElementById('voice-btn'), document.getElementById('chat-input'));
  loadInitialState();
});
