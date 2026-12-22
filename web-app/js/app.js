// Main entrypoint wiring navigation, theme, 1-click Telegram link, voice, chat & dashboard
import { checkHealth, fetchCloudThreads, fetchDashboard, fetchSharedConversation, pollTelegramLink, shareConversation, startTelegramLink } from './api.js';
import { bindChatComposer, renderWelcomeAndHistory, setDynamicSuggestions } from './chat.js';
import { getUserName, isTelegramLinked, setTelegramLinked } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { getActiveThread, initThreads, mergeCloudThreads, renderThreadsSidebar, setThreadSelectHandler } from './threads.js';
import { closeDrawer, initTheme, setConnectionStatus, showToast, switchView, toggleDrawer } from './ui.js';
import { initVoiceButton } from './voice.js';

let linkPollTimer = null;

function syncUserBadge() {
  const linked = isTelegramLinked();
  const name = getUserName() || (linked ? 'حسابك' : 'حساب زائر');
  const initial = (name.trim()[0] || 'A').toUpperCase();
  const nameEl = document.getElementById('sidebar-user-name');
  const avEl = document.getElementById('user-avatar');
  const sNameEl = document.getElementById('settings-user-name');
  const sAvEl = document.getElementById('settings-avatar');
  const statusEl = document.getElementById('tg-link-status');
  const btnEl = document.getElementById('tg-link-btn');
  if (nameEl) nameEl.textContent = name;
  if (avEl) avEl.textContent = initial;
  if (sNameEl) sNameEl.textContent = name;
  if (sAvEl) sAvEl.textContent = initial;
  if (statusEl) {
    statusEl.textContent = linked ? 'متصل بتيليجرام' : 'غير مربوط';
    statusEl.classList.toggle('is-linked', linked);
  }
  if (btnEl) btnEl.textContent = linked ? 'إعادة الربط' : 'ربط تيليجرام';
}

async function loadInitialState() {
  syncUserBadge();
  const shareId = new URLSearchParams(window.location.search).get('share');
  if (shareId) {
    try {
      const shared = await fetchSharedConversation(shareId);
      if (shared?.ok && Array.isArray(shared.messages)) {
        renderWelcomeAndHistory(shared.messages);
        showToast(`عرض محادثة مشتركة: ${shared.title || ''}`);
        return;
      }
    } catch (_) {}
  }

  // Render cached local thread IMMEDIATELY so mobile UI opens with zero network wait
  const localThread = getActiveThread();
  if (localThread?.messages?.length) {
    renderWelcomeAndHistory(localThread.messages);
  } else {
    renderWelcomeAndHistory([]);
  }

  // Run health + dashboard + cloud threads sync in parallel in the background
  const [healthRes, dashRes, cloudRes] = await Promise.allSettled([
    checkHealth(),
    fetchDashboard(),
    fetchCloudThreads(),
  ]);
  if (healthRes.status === 'fulfilled') {
    setConnectionStatus(Boolean(healthRes.value?.ok));
  } else {
    setConnectionStatus(false);
  }

  if (dashRes.status === 'fulfilled' && dashRes.value?.ok) {
    const dash = dashRes.value;
    renderDashboardData(dash);
    if (dash.suggestions?.length) setDynamicSuggestions(dash.suggestions);
  }

  if (cloudRes.status === 'fulfilled' && cloudRes.value?.ok && Array.isArray(cloudRes.value.threads)) {
    mergeCloudThreads(cloudRes.value.threads);
    const updatedActive = getActiveThread();
    if (updatedActive?.messages?.length) {
      renderWelcomeAndHistory(updatedActive.messages);
    }
  }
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
            setTelegramLinked(p.user_id, p.user_name || 'حسابي', p.session_token || '');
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

  document.getElementById('settings-theme-btn')?.addEventListener('click', () => {
    document.getElementById('theme-toggle-btn')?.click();
  });

  document.getElementById('share-chat-btn')?.addEventListener('click', async () => {
    const cur = getActiveThread();
    if (!cur || !cur.messages?.length) {
      showToast('ابدأ محادثة أولاً لمشاركتها');
      return;
    }
    try {
      const res = await shareConversation({ title: cur.title || 'محادثة A3MELY', messages: cur.messages });
      if (res?.ok && res.share_id) {
        const shareUrl = `${window.location.origin}/?share=${res.share_id}`;
        await navigator.clipboard?.writeText(shareUrl);
        showToast('تم نسخ رابط مشاركة المحادثة');
      }
    } catch (_) {
      showToast('تعذّر إنشاء رابط المشاركة');
    }
  });

  bindChatComposer();
  bindDashboardForms();
  bindTelegramLink();
  initVoiceButton(document.getElementById('voice-btn'), document.getElementById('chat-input'));
  loadInitialState();
});
