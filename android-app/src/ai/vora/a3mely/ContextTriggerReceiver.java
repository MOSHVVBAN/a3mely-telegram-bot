package ai.vora.a3mely;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.BatteryManager;

import org.json.JSONObject;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Zero-sensitive-permission Smart Context Trigger listener for Battery & Charging states.
 * Emits lightweight context events (battery_low, battery_full, charger_connected)
 * to Firebase Relay inbox with strict per-event cooldowns.
 */
public class ContextTriggerReceiver extends BroadcastReceiver {
    private static String lastBatteryState = "";
    private static long lastChargerEventMs = 0L;
    private static long lastWifiEventMs = 0L;

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        String act = intent.getAction();

        if (Intent.ACTION_POWER_CONNECTED.equals(act)) {
            long now = System.currentTimeMillis();
            if (now - lastChargerEventMs > 600_000L) {
                lastChargerEventMs = now;
                emitContextEvent(context, "charger_connected", -1);
            }
            return;
        }

        if (Intent.ACTION_BATTERY_CHANGED.equals(act)) {
            int level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
            int status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
            if (level < 0 || scale <= 0) return;
            int pct = Math.round((level * 100f) / scale);
            boolean charging = (status == BatteryManager.BATTERY_STATUS_CHARGING
                    || status == BatteryManager.BATTERY_STATUS_FULL);

            if (pct <= 15 && !charging && !"low".equals(lastBatteryState)) {
                lastBatteryState = "low";
                emitContextEvent(context, "battery_low", pct);
            } else if (pct >= 100 && charging && !"full".equals(lastBatteryState)) {
                lastBatteryState = "full";
                emitContextEvent(context, "battery_full", pct);
            } else if ((pct >= 22 && "low".equals(lastBatteryState))
                    || (pct <= 94 && "full".equals(lastBatteryState))) {
                lastBatteryState = "";
            }
        }
    }

    public static void notifyWifiConnected(Context context) {
        long now = System.currentTimeMillis();
        if (now - lastWifiEventMs < 900_000L) return;
        lastWifiEventMs = now;
        emitContextEvent(context, "wifi_connected", -1);
    }

    public static void emitContextEvent(final Context context, final String eventName, final int batteryPct) {
        final String token = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getString("device_token", "");
        if (token.isEmpty()) return;

        new Thread(() -> {
            try {
                long ts = System.currentTimeMillis();
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/inbox/ctx_" + ts + ".json");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("PUT");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(6000);
                conn.setReadTimeout(6000);

                JSONObject body = new JSONObject();
                body.put("type", "context_event");
                body.put("event", eventName);
                body.put("ts", ts / 1000L);
                if (batteryPct >= 0) body.put("battery_pct", batteryPct);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }
                conn.getResponseCode();
            } catch (Exception ignored) {
            }
        }, "A3melyCtxEvent").start();
    }
}
