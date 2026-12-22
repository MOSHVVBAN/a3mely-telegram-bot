// Browser SpeechRecognition (ar-EG) for instant Voice-First Arabic commands
import { showToast } from './ui.js';

let recognition = null;
let isRecording = false;

export function initVoiceButton(btnEl, inputEl) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR || !btnEl || !inputEl) {
    if (btnEl) btnEl.style.display = 'none';
    return;
  }

  recognition = new SR();
  recognition.lang = 'ar-EG';
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;

  recognition.onresult = (event) => {
    const transcript = event.results?.[0]?.[0]?.transcript || '';
    if (transcript) {
      inputEl.value = inputEl.value ? `${inputEl.value} ${transcript}` : transcript;
      inputEl.focus();
    }
  };

  recognition.onerror = () => {
    showToast('تعذّر التقاط الصوت — تأكد من إذن الميكروفون');
    stopUI(btnEl);
  };

  recognition.onend = () => stopUI(btnEl);

  btnEl.addEventListener('click', () => {
    if (isRecording) {
      recognition.stop();
      stopUI(btnEl);
    } else {
      isRecording = true;
      btnEl.classList.add('recording');
      showToast('🎙️ اتكلم دلوقتي...');
      try {
        recognition.start();
      } catch (_) {
        stopUI(btnEl);
      }
    }
  });
}

function stopUI(btnEl) {
  isRecording = false;
  btnEl.classList.remove('recording');
}
