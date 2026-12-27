package ai.vora.a3mely;

import android.accessibilityservice.AccessibilityService;
import android.os.Bundle;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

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

    private static final class NodeEntry {
        final int index;
        final AccessibilityNodeInfo node;
        final String tag;
        final String label;
        final String resId;
        final boolean editable;
        final boolean clickable;

        NodeEntry(int index, AccessibilityNodeInfo node, String tag, String label, String resId, boolean editable, boolean clickable) {
            this.index = index;
            this.node = node;
            this.tag = tag;
            this.label = label;
            this.resId = resId;
            this.editable = editable;
            this.clickable = clickable;
        }
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        // On-demand only: no passive background capture or battery drain.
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

    public static DeviceExecutor.ExecResult readScreenSnapshot() {
        A3melyScreenAgentService svc = instance;
        if (svc == null) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "ACCESSIBILITY_REQUIRED: لتفعيل قراءة الشاشة وتنفيذ الأوامر بالكامل داخل التطبيقات، افتح تطبيق اعملي واضغط على «تفعيل التحكم الذكي في التطبيقات» مرة واحدة."
            );
        }
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
        if (root == null) {
            sleepQuiet(450);
            root = svc.getRootInActiveWindow();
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
            if (!e.resId.isEmpty()) {
                sb.append(" (id:").append(e.resId).append(")");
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

        StringBuilder log = new StringBuilder();
        int maxSteps = Math.min(steps.length(), 15);
        int succeeded = 0;

        for (int i = 0; i < maxSteps; i++) {
            JSONObject st = steps.optJSONObject(i);
            if (st == null) continue;
            String op = st.optString("op", "").trim().toLowerCase(Locale.ROOT);
            String target = st.optString("target", "").trim();
            String text = st.optString("text", "");
            int waitMs = st.optInt("ms", 550);

            if ("wait".equals(op)) {
                sleepQuiet(Math.max(150, Math.min(waitMs, 4000)));
                log.append("• wait ").append(waitMs).append("ms OK\n");
                succeeded++;
                continue;
            }
            if ("back".equals(op)) {
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_BACK);
                log.append("• back: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(500);
                continue;
            }
            if ("home".equals(op)) {
                boolean ok = svc.performGlobalAction(GLOBAL_ACTION_HOME);
                log.append("• home: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(400);
                continue;
            }
            if ("scroll_down".equals(op) || "scroll_up".equals(op)) {
                boolean ok = performScroll(svc, "scroll_down".equals(op));
                log.append("• ").append(op).append(": ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(450);
                continue;
            }
            if ("click".equals(op)) {
                boolean ok = clickMatchingNode(svc, target);
                log.append("• click(").append(target).append("): ").append(ok ? "OK" : "NOT_FOUND").append("\n");
                if (ok) succeeded++;
                sleepQuiet(Math.max(350, Math.min(waitMs, 2000)));
                continue;
            }
            if ("type".equals(op)) {
                boolean submit = st.optBoolean("submit", st.optBoolean("press_enter", false));
                boolean ok = typeIntoMatchingNode(svc, target, text, submit);
                log.append("• type(").append(target.isEmpty() ? "active_input" : target).append("): ")
                        .append(ok ? "OK" : "NO_EDIT_FIELD").append("\n");
                if (ok) succeeded++;
                sleepQuiet(submit ? 650 : 350);
                continue;
            }
            if ("enter".equals(op) || "submit".equals(op)) {
                boolean ok = pressImeEnterOnFocused(svc);
                log.append("• enter: ").append(ok ? "OK" : "FAIL").append("\n");
                if (ok) succeeded++;
                sleepQuiet(600);
                continue;
            }
            if ("read".equals(op)) {
                succeeded++;
            }
        }

        DeviceExecutor.ExecResult finalSnap = readScreenSnapshot();
        String combined = "STEPS_EXECUTED (" + succeeded + "/" + maxSteps + "):\n"
                + log.toString().trim()
                + "\n\nCURRENT_SCREEN:\n"
                + (finalSnap.ok ? finalSnap.message : finalSnap.message);
        return new DeviceExecutor.ExecResult(succeeded > 0, combined);
    }

    private static boolean clickMatchingNode(A3melyScreenAgentService svc, String query) {
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
        if (root == null) return false;
        List<NodeEntry> entries = new ArrayList<>();
        collectVisibleNodes(root, entries, 0);

        NodeEntry match = findBestEntry(entries, query, false);
        if (match == null) return false;
        AccessibilityNodeInfo target = findClickableAncestor(match.node);
        if (target == null) target = match.node;
        return target.performAction(AccessibilityNodeInfo.ACTION_CLICK);
    }

    private static boolean typeIntoMatchingNode(A3melyScreenAgentService svc, String targetQuery, String textToType, boolean submit) {
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
        if (root == null) {
            sleepQuiet(400);
            root = svc.getRootInActiveWindow();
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
            // Prefer currently focused editable node, otherwise first editable node on screen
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
        input.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        input.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        sleepQuiet(150);

        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, textToType);
        boolean ok = input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        if (ok && submit && android.os.Build.VERSION.SDK_INT >= 30) {
            sleepQuiet(150);
            input.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
        }
        return ok;
    }

    private static boolean pressImeEnterOnFocused(A3melyScreenAgentService svc) {
        if (android.os.Build.VERSION.SDK_INT < 30) return false;
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
        if (root == null) return false;
        AccessibilityNodeInfo focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (focused == null) return false;
        return focused.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
    }

    private static boolean performScroll(A3melyScreenAgentService svc, boolean forward) {
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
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
        if (node == null || depth > 16 || out.size() >= 70) return;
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
                out.add(new NodeEntry(out.size() + 1, node, tag, finalLabel, shortId, editable, clickable));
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

    private static void sleepQuiet(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
