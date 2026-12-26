use base64::{engine::general_purpose::STANDARD, Engine as _};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    mpsc, Arc, Mutex,
};
use std::time::Duration;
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
        *self.stop_flag.lock().unwrap() = Some(stop);

        let (ready_tx, ready_rx) = mpsc::sync_channel::<Result<String, String>>(1);

        std::thread::spawn(move || {
            run_capture_loop(app, stop_worker, muted, ready_tx);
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
        if let Some(flag) = self.stop_flag.lock().unwrap().take() {
            flag.store(true, Ordering::SeqCst);
        }
    }

    pub fn set_muted(&self, m: bool) {
        self.muted.store(m, Ordering::SeqCst);
    }
}

fn push_chunk_to_webview(app: &AppHandle, pcm_bytes: &[u8], rms: f32) {
    if pcm_bytes.is_empty() {
        return;
    }
    let safe_rms = if rms.is_finite() { rms.max(0.0) } else { 0.0 };
    let b64 = STANDARD.encode(pcm_bytes);
    let js = format!(
        "window.__a3melyOnNativeMic && window.__a3melyOnNativeMic({{b64:'{}',rms:{:.5}}});",
        b64, safe_rms
    );
    let app_ui = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(win) = app_ui.get_webview_window("main") {
            let _ = win.eval(&js);
        }
    });
}

struct AudioDsp {
    prev_x: f32,
    prev_y: f32,
    agc_gain: f32,
}

impl Default for AudioDsp {
    fn default() -> Self {
        Self {
            prev_x: 0.0,
            prev_y: 0.0,
            agc_gain: 2.5,
        }
    }
}

fn mix_frame_to_mono<F>(frame: &[F], mut to_f32: impl FnMut(&F) -> f32) -> f32 {
    if frame.is_empty() {
        return 0.0;
    }
    if frame.len() == 1 {
        let s = to_f32(&frame[0]);
        return if s.is_finite() { s } else { 0.0 };
    }
    let mut sum = 0.0_f32;
    let mut max_abs = 0.0_f32;
    let mut loudest = 0.0_f32;
    let mut count = 0.0_f32;
    for sample in frame {
        let v = to_f32(sample);
        if v.is_finite() {
            sum += v;
            count += 1.0;
            if v.abs() > max_abs {
                max_abs = v.abs();
                loudest = v;
            }
        }
    }
    if count <= 0.0 {
        return 0.0;
    }
    let avg = sum / count;
    // If channel 0 is silent while another channel carries voice (common stereo laptop/headset mics),
    // use the active loudest sample rather than halving/losing it.
    if avg.abs() < max_abs * 0.55 {
        loudest
    } else {
        avg
    }
}

