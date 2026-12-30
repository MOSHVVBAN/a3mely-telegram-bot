// Single Unified Header Device Status Button + 1-Tap Quick Control Popover
import { runLocalPcAction, runLocalAndroidAction } from './devices.js';
import { setDynamicSuggestions, triggerSend } from './chat.js';
import { switchView, showToast } from './ui.js';

let deviceState = {
  pcOnline: Boolean(window.pywebview?.api?.execute_local_command),
  phoneOnline: Boolean(window.A3melyAndroid?.executeLocalAction),
  pcName: 'الكمبيوتر',
  phoneName: 'الموبايل',
  pcPaired: false,
  phonePaired: false,
};

let activePopover = null;

function closePopover() {
  if (activePopover) {
    activePopover.remove();
    activePopover = null;
  }
}

function updateHeroForDevices() {
  const list = [];
  if (deviceState.pcOnline) {
    list.push('خد لقطة شاشة للكمبيوتر واشرحلي اللي عليها');
    list.push('فعّل وضع التركيز على اللاب لمدة 25 دقيقة');
  }
  if (deviceState.phoneOnline) {
    list.push('افتح الواتساب على الموبايل وشوف آخر الرسايل');
  }
  const defaults = [
    'لخّصلي ملف أو محاضرة في نقاط واضحة',
    'ابحث عن أحدث أخبار الذكاء الاصطناعي اليوم',
    'اعملّي خطة مذاكرة منظمة ليومي',
    'اكتب صفحة HTML تفاعلية حديثة',
  ];
  for (const d of defaults) {
    if (list.length >= 4) break;
    list.push(d);
  }
  setDynamicSuggestions(list);
}

function paintPill() {
  const pill = document.getElementById('hdr-devices-pill');
  if (!pill) return;
  const anyOnline = Boolean(deviceState.pcOnline || deviceState.phoneOnline);
  pill.classList.toggle('is-online', anyOnline);
  const parts = [];
  if (deviceState.pcOnline) parts.push(`${deviceState.pcName} متصل`);
  if (deviceState.phoneOnline) parts.push(`${deviceState.phoneName} متصل`);
  pill.title = parts.length ? `${parts.join(' • ')} (اضغط للتحكم السريع)` : 'الأجهزة — اضغط للإعدادات';
}

async function runPcQuick(action, params, fallbackChatText) {
  closePopover();
  if (window.pywebview?.api?.execute_local_command) {
    const res = await runLocalPcAction(action, params);
    showToast(res?.message || (res?.ok ? 'تم التنفيذ ✅' : 'تعذر التنفيذ'));
    return;
  }
  if (fallbackChatText) {
    switchView('chat');
    triggerSend(fallbackChatText);
  }
}

async function runPhoneQuick(action, params, fallbackChatText) {
  closePopover();
  if (window.A3melyAndroid?.executeLocalAction) {
    const res = await runLocalAndroidAction(action, params);
    showToast(res?.message || (res?.ok ? 'تم التنفيذ ✅' : 'تعذر التنفيذ'));
    return;
  }
  if (fallbackChatText) {
    switchView('chat');
    triggerSend(fallbackChatText);
  }
}

function openUnifiedPopover(anchorEl) {
  if (activePopover) {
    closePopover();
    return;
  }
  const pop = document.createElement('div');
  pop.className = 'dev-quick-popover';

  const appendSection = (name, online, actions) => {
    const head = document.createElement('div');
    head.className = 'dev-qp-head';
    const dot = document.createElement('span');
    dot.className = `dev-qp-dot ${online ? 'on' : ''}`.trim();
    const strong = document.createElement('strong');
    strong.textContent = String(name || '');
    const state = document.createElement('span');
    state.className = 'dev-qp-state';
    state.textContent = online ? 'متصل' : 'غير متصل';
    head.append(dot, strong, state);
    pop.appendChild(head);
    const list = document.createElement('div');
    list.className = 'dev-qp-list';
    for (const act of actions) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dev-qp-btn';
      b.textContent = act.label;
      b.disabled = !online;
      b.onclick = act.run;
      list.appendChild(b);
    }
    pop.appendChild(list);
  };

  appendSection(deviceState.pcName, deviceState.pcOnline, [
    { label: 'كتم / تشغيل الصوت', run: () => runPcQuick('media_control', { command: 'mute' }, 'اكتم صوت الكمبيوتر') },
    { label: 'وضع التركيز (25 د)', run: () => runPcQuick('focus_mode', { enable: true, minutes: 25 }, 'شغل وضع التركيز على الكمبيوتر 25 دقيقة') },
    { label: 'لقطة شاشة للاب', run: () => { closePopover(); switchView('chat'); triggerSend('خد لقطة شاشة للكمبيوتر واشرحلي اللي مفتوح'); } },
  ]);

  appendSection(deviceState.phoneName, deviceState.phoneOnline, [
    { label: 'وضع هزاز / صامت', run: () => runPhoneQuick('ringer', { mode: 'vibrate' }, 'خلّي الموبايل هزاز') },
    { label: 'حالة البطارية والموبايل', run: () => runPhoneQuick('device_stats', {}, 'كام بطارية الموبايل دلوقتي؟') },
  ]);

  const settingsBtn = document.createElement('button');
  settingsBtn.type = 'button';
  settingsBtn.className = 'dev-qp-btn dev-qp-foot';
  settingsBtn.textContent = 'إعدادات الأجهزة ↗';
  settingsBtn.onclick = () => {
    closePopover();
    switchView('settings');
    document.querySelector('#settings-tabs [data-settings-tab="devices"]')?.click();
  };
  pop.appendChild(settingsBtn);

  document.body.appendChild(pop);
  const rect = anchorEl.getBoundingClientRect();
  pop.style.top = `${Math.round(rect.bottom + 8)}px`;
  pop.style.left = `${Math.max(12, Math.min(window.innerWidth - 236, Math.round(rect.left - 90)))}px`;
  activePopover = pop;
}

export function initLiveDevicePills() {
  const pill = document.getElementById('hdr-devices-pill');
  if (!pill) return;

  paintPill();
  updateHeroForDevices();

  pill.addEventListener('click', (e) => {
    e.stopPropagation();
    openUnifiedPopover(pill);
  });

  document.addEventListener('click', (e) => {
    if (activePopover && !activePopover.contains(e.target)) closePopover();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closePopover();
  });

  window.addEventListener('a3mely:devices-status', (ev) => {
    const d = ev?.detail || {};
    deviceState = {
      ...deviceState,
      pcOnline: Boolean(d.pcOnline),
      phoneOnline: Boolean(d.phoneOnline),
      pcName: d.pcName || 'الكمبيوتر',
      phoneName: d.phoneName || 'الموبايل',
      pcPaired: Boolean(d.pcPaired),
      phonePaired: Boolean(d.phonePaired),
    };
    paintPill();
    updateHeroForDevices();
  });
}
