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
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;

/**
 * Sleek Floating Quick-Command Voice Button (v43.0).
 * - Custom-drawn minimalist vector microphone inside a dark-glass circular badge (zero emoji).
 * - Hold or drag to reveal a bottom-center circular '×' dismiss target (just like native chat heads);
 *   dropping onto '×' cleanly removes the bubble, disables the preference, and stops the service
 *   without ever needing to open the app.
 */
public class FloatingVoiceService extends Service {
    public static final String KEY_BUBBLE_ENABLED = "floating_voice_bubble_enabled";
    private WindowManager wm;
    private View bubbleView;
    private DismissTargetView dismissView;
    private boolean dismissVisible = false;
    private boolean callCapsuleMode = false;
    private boolean callMuted = false;
    private boolean callCollapsed = false;
    private static volatile FloatingVoiceService liveInstance;
    private android.widget.EditText liveInputView;
    private android.widget.TextView liveFeedbackBanner;
    private MicBubbleView liveOrbView;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private final Runnable hideFeedbackRunnable = () -> {
        if (liveFeedbackBanner != null) {
            liveFeedbackBanner.setVisibility(View.GONE);
        }
    };

    public static void updateLiveStatus(final String text, final boolean isErr) {
        final FloatingVoiceService svc = liveInstance;
        if (svc == null) return;
        svc.uiHandler.post(() -> {
            String clean = text == null ? "" : text.trim();
            boolean isIdle = clean.isEmpty() || clean.equals("بيسمعك...") || clean.equals("المايك مكتوم") || clean.equals("اتكلم أو اكتب أمر...");
            if (svc.liveOrbView != null) {
                svc.liveOrbView.setRunningVisual(!isIdle && !isErr);
                if (clean.equals("المايك مكتوم")) {
                    svc.callMuted = true;
                    svc.liveOrbView.setMutedVisual(true);
                } else if (clean.equals("بيسمعك...") || clean.equals("اتكلم أو اكتب أمر...")) {
                    svc.callMuted = false;
                    svc.liveOrbView.setMutedVisual(false);
                }
            }
            if (svc.liveInputView != null && svc.liveInputView.getText().length() == 0) {
                svc.liveInputView.setHint(clean.isEmpty() ? "اتكلم أو اكتب أمر..." : clean);
                svc.liveInputView.setHintTextColor(Color.parseColor(isErr ? "#DC2626" : "#6B7280"));
            }
        });
    }

    public static void showOverlayFeedback(final String text, final boolean isErr) {
        final FloatingVoiceService svc = liveInstance;
        if (svc == null || text == null || text.trim().isEmpty()) return;
        final String clean = text.trim();
        final boolean isQuestion = clean.contains("؟") || clean.contains("?");
        svc.uiHandler.post(() -> {
            if (svc.liveFeedbackBanner == null) return;
            svc.liveFeedbackBanner.setText(clean.length() > 140 ? clean.substring(0, 140) : clean);
            android.graphics.drawable.GradientDrawable bg = new android.graphics.drawable.GradientDrawable();
            bg.setCornerRadius(14f * svc.getResources().getDisplayMetrics().density);
            bg.setColor(Color.parseColor(isErr ? "#EEB91C1C" : "#EB18181B"));
            if (!isErr && isQuestion) {
                bg.setStroke(Math.round(1.5f * svc.getResources().getDisplayMetrics().density), Color.parseColor("#38BDF8"));
            }
            svc.liveFeedbackBanner.setBackground(bg);
            svc.liveFeedbackBanner.setVisibility(View.VISIBLE);
            svc.uiHandler.removeCallbacks(svc.hideFeedbackRunnable);
            svc.uiHandler.postDelayed(svc.hideFeedbackRunnable, isErr ? 5500L : (isQuestion ? 9500L : 4000L));
        });
    }

