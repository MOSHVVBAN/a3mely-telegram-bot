use crate::logger::{log_info, log_warn};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    mpsc, Arc, Mutex,
};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

pub struct NativeMicState {
    stop_flag: Mutex<Option<Arc<AtomicBool>>>,
    muted: Arc<AtomicBool>,
}

impl Default for NativeMicState {
    fn default() -> Self {
        Self {
            stop_flag: Mutex::new(None),
            muted: Arc::new(AtomicBool::new(false)),
        }
    }
}

impl NativeMicState {
    pub fn start(&self, app: AppHandle) -> Result<String, String> {
        self.stop();
        self.muted.store(false, Ordering::SeqCst);

        let stop = Arc::new(AtomicBool::new(false));
        let stop_worker = stop.clone();
        let muted = self.muted.clone();
        match self.stop_flag.lock() {
            Ok(mut g) => *g = Some(stop),
            Err(p) => *p.into_inner() = Some(stop),
        }

        let (ready_tx, ready_rx) = mpsc::sync_channel::<Result<String, String>>(1);

        std::thread::spawn(move || {
            run_capture_supervisor(app, stop_worker, muted, ready_tx);
        });

        match ready_rx.recv_timeout(Duration::from_secs(4)) {
            Ok(res) => res,
            Err(_) => {
                self.stop();
                Err("انتهت مهلة تشغيل المايك".to_string())
            }
        }
    }

    pub fn stop(&self) {
        let prev = match self.stop_flag.lock() {
            Ok(mut g) => g.take(),
            Err(p) => p.into_inner().take(),
        };
        if let Some(flag) = prev {
            flag.store(true, Ordering::SeqCst);
        }
    }

    pub fn set_muted(&self, m: bool) {
        self.muted.store(m, Ordering::SeqCst);
    }
}

fn push_chunk_to_webview(app: &AppHandle, pcm_bytes: &[u8], rms: f32) {
    if pcm_bytes.is_empty() { return; }
    let safe_rms = if rms.is_finite() { rms.max(0.0) } else { 0.0 };
    let js = format!(
        "window.__a3melyOnNativeMic && window.__a3melyOnNativeMic({{b64:'{}',rms:{:.5}}});",
        STANDARD.encode(pcm_bytes), safe_rms
    );
    let app_ui = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(win) = app_ui.get_webview_window("main") { let _ = win.eval(&js); }
    });
}

fn push_mic_error_to_webview(app: &AppHandle, err_msg: &str) {
    let escaped = err_msg.replace('\\', "\\\\").replace('\'', "\\'");
    let js = format!("window.__a3melyOnNativeMic && window.__a3melyOnNativeMic({{err:'{}'}});", escaped);
    let app_ui = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(win) = app_ui.get_webview_window("main") { let _ = win.eval(&js); }
    });
}

struct AudioDsp { prev_x: f32, prev_y: f32, agc_gain: f32, noise_floor: f32 }

impl Default for AudioDsp {
    fn default() -> Self {
        Self { prev_x: 0.0, prev_y: 0.0, agc_gain: 1.8, noise_floor: 0.0025 }
    }
}

/// Mixes a multi-channel callback buffer to mono by evaluating channel energy across the ENTIRE chunk
/// (avoiding per-sample channel-switching distortion while rescuing stereo headsets with 1 silent channel).
fn mix_interleaved_chunk_to_mono<F>(
    interleaved: &[F],
    channels: usize,
    mut to_f32: impl FnMut(&F) -> f32,
    out_acc: &mut Vec<f32>,
) {
    let ch = channels.max(1);
    if interleaved.is_empty() {
        return;
    }
    if ch == 1 {
        for s in interleaved {
            let v = to_f32(s);
            out_acc.push(if v.is_finite() { v } else { 0.0 });
        }
        return;
    }

    let frames = interleaved.len() / ch;
    if frames == 0 {
        return;
    }
    let ch_cap = ch.min(8);
    let mut energy = [0.0_f64; 8];
    for frame in interleaved.chunks_exact(ch) {
        for c in 0..ch_cap {
            let v = to_f32(&frame[c]);
            if v.is_finite() {
                energy[c] += (v as f64) * (v as f64);
            }
        }
    }
    let mut max_rms = 0.0_f64;
    for c in 0..ch_cap {
        let r = (energy[c] / frames as f64).sqrt();
        if r > max_rms {
            max_rms = r;
        }
    }
    let mut active_mask = [false; 8];
    let mut active_count = 0usize;
    for c in 0..ch_cap {
        let r = (energy[c] / frames as f64).sqrt();
        if max_rms <= 1e-7 || r >= max_rms * 0.30 {
            active_mask[c] = true;
            active_count += 1;
        }
    }
    let denom = active_count.max(1) as f32;
    for frame in interleaved.chunks_exact(ch) {
        let mut sum = 0.0_f32;
        for c in 0..ch_cap {
            if active_mask[c] {
                let v = to_f32(&frame[c]);
                if v.is_finite() {
                    sum += v;
                }
            }
        }
        out_acc.push(sum / denom);
    }
}

