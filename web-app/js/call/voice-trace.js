// End-to-End Latency Tracer for A3MELY Voice Call (Frontend).
// Generates a short trace_id per voice/text command, notifies the backend on speech-end,
// measures local device execution & audio playback start, and logs `[VOICE_TRACE]` to console.info.

function generateTraceId() {
  try {
    if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
      const buf = new Uint8Array(3);
      crypto.getRandomValues(buf);
      return Array.from(buf, (b) => b.toString(16).padStart(2, '0')).join('');
    }
  } catch (_) {}
  return Math.random().toString(16).slice(2, 8).padEnd(6, '0');
}

export class VoiceCallTracer {
  constructor(sendJson) {
    this._sendJson = sendJson;
    this._active = null;
    this._nativeLastVoiceAt = 0;
    this._nativeWasSpeaking = false;
    this._localStartedAt = new Map();
  }

  startTurn({ source = 'voice', vadMs = 0, notifyServer = true } = {}) {
    const traceId = generateTraceId();
    const now = performance.now();
    this._active = {
      traceId,
      source,
      vadMs: Math.max(0, Math.round(vadMs || 0)),
      tStart: now,
      tStt: 0,
      tLlm: 0,
      tDispatch: 0,
      tExecDone: 0,
      tTts: 0,
      deviceExecMs: 0,
      tools: [],
      logged: false,
    };
    if (notifyServer && typeof this._sendJson === 'function') {
      this._sendJson({
        type: 'trace_start',
        trace_id: traceId,
        vad_ms: this._active.vadMs,
        source,
        client_ts: Date.now(),
      });
    }
    return traceId;
  }

  getActiveTraceId() {
    return this._active?.traceId || '';
  }

  onNativeMicRms(rms) {
    const now = performance.now();
    if (rms >= 0.008) {
      this._nativeLastVoiceAt = now;
      this._nativeWasSpeaking = true;
      return;
    }
    if (this._nativeWasSpeaking && this._nativeLastVoiceAt > 0) {
      const silentMs = now - this._nativeLastVoiceAt;
      if (silentMs >= 350) {
        this._nativeWasSpeaking = false;
        this.startTurn({ source: 'voice', vadMs: silentMs, notifyServer: true });
      }
    }
  }

  onUserTranscript() {
    if (!this._active) this.startTurn({ source: 'voice', vadMs: 350, notifyServer: false });
    if (!this._active.tStt) this._active.tStt = performance.now();
  }

  onToolsRunning(names = []) {
    if (!this._active) this.startTurn({ source: 'voice', vadMs: 350, notifyServer: false });
    if (!this._active.tLlm) this._active.tLlm = performance.now();
    if (Array.isArray(names) && names.length) {
      this._active.tools = names.map((n) => String(n || '')).filter(Boolean);
    }
  }

  onLocalActionReceived(execId) {
    if (!this._active) this.startTurn({ source: 'voice', vadMs: 350, notifyServer: false });
    const now = performance.now();
    if (!this._active.tDispatch) this._active.tDispatch = now;
    if (execId) this._localStartedAt.set(execId, now);
  }

  onLocalActionFinished(execId) {
    const started = execId ? this._localStartedAt.get(execId) : 0;
    if (execId) this._localStartedAt.delete(execId);
    const execMs = started ? Math.max(0, Math.round(performance.now() - started)) : 0;
    if (this._active) {
      this._active.deviceExecMs = Math.max(this._active.deviceExecMs, execMs);
      this._active.tExecDone = performance.now();
    }
    return execMs;
  }

  onAudioOrReply() {
    if (this._active && !this._active.tTts) {
      this._active.tTts = performance.now();
    }
  }

  onServerSummary(msg) {
    const act = this._active;
    const tid = String(msg?.trace_id || act?.traceId || 'unknown');
    const vadMs = act ? act.vadMs : Number(msg?.vad_ms || 0);
    const clientTotalMs = act ? Math.max(0, Math.round(performance.now() - act.tStart)) + vadMs : Number(msg?.total_ms || 0);
    const metrics = {
      trace_id: tid,
      vad_ms: vadMs,
      upload_stt_ms: Number(msg?.upload_stt_ms || 0),
      llm_route_ms: Number(msg?.llm_route_ms || 0),
      device_dispatch_ms: Number(msg?.device_dispatch_ms || 0),
      device_exec_ms: Number(msg?.device_exec_ms || act?.deviceExecMs || 0),
      tts_ms: Number(msg?.tts_ms || 0),
      total_ms: Math.max(Number(msg?.total_ms || 0), clientTotalMs),
      tool: String(msg?.tool || (act?.tools?.join(',') || 'none')),
      transport: String(msg?.transport || 'server'),
    };
    console.info(
      `[VOICE_TRACE id=${metrics.trace_id}] vad=${metrics.vad_ms}ms | stt=${metrics.upload_stt_ms}ms | llm=${metrics.llm_route_ms}ms | dispatch=${metrics.device_dispatch_ms}ms | exec=${metrics.device_exec_ms}ms | tts=${metrics.tts_ms}ms | total=${metrics.total_ms}ms | tool=${metrics.tool} | transport=${metrics.transport}`,
      metrics,
    );
    if (act && (!msg?.trace_id || act.traceId === msg.trace_id)) {
      act.logged = true;
      this._active = null;
    }
  }

  onTurnCompleteFallback() {
    const act = this._active;
    if (!act || act.logged) return;
    if (!act.tStt && !act.tLlm && !act.tTts) return;
    const now = performance.now();
    const sttMs = act.tStt ? Math.max(0, Math.round(act.tStt - act.tStart)) : 0;
    const llmMs = act.tLlm ? Math.max(0, Math.round(act.tLlm - (act.tStt || act.tStart))) : 0;
    const dispatchMs = act.tDispatch ? Math.max(0, Math.round(act.tDispatch - (act.tLlm || act.tStart))) : 0;
    const ttsMs = act.tTts ? Math.max(0, Math.round(act.tTts - (act.tExecDone || act.tLlm || act.tStart))) : 0;
    const totalMs = Math.max(0, Math.round(now - act.tStart)) + act.vadMs;
    const metrics = {
      trace_id: act.traceId,
      vad_ms: act.vadMs,
      upload_stt_ms: sttMs,
      llm_route_ms: llmMs,
      device_dispatch_ms: dispatchMs,
      device_exec_ms: act.deviceExecMs,
      tts_ms: ttsMs,
      total_ms: totalMs,
      tool: act.tools.join(',') || 'none',
    };
    console.info(
      `[VOICE_TRACE id=${metrics.trace_id}] vad=${metrics.vad_ms}ms | stt=${metrics.upload_stt_ms}ms | llm=${metrics.llm_route_ms}ms | dispatch=${metrics.device_dispatch_ms}ms | exec=${metrics.device_exec_ms}ms | tts=${metrics.tts_ms}ms | total=${metrics.total_ms}ms | tool=${metrics.tool}`,
      metrics,
    );
    act.logged = true;
    this._active = null;
  }

  reset() {
    this._active = null;
    this._nativeLastVoiceAt = 0;
    this._nativeWasSpeaking = false;
    this._localStartedAt.clear();
  }
}
