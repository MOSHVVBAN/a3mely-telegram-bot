package ai.vora.a3mely;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;

/**
 * Skydive-style non-blocking visual tap/click/type ripple indicator over any app (pure SDK 34 Java).
 * Uses FLAG_NOT_TOUCHABLE + FLAG_NOT_FOCUSABLE so it never intercepts or delays user or agent touches.
 */
public final class TapRippleOverlay {
    public static final int KIND_TAP = 0;
    public static final int KIND_TYPE = 1;
    public static final int KIND_LONG = 2;

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final long DURATION_MS = 460L;

    private TapRippleOverlay() {}

    public static void show(final Context ctx, final int x, final int y, final int kind) {
        if (ctx == null || (x <= 0 && y <= 0)) return;
        try {
            if (!Settings.canDrawOverlays(ctx)) return;
        } catch (Throwable ignored) {
            return;
        }
        MAIN.post(() -> {
            try {
                final WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                if (wm == null) return;
                float d = ctx.getResources().getDisplayMetrics().density;
                int sizePx = Math.round(76f * d);
                final RippleView view = new RippleView(ctx, kind, d);
                WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                        sizePx,
                        sizePx,
                        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                                | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                                | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
                                | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                        PixelFormat.TRANSLUCENT
                );
                lp.gravity = Gravity.TOP | Gravity.START;
                lp.x = x - (sizePx / 2);
                lp.y = y - (sizePx / 2);
                wm.addView(view, lp);
                view.start(wm);
            } catch (Throwable ignored) {}
        });
    }

    private static class RippleView extends View {
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final float density;
        private final int baseColor;
        private long startMs = 0L;
        private float progress = 0f;
        private WindowManager boundWm;
        private boolean removed = false;

        RippleView(Context ctx, int kind, float density) {
            super(ctx);
            this.density = density;
            if (kind == KIND_TYPE) {
                baseColor = Color.parseColor("#38BDF8"); // Sky blue for text input
            } else if (kind == KIND_LONG) {
                baseColor = Color.parseColor("#F59E0B"); // Amber for long press
            } else {
                baseColor = Color.parseColor("#10B981"); // Emerald for tap/click
            }
            ringPaint.setStyle(Paint.Style.STROKE);
            ringPaint.setStrokeWidth(2.6f * density);
            fillPaint.setStyle(Paint.Style.FILL);
            dotPaint.setStyle(Paint.Style.FILL);
        }

        void start(WindowManager wm) {
            this.boundWm = wm;
            this.startMs = android.os.SystemClock.uptimeMillis();
            postOnAnimation(tickRunnable);
        }

        private final Runnable tickRunnable = new Runnable() {
            @Override
            public void run() {
                if (removed) return;
                long elapsed = android.os.SystemClock.uptimeMillis() - startMs;
                if (elapsed >= DURATION_MS) {
                    cleanup();
                    return;
                }
                float t = (float) elapsed / (float) DURATION_MS;
                // Smooth ease-out cubic
                progress = 1f - (1f - t) * (1f - t) * (1f - t);
                invalidate();
                postOnAnimation(this);
            }
        };

        private void cleanup() {
            if (removed) return;
            removed = true;
            removeCallbacks(tickRunnable);
            try {
                if (boundWm != null) boundWm.removeViewImmediate(this);
            } catch (Throwable ignored) {}
            boundWm = null;
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float cx = getWidth() * 0.5f;
            float cy = getHeight() * 0.5f;
            float maxR = Math.min(cx, cy) - (3f * density);
            float curR = (7f * density) + (maxR - 7f * density) * progress;
            float alpha = Math.max(0f, 1f - progress);

            int r = Color.red(baseColor);
            int g = Color.green(baseColor);
            int b = Color.blue(baseColor);

            fillPaint.setColor(Color.argb(Math.round(alpha * 56f), r, g, b));
            canvas.drawCircle(cx, cy, curR, fillPaint);

            ringPaint.setColor(Color.argb(Math.round(alpha * 235f), r, g, b));
            canvas.drawCircle(cx, cy, curR, ringPaint);

            float dotR = (5.5f * density) * (1f - 0.35f * progress);
            dotPaint.setColor(Color.argb(Math.round(alpha * 250f), r, g, b));
            canvas.drawCircle(cx, cy, dotR, dotPaint);
        }
    }
}