    private void startCallForegroundIfNeeded() {
        try {
            String chId = "a3mely_call_live_ch";
            android.app.NotificationManager nm = (android.app.NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null && android.os.Build.VERSION.SDK_INT >= 26) {
                android.app.NotificationChannel ch = new android.app.NotificationChannel(
                        chId, "مكالمة اعملي المباشرة", android.app.NotificationManager.IMPORTANCE_LOW
                );
                nm.createNotificationChannel(ch);
            }
            android.app.Notification notif = (android.os.Build.VERSION.SDK_INT >= 26
                    ? new android.app.Notification.Builder(this, chId)
                    : new android.app.Notification.Builder(this))
                    .setContentTitle("A3MELY — المكالمة المباشرة نشطة")
                    .setContentText("المايك والتحكم الصوتي شغالين فوق التطبيقات")
                    .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                    .setOngoing(true)
                    .build();
            if (android.os.Build.VERSION.SDK_INT >= 34) {
                startForeground(7702, notif, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else {
                startForeground(7702, notif);
            }
        } catch (Exception ignored) {}
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        liveInstance = this;
        if (!Settings.canDrawOverlays(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        boolean wantCallMode = intent != null && intent.getBooleanExtra("call_mode", false);
        if (wantCallMode) {
            startCallForegroundIfNeeded();
        }
        if (bubbleView != null && wantCallMode != callCapsuleMode) {
            try {
                if (wm != null) wm.removeView(bubbleView);
            } catch (Exception ignored) {}
            bubbleView = null;
        }
        callCapsuleMode = wantCallMode;
        if (bubbleView == null) {
            if (callCapsuleMode) {
                createCallCapsule();
            } else {
                createBubble();
            }
        }
        return START_STICKY;
    }

    private void createCallCapsule() {
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        if (wm == null) return;
        float d = getResources().getDisplayMetrics().density;

        android.widget.LinearLayout container = new android.widget.LinearLayout(this);
        container.setOrientation(android.widget.LinearLayout.VERTICAL);
        container.setGravity(Gravity.CENTER_HORIZONTAL);

        android.widget.LinearLayout pill = new android.widget.LinearLayout(this);
        pill.setOrientation(android.widget.LinearLayout.HORIZONTAL);
        pill.setGravity(Gravity.CENTER_VERTICAL);
        pill.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        pill.setPadding(Math.round(6 * d), Math.round(5 * d), Math.round(6 * d), Math.round(5 * d));
        android.graphics.drawable.GradientDrawable bg = new android.graphics.drawable.GradientDrawable();
        bg.setColor(Color.parseColor("#F5FFFFFF"));
        bg.setCornerRadius(999 * d);
        bg.setStroke(Math.round(1 * d), Color.parseColor("#240F172A"));
        pill.setBackground(bg);
        pill.setElevation(10f * d);

        android.widget.TextView dragGrip = new android.widget.TextView(this);
        dragGrip.setText("⋮⋮");
        dragGrip.setTextColor(Color.parseColor("#9CA3AF"));
        dragGrip.setTextSize(13f);
        dragGrip.setGravity(Gravity.CENTER);
        dragGrip.setPadding(Math.round(4 * d), 0, Math.round(4 * d), 0);
        pill.addView(dragGrip);

        int orbPx = Math.round(32 * d);
        MicBubbleView orb = new MicBubbleView(this);
        orb.setMutedVisual(callMuted);
        liveOrbView = orb;
        pill.addView(orb, new android.widget.LinearLayout.LayoutParams(orbPx, orbPx));

        android.widget.EditText input = new android.widget.EditText(this);
        input.setHint("اتكلم أو اكتب أمر...");
        input.setHintTextColor(Color.parseColor("#6B7280"));
        input.setTextColor(Color.parseColor("#111827"));
        input.setTextSize(13f);
        input.setSingleLine(true);
        input.setBackground(null);
        input.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
        input.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEND);
        input.setPadding(Math.round(8 * d), 0, Math.round(6 * d), 0);
        input.setMinWidth(Math.round(138 * d));
        input.setMaxWidth(Math.round(182 * d));
        liveInputView = input;
        pill.addView(input);

        android.widget.TextView miniBtn = new android.widget.TextView(this);
        miniBtn.setText("–");
        miniBtn.setTextColor(Color.parseColor("#6B7280"));
        miniBtn.setTextSize(15f);
        miniBtn.setGravity(Gravity.CENTER);
        int miniPx = Math.round(24 * d);
        android.widget.LinearLayout.LayoutParams miniLp = new android.widget.LinearLayout.LayoutParams(miniPx, miniPx);
        miniLp.setMarginEnd(Math.round(4 * d));
        pill.addView(miniBtn, miniLp);

        android.widget.TextView stopBtn = new android.widget.TextView(this);
        stopBtn.setText("×");
        stopBtn.setTextColor(Color.parseColor("#DC2626"));
        stopBtn.setTextSize(16f);
        stopBtn.setGravity(Gravity.CENTER);
        android.graphics.drawable.GradientDrawable stopBg = new android.graphics.drawable.GradientDrawable();
        stopBg.setColor(Color.parseColor("#1FDC2626"));
        stopBg.setShape(android.graphics.drawable.GradientDrawable.OVAL);
        stopBtn.setBackground(stopBg);
        int stopPx = Math.round(28 * d);
        pill.addView(stopBtn, new android.widget.LinearLayout.LayoutParams(stopPx, stopPx));

        final WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                        | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON,
                PixelFormat.TRANSLUCENT
        );
        lp.gravity = Gravity.TOP | Gravity.CENTER_HORIZONTAL;
        lp.y = Math.round(28 * d);

        input.setOnTouchListener((v, ev) -> {
            if (ev.getAction() == MotionEvent.ACTION_DOWN) {
                lp.flags &= ~WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
                try { wm.updateViewLayout(container, lp); } catch (Exception ignored) {}
                input.requestFocus();
            }
            return false;
        });
        input.setOnEditorActionListener((v, actionId, event) -> {
            String txt = input.getText().toString().trim();
            if (!txt.isEmpty()) {
                A3melyWebAppActivity.triggerCallText(txt);
                input.setText("");
            }
            lp.flags |= WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
            try { wm.updateViewLayout(container, lp); } catch (Exception ignored) {}
            return true;
        });

        miniBtn.setOnClickListener(v -> {
            callCollapsed = true;
            dragGrip.setVisibility(View.GONE);
            input.setVisibility(View.GONE);
            miniBtn.setVisibility(View.GONE);
            stopBtn.setVisibility(View.GONE);
            lp.flags |= WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
            try { wm.updateViewLayout(container, lp); } catch (Exception ignored) {}
        });

        stopBtn.setOnClickListener(v -> {
            A3melyScreenAgentService.requestEmergencyStop();
            A3melyWebAppActivity.triggerCallStop();
            stopSelf();
        });
        android.widget.TextView banner = new android.widget.TextView(this);
        banner.setTextColor(Color.WHITE);
        banner.setTextSize(12f);
        banner.setGravity(Gravity.CENTER);
        banner.setMaxLines(3);
        banner.setPadding(Math.round(12 * d), Math.round(6 * d), Math.round(12 * d), Math.round(6 * d));
        banner.setVisibility(View.GONE);
        liveFeedbackBanner = banner;

        container.addView(pill);
        android.widget.LinearLayout.LayoutParams blp = new android.widget.LinearLayout.LayoutParams(
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT
        );
        blp.topMargin = Math.round(5 * d);
        container.addView(banner, blp);

        BubbleTouchListener dragListener = new BubbleTouchListener(this, wm, lp, Math.round(44 * d), d, container, dragGrip, input, miniBtn, stopBtn);
        container.setOnTouchListener(dragListener);
        pill.setOnTouchListener(dragListener);
        dragGrip.setOnTouchListener(dragListener);
        orb.setOnTouchListener(dragListener);
        bubbleView = container;
        try {
            wm.addView(container, lp);
        } catch (Exception ignored) {
            bubbleView = null;
        }
    }

    private void createBubble() {
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        if (wm == null) return;

        float density = getResources().getDisplayMetrics().density;
        int sizePx = Math.round(42 * density);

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

    void showDismissTarget() {
        if (dismissVisible || wm == null) return;
        float density = getResources().getDisplayMetrics().density;
        int targetSize = Math.round(58 * density);
        dismissView = new DismissTargetView(this);
        dismissView.setElevation(12f * density);

        WindowManager.LayoutParams dlp = new WindowManager.LayoutParams(
                targetSize,
                targetSize,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
                PixelFormat.TRANSLUCENT
        );
        dlp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        dlp.y = Math.round(44 * density);

        try {
            wm.addView(dismissView, dlp);
            dismissVisible = true;
        } catch (Exception ignored) {
            dismissView = null;
            dismissVisible = false;
        }
    }

    void setDismissHighlighted(boolean active) {
        if (dismissView != null) {
            dismissView.setActiveVisual(active);
        }
    }

    void hideDismissTarget() {
        if (wm != null && dismissView != null) {
            try { wm.removeView(dismissView); } catch (Exception ignored) {}
        }
        dismissView = null;
        dismissVisible = false;
    }

    void dismissBubbleAndStop() {
        hideDismissTarget();
        if (wm != null && bubbleView != null) {
            try { wm.removeView(bubbleView); } catch (Exception ignored) {}
            bubbleView = null;
        }
        try {
            getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .edit()
                    .putBoolean(KEY_BUBBLE_ENABLED, false)
                    .apply();
        } catch (Exception ignored) {
        }
        stopSelf();
    }

    @Override
    public void onDestroy() {
        uiHandler.removeCallbacks(hideFeedbackRunnable);
        liveInstance = null;
        liveInputView = null;
        liveFeedbackBanner = null;
        liveOrbView = null;
        try { stopForeground(true); } catch (Exception ignored) {}
        hideDismissTarget();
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

    // Custom Canvas vector microphone icon matching Web/App .vc-mic-btn (d8-safe static inner class, zero emoji)
    private static class MicBubbleView extends View {
        private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint micStrokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF capsuleRect = new RectF();
        private final RectF arcRect = new RectF();
        private boolean pressedState = false;
        private boolean overDismissState = false;
        private boolean mutedState = false;
        private boolean runningState = false;

        MicBubbleView(Context ctx) {
            super(ctx);
            bgPaint.setStyle(Paint.Style.FILL);
            ringPaint.setStyle(Paint.Style.STROKE);
            micStrokePaint.setStyle(Paint.Style.STROKE);
            micStrokePaint.setStrokeCap(Paint.Cap.ROUND);
            micStrokePaint.setStrokeJoin(Paint.Join.ROUND);
            applyStateColors();
        }

        void setMutedVisual(boolean muted) {
            if (mutedState != muted) {
                mutedState = muted;
                applyStateColors();
                invalidate();
            }
        }

        void setRunningVisual(boolean running) {
            if (runningState != running) {
                runningState = running;
                applyStateColors();
                invalidate();
            }
        }

        private void applyStateColors() {
            if (mutedState) {
                bgPaint.setColor(Color.parseColor("#E4E4E7"));
                ringPaint.setColor(Color.parseColor("#3371717A"));
                micStrokePaint.setColor(Color.parseColor("#71717A"));
            } else if (runningState) {
                bgPaint.setColor(Color.parseColor("#059669"));
                ringPaint.setColor(Color.parseColor("#5510B981"));
                micStrokePaint.setColor(Color.WHITE);
            } else {
                bgPaint.setColor(Color.parseColor("#18181B"));
                ringPaint.setColor(Color.parseColor("#26FFFFFF"));
                micStrokePaint.setColor(Color.WHITE);
            }
        }

        void setPressedVisual(boolean down) {
            if (pressedState != down) {
                pressedState = down;
                updateTransform();
                invalidate();
            }
        }

        void setOverDismissVisual(boolean over) {
            if (overDismissState != over) {
                overDismissState = over;
                updateTransform();
                invalidate();
            }
        }

        private void updateTransform() {
            setAlpha(pressedState ? 1.0f : 0.96f);
            float scale = overDismissState ? 0.84f : (pressedState ? 0.93f : 1.0f);
            setScaleX(scale);
            setScaleY(scale);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float w = getWidth();
            float h = getHeight();
            float cx = w * 0.5f;
            float cy = h * 0.5f;
            float strokeW = Math.max(1.5f, w * 0.045f);
            float radius = Math.min(cx, cy) - strokeW;

            canvas.drawCircle(cx, cy, radius, bgPaint);
            ringPaint.setStrokeWidth(runningState ? strokeW * 1.6f : strokeW);
            canvas.drawCircle(cx, cy, radius, ringPaint);

            // Crisp vector microphone matching Web/App SVG (rect 9,2,6,12 + arc + stem)
            float icon = Math.min(w, h) * 0.54f;
            float u = icon / 24f;
            float ox = cx - icon * 0.5f;
            float oy = cy - icon * 0.5f;
            micStrokePaint.setStrokeWidth(Math.max(1.8f, 2.15f * u));

            capsuleRect.set(ox + 9f * u, oy + 2.5f * u, ox + 15f * u, oy + 14f * u);
            canvas.drawRoundRect(capsuleRect, 3f * u, 3f * u, micStrokePaint);

            arcRect.set(ox + 5f * u, oy + 3.5f * u, ox + 19f * u, oy + 17.5f * u);
            canvas.drawArc(arcRect, 0f, 180f, false, micStrokePaint);

            canvas.drawLine(ox + 12f * u, oy + 17.5f * u, ox + 12f * u, oy + 21.2f * u, micStrokePaint);
            if (mutedState) {
                canvas.drawLine(ox + 4.5f * u, oy + 4.5f * u, ox + 19.5f * u, oy + 19.5f * u, micStrokePaint);
            }
        }
    }

    // Bottom-center circular '×' drag-to-dismiss target (d8-safe top-level static inner class)
    private static class DismissTargetView extends View {
        private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint xPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private boolean active = false;

        DismissTargetView(Context ctx) {
            super(ctx);
            fillPaint.setStyle(Paint.Style.FILL);
            ringPaint.setStyle(Paint.Style.STROKE);
            xPaint.setStyle(Paint.Style.STROKE);
            xPaint.setStrokeCap(Paint.Cap.ROUND);
            xPaint.setColor(Color.WHITE);
            applyColors();
        }

        void setActiveVisual(boolean isActive) {
            if (active != isActive) {
                active = isActive;
                applyColors();
                float s = isActive ? 1.16f : 1.0f;
                setScaleX(s);
                setScaleY(s);
                invalidate();
            }
        }

        private void applyColors() {
            fillPaint.setColor(Color.parseColor(active ? "#EBDC2626" : "#D90F172A"));
            ringPaint.setColor(Color.parseColor(active ? "#FCA5A5" : "#94A3B8"));
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float w = getWidth();
            float h = getHeight();
            float cx = w * 0.5f;
            float cy = h * 0.5f;
            float strokeW = Math.max(2.2f, w * 0.042f);
            float radius = Math.min(cx, cy) - strokeW;

            canvas.drawCircle(cx, cy, radius, fillPaint);
            ringPaint.setStrokeWidth(strokeW);
            canvas.drawCircle(cx, cy, radius, ringPaint);

            float arm = w * 0.16f;
            xPaint.setStrokeWidth(Math.max(2.6f, w * 0.055f));
            canvas.drawLine(cx - arm, cy - arm, cx + arm, cy + arm, xPaint);
            canvas.drawLine(cx + arm, cy - arm, cx - arm, cy + arm, xPaint);
        }
    }

    // Static inner class for d8 safety
    private static class BubbleTouchListener implements View.OnTouchListener {
        private final FloatingVoiceService svc;
        private final WindowManager wm;
        private final WindowManager.LayoutParams lp;
        private final int sizePx;
        private final float density;
        private final int edgeMarginPx;
        private final View windowRoot;
        private final View[] expandViews;
        private final Handler handler = new Handler(Looper.getMainLooper());
        private final Runnable showOnHoldRunnable;

        private int initX;
        private int initY;
        private float touchX;
        private float touchY;
        private long downTimeMs;
        private boolean isOverDismiss = false;
        private boolean holdTriggered = false;

        BubbleTouchListener(
                FloatingVoiceService svc,
                WindowManager wm,
                WindowManager.LayoutParams lp,
                int sizePx,
                float density
        ) {
            this(svc, wm, lp, sizePx, density, null);
        }

        BubbleTouchListener(
                FloatingVoiceService svc,
                WindowManager wm,
                WindowManager.LayoutParams lp,
                int sizePx,
                float density,
                View windowRoot,
                View... expandViews
        ) {
            this.svc = svc;
            this.wm = wm;
            this.lp = lp;
            this.sizePx = sizePx;
            this.density = density;
            this.edgeMarginPx = Math.round(12 * density);
            this.windowRoot = windowRoot;
            this.expandViews = expandViews;
            this.showOnHoldRunnable = () -> {
                holdTriggered = true;
                svc.showDismissTarget();
            };
        }

        private boolean isNearDismissZone(float rawX, float rawY) {
            DisplayMetrics dm = svc.getResources().getDisplayMetrics();
            float targetCenterX = dm.widthPixels * 0.5f;
            float targetCenterY = dm.heightPixels - (73f * density);
            float dx = rawX - targetCenterX;
            float dy = rawY - targetCenterY;
            float hitRadius = 76f * density;
            return (dx * dx + dy * dy) <= (hitRadius * hitRadius);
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
                isOverDismiss = false;
                holdTriggered = false;
                if (v instanceof MicBubbleView) {
                    ((MicBubbleView) v).setPressedVisual(true);
                    ((MicBubbleView) v).setOverDismissVisual(false);
                }
                handler.removeCallbacks(showOnHoldRunnable);
                handler.postDelayed(showOnHoldRunnable, 280L);
                return true;
            }
            if (action == MotionEvent.ACTION_MOVE) {
                float dx = Math.abs(event.getRawX() - touchX);
                float dy = Math.abs(event.getRawY() - touchY);
                if (dx > 14f || dy > 14f) {
                    handler.removeCallbacks(showOnHoldRunnable);
                    svc.showDismissTarget();
                }
                if (svc.callCapsuleMode) {
                    lp.x = initX + Math.round(event.getRawX() - touchX);
                } else {
                    lp.x = initX - Math.round(event.getRawX() - touchX);
                }
                lp.y = initY + Math.round(event.getRawY() - touchY);
                View winTargetMove = windowRoot != null ? windowRoot : v;
                try { wm.updateViewLayout(winTargetMove, lp); } catch (Exception ignored) {}

                boolean nowOver = isNearDismissZone(event.getRawX(), event.getRawY());
                if (nowOver != isOverDismiss) {
                    isOverDismiss = nowOver;
                    svc.setDismissHighlighted(nowOver);
                    if (v instanceof MicBubbleView) {
                        ((MicBubbleView) v).setOverDismissVisual(nowOver);
                    }
                    if (nowOver) {
                        try { v.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP); } catch (Exception ignored) {}
                    }
                }
                return true;
            }
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                handler.removeCallbacks(showOnHoldRunnable);
                if (v instanceof MicBubbleView) {
                    ((MicBubbleView) v).setPressedVisual(false);
                    ((MicBubbleView) v).setOverDismissVisual(false);
                }
                if (action == MotionEvent.ACTION_UP && isOverDismiss) {
                    try { v.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); } catch (Exception ignored) {}
                    svc.dismissBubbleAndStop();
                    return true;
                }
                svc.hideDismissTarget();

                float dx = Math.abs(event.getRawX() - touchX);
                float dy = Math.abs(event.getRawY() - touchY);
                if (action == MotionEvent.ACTION_UP && !holdTriggered && dx < 16f && dy < 16f && (System.currentTimeMillis() - downTimeMs) < 380L) {
                    try { v.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP); } catch (Exception ignored) {}
                    if (svc.callCapsuleMode) {
                        if (svc.callCollapsed) {
                            svc.callCollapsed = false;
                            if (expandViews != null) {
                                for (View ev : expandViews) {
                                    if (ev != null) ev.setVisibility(View.VISIBLE);
                                }
                            }
                            return true;
                        }
                        // Never launch VoiceCommandActivity or pull the user back into A3MELY!
                        svc.callMuted = !svc.callMuted;
                        if (svc.liveOrbView != null) {
                            svc.liveOrbView.setMutedVisual(svc.callMuted);
                        }
                        if (svc.liveInputView != null && svc.liveInputView.getText().length() == 0) {
                            svc.liveInputView.setHint(svc.callMuted ? "المايك مكتوم" : "اتكلم أو اكتب أمر...");
                        }
                        A3melyWebAppActivity.triggerCallToggleMute();
                    }
                } else {
                    View winTarget = windowRoot != null ? windowRoot : v;
                    DisplayMetrics dm = svc.getResources().getDisplayMetrics();
                    if (svc.callCapsuleMode) {
                        int maxOffset = Math.max(0, (dm.widthPixels - Math.max(winTarget.getWidth(), sizePx)) / 2 - edgeMarginPx);
                        if (lp.x > maxOffset) lp.x = maxOffset;
                        if (lp.x < -maxOffset) lp.x = -maxOffset;
                    } else {
                        int maxRightX = Math.max(edgeMarginPx, dm.widthPixels - sizePx - edgeMarginPx);
                        int centerFromRight = lp.x + (sizePx / 2);
                        lp.x = (centerFromRight > dm.widthPixels / 2) ? maxRightX : edgeMarginPx;
                    }
                    int minY = Math.round(24 * dm.density);
                    int maxY = Math.max(minY, dm.heightPixels - sizePx - Math.round(80 * dm.density));
                    if (lp.y < minY) lp.y = minY;
                    if (lp.y > maxY) lp.y = maxY;
                    try { wm.updateViewLayout(winTarget, lp); } catch (Exception ignored) {}
                }
                return true;
            }
            return false;
        }
    }
}
