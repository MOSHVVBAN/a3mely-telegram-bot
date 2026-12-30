// FIFO Chat Message Queue & On-Enter Busy Choice Controller
import { showToast } from './ui.js';

export function createChatQueue({ isSending, abortCurrent, onDispatch }) {
  const messageQueue = [];
  let pendingInterruptItem = null;
  let pendingChoiceItem = null;

  function hideQueueChoiceBar() {
    pendingChoiceItem = null;
    const bar = document.getElementById('queue-choice-bar');
    if (bar) bar.hidden = true;
  }

  function showQueueChoiceBar(item) {
    pendingChoiceItem = item;
    const bar = document.getElementById('queue-choice-bar');
    const lbl = document.getElementById('queue-choice-label');
    if (!bar) {
      enqueueItem(item.text, item.files);
      return;
    }
    const preview = (item.text || 'مرفق').slice(0, 38);
    if (lbl) lbl.textContent = `اعملي شغال حالياً — تحب تعمل إيه في «${preview}»؟`;
    bar.hidden = false;
  }

  function renderQueueTray() {
    const tray = document.getElementById('chat-queue-tray');
    if (!tray) return;
    if (!messageQueue.length) {
      tray.hidden = true;
      tray.innerHTML = '';
      return;
    }
    tray.hidden = false;
    tray.innerHTML = '';
    const head = document.createElement('div');
    head.className = 'queue-tray-head';
    head.textContent = `في الطابور (${messageQueue.length}) — هيتبعت بالترتيب أول ما يخلص`;
    tray.appendChild(head);

    messageQueue.forEach((item, i) => {
      const row = document.createElement('div');
      row.className = 'queue-item';
      const num = document.createElement('span');
      num.className = 'queue-num';
      num.textContent = String(i + 1);
      const txt = document.createElement('span');
      txt.className = 'queue-text';
      txt.textContent = item.text || (item.files?.length ? `[مرفق: ${item.files.map((f) => f.name).join(' + ')}]` : 'رسالة');

      const nowBtn = document.createElement('button');
      nowBtn.type = 'button';
      nowBtn.className = 'queue-item-btn is-now';
      nowBtn.textContent = 'وقّف وابعت دلوقتي';
      nowBtn.onclick = () => {
        const idx = messageQueue.findIndex((x) => x.id === item.id);
        if (idx >= 0) messageQueue.splice(idx, 1);
        renderQueueTray();
        interruptAndSendItem(item);
      };

      const rmBtn = document.createElement('button');
      rmBtn.type = 'button';
      rmBtn.className = 'queue-item-btn is-rm';
      rmBtn.title = 'إزالة من الطابور';
      rmBtn.textContent = '×';
      rmBtn.onclick = () => {
        const idx = messageQueue.findIndex((x) => x.id === item.id);
        if (idx >= 0) messageQueue.splice(idx, 1);
        renderQueueTray();
      };

      row.append(num, txt, nowBtn, rmBtn);
      tray.appendChild(row);
    });
  }

  function enqueueItem(text, files = []) {
    messageQueue.push({ id: `q_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, text, files });
    renderQueueTray();
    showToast(`أُضيفت للطابور (${messageQueue.length}) — تقدر توقّف وتبعتها فوراً في أي وقت`);
  }

  function interruptAndSendItem(item) {
    if (!item) return;
    if (isSending()) {
      pendingInterruptItem = item;
      abortCurrent();
      showToast('جاري إيقاف الرد الحالي وإرسال طلبك...');
      return;
    }
    onDispatch(item.text, item.files || []);
  }

  function drainIfReady() {
    if (isSending()) return;
    if (pendingChoiceItem) {
      const item = pendingChoiceItem;
      hideQueueChoiceBar();
      setTimeout(() => onDispatch(item.text, item.files || []), 60);
      return;
    }
    const next = pendingInterruptItem || messageQueue.shift() || null;
    pendingInterruptItem = null;
    renderQueueTray();
    if (next) {
      setTimeout(() => onDispatch(next.text, next.files || []), 60);
    }
  }

  function clearAll() {
    messageQueue.length = 0;
    pendingInterruptItem = null;
    hideQueueChoiceBar();
    renderQueueTray();
  }

  function bindChoiceControls(inputEl) {
    document.getElementById('queue-choice-wait')?.addEventListener('click', () => {
      const item = pendingChoiceItem;
      hideQueueChoiceBar();
      if (item) enqueueItem(item.text, item.files || []);
    });
    document.getElementById('queue-choice-now')?.addEventListener('click', () => {
      const item = pendingChoiceItem;
      hideQueueChoiceBar();
      if (item) interruptAndSendItem(item);
    });
    document.getElementById('queue-choice-cancel')?.addEventListener('click', () => {
      const item = pendingChoiceItem;
      hideQueueChoiceBar();
      if (item?.text && inputEl && !inputEl.value.trim()) {
        inputEl.value = item.text;
        inputEl.focus();
      }
    });
  }

  return {
    showQueueChoiceBar,
    hideQueueChoiceBar,
    enqueueItem,
    interruptAndSendItem,
    drainIfReady,
    clearAll,
    bindChoiceControls,
  };
}
