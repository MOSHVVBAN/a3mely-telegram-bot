package ai.vora.a3mely;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.SystemClock;

/**
 * Restarts BridgeService automatically on phone reboot, app update, or watchdog alarm
 * whenever the phone is paired (device_token saved).
 */
public class BridgeKeepAliveReceiver extends BroadcastReceiver {
    public static final String ACTION_WATCHDOG = "ai.vora.a3mely.ACTION_BRIDGE_WATCHDOG";

    @Override
    public void onReceive(Context context, Intent intent) {
        String token = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getString("device_token", "");
        if (token == null || token.isEmpty()) {
            return;
        }
        startBridgeSafe(context);
        scheduleNextWatchdog(context, 180_000L);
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
