package ai.vora.a3mely;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Base64;
import android.util.Size;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public class CameraSnapHelper {

    public static byte[] captureJpegBytes(Context ctx, boolean frontCamera) {
        if (ctx.checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
            return null;
        }
        PowerManager.WakeLock wl = null;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "a3mely:cam_snap");
                wl.acquire(18_000L);
            }
        } catch (Exception ignored) {
        }
        try {
            // 1) Try 100% invisible direct background capture FIRST (fast 4s cap so fallback never times out!)
            byte[] direct = captureJpegBytesDirect(ctx, frontCamera, 4);
            if (direct != null && direct.length > 0) {
                return direct;
            }
            // 2) Fallback on strict Android 11+ OEMs: isolated 1x1 transparent lock-screen-safe window (never brings MainActivity up!)
            if (Settings.canDrawOverlays(ctx)) {
                try {
                    CountDownLatch latch = new CountDownLatch(1);
                    AtomicReference<byte[]> ref = new AtomicReference<>(null);
                    CameraSnapActivity.activeLatch = latch;
                    CameraSnapActivity.activeResult = ref;
                    Intent i = new Intent(ctx, CameraSnapActivity.class)
                            .putExtra("front", frontCamera)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                                    | Intent.FLAG_ACTIVITY_MULTIPLE_TASK
                                    | Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS
                                    | Intent.FLAG_ACTIVITY_NO_ANIMATION);
                    new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
                    if (latch.await(10, TimeUnit.SECONDS) && ref.get() != null) {
                        return ref.get();
                    }
                } catch (Exception ignored) {
                }
            }
            return null;
        } finally {
            if (wl != null && wl.isHeld()) {
                try { wl.release(); } catch (Exception ignored) {}
            }
        }
    }

    public static byte[] captureJpegBytesDirect(Context ctx, boolean frontCamera) {
        return captureJpegBytesDirect(ctx, frontCamera, 8);
    }

    public static byte[] captureJpegBytesDirect(Context ctx, boolean frontCamera, int timeoutSec) {
        if (ctx.checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
            return null;
        }
        CameraManager cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
        if (cm == null) return null;

        String cameraId = findCameraId(cm, frontCamera);
        if (cameraId == null) return null;

        Size sz = pickJpegSize(cm, cameraId);

        HandlerThread thread = new HandlerThread("A3melyCamThread");
        thread.start();
        Handler handler = new Handler(thread.getLooper());

        CountDownLatch latch = new CountDownLatch(1);
        AtomicReference<byte[]> jpegRef = new AtomicReference<>(null);
        AtomicReference<CameraDevice> devRef = new AtomicReference<>(null);
        ImageReader reader = ImageReader.newInstance(sz.getWidth(), sz.getHeight(), ImageFormat.JPEG, 2);

        reader.setOnImageAvailableListener(r -> {
            try (Image img = r.acquireLatestImage()) {
                if (img != null && img.getPlanes().length > 0) {
                    ByteBuffer buf = img.getPlanes()[0].getBuffer();
                    byte[] bytes = new byte[buf.remaining()];
                    buf.get(bytes);
                    jpegRef.compareAndSet(null, bytes);
                }
            } catch (Exception ignored) {
            } finally {
                latch.countDown();
            }
        }, handler);

        try {
            cm.openCamera(cameraId, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice camera) {
                    devRef.set(camera);
                    try {
                        camera.createCaptureSession(
                                Collections.singletonList(reader.getSurface()),
                                new CaptureSessionCb(camera, reader, handler, latch),
                                handler
                        );
                    } catch (Exception e) {
                        latch.countDown();
                    }
                }

                @Override
                public void onDisconnected(CameraDevice camera) {
                    camera.close();
                    latch.countDown();
                }

                @Override
                public void onError(CameraDevice camera, int error) {
                    camera.close();
                    latch.countDown();
                }
            }, handler);

            latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (Exception ignored) {
        } finally {
            CameraDevice d = devRef.get();
            if (d != null) {
                try { d.close(); } catch (Exception ignored) {}
            }
            try { reader.close(); } catch (Exception ignored) {}
            thread.quitSafely();
        }
        return jpegRef.get();
    }

    public static DeviceExecutor.ExecResult captureAndUpload(Context ctx, boolean frontCamera) {
        if (ctx.checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "افتح تطبيق اعملي واضغط على زر «تفعيل صلاحية الكاميرا» مرة واحدة للسماح بالتصوير عن بُعد."
            );
        }
        byte[] jpeg = captureJpegBytes(ctx, frontCamera);
        if (jpeg == null || jpeg.length == 0) {
            return new DeviceExecutor.ExecResult(false, "تعذر التقاط الصورة حالياً (تأكد إن الكاميرا غير مستخدمة).");
        }
        String token = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getString("device_token", "");
        if (token.isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "الهاتف غير مربوط.");
        }
        try {
            long ts = System.currentTimeMillis();
            String b64 = Base64.encodeToString(jpeg, Base64.NO_WRAP);
            URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/inbox/photo_" + ts + ".json");
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("PUT");
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setDoOutput(true);
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(12000);

            JSONObject body = new JSONObject();
            body.put("type", "photo");
            body.put("image_b64", b64);
            body.put("caption", frontCamera ? "📸 صورة فورية بالكاميرا الأمامية" : "📸 صورة فورية بالكاميرا الخلفية");
            body.put("ts", ts / 1000L);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            if (conn.getResponseCode() == 200) {
                return new DeviceExecutor.ExecResult(true, "تم التقاط الصورة وإرسالها في الشات ✅");
            }
            return new DeviceExecutor.ExecResult(false, "فشل رفع الصورة (" + conn.getResponseCode() + ")");
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر إرسال الصورة: " + e.getMessage());
        }
    }

    private static Size pickJpegSize(CameraManager cm, String cameraId) {
        try {
            StreamConfigurationMap map = cm.getCameraCharacteristics(cameraId)
                    .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            if (map != null) {
                Size[] sizes = map.getOutputSizes(ImageFormat.JPEG);
                if (sizes != null && sizes.length > 0) {
                    Size best = sizes[0];
                    for (Size s : sizes) {
                        if (s.getWidth() >= 640 && s.getWidth() <= 1280) {
                            return s;
                        }
                        if (s.getWidth() < best.getWidth()) best = s;
                    }
                    return best;
                }
            }
        } catch (Exception ignored) {
        }
        return new Size(640, 480);
    }

    private static String findCameraId(CameraManager cm, boolean front) {
        int wanted = front ? CameraCharacteristics.LENS_FACING_FRONT : CameraCharacteristics.LENS_FACING_BACK;
        try {
            for (String id : cm.getCameraIdList()) {
                Integer facing = cm.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
                if (facing != null && facing == wanted) return id;
            }
            if (cm.getCameraIdList().length > 0) return cm.getCameraIdList()[0];
        } catch (Exception ignored) {
        }
        return null;
    }

    private static class CaptureSessionCb extends CameraCaptureSession.StateCallback {
        private final CameraDevice camera;
        private final ImageReader reader;
        private final Handler handler;
        private final CountDownLatch latch;

        CaptureSessionCb(CameraDevice camera, ImageReader reader, Handler handler, CountDownLatch latch) {
            this.camera = camera;
            this.reader = reader;
            this.handler = handler;
            this.latch = latch;
        }

        @Override
        public void onConfigured(CameraCaptureSession session) {
            try {
                CaptureRequest.Builder req = camera.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                req.addTarget(reader.getSurface());
                req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                req.set(CaptureRequest.JPEG_QUALITY, (byte) 80);
                session.capture(req.build(), null, handler);
            } catch (Exception e) {
                latch.countDown();
            }
        }

        @Override
        public void onConfigureFailed(CameraCaptureSession session) {
            latch.countDown();
        }
    }
}
