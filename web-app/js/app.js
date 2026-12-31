// Main entrypoint wiring navigation, theme, 1-click Telegram link, voice, chat & dashboard
import {
  changeEmailPassword,
  checkHealth,
  fetchCloudThreads,
  fetchDashboard,
  fetchSharedConversation,
  loginWithEmail,
  pollTelegramLink,
  registerWithEmail,
  startTelegramLink,
  updateProfileName,
} from './api.js';
import { logoutCurrentAccount, openAuthModal, preloadGoogleAuthConfig } from './auth-modal.js';
import { bindChatComposer, renderWelcomeAndHistory, setDynamicSuggestions } from './chat.js';
import { getLinkedEmail, getUserName, isEmailLinked, isTelegramLinked, setEmailLinked, setTelegramLinked, setUserName, syncAccountIdentityFromServer } from './config.js';
import { bindDashboardForms, renderDashboardData } from './dashboard.js';
import { applySettingsTab, initWebDevicesSettings, syncDesktopAppAutoPair } from './devices.js';
import { initRouter, navigateTo, parseRoute, updateDocumentTitle } from './router.js';
import { initSearchModal } from './search-modal.js';
import { initLiveDevicePills } from './device-pills.js';
import {
  appendMessageToActiveThread,
  createNewThread,
  getActiveThread,
  getThreadById,
  initThreads,
  mergeCloudThreads,
  renderThreadsSidebar,
  selectThread,
  setActiveThreadTitle,
  setThreadSelectHandler,
  toggleShowArchived,
} from './threads.js';
import { bindShareAndExportMenu, renderPublicShareBanner } from './chat-share-export.js';
import { initProactiveFeatures, checkProactiveAlerts } from './proactive.js';
import { initTelemetryAndFlags } from './telemetry.js';
import { bindUserQuotaCard, loadUserQuotaCard, prefetchBillingPlans } from './quota-card.js';
import { refreshDynamicSuggestions } from './chat-suggestions.js';
import { closeDrawer, initTheme, setConnectionStatus, setTheme, showToast, switchView, toggleDrawer } from './ui.js';
import { formatClockTime } from './timefmt.js';
import { startAutoUpdateWatcher } from './updater.js';
import { initVoiceCallButton } from './call/voice-call.js';
import { closeStudyRoom, initStudyRoomButton, openStudyRoom } from './study/room.js';
import { initVoiceButton } from './voice.js';

let linkPollTimer = null;

function syncUserBadge() {
  const tgLinked = isTelegramLinked();
  const emailLinked = isEmailLinked();
  const linkedEmail = getLinkedEmail();
  const anyLinked = tgLinked || emailLinked;
  const name = anyLinked ? (getUserName() || 'حسابك') : 'سجّل دخولك في A3MELY';
  const initial = (anyLinked ? (name.trim()[0] || 'A') : 'A').toUpperCase();

  const nameEl = document.getElementById('sidebar-user-name');
  const avEl = document.getElementById('user-avatar');
  const userPill = document.getElementById('sidebar-user-pill') || nameEl?.closest('.user-pill');
  const sidebarLoginCta = document.getElementById('sidebar-login-cta');
  const settingsHeaderLoginBtn = document.getElementById('settings-header-login-btn');
  const editNameBtn = document.getElementById('edit-user-name-btn');
  const sNameEl = document.getElementById('settings-user-name');
  const sAvEl = document.getElementById('settings-avatar');
  const sBrandAvEl = document.getElementById('settings-brand-avatar');
  const syncBadge = document.getElementById('account-sync-badge');
  const syncDesc = document.getElementById('account-sync-desc');
  const tgStatus = document.getElementById('tg-link-status');
  const tgDesc = document.getElementById('tg-link-desc');
  const tgBtn = document.getElementById('tg-link-btn');
  const emailStatus = document.getElementById('email-link-status');
  const emailDesc = document.getElementById('email-link-desc');

  if (nameEl) nameEl.textContent = name;
  if (avEl) avEl.textContent = initial;
  if (userPill) userPill.style.display = anyLinked ? '' : 'none';
  if (sidebarLoginCta) sidebarLoginCta.style.display = anyLinked ? 'none' : 'inline-flex';
  if (settingsHeaderLoginBtn) settingsHeaderLoginBtn.style.display = anyLinked ? 'none' : 'inline-flex';
  if (editNameBtn) editNameBtn.style.display = anyLinked ? '' : 'none';
  if (sNameEl) sNameEl.textContent = name;
  if (sAvEl) {
    sAvEl.textContent = initial;
    sAvEl.style.display = anyLinked ? '' : 'none';
  }
  if (sBrandAvEl) sBrandAvEl.style.display = anyLinked ? 'none' : '';

  if (syncBadge) {
    syncBadge.style.display = anyLinked ? '' : 'none';
    syncBadge.textContent = 'الحساب متزامن';
    syncBadge.classList.toggle('is-linked', anyLinked);
  }
  if (syncDesc) {
    syncDesc.textContent = anyLinked
      ? 'محادثاتك ومهامك ومراقباتك متزامنة تلقائياً بين أجهزتك.'
      : 'احفظ محادثاتك واربط أجهزتك عبر Google أو البريد الإلكتروني.';
  }
  if (tgStatus) {
    tgStatus.textContent = tgLinked ? 'متصل' : 'غير مربوط';
    tgStatus.classList.toggle('is-linked', tgLinked);
  }
  if (tgDesc) {
    tgDesc.textContent = tgLinked
      ? 'مربوط بحسابك ومتزامن تلقائياً على كل أجهزتك'
      : 'مزامنة فورية مع بوت اعملي على تيليجرام';
  }
  if (tgBtn) {
    tgBtn.style.display = tgLinked ? 'none' : '';
    tgBtn.textContent = 'ربط تيليجرام';
  }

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
  const changePassBtn = document.getElementById('change-pass-toggle-btn');
  const changePassForm = document.getElementById('change-pass-form');
  const logoutBtn = document.getElementById('account-logout-btn');
  if (emailForm) emailForm.style.display = emailLinked ? 'none' : '';
  if (changePassBtn) changePassBtn.style.display = emailLinked ? '' : 'none';
  if (changePassForm && !emailLinked) changePassForm.style.display = 'none';
  if (logoutBtn) logoutBtn.style.display = (emailLinked || tgLinked) ? '' : 'none';
}

