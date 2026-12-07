package ai.vora.a3mely;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.location.Location;
import android.location.LocationManager;
import android.os.BatteryManager;
import android.util.Base64;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public class AntiTheftHelper implements SensorEventListener {
    public static final String KEY_ARMED = "anti_theft_armed";

    private final Context ctx;
    private final SensorManager sensorManager;
    private final Sensor accelerometer;
    private boolean registered = false;
    private long lastAlertMs = 0L;

    public AntiTheftHelper(Context context) {
        this.ctx = context;
        this.sensorManager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
        this.accelerometer = sensorManager != null ? sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) : null;
        applyState();
    }

    public synchronized String setArmed(boolean enable) {
        SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        sp.edit().putBoolean(KEY_ARMED, enable).apply();
        applyState();
        if (enable) {
            return "تم تفعيل وضع الأمان ضد السرقة 🛡️ — أي حركة قوية أو محاولة فتح غلط هتبعتلك تنبيه فوري بالموقع GPS!";
        }
        return "تم إيقاف وضع الأمان ضد السرقة 🔓";
    }

    public synchronized void applyState() {
        if (sensorManager == null || accelerometer == null) return;
        boolean armed = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getBoolean(KEY_ARMED, false);
        if (armed && !registered) {
            sensorManager.registerListener(this, accelerometer, SensorManager.SENSOR_DELAY_NORMAL);
            registered = true;
        } else if (!armed && registered) {
            sensorManager.unregisterListener(this);
            registered = false;
        }
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        float gx = event.values[0] / SensorManager.GRAVITY_EARTH;
        float gy = event.values[1] / SensorManager.GRAVITY_EARTH;
        float gz = event.values[2] / SensorManager.GRAVITY_EARTH;
        double gForce = Math.sqrt(gx * gx + gy * gy + gz * gz);

        if (gForce > 2.35) {
            long now = System.currentTimeMillis();
            if (now - lastAlertMs < 25_000L) return;
            lastAlertMs = now;
            triggerSecurityAlert(ctx, "تم رصد حركة قوية أو سحب للهاتف! 🏃‍♂️");
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
    }

    public synchronized void stop() {
        if (registered && sensorManager != null) {
            sensorManager.unregisterListener(this);
            registered = false;
        }
    }

    public static void triggerSecurityAlert(Context ctx, String reason) {
        new Thread(() -> {
            String token = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                    .getString("device_token", "");
            if (token.isEmpty()) return;

            double lat = 0.0;
            double lon = 0.0;
            Location loc = getBestLastLocation(ctx);
            if (loc != null) {
                lat = loc.getLatitude();
                lon = loc.getLongitude();
            }

            BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
            int bat = bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : -1;

            String imgB64 = "";
            try {
                byte[] snap = CameraSnapHelper.captureJpegBytes(ctx, true);
                if (snap != null && snap.length > 0) {
                    imgB64 = Base64.encodeToString(snap, Base64.NO_WRAP);
                }
            } catch (Exception ignored) {
            }

            try {
                long ts = System.currentTimeMillis();
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/inbox/alert_" + ts + ".json");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("PUT");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(12000);

                JSONObject body = new JSONObject();
                body.put("type", "security_alert");
                body.put("reason", reason);
                body.put("lat", lat);
                body.put("lon", lon);
                body.put("battery_pct", bat);
                body.put("image_b64", imgB64);
                body.put("ts", ts / 1000L);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }
                conn.getResponseCode();
            } catch (Exception ignored) {
            }
        }, "A3melySecurityAlert").start();
    }

    private static Location getBestLastLocation(Context ctx) {
        if (ctx.checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") != PackageManager.PERMISSION_GRANTED
                && ctx.checkSelfPermission("android.permission.ACCESS_COARSE_LOCATION") != PackageManager.PERMISSION_GRANTED) {
            return null;
        }
        LocationManager lm = (LocationManager) ctx.getSystemService(Context.LOCATION_SERVICE);
        if (lm == null) return null;
        Location best = null;
        for (String prov : new String[]{LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER}) {
            try {
                if (lm.isProviderEnabled(prov)) {
                    Location l = lm.getLastKnownLocation(prov);
                    if (l != null && (best == null || l.getTime() > best.getTime())) {
                        best = l;
                    }
                }
            } catch (SecurityException ignored) {
            }
        }
        return best;
    }
}
