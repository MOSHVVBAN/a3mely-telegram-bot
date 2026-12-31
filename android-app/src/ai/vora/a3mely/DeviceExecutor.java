package ai.vora.a3mely;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.SearchManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.hardware.camera2.CameraManager;
import android.location.Location;
import android.location.LocationManager;
import android.media.AudioManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.AlarmClock;
import android.provider.CalendarContract;
import android.provider.MediaStore;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class DeviceExecutor {
    public static class ExecResult {
        public final boolean ok;
        public final String message;
        public final double lat;
        public final double lon;
        public ExecResult(boolean ok, String message) {
            this(ok, message, 0.0, 0.0);
        }
        public ExecResult(boolean ok, String message, double lat, double lon) {
            this.ok = ok;
            this.message = message;
            this.lat = lat;
            this.lon = lon;
        }
    }

    private final Context ctx;
    private final ShakeDetectorHelper shakeHelper;
    private final AntiTheftHelper antiTheftHelper;
    private TextToSpeech tts;
    private volatile boolean ttsReady = false;

    public DeviceExecutor(Context context) {
        this.ctx = context;
        this.shakeHelper = new ShakeDetectorHelper(context, this);
        this.antiTheftHelper = new AntiTheftHelper(context);
        new Handler(Looper.getMainLooper()).post(() -> {
            tts = new TextToSpeech(ctx, status -> {
                if (status == TextToSpeech.SUCCESS) {
                    int res = tts.setLanguage(new Locale("ar"));
                    if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) {
                        tts.setLanguage(Locale.US);
                    }
                    ttsReady = true;
                }
            });
        });
    }

    public static void scheduleExactSystemAlarm(Context context, long triggerAtMillis, String label) {
        AlarmManager am = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        int reqCode = (int) ((triggerAtMillis / 1000L) % 100000);
        Intent recv = new Intent(context, AlarmReceiver.class).putExtra("alarm_label", label);
        PendingIntent opPi = PendingIntent.getBroadcast(
                context, reqCode, recv, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Intent showUi = new Intent(context, MainActivity.class);
        PendingIntent showPi = PendingIntent.getActivity(
                context, reqCode, showUi, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        AlarmManager.AlarmClockInfo info = new AlarmManager.AlarmClockInfo(triggerAtMillis, showPi);
        am.setAlarmClock(info, opPi);
    }

    private ExecResult showDeviceNotification(String title, String body) {
        String cleanTitle = (title == null || title.trim().isEmpty()) ? "A3MELY | اعملي" : title.trim();
        String cleanBody = (body == null) ? "" : body.trim();
        if (cleanBody.isEmpty()) {
            return new ExecResult(false, "نص الإشعار فارغ");
        }
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) {
                return new ExecResult(false, "NotificationManager غير متاح");
            }
            String chId = "a3mely_alerts";
            NotificationChannel ch = new NotificationChannel(
                    chId, "إشعارات وتنبيهات اعملي", NotificationManager.IMPORTANCE_HIGH);
            ch.enableVibration(true);
            nm.createNotificationChannel(ch);

            Intent launchIntent = new Intent(ctx, A3melyWebAppActivity.class);
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            int notifId = 8100 + (int) (Math.abs(System.currentTimeMillis() % 900));
            PendingIntent pi = PendingIntent.getActivity(
                    ctx, notifId, launchIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

            Notification n = new Notification.Builder(ctx, chId)
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle(cleanTitle)
                    .setContentText(cleanBody)
                    .setStyle(new Notification.BigTextStyle().bigText(cleanBody))
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .build();
            nm.notify(notifId, n);
            return new ExecResult(true, "تم عرض الإشعار على الموبايل");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر عرض الإشعار: " + e.getMessage());
        }
    }

    private void promptOverlayPermissionNotification() {
        Intent permIntent = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:" + ctx.getPackageName()))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(
                ctx, 505, permIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) {
            String chId = "a3mely_perm_prompt";
            NotificationChannel ch = new NotificationChannel(
                    chId, "تنبيهات الصلاحيات", NotificationManager.IMPORTANCE_HIGH);
            nm.createNotificationChannel(ch);

            Notification n = new Notification.Builder(ctx, chId)
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle("مطلوب تفعيل الظهور فوق التطبيقات")
                    .setContentText("اضغط هنا لتفعيل المفتاح أمام تطبيق اعملي لتسجيل المنبهات")
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .build();
            nm.notify(5050, n);
        }
    }

    public ExecResult execute(String action, JSONObject params) {
        ActivityLogHelper.record(ctx, action);
        try {
            switch (action) {
                case "set_alarm":
                    return setNativeAlarm(params);
                case "dismiss_alarm":
                    return dismissNativeAlarm(params);
                case "get_alarms":
                case "list_alarms":
                    return getPhoneAlarms(params.optBoolean("open_ui", false));
                case "web_login":
                    return openWebPortal(params.optString("url", ""), "login");
                case "web_read":
                    return openWebPortal(params.optString("url", ""), "read");
                case "web_interact":
                    return interactWebPortal(
                            params.optString("url", ""),
                            params.optString("fields_json", "[]"),
                            params.optString("click_text", "")
                    );
                case "web_autofill":
                    return openWebAutofill(
                            params.optString("url", ""),
                            params.optString("fields_json", "[]"),
                            params.optString("click_text", "")
                    );
                case "web_hitl_handoff":
                    return openWebHitlHandoff(
                            params.optString("url", ""),
                            params.optString("fields_json", "[]"),
                            params.optString("click_text", ""),
                            params.optString("task_id", "")
                    );
                case "open_url":
                    return runIntentAction("url", params.optString("url", ""), "", "");
                case "open_uri":
                case "launch_intent": {
                    String rawUri = params.optString("uri", "").trim();
                    if (rawUri.isEmpty()) rawUri = params.optString("url", "").trim();
                    String pkg = params.optString("package", "").trim();
                    String lowUri = rawUri.toLowerCase();
                    if (rawUri.isEmpty() || !rawUri.contains(":")
                            || lowUri.startsWith("file:") || lowUri.startsWith("content:")
                            || lowUri.startsWith("javascript:") || lowUri.startsWith("data:")) {
                        return new ExecResult(false, "رابط أو URI غير صالح.");
                    }
                    Intent uriIntent = new Intent(Intent.ACTION_VIEW, Uri.parse(rawUri));
                    if (!pkg.isEmpty()) {
                        uriIntent.setPackage(pkg);
                        if (uriIntent.resolveActivity(ctx.getPackageManager()) == null) {
                            uriIntent.setPackage(null);
                        }
                    }
                    return launchActivityFromBg(uriIntent, "تم الفتح بنجاح ✅");
                }
                case "maps_search": {
                    String mq = params.optString("query", "").trim();
                    if (mq.isEmpty()) mq = params.optString("q", "").trim();
                    if (mq.isEmpty()) return openApp("com.google.android.apps.maps", "Google Maps");
                    Intent gm = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(mq)));
                    gm.setPackage("com.google.android.apps.maps");
                    if (gm.resolveActivity(ctx.getPackageManager()) == null) {
                        gm.setPackage(null);
                    }
                    return launchActivityFromBg(gm, "تم فتح البحث في خرائط جوجل عن «" + mq + "» ✅");
                }
                case "web_logout":
                    BackgroundWebReader.clearAllSessions(ctx);
                    return new ExecResult(true, "تم تسجيل الخروج ومسح جلسات التصفح المحفوظة على موبايلك بالكامل ✅");
                case "set_timer":
                    return setNativeTimer(params);
                case "flashlight":
                    return setFlashlight(params.optBoolean("on", true));
                case "ringer":
                    return setRinger(params.optString("mode", "normal"), params.optBoolean("max_volume", false));
                case "find_phone":
                    return ringFindPhone();
                case "status":
                    return getPhoneStatus();
                case "open_app":
                case "launch_app": {
                    String lbl = params.optString("label", "");
                    if (lbl.trim().isEmpty()) lbl = params.optString("app_name", "");
                    if (lbl.trim().isEmpty()) lbl = params.optString("query", "");
                    return openApp(params.optString("package", ""), lbl);
                }
                case "play_store_open":
                    return openPlayStore(params.optString("package", ""), params.optString("query", ""));
                case "list_apps":
                    return listInstalledApps();
                case "find_apps":
                    return InstalledAppsHelper.findMatchingApps(
                            ctx,
                            params.optString("category", ""),
                            params.optString("query", ""),
                            params.optInt("limit", 20)
                    );
                case "dial":
                    return dialNumber(params.optString("phone", ""));
                case "intent_action":
                    return runIntentAction(
                            params.optString("type", ""),
                            params.optString("target", ""),
                            params.optString("text", ""),
                            params.optString("package", "")
                    );
                case "tts":
                    return speakOutLoud(params.optString("text", ""));
                case "clipboard":
                    return copyToClipboard(params.optString("text", ""));
                case "shake_config":
                    String msg = shakeHelper.updateConfig(
                            params.optString("mode", "flashlight"),
                            params.optString("package", ""),
                            params.optString("label", "")
                    );
                    return new ExecResult(true, msg);
                case "locate_phone":
                    return locateLostPhone();
                case "secretary":
                    return toggleSecretaryMode(params.optBoolean("enable", true));
                case "lock_phone":
                    return lockPhoneScreen();
                case "focus_lock":
                    return startFocusLock(params.optInt("minutes", 15));
                case "focus_unlock":
                    return stopFocusLock();
                case "take_photo":
                    return CameraSnapHelper.captureAndUpload(ctx, !"back".equalsIgnoreCase(params.optString("camera", "front")));
                case "anti_theft":
                    return new ExecResult(true, antiTheftHelper.setArmed(params.optBoolean("enable", true)));
                case "urgent_ring":
                    return ringUrgentAlert(params.optInt("seconds", 10), params.optString("label", "تنبيه مهم"));
                case "notify":
                case "show_notification":
                    return showDeviceNotification(
                            params.optString("title", "A3MELY | اعملي"),
                            params.optString("body", params.optString("text", ""))
                    );
                case "save_note":
                    return PhoneNotesHelper.saveNote(
                            ctx,
                            params.optString("title", ""),
                            params.optString("content", ""),
                            params.optBoolean("append", false),
                            params.optBoolean("show_on_screen", false),
                            params.optString("target_package", ""),
                            params.optString("target_app", "")
                    );
                case "list_notes":
                    return PhoneNotesHelper.listNotes(ctx);
                case "read_note":
                    return PhoneNotesHelper.readNote(ctx, params.optString("query", ""));
                case "open_note":
                    return PhoneNotesHelper.openNoteOnScreen(
                            ctx,
                            params.optString("query", ""),
                            params.optString("title", ""),
                            params.optString("content", ""),
                            params.optBoolean("prefer_external", false),
                            params.optString("target_package", ""),
                            params.optString("target_app", "")
                    );
                case "delete_note":
                    return PhoneNotesHelper.deleteNote(ctx, params.optString("query", ""));
                case "ui_macro":
                    return UiMacroExecutor.executeMacro(ctx, this, params.optString("steps_json", "[]"));
                case "files_list":
                    return DeviceFilesHelper.listFiles(
                            ctx,
                            params.optString("path", ""),
                            params.optString("ext", ""),
                            params.optInt("limit", 25)
                    );
                case "files_search":
                    return DeviceFilesHelper.searchFiles(
                            ctx,
                            params.optString("query", ""),
                            params.optString("ext", ""),
                            params.optInt("limit", 15)
                    );
                case "files_read_info":
                    return DeviceFilesHelper.readFileInfo(ctx, params.optString("path", ""));
                case "files_manage":
                    return DeviceFilesHelper.manageFile(
                            ctx,
                            params.optString("op", "share"),
                            params.optString("path", ""),
                            params.optString("new_name", ""),
                            params.optString("package", ""),
                            params.optString("text", "")
                    );
                case "contacts_search":
                    return DeviceSmsContactsHelper.searchContacts(
                            ctx,
                            params.optString("query", ""),
                            params.optInt("limit", 15)
                    );
                case "sms_read":
                    return DeviceSmsContactsHelper.readSmsInbox(
                            ctx,
                            params.optString("query", ""),
                            params.optString("sender", ""),
                            params.optInt("limit", 10)
                    );
                case "sms_send":
                    return DeviceSmsContactsHelper.sendSmsMessage(
                            ctx,
                            params.optString("phone", ""),
                            params.optString("text", "")
                    );
                case "bg_task_run":
                    return BackgroundTaskRunner.scheduleOrRunTask(ctx, this, params);
                case "bg_task_list":
                    return BackgroundTaskRunner.listTasks(ctx);
                case "bg_task_cancel":
                    return BackgroundTaskRunner.cancelTask(ctx, params.optString("task_id", ""));
                case "media_control":
                    return DeviceMediaCalendarHelper.mediaControl(ctx, params);
                case "brightness_control":
                    return DeviceMediaCalendarHelper.brightnessControl(ctx, params);
                case "calendar_add":
                    return DeviceMediaCalendarHelper.calendarAdd(ctx, params);
                case "calendar_open":
                case "calendar_list":
                    return DeviceMediaCalendarHelper.calendarOpen(ctx);
                case "device_stats":
                    return DeviceMediaCalendarHelper.deviceStats(ctx);
                case "free_ram":
                    return A3melyScreenAgentService.clearRecentApps(ctx);
                case "screen_read":
                case "ui_read":
                    return A3melyScreenAgentService.readScreenSnapshot();
                case "open_and_read": {
                    A3melyScreenAgentService.keepScreenAwakeBriefly(ctx, 25000L);
                    String lbl = params.optString("label", params.optString("app_name", params.optString("query", "")));
                    ExecResult openRes = openApp(params.optString("package", ""), lbl);
                    if (!openRes.ok) {
                        return openRes;
                    }
                    // Local settle poll inside Android: wait until target app renders >=4 real elements (not splash!)
                    long deadline = System.currentTimeMillis() + 2400L;
                    ExecResult snap = A3melyScreenAgentService.readScreenSnapshot();
                    while (System.currentTimeMillis() < deadline) {
                        if (snap.ok && snap.message != null
                                && !snap.message.contains("APP: ai.vora.a3mely")
                                && snap.message.contains("[#4]")) {
                            break;
                        }
                        try { Thread.sleep(100L); } catch (InterruptedException ignored) { break; }
                        snap = A3melyScreenAgentService.readScreenSnapshot();
                    }
                    return snap.ok ? snap : openRes;
                }
                case "screen_capture":
                    return A3melyScreenAgentService.captureScreenSnapshot();
                case "unlock_phone":
                case "wake_and_unlock":
                    return A3melyScreenAgentService.unlockScreenWithPin(
                            params.optString("pin", params.optString("password", ""))
                    );
                case "screen_automate":
                case "ui_run_steps": {
                    JSONArray steps = params.optJSONArray("steps");
                    if (steps == null) {
                        String rawSteps = params.optString("steps_json", "").trim();
                        if (!rawSteps.isEmpty()) {
                            steps = new JSONArray(rawSteps);
                        }
                    }
                    return A3melyScreenAgentService.runAutomationSteps(steps);
                }
                case "ui_open_and_read": {
                    String lbl = params.optString("label", params.optString("app_name", params.optString("query", "")));
                    ExecResult opened = openApp(params.optString("package", ""), lbl);
                    if (!opened.ok) return opened;
                    try { Thread.sleep(1400); } catch (InterruptedException ignored) {}
                    return A3melyScreenAgentService.readScreenSnapshot();
                }
                default:
                    return new ExecResult(false, "أمر غير معروف: " + action);
            }
        } catch (Exception e) {
            return new ExecResult(false, "تعذر التنفيذ على الهاتف: " + e.getMessage());
        }
    }

    private ExecResult setNativeAlarm(JSONObject p) {
        if (!Settings.canDrawOverlays(ctx)) {
            promptOverlayPermissionNotification();
            return new ExecResult(false,
                    "⚠️ صلاحية «الظهور فوق التطبيقات» غير مفعلة على موبايلك!\n"
                    + "بعتلك إشعار على الموبايل دلوقتي — اضغط عليه وفعل المفتاح قدام (اعملي)، وبعدها اطلب المنبه هيتسجل جوه ساعة الموبايل فوراً.");
        }

        int hour = p.optInt("hour", 8);
        int minute = p.optInt("minute", 0);
        String msg = p.optString("message", "منبه");
        boolean daily = p.optBoolean("daily", false);
        JSONArray daysArr = p.optJSONArray("days");

        Intent i = new Intent(AlarmClock.ACTION_SET_ALARM)
                .putExtra(AlarmClock.EXTRA_HOUR, hour)
                .putExtra(AlarmClock.EXTRA_MINUTES, minute)
                .putExtra(AlarmClock.EXTRA_MESSAGE, msg)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        ArrayList<Integer> days = new ArrayList<>();
        if (daily) {
            days.add(Calendar.SUNDAY);
            days.add(Calendar.MONDAY);
            days.add(Calendar.TUESDAY);
            days.add(Calendar.WEDNESDAY);
            days.add(Calendar.THURSDAY);
            days.add(Calendar.FRIDAY);
            days.add(Calendar.SATURDAY);
        } else if (daysArr != null && daysArr.length() > 0) {
            for (int k = 0; k < daysArr.length(); k++) {
                int d = daysArr.optInt(k, -1);
                if (d >= Calendar.SUNDAY && d <= Calendar.SATURDAY && !days.contains(d)) {
                    days.add(d);
                }
            }
        }
        if (!days.isEmpty()) {
            i.putExtra(AlarmClock.EXTRA_DAYS, days);
        }

        new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
        recordLocalAlarmEntry(hour, minute, msg, daily, days);
        String daySuffix = formatAndroidDaysAr(days, daily);
        return new ExecResult(true, String.format(Locale.US,
                "تم ضبط المنبه مباشرة في ساعة الموبايل%s على %02d:%02d (%s) ✅", daySuffix, hour, minute, msg));
    }

    private String formatAndroidDaysAr(ArrayList<Integer> days, boolean daily) {
        if (daily || (days != null && days.size() == 7)) {
            return " يومياً";
        }
        if (days == null || days.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int idx = 0; idx < days.size(); idx++) {
            int d = days.get(idx);
            String name;
            switch (d) {
                case Calendar.SUNDAY: name = "الأحد"; break;
                case Calendar.MONDAY: name = "الإثنين"; break;
                case Calendar.TUESDAY: name = "الثلاثاء"; break;
                case Calendar.WEDNESDAY: name = "الأربعاء"; break;
                case Calendar.THURSDAY: name = "الخميس"; break;
                case Calendar.FRIDAY: name = "الجمعة"; break;
                case Calendar.SATURDAY: name = "السبت"; break;
                default: name = ""; break;
            }
            if (name.isEmpty()) continue;
            if (sb.length() > 0) sb.append(" و");
            sb.append(name);
        }
        if (sb.length() == 0) return "";
        return days.size() == 1 ? (" يوم " + sb) : (" أيام " + sb);
    }

    private ExecResult dismissNativeAlarm(JSONObject p) {
        if (!Settings.canDrawOverlays(ctx)) {
            promptOverlayPermissionNotification();
            return new ExecResult(false,
                    "⚠️ صلاحية «الظهور فوق التطبيقات» غير مفعلة على موبايلك — فعّلها من الإشعار عشان أقدر أتحكم في ساعة الموبايل.");
        }

        String mode = p.optString("mode", "time").trim().toLowerCase(Locale.US);
        int hour = p.optInt("hour", -1);
        int minute = Math.max(0, Math.min(59, p.optInt("minute", 0)));
        String label = p.optString("label", "").trim();

        Intent i = new Intent(AlarmClock.ACTION_DISMISS_ALARM)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        String successMsg;
        if ("all".equals(mode)) {
            i.putExtra(AlarmClock.EXTRA_ALARM_SEARCH_MODE, AlarmClock.ALARM_SEARCH_MODE_ALL);
            successMsg = "أرسلت أمر إغلاق/إيقاف كل المنبهات النشطة لتطبيق الساعة على موبايلك ✅ (لو الموبايل فتح قائمة المنبهات للتأكيد هتحتاج تلمسة واحدة لتأكيد إغلاقها).";
        } else if ("time".equals(mode) && hour >= 0 && hour <= 23) {
            i.putExtra(AlarmClock.EXTRA_ALARM_SEARCH_MODE, AlarmClock.ALARM_SEARCH_MODE_TIME)
                    .putExtra(AlarmClock.EXTRA_HOUR, hour)
                    .putExtra(AlarmClock.EXTRA_MINUTES, minute);
            successMsg = String.format(Locale.US,
                    "أرسلت أمر إيقاف/إغلاق منبه الساعة %02d:%02d لتطبيق الساعة على موبايلك ✅", hour, minute);
        } else if ("label".equals(mode) && !label.isEmpty()) {
            i.putExtra(AlarmClock.EXTRA_ALARM_SEARCH_MODE, AlarmClock.ALARM_SEARCH_MODE_LABEL)
                    .putExtra(AlarmClock.EXTRA_MESSAGE, label);
            successMsg = "أرسلت أمر إيقاف/إغلاق منبه (" + label + ") لتطبيق الساعة على موبايلك ✅";
        } else {
            i.putExtra(AlarmClock.EXTRA_ALARM_SEARCH_MODE, AlarmClock.ALARM_SEARCH_MODE_NEXT);
            successMsg = "أرسلت أمر إيقاف/إغلاق أقرب منبه قادم في تطبيق الساعة على موبايلك ✅";
        }

        if (i.resolveActivity(ctx.getPackageManager()) != null) {
            new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
            removeLocalAlarmEntries(mode, hour, minute, label);
            return new ExecResult(true, successMsg);
        }

        Intent showAlarms = new Intent(AlarmClock.ACTION_SHOW_ALARMS);
        ExecResult uiRes = launchActivityFromBg(showAlarms, "تم فتح تطبيق الساعة ✅");
        if (uiRes.ok) {
            return new ExecResult(true,
                    "تطبيق الساعة على جهازك لا يدعم إغلاق المنبهات تلقائياً في الخلفية — فتحتلك قائمة المنبهات مباشرة على شاشة الموبايل عشان تقفله بلمسة واحدة.");
        }
        return new ExecResult(false,
                "تعذر إغلاق المنبه تلقائياً على هذا الجهاز — يرجى إغلاقه من تطبيق الساعة مباشرة.");
    }

    private void removeLocalAlarmEntries(String mode, int hour, int minute, String label) {
        try {
            android.content.SharedPreferences prefs = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            if ("all".equals(mode)) {
                prefs.edit().putString("a3mely_alarms_log", "[]").apply();
                return;
            }
            JSONArray arr = new JSONArray(prefs.getString("a3mely_alarms_log", "[]"));
            JSONArray next = new JSONArray();
            String labelLower = label == null ? "" : label.toLowerCase(Locale.US);
            for (int idx = 0; idx < arr.length(); idx++) {
                JSONObject obj = arr.optJSONObject(idx);
                if (obj == null) continue;
                boolean match = false;
                if ("time".equals(mode) && hour >= 0) {
                    match = (obj.optInt("hour", -1) == hour && obj.optInt("minute", -1) == minute);
                } else if ("label".equals(mode) && !labelLower.isEmpty()) {
                    match = obj.optString("label", "").toLowerCase(Locale.US).contains(labelLower);
                }
                if (!match) {
                    next.put(obj);
                }
            }
            prefs.edit().putString("a3mely_alarms_log", next.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    private void recordLocalAlarmEntry(int hour, int minute, String label, boolean daily, ArrayList<Integer> days) {
        try {
            android.content.SharedPreferences prefs = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            JSONArray arr = new JSONArray(prefs.getString("a3mely_alarms_log", "[]"));
            JSONArray next = new JSONArray();
            long nowMs = System.currentTimeMillis();
            for (int idx = 0; idx < arr.length(); idx++) {
                JSONObject obj = arr.optJSONObject(idx);
                if (obj == null) continue;
                boolean isDaily = obj.optBoolean("daily", false);
                JSONArray savedDays = obj.optJSONArray("days");
                boolean hasDays = isDaily || (savedDays != null && savedDays.length() > 0);
                long created = obj.optLong("created_at", 0L);
                // Keep recurring/weekday alarms and one-shot alarms from last 36 hours; deduplicate same time+label
                if (!hasDays && (nowMs - created) > 36L * 3600L * 1000L) continue;
                if (obj.optInt("hour", -1) == hour && obj.optInt("minute", -1) == minute
                        && label.equals(obj.optString("label", ""))) {
                    continue;
                }
                next.put(obj);
            }
            JSONObject entry = new JSONObject();
            entry.put("hour", hour);
            entry.put("minute", minute);
            entry.put("label", label);
            entry.put("daily", daily);
            if (days != null && !days.isEmpty()) {
                JSONArray dArr = new JSONArray();
                for (Integer d : days) dArr.put(d);
                entry.put("days", dArr);
            }
            entry.put("created_at", nowMs);
            next.put(entry);
            while (next.length() > 12) {
                next.remove(0);
            }
            prefs.edit().putString("a3mely_alarms_log", next.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    private ExecResult getPhoneAlarms(boolean openUi) {
        StringBuilder sb = new StringBuilder();
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am != null) {
            AlarmManager.AlarmClockInfo nextClock = am.getNextAlarmClock();
            if (nextClock != null && nextClock.getTriggerTime() > 0L) {
                long trigMs = nextClock.getTriggerTime();
                SimpleDateFormat fmt = new SimpleDateFormat("EEEE yyyy-MM-dd hh:mm a", new Locale("ar"));
                String formattedTime = fmt.format(new Date(trigMs));
                long diffMin = Math.max(0L, (trigMs - System.currentTimeMillis()) / 60000L);
                long hrs = diffMin / 60L;
                long mins = diffMin % 60L;
                String countdown = hrs > 0
                        ? ("بعد " + hrs + " ساعة و " + mins + " دقيقة")
                        : ("بعد " + mins + " دقيقة");
                sb.append("⏰ أقرب منبه فعلي هيشتغل على ساعة الموبايل (نظام أندرويد):\n");
                sb.append("• ").append(formattedTime).append(" (").append(countdown).append(")\n");
            } else {
                sb.append("⏰ لا يوجد أي منبه مفعّل حالياً في ساعة الموبايل.\n");
            }
        }

        try {
            android.content.SharedPreferences prefs = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            JSONArray arr = new JSONArray(prefs.getString("a3mely_alarms_log", "[]"));
            long nowMs = System.currentTimeMillis();
            List<String> lines = new ArrayList<>();
            for (int idx = 0; idx < arr.length(); idx++) {
                JSONObject obj = arr.optJSONObject(idx);
                if (obj == null) continue;
                boolean isDaily = obj.optBoolean("daily", false);
                JSONArray savedDays = obj.optJSONArray("days");
                ArrayList<Integer> daysList = new ArrayList<>();
                if (savedDays != null) {
                    for (int k = 0; k < savedDays.length(); k++) {
                        int d = savedDays.optInt(k, -1);
                        if (d >= Calendar.SUNDAY && d <= Calendar.SATURDAY) daysList.add(d);
                    }
                }
                long created = obj.optLong("created_at", 0L);
                if (!isDaily && daysList.isEmpty() && (nowMs - created) > 36L * 3600L * 1000L) continue;
                int h = obj.optInt("hour", 0);
                int m = obj.optInt("minute", 0);
                String lbl = obj.optString("label", "منبه");
                String daySuffix = formatAndroidDaysAr(daysList, isDaily);
                lines.add(String.format(Locale.US, "• %02d:%02d — %s%s", h, m, lbl, daySuffix));
            }
            if (!lines.isEmpty()) {
                sb.append("\n📋 المنبهات المسجلة عبر اعملي على الجهاز:\n");
                for (String ln : lines) sb.append(ln).append("\n");
            }
        } catch (Exception ignored) {
        }

        if (openUi) {
            Intent showAlarms = new Intent(AlarmClock.ACTION_SHOW_ALARMS);
            ExecResult uiRes = launchActivityFromBg(showAlarms, "تم فتح قائمة المنبهات في تطبيق الساعة ✅");
            if (uiRes.ok) {
                sb.append("\n📲 فتحتلك تطبيق الساعة على شاشة الموبايل عشان تشوف القائمة كاملة.");
            }
        } else {
            sb.append("\nℹ️ نظام أندرويد يعرض أقرب منبه قادم فقط للخصوصية — لو حابب أفتحلك تطبيق الساعة على الموبايل عشان تشوف كل المنبهات قولي.");
        }
        return new ExecResult(true, sb.toString().trim());
    }

    private ExecResult setNativeTimer(JSONObject p) {
        if (!Settings.canDrawOverlays(ctx)) {
            promptOverlayPermissionNotification();
            return new ExecResult(false,
                    "⚠️ اضغط على الإشعار الذي ظهر على موبايلك لتفعيل «الظهور فوق التطبيقات» أولاً.");
        }
        int secs = Math.max(5, p.optInt("seconds", 60));
        String msg = p.optString("message", "مؤقت");
        Intent i = new Intent(AlarmClock.ACTION_SET_TIMER)
                .putExtra(AlarmClock.EXTRA_LENGTH, secs)
                .putExtra(AlarmClock.EXTRA_MESSAGE, msg)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
        return new ExecResult(true, "تم تشغيل المؤقت في ساعة الموبايل لمدة " + secs + " ثانية ✅");
    }

    private ExecResult setFlashlight(boolean on) throws Exception {
        CameraManager cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
        if (cm == null || cm.getCameraIdList().length == 0) {
            return new ExecResult(false, "الفلاش غير متاح");
        }
        cm.setTorchMode(cm.getCameraIdList()[0], on);
        return new ExecResult(true, on ? "تم تشغيل الكشاف ✅" : "تم إيقاف الكشاف ✅");
    }

    private ExecResult setRinger(String mode, boolean maxVol) {
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return new ExecResult(false, "تعذر الوصول للصوت");
        if ("silent".equals(mode)) {
            am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
            return new ExecResult(true, "تم تحويل الهاتف للوضع الصامت");
        } else if ("vibrate".equals(mode)) {
            am.setRingerMode(AudioManager.RINGER_MODE_VIBRATE);
            return new ExecResult(true, "تم تحويل الهاتف لوضع الاهتزاز");
        } else {
            am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
            if (maxVol) {
                am.setStreamVolume(AudioManager.STREAM_RING, am.getStreamMaxVolume(AudioManager.STREAM_RING), 0);
                am.setStreamVolume(AudioManager.STREAM_MUSIC, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC), 0);
            }
            return new ExecResult(true, "تم تفعيل الصوت العام بأعلى درجة");
        }
    }

    private ExecResult ringFindPhone() {
        AlarmRingActivity.startAlarmHardware(ctx);
        new Handler(Looper.getMainLooper()).postDelayed(() -> AlarmRingActivity.stopAlarmHardware(ctx), 15000);
        return new ExecResult(true, "الهاتف يرن الآن بأعلى صوت لمدة 15 ثانية");
    }

    private ExecResult ringUrgentAlert(int seconds, String label) {
        int durSec = Math.max(3, Math.min(seconds, 30));
        AlarmRingActivity.startAlarmHardware(ctx);
        new Handler(Looper.getMainLooper()).postDelayed(() -> AlarmRingActivity.stopAlarmHardware(ctx), durSec * 1000L);
        return new ExecResult(true, "تم إرسال رنة تنبيه عاجل للهاتف (" + label + ") لمدة " + durSec + " ثوانٍ 🔔");
    }

    private ExecResult getPhoneStatus() {
        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        int bat = bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : -1;
        boolean charging = bm != null && bm.isCharging();
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        String ringer = "عام";
        if (am != null) {
            if (am.getRingerMode() == AudioManager.RINGER_MODE_SILENT) ringer = "صامت";
            else if (am.getRingerMode() == AudioManager.RINGER_MODE_VIBRATE) ringer = "اهتزاز";
        }
        String overlay = Settings.canDrawOverlays(ctx) ? "مفعلة ✓" : "غير مفعلة";
        String info = "الهاتف: " + Build.MANUFACTURER + " " + Build.MODEL
                + "\nالبطارية: " + bat + "%" + (charging ? " (يشحن)" : "")
                + "\nوضع الصوت: " + ringer
                + "\nصلاحية الظهور بالخلفية: " + overlay;
        return new ExecResult(true, info);
    }

    private ExecResult launchActivityFromBg(Intent i, String successMsg) {
        if (!Settings.canDrawOverlays(ctx)) {
            promptOverlayPermissionNotification();
            return new ExecResult(false,
                    "FAILED: صلاحية «الظهور فوق التطبيقات» غير مفعلة على موبايلك — اضغط على الإشعار اللي ظهر على الموبايل وفعلها عشان التطبيقات تفتح تلقائياً.");
        }
        if (i.resolveActivity(ctx.getPackageManager()) == null) {
            return new ExecResult(false, "FAILED: لا يوجد تطبيق مثبت على موبايلك يدعم فتح هذا الإجراء.");
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        final String[] errHolder = new String[1];
        final CountDownLatch latch = new CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ctx.startActivity(i);
            } catch (Throwable t) {
                errHolder[0] = t.getMessage() != null ? t.getMessage() : t.getClass().getSimpleName();
            } finally {
                latch.countDown();
            }
        });
        try {
            if (!latch.await(3, TimeUnit.SECONDS)) {
                return new ExecResult(false, "FAILED: انتهت مهلة فتح التطبيق على الموبايل — تأكد أن الشاشة مفتوحة وصلاحية الظهور مفعلة.");
            }
        } catch (InterruptedException ignored) {
        }
        if (errHolder[0] != null) {
            return new ExecResult(false, "FAILED: تعذر فتح التطبيق على الموبايل: " + errHolder[0]);
        }
        return new ExecResult(true, successMsg);
    }

    private static String normalizeAppToken(String s) {
        if (s == null) return "";
        String norm = s.trim()
                .toLowerCase(Locale.ROOT)
                .replace('أ', 'ا')
                .replace('إ', 'ا')
                .replace('آ', 'ا')
                .replace('ة', 'ه')
                .replace('ى', 'ي')
                .replaceAll("^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|اسمه|اسمها|باسم)\\s+", "")
                .replaceAll("\\s+", " ")
                .trim();
        if (norm.startsWith("ال") && norm.length() >= 4 && !norm.contains(" ")) {
            norm = norm.substring(2);
        }
        return norm;
    }

    private static String[] expandAppAliases(String normQuery) {
        if (normQuery.contains("واتس") || normQuery.contains("whatsapp")) {
            return new String[] { normQuery, "whatsapp", "com.whatsapp", "com.whatsapp.w4b", "واتساب" };
        }
        if (normQuery.contains("تليجرام") || normQuery.contains("تيليجرام") || normQuery.contains("telegram")) {
            return new String[] { normQuery, "telegram", "org.telegram.messenger", "تيليجرام" };
        }
        if (normQuery.contains("ماسنجر") || normQuery.contains("messenger")) {
            return new String[] { normQuery, "messenger", "com.facebook.orca", "ماسنجر" };
        }
        if (normQuery.equals("فيس") || normQuery.contains("فيسبوك") || normQuery.contains("facebook") || normQuery.equals("fb")) {
            return new String[] { normQuery, "facebook", "com.facebook.katana", "com.facebook.lite", "فيسبوك" };
        }
        if (normQuery.contains("انستا") || normQuery.contains("انستجرام") || normQuery.contains("instagram")) {
            return new String[] { normQuery, "instagram", "com.instagram.android", "انستجرام" };
        }
        if (normQuery.contains("يوتيوب") || normQuery.contains("youtube")) {
            return new String[] { normQuery, "youtube", "com.google.android.youtube" };
        }
        if (normQuery.contains("تيك") || normQuery.contains("tiktok")) {
            return new String[] { normQuery, "tiktok", "com.zhiliaoapp.musically", "com.ss.android.ugc.trill" };
        }
        if (normQuery.contains("سناب") || normQuery.contains("snap")) {
            return new String[] { normQuery, "snapchat", "com.snapchat.android" };
        }
        if (normQuery.equals("x") || normQuery.equals("اكس") || normQuery.contains("تويتر") || normQuery.contains("twitter")) {
            return new String[] { normQuery, "x", "twitter", "com.twitter.android" };
        }
        if (normQuery.contains("لينكد") || normQuery.contains("linkedin")) {
            return new String[] { normQuery, "linkedin", "com.linkedin.android" };
        }
        if (normQuery.contains("سبوتيفاي") || normQuery.contains("spotify")) {
            return new String[] { normQuery, "spotify", "com.spotify.music" };
        }
        if (normQuery.contains("انغامي") || normQuery.contains("anghami")) {
            return new String[] { normQuery, "anghami", "com.anghami" };
        }
        if (normQuery.contains("خرائط") || normQuery.contains("خرايط") || normQuery.contains("مابس") || normQuery.contains("maps")) {
            return new String[] { normQuery, "maps", "google maps", "com.google.android.apps.maps", "خرائط" };
        }
        if (normQuery.contains("جيميل") || normQuery.contains("gmail") || normQuery.contains("ايميل") || normQuery.contains("بريد")) {
            return new String[] { normQuery, "gmail", "com.google.android.gm", "mail", "outlook" };
        }
        if (normQuery.contains("كروم") || normQuery.contains("chrome") || normQuery.contains("متصفح")) {
            return new String[] { normQuery, "chrome", "com.android.chrome", "browser" };
        }
        if (normQuery.contains("امازون") || normQuery.contains("amazon")) {
            return new String[] { normQuery, "amazon", "com.amazon.mShop.android.shopping" };
        }
        if (normQuery.contains("نون") || normQuery.contains("noon")) {
            return new String[] { normQuery, "noon", "com.noon.buyerapp" };
        }
        if (normQuery.contains("جوميا") || normQuery.contains("jumia")) {
            return new String[] { normQuery, "jumia", "com.jumia.android" };
        }
        if (normQuery.contains("اوبر") || normQuery.contains("uber")) {
            return new String[] { normQuery, "uber", "com.ubercab" };
        }
        if (normQuery.contains("طلبات") || normQuery.contains("talabat")) {
            return new String[] { normQuery, "talabat", "com.talabat" };
        }
        if (normQuery.contains("انستاباي") || normQuery.contains("instapay")) {
            return new String[] { normQuery, "instapay", "com.egyptianbanks.instapay" };
        }
        if (normQuery.contains("ملاحظ") || normQuery.contains("نوت")) {
            return new String[] { normQuery, "notes", "note", "keep", "notepad", "ملاحظات" };
        }
        if (normQuery.contains("حاسب") || normQuery.contains("اله حاسبه")) {
            return new String[] { normQuery, "calculator", "calc", "الحاسبة" };
        }
        if (normQuery.contains("معرض") || normQuery.contains("صور") || normQuery.contains("استوديو")) {
            return new String[] { normQuery, "gallery", "photos", "المعرض", "الصور" };
        }
        if (normQuery.contains("ساعه") || normQuery.contains("منبه")) {
            return new String[] { normQuery, "clock", "deskclock", "الساعة" };
        }
        if (normQuery.contains("تقويم")) {
            return new String[] { normQuery, "calendar", "التقويم" };
        }
        if (normQuery.contains("ملفات")) {
            return new String[] { normQuery, "files", "my files", "file manager", "ملفاتي" };
        }
        if (normQuery.contains("جهات الاتصال") || normQuery.contains("اسماء") || normQuery.contains("contacts")) {
            return new String[] { normQuery, "contacts", "جهات الاتصال" };
        }
        if (normQuery.contains("رسايل") || normQuery.contains("رسائل") || normQuery.contains("messages")) {
            return new String[] { normQuery, "messages", "الرسائل" };
        }
        return new String[] { normQuery };
    }

    private Intent findLaunchIntentByLabel(String searchLabel) {
        String q = normalizeAppToken(searchLabel);
        if (q.length() < 2) return null;
        String[] candidates = expandAppAliases(q);
        PackageManager pm = ctx.getPackageManager();
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> installed = pm.queryIntentActivities(mainIntent, 0);

        String bestPkg = null;
        int bestScore = 0;

        for (ResolveInfo ri : installed) {
            CharSequence lbl = ri.loadLabel(pm);
            String name = normalizeAppToken(lbl != null ? lbl.toString() : "");
            String pkg = ri.activityInfo.packageName.toLowerCase(Locale.ROOT);
            int score = 0;
            for (String cand : candidates) {
                if (cand.length() < 2) continue;
                if (name.equals(cand)) {
                    score = Math.max(score, 1000);
                } else if (pkg.equals(cand)) {
                    score = Math.max(score, 950);
                } else if (cand.length() >= 3 && name.startsWith(cand)) {
                    score = Math.max(score, 500 - Math.min(200, Math.abs(name.length() - cand.length()) * 10));
                } else if (cand.length() >= 3 && name.contains(cand)) {
                    score = Math.max(score, 260 - Math.min(140, Math.abs(name.length() - cand.length()) * 6));
                } else if (cand.length() >= 3 && name.length() >= 3 && cand.contains(name)) {
                    score = Math.max(score, 200);
                } else if (cand.length() >= 3 && pkg.endsWith("." + cand)) {
                    score = Math.max(score, 140);
                }
            }
            if (score > bestScore) {
                bestScore = score;
                bestPkg = ri.activityInfo.packageName;
            }
        }
        return bestPkg != null ? pm.getLaunchIntentForPackage(bestPkg) : null;
    }

    private ExecResult listInstalledApps() {
        PackageManager pm = ctx.getPackageManager();
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
        StringBuilder sb = new StringBuilder("التطبيقات المثبتة:\n");
        int count = 0;
        for (ResolveInfo ri : pm.queryIntentActivities(mainIntent, 0)) {
            CharSequence lbl = ri.loadLabel(pm);
            if (lbl != null && count < 120) {
                sb.append("• ").append(lbl).append(" (").append(ri.activityInfo.packageName).append(")\n");
                count++;
            }
        }
        return new ExecResult(true, sb.toString());
    }

    private ExecResult openPlayStore(String pkg, String query) {
        Uri uri;
        if (pkg != null && !pkg.isEmpty()) {
            uri = Uri.parse("market://details?id=" + Uri.encode(pkg));
        } else {
            uri = Uri.parse("market://search?q=" + Uri.encode(query));
        }
        Intent i = new Intent(Intent.ACTION_VIEW, uri);
        i.setPackage("com.android.vending");
        if (i.resolveActivity(ctx.getPackageManager()) == null) {
            String webUrl = (pkg != null && !pkg.isEmpty())
                    ? "https://play.google.com/store/apps/details?id=" + Uri.encode(pkg)
                    : "https://play.google.com/store/search?q=" + Uri.encode(query);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(webUrl));
        }
        return launchActivityFromBg(i, "تم فتح صفحة «" + (query.isEmpty() ? pkg : query) + "» في متجر Google Play على موبايلك جاهزة للتحديث أو التحميل ✅");
    }

    private ExecResult openApp(String pkg, String label) {
        String displayName = (label != null && !label.trim().isEmpty()) ? label.trim() : (pkg != null ? pkg.trim() : "");
        Intent i = null;
        if ("ST_CAMERA".equals(pkg)) {
            i = new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA);
        } else if ("ST_SETTINGS".equals(pkg)) {
            i = new Intent(Settings.ACTION_SETTINGS);
        } else if (pkg != null && !pkg.isEmpty()) {
            i = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
        }
        if (i == null && label != null && !label.trim().isEmpty()) {
            i = findLaunchIntentByLabel(label);
        }
        if (i == null) {
            // NEVER silently open Google Play when the user asked to OPEN an app that is not installed!
            return new ExecResult(
                    false,
                    "NOT_INSTALLED: التطبيق «" + displayName + "» غير مثبت على موبايلك حالياً. تحب أفتحهولك على متجر Google Play عشان تحمله؟"
            );
        }
        return launchActivityFromBg(i, "تم فتح «" + displayName + "» على الهاتف ✅");
    }

    private ExecResult dialNumber(String phone) {
        Intent i = new Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(phone)));
        return launchActivityFromBg(i, "تم فتح شاشة الاتصال بالرقم " + phone);
    }

    private ExecResult runIntentAction(String type, String target, String extraText, String packageHint) {
        String t = type == null ? "" : type.trim().toLowerCase(Locale.ROOT);
        String tgt = target == null ? "" : target.trim();
        String extra = extraText == null ? "" : extraText.trim();
        String pkgHint = packageHint == null ? "" : packageHint.trim();

        if ("app_search".equals(t) || "search".equals(t)) {
            return runUniversalAppSearch(tgt, extra, pkgHint);
        }
        if ("facebook".equals(t) || "instagram".equals(t) || "tiktok".equals(t)
                || "twitter".equals(t) || "x".equals(t) || "linkedin".equals(t)
                || "spotify".equals(t) || "amazon".equals(t) || "noon".equals(t)
                || "jumia".equals(t) || "telegram".equals(t) || "google".equals(t)
                || "playstore".equals(t)) {
            String q = extra.isEmpty() ? tgt : extra;
            return runUniversalAppSearch(t, q, pkgHint);
        }

        Intent i;
        if ("youtube".equals(t)) {
            String q = extra.isEmpty() ? tgt : extra;
            return runUniversalAppSearch("youtube", q, pkgHint);
        } else if ("maps".equals(t)) {
            String q = extra.isEmpty() ? tgt : extra;
            i = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(q)));
            return launchActivityFromBg(i, "تم فتح خرائط جوجل على «" + q + "» ✅");
        } else if ("dial".equals(t)) {
            return dialNumber(tgt);
        } else if ("whatsapp".equals(t)) {
            String cleanPhone = tgt.replaceAll("[^0-9+]", "");
            if (!cleanPhone.isEmpty()) {
                if (cleanPhone.startsWith("01") && cleanPhone.length() == 11) cleanPhone = "2" + cleanPhone;
                String url = "https://api.whatsapp.com/send?phone=" + cleanPhone + "&text=" + Uri.encode(extra);
                i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                return launchActivityFromBg(i, "تم فتح محادثة واتساب للرقم " + tgt + " ✅");
            }
            if (!extra.isEmpty()) {
                i = new Intent(Intent.ACTION_SEND);
                i.setType("text/plain");
                i.setPackage("com.whatsapp");
                i.putExtra(Intent.EXTRA_TEXT, extra);
                if (i.resolveActivity(ctx.getPackageManager()) != null) {
                    return launchActivityFromBg(i, "تم فتح واتساب والرسالة جاهزة للاختيار والإرسال ✅");
                }
            }
            return openApp("com.whatsapp", "واتساب");
        } else if ("sms".equals(t)) {
            String cleanPhone = tgt.replaceAll("[^0-9+]", "");
            i = new Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + Uri.encode(cleanPhone)));
            if (!extra.isEmpty()) {
                i.putExtra("sms_body", extra);
            }
            return launchActivityFromBg(i, "تم فتح الرسائل للرقم " + tgt + " والرسالة جاهزة ✅");
        } else if ("email".equals(t) || "mail".equals(t)) {
            String subject = "";
            String body = extra;
            int sep = extra.indexOf("||");
            if (sep >= 0) {
                subject = extra.substring(0, sep).trim();
                body = extra.substring(sep + 2).trim();
            }
            i = new Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:" + Uri.encode(tgt)));
            if (!subject.isEmpty()) i.putExtra(Intent.EXTRA_SUBJECT, subject);
            if (!body.isEmpty()) i.putExtra(Intent.EXTRA_TEXT, body);
            return launchActivityFromBg(i, "تم فتح البريد الإلكتروني موجهاً إلى " + tgt + " ✅");
        } else if ("calendar".equals(t)) {
            i = new Intent(Intent.ACTION_INSERT);
            i.setData(CalendarContract.Events.CONTENT_URI);
            i.putExtra(CalendarContract.Events.TITLE, tgt.isEmpty() ? "موعد جديد" : tgt);
            if (!extra.isEmpty()) {
                i.putExtra(CalendarContract.Events.DESCRIPTION, extra);
            }
            return launchActivityFromBg(i, "تم فتح التقويم لإضافة الحدث «" + tgt + "» ✅");
        } else {
            String url = tgt.startsWith("http") ? tgt : ("https://" + tgt);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        }
        return launchActivityFromBg(i, "تم فتح «" + tgt + "» على الهاتف ✅");
    }

    private Intent buildTargetedViewIntent(String uriStr, String[] preferredPackages) {
        PackageManager pm = ctx.getPackageManager();
        Uri uri = Uri.parse(uriStr);
        if (preferredPackages != null) {
            for (String pkg : preferredPackages) {
                Intent targeted = new Intent(Intent.ACTION_VIEW, uri);
                targeted.setPackage(pkg);
                if (targeted.resolveActivity(pm) != null) {
                    return targeted;
                }
            }
        }
        return new Intent(Intent.ACTION_VIEW, uri);
    }

    private ExecResult runUniversalAppSearch(String rawApp, String rawQuery, String packageHint) {
        String appNorm = normalizeAppToken(rawApp);
        String query = rawQuery == null ? "" : rawQuery.trim();
        if (query.isEmpty()) {
            return openApp(packageHint, rawApp);
        }
        String enc = Uri.encode(query);
        PackageManager pm = ctx.getPackageManager();

        // 0. WhatsApp (supports direct phone deep link; otherwise opens WhatsApp cleanly without false NOT_INSTALLED!)
        if (appNorm.contains("واتس") || appNorm.contains("whatsapp") || "com.whatsapp".equals(packageHint) || "com.whatsapp.w4b".equals(packageHint)) {
            String digits = query.replaceAll("[^0-9+]", "");
            if (digits.length() >= 8) {
                if (digits.startsWith("01") && digits.length() == 11) digits = "2" + digits;
                Intent waDirect = new Intent(Intent.ACTION_VIEW, Uri.parse("https://api.whatsapp.com/send?phone=" + digits));
                return launchActivityFromBg(waDirect, "تم فتح محادثة واتساب للرقم " + query + " ✅");
            }
            Intent waLaunch = pm.getLaunchIntentForPackage("com.whatsapp");
            if (waLaunch == null) waLaunch = pm.getLaunchIntentForPackage("com.whatsapp.w4b");
            if (waLaunch == null) {
                return new ExecResult(false, "NOT_INSTALLED: تطبيق واتساب غير مثبت على موبايلك حالياً. تحب أفتحهولك على جوجل بلاي تحمله؟");
            }
            return launchActivityFromBg(
                    waLaunch,
                    "تم فتح واتساب على موبايلك ✅ (واتساب يمنع البحث بالاسم من خارج التطبيق للخصوصية — لو بعتلي رقم «" + query + "» مرة واحدة هحفظه وأفتحلك الشات بتاعه مباشرة المرة الجاية)."
            );
        }

        // 1. Facebook (in-app People search or Top search deep link -> Facebook App Link -> browser fallback)
        if (appNorm.contains("facebook") || appNorm.equals("fb") || appNorm.equals("fb_people") || appNorm.contains("فيسبوك") || appNorm.equals("فيس") || appNorm.equals("الفيس") || appNorm.equals("الفيسبوك")) {
            boolean peopleOnly = appNorm.contains("people");
            String webSearchUrl = peopleOnly
                    ? ("https://www.facebook.com/search/people/?q=" + enc)
                    : ("https://www.facebook.com/search/top?q=" + enc);
            String schemeSearchUrl = peopleOnly
                    ? ("fb://search/people?q=" + enc)
                    : ("fb://search/top?q=" + enc);
            String doneMsg = peopleOnly
                    ? ("تم فتح بحث الأشخاص داخل فيسبوك عن «" + query + "» ✅")
                    : ("تم فتح البحث داخل فيسبوك عن «" + query + "» ✅");
            String[] fbPkgs = new String[] { "com.facebook.katana", "com.facebook.lite" };
            for (String pkg : fbPkgs) {
                Intent webInApp = new Intent(Intent.ACTION_VIEW, Uri.parse(webSearchUrl));
                webInApp.setPackage(pkg);
                if (webInApp.resolveActivity(pm) != null) {
                    return launchActivityFromBg(webInApp, doneMsg);
                }
                Intent schemeInApp = new Intent(Intent.ACTION_VIEW, Uri.parse(schemeSearchUrl));
                schemeInApp.setPackage(pkg);
                if (schemeInApp.resolveActivity(pm) != null) {
                    return launchActivityFromBg(schemeInApp, doneMsg);
                }
            }
            Intent fbWeb = new Intent(Intent.ACTION_VIEW, Uri.parse(webSearchUrl));
            return launchActivityFromBg(fbWeb, doneMsg);
        }

        // 2. YouTube
        if (appNorm.contains("youtube") || appNorm.contains("يوتيوب")) {
            Intent yt = new Intent(Intent.ACTION_SEARCH);
            yt.setPackage("com.google.android.youtube");
            yt.putExtra(SearchManager.QUERY, query);
            yt.putExtra("query", query);
            if (yt.resolveActivity(pm) != null) {
                return launchActivityFromBg(yt, "تم فتح البحث داخل يوتيوب عن «" + query + "» ✅");
            }
            Intent ytWeb = new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=" + enc));
            return launchActivityFromBg(ytWeb, "تم فتح البحث في يوتيوب عن «" + query + "» ✅");
        }

        // 3. Google Maps
        if (appNorm.contains("map") || appNorm.contains("خرائط") || appNorm.contains("ماب")) {
            Intent gm = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + enc));
            gm.setPackage("com.google.android.apps.maps");
            if (gm.resolveActivity(pm) == null) {
                gm.setPackage(null);
            }
            return launchActivityFromBg(gm, "تم فتح البحث في خرائط جوجل عن «" + query + "» ✅");
        }

        // 4. Instagram
        if (appNorm.contains("instagram") || appNorm.contains("انستجرام") || appNorm.contains("انستا")) {
            Intent ig = buildTargetedViewIntent(
                    "https://www.instagram.com/explore/search/keyword/?q=" + enc,
                    new String[] { "com.instagram.android" }
            );
            return launchActivityFromBg(ig, "تم فتح البحث في إنستجرام عن «" + query + "» ✅");
        }

        // 5. TikTok
        if (appNorm.contains("tiktok") || appNorm.contains("تيك توك") || appNorm.contains("تيكتوك")) {
            Intent tt = buildTargetedViewIntent(
                    "https://www.tiktok.com/search?q=" + enc,
                    new String[] { "com.zhiliaoapp.musically", "com.ss.android.ugc.trill" }
            );
            return launchActivityFromBg(tt, "تم فتح البحث في تيك توك عن «" + query + "» ✅");
        }

        // 6. X / Twitter
        if (appNorm.equals("x") || appNorm.contains("twitter") || appNorm.contains("تويتر") || appNorm.equals("اكس")) {
            Intent tw = buildTargetedViewIntent(
                    "https://x.com/search?q=" + enc,
                    new String[] { "com.twitter.android" }
            );
            return launchActivityFromBg(tw, "تم فتح البحث في X عن «" + query + "» ✅");
        }

        // 7. LinkedIn
        if (appNorm.contains("linkedin") || appNorm.contains("لينكد")) {
            Intent li = buildTargetedViewIntent(
                    "https://www.linkedin.com/search/results/all/?keywords=" + enc,
                    new String[] { "com.linkedin.android" }
            );
            return launchActivityFromBg(li, "تم فتح البحث في لينكدإن عن «" + query + "» ✅");
        }

        // 8. Spotify / Music apps
        if (appNorm.contains("spotify") || appNorm.contains("سبوتيفاي") || appNorm.contains("انغامي") || appNorm.contains("anghami")) {
            if (appNorm.contains("spotify") || appNorm.contains("سبوتيفاي")) {
                Intent sp = new Intent(Intent.ACTION_VIEW, Uri.parse("spotify:search:" + enc));
                sp.setPackage("com.spotify.music");
                if (sp.resolveActivity(pm) != null) {
                    return launchActivityFromBg(sp, "تم فتح البحث داخل سبوتيفاي عن «" + query + "» ✅");
                }
            }
            Intent media = new Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH);
            media.putExtra(SearchManager.QUERY, query);
            if (appNorm.contains("انغامي") || appNorm.contains("anghami")) {
                media.setPackage("com.anghami");
            }
            if (media.resolveActivity(pm) != null) {
                return launchActivityFromBg(media, "تم تشغيل البحث الموسيقي عن «" + query + "» ✅");
            }
            Intent spWeb = new Intent(Intent.ACTION_VIEW, Uri.parse("https://open.spotify.com/search/" + enc));
            return launchActivityFromBg(spWeb, "تم فتح البحث عن «" + query + "» ✅");
        }

        // 9. E-commerce (Amazon Egypt, Noon, Jumia)
        if (appNorm.contains("amazon") || appNorm.contains("امازون")) {
            Intent amz = buildTargetedViewIntent(
                    "https://www.amazon.eg/s?k=" + enc,
                    new String[] { "com.amazon.mShop.android.shopping" }
            );
            return launchActivityFromBg(amz, "تم فتح البحث في أمازون مصر عن «" + query + "» ✅");
        }
        if (appNorm.contains("noon") || appNorm.contains("نون")) {
            Intent noon = buildTargetedViewIntent(
                    "https://www.noon.com/egypt-ar/search/?q=" + enc,
                    new String[] { "com.noon.buyerapp" }
            );
            return launchActivityFromBg(noon, "تم فتح البحث في نون عن «" + query + "» ✅");
        }
        if (appNorm.contains("jumia") || appNorm.contains("جوميا")) {
            Intent jm = buildTargetedViewIntent(
                    "https://www.jumia.com.eg/catalog/?q=" + enc,
                    new String[] { "com.jumia.android" }
            );
            return launchActivityFromBg(jm, "تم فتح البحث في جوميا عن «" + query + "» ✅");
        }

        // 10. Play Store & Google Search & Telegram
        if (appNorm.contains("play") || appNorm.contains("متجر") || appNorm.contains("بلاي")) {
            Intent ps = new Intent(Intent.ACTION_VIEW, Uri.parse("market://search?q=" + enc + "&c=apps"));
            return launchActivityFromBg(ps, "تم فتح البحث في جوجل بلاي عن «" + query + "» ✅");
        }
        if (appNorm.contains("google") || appNorm.contains("جوجل") || appNorm.contains("كروم") || appNorm.contains("chrome")) {
            Intent gs = new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/search?q=" + enc));
            return launchActivityFromBg(gs, "تم فتح البحث في جوجل عن «" + query + "» ✅");
        }
        if (appNorm.contains("telegram") || appNorm.contains("تليجرام") || appNorm.contains("تيليجرام")) {
            String cleanHandle = query.replace("@", "").trim();
            if (!cleanHandle.contains(" ")) {
                Intent tg = buildTargetedViewIntent(
                        "https://t.me/" + Uri.encode(cleanHandle),
                        new String[] { "org.telegram.messenger", "org.telegram.messenger.web" }
                );
                return launchActivityFromBg(tg, "تم فتح «" + query + "» في تليجرام ✅");
            }
        }

        // 11. Generic fallback for ANY other installed app: use packageHint first, then fuzzy Arabic+English label lookup!
        Intent appLaunch = null;
        if (packageHint != null && !packageHint.isEmpty()) {
            appLaunch = pm.getLaunchIntentForPackage(packageHint);
        }
        if (appLaunch == null) {
            appLaunch = findLaunchIntentByLabel(rawApp);
        }
        if (appLaunch == null || appLaunch.getComponent() == null) {
            return new ExecResult(
                    false,
                    "NOT_INSTALLED: تطبيق «" + rawApp + "» مش متثبت على موبايلك حالياً. لو تحب أفتحلك جوجل بلاي تحمله قولي."
            );
        }
        String pkg = appLaunch.getComponent().getPackageName();
        Intent genericSearch = new Intent(Intent.ACTION_SEARCH);
        genericSearch.setPackage(pkg);
        genericSearch.putExtra(SearchManager.QUERY, query);
        genericSearch.putExtra("query", query);
        if (genericSearch.resolveActivity(pm) != null) {
            return launchActivityFromBg(genericSearch, "تم فتح البحث داخل «" + rawApp + "» عن «" + query + "» ✅");
        }
        // App does not expose ACTION_SEARCH externally -> open it cleanly & be honest
        return launchActivityFromBg(
                appLaunch,
                "تم فتح «" + rawApp + "» على الهاتف (التطبيق ده مش بيدعم البحث التلقائي من بره، ففتحتهولك مباشرة على الشاشة)."
        );
    }

    private ExecResult speakOutLoud(String text) {
        if (!ttsReady || tts == null || text.isEmpty()) {
            return new ExecResult(false, "محرك النطق قيد التجهيز، جرب بعد لحظات");
        }
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            int max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            if (am.getStreamVolume(AudioManager.STREAM_MUSIC) < max / 2) {
                am.setStreamVolume(AudioManager.STREAM_MUSIC, (max * 3) / 4, 0);
            }
        }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "a3mely_tts");
        return new ExecResult(true, "تم النطق عبر سماعة الهاتف");
    }

    private ExecResult copyToClipboard(final String text) {
        if (text == null || text.isEmpty()) {
            return new ExecResult(false, "النص فارغ");
        }
        new Handler(Looper.getMainLooper()).post(() -> {
            ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null) {
                cm.setPrimaryClip(ClipData.newPlainText("اعملي", text));
                Toast.makeText(ctx, "تم النسخ للحافظة ✓", Toast.LENGTH_SHORT).show();
            }
        });
        return new ExecResult(true, "تم نسخ النص في حافظة الموبايل — جاهز على اللصق (Paste) فوراً ✅");
    }

    private ExecResult lockPhoneScreen() {
        DevicePolicyManager dpm = (DevicePolicyManager) ctx.getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName comp = new ComponentName(ctx, A3melyDeviceAdminReceiver.class);
        if (dpm == null || !dpm.isAdminActive(comp)) {
            return new ExecResult(false, "افتح تطبيق اعملي واضغط على زر «تفعيل قفل شاشة الهاتف» مرة واحدة للسماح بقفل الشاشة.");
        }
        dpm.lockNow();
        return new ExecResult(true, "تم قفل شاشة الموبايل فوراً 🔒");
    }

    private ExecResult startFocusLock(int minutes) {
        DevicePolicyManager dpm = (DevicePolicyManager) ctx.getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName comp = new ComponentName(ctx, A3melyDeviceAdminReceiver.class);
        if (dpm == null || !dpm.isAdminActive(comp)) {
            return new ExecResult(false, "افتح تطبيق اعملي واضغط على زر «تفعيل قفل شاشة الهاتف» مرة واحدة للسماح بمنع فتح الشاشة.");
        }
        int mins = Math.max(1, Math.min(minutes, 240));
        long durationMs = mins * 60_000L;
        long untilWall = System.currentTimeMillis() + durationMs;
        long untilElapsed = android.os.SystemClock.elapsedRealtime() + durationMs;
        ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .edit()
                .putLong("focus_lock_until", untilWall)
                .putLong("focus_lock_elapsed_until", untilElapsed)
                .putLong("focus_peek_until_elapsed", 0L)
                .putBoolean("focus_peek_used", false)
                .apply();
        BridgeKeepAliveReceiver.scheduleNextWatchdog(ctx, 15_000L);

        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
        dpm.lockNow();
        return new ExecResult(true, "تم تفعيل القفل الصارم لمدة " + mins + " دقيقة 🔒 — للطوارئ اضغط زر الصوت 5 مرات سريعة (أو زر الإشعار 3 مرات) لمهلة دقيقتين!");
    }

    private ExecResult openWebPortal(String url, String mode) {
        if (url == null || (!url.startsWith("http://") && !url.startsWith("https://"))) {
            return new ExecResult(false, "رابط غير صالح.");
        }
        try {
            if ("read".equals(mode)) {
                // 100% invisible background WebView read — never interrupts the user's screen!
                String content = BackgroundWebReader.readSilently(ctx, url, 16L);
                if (content != null && !content.trim().isEmpty()) {
                    return new ExecResult(true, content);
                }
                return new ExecResult(false, "تعذر قراءة الصفحة في الخلفية حالياً — جرب تاني بعد لحظة.");
            }
            Intent i = new Intent(ctx, WebPortalActivity.class)
                    .putExtra(WebPortalActivity.EXTRA_URL, url)
                    .putExtra(WebPortalActivity.EXTRA_MODE, "login")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
            return new ExecResult(true, "فتحتلك صفحة الدخول الآمن على موبايلك! سجّل دخولك بإيدك واضغط «تم التسجيل ✓» وهبلغك تلقائياً أول ما يخلص.");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر فتح المتصفح على الموبايل: " + e.getMessage());
        }
    }

    private ExecResult interactWebPortal(String url, String fieldsJson, String clickText) {
        if (url == null || (!url.startsWith("http://") && !url.startsWith("https://"))) {
            return new ExecResult(false, "رابط غير صالح.");
        }
        try {
            String result = BackgroundWebReader.interactSilently(ctx, url, fieldsJson, clickText, 28L);
            if (result != null && !result.trim().isEmpty()) {
                return new ExecResult(true, result);
            }
            return new ExecResult(false, "تعذر تنفيذ التعديل في الخلفية حالياً — جرب تاني بعد لحظة.");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر تنفيذ التعديل: " + e.getMessage());
        }
    }

    private ExecResult openWebAutofill(String url, String fieldsJson, String clickText) {
        if (url == null || (!url.startsWith("http://") && !url.startsWith("https://"))) {
            return new ExecResult(false, "رابط غير صالح.");
        }
        try {
            Intent i = new Intent(ctx, WebPortalActivity.class)
                    .putExtra(WebPortalActivity.EXTRA_URL, url)
                    .putExtra(WebPortalActivity.EXTRA_MODE, "autofill")
                    .putExtra(WebPortalActivity.EXTRA_FIELDS_JSON, fieldsJson == null ? "[]" : fieldsJson)
                    .putExtra(WebPortalActivity.EXTRA_CLICK_TEXT, clickText == null ? "" : clickText)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
            return new ExecResult(true, "فتحتلك صفحة المشروع على موبايلك وعبيتلك البيانات تلقائياً — اضغط زر الإرسال مباشرة! ✅");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر فتح صفحة التعبئة التلقائية: " + e.getMessage());
        }
    }

    private ExecResult openWebHitlHandoff(String url, String fieldsJson, String clickText, String taskId) {
        if (url == null || (!url.startsWith("http://") && !url.startsWith("https://"))) {
            return new ExecResult(false, "رابط غير صالح.");
        }
        try {
            Intent i = new Intent(ctx, WebPortalActivity.class)
                    .putExtra(WebPortalActivity.EXTRA_URL, url)
                    .putExtra(WebPortalActivity.EXTRA_MODE, "hitl")
                    .putExtra(WebPortalActivity.EXTRA_FIELDS_JSON, fieldsJson == null ? "[]" : fieldsJson)
                    .putExtra(WebPortalActivity.EXTRA_CLICK_TEXT, clickText == null ? "" : clickText)
                    .putExtra(WebPortalActivity.EXTRA_TASK_ID, taskId == null ? "" : taskId)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);

            // Always post a high-priority heads-up notification so Android 10-15 BAL never silently swallows the handoff
            try {
                NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
                if (nm != null) {
                    String chId = "a3mely_hitl_prompt";
                    NotificationChannel ch = new NotificationChannel(
                            chId, "التحقق الأمني السريع", NotificationManager.IMPORTANCE_HIGH);
                    nm.createNotificationChannel(ch);
                    PendingIntent pi = PendingIntent.getActivity(
                            ctx, 7071, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                    Notification n = new Notification.Builder(ctx, chId)
                            .setSmallIcon(android.R.drawable.ic_dialog_info)
                            .setContentTitle("🛡️ اعملي — مطلوب تحقق سريع (CAPTCHA)")
                            .setContentText("اضغط هنا لفتح الصفحة وإكمال التحقق وسأكمّل تلقائياً")
                            .setContentIntent(pi)
                            .setFullScreenIntent(pi, true)
                            .setAutoCancel(true)
                            .build();
                    nm.notify(7071, n);
                }
            } catch (Exception ignored) {
            }

            if (Settings.canDrawOverlays(ctx)) {
                ctx.startActivity(i);
            } else {
                try {
                    ctx.startActivity(i);
                } catch (Exception ignored) {
                }
            }
            return new ExecResult(true, "🛡️ فتحتلك شاشة التحقق السريع على موبايلك (وبعتلك إشعار مباشر) — عدّي الكابتشا في ثانيتين وسأكمّل تلقائياً!");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر فتح شاشة التحقق السريع: " + e.getMessage());
        }
    }

    private ExecResult stopFocusLock() {
        ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .edit()
                .putLong("focus_lock_until", 0L)
                .putLong("focus_lock_elapsed_until", 0L)
                .putLong("focus_peek_until_elapsed", 0L)
                .putBoolean("focus_peek_used", false)
                .apply();
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
        return new ExecResult(true, "تم فك القفل الصارم وإعادة الصوت العام للهاتف ✅");
    }

    private ExecResult toggleSecretaryMode(boolean enable) {
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (enable) {
            if (am != null) am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
            return new ExecResult(true, "تم تشغيل وضع التركيز وكتم صوت الهاتف — اكتب «اقفل وضع السكرتير» لإعادة الصوت العام.");
        } else {
            if (am != null) am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
            return new ExecResult(true, "تم إنهاء وضع التركيز وإعادة الصوت العام للهاتف ✅");
        }
    }

    private ExecResult locateLostPhone() {
        if (ctx.checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") != PackageManager.PERMISSION_GRANTED
                && ctx.checkSelfPermission("android.permission.ACCESS_COARSE_LOCATION") != PackageManager.PERMISSION_GRANTED) {
            return new ExecResult(false, "يرجى فتح تطبيق اعملي والضغط على زر «تفعيل العثور على هاتفي على الخريطة» مرة واحدة للسماح بتحديد الموقع.");
        }
        LocationManager lm = (LocationManager) ctx.getSystemService(Context.LOCATION_SERVICE);
        if (lm == null) return new ExecResult(false, "خدمة الموقع غير متاحة");

        Location best = null;
        for (String prov : new String[]{LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER}) {
            try {
                if (lm.isProviderEnabled(prov)) {
                    Location l = lm.getLastKnownLocation(prov);
                    if (l != null && (best == null || l.getTime() > best.getTime())) {
                        best = l;
                    }
                }
            } catch (SecurityException ignored) {
            }
        }
        if (best == null) {
            return new ExecResult(false, "تأكد من تفعيل الـ GPS في الهاتف وحاول بعد ثوانٍ");
        }
        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        int bat = bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : -1;
        String mapsUrl = String.format(Locale.US, "https://maps.google.com/?q=%.6f,%.6f", best.getLatitude(), best.getLongitude());
        String txt = "تم تحديد موقع موبايلك على الخريطة بدقة (البطارية: " + bat + "%)\n" + mapsUrl;
        return new ExecResult(true, txt, best.getLatitude(), best.getLongitude());
    }

    public void shutdown() {
        shakeHelper.stop();
        antiTheftHelper.stop();
        if (tts != null) tts.shutdown();
    }
}
