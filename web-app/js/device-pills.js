// Live Header Device Status Pills (PC + Phone) & 1-Tap Quick Control Popover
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
  if (list.length < 4) {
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
  }
  setDynamicSuggestions(list);
}

function paintPills() {
  const pcPill = document.getElementById('hdr-pc-pill');
  const phPill = document.getElementById('hdr-phone-pill');
  if (pcPill) {
    pcPill.classList.toggle('is-online', Boolean(deviceState.pcOnline));
    pcPill.title = deviceState.pcOnline
      ? `${deviceState.pcName} — متصل (اضغط للتحكم السريع)`
      : 'الكمبيوتر — غير متصل (اضغط للإعدادات)';
  }
  if (phPill) {
    phPill.classList.toggle('is-online', Boolean(deviceState.phoneOnline));
    phPill.title = deviceState.phoneOnline
      ? `${deviceState.phoneName} — متصل (اضغط للتحكم السريع)`
      : 'الموبايل — غير متصل (اضغط للإعدادات)';
  }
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

function openQuickPopover(kind, anchorEl) {
  if (activePopover && activePopover.dataset.kind === kind) {
    closePopover();
    return;
  }
  closePopover();

  const pop = document.createElement('div');
  pop.className = 'dev-quick-popover';
  pop.dataset.kind = kind;

  const isPc = kind === 'pc';
  const online = isPc ? deviceState.pcOnline : deviceState.phoneOnline;
  const title = isPc ? deviceState.pcName : deviceState.phoneName;

  const head = document.createElement('div');
  head.className = 'dev-qp-head';
  head.innerHTML = `<span class="dev-qp-dot ${online ? 'on' : ''}"></span><strong>${title}</strong><span class="dev-qp-state">${online ? 'متصل' : 'غير متصل'}</span>`;
  pop.appendChild(head);

  const actions = isPc
    ? [
        { label: 'كتم / تشغيل الصوت', run: () => runPcQuick('media_control', { command: 'mute' }, 'اكتم صوت الكمبيوتر') },
        { label: 'وضع التركيز (25 د)', run: () => runPcQuick('focus_mode', { enable: true, minutes: 25 }, 'شغل وضع التركيز على الكمبيوتر 25 دقيقة') },
        { label: 'لقطة شاشة للاب', run: () => { closePopover(); switchView('chat'); triggerSend('خد لقطة شاشة للكمبيوتر واشرحلي اللي مفتوح'); } },
        { label: 'حالة الجهاز (CPU / RAM)', run: () => runPcQuick('system_stats', {}, 'هات حالة الكمبيوتر والبطارية') },
      ]
    : [
        { label: 'وضع صامت / رنين', run: () => runPhoneQuick('ringer', { mode: 'vibrate' }, 'خلّي الموبايل هزاز') },
        { label: 'كشاف الموبايل', run: () => runPhoneQuick('flashlight', { on: true }, 'شغّل كشاف الموبايل') },
        { label: 'حالة البطارية والموبايل', run: () => runPhoneQuick('device_stats', {}, 'كام بطارية الموبايل دلوقتي؟') },
      ];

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

  const settingsBtn = document.createElement('button');
  settingsBtn.type = 'button';
  settingsBtn.className = 'dev-qp-btn dev-qp-foot';
  settingsBtn.textContent = 'إعدادات الأجهزة ↗';
  settingsBtn.onclick = () => {
    closePopover();
    switchView('settings');
    document.querySelector('.settings-tab-btn[data-stab="devices"]')?.click();
  };
  list.appendChild(settingsBtn);
  pop.appendChild(list);

  document.body.appendChild(pop);
  const rect = anchorEl.getBoundingClientRect();
  pop.style.top = `${Math.round(rect.bottom + 8)}px`;
  pop.style.left = `${Math.max(12, Math.min(window.innerWidth - 236, Math.round(rect.left - 90)))}px`;
  activePopover = pop;
}

export function initLiveDevicePills() {
  const pcPill = document.getElementById('hdr-pc-pill');
  const phPill = document.getElementById('hdr-phone-pill');
  if (!pcPill && !phPill) return;

  paintPills();
  updateHeroForDevices();

  pcPill?.addEventListener('click', (e) => {
    e.stopPropagation();
    openQuickPopover('pc', pcPill);
  });
  phPill?.addEventListener('click', (e) => {
    e.stopPropagation();
    openQuickPopover('phone', phPill);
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
    paintPills();
    updateHeroForDevices();
  });
}
