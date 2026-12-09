package ai.vora.a3mely;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.Shader;
import android.os.IBinder;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;

/**
 * Sleek Floating Quick-Command Voice Button (v42.0).
 * Custom-drawn minimalist vector microphone inside a dark-glass circular badge
 * with a subtle teal ring — zero emoji, soft edge-snap, unobtrusive at rest.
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

        float density = getResources().getDisplayMetrics().density;
        int sizePx = Math.round(48 * density);

        MicBubbleView view = new MicBubbleView(this);
        view.setAlpha(0.86f);
        view.setElevation(10f * density);
        view.setContentDescription("A3MELY Voice Command");

        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                sizePx,
                sizePx,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                PixelFormat.TRANSLUCENT
        );
        lp.gravity = Gravity.TOP | Gravity.END;
        lp.x = Math.round(12 * density);
        lp.y = Math.round(220 * density);

        view.setOnTouchListener(new BubbleTouchListener(this, wm, lp, sizePx, density));
        bubbleView = view;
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

    // Custom Canvas vector microphone icon (d8-safe top-level static inner class, zero emoji)
    private static class MicBubbleView extends View {
        private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint micFillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint micStrokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF capsuleRect = new RectF();
        private final RectF arcRect = new RectF();
        private boolean pressedState = false;

        MicBubbleView(Context ctx) {
            super(ctx);
            bgPaint.setStyle(Paint.Style.FILL);
            ringPaint.setStyle(Paint.Style.STROKE);
            micFillPaint.setStyle(Paint.Style.FILL);
            micFillPaint.setColor(Color.parseColor("#F8FAFC"));

            micStrokePaint.setStyle(Paint.Style.STROKE);
            micStrokePaint.setStrokeCap(Paint.Cap.ROUND);
            micStrokePaint.setStrokeJoin(Paint.Join.ROUND);
            micStrokePaint.setColor(Color.parseColor("#2DD4BF"));
        }

        void setPressedVisual(boolean down) {
            if (pressedState != down) {
                pressedState = down;
                setAlpha(down ? 1.0f : 0.86f);
                setScaleX(down ? 0.93f : 1.0f);
                setScaleY(down ? 0.93f : 1.0f);
                invalidate();
            }
        }

        @Override
        protected void onSizeChanged(int w, int h, int oldw, int oldh) {
            super.onSizeChanged(w, h, oldw, oldh);
            if (w > 0 && h > 0) {
                bgPaint.setShader(new LinearGradient(
                        0f, 0f, w, h,
                        Color.parseColor("#F00F172A"),
                        Color.parseColor("#F01E293B"),
                        Shader.TileMode.CLAMP
                ));
                ringPaint.setShader(new LinearGradient(
                        0f, 0f, w, h,
                        Color.parseColor("#38BDF8"),
                        Color.parseColor("#1CC8A0"),
                        Shader.TileMode.CLAMP
                ));
            }
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float w = getWidth();
            float h = getHeight();
            float cx = w * 0.5f;
            float cy = h * 0.5f;
            float strokeW = Math.max(2f, w * 0.042f);
            float radius = Math.min(cx, cy) - strokeW;

            // Dark-glass circular base
            canvas.drawCircle(cx, cy, radius, bgPaint);

            // Subtle cyan-teal luminous ring
            ringPaint.setStrokeWidth(pressedState ? strokeW * 1.4f : strokeW);
            canvas.drawCircle(cx, cy, radius, ringPaint);

            // Minimalist vector microphone glyph (centered, balanced proportions)
            float capW = w * 0.17f;
            float capH = h * 0.27f;
            float capTop = cy - h * 0.21f;
            capsuleRect.set(cx - capW * 0.5f, capTop, cx + capW * 0.5f, capTop + capH);
            canvas.drawRoundRect(capsuleRect, capW * 0.5f, capW * 0.5f, micFillPaint);

            // Smooth U-shaped cradle arc
            float arcW = w * 0.31f;
            float arcH = h * 0.27f;
            float arcTop = cy - h * 0.13f;
            arcRect.set(cx - arcW * 0.5f, arcTop, cx + arcW * 0.5f, arcTop + arcH);
            micStrokePaint.setStrokeWidth(Math.max(2.2f, w * 0.048f));
            canvas.drawArc(arcRect, 15f, 150f, false, micStrokePaint);

            // Clean stem + subtle horizontal foot
            float stemTop = arcRect.bottom;
            float stemBottom = stemTop + h * 0.095f;
            canvas.drawLine(cx, stemTop, cx, stemBottom, micStrokePaint);

            float footHalf = w * 0.105f;
            canvas.drawLine(cx - footHalf, stemBottom, cx + footHalf, stemBottom, micStrokePaint);
        }
    }

    // Static inner class for d8 safety
    private static class BubbleTouchListener implements View.OnTouchListener {
        private final FloatingVoiceService svc;
        private final WindowManager wm;
        private final WindowManager.LayoutParams lp;
        private final int sizePx;
        private final int edgeMarginPx;
        private int initX;
        private int initY;
        private float touchX;
        private float touchY;
        private long downTimeMs;

        BubbleTouchListener(
                FloatingVoiceService svc,
                WindowManager wm,
                WindowManager.LayoutParams lp,
                int sizePx,
                float density
        ) {
            this.svc = svc;
            this.wm = wm;
            this.lp = lp;
            this.sizePx = sizePx;
            this.edgeMarginPx = Math.round(12 * density);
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
                if (v instanceof MicBubbleView) {
                    ((MicBubbleView) v).setPressedVisual(true);
                }
                return true;
            }
            if (action == MotionEvent.ACTION_MOVE) {
                lp.x = initX - Math.round(event.getRawX() - touchX);
                lp.y = initY + Math.round(event.getRawY() - touchY);
                try { wm.updateViewLayout(v, lp); } catch (Exception ignored) {}
                return true;
            }
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                if (v instanceof MicBubbleView) {
                    ((MicBubbleView) v).setPressedVisual(false);
                }
                float dx = Math.abs(event.getRawX() - touchX);
                float dy = Math.abs(event.getRawY() - touchY);
                if (action == MotionEvent.ACTION_UP && dx < 16f && dy < 16f && (System.currentTimeMillis() - downTimeMs) < 420L) {
                    try { v.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP); } catch (Exception ignored) {}
                    Intent i = new Intent(svc, VoiceCommandActivity.class)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                    svc.startActivity(i);
                } else {
                    // Gently snap to nearest left or right screen edge so it stays tidy
                    DisplayMetrics dm = svc.getResources().getDisplayMetrics();
                    int maxRightX = Math.max(edgeMarginPx, dm.widthPixels - sizePx - edgeMarginPx);
                    int centerFromRight = lp.x + (sizePx / 2);
                    lp.x = (centerFromRight > dm.widthPixels / 2) ? maxRightX : edgeMarginPx;
                    int minY = Math.round(48 * dm.density);
                    int maxY = Math.max(minY, dm.heightPixels - sizePx - Math.round(80 * dm.density));
                    if (lp.y < minY) lp.y = minY;
                    if (lp.y > maxY) lp.y = maxY;
                    try { wm.updateViewLayout(v, lp); } catch (Exception ignored) {}
                }
                return true;
            }
            return false;
        }
    }
}
