package ai.vora.a3mely;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

public class AlarmRingActivity extends Activity {
    private static MediaPlayer activePlayer;
    private static Vibrator activeVibrator;
    private static final Handler stopHandler = new Handler(Looper.getMainLooper());
    private static Runnable autoStopTask;

    public static synchronized void startAlarmHardware(Context ctx) {
        stopAlarmHardware(ctx);
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                int max = am.getStreamMaxVolume(AudioManager.STREAM_ALARM);
                am.setStreamVolume(AudioManager.STREAM_ALARM, max, 0);
            }
            Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);

            MediaPlayer mp = new MediaPlayer();
            mp.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build());
            mp.setDataSource(ctx.getApplicationContext(), uri);
            mp.setLooping(true);
            mp.prepare();
            mp.start();
            activePlayer = mp;
        } catch (Exception ignored) {
        }

        try {
            Vibrator vib = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
            if (vib != null) {
                vib.vibrate(VibrationEffect.createWaveform(new long[]{0, 800, 400, 800, 400}, 0));
                activeVibrator = vib;
            }
        } catch (Exception ignored) {
        }

        autoStopTask = () -> stopAlarmHardware(ctx);
        stopHandler.postDelayed(autoStopTask, 120_000L);
    }

    public static synchronized void stopAlarmHardware(Context ctx) {
        if (autoStopTask != null) {
            stopHandler.removeCallbacks(autoStopTask);
            autoStopTask = null;
        }
        if (activePlayer != null) {
            try {
                activePlayer.stop();
                activePlayer.release();
            } catch (Exception ignored) {
            }
            activePlayer = null;
        }
        if (activeVibrator != null) {
            try {
                activeVibrator.cancel();
            } catch (Exception ignored) {
            }
            activeVibrator = null;
        }
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.cancel(9999);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        getWindow().setStatusBarColor(Color.parseColor("#FFFFFF"));

        String label = getIntent().getStringExtra("alarm_label");
        if (label == null || label.isEmpty()) label = "منبه";

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER);
        root.setBackgroundColor(Color.parseColor("#FFFFFF"));
        int pad = Math.round(28 * getResources().getDisplayMetrics().density);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText(label);
        title.setTextColor(Color.parseColor("#111827"));
        title.setTextSize(28);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, 0, 0, pad);
        root.addView(title);

        final String finalLabel = label;
        Button dismissBtn = makeBtn("إيقاف المنبه", "#1A73E8", "#FFFFFF");
        dismissBtn.setOnClickListener(v -> {
            stopAlarmHardware(this);
            finish();
        });
        root.addView(dismissBtn);

        Button snoozeBtn = makeBtn("غفوة 5 دقائق", "#F3F4F6", "#1F2937");
        snoozeBtn.setOnClickListener(v -> {
            stopAlarmHardware(this);
            long triggerAt = System.currentTimeMillis() + 5 * 60_000L;
            DeviceExecutor.scheduleExactSystemAlarm(this, triggerAt, finalLabel);
            Toast.makeText(this, "تم التأجيل 5 دقائق", Toast.LENGTH_SHORT).show();
            finish();
        });
        root.addView(snoozeBtn);

        setContentView(root);
    }

    private Button makeBtn(String text, String bgHex, String textHex) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(Color.parseColor(textHex));
        b.setTextSize(17);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setAllCaps(false);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(bgHex));
        gd.setCornerRadius(28f);
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, 18, 0, 10);
        b.setLayoutParams(lp);
        b.setPadding(30, 36, 30, 36);
        return b;
    }
}
