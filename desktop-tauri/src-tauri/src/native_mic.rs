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
    let b64 = STANDARD.encode(pcm_bytes);
    let js = format!(
        "window.__a3melyOnNativeMic && window.__a3melyOnNativeMic({{b64:'{}',rms:{:.5}}});",
        b64, rms
    );
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.eval(&js);
    }
}

fn resample_and_encode(mono: &[f32], src_rate: u32) -> (Vec<u8>, f32) {
    let dst_rate: u32 = 16_000;
    if mono.is_empty() || src_rate == 0 {
        return (Vec::new(), 0.0);
    }
    let ratio = src_rate as f64 / dst_rate as f64;
    let out_len = ((mono.len() as f64) / ratio).round().max(1.0) as usize;
    let mut pcm = Vec::with_capacity(out_len * 2);
    let mut sq_sum = 0.0_f64;

    for i in 0..out_len {
        let src_pos = (i as f64) * ratio;
        let idx = src_pos.floor() as usize;
        let frac = (src_pos - idx as f64) as f32;
        let s = if idx + 1 < mono.len() {
            mono[idx] * (1.0 - frac) + mono[idx + 1] * frac
        } else {
            mono[mono.len() - 1]
        };
        let clamped = s.clamp(-1.0, 1.0);
        sq_sum += (clamped as f64) * (clamped as f64);
        let v = (clamped * 32767.0) as i16;
        pcm.extend_from_slice(&v.to_le_bytes());
    }
    let rms = (sq_sum / out_len as f64).sqrt() as f32;
    (pcm, rms)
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
                        acc.push(frame[0]);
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
                        acc.push(frame[0] as f32 / 32768.0);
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
                        acc.push((frame[0] as f32 - 32768.0) / 32768.0);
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

    let _ = ready_tx.send(Ok(format!("{}Hz", src_rate)));

    while !stop.load(Ordering::Relaxed) {
        match chunk_rx.recv_timeout(Duration::from_millis(80)) {
            Ok(mono) => {
                if !muted.load(Ordering::Relaxed) && !stop.load(Ordering::Relaxed) {
                    let (pcm, rms) = resample_and_encode(&mono, src_rate);
                    push_chunk_to_webview(&app, &pcm, rms);
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }

    drop(stream);
}
