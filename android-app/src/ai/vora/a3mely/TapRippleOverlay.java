package ai.vora.a3mely;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;

/**
 * Skydive-style gliding AI Mouse Cursor + Click Ripple overlay over any app (pure SDK 34 Java).
 * - Smoothly glides a sleek vector mouse pointer from its previous position to each target (x, y).
 * - Plays a crisp expanding click ripple right at the pointer tip (emerald=tap, sky=type, amber=long).
 * - Auto-fades out cleanly after inactivity; FLAG_NOT_TOUCHABLE guarantees zero touch interference.
 */
public final class TapRippleOverlay {
    public static final int KIND_TAP = 0;
    public static final int KIND_TYPE = 1;
    public static final int KIND_LONG = 2;

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final long GLIDE_MS = 210L;
    private static final long RIPPLE_MS = 420L;
    private static final long IDLE_HIDE_MS = 1850L;

    private static CursorView activeView;
    private static WindowManager activeWm;
    private static WindowManager.LayoutParams activeLp;
    private static float curX = -1f;
    private static float curY = -1f;
    private static int tipOffsetPx = 0;

    private static final Runnable HIDE_RUNNABLE = () -> removeActiveCursor();

    private TapRippleOverlay() {}

    public static void show(final Context ctx, final int targetX, final int targetY, final int kind) {
        if (ctx == null || (targetX <= 0 && targetY <= 0)) return;
        final boolean isA11yCtx = ctx instanceof android.accessibilityservice.AccessibilityService;
        if (!isA11yCtx) {
            try {
                if (!Settings.canDrawOverlays(ctx)) return;
            } catch (Throwable ignored) {
                return;
            }
        }
        MAIN.post(() -> {
            try {
                final WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                if (wm == null) return;
                float d = ctx.getResources().getDisplayMetrics().density;
                int sizePx = Math.round(92f * d);
                tipOffsetPx = sizePx / 2;

                if (activeView == null || activeWm != wm) {
                    removeActiveCursor();
                    CursorView v = new CursorView(ctx, d);
                    int winType = isA11yCtx
                            ? WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY
                            : WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY;
                    WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                            sizePx,
                            sizePx,
                            winType,
                            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                                    | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                                    | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
                                    | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                            PixelFormat.TRANSLUCENT
                    );
                    lp.gravity = Gravity.TOP | Gravity.START;
                    float startX = curX > 0 ? curX : Math.max(24f, targetX - 48f * d);
                    float startY = curY > 0 ? curY : Math.max(24f, targetY + 56f * d);
                    lp.x = Math.round(startX) - tipOffsetPx;
                    lp.y = Math.round(startY) - tipOffsetPx;
                    curX = startX;
                    curY = startY;
                    wm.addView(v, lp);
                    activeView = v;
                    activeWm = wm;
                    activeLp = lp;
                }

                MAIN.removeCallbacks(HIDE_RUNNABLE);
                activeView.glideAndClick(wm, activeLp, curX, curY, (float) targetX, (float) targetY, kind);
                MAIN.postDelayed(HIDE_RUNNABLE, IDLE_HIDE_MS);
            } catch (Throwable ignored) {}
        });
    }

    private static void removeActiveCursor() {
        MAIN.removeCallbacks(HIDE_RUNNABLE);
        CursorView v = activeView;
        WindowManager wm = activeWm;
        activeView = null;
        activeWm = null;
        activeLp = null;
        if (v != null) {
            v.stopAnim();
            if (wm != null) {
                try {
                    wm.removeViewImmediate(v);
                } catch (Throwable ignored) {}
            }
        }
    }

    private static class CursorView extends View implements Runnable {
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint arrowFill = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint arrowStroke = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path arrowPath = new Path();
        private final float density;

        private WindowManager boundWm;
        private WindowManager.LayoutParams boundLp;
        private float fromX, fromY, toX, toY;
        private long animStartMs = 0L;
        private int accentColor = Color.parseColor("#10B981");
        private float rippleProgress = 1f;
        private float clickScale = 1f;
        private boolean running = false;

        CursorView(Context ctx, float density) {
            super(ctx);
            this.density = density;
            ringPaint.setStyle(Paint.Style.STROKE);
            ringPaint.setStrokeWidth(2.4f * density);
            fillPaint.setStyle(Paint.Style.FILL);

            shadowPaint.setStyle(Paint.Style.FILL);
            shadowPaint.setColor(Color.argb(72, 0, 0, 0));

            arrowFill.setStyle(Paint.Style.FILL);
            arrowFill.setColor(Color.parseColor("#111827"));

            arrowStroke.setStyle(Paint.Style.STROKE);
            arrowStroke.setStrokeWidth(1.9f * density);
            arrowStroke.setStrokeJoin(Paint.Join.ROUND);
            arrowStroke.setStrokeCap(Paint.Cap.ROUND);
            arrowStroke.setColor(Color.WHITE);
        }

        void glideAndClick(WindowManager wm, WindowManager.LayoutParams lp, float sx, float sy, float tx, float ty, int kind) {
            this.boundWm = wm;
            this.boundLp = lp;
            this.fromX = sx;
            this.fromY = sy;
            this.toX = tx;
            this.toY = ty;
            if (kind == KIND_TYPE) {
                accentColor = Color.parseColor("#38BDF8");
            } else if (kind == KIND_LONG) {
                accentColor = Color.parseColor("#F59E0B");
            } else {
                accentColor = Color.parseColor("#10B981");
            }
            this.animStartMs = SystemClock.uptimeMillis();
            this.rippleProgress = 0f;
            this.clickScale = 1f;
            this.running = true;
            removeCallbacks(this);
            postOnAnimation(this);
        }

        void stopAnim() {
            running = false;
            removeCallbacks(this);
        }

        @Override
        public void run() {
            if (!running) return;
            long elapsed = SystemClock.uptimeMillis() - animStartMs;

            // Phase 1: Smooth cubic ease-out glide to target
            float gt = Math.min(1f, (float) elapsed / (float) GLIDE_MS);
            float ease = 1f - (1f - gt) * (1f - gt) * (1f - gt);
            float nx = fromX + (toX - fromX) * ease;
            float ny = fromY + (toY - fromY) * ease;
            curX = nx;
            curY = ny;
            if (boundWm != null && boundLp != null) {
                boundLp.x = Math.round(nx) - tipOffsetPx;
                boundLp.y = Math.round(ny) - tipOffsetPx;
                try {
                    boundWm.updateViewLayout(this, boundLp);
                } catch (Throwable ignored) {}
            }

            // Phase 2: Subtle click press bounce + expanding ripple at pointer tip
            long rElapsed = elapsed - Math.round(GLIDE_MS * 0.65f);
            if (rElapsed > 0) {
                float rt = Math.min(1f, (float) rElapsed / (float) RIPPLE_MS);
                rippleProgress = 1f - (1f - rt) * (1f - rt);
                clickScale = rt < 0.25f ? (1f - 0.14f * (rt / 0.25f)) : (0.86f + 0.14f * Math.min(1f, (rt - 0.25f) / 0.35f));
            } else {
                rippleProgress = 0f;
                clickScale = 1f;
            }

            invalidate();
            if (elapsed < GLIDE_MS + RIPPLE_MS + 60L) {
                postOnAnimation(this);
            } else {
                rippleProgress = 1f;
                clickScale = 1f;
                running = false;
                invalidate();
            }
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float tipX = getWidth() * 0.5f;
            float tipY = getHeight() * 0.5f;

            // 1. Sleek dual-ring click wave centered at pointer tip
            if (rippleProgress > 0f && rippleProgress < 1f) {
                float maxR = 28f * density;
                float r = (4f * density) + (maxR - 4f * density) * rippleProgress;
                float alpha = Math.max(0f, 1f - rippleProgress);
                int red = Color.red(accentColor);
                int grn = Color.green(accentColor);
                int blu = Color.blue(accentColor);
                fillPaint.setColor(Color.argb(Math.round(alpha * 44f), red, grn, blu));
                canvas.drawCircle(tipX, tipY, r, fillPaint);
                ringPaint.setStrokeWidth(2.0f * density);
                ringPaint.setColor(Color.argb(Math.round(alpha * 225f), red, grn, blu));
                canvas.drawCircle(tipX, tipY, r, ringPaint);
                float innerR = r * 0.55f;
                ringPaint.setStrokeWidth(1.2f * density);
                ringPaint.setColor(Color.argb(Math.round(alpha * 130f), red, grn, blu));
                canvas.drawCircle(tipX, tipY, innerR, ringPaint);
            }

            // 2. Modern Figma/Skydive curved aerodynamic pointer (no 90s boxy stem)
            canvas.save();
            canvas.translate(tipX, tipY);
            canvas.scale(clickScale, clickScale);

            float s = 1.25f * density;
            arrowPath.reset();
            arrowPath.moveTo(0f, 0f);
            arrowPath.cubicTo(1.2f * s, 6.5f * s, 3.4f * s, 14.5f * s, 6.2f * s, 20.5f * s);
            arrowPath.quadTo(8.8f * s, 14.6f * s, 11.4f * s, 12.2f * s);
            arrowPath.quadTo(14.0f * s, 9.8f * s, 20.2f * s, 7.6f * s);
            arrowPath.cubicTo(14.2f * s, 4.4f * s, 6.5f * s, 1.8f * s, 0f, 0f);
            arrowPath.close();

            // Soft layered ambient shadow
            canvas.save();
            canvas.translate(1.2f * density, 2.2f * density);
            shadowPaint.setColor(Color.argb(52, 0, 0, 0));
            canvas.drawPath(arrowPath, shadowPaint);
            canvas.restore();

            arrowFill.setColor(Color.parseColor("#18181B"));
            canvas.drawPath(arrowPath, arrowFill);

            arrowStroke.setStrokeWidth(1.75f * density);
            arrowStroke.setColor(Color.WHITE);
            canvas.drawPath(arrowPath, arrowStroke);

            // Subtle glowing live-status core dot
            fillPaint.setColor(accentColor);
            canvas.drawCircle(7.2f * s, 7.6f * s, 2.1f * density, fillPaint);
            canvas.restore();
        }
    }
}