function bindEmailAuthAndPrefs() {
  let mode = 'login';
  const form = document.getElementById('email-auth-form');
  const nameInput = document.getElementById('auth-name-input');
  const passInput = document.getElementById('auth-pass-input');
  const submitBtn = document.getElementById('auth-submit-btn');
  const feedbackEl = document.getElementById('email-auth-feedback');
  const changePassBtn = document.getElementById('change-pass-toggle-btn');
  const changePassForm = document.getElementById('change-pass-form');
  const cpSubmitBtn = document.getElementById('cp-submit-btn');
  const cpFeedback = document.getElementById('cp-feedback');
  document.getElementById('account-logout-btn')?.addEventListener('click', () => logoutCurrentAccount());

  changePassBtn?.addEventListener('click', () => {
    if (!changePassForm) return;
    const isHidden = changePassForm.style.display === 'none';
    changePassForm.style.display = isHidden ? '' : 'none';
    if (cpFeedback) cpFeedback.textContent = '';
  });

  changePassForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const curInp = document.getElementById('cp-current-input');
    const newInp = document.getElementById('cp-new-input');
    const currentPassword = curInp?.value || '';
    const newPassword = newInp?.value || '';
    if (!currentPassword || newPassword.length < 8) {
      if (cpFeedback) cpFeedback.textContent = 'كلمة المرور الجديدة يجب أن تكون 8 أحرف على الأقل وتحتوي على حروف وأرقام';
      return;
    }
    if (cpSubmitBtn) cpSubmitBtn.disabled = true;
    if (cpFeedback) cpFeedback.textContent = 'جاري التحديث...';
    try {
      const res = await changeEmailPassword({ currentPassword, newPassword });
      if (res?.ok) {
        if (curInp) curInp.value = '';
        if (newInp) newInp.value = '';
        if (cpFeedback) cpFeedback.textContent = 'تم تغيير كلمة المرور ✓';
        showToast('تم تغيير كلمة المرور بنجاح');
        setTimeout(() => {
          if (changePassForm) changePassForm.style.display = 'none';
        }, 900);
      }
    } catch (err) {
      if (cpFeedback) cpFeedback.textContent = err?.message || 'تعذّر تغيير كلمة المرور';
    } finally {
      if (cpSubmitBtn) cpSubmitBtn.disabled = false;
    }
  });

  document.querySelectorAll('[data-auth-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      mode = btn.dataset.authMode || 'register';
      document.querySelectorAll('[data-auth-mode]').forEach((b) => b.classList.toggle('active', b === btn));
      if (nameInput) nameInput.style.display = mode === 'login' ? 'none' : '';
      if (passInput) {
        passInput.minLength = mode === 'login' ? 1 : 8;
        passInput.placeholder = mode === 'login' ? 'كلمة المرور' : 'كلمة المرور (8 أحرف على الأقل: حروف وأرقام)';
      }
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
        setEmailLinked(res.user_id, res.user_name || userName || email.split('@')[0], res.email || email, res.session_token, {
          telegramLinked: Boolean(res.telegram_linked),
          clearGuestThreads: mode === 'login',
        });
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

  document.querySelectorAll('[data-theme-choice]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setTheme(btn.dataset.themeChoice || 'light');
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
      document.querySelectorAll('.msg-time-label[data-ts]').forEach((el) => {
        const d = new Date(Number(el.dataset.ts));
        if (!Number.isNaN(d.getTime())) {
          el.textContent = formatClockTime(d.getHours(), d.getMinutes());
        }
      });
      showToast('تم تحديث نظام الوقت');
    });
  });
}

