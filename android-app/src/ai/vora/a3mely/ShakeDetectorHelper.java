package ai.vora.a3mely;

import android.content.Context;
import android.content.SharedPreferences;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.camera2.CameraManager;
import android.media.AudioManager;
import android.os.VibrationEffect;
import android.os.Vibrator;

import org.json.JSONObject;

public class ShakeDetectorHelper implements SensorEventListener {
    private final Context ctx;
    private final DeviceExecutor executor;
    private final SensorManager sensorManager;
    private final Sensor accelerometer;

    private boolean registered = false;
    private boolean torchState = false;
    private long firstShakeMs = 0;
    private long lastActionMs = 0;

    public ShakeDetectorHelper(Context context, DeviceExecutor deviceExecutor) {
        this.ctx = context;
        this.executor = deviceExecutor;
        this.sensorManager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
        this.accelerometer = sensorManager != null ? sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) : null;
        applySavedConfig();
    }

    public synchronized String updateConfig(String mode, String pkg, String label) {
        SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        sp.edit()
                .putString("shake_mode", mode)
                .putString("shake_pkg", pkg != null ? pkg : "")
                .putString("shake_label", label != null ? label : "")
                .apply();
        applySavedConfig();

        if ("off".equals(mode)) {
            return "تم إيقاف ميزة هزّة الموبايل";
        } else if ("flashlight".equals(mode)) {
            return "تم برمجة هزّة الموبايل لتشغيل وإطفاء الكشاف تلقائياً — جرب هز موبايلك مرتين دلوقتي! ✨";
        } else if ("silent_toggle".equals(mode)) {
            return "تم برمجة هزّة الموبايل للتبديل بين الصامت والعام — هز الموبايل مرتين للتجربة! ✨";
        } else {
            return "تم برمجة هزّة الموبايل لفتح «" + (label == null || label.isEmpty() ? pkg : label) + "» — هز الموبايل مرتين للتجربة! ✨";
        }
    }

    public synchronized void applySavedConfig() {
        if (sensorManager == null || accelerometer == null) return;
        SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        String mode = sp.getString("shake_mode", "off");
        if ("off".equals(mode) || mode.isEmpty()) {
            if (registered) {
                sensorManager.unregisterListener(this);
                registered = false;
            }
        } else if (!registered) {
            sensorManager.registerListener(this, accelerometer, SensorManager.SENSOR_DELAY_UI);
            registered = true;
        }
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        float gx = event.values[0] / SensorManager.GRAVITY_EARTH;
        float gy = event.values[1] / SensorManager.GRAVITY_EARTH;
        float gz = event.values[2] / SensorManager.GRAVITY_EARTH;
        double gForce = Math.sqrt(gx * gx + gy * gy + gz * gz);

        if (gForce > 2.65) {
            long now = System.currentTimeMillis();
            if (now - lastActionMs < 1600) return;

            if (now - firstShakeMs > 220 && now - firstShakeMs < 950) {
                lastActionMs = now;
                firstShakeMs = 0;
                triggerConfiguredShakeAction();
            } else if (now - firstShakeMs >= 950) {
                firstShakeMs = now;
            }
        }
    }

    private void triggerConfiguredShakeAction() {
        try {
            Vibrator vib = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
            if (vib != null) vib.vibrate(VibrationEffect.createOneShot(85, VibrationEffect.DEFAULT_AMPLITUDE));
        } catch (Exception ignored) {
        }

        SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        String mode = sp.getString("shake_mode", "off");
        try {
            if ("flashlight".equals(mode)) {
                torchState = !torchState;
                CameraManager cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
                if (cm != null && cm.getCameraIdList().length > 0) {
                    cm.setTorchMode(cm.getCameraIdList()[0], torchState);
                }
            } else if ("silent_toggle".equals(mode)) {
                AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
                if (am != null) {
                    boolean isSilent = am.getRingerMode() != AudioManager.RINGER_MODE_NORMAL;
                    am.setRingerMode(isSilent ? AudioManager.RINGER_MODE_NORMAL : AudioManager.RINGER_MODE_SILENT);
                }
            } else if ("app".equals(mode)) {
                JSONObject p = new JSONObject();
                p.put("package", sp.getString("shake_pkg", ""));
                p.put("label", sp.getString("shake_label", ""));
                executor.execute("open_app", p);
            }
        } catch (Exception ignored) {
        }
    }

    public synchronized void stop() {
        if (registered && sensorManager != null) {
            sensorManager.unregisterListener(this);
            registered = false;
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
    }
}
