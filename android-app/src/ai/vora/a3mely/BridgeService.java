package ai.vora.a3mely;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.app.admin.DevicePolicyManager;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONArray;
import org.json.JSONObject;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Scanner;

public class BridgeService extends Service {
    private static final String CH_ID = "a3mely_bridge_channel";
    private static final int APP_VERSION_CODE = 12;
    private volatile boolean running = false;
    private DeviceExecutor executor;
    private BroadcastReceiver unlockReceiver;

    @Override
    public void onCreate() {
        super.onCreate();
        executor = new DeviceExecutor(this);
        unlockReceiver = new UnlockReceiver();
        registerReceiver(unlockReceiver, new IntentFilter(Intent.ACTION_USER_PRESENT));
        createChannel();
        Intent openUi = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, openUi, PendingIntent.FLAG_IMMUTABLE);
        Notification notif = new Notification.Builder(this, CH_ID)
                .setContentTitle("اعملي — متصل")
                .setContentText("جاهز لتنفيذ الأوامر على الهاتف")
                .setSmallIcon(android.R.drawable.ic_menu_manage)
                .setContentIntent(pi)
                .setOngoing(true)
                .build();
        startForeground(1001, notif);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!running) {
            running = true;
            new Thread(this::pollLoop, "A3melyPollThread").start();
            new Thread(this::focusLockGuardLoop, "A3melyFocusGuard").start();
        }
        return START_STICKY;
    }

    private void focusLockGuardLoop() {
        DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(DEVICE_POLICY_SERVICE);
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
        while (running) {
            long until = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .getLong("focus_lock_until", 0L);
            if (until > System.currentTimeMillis()) {
                if (pm != null && pm.isInteractive() && dpm != null && dpm.isAdminActive(comp)) {
                    dpm.lockNow();
                }
                sleepMs(900);
            } else {
                if (until > 0L) {
                    getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                            .edit().putLong("focus_lock_until", 0L).apply();
                }
                sleepMs(3000);
            }
        }
    }

    private void pollLoop() {
        while (running) {
            String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .getString("device_token", "");
            if (token.isEmpty()) {
                sleepMs(4000);
                continue;
            }
            try {
                int bat = getBatteryPercent();
                int chg = isDeviceCharging() ? 1 : 0;
                int armed = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                        .getBoolean(AntiTheftHelper.KEY_ARMED, false) ? 1 : 0;
                URL url = new URL(MainActivity.SERVER_URL + "/api/device/poll?battery=" + bat
                        + "&charging=" + chg + "&ver=" + APP_VERSION_CODE + "&armed=" + armed);
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("GET");
                conn.setRequestProperty("Authorization", "Bearer " + token);
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(32000);

                int status = conn.getResponseCode();
                if (status == 200) {
                    Scanner sc = new Scanner(conn.getInputStream(), "UTF-8").useDelimiter("\\A");
                    JSONObject data = new JSONObject(sc.hasNext() ? sc.next() : "{}");
                    JSONArray cmds = data.optJSONArray("commands");
                    if (cmds != null) {
                        for (int i = 0; i < cmds.length(); i++) {
                            JSONObject cmd = cmds.getJSONObject(i);
                            String cmdId = cmd.getString("cmd_id");
                            String action = cmd.getString("action");
                            JSONObject params = cmd.optJSONObject("params");
                            if (params == null) params = new JSONObject();

                            DeviceExecutor.ExecResult res = executor.execute(action, params);
                            sendResult(token, cmdId, res, getBatteryPercent());
                        }
                    }
                } else if (status == 401) {
                    sleepMs(10000);
                } else {
                    sleepMs(3000);
                }
            } catch (Exception e) {
                sleepMs(4000);
            }
        }
    }

    private void sendResult(String token, String cmdId, DeviceExecutor.ExecResult res, int bat) {
        try {
            URL url = new URL(MainActivity.SERVER_URL + "/api/device/result");
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("POST");
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setDoOutput(true);
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(8000);

            JSONObject body = new JSONObject();
            body.put("cmd_id", cmdId);
            body.put("ok", res.ok);
            body.put("message", res.message);
            body.put("battery_pct", bat);
            body.put("lat", res.lat);
            body.put("lon", res.lon);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            conn.getResponseCode();
        } catch (Exception ignored) {
        }
    }

    private int getBatteryPercent() {
        BatteryManager bm = (BatteryManager) getSystemService(BATTERY_SERVICE);
        return bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : -1;
    }

    private boolean isDeviceCharging() {
        BatteryManager bm = (BatteryManager) getSystemService(BATTERY_SERVICE);
        return bm != null && bm.isCharging();
    }

    private void createChannel() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) {
            NotificationChannel ch = new NotificationChannel(
                    CH_ID, "A3MELY Device Controller", NotificationManager.IMPORTANCE_LOW);
            nm.createNotificationChannel(ch);
        }
    }

    private void sleepMs(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        if (unlockReceiver != null) {
            try { unregisterReceiver(unlockReceiver); } catch (Exception ignored) {}
        }
        if (executor != null) executor.shutdown();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static class UnlockReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (Intent.ACTION_USER_PRESENT.equals(intent.getAction())) {
                boolean armed = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                        .getBoolean(AntiTheftHelper.KEY_ARMED, false);
                if (armed) {
                    AntiTheftHelper.triggerSecurityAlert(context, "تم فتح قفل الهاتف أثناء تفعيل وضع الأمان! 🔓");
                }
            }
        }
    }
}
