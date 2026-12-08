package ai.vora.a3mely;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.app.admin.DevicePolicyManager;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.SystemClock;

/**
 * Restarts BridgeService automatically on phone reboot, app update, or watchdog alarm
 * whenever the phone is paired (device_token saved) OR Focus Lock is active.
 */
public class BridgeKeepAliveReceiver extends BroadcastReceiver {
    public static final String ACTION_WATCHDOG = "ai.vora.a3mely.ACTION_BRIDGE_WATCHDOG";

    @Override
    public void onReceive(Context context, Intent intent) {
        boolean focusActive = BridgeService.isFocusLockActive(context);
        if (focusActive) {
            // Re-lock immediately even after reboot or offline!
            try {
                DevicePolicyManager dpm = (DevicePolicyManager) context.getSystemService(Context.DEVICE_POLICY_SERVICE);
                ComponentName comp = new ComponentName(context, A3melyDeviceAdminReceiver.class);
                if (dpm != null && dpm.isAdminActive(comp)) {
                    dpm.lockNow();
                }
            } catch (Exception ignored) {}
        }
        String token = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getString("device_token", "");
        if (!focusActive && (token == null || token.isEmpty())) {
            return;
        }
        startBridgeSafe(context);
        scheduleNextWatchdog(context, focusActive ? 15_000L : 180_000L);
    }

    public static void startBridgeSafe(Context context) {
        try {
            Intent svc = new Intent(context, BridgeService.class);
            if (Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(svc);
            } else {
                context.startService(svc);
            }
        } catch (Exception ignored) {
        }
    }

    public static void scheduleNextWatchdog(Context context, long delayMs) {
        try {
            AlarmManager am = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
            if (am == null) return;
            Intent i = new Intent(context, BridgeKeepAliveReceiver.class);
            i.setAction(ACTION_WATCHDOG);
            PendingIntent pi = PendingIntent.getBroadcast(
                    context,
                    4041,
                    i,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
            );
            long triggerAt = SystemClock.elapsedRealtime() + delayMs;
            am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pi);
        } catch (Exception ignored) {
        }
    }
}
