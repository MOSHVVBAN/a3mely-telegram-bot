package ai.vora.a3mely;

import android.app.Service;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.IBinder;
import android.provider.Settings;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.TextView;

/**
 * Optional Floating Quick-Command Voice Bubble (uses existing SYSTEM_ALERT_WINDOW permission).
 * Draggable edge bubble that opens VoiceCommandActivity with one tap from any screen.
 */
public class FloatingVoiceService extends Service {
    public static final String KEY_BUBBLE_ENABLED = "floating_voice_bubble_enabled";
    private WindowManager wm;
    private View bubbleView;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!Settings.canDrawOverlays(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (bubbleView == null) {
            createBubble();
        }
        return START_STICKY;
    }

    private void createBubble() {
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        if (wm == null) return;

        int sizePx = Math.round(52 * getResources().getDisplayMetrics().density);
        TextView tv = new TextView(this);
        tv.setText("🎙️");
        tv.setTextSize(20);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setGravity(Gravity.CENTER);
        tv.setTextColor(Color.WHITE);

        GradientDrawable circle = new GradientDrawable();
        circle.setShape(GradientDrawable.OVAL);
        circle.setColor(Color.parseColor("#EE1CC8A0"));
        circle.setStroke(Math.round(2 * getResources().getDisplayMetrics().density), Color.parseColor("#0F172A"));
        tv.setBackground(circle);
        tv.setElevation(12f);

        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                sizePx,
                sizePx,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                PixelFormat.TRANSLUCENT
        );
        lp.gravity = Gravity.TOP | Gravity.END;
        lp.x = 16;
        lp.y = 320;

        tv.setOnTouchListener(new BubbleTouchListener(this, wm, lp));
        bubbleView = tv;
        try {
            wm.addView(bubbleView, lp);
        } catch (Exception ignored) {
            bubbleView = null;
        }
    }

    @Override
    public void onDestroy() {
        if (wm != null && bubbleView != null) {
            try { wm.removeView(bubbleView); } catch (Exception ignored) {}
            bubbleView = null;
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // Static inner class for d8 safety
    private static class BubbleTouchListener implements View.OnTouchListener {
        private final FloatingVoiceService svc;
        private final WindowManager wm;
        private final WindowManager.LayoutParams lp;
        private int initX;
        private int initY;
        private float touchX;
        private float touchY;
        private long downTimeMs;

        BubbleTouchListener(FloatingVoiceService svc, WindowManager wm, WindowManager.LayoutParams lp) {
            this.svc = svc;
            this.wm = wm;
            this.lp = lp;
        }

        @Override
        public boolean onTouch(View v, MotionEvent event) {
            int action = event.getAction();
            if (action == MotionEvent.ACTION_DOWN) {
                initX = lp.x;
                initY = lp.y;
                touchX = event.getRawX();
                touchY = event.getRawY();
                downTimeMs = System.currentTimeMillis();
                return true;
            }
            if (action == MotionEvent.ACTION_MOVE) {
                lp.x = initX - Math.round(event.getRawX() - touchX);
                lp.y = initY + Math.round(event.getRawY() - touchY);
                try { wm.updateViewLayout(v, lp); } catch (Exception ignored) {}
                return true;
            }
            if (action == MotionEvent.ACTION_UP) {
                float dx = Math.abs(event.getRawX() - touchX);
                float dy = Math.abs(event.getRawY() - touchY);
                if (dx < 15f && dy < 15f && (System.currentTimeMillis() - downTimeMs) < 400L) {
                    Intent i = new Intent(svc, VoiceCommandActivity.class)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                    svc.startActivity(i);
                }
                return true;
            }
            return false;
        }
    }
}
