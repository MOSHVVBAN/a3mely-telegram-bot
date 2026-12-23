// Bidirectional Web Audio engine for A3MELY Live Study Room.
// - Mic input: 16kHz Int16 PCM base64 chunks + live RMS level callback
// - Playback : 24kHz Int16 PCM gapless queue + instant interruptPlayback() for barge-in

function downsampleBuffer(float32Array, inputSampleRate, targetRate = 16000) {
  if (!inputSampleRate || inputSampleRate === targetRate) return float32Array;
  if (inputSampleRate < targetRate) return float32Array;
  const ratio = inputSampleRate / targetRate;
  const newLen = Math.round(float32Array.length / ratio);
  const out = new Float32Array(newLen);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < newLen) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < float32Array.length; i++) {
      accum += float32Array[i];
      count++;
    }
    out[offsetResult] = count > 0 ? accum / count : 0;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return out;
}

function floatTo16BitPCM(float32Array) {
  const out = new Int16Array(float32Array.length);
  for (let i = 0; i < float32Array.length; i++) {
    const s = Math.max(-1, Math.min(1, float32Array[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

function int16ToBase64(int16) {
  const bytes = new Uint8Array(int16.buffer);
  let binary = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

function base64ToInt16(b64) {
  const bin = atob(b64);
  const len = bin.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

export class StudyAudioEngine {
  constructor({ onPcmChunk, onLevel, onSpeakingChange }) {
    this.onPcmChunk = onPcmChunk;
    this.onLevel = onLevel;
    this.onSpeakingChange = onSpeakingChange;

    this.inputCtx = null;
    this.outputCtx = null;
    this.micStream = null;
    this.processor = null;
    this.source = null;
    this.hpFilter = null;
    this.muted = false;
    this.noiseFloor = 0.008;
    this.voiceOpenUntil = 0;

    this.nextPlayTime = 0;
    this.activeSources = new Set();
    this.speakingTimer = null;
  }

  async startMic() {
    this.micStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
    });
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    this.inputCtx = new AudioCtx({ sampleRate: 16000 });
    if (this.inputCtx.state === 'suspended') await this.inputCtx.resume();

    this.source = this.inputCtx.createMediaStreamSource(this.micStream);
    // Cut low-frequency fan/desk/breathing rumble so Gemini focuses on human voice
    this.hpFilter = this.inputCtx.createBiquadFilter();
    this.hpFilter.type = 'highpass';
    this.hpFilter.frequency.value = 110;
    this.hpFilter.Q.value = 0.7;

    this.processor = this.inputCtx.createScriptProcessor(4096, 1, 1);

    this.processor.onaudioprocess = (e) => {
      if (this.muted) return;
      const raw = e.inputBuffer.getChannelData(0);
      const input = downsampleBuffer(raw, this.inputCtx?.sampleRate || 16000, 16000);
      let sum = 0;
      for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
      const rms = Math.sqrt(sum / Math.max(1, input.length));

      // Adaptive noise floor + hang-time gate (keeps even soft normal voice, drops dead static)
      const now = performance.now();
      const gateThreshold = Math.max(0.006, this.noiseFloor * 1.8);
      const isVoice = rms >= gateThreshold;
      if (isVoice) {
        this.voiceOpenUntil = now + 400;
      } else if (now > this.voiceOpenUntil) {
        // Slowly adapt noise floor only during quiet ambient frames
        this.noiseFloor = this.noiseFloor * 0.94 + Math.min(rms, 0.015) * 0.06;
      }

      const gateOpen = isVoice || now <= this.voiceOpenUntil;
      this.onLevel?.(gateOpen ? rms : 0, 'user');
      if (!gateOpen) {
        // Send trailing silent PCM for ~1.5s after speech so Gemini's server-side VAD detects end-of-turn!
        if (now <= this.voiceOpenUntil + 1500) {
          const silence = new Int16Array(input.length);
          this.onPcmChunk?.(int16ToBase64(silence));
        }
        return;
      }

      const pcm = floatTo16BitPCM(input);
      this.onPcmChunk?.(int16ToBase64(pcm));
    };

    this.source.connect(this.hpFilter);
    this.hpFilter.connect(this.processor);
    this.processor.connect(this.inputCtx.destination);
  }

  ensureOutputCtx() {
    if (!this.outputCtx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.outputCtx = new AudioCtx({ sampleRate: 24000 });
    }
    if (this.outputCtx.state === 'suspended') this.outputCtx.resume();
    return this.outputCtx;
  }

  playPcmBase64(b64) {
    const ctx = this.ensureOutputCtx();
    const int16 = base64ToInt16(b64);
    if (!int16.length) return;

    const float32 = new Float32Array(int16.length);
    let sum = 0;
    for (let i = 0; i < int16.length; i++) {
      const v = int16[i] / 0x8000;
      float32[i] = v;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / float32.length);
    this.onLevel?.(rms, 'tutor');

    const buffer = ctx.createBuffer(1, float32.length, 24000);
    buffer.getChannelData(0).set(float32);

    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(ctx.destination);

    const now = ctx.currentTime;
    if (this.nextPlayTime < now) this.nextPlayTime = now + 0.04;
    src.start(this.nextPlayTime);
    this.nextPlayTime += buffer.duration;

    this.activeSources.add(src);
    this.onSpeakingChange?.(true);
    clearTimeout(this.speakingTimer);

    src.onended = () => {
      this.activeSources.delete(src);
      if (this.activeSources.size === 0) {
        this.speakingTimer = setTimeout(() => this.onSpeakingChange?.(false), 180);
      }
    };
  }

  interruptPlayback() {
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch (_) {}
    }
    this.activeSources.clear();
    this.nextPlayTime = 0;
    clearTimeout(this.speakingTimer);
    this.onSpeakingChange?.(false);
  }

  setMuted(flag) {
    this.muted = Boolean(flag);
    this.micStream?.getAudioTracks().forEach((t) => {
      t.enabled = !this.muted;
    });
  }

  destroy() {
    this.interruptPlayback();
    try {
      this.processor?.disconnect();
    } catch (_) {}
    try {
      this.hpFilter?.disconnect();
    } catch (_) {}
    try {
      this.source?.disconnect();
    } catch (_) {}
    this.hpFilter = null;
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.micStream = null;
    try {
      this.inputCtx?.close();
    } catch (_) {}
    try {
      this.outputCtx?.close();
    } catch (_) {}
    this.inputCtx = null;
    this.outputCtx = null;
  }
}
