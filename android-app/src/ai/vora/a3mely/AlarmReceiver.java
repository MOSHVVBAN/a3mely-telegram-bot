package ai.vora.a3mely;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.PowerManager;

public class AlarmReceiver extends BroadcastReceiver {
    private static final String ALARM_CH = "a3mely_urgent_alarm_ch";

    @Override
    public void onReceive(Context context, Intent intent) {
        String label = intent.getStringExtra("alarm_label");
        if (label == null || label.isEmpty()) label = "منبه A3MELY ⏰";

        PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        if (pm != null) {
            PowerManager.WakeLock wl = pm.newWakeLock(
                    PowerManager.PARTIAL_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP,
                    "a3mely:alarm_wake");
            wl.acquire(60_000L);
        }

        // Start ringing audio + vibration immediately even before UI paints!
        AlarmRingActivity.startAlarmHardware(context);

        Intent ringUi = new Intent(context, AlarmRingActivity.class)
                .putExtra("alarm_label", label)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);

        PendingIntent fullScreenPi = PendingIntent.getActivity(
                context, 777, ringUi, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) {
            NotificationChannel ch = new NotificationChannel(
                    ALARM_CH, "A3MELY Urgent Alarms", NotificationManager.IMPORTANCE_HIGH);
            ch.setBypassDnd(true);
            nm.createNotificationChannel(ch);

            Notification n = new Notification.Builder(context, ALARM_CH)
                    .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
                    .setContentTitle("⏰ منبه A3MELY يرن الآن!")
                    .setContentText(label)
                    .setCategory(Notification.CATEGORY_ALARM)
                    .setFullScreenIntent(fullScreenPi, true)
                    .setContentIntent(fullScreenPi)
                    .setOngoing(true)
                    .build();
            nm.notify(9999, n);
        }

        try {
            context.startActivity(ringUi);
        } catch (Exception ignored) {
        }
    }
}