fn resample_and_encode(mono: &[f32], src_rate: u32, dsp: &mut AudioDsp) -> (Vec<u8>, f32) {
    let dst_rate: u32 = 16_000;
    if mono.is_empty() || src_rate == 0 {
        return (Vec::new(), 0.0);
    }

    // 1. DC-offset high-pass filter so cheap laptop mics don't sit off-zero
    let mut filtered = Vec::with_capacity(mono.len());
    let mut raw_sq_sum = 0.0_f64;
    for &raw_s in mono {
        let x = if raw_s.is_finite() { raw_s } else { 0.0 };
        let y = x - dsp.prev_x + 0.995 * dsp.prev_y;
        dsp.prev_x = x;
        dsp.prev_y = if y.is_finite() { y } else { 0.0 };
        filtered.push(dsp.prev_y);
        raw_sq_sum += (dsp.prev_y as f64) * (dsp.prev_y as f64);
    }
    let raw_rms = (raw_sq_sum / filtered.len() as f64).sqrt() as f32;

    // 2. Smooth Auto-Gain Control (AGC) so quiet WASAPI mics cross Gemini Live VAD cleanly
    if raw_rms.is_finite() && raw_rms > 0.0005 {
        let target = (0.14 / raw_rms).clamp(1.0, 14.0);
        dsp.agc_gain = (dsp.agc_gain * 0.75 + target * 0.25).clamp(1.0, 14.0);
    }
    let gain = dsp.agc_gain;

    // 3. Linear resample to 16kHz + soft-limiter + Int16 LE PCM encode
    let ratio = src_rate as f64 / dst_rate as f64;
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

fn run_capture_loop(
    app: AppHandle,
    stop: Arc<AtomicBool>,
    muted: Arc<AtomicBool>,
    ready_tx: mpsc::SyncSender<Result<String, String>>,
) {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    use cpal::SampleFormat;

    let host = cpal::default_host();
    let Some(device) = host.default_input_device() else {
        let _ = ready_tx.send(Err("لا يوجد ميكروفون متصل بالجهاز".to_string()));
        return;
    };

    let supported = match device.default_input_config() {
        Ok(c) => c,
        Err(e) => {
            let _ = ready_tx.send(Err(format!("تعذر قراءة إعدادات المايك: {}", e)));
            return;
        }
    };

    let sample_format = supported.sample_format();
    let config: cpal::StreamConfig = supported.into();
    let dev_name = device.name().unwrap_or_else(|_| "Default Mic".to_string());
    let src_rate = config.sample_rate.0;
    let channels = config.channels as usize;
    let chunk_samples = ((src_rate as usize) * 160) / 1000;

    let (chunk_tx, chunk_rx) = mpsc::channel::<Vec<f32>>();
    let err_fn = |err| {
        eprintln!("[A3MELY-MIC] stream error: {}", err);
    };

    let build_res = match sample_format {
        SampleFormat::F32 => {
            let muted_cb = muted.clone();
            let stop_cb = stop.clone();
            let mut acc = Vec::with_capacity(chunk_samples * 2);
            device.build_input_stream(
                &config,
                move |data: &[f32], _| {
                    if stop_cb.load(Ordering::Relaxed) || muted_cb.load(Ordering::Relaxed) {
                        acc.clear();
                        return;
                    }
                    let ch = channels.max(1);
                    for frame in data.chunks(ch) {
                        acc.push(mix_frame_to_mono(frame, |&s| s));
                    }
                    if acc.len() >= chunk_samples {
                        let out = std::mem::take(&mut acc);
                        let _ = chunk_tx.send(out);
                    }
                },
                err_fn,
                None,
            )
        }
        SampleFormat::I16 => {
            let muted_cb = muted.clone();
            let stop_cb = stop.clone();
            let mut acc = Vec::with_capacity(chunk_samples * 2);
            device.build_input_stream(
                &config,
                move |data: &[i16], _| {
                    if stop_cb.load(Ordering::Relaxed) || muted_cb.load(Ordering::Relaxed) {
                        acc.clear();
                        return;
                    }
                    let ch = channels.max(1);
                    for frame in data.chunks(ch) {
                        acc.push(mix_frame_to_mono(frame, |&s| s as f32 / 32768.0));
                    }
                    if acc.len() >= chunk_samples {
                        let out = std::mem::take(&mut acc);
                        let _ = chunk_tx.send(out);
                    }
                },
                err_fn,
                None,
            )
        }
        SampleFormat::U16 => {
            let muted_cb = muted.clone();
            let stop_cb = stop.clone();
            let mut acc = Vec::with_capacity(chunk_samples * 2);
            device.build_input_stream(
                &config,
                move |data: &[u16], _| {
                    if stop_cb.load(Ordering::Relaxed) || muted_cb.load(Ordering::Relaxed) {
                        acc.clear();
                        return;
                    }
                    let ch = channels.max(1);
                    for frame in data.chunks(ch) {
                        acc.push(mix_frame_to_mono(frame, |&s| (s as f32 - 32768.0) / 32768.0));
                    }
                    if acc.len() >= chunk_samples {
                        let out = std::mem::take(&mut acc);
                        let _ = chunk_tx.send(out);
                    }
                },
                err_fn,
                None,
            )
        }
        other => {
            let _ = ready_tx.send(Err(format!("صيغة صوت غير مدعومة: {:?}", other)));
            return;
        }
    };

    let stream = match build_res {
        Ok(s) => s,
        Err(e) => {
            let _ = ready_tx.send(Err(format!("فشل فتح المايك: {}", e)));
            return;
        }
    };

    if let Err(e) = stream.play() {
        let _ = ready_tx.send(Err(format!("فشل تشغيل المايك: {}", e)));
        return;
    }

    let _ = ready_tx.send(Ok(format!("{} ({}Hz {}ch)", dev_name, src_rate, channels)));
    let mut dsp = AudioDsp::default();

    while !stop.load(Ordering::Relaxed) {
        match chunk_rx.recv_timeout(Duration::from_millis(80)) {
            Ok(mono) => {
                if !muted.load(Ordering::Relaxed) && !stop.load(Ordering::Relaxed) {
                    let (pcm, rms) = resample_and_encode(&mono, src_rate, &mut dsp);
                    push_chunk_to_webview(&app, &pcm, rms);
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }

    drop(stream);
}