/// Triangular low-pass anti-aliasing filter (equivalent to two cascaded box filters, -26dB sidelobe rejection)
/// applied prior to downsampling `src_rate` (48k/44.1k) -> `16kHz`.
fn lowpass_anti_alias(samples: &[f32], ratio: f64) -> Vec<f32> {
    if ratio <= 1.08 || samples.len() < 5 {
        return samples.to_vec();
    }
    let half_w = ((ratio * 0.55).ceil() as usize).clamp(1, 6);
    let mut out = Vec::with_capacity(samples.len());
    let n = samples.len();
    for i in 0..n {
        let lo = i.saturating_sub(half_w);
        let hi = (i + half_w).min(n - 1);
        let mut w_sum = 0.0_f32;
        let mut acc = 0.0_f32;
        for j in lo..=hi {
            let dist = i.abs_diff(j);
            let w = (half_w + 1 - dist) as f32;
            acc += samples[j] * w;
            w_sum += w;
        }
        out.push(if w_sum > 0.0 { acc / w_sum } else { samples[i] });
    }
    out
}

fn resample_and_encode(mono: &[f32], src_rate: u32, dsp: &mut AudioDsp) -> (Vec<u8>, f32) {
    let dst_rate: u32 = 16_000;
    if mono.is_empty() || src_rate == 0 {
        return (Vec::new(), 0.0);
    }

    // 1. DC-offset high-pass filter
    let mut dc_clean = Vec::with_capacity(mono.len());
    let mut raw_sq_sum = 0.0_f64;
    for &raw_s in mono {
        let x = if raw_s.is_finite() { raw_s } else { 0.0 };
        let y = x - dsp.prev_x + 0.995 * dsp.prev_y;
        dsp.prev_x = x;
        dsp.prev_y = if y.is_finite() { y } else { 0.0 };
        dc_clean.push(dsp.prev_y);
        raw_sq_sum += (dsp.prev_y as f64) * (dsp.prev_y as f64);
    }
    let raw_rms = (raw_sq_sum / dc_clean.len() as f64).sqrt() as f32;

    // 2. Speech-gated Auto-Gain Control (never amplifies silence/fan hiss into fake VAD speech!)
    if raw_rms.is_finite() {
        let speech_thresh = (dsp.noise_floor * 2.6).max(0.0045);
        if raw_rms >= speech_thresh {
            let target = (0.15 / raw_rms).clamp(1.0, 8.5);
            dsp.agc_gain = (dsp.agc_gain * 0.72 + target * 0.28).clamp(1.0, 8.5);
        } else {
            dsp.noise_floor = (dsp.noise_floor * 0.93 + raw_rms * 0.07).clamp(0.0008, 0.025);
            dsp.agc_gain = (dsp.agc_gain * 0.94 + 1.8 * 0.06).clamp(1.0, 8.5);
        }
    }
    let gain = dsp.agc_gain;

    // 3. Anti-alias low-pass filter + linear resample to 16kHz + soft-limiter + Int16 LE PCM
    let ratio = src_rate as f64 / dst_rate as f64;
    let filtered = lowpass_anti_alias(&dc_clean, ratio);
    let out_len = ((filtered.len() as f64) / ratio).round().max(1.0) as usize;
    let mut pcm = Vec::with_capacity(out_len * 2);
    let mut sq_sum = 0.0_f64;

    for i in 0..out_len {
        let src_pos = (i as f64) * ratio;
        let idx = src_pos.floor() as usize;
        let frac = (src_pos - idx as f64) as f32;
        let s = if idx + 1 < filtered.len() {
            filtered[idx] * (1.0 - frac) + filtered[idx + 1] * frac
        } else {
            filtered[filtered.len() - 1]
        };
        let boosted = (s * gain).tanh().clamp(-0.98, 0.98);
        let safe = if boosted.is_finite() { boosted } else { 0.0 };
        sq_sum += (safe as f64) * (safe as f64);
        let v = (safe * 32767.0) as i16;
        pcm.extend_from_slice(&v.to_le_bytes());
    }
    let out_rms = (sq_sum / out_len as f64).sqrt() as f32;
    (pcm, if out_rms.is_finite() { out_rms } else { 0.0 })
}

