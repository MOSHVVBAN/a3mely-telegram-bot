package ai.vora.a3mely;

import android.app.admin.DevicePolicyManager;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationManager;
import android.os.BatteryManager;
import android.util.Base64;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Smart Anti-Theft Guard.
 * Triggers EXCLUSIVELY on wrong lock-screen password/PIN/pattern attempts
 * (via A3melyDeviceAdminReceiver.onPasswordFailed) — NEVER on normal phone movement or valid unlocks!
 */
public class AntiTheftHelper {
    public static final String KEY_ARMED = "anti_theft_armed";
    private static volatile long lastAlertMs = 0L;

    private final Context ctx;

    public AntiTheftHelper(Context context) {
        this.ctx = context;
    }

    public synchronized String setArmed(boolean enable) {
        SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        if (enable) {
            DevicePolicyManager dpm = (DevicePolicyManager) ctx.getSystemService(Context.DEVICE_POLICY_SERVICE);
            ComponentName admin = new ComponentName(ctx, A3melyDeviceAdminReceiver.class);
            if (dpm == null || !dpm.isAdminActive(admin)) {
                sp.edit().putBoolean(KEY_ARMED, false).apply();
                return "يرجى فتح تطبيق اعملي وتفعيل صلاحية «قفل الشاشة والأمان» مرة واحدة عشان نقدر نرصد محاولات الباسورد الغلط.";
            }
            sp.edit().putBoolean(KEY_ARMED, true).apply();
            return "تم تفعيل وضع ضد السرقة 🛡️ — لو أي شخص كتب باسورد أو نقش موبايلك غلط، هيتصور فوراً في الخلفية ويتبعتلك صورته + موقعه على الخريطة!";
        }
        sp.edit().putBoolean(KEY_ARMED, false).apply();
        return "تم إيقاف وضع الأمان ضد السرقة 🔓";
    }

    public synchronized void stop() {
        // No continuous sensors registered — zero battery drain & zero false alarms.
    }

    public static void triggerSecurityAlert(Context ctx, String reason) {
        triggerSecurityAlert(ctx, reason, null);
    }

    public static void triggerSecurityAlert(Context ctx, String reason, BroadcastReceiver.PendingResult pr) {
        long now = System.currentTimeMillis();
        if (now - lastAlertMs < 15_000L) {
            if (pr != null) {
                try { pr.finish(); } catch (Exception ignored) {}
            }
            return;
        }
        lastAlertMs = now;

        new Thread(() -> {
            try {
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
            } finally {
                if (pr != null) {
                    try { pr.finish(); } catch (Exception ignored) {}
                }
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
