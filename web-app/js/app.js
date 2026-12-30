// Main entrypoint wiring navigation, theme, 1-click Telegram link, voice, chat & dashboard
import {
  checkHealth,
  fetchCloudThreads,
  fetchDashboard,
  fetchSharedConversation,
  loginWithEmail,
  pollTelegramLink,
  registerWithEmail,
  startTelegramLink,
} from './api.js';
import { logoutCurrentAccount, openAuthModal } from './auth-modal.js';
import { bindChatComposer, renderWelcomeAndHistory, setDynamicSuggestions } from './chat.js';
import { getLinkedEmail, getUserName, isEmailLinked, isTelegramLinked, setEmailLinked, setTelegramLinked, setUserName } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { initWebDevicesSettings, syncDesktopAppAutoPair } from './devices.js';
import { initSearchModal } from './search-modal.js';
import { initLiveDevicePills } from './device-pills.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  getActiveThread,
  initThreads,
  mergeCloudThreads,
  renderThreadsSidebar,
  setActiveThreadTitle,
  setThreadSelectHandler,
  toggleShowArchived,
} from './threads.js';
import { bindShareAndExportMenu, renderPublicShareBanner } from './chat-share-export.js';
import { initProactiveFeatures, checkProactiveAlerts } from './proactive.js';
import { initTelemetryAndFlags, loadAdminTelemetryPanel } from './telemetry.js';
import { closeDrawer, initTheme, setConnectionStatus, showToast, switchView, toggleDrawer } from './ui.js';
import { startAutoUpdateWatcher } from './updater.js';
import { initVoiceCallButton } from './call/voice-call.js';
import { initStudyRoomButton } from './study/room.js';
import { initVoiceButton } from './voice.js';

let linkPollTimer = null;

function syncUserBadge() {
  const tgLinked = isTelegramLinked();
  const emailLinked = isEmailLinked();
  const linkedEmail = getLinkedEmail();
  const anyLinked = tgLinked || emailLinked;
  const name = getUserName() || (anyLinked ? 'حسابك' : 'حساب زائر');
  const initial = (name.trim()[0] || 'A').toUpperCase();

  const nameEl = document.getElementById('sidebar-user-name');
  const avEl = document.getElementById('user-avatar');
  const sNameEl = document.getElementById('settings-user-name');
  const sAvEl = document.getElementById('settings-avatar');
  const syncBadge = document.getElementById('account-sync-badge');
  const syncDesc = document.getElementById('account-sync-desc');
  const tgStatus = document.getElementById('tg-link-status');
  const tgDesc = document.getElementById('tg-link-desc');
  const tgBtn = document.getElementById('tg-link-btn');
  const emailStatus = document.getElementById('email-link-status');
  const emailDesc = document.getElementById('email-link-desc');

  if (nameEl) nameEl.textContent = name;
  if (avEl) avEl.textContent = initial;
  if (sNameEl) sNameEl.textContent = name;
  if (sAvEl) sAvEl.textContent = initial;

  if (syncBadge) {
    syncBadge.textContent = anyLinked ? 'الحساب متزامن' : 'حساب زائر';
    syncBadge.classList.toggle('is-linked', anyLinked);
  }
  if (syncDesc) {
    syncDesc.textContent = anyLinked
      ? 'محادثاتك ومهامك ومراقباتك متزامنة تلقائياً بين أجهزتك.'
      : 'اربط حسابك بتيليجرام أو البريد الإلكتروني لمزامنة محادثاتك بين اللاب والموبايل.';
  }
  if (tgStatus) {
    tgStatus.textContent = tgLinked ? 'متصل' : 'غير مربوط';
    tgStatus.classList.toggle('is-linked', tgLinked);
  }
  if (tgDesc) {
    tgDesc.textContent = tgLinked
      ? 'متزامن حالياً مع حسابك على تيليجرام'
      : 'مزامنة فورية مع بوت اعملي على تيليجرام';
  }
  if (tgBtn) tgBtn.textContent = tgLinked ? 'إعادة الربط' : 'ربط تيليجرام';

  if (emailStatus) {
    emailStatus.textContent = emailLinked ? 'متصل' : 'غير مربوط';
    emailStatus.classList.toggle('is-linked', emailLinked);
  }
  if (emailDesc) {
    emailDesc.textContent = emailLinked
      ? `مسجّل بالبريد: ${linkedEmail}`
      : 'سجّل دخولك أو أنشئ حساب جديد في ثواني';
  }
  const emailForm = document.getElementById('email-auth-form');
  const emailSwitchBtn = document.getElementById('email-switch-btn');
  const logoutBtn = document.getElementById('account-logout-btn');
  if (emailForm) emailForm.style.display = emailLinked ? 'none' : '';
  if (emailSwitchBtn) {
    emailSwitchBtn.style.display = emailLinked ? '' : 'none';
    emailSwitchBtn.textContent = 'تبديل الحساب';
  }
  if (logoutBtn) logoutBtn.style.display = (emailLinked || tgLinked) ? '' : 'none';
}

