package ai.vora.a3mely;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.app.KeyguardManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Path;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * On-demand Universal Screen Reader & App Automator for A3MELY Companion (v40.0).
 * - Strictly user-enabled via Android Accessibility Settings.
 * - Does ZERO passive background logging: only reads/acts when the user sends a command.
 * - Redacts password fields automatically (`node.isPassword()`).
 * - Enables full end-to-end completion inside ANY installed app (Notes, WhatsApp, Settings, etc.)
 *   with zero manual copy/paste or Save taps required from the user.
 */
public class A3melyScreenAgentService extends AccessibilityService {
    private static volatile A3melyScreenAgentService instance;
    private static volatile boolean automationRunning = false;
    private static volatile boolean userAborted = false;
    private static volatile long lastAgentActionMs = 0L;
    private static volatile long lastUiChangeMs = 0L;
    private static volatile long uiChangeSeq = 0L;
    private static volatile long lastChainClickMs = 0L;
    private static volatile List<NodeEntry> lastSnapshotEntries = new ArrayList<>();

    public static void requestEmergencyStop() {
        userAborted = true;
    }

    private static final class NodeEntry {
        final int index;
        final AccessibilityNodeInfo node;
        final String tag;
        final String label;
        final String resId;
        final boolean editable;
        final boolean clickable;
        final int cx;
        final int cy;

