package ai.vora.a3mely;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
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
import android.provider.MediaStore;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.widget.Toast;

import org.json.JSONObject;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Locale;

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
                    return openApp(params.optString("package", ""), params.optString("label", ""));
                case "play_store_open":
                    return openPlayStore(params.optString("package", ""), params.optString("query", ""));
                case "list_apps":
                    return listInstalledApps();
                case "dial":
                    return dialNumber(params.optString("phone", ""));
                case "intent_action":
                    return runIntentAction(
                            params.optString("type", ""),
                            params.optString("target", ""),
                            params.optString("text", "")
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
                case "save_note":
                    return PhoneNotesHelper.saveNote(
                            ctx,
                            params.optString("title", ""),
                            params.optString("content", ""),
                            params.optBoolean("append", false),
                            params.optBoolean("show_on_screen", false)
                    );
                case "list_notes":
                    return PhoneNotesHelper.listNotes(ctx);
                case "read_note":
                    return PhoneNotesHelper.readNote(ctx, params.optString("query", ""));
                case "delete_note":
                    return PhoneNotesHelper.deleteNote(ctx, params.optString("query", ""));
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

        Intent i = new Intent(AlarmClock.ACTION_SET_ALARM)
                .putExtra(AlarmClock.EXTRA_HOUR, hour)
                .putExtra(AlarmClock.EXTRA_MINUTES, minute)
                .putExtra(AlarmClock.EXTRA_MESSAGE, msg)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        if (daily) {
            ArrayList<Integer> days = new ArrayList<>();
            days.add(Calendar.SATURDAY);
            days.add(Calendar.SUNDAY);
            days.add(Calendar.MONDAY);
            days.add(Calendar.TUESDAY);
            days.add(Calendar.WEDNESDAY);
            days.add(Calendar.THURSDAY);
            days.add(Calendar.FRIDAY);
            i.putExtra(AlarmClock.EXTRA_DAYS, days);
        }

        new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
        return new ExecResult(true, String.format(Locale.US,
                "تم ضبط المنبه مباشرة في ساعة الموبايل على %02d:%02d (%s) ✅", hour, minute, msg));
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
                    "⚠️ اضغط على الإشعار الذي ظهر على موبايلك لتفعيل صلاحية «الظهور فوق التطبيقات» لفتح التطبيقات تلقائياً.");
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        new Handler(Looper.getMainLooper()).post(() -> ctx.startActivity(i));
        return new ExecResult(true, successMsg);
    }

    private Intent findLaunchIntentByLabel(String searchLabel) {
        if (searchLabel == null || searchLabel.trim().isEmpty()) return null;
        String q = searchLabel.trim().toLowerCase(Locale.ROOT);
        PackageManager pm = ctx.getPackageManager();
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
        for (ResolveInfo ri : pm.queryIntentActivities(mainIntent, 0)) {
            CharSequence lbl = ri.loadLabel(pm);
            String name = lbl != null ? lbl.toString().toLowerCase(Locale.ROOT) : "";
            String pkg = ri.activityInfo.packageName.toLowerCase(Locale.ROOT);
            if (name.contains(q) || q.contains(name) || pkg.contains(q)) {
                return pm.getLaunchIntentForPackage(ri.activityInfo.packageName);
            }
        }
        return null;
    }

    private ExecResult listInstalledApps() {
        PackageManager pm = ctx.getPackageManager();
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
        StringBuilder sb = new StringBuilder("التطبيقات المثبتة:\n");
        int count = 0;
        for (ResolveInfo ri : pm.queryIntentActivities(mainIntent, 0)) {
            CharSequence lbl = ri.loadLabel(pm);
            if (lbl != null && count < 40) {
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
        Intent i = null;
        if ("ST_CAMERA".equals(pkg)) {
            i = new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA);
        } else if ("ST_SETTINGS".equals(pkg)) {
            i = new Intent(Settings.ACTION_SETTINGS);
        } else if (pkg != null && !pkg.isEmpty()) {
            i = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
        }
        if (i == null && label != null && !label.isEmpty()) {
            i = findLaunchIntentByLabel(label);
        }
        if (i == null) {
            return openPlayStore(pkg, label);
        }
        return launchActivityFromBg(i, "تم فتح «" + (label.isEmpty() ? pkg : label) + "» على الهاتف ✅");
    }

    private ExecResult dialNumber(String phone) {
        Intent i = new Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(phone)));
        return launchActivityFromBg(i, "تم فتح شاشة الاتصال بالرقم " + phone);
    }

    private ExecResult runIntentAction(String type, String target, String extraText) {
        Intent i;
        if ("youtube".equals(type)) {
            i = new Intent(Intent.ACTION_SEARCH);
            i.setPackage("com.google.android.youtube");
            i.putExtra("query", target);
            if (i.resolveActivity(ctx.getPackageManager()) == null) {
                i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=" + Uri.encode(target)));
            }
        } else if ("maps".equals(type)) {
            i = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(target)));
        } else if ("dial".equals(type)) {
            return dialNumber(target);
        } else if ("whatsapp".equals(type)) {
            String cleanPhone = target.replaceAll("[^0-9+]", "");
            if (cleanPhone.startsWith("01") && cleanPhone.length() == 11) cleanPhone = "2" + cleanPhone;
            String url = "https://api.whatsapp.com/send?phone=" + cleanPhone + "&text=" + Uri.encode(extraText);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        } else {
            String url = target.startsWith("http") ? target : ("https://" + target);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        }
        return launchActivityFromBg(i, "تم فتح «" + target + "» على الهاتف ✅");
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
            String result = BackgroundWebReader.interactSilently(ctx, url, fieldsJson, clickText, 22L);
            if (result != null && !result.trim().isEmpty()) {
                return new ExecResult(true, result);
            }
            return new ExecResult(false, "تعذر تنفيذ التعديل في الخلفية حالياً — جرب تاني بعد لحظة.");
        } catch (Exception e) {
            return new ExecResult(false, "تعذر تنفيذ التعديل: " + e.getMessage());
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
