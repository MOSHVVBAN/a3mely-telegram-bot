// DOM event bindings (dock controls, attach menu, drawer toggles, keyboard nav, end-call modal)
// extracted from `room.js` to keep every Study Room module strictly < 500 lines.
import { showToast } from '../ui.js';
import { ICONS } from './room-template.js';

export function bindStudyRoomEvents(el, ctx) {
  el.querySelectorAll('.sr-side-tab').forEach((tab) => {
    tab.addEventListener('click', () => ctx.switchSideTab(tab.dataset.tab));
  });
  el.querySelector('#sr-wb-clear')?.addEventListener('click', () => ctx.getWhiteboard()?.clear());

  el.querySelector('#sr-mic-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const nextMuted = await ctx.toggleMuted();
      btn.classList.toggle('muted', nextMuted);
      btn.innerHTML = nextMuted ? ICONS.micOff : ICONS.mic;
      btn.title = nextMuted ? 'تشغيل المايك' : 'كتم المايك';
      el.querySelector('#sr-student-tile')?.classList.toggle('is-muted', nextMuted);
      if (nextMuted) {
        ctx.clearUserSpeakingUi();
        el.querySelector('#sr-student-tile')?.classList.remove('speaking');
        const sAv = el.querySelector('#sr-student-avatar');
        if (sAv) sAv.style.transform = 'scale(1)';
      }
      ctx.touchIdle();
    } finally {
      btn.disabled = false;
    }
  });

  el.querySelector('#sr-cam-btn')?.addEventListener('click', async () => {
    ctx.touchIdle();
    if (ctx.getActivePresentation() === 'camera') { ctx.closePresentation(); return; }
    try {
      ctx.preparePresentationSlot('camera', 'كاميرا الكشكول المباشرة');
      await ctx.getCameraFeed()?.start();
      ctx.sendWs({ type: 'text', text: '[الطالب فتح الكاميرا على الكشكول/الورقة — بص على الصورة وراجع معاه خطوة بخطوة]' });
    } catch (err) {
      ctx.closePresentation();
      showToast(err?.message || 'تعذر تشغيل الكاميرا');
    }
  });

  if (!navigator.mediaDevices?.getDisplayMedia) {
    el.querySelector('#sr-screen-btn')?.style.setProperty('display', 'none', 'important');
    el.querySelector('#sr-quick-screen')?.style.setProperty('display', 'none', 'important');
  }
  el.querySelector('#sr-screen-btn')?.addEventListener('click', async () => {
    ctx.touchIdle();
    if (ctx.getActivePresentation() === 'screen') { ctx.closePresentation({ notify: true }); return; }
    try {
      ctx.preparePresentationSlot('screen', 'مشاركة الشاشة نشطة');
      if (!(await ctx.getBoardCtrl()?.toggleScreenShare())) { ctx.closePresentation(); return; }
      ctx.sendWs({
        type: 'text',
        text: '[الطالب بدأ مشاركة الشاشة الآن — بص على المحتوى الظاهر قدامك واشرحه له بوضوح واكتب القواعد أو المعادلات المهمة في write_whiteboard]',
      });
    } catch (err) {
      ctx.closePresentation();
      showToast(err?.message || 'تعذر مشاركة الشاشة');
    }
  });

  const fileInput = el.querySelector('#sr-file-input');
  const attachMenu = el.querySelector('#sr-attach-menu');
  const fileImg = el.querySelector('#sr-file-img');
  const fileCam = el.querySelector('#sr-file-cam');
  const filePdf = el.querySelector('#sr-file-pdf');
  const handleSelectedFile = async (file) => {
    if (!file) return;
    ctx.touchIdle();
    if (file.type === 'application/pdf' || /\.pdf$/i.test(file.name || '')) {
      ctx.preparePresentationSlot('pdf', file.name || 'ملف المحاضرة');
      try {
        showToast('جاري فتح ملف المحاضرة...');
        await ctx.getPdfViewer()?.openFile(file);
      } catch (err) {
        showToast(err?.message || 'تعذر فتح ملف PDF');
        ctx.closePresentation();
      }
    } else {
      ctx.preparePresentationSlot('image', file.name || 'صورة المحاضرة');
      const ok = await ctx.getBoardCtrl()?.showImageFile(file);
      if (ok) {
        ctx.sendWs({
          type: 'text',
          text: `[الطالب رفع صورة محاضرة "${file.name || 'slide'}" — بص عليها واشرحها له بوضوح]`,
        });
      }
    }
  };
  el.querySelector('#sr-upload-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    ctx.touchIdle();
    if (attachMenu) attachMenu.hidden = !attachMenu.hidden;
  });
  attachMenu?.addEventListener('click', (e) => {
    const pick = e.target.closest('button')?.dataset?.pick;
    if (!pick) return;
    attachMenu.hidden = true;
    if (pick === 'cam') fileCam?.click();
    else if (pick === 'img') fileImg?.click();
    else if (pick === 'pdf') filePdf?.click();
  });
  el.addEventListener('click', (e) => {
    if (attachMenu && !attachMenu.hidden && !e.target.closest('#sr-attach-menu, #sr-upload-btn')) attachMenu.hidden = true;
  });
  [fileInput, fileImg, fileCam, filePdf].forEach((inp) => {
    inp?.addEventListener('change', async () => {
      const f = inp.files?.[0];
      inp.value = '';
      await handleSelectedFile(f);
    });
  });

  const sidePanel = el.querySelector('#sr-side-panel');
  const chatBtn = el.querySelector('#sr-chat-btn');
  const wbBtn = el.querySelector('#sr-wb-btn');
  chatBtn?.addEventListener('click', () => {
    const same = sidePanel?.classList.contains('open') && el.querySelector('.sr-side-tab[data-tab="chat"]')?.classList.contains('active');
    if (same) { sidePanel?.classList.remove('open'); chatBtn?.classList.remove('active'); return; }
    sidePanel?.classList.add('open');
    ctx.switchSideTab('chat');
    chatBtn?.classList.add('active');
    wbBtn?.classList.remove('active');
  });
  wbBtn?.addEventListener('click', () => {
    const same = sidePanel?.classList.contains('open') && el.querySelector('.sr-side-tab[data-tab="whiteboard"]')?.classList.contains('active');
    if (same) { sidePanel?.classList.remove('open'); wbBtn?.classList.remove('active'); return; }
    sidePanel?.classList.add('open');
    ctx.switchSideTab('whiteboard');
    wbBtn?.classList.add('active');
    chatBtn?.classList.remove('active');
  });
  const expandBtn = el.querySelector('#sr-present-expand');
  expandBtn?.addEventListener('click', () => {
    const stage = el.querySelector('#sr-stage');
    if (!stage) return;
    const expanded = stage.classList.toggle('is-expanded');
    expandBtn.textContent = expanded ? 'تصغير العرض ⤡' : 'تكبير العرض ⤢';
    setTimeout(() => {
      const pdf = ctx.getPdfViewer();
      if (pdf?.isActive()) pdf.renderPage(pdf.pageNum, { notifyTutor: false });
    }, 60);
  });
  el.querySelector('#sr-present-close')?.addEventListener('click', () => ctx.closePresentation({ notify: true }));
  el.querySelector('#sr-quick-pdf')?.addEventListener('click', () => fileInput?.click());
  el.querySelector('#sr-quick-screen')?.addEventListener('click', () => el.querySelector('#sr-screen-btn')?.click());
  el.querySelector('#sr-side-close')?.addEventListener('click', () => {
    sidePanel?.classList.remove('open');
    chatBtn?.classList.remove('active');
    wbBtn?.classList.remove('active');
  });

  const keydownHandler = (e) => {
    const pdf = ctx.getPdfViewer();
    if (!pdf?.isActive() || (e.target && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName))) return;
    if (e.key === 'ArrowLeft') pdf.goNext();
    if (e.key === 'ArrowRight') pdf.goPrev();
  };
  document.addEventListener('keydown', keydownHandler);
  ctx.setKeydownHandler(keydownHandler);

  const sendText = () => {
    const input = el.querySelector('#sr-text-input');
    const val = (input?.value || '').trim();
    if (!val) return;
    input.value = '';
    ctx.onSendText(val);
  };
  el.querySelector('#sr-text-send')?.addEventListener('click', sendText);
  el.querySelector('#sr-text-input')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') sendText(); });

  el.querySelector('#sr-retry-btn')?.addEventListener('click', () => ctx.onRetry());
  el.querySelector('#sr-end-btn')?.addEventListener('click', () => {
    if (el.querySelector('.sr-confirm-backdrop')) return;
    const canRecap = Boolean(ctx.canGenerateRecap?.());
    const modal = document.createElement('div');
    modal.className = 'sr-confirm-backdrop';
    modal.innerHTML = canRecap
      ? `
      <div class="sr-confirm-card" role="dialog" aria-modal="true">
        <h4>إنهاء جلسة المذاكرة؟</h4>
        <p>تقدر تحفظ ملخص باللي اتشرح فعلاً أو تخرج فوراً بدون حفظ.</p>
        <div class="sr-confirm-actions" style="flex-wrap:wrap">
          <button type="button" class="sr-confirm-cancel">كمّل مذاكرة</button>
          <button type="button" class="sr-confirm-cancel" data-act="quick-exit">خروج بدون ملخص</button>
          <button type="button" class="sr-confirm-end">إنهاء وحفظ الملخص</button>
        </div>
      </div>`
      : `
      <div class="sr-confirm-card" role="dialog" aria-modal="true">
        <h4>إنهاء جلسة المذاكرة؟</h4>
        <p>لسه متشرحش محتوى كافي لحفظ ملخص — تحب تقفل الجلسة؟</p>
        <div class="sr-confirm-actions" style="flex-wrap:wrap">
          <button type="button" class="sr-confirm-cancel">كمّل مذاكرة</button>
          <button type="button" class="sr-confirm-cancel" data-act="quick-exit">إنهاء الجلسة</button>
        </div>
      </div>`;
    modal.querySelector('.sr-confirm-cancel:not([data-act])')?.addEventListener('click', () => modal.remove());
    modal.querySelector('[data-act="quick-exit"]')?.addEventListener('click', () => { modal.remove(); ctx.onQuickExit?.(); });
    modal.querySelector('.sr-confirm-end')?.addEventListener('click', () => { modal.remove(); ctx.onEndSession(); });
    modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });
    el.appendChild(modal);
  });
}

