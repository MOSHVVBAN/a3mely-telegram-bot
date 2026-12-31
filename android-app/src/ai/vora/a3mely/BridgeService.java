package ai.vora.a3mely;

import android.app.KeyguardManager;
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
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.BatteryManager;
import android.os.Build;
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
    private static final int APP_VERSION_CODE = 97;
    private static volatile long lastUpdateCheckMs = 0L;
    public static final String ACTION_EMERGENCY_PEEK = "ai.vora.a3mely.ACTION_EMERGENCY_PEEK";
    private int peekTapCount = 0;
    private long peekFirstTapMs = 0L;
    private static int volPeekCount = 0;
    private static long volPeekFirstMs = 0L;
    private boolean lastNotifLocked = false;
    private volatile boolean running = false;
    private volatile boolean sseConnected = false;
    private volatile long lastActivityMs = 0L;
    private volatile HttpURLConnection activeConn;
    private volatile HttpURLConnection activeSseConn;
    private final java.util.LinkedHashSet<String> seenCmdIds = new java.util.LinkedHashSet<String>(128);
    private final java.util.concurrent.ExecutorService asyncNetExec =
            java.util.concurrent.Executors.newSingleThreadExecutor();
    private Thread pollThread;
    private Thread sseThread;
    private PowerManager.WakeLock wakeLock;
    private ConnectivityManager.NetworkCallback networkCallback;
    private DeviceExecutor executor;
    private BroadcastReceiver unlockReceiver;
    private ContextTriggerReceiver contextReceiver;

    @Override
    public void onCreate() {
        super.onCreate();
        lastActivityMs = System.currentTimeMillis();
        executor = new DeviceExecutor(this);
        unlockReceiver = new UnlockReceiver(this);
        IntentFilter uf = new IntentFilter();
        uf.addAction(Intent.ACTION_USER_PRESENT);
        uf.addAction(Intent.ACTION_SCREEN_ON);
        uf.addAction("android.media.VOLUME_CHANGED_ACTION");
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(unlockReceiver, uf, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(unlockReceiver, uf);
        }

        contextReceiver = new ContextTriggerReceiver();
        IntentFilter cf = new IntentFilter();
        cf.addAction(Intent.ACTION_BATTERY_CHANGED);
        cf.addAction(Intent.ACTION_POWER_CONNECTED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(contextReceiver, cf, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(contextReceiver, cf);
        }

        createChannel();
        lastNotifLocked = isFocusLockActive(this);
        startForeground(1001, buildBridgeNotification(lastNotifLocked));
        initWakeLockSafe();
        registerNetworkCallbackSafe();
        BridgeKeepAliveReceiver.scheduleNextWatchdog(this, 180_000L);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_EMERGENCY_PEEK.equals(intent.getAction())) {
            handleEmergencyPeekTap();
        }
        if (!running) {
            running = true;
            sseThread = new Thread(this::sseLoop, "A3melySseThread");
            sseThread.start();
            pollThread = new Thread(this::pollLoop, "A3melyPollThread");
            pollThread.start();
            new Thread(this::focusLockGuardLoop, "A3melyFocusGuard").start();
        } else {
            // Immediately push updated version/battery heartbeat on app reopen or upgrade
            new Thread(() -> {
                String tok = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
                if (!tok.isEmpty()) sendHeartbeat(tok);
            }, "A3melyQuickBeat").start();
        }
        maybeCheckAppUpdateAsync();
        return START_STICKY;
    }

    public static void activateEmergencyPeek(Context ctx) {
        android.content.SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        if (!isFocusLockActive(ctx)) return;
        if (sp.getBoolean("focus_peek_used", false)) {
            android.widget.Toast.makeText(ctx, "تم استخدام مهلة الطوارئ لهذه الجلسة بالفعل 🔒", android.widget.Toast.LENGTH_SHORT).show();
            return;
        }
        long now = android.os.SystemClock.elapsedRealtime();
        sp.edit()
                .putBoolean("focus_peek_used", true)
                .putLong("focus_peek_until_elapsed", now + 120_000L)
                .apply();
        try {
            android.os.Vibrator vib = (android.os.Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
            if (vib != null) vib.vibrate(android.os.VibrationEffect.createOneShot(250, android.os.VibrationEffect.DEFAULT_AMPLITUDE));
        } catch (Exception ignored) {}
        android.widget.Toast.makeText(ctx, "🚨 مهلة طوارئ دقيقتين — سيعود القفل تلقائياً بعدها!", android.widget.Toast.LENGTH_LONG).show();
    }

    private void handleEmergencyPeekTap() {
        if (!isFocusLockActive(this)) return;
        long now = android.os.SystemClock.elapsedRealtime();
        if (peekFirstTapMs == 0L || (now - peekFirstTapMs) > 5000L) {
            peekFirstTapMs = now;
            peekTapCount = 1;
        } else {
            peekTapCount++;
        }
        if (peekTapCount >= 3) {
            peekTapCount = 0;
            peekFirstTapMs = 0L;
            activateEmergencyPeek(this);
        }
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        BridgeKeepAliveReceiver.scheduleNextWatchdog(this, 2500L);
        super.onTaskRemoved(rootIntent);
    }

    private void initWakeLockSafe() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (pm != null && wakeLock == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "A3mely:BridgeCommand");
                wakeLock.setReferenceCounted(false);
            }
        } catch (Exception ignored) {
        }
    }

    private void pulseWakeLock(long timeoutMs) {
        try {
            if (wakeLock != null) {
                wakeLock.acquire(timeoutMs);
            }
        } catch (Exception ignored) {
        }
    }

    private boolean isNetworkAvailable() {
        try {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
            if (cm == null) return true;
            if (Build.VERSION.SDK_INT >= 23) {
                android.net.Network net = cm.getActiveNetwork();
                if (net == null) return false;
                android.net.NetworkCapabilities caps = cm.getNetworkCapabilities(net);
                return caps != null && caps.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET);
            }
            android.net.NetworkInfo ni = cm.getActiveNetworkInfo();
            return ni != null && ni.isConnected();
        } catch (Exception ignored) {
            return true;
        }
    }

    private long computeAdaptivePollIntervalMs() {
        long now = System.currentTimeMillis();
        long sinceActivity = now - lastActivityMs;
        // Active task burst: snappy 350ms (was 80ms = 4.4x less radio/battery drain)
        if (sinceActivity < 35_000L) {
            return 350L;
        }
        if (sinceActivity < 120_000L) {
            return 1_500L;
        }
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        boolean screenOn = (pm == null || pm.isInteractive());
        boolean powerSave = (pm != null && Build.VERSION.SDK_INT >= 21 && pm.isPowerSaveMode());
        if (screenOn) {
            return powerSave ? 7_000L : 4_000L;
        }
        if (sinceActivity < 600_000L) {
            return powerSave ? 25_000L : 15_000L;
        }
        return powerSave ? 45_000L : 35_000L;
    }

    void markUserActiveAndWake() {
        lastActivityMs = System.currentTimeMillis();
        triggerImmediateReconnect();
    }

    private void registerNetworkCallbackSafe() {
        try {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
            if (cm != null && networkCallback == null) {
                networkCallback = new ReconnectNetworkCallback(this);
                cm.registerDefaultNetworkCallback(networkCallback);
            }
        } catch (Exception ignored) {
        }
    }

    void triggerImmediateReconnect() {
        try {
            HttpURLConnection c = activeConn;
            if (c != null) c.disconnect();
        } catch (Exception ignored) {
        }
        try {
            HttpURLConnection sc = activeSseConn;
            if (sc != null) sc.disconnect();
        } catch (Exception ignored) {
        }
        try {
            Thread t = pollThread;
            if (t != null) t.interrupt();
        } catch (Exception ignored) {
        }
        try {
            Thread st = sseThread;
            if (st != null) st.interrupt();
        } catch (Exception ignored) {
        }
    }

    public static boolean isFocusLockActive(Context ctx) {
        android.content.SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        long nowElapsed = android.os.SystemClock.elapsedRealtime();
        long peekUntil = sp.getLong("focus_peek_until_elapsed", 0L);
        // Temporary 2-minute emergency peek window — automatically re-locks once expired!
        if (peekUntil > 0L && nowElapsed < peekUntil) {
            return false;
        }
        long untilWall = sp.getLong("focus_lock_until", 0L);
        long untilElapsed = sp.getLong("focus_lock_elapsed_until", 0L);
        long nowWall = System.currentTimeMillis();
        // Tamper-proof: active if EITHER monotonic hardware clock OR wall clock hasn't expired
        if (untilElapsed > 0L && untilElapsed > nowElapsed) {
            return true;
        }
        return untilWall > 0L && untilWall > nowWall;
    }

    private Notification buildBridgeNotification(boolean focusLocked) {
        Intent openUi = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, openUi, PendingIntent.FLAG_IMMUTABLE);
        boolean isEn = "en".equals(getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("app_lang", "ar"));
        Notification.Builder nb = new Notification.Builder(this, CH_ID)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentIntent(pi)
                .setOngoing(true);
        if (focusLocked) {
            Intent peekIntent = new Intent(this, BridgeService.class);
            peekIntent.setAction(ACTION_EMERGENCY_PEEK);
            PendingIntent peekPi = PendingIntent.getService(
                    this, 1002, peekIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            nb.setContentTitle(isEn ? "A3MELY | اعملي — Focus Lock 🔒" : "A3MELY | اعملي — وضع التركيز 🔒")
                    .setContentText(isEn ? "Tap button 3 times quickly for a 2-min emergency peek" : "للطوارئ اضغط الزر 3 مرات سريعة لمهلة دقيقتين")
                    .addAction(new Notification.Action.Builder(
                            null,
                            isEn ? "🚨 Emergency Peek (2m)" : "🚨 مهلة طوارئ (دقيقتين)",
                            peekPi).build());
        } else {
            nb.setContentTitle(isEn ? "A3MELY | اعملي — Connected" : "A3MELY | اعملي — متصل وجاهز")
                    .setContentText(isEn ? "Ready to execute commands on your phone" : "جاهز لتنفيذ أوامرك على الهاتف");
        }
        return nb.build();
    }

    private void syncNotificationState(boolean focusLocked) {
        if (focusLocked == lastNotifLocked) return;
        lastNotifLocked = focusLocked;
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) {
            nm.notify(1001, buildBridgeNotification(focusLocked));
        }
    }

    private void focusLockGuardLoop() {
        DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(DEVICE_POLICY_SERVICE);
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        KeyguardManager km = (KeyguardManager) getSystemService(KEYGUARD_SERVICE);
        ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
        while (running) {
            boolean locked = isFocusLockActive(this);
            syncNotificationState(locked);
            if (locked) {
                // Allow Lock Screen to stay visible (so user can see time & tap Emergency Peek),
                // but slam-lock in 0ms the instant they actually unlock the phone!
                boolean unlocked = (km == null || !km.isKeyguardLocked());
                if (pm != null && pm.isInteractive() && unlocked && dpm != null && dpm.isAdminActive(comp)) {
                    dpm.lockNow();
                }
                sleepMs(300);
            } else {
                android.content.SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
                if (sp.getLong("focus_lock_until", 0L) > 0L || sp.getLong("focus_lock_elapsed_until", 0L) > 0L) {
                    long peekUntil = sp.getLong("focus_peek_until_elapsed", 0L);
                    long nowElapsed = android.os.SystemClock.elapsedRealtime();
                    if (peekUntil == 0L || nowElapsed >= peekUntil) {
                        sp.edit().putLong("focus_lock_until", 0L).putLong("focus_lock_elapsed_until", 0L).apply();
                    }
                }
                sleepMs(15_000);
            }
        }
    }

    private void sseLoop() {
        int errStreak = 0;
        while (running) {
            String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .getString("device_token", "");
            if (token.isEmpty()) {
                sseConnected = false;
                sleepMs(4000);
                continue;
            }
            if (!isNetworkAvailable()) {
                sseConnected = false;
                sleepMs(6000);
                continue;
            }
            HttpURLConnection conn = null;
            try {
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/cmds.json");
                conn = (HttpURLConnection) url.openConnection();
                activeSseConn = conn;
                conn.setRequestMethod("GET");
                conn.setRequestProperty("Accept", "text/event-stream");
                conn.setRequestProperty("Cache-Control", "no-cache");
                conn.setConnectTimeout(10_000);
                conn.setReadTimeout(70_000);

                int status = conn.getResponseCode();
                if (status == 200) {
                    errStreak = 0;
                    sseConnected = true;
                    java.io.BufferedReader br = new java.io.BufferedReader(
                            new java.io.InputStreamReader(conn.getInputStream(), "UTF-8"));
                    try {
                        String currentEvent = "";
                        String line;
                        while (running && (line = br.readLine()) != null) {
                            if (line.startsWith("event:")) {
                                currentEvent = line.substring(6).trim();
                            } else if (line.startsWith("data:")) {
                                String payload = line.substring(5).trim();
                                if ("put".equals(currentEvent) || "patch".equals(currentEvent)) {
                                    if (!payload.isEmpty() && !"null".equals(payload)) {
                                        handleFirebaseEvent(token, payload);
                                    }
                                } else if ("cancel".equals(currentEvent) || "auth_revoked".equals(currentEvent)) {
                                    break;
                                }
                            }
                        }
                    } finally {
                        try { br.close(); } catch (Exception ignored) {}
                    }
                } else {
                    errStreak = Math.min(errStreak + 1, 4);
                }
            } catch (Exception ignored) {
                errStreak = Math.min(errStreak + 1, 4);
            } finally {
                sseConnected = false;
                if (conn != null) {
                    try { conn.disconnect(); } catch (Exception ignored) {}
                }
                activeSseConn = null;
            }
            if (running) {
                long backoffMs = errStreak == 0 ? 1500L : Math.min(15_000L, 1500L << (errStreak - 1));
                sleepMs(backoffMs);
            }
        }
    }

    private void pollLoop() {
        long lastHeartbeatMs = 0L;
        int consecutiveErrors = 0;
        while (running) {
            String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .getString("device_token", "");
            if (token.isEmpty()) {
                sleepMs(4000);
                continue;
            }
            if (!isNetworkAvailable()) {
                sleepMs(10_000);
                continue;
            }
            HttpURLConnection conn = null;
            try {
                long nowMs = System.currentTimeMillis();
                PowerManager pmHb = (PowerManager) getSystemService(POWER_SERVICE);
                boolean screenOnHb = (pmHb == null || pmHb.isInteractive());
                long hbIntervalMs = screenOnHb ? 90_000L : 300_000L;
                if (nowMs - lastHeartbeatMs > hbIntervalMs) {
                    sendHeartbeat(token);
                    lastHeartbeatMs = nowMs;
                }

                // Short REST GET (closes in ~80ms): scales to 1,000+ phones on $0 Firebase Spark without hitting the 100-SSE cap!
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/cmds.json");
                conn = (HttpURLConnection) url.openConnection();
                activeConn = conn;
                conn.setRequestMethod("GET");
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(8000);

                int status = conn.getResponseCode();
                if (status == 200) {
                    consecutiveErrors = 0;
                    String raw = "null";
                    Scanner sc = new Scanner(conn.getInputStream(), "UTF-8").useDelimiter("\\A");
                    try {
                        raw = sc.hasNext() ? sc.next().trim() : "null";
                    } finally {
                        sc.close();
                    }
                    if (!raw.isEmpty() && !"null".equals(raw)) {
                        lastActivityMs = System.currentTimeMillis();
                        pulseWakeLock(25_000L);
                        JSONObject obj = new JSONObject(raw);
                        if (obj.has("cmd_id") && obj.has("action")) {
                            executeAndReply(token, obj);
                        } else {
                            java.util.Iterator<String> keys = obj.keys();
                            while (keys.hasNext()) {
                                String k = keys.next();
                                JSONObject cmd = obj.optJSONObject(k);
                                if (cmd != null && cmd.has("action")) {
                                    if (!cmd.has("cmd_id")) cmd.put("cmd_id", k);
                                    executeAndReply(token, cmd);
                                }
                            }
                        }
                    }
                    sleepMs(sseConnected ? 30_000L : computeAdaptivePollIntervalMs());
                    maybeCheckAppUpdateAsync();
                } else {
                    consecutiveErrors = Math.min(consecutiveErrors + 1, 4);
                    sleepMs(Math.max(4000L, computeAdaptivePollIntervalMs()));
                }
            } catch (Exception e) {
                consecutiveErrors = Math.min(consecutiveErrors + 1, 4);
                long backoffMs = Math.min(20_000L, 3000L << (consecutiveErrors - 1));
                sleepMs(backoffMs);
            } finally {
                if (conn != null) {
                    try {
                        conn.disconnect();
                    } catch (Exception ignored) {
                    }
                }
                activeConn = null;
            }
        }
    }

    private void handleFirebaseEvent(String token, String eventJson) {
        try {
            JSONObject ev = new JSONObject(eventJson);
            String path = ev.optString("path", "/");
            Object dataObj = ev.opt("data");
            if (dataObj == null || dataObj == JSONObject.NULL) return;
            if (dataObj instanceof JSONObject) {
                lastActivityMs = System.currentTimeMillis();
                pulseWakeLock(25_000L);
                JSONObject obj = (JSONObject) dataObj;
                if (obj.has("action")) {
                    if (!obj.has("cmd_id") && path.length() > 1) {
                        obj.put("cmd_id", path.substring(1).split("/")[0]);
                    }
                    if (obj.has("cmd_id")) executeAndReply(token, obj);
                } else {
                    java.util.Iterator<String> keys = obj.keys();
                    while (keys.hasNext()) {
                        String k = keys.next();
                        JSONObject cmd = obj.optJSONObject(k);
                        if (cmd != null && cmd.has("action")) {
                            if (!cmd.has("cmd_id")) cmd.put("cmd_id", k);
                            executeAndReply(token, cmd);
                        }
                    }
                }
            }
        } catch (Exception ignored) {
        }
    }

    private boolean looksBlockedOrSparseRead(String outMsg) {
        if (outMsg == null) return true;
        String low = outMsg.toLowerCase();
        if (low.contains("just a moment") || low.contains("verify you are human")
                || low.contains("captcha") || low.contains("access denied")
                || low.contains("checking your browser")) {
            return true;
        }
        int idx = low.indexOf("\ntext:\n");
        if (idx >= 0) {
            String body = outMsg.substring(idx + 7).trim();
            return body.length() < 60;
        }
        return outMsg.trim().length() < 60;
    }

    private void executeAndReply(String token, JSONObject cmd) {
        try {
            String cmdId = cmd.getString("cmd_id");
            String action = cmd.getString("action");
            JSONObject params = cmd.optJSONObject("params");
            if (params == null) params = new JSONObject();

            synchronized (seenCmdIds) {
                if (!seenCmdIds.add(cmdId)) {
                    return;
                }
                if (seenCmdIds.size() > 128) {
                    java.util.Iterator<String> it = seenCmdIds.iterator();
                    if (it.hasNext()) {
                        it.next();
                        it.remove();
                    }
                }
            }
            // Non-blocking async DELETE so command execution starts immediately (saves 150-400ms/cmd!)
            asyncNetExec.execute(() -> {
                HttpURLConnection dc = null;
                try {
                    URL delUrl = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/cmds/" + cmdId + ".json");
                    dc = (HttpURLConnection) delUrl.openConnection();
                    dc.setRequestMethod("DELETE");
                    dc.setConnectTimeout(6000);
                    dc.setReadTimeout(6000);
                    dc.getResponseCode();
                } catch (Exception ignored) {
                } finally {
                    if (dc != null) {
                        try { dc.disconnect(); } catch (Exception ignored) {}
                    }
                }
            });

            DeviceExecutor.ExecResult res = executor.execute(action, params);
            String resMsg = res != null && res.message != null ? res.message : "";
            boolean isCaptchaHit = resMsg.contains("CAPTCHA_CHALLENGE_DETECTED");
            // When CAPTCHA_CHALLENGE_DETECTED is returned, send it straight to the server so
            // `trigger_human_handoff` launches a single coordinated HITL flow WITH `task_id` on the best device!
            if ("web_read".equals(action) && !isCaptchaHit && looksBlockedOrSparseRead(resMsg)) {
                String targetUrl = params.optString("url", "");
                if (!targetUrl.isEmpty()) {
                    try {
                        Intent portal = new Intent(this, WebPortalActivity.class);
                        portal.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        portal.putExtra(WebPortalActivity.EXTRA_MODE, "read");
                        portal.putExtra(WebPortalActivity.EXTRA_URL, targetUrl);
                        startActivity(portal);
                    } catch (Exception ignored) {}
                }
            }
            sendResult(token, cmdId, res, getBatteryPercent());
        } catch (Exception ignored) {
        }
    }

    private int getInstalledVersionCode() {
        try {
            android.content.pm.PackageInfo pi = getPackageManager().getPackageInfo(getPackageName(), 0);
            int code = Build.VERSION.SDK_INT >= 28 ? (int) pi.getLongVersionCode() : pi.versionCode;
            return Math.max(code, APP_VERSION_CODE);
        } catch (Exception ignored) {
            return APP_VERSION_CODE;
        }
    }

    private void sendHeartbeat(String token) {
        try {
            int bat = getBatteryPercent();
            int armed = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .getBoolean(AntiTheftHelper.KEY_ARMED, false) ? 1 : 0;
            JSONObject info = new JSONObject();
            info.put("device_name", android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL);
            info.put("battery_pct", bat);
            info.put("ver", getInstalledVersionCode());
            info.put("armed", armed);
            info.put("last_seen", System.currentTimeMillis() / 1000L);

            URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/info.json");
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("PUT");
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setDoOutput(true);
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(8000);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(info.toString().getBytes(StandardCharsets.UTF_8));
            }
            conn.getResponseCode();
        } catch (Exception ignored) {
        }
    }

    private void sendResult(String token, String cmdId, DeviceExecutor.ExecResult res, int bat) {
        try {
            URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/results/" + cmdId + ".json");
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("PUT");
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
        triggerImmediateReconnect();
        if (networkCallback != null) {
            try {
                ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
                if (cm != null) cm.unregisterNetworkCallback(networkCallback);
            } catch (Exception ignored) {}
            networkCallback = null;
        }
        if (wakeLock != null && wakeLock.isHeld()) {
            try { wakeLock.release(); } catch (Exception ignored) {}
        }
        if (unlockReceiver != null) {
            try { unregisterReceiver(unlockReceiver); } catch (Exception ignored) {}
        }
        if (contextReceiver != null) {
            try { unregisterReceiver(contextReceiver); } catch (Exception ignored) {}
        }
        if (executor != null) executor.shutdown();
        BridgeKeepAliveReceiver.scheduleNextWatchdog(this, 3000L);
        super.onDestroy();
    }

    private static class ReconnectNetworkCallback extends ConnectivityManager.NetworkCallback {
        private final BridgeService svc;

        ReconnectNetworkCallback(BridgeService svc) {
            this.svc = svc;
        }

        @Override
        public void onAvailable(Network network) {
            svc.markUserActiveAndWake();
            try {
                ConnectivityManager cm = (ConnectivityManager) svc.getSystemService(CONNECTIVITY_SERVICE);
                if (cm != null) {
                    NetworkCapabilities caps = cm.getNetworkCapabilities(network);
                    if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                        ContextTriggerReceiver.notifyWifiConnected(svc);
                    }
                }
            } catch (Exception ignored) {
            }
        }
    }

    public static void notifyApkUpdateIfNewer(Context ctx, int latestVer) {
        if (ctx == null || latestVer <= APP_VERSION_CODE) return;
        try {
            android.content.SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
            int lastNotified = sp.getInt("last_notified_apk_ver", 0);
            if (latestVer <= lastNotified) return;
            sp.edit().putInt("last_notified_apk_ver", latestVer).apply();

            String chId = "a3mely_updates_ch";
            NotificationManager nm = (NotificationManager) ctx.getSystemService(NOTIFICATION_SERVICE);
            if (nm == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = new NotificationChannel(chId, "تحديثات اعملي", NotificationManager.IMPORTANCE_DEFAULT);
                nm.createNotificationChannel(ch);
            }
            String dlUrl = "https://moshvvban-a3mely-bot.hf.space/download/a3mely-companion.apk?t=" + System.currentTimeMillis();
            Intent dlIntent = new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(dlUrl));
            dlIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            int piFlags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
            PendingIntent pi = PendingIntent.getActivity(ctx, 9091, dlIntent, piFlags);
            Notification notif = (Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(ctx, chId)
                    : new Notification.Builder(ctx))
                    .setContentTitle("تحديث جديد لتطبيق اعملي (v" + latestVer + ".0)")
                    .setContentText("اضغط هنا لتحميل وتثبيت أحدث إصدار الآن")
                    .setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setAutoCancel(true)
                    .setContentIntent(pi)
                    .build();
            nm.notify(9091, notif);
        } catch (Exception ignored) {}
    }

    private void maybeCheckAppUpdateAsync() {
        long now = System.currentTimeMillis();
        if (now - lastUpdateCheckMs < 1_800_000L) return;
        lastUpdateCheckMs = now;
        new Thread(() -> {
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL("https://moshvvban-a3mely-bot.hf.space/api/device/apk-version").openConnection();
                c.setConnectTimeout(6000);
                c.setReadTimeout(6000);
                if (c.getResponseCode() == 200) {
                    java.util.Scanner sc = new java.util.Scanner(c.getInputStream(), "UTF-8").useDelimiter("\\A");
                    String body = sc.hasNext() ? sc.next() : "";
                    sc.close();
                    int latest = new JSONObject(body).optInt("latest_version", 0);
                    notifyApkUpdateIfNewer(this, latest);
                }
            } catch (Exception ignored) {
            } finally {
                if (c != null) try { c.disconnect(); } catch (Exception ignored) {}
            }
        }, "A3melyUpdateCheck").start();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static class UnlockReceiver extends BroadcastReceiver {
        private final BridgeService svc;

        UnlockReceiver(BridgeService svc) {
            this.svc = svc;
        }

        @Override
        public void onReceive(Context context, Intent intent) {
            String act = intent.getAction();
            if (Intent.ACTION_SCREEN_ON.equals(act)) {
                svc.markUserActiveAndWake();
                return;
            }
            // 5 rapid Volume button presses within 4s triggers 2-min Emergency Peek
            // — works even when lock-screen notifications are OFF & NEVER triggers Android SOS!
            if ("android.media.VOLUME_CHANGED_ACTION".equals(act) && BridgeService.isFocusLockActive(context)) {
                long now = android.os.SystemClock.elapsedRealtime();
                if (volPeekFirstMs == 0L || (now - volPeekFirstMs) > 4000L) {
                    volPeekFirstMs = now;
                    volPeekCount = 1;
                } else {
                    volPeekCount++;
                }
                if (volPeekCount >= 5) {
                    volPeekCount = 0;
                    volPeekFirstMs = 0L;
                    BridgeService.activateEmergencyPeek(context);
                }
                return;
            }
            // Instant 0ms re-lock on unlock during Focus Lock (while keeping Lock Screen usable for Emergency Peek!)
            if (Intent.ACTION_USER_PRESENT.equals(act) && BridgeService.isFocusLockActive(context)) {
                try {
                    DevicePolicyManager dpm = (DevicePolicyManager) context.getSystemService(Context.DEVICE_POLICY_SERVICE);
                    ComponentName comp = new ComponentName(context, A3melyDeviceAdminReceiver.class);
                    if (dpm != null && dpm.isAdminActive(comp)) {
                        dpm.lockNow();
                    }
                } catch (Exception ignored) {}
                return;
            }
        }
    }
}
