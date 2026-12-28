package ai.vora.a3mely;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.graphics.Bitmap;
import android.graphics.Path;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.Bundle;
import android.util.Base64;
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
        // Yield immediately if the user physically touches the screen while automation is running
        // (ignore events within 420ms of our own injected action).
        if (automationRunning && event != null) {
            int et = event.getEventType();
            if (et == AccessibilityEvent.TYPE_TOUCH_INTERACTION_START
                    && (System.currentTimeMillis() - lastAgentActionMs) > 420L) {
                userAborted = true;
            }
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
        try {
            List<AccessibilityWindowInfo> windows = svc.getWindows();
            if (windows != null) {
                AccessibilityNodeInfo bestNonSelf = null;
                int bestLayer = Integer.MIN_VALUE;
                AccessibilityNodeInfo fallbackApp = null;
                for (AccessibilityWindowInfo w : windows) {
                    if (w == null || w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
                    AccessibilityNodeInfo r = w.getRoot();
                    if (r == null) continue;
                    String pkg = r.getPackageName() != null ? r.getPackageName().toString() : "";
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
                if (bestNonSelf != null) return bestNonSelf;
                if (fallbackApp != null) return fallbackApp;
            }
        } catch (Exception ignored) {}
        return svc.getRootInActiveWindow();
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
        collectVisibleNodes(root, entries, 0);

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

    public static DeviceExecutor.ExecResult runAutomationSteps(JSONArray steps) {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: لتفعيل قراءة الشاشة وتنفيذ الأوامر بالكامل داخل التطبيقات، افتح تطبيق اعملي واضغط على «تفعيل التحكم الذكي في التطبيقات» مرة واحدة."
            );
        }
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
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_BACK);
                log.append("• back: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(280);
                continue;
            }
            if ("home".equals(op)) {
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_HOME);
                log.append("• home: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(260);
                continue;
            }
            if ("scroll_down".equals(op) || "scroll_up".equals(op)) {
                boolean ok = performScroll(svc, "scroll_down".equals(op));
                log.append("• ").append(op).append(": ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(260);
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
                boolean ok = clickMatchingNode(svc, target, false);
                if (ok && "double_click".equals(op)) {
                    sleepQuiet(70);
                    clickMatchingNode(svc, target, false);
                }
                log.append("• ").append(op).append("(").append(target).append("): ").append(ok ? "OK" : "NOT_FOUND").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(180, Math.min(waitMs, 1500)));
                continue;
            }
            if ("long_click".equals(op) || "long_press".equals(op)) {
                boolean ok = clickMatchingNode(svc, target, true);
                log.append("• long_click(").append(target).append("): ").append(ok ? "OK" : "NOT_FOUND").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(260, Math.min(waitMs, 1500)));
                continue;
            }
            if ("tap_xy".equals(op) || "double_xy".equals(op) || "long_xy".equals(op)) {
                int x = st.optInt("x", -1);
                int y = st.optInt("y", -1);
                long dur = "long_xy".equals(op) ? 620L : 70L;
                boolean ok = x >= 0 && y >= 0 && dispatchTapGesture(svc, x, y, dur);
                if (ok && "double_xy".equals(op)) {
                    sleepQuiet(70);
                    dispatchTapGesture(svc, x, y, 70L);
                }
                log.append("• ").append(op).append("(").append(x).append(",").append(y).append("): ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(180, Math.min(waitMs, 1500)));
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
            if ("type".equals(op)) {
                boolean submit = st.optBoolean("submit", st.optBoolean("press_enter", false));
                boolean ok = typeIntoMatchingNode(svc, target, text, submit);
                log.append("• type(").append(target.isEmpty() ? "active_input" : target).append("): ")
                        .append(ok ? "OK" : "NO_EDIT_FIELD").append("\n");
                if (ok) succeeded++;
                sleepQuiet(submit ? 340 : 180);
                continue;
            }
            if ("enter".equals(op) || "submit".equals(op)) {
                boolean ok = pressImeEnterOnFocused(svc);
                log.append("• enter: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(320);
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
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) return false;
        List<NodeEntry> entries = new ArrayList<>();
        collectVisibleNodes(root, entries, 0);

        NodeEntry match = findBestEntry(entries, query, false);
        if (match == null) return false;
        AccessibilityNodeInfo target = findClickableAncestor(match.node);
        if (target == null) target = match.node;
        int act = longClick ? AccessibilityNodeInfo.ACTION_LONG_CLICK : AccessibilityNodeInfo.ACTION_CLICK;
        boolean ok = target.performAction(act);
        if (!ok && (match.cx > 0 || match.cy > 0)) {
            ok = dispatchTapGesture(svc, match.cx, match.cy, longClick ? 650 : 80);
        }
        return ok;
    }

    private static boolean dispatchTapGesture(A3melyScreenAgentService svc, int x, int y, long durationMs) {
        try {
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

    private static boolean typeIntoMatchingNode(A3melyScreenAgentService svc, String targetQuery, String textToType, boolean submit) {
        AccessibilityNodeInfo root = getTargetAppRoot(svc);
        if (root == null) {
            sleepQuiet(400);
            root = getTargetAppRoot(svc);
        }
        if (root == null) return false;
        List<NodeEntry> entries = new ArrayList<>();
        collectVisibleNodes(root, entries, 0);

        NodeEntry match = null;
        if (targetQuery != null && !targetQuery.trim().isEmpty()) {
            match = findBestEntry(entries, targetQuery, true);
            if (match == null) {
                match = findBestEntry(entries, targetQuery, false);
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

        AccessibilityNodeInfo input = match.node;
        if (!match.editable) {
            // Clicking a search bar/button (e.g. WhatsApp/Facebook) often spawns a NEW EditText!
            AccessibilityNodeInfo clickTgt = findClickableAncestor(input);
            if (clickTgt == null) clickTgt = input;
            boolean clicked = clickTgt.performAction(AccessibilityNodeInfo.ACTION_CLICK);
            if (!clicked && (match.cx > 0 || match.cy > 0)) {
                dispatchTapGesture(svc, match.cx, match.cy, 80);
            }
            sleepQuiet(320);
            AccessibilityNodeInfo freshRoot = getTargetAppRoot(svc);
            if (freshRoot != null) {
                AccessibilityNodeInfo focused = freshRoot.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                if (focused != null && focused.isEditable()) {
                    input = focused;
                } else {
                    List<NodeEntry> freshEntries = new ArrayList<>();
                    collectVisibleNodes(freshRoot, freshEntries, 0);
                    for (NodeEntry fe : freshEntries) {
                        if (fe.editable) {
                            input = fe.node;
                            break;
                        }
                    }
                }
            }
        } else {
            input.performAction(AccessibilityNodeInfo.ACTION_CLICK);
            input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
            sleepQuiet(150);
        }

        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, textToType);
        boolean ok = input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        if (ok && submit && android.os.Build.VERSION.SDK_INT >= 30) {
            sleepQuiet(180);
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
        if (node == null || depth > 28 || out.size() >= 120) return;
        if (!node.isVisibleToUser()) return;

        boolean editable = node.isEditable();
        boolean clickable = node.isClickable();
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

        if (editable || (clickable && (!label.isEmpty() || !shortId.isEmpty())) || !label.isEmpty()) {
            String tag = editable ? "EDIT" : (clickable ? "BTN" : "TXT");
            String finalLabel = label.isEmpty() ? shortId : label;
            if (!finalLabel.isEmpty()) {
                Rect r = new Rect();
                node.getBoundsInScreen(r);
                int cx = r.isEmpty() ? 0 : r.centerX();
                int cy = r.isEmpty() ? 0 : r.centerY();
                out.add(new NodeEntry(out.size() + 1, node, tag, finalLabel, shortId, editable, clickable, cx, cy));
            }
        }

        int count = node.getChildCount();
        for (int i = 0; i < count; i++) {
            collectVisibleNodes(node.getChild(i), out, depth + 1);
            if (out.size() >= 70) break;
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
                                    int maxW = 720;
                                    if (origW > maxW && origW > 0) {
                                        int targetH = Math.max(1, (int) Math.round(origH * (maxW / (double) origW)));
                                        scaled = Bitmap.createScaledBitmap(src, maxW, targetH, true);
                                        src = scaled;
                                    }
                                    ByteArrayOutputStream baos = new ByteArrayOutputStream();
                                    src.compress(Bitmap.CompressFormat.JPEG, 62, baos);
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