export function dispatchStudyServerMessage(msg, ctx) {
  if (msg.type === 'audio' && msg.data) {
    ctx.stopFallbackAudio();
    ctx.getAudioEngine()?.playPcmBase64(msg.data);
  } else if (msg.type === 'audio_mp3' && msg.data) {
    ctx.playFallbackMp3(msg.data, msg.mime || 'audio/mpeg');
  } else if (msg.type === 'laser' && msg.point) {
    if (ctx.hasMedia()) ctx.getLaserPointer()?.point(msg.point);
  } else if (msg.type === 'weak_point' && msg.concept) {
    showToast(`سجّلت للمراجعة الجاية: ${msg.concept}`);
  } else if (msg.type === 'mastered' && msg.concept) {
    showToast(`ممتاز! تم إتقان: ${msg.concept}`);
  } else if (msg.type === 'draw' && msg.annotation) {
    if (!ctx.hasMedia()) ctx.openBlankNotebookBoard();
    ctx.getCanvasBoard()?.animateAnnotation(msg.annotation);
  } else if (msg.type === 'pdf_nav') {
    ctx.getPdfViewer()?.navigate(msg.action, msg.page);
  } else if (msg.type === 'whiteboard' && msg.item) {
    ctx.onWhiteboardItem(msg.item);
  } else if (msg.type === 'user_text' && msg.text) {
    ctx.appendCaption('user', msg.text, true);
    ctx.getBoardCtrl()?.addTranscript('user', msg.text);
    ctx.touchIdle();
  } else if (msg.type === 'text' && msg.text) {
    ctx.appendCaption('tutor', msg.text, true);
    ctx.getBoardCtrl()?.addTranscript('tutor', msg.text);
  } else if (msg.type === 'transcript' && msg.text) {
    const role = msg.role === 'user' ? 'user' : 'tutor';
    ctx.appendCaption(role, msg.text, true);
    ctx.getBoardCtrl()?.addTranscript(role, msg.text);
    if (role === 'user') ctx.touchIdle();
  } else if (msg.type === 'interrupted') {
    ctx.stopFallbackAudio();
    ctx.getAudioEngine()?.interruptPlayback();
    ctx.setStatus('متصل الآن', 'live');
  } else if (msg.type === 'timeout') {
    showToast(msg.message || 'انتهى وقت الجلسة');
    ctx.onEndSession();
  } else if (msg.type === 'error') {
    ctx.setStatus(msg.message || 'انقطع الاتصال بغرفة المذاكرة', 'err');
  }
}