enum SessionOutcome {
    StoppedCleanly,
    DeviceLost(String),
}

fn run_single_mic_session(
    app: &AppHandle,
    stop: &Arc<AtomicBool>,
    muted: &Arc<AtomicBool>,
    mut ready_tx: Option<mpsc::SyncSender<Result<String, String>>>,
    dsp: &mut AudioDsp,
) -> SessionOutcome {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    use cpal::SampleFormat;

    let host = cpal::default_host();
    let Some(device) = host.default_input_device() else {
        let msg = "لا يوجد ميكروفون متصل بالجهاز".to_string();
        if let Some(tx) = ready_tx.take() {
            let _ = tx.send(Err(msg.clone()));
        }
        return SessionOutcome::DeviceLost(msg);
    };

    let supported = match device.default_input_config() {
        Ok(c) => c,
        Err(e) => {
            let msg = format!("تعذر قراءة إعدادات المايك: {}", e);
            if let Some(tx) = ready_tx.take() {
                let _ = tx.send(Err(msg.clone()));
            }
            return SessionOutcome::DeviceLost(msg);
        }
    };

    let sample_format = supported.sample_format();
    let config: cpal::StreamConfig = supported.into();
    let dev_name = device.name().unwrap_or_else(|_| "Default Mic".to_string());
    let src_rate = config.sample_rate.0;
    let channels = config.channels as usize;
    let chunk_samples = ((src_rate as usize) * 160) / 1000;

    let (chunk_tx, chunk_rx) = mpsc::channel::<Vec<f32>>();
    let stream_failed = Arc::new(AtomicBool::new(false));
    fn build_typed_stream<T, F>(
        device: &cpal::Device,
        config: &cpal::StreamConfig,
        channels: usize,
        chunk_samples: usize,
        stop_cb: Arc<AtomicBool>,
        muted_cb: Arc<AtomicBool>,
        chunk_tx: mpsc::Sender<Vec<f32>>,
        err_flag: Arc<AtomicBool>,
        mut to_f32: F,
    ) -> Result<cpal::Stream, cpal::BuildStreamError>
    where
        T: cpal::SizedSample,
        F: FnMut(&T) -> f32 + Send + 'static,
    {
        use cpal::traits::DeviceTrait;
        let mut acc = Vec::with_capacity(chunk_samples * 2);
        device.build_input_stream(
            config,
            move |data: &[T], _| {
                if stop_cb.load(Ordering::Relaxed) || muted_cb.load(Ordering::Relaxed) {
                    acc.clear();
                    return;
                }
                mix_interleaved_chunk_to_mono(data, channels, &mut to_f32, &mut acc);
                if acc.len() >= chunk_samples {
                    let out = std::mem::take(&mut acc);
                    let _ = chunk_tx.send(out);
                }
            },
            move |err| {
                log_warn(&format!("WASAPI mic stream error: {}", err));
                err_flag.store(true, Ordering::SeqCst);
            },
            None,
        )
    }

    let build_res = match sample_format {
        SampleFormat::F32 => build_typed_stream::<f32, _>(
            &device, &config, channels, chunk_samples, stop.clone(), muted.clone(), chunk_tx, stream_failed.clone(), |&s| s,
        ),
        SampleFormat::I16 => build_typed_stream::<i16, _>(
            &device, &config, channels, chunk_samples, stop.clone(), muted.clone(), chunk_tx, stream_failed.clone(), |&s| s as f32 / 32768.0,
        ),
        SampleFormat::U16 => build_typed_stream::<u16, _>(
            &device, &config, channels, chunk_samples, stop.clone(), muted.clone(), chunk_tx, stream_failed.clone(), |&s| (s as f32 - 32768.0) / 32768.0,
        ),
        other => {
            let msg = format!("صيغة صوت غير مدعومة: {:?}", other);
            if let Some(tx) = ready_tx.take() {
                let _ = tx.send(Err(msg.clone()));
            }
            return SessionOutcome::DeviceLost(msg);
        }
    };

    let stream = match build_res {
        Ok(s) => s,
        Err(e) => {
            let msg = format!("فشل فتح المايك: {}", e);
            if let Some(tx) = ready_tx.take() {
                let _ = tx.send(Err(msg.clone()));
            }
            return SessionOutcome::DeviceLost(msg);
        }
    };

    if let Err(e) = stream.play() {
        let msg = format!("فشل تشغيل المايك: {}", e);
        if let Some(tx) = ready_tx.take() {
            let _ = tx.send(Err(msg.clone()));
        }
        return SessionOutcome::DeviceLost(msg);
    }

    let summary = format!("{} ({}Hz {}ch)", dev_name, src_rate, channels);
    log_info(&format!("Native WASAPI mic active: {}", summary));
    if let Some(tx) = ready_tx.take() {
        let _ = tx.send(Ok(summary));
    }

    let mut last_packet = Instant::now();

    while !stop.load(Ordering::Relaxed) {
        if stream_failed.load(Ordering::Relaxed) {
            drop(stream);
            return SessionOutcome::DeviceLost("انقطع اتصال المايك الحالي".to_string());
        }
        match chunk_rx.recv_timeout(Duration::from_millis(90)) {
            Ok(mono) => {
                last_packet = Instant::now();
                if !muted.load(Ordering::Relaxed) && !stop.load(Ordering::Relaxed) {
                    let (pcm, rms) = resample_and_encode(&mono, src_rate, dsp);
                    push_chunk_to_webview(app, &pcm, rms);
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if muted.load(Ordering::Relaxed) {
                    last_packet = Instant::now();
                } else if last_packet.elapsed() > Duration::from_millis(2800) {
                    drop(stream);
                    return SessionOutcome::DeviceLost("توقف تدفق الصوت من المايك".to_string());
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                drop(stream);
                return SessionOutcome::DeviceLost("انقطع اتصال المايك".to_string());
            }
        }
    }

    drop(stream);
    SessionOutcome::StoppedCleanly
}

fn run_capture_supervisor(
    app: AppHandle,
    stop: Arc<AtomicBool>,
    muted: Arc<AtomicBool>,
    ready_tx: mpsc::SyncSender<Result<String, String>>,
) {
    let mut dsp = AudioDsp::default();
    let mut first_tx = Some(ready_tx);
    let mut retries = 0u8;

    loop {
        if stop.load(Ordering::Relaxed) {
            return;
        }
        let was_initial = first_tx.is_some();
        match run_single_mic_session(&app, &stop, &muted, first_tx.take(), &mut dsp) {
            SessionOutcome::StoppedCleanly => return,
            SessionOutcome::DeviceLost(reason) => {
                if was_initial || stop.load(Ordering::Relaxed) {
                    return;
                }
                retries += 1;
                if retries <= 2 {
                    log_warn(&format!(
                        "Mic lost ({}), attempting seamless default-device switch #{}/2",
                        reason, retries
                    ));
                    std::thread::sleep(Duration::from_millis(450));
                    continue;
                }
                push_mic_error_to_webview(
                    &app,
                    "انقطع اتصال المايك — اضغط على أيقونة المايك لإعادة التوصيل",
                );
                return;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn silence_never_inflates_agc_gain_while_speech_boosts() {
        let mut dsp = AudioDsp::default();
        // 10 frames of subtle laptop room hiss (~0.0012 RMS)
        let hiss: Vec<f32> = (0..4800)
            .map(|i| if i % 2 == 0 { 0.0012 } else { -0.0012 })
            .collect();
        for _ in 0..10 {
            let (pcm, _rms) = resample_and_encode(&hiss, 48_000, &mut dsp);
            assert_eq!(pcm.len(), 1600 * 2);
        }
        assert!(
            dsp.agc_gain <= 2.5,
            "AGC must not amplify background silence/hiss: got {}",
            dsp.agc_gain
        );

        // Quiet human voice (~0.025 amplitude @ ~300Hz)
        let quiet_voice: Vec<f32> = (0..7680)
            .map(|i| ((i as f32 * 2.0 * std::f32::consts::PI * 300.0) / 48_000.0).sin() * 0.025)
            .collect();
        for _ in 0..4 {
            let (pcm, rms) = resample_and_encode(&quiet_voice, 48_000, &mut dsp);
            assert_eq!(pcm.len(), 2560 * 2);
            assert!(rms > 0.02 && rms < 1.0);
        }
        assert!(dsp.agc_gain > 2.5, "AGC should boost quiet voice cleanly");
    }

    #[test]
    fn stereo_with_dead_channel_preserves_active_channel_amplitude() {
        // Left = 0.4, Right = 0.0 across 100 stereo frames
        let mut stereo = Vec::with_capacity(200);
        for _ in 0..100 {
            stereo.push(0.4_f32);
            stereo.push(0.0_f32);
        }
        let mut mono = Vec::new();
        mix_interleaved_chunk_to_mono(&stereo, 2, |&s| s, &mut mono);
        assert_eq!(mono.len(), 100);
        assert!((mono[50] - 0.4).abs() < 1e-5);
    }
}
