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
  const len = bin.length - (bin.length % 2);
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

export class StudyAudioEngine {
  constructor({ onPcmChunk, onLevel, onSpeakingChange, onSpeechEnd = null, silenceGate = true }) {
    this.onPcmChunk = onPcmChunk;
    this.onLevel = onLevel;
    this.onSpeakingChange = onSpeakingChange;
    this.onSpeechEnd = onSpeechEnd;
    this.silenceGate = silenceGate;

    this.inputCtx = null;
    this.outputCtx = null;
    this.micStream = null;
    this.processor = null;
    this.source = null;
    this.muted = false;

    this.nextPlayTime = 0;
    this.activeSources = new Set();
    this.speakingTimer = null;
    this.lastVoiceAt = 0;
    this.micStartedAt = 0;
    this.speechEndFired = false;
    this.destroyed = false;
  }

  async startMic() {
    if (this.destroyed) return;
    // Stop any previous leaked mic stream before opening a new one
    if (this.micStream) {
      try { this.micStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      this.micStream = null;
    }
    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
    } catch (_) {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    }
    // Race guard: if call closed while getUserMedia was pending, stop tracks IMMEDIATELY!
    if (this.destroyed) {
      try { stream?.getTracks().forEach((t) => t.stop()); } catch (_) {}
      return;
    }
    this.micStream = stream;
    this.micStream.getAudioTracks().forEach((t) => { t.enabled = !this.muted; });
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    try {
      this.inputCtx = new AudioCtx({ sampleRate: 16000 });
    } catch (_) {
      this.inputCtx = new AudioCtx();
    }
    try { await this.inputCtx.resume(); } catch (_) {}
    this.inputCtx.onstatechange = () => {
      if (!this.destroyed && !this.muted && this.inputCtx?.state === 'suspended') {
        this.inputCtx.resume().catch(() => {});
      }
    };
    this.micStartedAt = performance.now();
    if (this.destroyed) {
      this.destroy();
      return;
    }

    this.source = this.inputCtx.createMediaStreamSource(this.micStream);
    this.processor = this.inputCtx.createScriptProcessor(4096, 1, 1);

    this.processor.onaudioprocess = (e) => {
      if (this.muted) return;
      const raw = e.inputBuffer.getChannelData(0);
      const input = downsampleBuffer(raw, this.inputCtx?.sampleRate || 16000, 16000);
      let sum = 0;
      for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
      const rms = Math.sqrt(sum / Math.max(1, input.length));
      this.onLevel?.(rms, 'user');
      // Smart noise-floor squelch + clean digital silence tail:
      // Sends pure zeros right after speech stops so Gemini Live VAD triggers end-of-speech
      // immediately (~350ms) instead of hanging on ambient room hum, then idles cleanly.
      if (this.silenceGate) {
        const now = performance.now();
        const inWarmup = this.micStartedAt > 0 && (now - this.micStartedAt) < 1500;
        if (rms >= 0.0018 || inWarmup) {
          if (rms >= 0.0018) {
            this.lastVoiceAt = now;
            this.speechEndFired = false;
          }
        } else {
          const silentMs = now - this.lastVoiceAt;
          if (!this.lastVoiceAt || silentMs > 950) return;
          if (!this.speechEndFired && silentMs >= 350) {
            this.speechEndFired = true;
            this.onSpeechEnd?.(Math.round(silentMs));
          }
          const zeroPcm = new Int16Array(input.length);
          this.onPcmChunk?.(int16ToBase64(zeroPcm));
          return;
        }
      }
      const pcm = floatTo16BitPCM(input);
      this.onPcmChunk?.(int16ToBase64(pcm));
    };

    this.source.connect(this.processor);
    this.zeroGain = this.inputCtx.createGain();
    this.zeroGain.gain.value = 0;
    this.processor.connect(this.zeroGain);
    this.zeroGain.connect(this.inputCtx.destination);
  }

  unlockAudio() {
    try {
      this.ensureOutputCtx();
    } catch (_) {}
  }

  ensureOutputCtx() {
    if (!this.outputCtx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      try {
        this.outputCtx = new AudioCtx({ sampleRate: 24000 });
      } catch (_) {
        this.outputCtx = new AudioCtx();
      }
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
    if (!this.muted) this.ensureMicAlive().catch(() => {});
  }

  async ensureMicAlive() {
    if (this.destroyed || this.muted) return;
    try {
      if (this.inputCtx && this.inputCtx.state === 'suspended') {
        await this.inputCtx.resume();
      }
      const tracks = this.micStream?.getAudioTracks?.() || [];
      const hasLive = tracks.some((t) => t.readyState === 'live');
      if (!hasLive) {
        await this.startMic();
        return;
      }
      tracks.forEach((t) => { t.enabled = true; });
    } catch (_) {}
  }

  destroy() {
    this.destroyed = true;
    this.muted = true;
    this.interruptPlayback();
    try {
      if (this.processor) this.processor.onaudioprocess = null;
      this.processor?.disconnect();
      this.zeroGain?.disconnect();
    } catch (_) {}
    try {
      this.source?.disconnect();
    } catch (_) {}
    try {
      this.micStream?.getTracks().forEach((t) => {
        t.enabled = false;
        t.stop();
      });
    } catch (_) {}
    this.micStream = null;
    this.processor = null;
    this.source = null;
    this.zeroGain = null;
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
