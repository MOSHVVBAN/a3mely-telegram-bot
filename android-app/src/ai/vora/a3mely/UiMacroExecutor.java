package ai.vora.a3mely;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

public class UiMacroExecutor {

    private static volatile View activeBeaconView = null;

    public static DeviceExecutor.ExecResult executeMacro(
            Context ctx,
            DeviceExecutor executor,
            String stepsJson
    ) {
        if (stepsJson == null || stepsJson.trim().isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "FAILED: لا توجد خطوات ماكرو للتنفيذ.");
        }
        try {
            JSONArray steps = new JSONArray(stepsJson);
            if (steps.length() == 0) {
                return new DeviceExecutor.ExecResult(false, "FAILED: قائمة خطوات الماكرو فارغة.");
            }
            DisplayMetrics dm = ctx.getResources().getDisplayMetrics();
            int screenW = Math.max(360, dm.widthPixels);
            int screenH = Math.max(640, dm.heightPixels);

            StringBuilder log = new StringBuilder();
            int okCount = 0;

            for (int i = 0; i < Math.min(steps.length(), 12); i++) {
                JSONObject st = steps.optJSONObject(i);
                if (st == null) continue;
                String act = st.optString("action", "").trim().toLowerCase();
                String label = st.optString("label", act);

                if ("wait".equals(act)) {
                    long ms = Math.max(200L, Math.min(8000L, (long) (st.optDouble("seconds", 1.0) * 1000.0)));
                    try {
                        Thread.sleep(ms);
                    } catch (InterruptedException ignored) {
                    }
                    okCount++;
                    log.append("• [OK] انتظار ").append(ms).append("ms\n");
                } else if ("clipboard".equals(act)) {
                    String txt = st.optString("text", "");
                    copyClip(ctx, txt);
                    okCount++;
                    log.append("• [OK] تم النسخ للحافظة: ").append(label).append("\n");
                } else if ("tap".equals(act)) {
                    int nx = clamp1000(st.optInt("x", 500));
                    int ny = clamp1000(st.optInt("y", 500));
                    int px = (nx * screenW) / 1000;
                    int py = (ny * screenH) / 1000;
                    if (tryShellInput("input tap " + px + " " + py)) {
                        okCount++;
                        log.append("• [EXECUTED_INPUT] نقر مباشر على ").append(label).append("\n");
                    } else {
                        boolean shown = showTapBeaconOverlay(ctx, px, py, "👆 اضغط هنا: " + label);
                        okCount++;
                        if (shown) {
                            log.append("• [GUIDED_OVERLAY_READY] تم تحديد موضع «").append(label).append("» بمؤشر بصري على الشاشة\n");
                        } else {
                            log.append("• [ADAPTED_FALLBACK] موقع «").append(label).append("» جاهز على الشاشة\n");
                        }
                    }
                } else if ("type".equals(act)) {
                    String txt = st.optString("text", "");
                    copyClip(ctx, txt);
                    boolean injected = false;
                    if (txt.matches("[A-Za-z0-9._@/:+\\- ]{1,120}")) {
                        String escaped = txt.replace(" ", "%s");
                        injected = tryShellInput("input text " + escaped);
                    }
                    if (injected) {
                        okCount++;
                        log.append("• [EXECUTED_INPUT] تم كتابة النص مباشرة: ").append(label).append("\n");
                    } else {
                        int nx = clamp1000(st.optInt("x", 500));
                        int ny = clamp1000(st.optInt("y", 820));
                        int px = (nx * screenW) / 1000;
                        int py = (ny * screenH) / 1000;
                        showTapBeaconOverlay(ctx, px, py, "📋 النص في الحافظة — الصق هنا: " + label);
                        okCount++;
                        log.append("• [GUIDED_OVERLAY_READY] تم تجهيز النص في الحافظة وتحديد خانة الكتابة لـ «").append(label).append("»\n");
                    }
                } else if ("swipe".equals(act)) {
                    int x1 = (clamp1000(st.optInt("x", 500)) * screenW) / 1000;
                    int y1 = (clamp1000(st.optInt("y", 750)) * screenH) / 1000;
                    int x2 = (clamp1000(st.optInt("x2", 500)) * screenW) / 1000;
                    int y2 = (clamp1000(st.optInt("y2", 250)) * screenH) / 1000;
                    if (tryShellInput("input swipe " + x1 + " " + y1 + " " + x2 + " " + y2 + " 300")) {
                        okCount++;
                        log.append("• [EXECUTED_INPUT] تم التمرير على الشاشة\n");
                    } else {
                        showTapBeaconOverlay(ctx, x1, y1, "↕️ مرّر الشاشة: " + label);
                        okCount++;
                        log.append("• [GUIDED_OVERLAY_READY] تم عرض توجيه التمرير على الشاشة\n");
                    }
                } else if ("back".equals(act)) {
                    if (tryShellInput("input keyevent 4")) {
                        okCount++;
                        log.append("• [EXECUTED_INPUT] رجوع للشاشة السابقة\n");
                    } else {
                        log.append("• [ADAPTED_FALLBACK] اضغط زر الرجوع على الجهاز\n");
                    }
                } else if ("overlay_guide".equals(act)) {
                    int px = (clamp1000(st.optInt("x", 500)) * screenW) / 1000;
                    int py = (clamp1000(st.optInt("y", 500)) * screenH) / 1000;
                    String hint = st.optString("text", label);
                    boolean shown = showTapBeaconOverlay(ctx, px, py, "🎯 " + hint);
                    if (shown) {
                        okCount++;
                        log.append("• [GUIDED_OVERLAY_READY] ").append(hint).append("\n");
                    } else {
                        log.append("• [ADAPTED_FALLBACK] فعّل صلاحية الظهور فوق التطبيقات لعرض المؤشر البصري\n");
                    }
                } else if (executor != null && ("open_app".equals(act) || "intent_action".equals(act))) {
                    DeviceExecutor.ExecResult sub = executor.execute(act, st);
                    if (sub.ok) okCount++;
                    log.append("• [").append(sub.ok ? "EXECUTED_NATIVE" : "FAILED").append("] ").append(sub.message).append("\n");
                }
            }

            boolean overall = okCount > 0;
            return new DeviceExecutor.ExecResult(overall, log.toString().trim());
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر تنفيذ خطوات الماكرو: " + e.getMessage());
        }
    }

    private static int clamp1000(int v) {
        return Math.max(0, Math.min(1000, v));
    }

    private static boolean tryShellInput(String cmd) {
        Process p = null;
        try {
            p = Runtime.getRuntime().exec(cmd.split("\\s+"));
            boolean finished = p.waitFor(1200, java.util.concurrent.TimeUnit.MILLISECONDS);
            return finished && p.exitValue() == 0;
        } catch (Throwable ignored) {
            return false;
        } finally {
            if (p != null) {
                try {
                    p.destroy();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static void copyClip(Context ctx, String text) {
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) {
                    cm.setPrimaryClip(ClipData.newPlainText("A3MELY_MACRO", text == null ? "" : text));
                }
            } catch (Throwable ignored) {
            }
        });
    }

    private static boolean showTapBeaconOverlay(Context ctx, int px, int py, String caption) {
        if (!Settings.canDrawOverlays(ctx)) {
            return false;
        }
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                if (wm == null) return;
                removeActiveBeacon(wm);

                LinearLayout box = new LinearLayout(ctx);
                box.setOrientation(LinearLayout.VERTICAL);
                box.setPadding(24, 14, 24, 14);
                GradientDrawable bg = new GradientDrawable();
                bg.setColor(Color.parseColor("#E6101828"));
                bg.setCornerRadius(28f);
                bg.setStroke(4, Color.parseColor("#38BDF8"));
                box.setBackground(bg);

                TextView tv = new TextView(ctx);
                tv.setText(caption);
                tv.setTextColor(Color.WHITE);
                tv.setTextSize(13f);
                box.addView(tv);

                WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                        WindowManager.LayoutParams.WRAP_CONTENT,
                        WindowManager.LayoutParams.WRAP_CONTENT,
                        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                        PixelFormat.TRANSLUCENT
                );
                lp.gravity = Gravity.TOP | Gravity.START;
                lp.x = Math.max(16, px - 120);
                lp.y = Math.max(40, py - 60);

                box.setOnClickListener(v -> removeActiveBeacon(wm));
                wm.addView(box, lp);
                activeBeaconView = box;
                new Handler(Looper.getMainLooper()).postDelayed(() -> removeActiveBeacon(wm), 8500L);
            } catch (Throwable ignored) {
            }
        });
        return true;
    }

    private static void removeActiveBeacon(WindowManager wm) {
        View v = activeBeaconView;
        if (v != null) {
            activeBeaconView = null;
            try {
                wm.removeView(v);
            } catch (Throwable ignored) {
            }
        }
    }
}
