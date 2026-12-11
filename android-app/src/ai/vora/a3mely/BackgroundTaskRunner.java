package ai.vora.a3mely;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.BatteryManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

public class BackgroundTaskRunner {

    private static final String PREF_KEY = "a3mely_bg_tasks_v1";
    private static final ScheduledExecutorService SCHEDULER = Executors.newScheduledThreadPool(2);
    private static final Map<String, ScheduledFuture<?>> ACTIVE_FUTURES = new ConcurrentHashMap<>();

    public static DeviceExecutor.ExecResult scheduleOrRunTask(
            Context ctx,
            DeviceExecutor executor,
            JSONObject params
    ) {
        try {
            String taskId = params.optString("task_id", "bg_" + (System.currentTimeMillis() % 1000000L));
            String taskName = params.optString("task_name", "مهمة خلفية");
            String stepsRaw = params.optString("steps_json", "[]");
            String condition = params.optString("condition", "always").trim().toLowerCase(Locale.ROOT);
            long delaySec = Math.max(0L, Math.min(86400L, params.optLong("delay_seconds", 0L)));
            long intervalMin = Math.max(0L, Math.min(1440L, params.optLong("interval_minutes", 0L)));

            JSONArray steps = new JSONArray(stepsRaw);
            if (steps.length() == 0) {
                return new DeviceExecutor.ExecResult(false, "FAILED: لا توجد خطوات للتشغيل في المهمة الخلفية.");
            }

            JSONObject meta = new JSONObject();
            meta.put("task_id", taskId);
            meta.put("task_name", taskName);
            meta.put("condition", condition);
            meta.put("delay_seconds", delaySec);
            meta.put("interval_minutes", intervalMin);
            meta.put("steps_count", steps.length());
            meta.put("status", delaySec == 0L && intervalMin == 0L ? "running" : "scheduled");
            meta.put("last_log", "");
            saveTaskRecord(ctx, meta);

            Runnable job = () -> {
                if (!checkCondition(ctx, condition)) {
                    updateTaskLog(ctx, taskId, "skipped_condition", "الشرط غير متحقق حالياً: " + condition);
                    return;
                }
                StringBuilder runLog = new StringBuilder();
                int okSteps = 0;
                for (int i = 0; i < Math.min(steps.length(), 10); i++) {
                    JSONObject st = steps.optJSONObject(i);
                    if (st == null) continue;
                    String act = st.optString("action", "").trim();
                    JSONObject stParams = st.optJSONObject("params");
                    if (stParams == null) stParams = st;
                    if ("bg_task_run".equals(act)) continue;
                    DeviceExecutor.ExecResult r = executor.execute(act, stParams);
                    if (r.ok) okSteps++;
                    runLog.append(i + 1).append(". ").append(act).append(": ").append(r.message).append("\n");
                }
                String status = intervalMin > 0L ? "scheduled" : (okSteps > 0 ? "completed" : "failed");
                updateTaskLog(ctx, taskId, status, runLog.toString().trim());
            };

            ScheduledFuture<?> prev = ACTIVE_FUTURES.remove(taskId);
            if (prev != null) prev.cancel(false);

            if (intervalMin > 0L) {
                ScheduledFuture<?> fut = SCHEDULER.scheduleAtFixedRate(
                        job, delaySec, intervalMin * 60L, TimeUnit.SECONDS
                );
                ACTIVE_FUTURES.put(taskId, fut);
                return new DeviceExecutor.ExecResult(
                        true,
                        "⚙️ تم تشغيل مهمة خلفية دورية #" + taskId + " («" + taskName + "») كل " + intervalMin + " دقيقة ✅"
                );
            } else if (delaySec > 0L) {
                ScheduledFuture<?> fut = SCHEDULER.schedule(job, delaySec, TimeUnit.SECONDS);
                ACTIVE_FUTURES.put(taskId, fut);
                return new DeviceExecutor.ExecResult(
                        true,
                        "⏱️ تم جدولة المهمة الخلفية #" + taskId + " («" + taskName + "») للتنفيذ بعد " + delaySec + " ثانية ✅"
                );
            } else {
                SCHEDULER.execute(job);
                return new DeviceExecutor.ExecResult(
                        true,
                        "⚡ بدأ تنفيذ المهمة الخلفية #" + taskId + " («" + taskName + "» — " + steps.length() + " خطوات) على جهازك الآن ✅"
                );
            }
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر تشغيل المهمة الخلفية: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult listTasks(Context ctx) {
        JSONArray arr = loadRecords(ctx);
        if (arr.length() == 0) {
            return new DeviceExecutor.ExecResult(true, "⚙️ لا توجد مهام أتمتة خلفية مسجلة على الموبايل حالياً.");
        }
        StringBuilder sb = new StringBuilder("⚙️ مهام الأتمتة الخلفية على موبايلك (" + arr.length() + "):\n");
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj == null) continue;
            sb.append("• [").append(obj.optString("task_id")).append("] ")
                    .append(obj.optString("task_name"))
                    .append(" — الحالة: ").append(obj.optString("status"))
                    .append(" | الشرط: ").append(obj.optString("condition", "always")).append("\n");
            String log = obj.optString("last_log", "");
            if (!log.isEmpty()) {
                String shortLog = log.length() > 140 ? (log.substring(0, 140) + "…") : log;
                sb.append("   آخر تنفيذ: ").append(shortLog.replace("\n", " | ")).append("\n");
            }
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult cancelTask(Context ctx, String taskId) {
        if (taskId == null || taskId.trim().isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "FAILED: يرجى تحديد رقم المهمة لإيقافها.");
        }
        String tid = taskId.trim();
        ScheduledFuture<?> fut = ACTIVE_FUTURES.remove(tid);
        if (fut != null) fut.cancel(false);

        JSONArray arr = loadRecords(ctx);
        JSONArray next = new JSONArray();
        boolean found = false;
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj == null) continue;
            if (tid.equals(obj.optString("task_id"))) {
                found = true;
                continue;
            }
            next.put(obj);
        }
        saveAllRecords(ctx, next);
        if (found || fut != null) {
            return new DeviceExecutor.ExecResult(true, "🛑 تم إيقاف وحذف المهمة الخلفية " + tid + " بنجاح.");
        }
        return new DeviceExecutor.ExecResult(false, "لم يتم العثور على مهمة خلفية بالمعرف: " + tid);
    }

    private static boolean checkCondition(Context ctx, String cond) {
        if (cond == null || cond.isEmpty() || "always".equals(cond)) return true;
        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        int bat = bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : 100;
        boolean charging = bm != null && bm.isCharging();
        if ("charging".equals(cond)) return charging;
        if ("not_charging".equals(cond)) return !charging;
        if (cond.startsWith("battery_below:")) {
            try {
                int thresh = Integer.parseInt(cond.substring("battery_below:".length()).trim());
                return bat >= 0 && bat <= thresh;
            } catch (Exception ignored) {
                return true;
            }
        }
        if (cond.startsWith("battery_above:")) {
            try {
                int thresh = Integer.parseInt(cond.substring("battery_above:".length()).trim());
                return bat >= thresh;
            } catch (Exception ignored) {
                return true;
            }
        }
        if ("wifi_connected".equals(cond)) {
            ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return false;
            Network net = cm.getActiveNetwork();
            NetworkCapabilities caps = net != null ? cm.getNetworkCapabilities(net) : null;
            return caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
        }
        return true;
    }

    private static synchronized JSONArray loadRecords(Context ctx) {
        try {
            SharedPreferences prefs = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            return new JSONArray(prefs.getString(PREF_KEY, "[]"));
        } catch (Exception ignored) {
            return new JSONArray();
        }
    }

    private static synchronized void saveAllRecords(Context ctx, JSONArray arr) {
        SharedPreferences prefs = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        prefs.edit().putString(PREF_KEY, arr.toString()).apply();
    }

    private static synchronized void saveTaskRecord(Context ctx, JSONObject rec) {
        JSONArray arr = loadRecords(ctx);
        JSONArray next = new JSONArray();
        String tid = rec.optString("task_id");
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj != null && !tid.equals(obj.optString("task_id"))) {
                next.put(obj);
            }
        }
        next.put(rec);
        while (next.length() > 15) next.remove(0);
        saveAllRecords(ctx, next);
    }

    private static synchronized void updateTaskLog(Context ctx, String tid, String status, String log) {
        JSONArray arr = loadRecords(ctx);
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj != null && tid.equals(obj.optString("task_id"))) {
                try {
                    obj.put("status", status);
                    obj.put("last_log", log);
                } catch (Exception ignored) {
                }
            }
        }
        saveAllRecords(ctx, arr);
    }
}