function bindEmailAuthAndPrefs() {
  let mode = 'login';
  const form = document.getElementById('email-auth-form');
  const nameInput = document.getElementById('auth-name-input');
  const submitBtn = document.getElementById('auth-submit-btn');
  const feedbackEl = document.getElementById('email-auth-feedback');
  const switchBtn = document.getElementById('email-switch-btn');
  document.getElementById('account-logout-btn')?.addEventListener('click', () => logoutCurrentAccount());

  // Clicking the sidebar user pill when guest opens the clean Email Login/Sign-up modal immediately
  document.querySelector('.sidebar-footer .user-pill')?.addEventListener('click', (e) => {
    if (!isEmailLinked() && !isTelegramLinked()) {
      e.preventDefault();
      e.stopImmediatePropagation();
      openAuthModal('login', {
        onSuccess: () => loadInitialState(),
        onTelegram: () => {
          switchView('settings');
          document.getElementById('tg-link-btn')?.click();
        },
      });
    }
  });

  switchBtn?.addEventListener('click', () => {
    if (!form) return;
    const isHidden = form.style.display === 'none';
    if (isHidden) {
      form.style.display = '';
      switchBtn.textContent = 'إخفاء';
      document.querySelector('[data-auth-mode="login"]')?.click();
    } else {
      form.style.display = 'none';
      switchBtn.textContent = 'تبديل الحساب';
    }
  });

  document.querySelectorAll('[data-auth-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      mode = btn.dataset.authMode || 'register';
      document.querySelectorAll('[data-auth-mode]').forEach((b) => b.classList.toggle('active', b === btn));
      if (nameInput) nameInput.style.display = mode === 'login' ? 'none' : '';
      if (submitBtn) submitBtn.textContent = mode === 'login' ? 'تسجيل الدخول' : 'حفظ وربط البريد';
      if (feedbackEl) feedbackEl.textContent = '';
    });
  });

  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = (document.getElementById('auth-email-input')?.value || '').trim();
    const password = document.getElementById('auth-pass-input')?.value || '';
    const userName = (nameInput?.value || '').trim();
    if (!email || !password) return;
    if (submitBtn) submitBtn.disabled = true;
    if (feedbackEl) feedbackEl.textContent = 'جاري التحقق...';
    try {
      const res =
        mode === 'login'
          ? await loginWithEmail({ email, password })
          : await registerWithEmail({ email, password, userName });
      if (res?.ok && res.session_token) {
        setEmailLinked(res.user_id, res.user_name || userName || email.split('@')[0], res.email || email, res.session_token);
        if (feedbackEl) feedbackEl.textContent = 'تم بنجاح ✓';
        document.getElementById('auth-pass-input').value = '';
        showToast(mode === 'login' ? 'تم تسجيل الدخول ومزامنة حسابك' : 'تم إنشاء حسابك بنجاح');
        await loadInitialState();
        syncDesktopAppAutoPair();
      }
    } catch (err) {
      if (feedbackEl) feedbackEl.textContent = err?.message || 'تحقق من البريد أو كلمة المرور وجرب تاني';
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });

  const syncThemeSeg = () => {
    const cur = document.documentElement.dataset.theme || 'light';
    document.querySelectorAll('[data-theme-choice]').forEach((b) =>
      b.classList.toggle('active', b.dataset.themeChoice === cur)
    );
  };
  syncThemeSeg();
  document.querySelectorAll('[data-theme-choice]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = btn.dataset.themeChoice || 'light';
      document.documentElement.dataset.theme = next;
      localStorage.setItem('a3mely_theme', next);
      syncThemeSeg();
    });
  });

  const syncClockSeg = () => {
    const cur = localStorage.getItem('a3mely_clock_mode') || 'auto';
    document.querySelectorAll('[data-clock-choice]').forEach((b) =>
      b.classList.toggle('active', b.dataset.clockChoice === cur)
    );
  };
  syncClockSeg();
  document.querySelectorAll('[data-clock-choice]').forEach((btn) => {
    btn.addEventListener('click', () => {
      localStorage.setItem('a3mely_clock_mode', btn.dataset.clockChoice || 'auto');
      syncClockSeg();
      showToast('تم تحديث نظام الوقت');
    });
  });
}