        NodeEntry(int index, AccessibilityNodeInfo node, String tag, String label, String resId, boolean editable, boolean clickable, int cx, int cy) {
            this.index = index;
            this.node = node;
            this.tag = tag;
            this.label = label;
            this.resId = resId;
            this.editable = editable;
            this.clickable = clickable;
            this.cx = cx;
            this.cy = cy;
        }
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) return;
        int et = event.getEventType();
        if (et == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
                || et == AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED
                || et == AccessibilityEvent.TYPE_VIEW_FOCUSED
                || et == AccessibilityEvent.TYPE_VIEW_SCROLLED) {
            lastUiChangeMs = System.currentTimeMillis();
            uiChangeSeq++;
        }
        // Yield immediately if the user physically touches the screen while automation is running
        // (ignore events within 420ms of our own injected action).
        if (automationRunning
                && et == AccessibilityEvent.TYPE_TOUCH_INTERACTION_START
                && (System.currentTimeMillis() - lastAgentActionMs) > 420L) {
            userAborted = true;
        }
    }

    /** Event-driven UI settle: wakes early once an Accessibility change arrives and quiets down. */
    private static void waitForUiSettle(long beforeSeq, long minWaitMs, long maxWaitMs) {
        long t0 = System.currentTimeMillis();
        long deadline = t0 + Math.max(minWaitMs, maxWaitMs);
        sleepQuiet(minWaitMs);
        while (System.currentTimeMillis() < deadline && !userAborted) {
            if (uiChangeSeq > beforeSeq && (System.currentTimeMillis() - lastUiChangeMs) >= 75L) {
                return;
            }
            sleepQuiet(25L);
        }
    }

    @Override
    public void onInterrupt() {
        // Nothing to interrupt.
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        instance = null;
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        instance = null;
        super.onDestroy();
    }

    public static boolean isConnected() {
        return instance != null;
    }

    /**
     * Picks the real foreground target application window, skipping our own PiP overlay
     * (`ai.vora.a3mely`), the soft keyboard (IME), and system bars.
     */
    private static AccessibilityNodeInfo getTargetAppRoot(A3melyScreenAgentService svc) {
        boolean locked = false;
        try {
            KeyguardManager km = (KeyguardManager) svc.getSystemService(Context.KEYGUARD_SERVICE);
            locked = (km != null && km.isKeyguardLocked());
        } catch (Exception ignored) {}
        try {
            List<AccessibilityWindowInfo> windows = svc.getWindows();
            if (windows != null) {
                AccessibilityNodeInfo bestNonSelf = null;
                int bestLayer = Integer.MIN_VALUE;
                AccessibilityNodeInfo keyguardRoot = null;
                AccessibilityNodeInfo fallbackApp = null;
                for (AccessibilityWindowInfo w : windows) {
                    if (w == null) continue;
                    int wt = w.getType();
                    AccessibilityNodeInfo r = w.getRoot();
                    if (r == null) continue;
                    String pkg = r.getPackageName() != null ? r.getPackageName().toString() : "";
                    if (locked && wt == AccessibilityWindowInfo.TYPE_SYSTEM && "com.android.systemui".equals(pkg)) {
                        keyguardRoot = r;
                        continue;
                    }
                    if (wt != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
                    if (!"ai.vora.a3mely".equals(pkg)) {
                        int layer = w.getLayer() + (w.isFocused() ? 1000 : 0) + (w.isActive() ? 500 : 0);
                        if (layer > bestLayer) {
                            bestLayer = layer;
                            bestNonSelf = r;
                        }
                    } else if (fallbackApp == null) {
                        fallbackApp = r;
                    }
                }
                if (locked && keyguardRoot != null) return keyguardRoot;
                if (bestNonSelf != null) return bestNonSelf;
                if (fallbackApp != null) return fallbackApp;
            }
        } catch (Exception ignored) {}
        return svc.getRootInActiveWindow();
    }

    private static final String UNLOCK_PREFS = "a3mely_unlock_vault";
    private static final String UNLOCK_KEY = "saved_pin_v1";

    private static String obfuscatePin(String raw) {
        if (raw == null || raw.isEmpty()) return "";
        byte[] b = raw.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] k = "A3MELY_LOCAL_PIN_KEY_V1".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] out = new byte[b.length];
        for (int i = 0; i < b.length; i++) {
            out[i] = (byte) (b[i] ^ k[i % k.length]);
        }
        return Base64.encodeToString(out, Base64.NO_WRAP);
    }

    private static String deobfuscatePin(String enc) {
        if (enc == null || enc.isEmpty()) return "";
        try {
            byte[] b = Base64.decode(enc, Base64.NO_WRAP);
            byte[] k = "A3MELY_LOCAL_PIN_KEY_V1".getBytes(java.nio.charset.StandardCharsets.UTF_8);
            byte[] out = new byte[b.length];
            for (int i = 0; i < b.length; i++) {
                out[i] = (byte) (b[i] ^ k[i % k.length]);
            }
            return new String(out, java.nio.charset.StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }

    private static boolean hasPinOrPasswordUi(List<NodeEntry> entries) {
        int digitsFound = 0;
        for (NodeEntry e : entries) {
            if (e.editable) return true;
            String lbl = e.label == null ? "" : e.label.trim();
            String rid = e.resId == null ? "" : e.resId.toLowerCase(Locale.ROOT);
            if (lbl.matches("[0-9]") || rid.matches(".*(?:key|digit)[_]?[0-9]$")) {
                digitsFound++;
                if (digitsFound >= 3) return true;
            }
        }
        return false;
    }

    @SuppressWarnings("deprecation")
    public static DeviceExecutor.ExecResult unlockScreenWithPin(String pin) {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: فعّل خدمة التحكم الذكي في تطبيق اعملي أولاً."
            );
        }
        android.content.SharedPreferences prefs = svc.getSharedPreferences(UNLOCK_PREFS, Context.MODE_PRIVATE);
        String code = pin == null ? "" : pin.trim();
        if ("clear".equalsIgnoreCase(code) || "delete".equalsIgnoreCase(code)) {
            prefs.edit().remove(UNLOCK_KEY).apply();
            return new DeviceExecutor.ExecResult(true, "تم مسح رمز القفل المحفوظ من الموبايل ✅");
        }
        if (!code.isEmpty()) {
            prefs.edit().putString(UNLOCK_KEY, obfuscatePin(code)).apply();
        } else {
            code = deobfuscatePin(prefs.getString(UNLOCK_KEY, ""));
        }

        try {
            PowerManager pm = (PowerManager) svc.getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                PowerManager.WakeLock wl = pm.newWakeLock(
                        PowerManager.FULL_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP | PowerManager.ON_AFTER_RELEASE,
                        "a3mely:unlock_wake"
                );
                wl.acquire(5000L);
            }
        } catch (Exception ignored) {}
        sleepQuiet(550);

        KeyguardManager km = (KeyguardManager) svc.getSystemService(Context.KEYGUARD_SERVICE);
        if (km != null && !km.isKeyguardLocked()) {
            return new DeviceExecutor.ExecResult(true, "الموبايل مفتوح بالفعل ✅");
        }

        // Auto-reveal PIN/password screen with up to 3 adaptive bottom-edge swipes
        DisplayMetrics dm = svc.getResources().getDisplayMetrics();
        int w = Math.max(400, dm.widthPixels);
        int h = Math.max(800, dm.heightPixels);
        List<NodeEntry> entries = new ArrayList<>();
        for (int attempt = 0; attempt < 3; attempt++) {
            AccessibilityNodeInfo curRoot = getTargetAppRoot(svc);
            entries.clear();
            if (curRoot != null) collectVisibleNodes(curRoot, entries, 0);
            if (hasPinOrPasswordUi(entries)) break;

            int sx = (attempt == 1) ? (int) (w * 0.72f) : (w / 2);
            int sy = (int) (h * 0.90f);
            int ey = (int) (h * 0.16f);
            dispatchSwipeGesture(svc, sx, sy, sx, ey, 380L);
            sleepQuiet(620);
            if (km != null && !km.isKeyguardLocked()) {
                return new DeviceExecutor.ExecResult(true, "تم فتح قفل الموبايل بنجاح ✅");
            }
        }

        if (code.isEmpty()) {
            boolean stillLocked = km != null && km.isKeyguardLocked();
            return new DeviceExecutor.ExecResult(
                    !stillLocked,
                    stillLocked ? "تم إيقاظ الشاشة — قولي رمز القفل مرة واحدة عشان أحفظه وأفتحلك الموبايل تلقائياً بعد كده." : "تم فتح الشاشة ✅"
            );
        }

        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        entries.clear();
        if (root != null) collectVisibleNodes(root, entries, 0);

        if (!entries.isEmpty()) {
            NodeEntry pwField = null;
            for (NodeEntry e : entries) {
                if (e.editable) {
                    pwField = e;
                    break;
                }
            }
            if (pwField != null && !code.matches("\\d{4,8}")) {
                Bundle args = new Bundle();
                args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, code);
                pwField.node.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
                pwField.node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
                sleepQuiet(180);
                pressImeEnterOnFocused(svc);
            } else {
                for (int i = 0; i < code.length(); i++) {
                    String digit = String.valueOf(code.charAt(i));
                    boolean tapped = false;
                    for (NodeEntry e : entries) {
                        String lbl = e.label == null ? "" : e.label.trim();
                        String rid = e.resId == null ? "" : e.resId.toLowerCase(Locale.ROOT);
                        if (digit.equals(lbl) || lbl.startsWith(digit + " ") || ("key" + digit).equals(rid) || rid.endsWith("_" + digit)) {
                            AccessibilityNodeInfo tgt = findClickableAncestor(e.node);
                            if (tgt == null) tgt = e.node;
                            tapped = tgt.performAction(AccessibilityNodeInfo.ACTION_CLICK);
                            if (!tapped && (e.cx > 0 || e.cy > 0)) {
                                tapped = dispatchTapGesture(svc, e.cx, e.cy, 60L);
                            }
                            if (tapped) break;
                        }
                    }
                    sleepQuiet(110);
                }
                sleepQuiet(250);
                if (km != null && km.isKeyguardLocked()) {
                    for (NodeEntry e : entries) {
                        String rid = e.resId == null ? "" : e.resId.toLowerCase(Locale.ROOT);
                        String lbl = e.label == null ? "" : e.label.trim().toLowerCase(Locale.ROOT);
                        if (rid.contains("key_enter") || rid.contains("ok") || rid.contains("confirm")
                                || "ok".equals(lbl) || "enter".equals(lbl) || "done".equals(lbl) || "موافق".equals(lbl) || "✓".equals(lbl)) {
                            AccessibilityNodeInfo tgt = findClickableAncestor(e.node);
                            if (tgt == null) tgt = e.node;
                            if (!tgt.performAction(AccessibilityNodeInfo.ACTION_CLICK) && (e.cx > 0 || e.cy > 0)) {
                                dispatchTapGesture(svc, e.cx, e.cy, 60L);
                            }
                            break;
                        }
                    }
                }
            }
        }
        sleepQuiet(520);
        boolean unlocked = (km == null || !km.isKeyguardLocked());
        return new DeviceExecutor.ExecResult(
                unlocked,
                unlocked ? "تم فتح قفل الموبايل وحفظ الرمز بأمان على جهازك ✅" : "تعذر فتح القفل — تأكد من الرمز أو إن شاشة القفل بتقبل الإدخال."
        );
    }

    public static DeviceExecutor.ExecResult readScreenSnapshot() {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: لتفعيل قراءة الشاشة وتنفيذ الأوامر بالكامل داخل التطبيقات، افتح تطبيق اعملي واضغط على «تفعيل التحكم الذكي في التطبيقات» مرة واحدة."
            );
        }
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) {
            sleepQuiet(450);
            root = getTargetAppRoot(svc);
        }
        if (root == null) {
            return new DeviceExecutor.ExecResult(false, "FAILED: الشاشة مقفولة أو لا توجد نافذة تطبيق مفتوحة حالياً.");
        }
        String pkg = root.getPackageName() != null ? root.getPackageName().toString() : "unknown";
        List<NodeEntry> entries = new ArrayList<>();
        // Freefall layer priority: include higher-layer popups/reaction bars of the same app FIRST
        try {
            List<AccessibilityWindowInfo> wins = svc.getWindows();
            if (wins != null) {
                for (AccessibilityWindowInfo w : wins) {
                    if (w == null || w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
                    AccessibilityNodeInfo wr = w.getRoot();
                    if (wr == null || wr.equals(root)) continue;
                    String wpkg = wr.getPackageName() != null ? wr.getPackageName().toString() : "";
                    if (pkg.equals(wpkg)) {
                        collectVisibleNodes(wr, entries, 0);
                    }
                }
            }
        } catch (Exception ignored) {}
        collectVisibleNodes(root, entries, 0);
        lastSnapshotEntries = new ArrayList<>(entries);

        StringBuilder sb = new StringBuilder();
        sb.append("APP: ").append(pkg).append("\nELEMENTS:\n");
        for (NodeEntry e : entries) {
            sb.append("[#").append(e.index).append("] [").append(e.tag).append("] ").append(e.label);
            if (e.node != null && e.node.isFocused()) {
                sb.append(" [focused]");
            }
            if (e.node != null && e.node.isCheckable() && e.node.isChecked()) {
                sb.append(" [checked]");
            }
            if (!e.resId.isEmpty()) {
                sb.append(" (id:").append(e.resId).append(")");
            }
            if (e.cx > 0 || e.cy > 0) {
                sb.append(" @(").append(e.cx).append(",").append(e.cy).append(")");
            }
            sb.append("\n");
        }
        if (entries.isEmpty()) {
            sb.append("(لا توجد عناصر نصية ظاهرة حالياً)\n");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    @SuppressWarnings("deprecation")
    public static void keepScreenAwakeBriefly(android.content.Context ctx, long durationMs) {
        if (ctx == null) return;
        try {
            android.os.PowerManager pm = (android.os.PowerManager) ctx.getSystemService(android.content.Context.POWER_SERVICE);
            if (pm != null) {
                long ms = Math.max(5000L, Math.min(durationMs, 35000L));
                android.os.PowerManager.WakeLock wl = pm.newWakeLock(
                        android.os.PowerManager.SCREEN_DIM_WAKE_LOCK
                                | android.os.PowerManager.ACQUIRE_CAUSES_WAKEUP
                                | android.os.PowerManager.ON_AFTER_RELEASE,
                        "A3mely:ActiveTaskScreen"
                );
                wl.setReferenceCounted(false);
                wl.acquire(ms);
            }
        } catch (Exception ignored) {
        }
    }

    public static DeviceExecutor.ExecResult runAutomationSteps(JSONArray steps) {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: لتفعيل قراءة الشاشة وتنفيذ الأوامر بالكامل داخل التطبيقات، افتح تطبيق اعملي واضغط على «تفعيل التحكم الذكي في التطبيقات» مرة واحدة."
            );
        }
        keepScreenAwakeBriefly(svc, 25000L);
        if (steps == null || steps.length() == 0) {
            return readScreenSnapshot();
        }

        DeviceExecutor.ExecResult beforeSnap = readScreenSnapshot();
        String beforeText = beforeSnap.ok ? beforeSnap.message : "";
        StringBuilder log = new StringBuilder();
        int maxSteps = Math.min(steps.length(), 15);
        int succeeded = 0;

        userAborted = false;
        automationRunning = true;
        lastChainClickMs = 0L;
        try {
        for (int i = 0; i < maxSteps; i++) {
            if (userAborted) {
                return new DeviceExecutor.ExecResult(
                        false,
                        "USER_ABORTED: تم إيقاف التحكم فوراً وتسليم الشاشة لك."
                );
            }
            JSONObject st = steps.optJSONObject(i);
            if (st == null) continue;
            lastAgentActionMs = System.currentTimeMillis();
            String op = st.optString("op", "").trim().toLowerCase(Locale.ROOT);
            String target = st.optString("target", "").trim();
            String text = st.optString("text", "");
            int waitMs = st.optInt("ms", 550);

            if ("wait".equals(op)) {
                sleepQuiet(Math.max(100, Math.min(waitMs, 4000)));
                log.append("• wait ").append(waitMs).append("ms OK\n");
                succeeded++;
                continue;
            }
            if ("back".equals(op)) {
                long seq0 = uiChangeSeq;
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_BACK);
                log.append("• back: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                waitForUiSettle(seq0, 60L, 260L);
                continue;
            }
            if ("home".equals(op)) {
                long seq0 = uiChangeSeq;
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_HOME);
                log.append("• home: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                waitForUiSettle(seq0, 60L, 240L);
                continue;
            }
            if ("recents".equals(op)) {
                long seq0 = uiChangeSeq;
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_RECENTS);
                log.append("• recents: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                waitForUiSettle(seq0, 120L, 520L);
                continue;
            }
            if ("scroll_down".equals(op) || "scroll_up".equals(op)) {
                long seq0 = uiChangeSeq;
                boolean ok = performScroll(svc, "scroll_down".equals(op));
                log.append("• ").append(op).append(": ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                waitForUiSettle(seq0, 60L, 240L);
                continue;
            }
            if ("scroll_xy".equals(op)) {
                int sx = st.optInt("x", 540);
                int sy = st.optInt("y", 1000);
                int dy = st.optInt("dy", 400);
                int y2 = Math.max(80, sy - (dy > 0 ? 600 : -600));
                boolean ok = dispatchSwipeGesture(svc, sx, sy, sx, y2, 260);
                log.append("• scroll_xy: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(260);
                continue;
            }
            if ("click".equals(op) || "double_click".equals(op)) {
                long seq0 = uiChangeSeq;
                boolean ok = clickMatchingNode(svc, target, false);
                if (ok && "double_click".equals(op)) {
                    sleepQuiet(60);
                    clickMatchingNode(svc, target, false);
                }
                log.append("• ").append(op).append("(").append(target).append("): ").append(ok ? "OK" : "NOT_FOUND").append("\n");
                if (ok) {
                    succeeded++;
                    lastChainClickMs = System.currentTimeMillis();
                }
                waitForUiSettle(seq0, 65L, Math.max(110, Math.min(waitMs, 420)));
                continue;
            }
            if ("long_click".equals(op) || "long_press".equals(op)) {
                boolean ok = clickMatchingNode(svc, target, true);
                log.append("• long_click(").append(target).append("): ").append(ok ? "OK" : "NOT_FOUND").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(180, Math.min(waitMs, 1000)));
                continue;
            }
            if ("tap_xy".equals(op) || "double_xy".equals(op) || "long_xy".equals(op)) {
                int x = st.optInt("x", -1);
                int y = st.optInt("y", -1);
                long dur = "long_xy".equals(op) ? 580L : 60L;
                boolean ok = x >= 0 && y >= 0 && dispatchTapGesture(svc, x, y, dur);
                if (ok && "double_xy".equals(op)) {
                    sleepQuiet(60);
                    dispatchTapGesture(svc, x, y, 60L);
                }
                log.append("• ").append(op).append("(").append(x).append(",").append(y).append("): ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(110, Math.min(waitMs, 1000)));
                continue;
            }
            if ("swipe".equals(op) || "drag".equals(op)) {
                int x1 = st.optInt("x1", 540);
                int y1 = st.optInt("y1", 1500);
                int x2 = st.optInt("x2", 540);
                int y2 = st.optInt("y2", 500);
                int dur = Math.max(120, Math.min(st.optInt("ms", 280), 1200));
                boolean ok = dispatchSwipeGesture(svc, x1, y1, x2, y2, dur);
                log.append("• ").append(op).append(": ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(260);
                continue;
            }
            if ("type".equals(op) || "clear_and_type".equals(op)) {
                boolean submit = st.optBoolean("submit", st.optBoolean("press_enter", false));
                boolean clearFirst = "clear_and_type".equals(op) || st.optBoolean("clear_first", false);
                boolean ok = typeIntoMatchingNode(svc, target, text, submit, clearFirst);
                log.append("• ").append(clearFirst ? "clear_and_type(" : "type(").append(target.isEmpty() ? "active_input" : target).append("): ")
                        .append(ok ? "OK" : "NO_EDIT_FIELD").append("\n");
                if (ok) succeeded++;
                sleepQuiet(submit ? 200 : 110);
                continue;
            }
            if ("enter".equals(op) || "submit".equals(op)) {
                boolean ok = pressImeEnterOnFocused(svc);
                log.append("• enter: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(190);
                continue;
            }
            if ("read".equals(op)) {
                succeeded++;
            }
        }
        } finally {
            automationRunning = false;
        }
        if (userAborted) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "USER_ABORTED: تم إيقاف التحكم فوراً وتسليم الشاشة لك."
            );
        }

        DeviceExecutor.ExecResult finalSnap = readScreenSnapshot();
        String afterText = finalSnap.ok ? finalSnap.message : "";
        boolean changed = !beforeText.equals(afterText);
        String combined = "STEPS_EXECUTED (" + succeeded + "/" + maxSteps + ") | SCREEN_CHANGED: " + changed + "\n"
                + log.toString().trim()
                + "\n\nCURRENT_SCREEN:\n"
                + finalSnap.message;
        return new DeviceExecutor.ExecResult(succeeded > 0, combined);
    }

    private static boolean clickMatchingNode(A3melyScreenAgentService svc, String query, boolean longClick) {
        String q = query == null ? "" : query.trim();
        NodeEntry match = null;

        // 1. Freefall-grade Handle Cache + stale_target check for #N references:
        //    NEVER click a random shifted button when the live feed changes!
        if (q.startsWith("#") || q.matches("\\d{1,4}")) {
            int idx = -1;
            try {
                idx = Integer.parseInt(q.startsWith("#") ? q.substring(1) : q);
            } catch (Exception ignored) {}
            if (idx > 0) {
                List<NodeEntry> cached = lastSnapshotEntries;
                for (NodeEntry ce : cached) {
                    if (ce.index == idx) {
                        boolean stillValid = false;
                        try {
                            if (ce.node != null && ce.node.refresh()) {
                                CharSequence t = ce.node.getText();
                                CharSequence d = ce.node.getContentDescription();
                                String liveLbl = (t != null && t.length() > 0) ? t.toString().trim()
                                        : (d != null ? d.toString().trim() : "");
                                stillValid = ce.label.isEmpty() || liveLbl.isEmpty()
                                        || liveLbl.equalsIgnoreCase(ce.label)
                                        || liveLbl.contains(ce.label)
                                        || ce.label.contains(liveLbl);
                            }
                        } catch (Exception ignored) {}
                        if (stillValid) {
                            match = ce;
                        } else {
                            // Node shifted! Fallback ONLY by exact label match in fresh tree, NEVER by index!
                            if (!ce.label.isEmpty()) {
                                AccessibilityNodeInfo freshRoot = getTargetAppRoot(svc);
                                if (freshRoot != null) {
                                    List<NodeEntry> fresh = new ArrayList<>();
                                    collectVisibleNodes(freshRoot, fresh, 0);
                                    for (NodeEntry fe : fresh) {
                                        if (fe.label.equalsIgnoreCase(ce.label)) {
                                            match = fe;
                                            break;
                                        }
                                    }
                                }
                            }
                        }
                        break;
                    }
                }
            }
        }

        // 2. Label-based lookup (includes popup windows first)
        if (match == null && !(q.startsWith("#") || q.matches("\\d{1,4}"))) {
            AccessibilityNodeInfo root = getTargetAppRoot(svc);
            if (root == null) return false;
            List<NodeEntry> entries = new ArrayList<>();
            try {
                String pkg = root.getPackageName() != null ? root.getPackageName().toString() : "";
                List<AccessibilityWindowInfo> wins = svc.getWindows();
                if (wins != null) {
                    for (AccessibilityWindowInfo w : wins) {
                        if (w == null || w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
                        AccessibilityNodeInfo wr = w.getRoot();
                        if (wr == null || wr.equals(root)) continue;
                        String wpkg = wr.getPackageName() != null ? wr.getPackageName().toString() : "";
                        if (pkg.equals(wpkg)) collectVisibleNodes(wr, entries, 0);
                    }
                }
            } catch (Exception ignored) {}
            collectVisibleNodes(root, entries, 0);
            match = findBestEntry(entries, q, false);
        }

        if (match == null) return false;
        if (match.cx > 0 || match.cy > 0) {
            TapRippleOverlay.show(svc, match.cx, match.cy, longClick ? TapRippleOverlay.KIND_LONG : TapRippleOverlay.KIND_TAP);
        }
        AccessibilityNodeInfo target = findClickableAncestor(match.node);
        if (target == null) target = match.node;
        int act = longClick ? AccessibilityNodeInfo.ACTION_LONG_CLICK : AccessibilityNodeInfo.ACTION_CLICK;
        boolean ok = target.performAction(act);
        if (!ok && (match.cx > 0 || match.cy > 0)) {
            ok = dispatchTapGesture(svc, match.cx, match.cy, longClick ? 600 : 70);
        }
        return ok;
    }

    private static boolean dispatchTapGesture(A3melyScreenAgentService svc, int x, int y, long durationMs) {
        try {
            TapRippleOverlay.show(svc, x, y, durationMs >= 350L ? TapRippleOverlay.KIND_LONG : TapRippleOverlay.KIND_TAP);
            Path p = new Path();
            p.moveTo((float) x, (float) y);
            GestureDescription.StrokeDescription stroke =
                    new GestureDescription.StrokeDescription(p, 0L, Math.max(50L, durationMs));
            GestureDescription gd = new GestureDescription.Builder().addStroke(stroke).build();
            return svc.dispatchGesture(gd, null, null);
        } catch (Exception e) {
            return false;
        }
    }

    private static boolean dispatchSwipeGesture(A3melyScreenAgentService svc, int x1, int y1, int x2, int y2, long durationMs) {
        try {
            Path p = new Path();
            p.moveTo((float) x1, (float) y1);
            p.lineTo((float) x2, (float) y2);
            GestureDescription.StrokeDescription stroke =
                    new GestureDescription.StrokeDescription(p, 0L, Math.max(100L, durationMs));
            GestureDescription gd = new GestureDescription.Builder().addStroke(stroke).build();
            return svc.dispatchGesture(gd, null, null);
        } catch (Exception e) {
            return false;
        }
    }

    /** Re-query a FRESH accessibility tree for the focused (or first visible) EditText. */
    private static AccessibilityNodeInfo findLiveEditField(A3melyScreenAgentService svc, long budgetMs) {
        long deadline = System.currentTimeMillis() + Math.max(0L, budgetMs);
        do {
            AccessibilityNodeInfo fresh = getTargetAppRoot(svc);
            if (fresh != null) {
                AccessibilityNodeInfo focused = fresh.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                if (focused != null && focused.isEditable()) return focused;
                List<NodeEntry> live = new ArrayList<>();
                collectVisibleNodes(fresh, live, 0);
                for (NodeEntry e : live) {
                    if (e.editable && e.node != null) return e.node;
                }
            }
            if (System.currentTimeMillis() >= deadline) break;
            sleepQuiet(150);
        } while (true);
        return null;
    }

    private static boolean typeIntoMatchingNode(A3melyScreenAgentService svc, String targetQuery, String textToType, boolean submit, boolean clearFirst) {
        // Action-chaining fix: after a click in the same chain (e.g. `press #1` then `type #1`), the cached
        // #N handle points at the OLD tree. Re-query the NEW tree and type into the live EditText instead
        // of re-clicking the stale node (which opened random menus) or failing with NO_EDIT_FIELD.
        if (System.currentTimeMillis() - lastChainClickMs < 3000L) {
            lastChainClickMs = 0L;
            sleepQuiet(350);
            AccessibilityNodeInfo live = findLiveEditField(svc, 900L);
            if (live != null) {
                return setTextOnNode(svc, live, textToType, submit, clearFirst);
            }
        }
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) {
            sleepQuiet(400);
            root = getTargetAppRoot(svc);
        }
        if (root == null) return false;
        List<NodeEntry> entries = new ArrayList<>();
        collectVisibleNodes(root, entries, 0);

        NodeEntry match = null;
        // 1. Handle-cache + live refresh verification for #N targets (never type into a shifted field!)
        String tq = targetQuery == null ? "" : targetQuery.trim();
        if (tq.startsWith("#") || tq.matches("\\d{1,4}")) {
            int idx = -1;
            try { idx = Integer.parseInt(tq.startsWith("#") ? tq.substring(1) : tq); } catch (Exception ignored) {}
            if (idx > 0) {
                for (NodeEntry ce : lastSnapshotEntries) {
                    if (ce.index == idx && ce.node != null) {
                        try {
                            if (ce.node.refresh()) {
                                match = ce;
                            }
                        } catch (Exception ignored) {}
                        break;
                    }
                }
            }
        }
        if (match == null && !tq.isEmpty()) {
            match = findBestEntry(entries, tq, true);
            if (match == null) {
                match = findBestEntry(entries, tq, false);
            }
        }
        if (match == null) {
            for (NodeEntry e : entries) {
                if (e.editable && e.node.isFocused()) {
                    match = e;
                    break;
                }
            }
        }
        if (match == null) {
            for (NodeEntry e : entries) {
                if (e.editable) {
                    match = e;
                    break;
                }
            }
        }
        if (match == null) return false;
        if (match.cx > 0 || match.cy > 0) {
            TapRippleOverlay.show(svc, match.cx, match.cy, TapRippleOverlay.KIND_TYPE);
        }

        AccessibilityNodeInfo input = match.node;
        if (!match.editable) {
            // Clicking a fake search pill/button (Maps/YouTube/WhatsApp/Play Store) spawns a NEW EditText!
            AccessibilityNodeInfo clickTgt = findClickableAncestor(input);
            if (clickTgt == null) clickTgt = input;
            boolean clicked = clickTgt.performAction(AccessibilityNodeInfo.ACTION_CLICK);
            if (!clicked && (match.cx > 0 || match.cy > 0)) {
                dispatchTapGesture(svc, match.cx, match.cy, 80);
            }
            AccessibilityNodeInfo spawnedEdit = null;
            boolean fallbackTapped = !clicked;
            long waitDeadline = System.currentTimeMillis() + 1250L;
            while (System.currentTimeMillis() < waitDeadline) {
                sleepQuiet(150);
                AccessibilityNodeInfo freshRoot = getTargetAppRoot(svc);
                if (freshRoot != null) {
                    AccessibilityNodeInfo focused = freshRoot.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                    if (focused != null && focused.isEditable()) {
                        spawnedEdit = focused;
                        break;
                    }
                    List<NodeEntry> freshEntries = new ArrayList<>();
                    collectVisibleNodes(freshRoot, freshEntries, 0);
                    for (NodeEntry fe : freshEntries) {
                        if (fe.editable) {
                            spawnedEdit = fe.node;
                            break;
                        }
                    }
                    if (spawnedEdit != null) break;
                }
                if (!fallbackTapped && (match.cx > 0 || match.cy > 0) && (waitDeadline - System.currentTimeMillis()) < 650L) {
                    fallbackTapped = true;
                    dispatchTapGesture(svc, match.cx, match.cy, 70);
                }
            }
            if (spawnedEdit != null) {
                input = spawnedEdit;
                input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
            } else {
                // Fallback: pick the nearest visible EditText node on screen instead of failing with NO_EDIT_FIELD
                NodeEntry nearestEdit = null;
                long bestDist = Long.MAX_VALUE;
                for (NodeEntry e : entries) {
                    if (!e.editable || e.node == null) continue;
                    long dx = (long) (e.cx - match.cx);
                    long dy = (long) (e.cy - match.cy);
                    long d2 = dx * dx + dy * dy;
                    if (d2 < bestDist) {
                        bestDist = d2;
                        nearestEdit = e;
                    }
                }
                if (nearestEdit != null) {
                    input = nearestEdit.node;
                    input.performAction(AccessibilityNodeInfo.ACTION_CLICK);
                    input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
                    sleepQuiet(120);
                }
            }
        } else {
            input.performAction(AccessibilityNodeInfo.ACTION_CLICK);
            input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
            sleepQuiet(150);
        }
        return setTextOnNode(svc, input, textToType, submit, clearFirst);
    }

    private static boolean setTextOnNode(A3melyScreenAgentService svc, AccessibilityNodeInfo input, String textToType, boolean submit, boolean clearFirst) {
        if (input == null) return false;
        input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        if (clearFirst) {
            Bundle clearArgs = new Bundle();
            clearArgs.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, "");
            input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, clearArgs);
            sleepQuiet(80);
        }

        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, textToType);
        boolean ok = input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        if (!ok) {
            // Universal fallback for custom Compose/WebView inputs that ignore ACTION_SET_TEXT: Clipboard + ACTION_PASTE
            try {
                final String clipText = textToType == null ? "" : textToType;
                new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> {
                    try {
                        android.content.ClipboardManager cm = (android.content.ClipboardManager) svc.getSystemService(Context.CLIPBOARD_SERVICE);
                        if (cm != null) {
                            cm.setPrimaryClip(android.content.ClipData.newPlainText("A3MELY", clipText));
                        }
                    } catch (Throwable ignored) {}
                });
                sleepQuiet(120);
                input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
                ok = input.performAction(AccessibilityNodeInfo.ACTION_PASTE);
            } catch (Throwable ignored) {}
        }
        if (ok && submit && android.os.Build.VERSION.SDK_INT >= 30) {
            sleepQuiet(220);
            input.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
        }
        return ok;
    }

    private static boolean pressImeEnterOnFocused(A3melyScreenAgentService svc) {
        if (android.os.Build.VERSION.SDK_INT < 30) return false;
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) return false;
        AccessibilityNodeInfo focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (focused == null) return false;
        return focused.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
    }

    private static boolean performScroll(A3melyScreenAgentService svc, boolean forward) {
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) return false;
        AccessibilityNodeInfo scroller = findFirstScrollable(root, 0);
        if (scroller == null) return false;
        return scroller.performAction(
                forward ? AccessibilityNodeInfo.ACTION_SCROLL_FORWARD : AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
        );
    }

    private static AccessibilityNodeInfo findFirstScrollable(AccessibilityNodeInfo node, int depth) {
        if (node == null || depth > 14) return null;
        if (node.isScrollable()) return node;
        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            AccessibilityNodeInfo found = findFirstScrollable(node.getChild(i), depth + 1);
            if (found != null) return found;
        }
        return null;
    }

    private static AccessibilityNodeInfo findClickableAncestor(AccessibilityNodeInfo node) {
        AccessibilityNodeInfo cur = node;
        int hops = 0;
        while (cur != null && hops < 6) {
            if (cur.isClickable()) return cur;
            cur = cur.getParent();
            hops++;
        }
        return null;
    }

    private static NodeEntry findBestEntry(List<NodeEntry> entries, String rawQuery, boolean editableOnly) {
        String q = rawQuery == null ? "" : rawQuery.trim();
        if (q.isEmpty()) return null;

        // Exact element index (#4 or 4)
        String idxStr = q.startsWith("#") ? q.substring(1) : q;
        if (idxStr.matches("\\d+")) {
            int wanted = Integer.parseInt(idxStr);
            for (NodeEntry e : entries) {
                if (e.index == wanted && (!editableOnly || e.editable)) {
                    return e;
                }
            }
        }

        String normQ = norm(q);
        // Pass 1: exact match on label or resource id
        for (NodeEntry e : entries) {
            if (editableOnly && !e.editable) continue;
            if (norm(e.label).equals(normQ) || (!e.resId.isEmpty() && e.resId.toLowerCase(Locale.ROOT).equals(normQ))) {
                return e;
            }
        }
        // Pass 2: substring match on label or resource id
        for (NodeEntry e : entries) {
            if (editableOnly && !e.editable) continue;
            String nl = norm(e.label);
            String rid = e.resId.toLowerCase(Locale.ROOT);
            if (nl.contains(normQ) || (nl.length() >= 2 && normQ.contains(nl)) || (!rid.isEmpty() && rid.contains(normQ))) {
                return e;
            }
        }
        return null;
    }

    private static void collectVisibleNodes(AccessibilityNodeInfo node, List<NodeEntry> out, int depth) {
        if (node == null || depth > 28 || out.size() >= 110) return;
        if (!node.isVisibleToUser()) return;

        boolean editable = node.isEditable();
        boolean clickable = node.isClickable() || node.isCheckable();
        boolean isPwd = node.isPassword();

        String text = isPwd ? "[PASSWORD_REDACTED]" : safeStr(node.getText());
        String desc = safeStr(node.getContentDescription());
        String hint = isPwd ? "" : safeStr(node.getHintText());
        String rawId = safeStr(node.getViewIdResourceName());
        String shortId = rawId.contains("/") ? rawId.substring(rawId.indexOf('/') + 1) : rawId;

        StringBuilder lbl = new StringBuilder();
        if (!text.isEmpty()) lbl.append(text);
        if (!desc.isEmpty() && !desc.equals(text)) {
            if (lbl.length() > 0) lbl.append(" | ");
            lbl.append(desc);
        }
        if (!hint.isEmpty() && !hint.equals(text) && !hint.equals(desc)) {
            if (lbl.length() > 0) lbl.append(" | ");
            lbl.append("hint:").append(hint);
        }

        String label = lbl.toString().trim();
        if (label.length() > 90) {
            label = label.substring(0, 90) + "…";
        }

        // Prioritize interactive controls (EDIT/BTN) over static TXT so feed buttons (e.g. Like/Comment) are never truncated!
        boolean isInteractive = editable || clickable;
        boolean allowStaticTxt = !isInteractive && !label.isEmpty() && out.size() < 45;
        if (isInteractive && (!label.isEmpty() || !shortId.isEmpty() || editable) || allowStaticTxt) {
            String tag = editable ? "EDIT" : (clickable ? "BTN" : "TXT");
            String finalLabel = label.isEmpty() ? shortId : label;
            if (!finalLabel.isEmpty() || editable) {
                Rect r = new Rect();
                node.getBoundsInScreen(r);
                int cx = r.isEmpty() ? 0 : r.centerX();
                int cy = r.isEmpty() ? 0 : r.centerY();
                out.add(new NodeEntry(out.size() + 1, node, tag, finalLabel.isEmpty() ? "input" : finalLabel, shortId, editable, clickable, cx, cy));
            }
        }

        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            collectVisibleNodes(node.getChild(i), out, depth + 1);
            if (out.size() >= 110) break;
        }
    }

    private static String safeStr(CharSequence cs) {
        if (cs == null) return "";
        return cs.toString().replace("\r", " ").replace("\n", " ").trim();
    }

    private static String norm(String s) {
        if (s == null) return "";
        return s.trim()
                .toLowerCase(Locale.ROOT)
                .replace('أ', 'ا')
                .replace('إ', 'ا')
                .replace('آ', 'ا')
                .replace('ة', 'ه')
                .replace('ى', 'ي')
                .replaceAll("\\s+", " ");
    }

    public static DeviceExecutor.ExecResult clearRecentApps(android.content.Context ctx) {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(false, "فعّل صلاحية التحكم في الشاشة (Accessibility) من إعدادات التطبيق عشان أقدر أقفل التطبيقات المفتوحة وأفضي الرام.");
        }
        android.app.ActivityManager am = (android.app.ActivityManager) ctx.getSystemService(android.content.Context.ACTIVITY_SERVICE);
        long beforeMb = -1L;
        if (am != null) {
            android.app.ActivityManager.MemoryInfo mi = new android.app.ActivityManager.MemoryInfo();
            am.getMemoryInfo(mi);
            beforeMb = mi.availMem / (1024L * 1024L);
        }
        long seq0 = uiChangeSeq;
        boolean opened = svc.performGlobalAction(GLOBAL_ACTION_RECENTS);
        if (!opened) {
            return new DeviceExecutor.ExecResult(false, "تعذر فتح قائمة التطبيقات المفتوحة على الهاتف.");
        }
        waitForUiSettle(seq0, 260L, 750L);
        String[] labels = new String[]{
                "إغلاق الكل", "مسح الكل", "إزالة الكل", "تنظيف", "إغلاق التطبيقات",
                "Close all", "Clear all", "Dismiss all", "Clean all"
        };
        boolean clicked = false;
        for (String lbl : labels) {
            if (clickMatchingNode(svc, lbl, false)) {
                clicked = true;
                break;
            }
        }
        if (!clicked) {
            // Stock Android / Pixel keeps "Clear all" at the far left of Recents
            dispatchSwipeGesture(svc, 150, 900, 950, 900, 240L);
            sleepQuiet(400L);
            for (String lbl : labels) {
                if (clickMatchingNode(svc, lbl, false)) {
                    clicked = true;
                    break;
                }
            }
        }
        if (!clicked) {
            svc.performGlobalAction(GLOBAL_ACTION_HOME);
            return new DeviceExecutor.ExecResult(false, "فتحت التطبيقات المفتوحة لكن لم أجد زر «إغلاق الكل» — ربما لا توجد تطبيقات مفتوحة حالياً.");
        }
        sleepQuiet(750L);
        long afterMb = -1L;
        if (am != null) {
            android.app.ActivityManager.MemoryInfo mi2 = new android.app.ActivityManager.MemoryInfo();
            am.getMemoryInfo(mi2);
            afterMb = mi2.availMem / (1024L * 1024L);
        }
        if (beforeMb > 0 && afterMb > 0) {
            long gained = Math.max(0L, afterMb - beforeMb);
            String afterGb = String.format(java.util.Locale.US, "%.2f", afterMb / 1024.0);
            if (gained > 20) {
                return new DeviceExecutor.ExecResult(true, "تم إغلاق التطبيقات المفتوحة وتفريغ " + gained + " ميجابايت — الرام المتاح الآن: " + afterGb + " جيجابايت.");
            }
            return new DeviceExecutor.ExecResult(true, "تم إغلاق التطبيقات المفتوحة — الرام المتاح الآن: " + afterGb + " جيجابايت.");
        }
        return new DeviceExecutor.ExecResult(true, "تم إغلاق التطبيقات المفتوحة وتنظيف الرام بنجاح.");
    }

    public static DeviceExecutor.ExecResult captureScreenSnapshot() {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: خدمة قراءة الشاشة غير مفعلة حالياً."
            );
        }
        if (Build.VERSION.SDK_INT < 30) {
            return new DeviceExecutor.ExecResult(false, "SCREENSHOT_UNSUPPORTED: يتطلب Android 11 أو أحدث.");
        }
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicReference<String> outRef = new AtomicReference<>("");
        final AtomicReference<String> errRef = new AtomicReference<>("");
        try {
            svc.takeScreenshot(
                    Display.DEFAULT_DISPLAY,
                    svc.getMainExecutor(),
                    new AccessibilityService.TakeScreenshotCallback() {
                        @Override
                        public void onSuccess(AccessibilityService.ScreenshotResult result) {
                            Bitmap hwBmp = null;
                            Bitmap swBmp = null;
                            Bitmap scaled = null;
                            HardwareBuffer hb = null;
                            try {
                                hb = result.getHardwareBuffer();
                                hwBmp = Bitmap.wrapHardwareBuffer(hb, result.getColorSpace());
                                if (hwBmp != null) {
                                    int origW = hwBmp.getWidth();
                                    int origH = hwBmp.getHeight();
                                    swBmp = hwBmp.copy(Bitmap.Config.ARGB_8888, false);
                                    Bitmap src = swBmp != null ? swBmp : hwBmp;
                                    int maxW = 520;
                                    if (origW > maxW && origW > 0) {
                                        int targetH = Math.max(1, (int) Math.round(origH * (maxW / (double) origW)));
                                        scaled = Bitmap.createScaledBitmap(src, maxW, targetH, true);
                                        src = scaled;
                                    }
                                    ByteArrayOutputStream baos = new ByteArrayOutputStream();
                                    src.compress(Bitmap.CompressFormat.JPEG, 50, baos);
                                    String b64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP);
                                    outRef.set("SCREENSHOT_B64:" + origW + "x" + origH + ":" + b64);
                                } else {
                                    errRef.set("تعذر قراءة صورة الشاشة.");
                                }
                            } catch (Throwable t) {
                                errRef.set(String.valueOf(t.getMessage()));
                            } finally {
                                if (scaled != null && scaled != swBmp) scaled.recycle();
                                if (swBmp != null) swBmp.recycle();
                                if (hwBmp != null) hwBmp.recycle();
                                if (hb != null) hb.close();
                                latch.countDown();
                            }
                        }

                        @Override
                        public void onFailure(int errorCode) {
                            errRef.set("errorCode=" + errorCode);
                            latch.countDown();
                        }
                    }
            );
            latch.await(3500, TimeUnit.MILLISECONDS);
        } catch (Throwable t) {
            return new DeviceExecutor.ExecResult(false, "تعذر التقاط الشاشة: " + t.getMessage());
        }
        String payload = outRef.get();
        if (payload != null && !payload.isEmpty()) {
            return new DeviceExecutor.ExecResult(true, payload);
        }
        return new DeviceExecutor.ExecResult(false, "تعذر التقاط لقطة الشاشة: " + errRef.get());
    }

    private static void sleepQuiet(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