async function loadInitialState() {
  initThreads();
  renderThreadsSidebar();
  syncUserBadge();
  bindUserQuotaCard();
  const route = parseRoute();
  const shareId = route.name === 'share' ? route.shareId : '';
  window.__a3melyPendingShareFork = null;
  if (shareId) {
    try {
      const shared = await fetchSharedConversation(shareId);
      if (shared?.ok && Array.isArray(shared.messages)) {
        updateDocumentTitle(route, shared.title || '');
        const forkSharedIntoThread = (s, { focusInput = true, toast = true } = {}) => {
          window.__a3melyPendingShareFork = null;
          document.querySelector('.public-share-banner')?.remove();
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
          navigateTo(cur ? { name: 'chat', threadId: cur.id } : '/', { replace: true, title: cur?.title || '' });
          if (toast) showToast('تم حفظ المحادثة في محادثاتك — تقدر تكمّل عليها دلوقتي');
          if (focusInput) document.getElementById('chat-input')?.focus();
        };

        renderWelcomeAndHistory(shared.messages);
        window.__a3melyPendingShareFork = () => forkSharedIntoThread(shared, { focusInput: false, toast: false });
        renderPublicShareBanner(shared, {
          onForkThread: (s) => forkSharedIntoThread(s, { focusInput: true, toast: true }),
          onStartFresh: () => {
            window.__a3melyPendingShareFork = null;
            navigateTo('/', { replace: true });
            createNewThread();
            renderWelcomeAndHistory([]);
            document.getElementById('chat-input')?.focus();
          },
        });
        return;
      }
      showToast('تعذّر تحميل المحادثة المشتركة — قد يكون الرابط غير صالح');
      navigateTo('/', { replace: true });
    } catch (_) {
      showToast('تعذّر تحميل المحادثة المشتركة — تأكد من الرابط أو الاتصال');
      navigateTo('/', { replace: true });
    }
  }

  let pendingMissingThreadId = '';
  if (route.name === 'settings') {
    switchView('settings');
    applySettingsTab(route.tab || 'general');
    updateDocumentTitle(route);
  } else if (route.name === 'chat' && route.threadId) {
    switchView('chat');
    const found = getThreadById(route.threadId);
    if (found) {
      selectThread(found.id);
      updateDocumentTitle(route, found.title);
    } else {
      pendingMissingThreadId = route.threadId;
      renderWelcomeAndHistory([]);
    }
  } else if (route.name === 'study') {
    switchView('chat');
    renderWelcomeAndHistory([]);
    updateDocumentTitle(route);
    setTimeout(() => openStudyRoom(), 80);
  } else {
    switchView('chat');
    createNewThread();
    renderWelcomeAndHistory([]);
    updateDocumentTitle({ name: 'home' });
  }

  // Run ALL independent startup network calls in parallel (Zero-Lag Startup)
  const [healthRes, dashRes, cloudRes] = await Promise.allSettled([
    checkHealth(),
    fetchDashboard(),
    fetchCloudThreads(),
    loadUserQuotaCard(),
    prefetchBillingPlans(),
    refreshDynamicSuggestions(),
    preloadGoogleAuthConfig(),
  ]);
  if (healthRes.status === 'fulfilled') {
    setConnectionStatus(Boolean(healthRes.value?.ok));
  } else {
    setConnectionStatus(false);
  }

  if (dashRes.status === 'fulfilled' && dashRes.value?.ok) {
    const dash = dashRes.value;
    if (dash.account) {
      syncAccountIdentityFromServer(dash.account);
      syncUserBadge();
    }
    renderDashboardData(dash);
    if (dash.suggestions?.length) setDynamicSuggestions(dash.suggestions);
  }

  if (cloudRes.status === 'fulfilled' && cloudRes.value?.ok && Array.isArray(cloudRes.value.threads)) {
    const { activeUpdated } = mergeCloudThreads(cloudRes.value.threads, {
      pushLocalOnly: true,
      deletedIds: cloudRes.value.deleted_ids || [],
    });
    if (pendingMissingThreadId) {
      const synced = getThreadById(pendingMissingThreadId);
      if (synced) {
        selectThread(synced.id);
        updateDocumentTitle({ name: 'chat', threadId: synced.id }, synced.title);
      } else {
        navigateTo('/', { replace: true });
        createNewThread();
        renderWelcomeAndHistory([]);
      }
      pendingMissingThreadId = '';
    } else if (activeUpdated) {
      const updatedActive = getActiveThread();
      renderWelcomeAndHistory(updatedActive?.messages || []);
    }
  } else if (pendingMissingThreadId) {
    navigateTo('/', { replace: true });
    createNewThread();
    renderWelcomeAndHistory([]);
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
          if (p?.error) {
            clearInterval(linkPollTimer);
            btn.disabled = false;
            if (statusEl) statusEl.textContent = 'غير مربوط';
            showToast(p.error);
            return;
          }
          if (p?.linked && p.user_id) {
            clearInterval(linkPollTimer);
            setTelegramLinked(p.user_id, p.user_name || 'حسابي', p.session_token || '', {
              email: typeof p.email === 'string' ? p.email : undefined,
            });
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
    window.__a3melyPendingShareFork = null;
    switchView('chat');
    renderWelcomeAndHistory(thread?.messages || []);
    if (thread?.id) {
      navigateTo({ name: 'chat', threadId: thread.id }, { title: thread.title });
    } else {
      navigateTo('/');
    }
  });
  initRouter((route) => {
    if (document.getElementById('study-room-overlay') && route.name !== 'study') {
      closeStudyRoom();
    }
    if (route.name === 'settings') {
      switchView('settings');
      applySettingsTab(route.tab || 'general');
      loadUserQuotaCard();
    } else if (route.name === 'study') {
      switchView('chat');
      openStudyRoom();
    } else if (route.name === 'chat' && route.threadId) {
      const found = getThreadById(route.threadId);
      if (found) {
        switchView('chat');
        selectThread(found.id);
        updateDocumentTitle(route, found.title);
      } else {
        navigateTo('/', { replace: true });
        createNewThread();
        switchView('chat');
        renderWelcomeAndHistory([]);
      }
    } else if (route.name === 'share' && route.shareId) {
      loadInitialState();
    } else {
      createNewThread();
      switchView('chat');
      renderWelcomeAndHistory([]);
    }
  });
  window.addEventListener('a3mely:study-open', () => {
    if (parseRoute().name !== 'study') navigateTo('/study');
  });
  window.addEventListener('a3mely:study-close', () => {
    if (parseRoute().name === 'study') {
      const cur = getActiveThread();
      navigateTo(cur?.id ? { name: 'chat', threadId: cur.id } : '/', { replace: true, title: cur?.title || '' });
    }
  });
  window.addEventListener('a3mely:session-expired', () => {
    showToast('انتهت صلاحية جلستك — يرجى إعادة تسجيل الدخول');
    if (!document.getElementById('a3mely-auth-modal')) {
      openAuthModal('login', {
        onSuccess: () => loadInitialState(),
        onTelegram: () => {
          switchView('settings');
          document.getElementById('tg-link-btn')?.click();
        },
      });
    }
  });
  renderThreadsSidebar();
  document.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      if (btn.classList.contains('user-pill') && !isEmailLinked() && !isTelegramLinked()) {
        openAuthModal('login', {
          onSuccess: () => loadInitialState(),
          onTelegram: () => {
            switchView('settings');
            document.getElementById('tg-link-btn')?.click();
          },
        });
        return;
      }
      switchView(btn.dataset.nav);
      if (btn.dataset.nav === 'settings') {
        navigateTo('/settings');
        applySettingsTab('general');
        loadUserQuotaCard();
      } else {
        const cur = getActiveThread();
        navigateTo(cur?.id ? { name: 'chat', threadId: cur.id } : '/', { title: cur?.title || '' });
      }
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
          updateProfileName(clean).catch(() => {});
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

  const triggerAuthModal = (initialMode = 'login') => {
    openAuthModal(initialMode, {
      onSuccess: async () => {
        syncUserBadge();
        await loadInitialState();
      },
      onTelegram: () => {
        switchView('settings');
        document.getElementById('tg-link-btn')?.click();
      },
    });
  };
  document.getElementById('sidebar-login-cta')?.addEventListener('click', () => triggerAuthModal('login'));
  document.getElementById('settings-header-login-btn')?.addEventListener('click', () => triggerAuthModal('login'));
  document.getElementById('settings-google-btn')?.addEventListener('click', () => triggerAuthModal('login'));
  document.getElementById('settings-forgot-btn')?.addEventListener('click', () => triggerAuthModal('forgot'));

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