async function loadInitialState() {
  syncUserBadge();
  loadAdminTelemetryPanel();
  const shareId = new URLSearchParams(window.location.search).get('share');
  if (shareId) {
    try {
      const shared = await fetchSharedConversation(shareId);
      if (shared?.ok && Array.isArray(shared.messages)) {
        renderWelcomeAndHistory(shared.messages);
        renderPublicShareBanner(shared, {
          onForkThread: (s) => {
            createNewThread();
            (s.messages || []).forEach((m) => {
              appendMessageToActiveThread(m.role === 'user' ? 'user' : 'model', m.content || '', {
                images: m.images || [],
                files: m.files || [],
                polls: m.polls || [],
                cards: m.cards || [],
              });
            });
            if (s.title) setActiveThreadTitle(s.title);
            renderThreadsSidebar();
            const cur = getActiveThread();
            renderWelcomeAndHistory(cur?.messages || []);
            try { window.history.replaceState({}, '', '/'); } catch (_) {}
            showToast('تم حفظ المحادثة في محادثاتك — تقدر تكمّل عليها دلوقتي');
            document.getElementById('chat-input')?.focus();
          },
          onStartFresh: () => {
            try { window.history.replaceState({}, '', '/'); } catch (_) {}
            createNewThread();
            renderWelcomeAndHistory([]);
            document.getElementById('chat-input')?.focus();
          },
        });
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
    const { activeUpdated } = mergeCloudThreads(cloudRes.value.threads, {
      pushLocalOnly: true,
      deletedIds: cloudRes.value.deleted_ids || [],
    });
    if (activeUpdated) {
      const updatedActive = getActiveThread();
      renderWelcomeAndHistory(updatedActive?.messages || []);
    }
  }
}

let liveSyncTimer = null;
let liveSyncBusy = false;

async function pollLiveThreadSync() {
  if (liveSyncBusy) return;
  if (document.visibilityState !== 'visible') return;
  if (!isTelegramLinked() && !isEmailLinked()) return;
  // Never disturb an active edit box or an in-flight send/upload
  if (document.querySelector('.edit-box') || document.getElementById('send-btn')?.disabled) return;
  if (new URLSearchParams(window.location.search).get('share')) return;

  liveSyncBusy = true;
  try {
    const res = await fetchCloudThreads();
    if (res?.ok && Array.isArray(res.threads)) {
      const { activeUpdated } = mergeCloudThreads(res.threads, {
        pushLocalOnly: false,
        deletedIds: res.deleted_ids || [],
      });
      if (activeUpdated) {
        const updatedActive = getActiveThread();
        renderWelcomeAndHistory(updatedActive?.messages || []);
      }
    }
    checkProactiveAlerts();
  } catch (_) {
    // Ignore transient offline polls
  } finally {
    liveSyncBusy = false;
  }
}

function startLiveSyncLoop() {
  clearInterval(liveSyncTimer);
  // 15s background poll + instant sync on tab/app focus saves battery & mobile data
  liveSyncTimer = setInterval(pollLiveThreadSync, 15000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') pollLiveThreadSync();
  });
  window.addEventListener('focus', pollLiveThreadSync);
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
      if (window.pywebview?.api?.execute_local_command) {
        window.pywebview.api.execute_local_command('web_open', { url: res.telegram_url });
      } else {
        window.open(res.telegram_url, '_blank', 'noopener,noreferrer');
      }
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
  initSearchModal((chosen) => {
    renderWelcomeAndHistory(chosen?.messages || []);
    closeDrawer();
  });
  initLiveDevicePills();
  document.getElementById('toggle-archived-btn')?.addEventListener('click', () => {
    toggleShowArchived();
  });

  bindShareAndExportMenu();

  document.getElementById('edit-user-name-btn')?.addEventListener('click', () => {
    const h2 = document.getElementById('settings-user-name');
    if (!h2 || h2.dataset.editing === '1') return;
    h2.dataset.editing = '1';
    const current = getUserName() || '';
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.className = 'settings-name-input';
    inp.value = current;
    inp.maxLength = 36;
    inp.placeholder = 'اكتب اسمك...';
    let done = false;
    const finish = (commit) => {
      if (done) return;
      done = true;
      h2.dataset.editing = '0';
      if (commit) {
        const clean = inp.value.replace(/\s+/g, ' ').trim().slice(0, 36);
        if (clean) {
          setUserName(clean);
          syncUserBadge();
          const cur = getActiveThread();
          if (!cur?.messages?.length) renderWelcomeAndHistory([]);
          showToast('تم تحديث الاسم');
        }
      }
      inp.replaceWith(h2);
    };
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    inp.addEventListener('blur', () => finish(true));
    h2.replaceWith(inp);
    inp.focus();
    inp.select();
  });

  bindEmailAuthAndPrefs();
  bindChatComposer();
  bindDashboardForms();
  initWebDevicesSettings();
  bindTelegramLink();
  initVoiceButton(document.getElementById('voice-btn'), document.getElementById('chat-input'));
  initVoiceCallButton('open-voice-call-btn');
  initStudyRoomButton('open-study-room-btn');
  loadInitialState();
  initTelemetryAndFlags();
  initProactiveFeatures();
  startLiveSyncLoop();
  startAutoUpdateWatcher();
});
