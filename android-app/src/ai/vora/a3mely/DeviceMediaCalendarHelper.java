package ai.vora.a3mely;

import android.app.ActivityManager;
import android.content.Context;
import android.content.Intent;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Environment;
import android.os.StatFs;
import android.os.SystemClock;
import android.provider.CalendarContract;
import android.provider.Settings;
import android.view.KeyEvent;

import org.json.JSONObject;

/**
 * Pure Android SDK 34 helper for media/volume, screen brightness, calendar events,
 * and live phone telemetry (`device_stats`). Zero AndroidX, zero Play Protect risk.
 */
public final class DeviceMediaCalendarHelper {

    private DeviceMediaCalendarHelper() {}

    public static DeviceExecutor.ExecResult mediaControl(Context ctx, JSONObject p) {
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) {
            return new DeviceExecutor.ExecResult(false, "تعذر الوصول لخدمة الصوت على الهاتف.");
        }
        String action = p.optString("media_action", p.optString("action", "play_pause"))
                .trim().toLowerCase();
        int level = p.optInt("level", -1);
        int steps = Math.max(1, Math.min(10, p.optInt("steps", 2)));

        int maxVol = Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
        int curVol = am.getStreamVolume(AudioManager.STREAM_MUSIC);

        if ("get_volume".equals(action) || "status".equals(action)) {
            int pct = Math.round((curVol * 100f) / maxVol);
            return new DeviceExecutor.ExecResult(true, "🔊 مستوى صوت الهاتف حالياً: " + pct + "%");
        }
        if ("set_volume".equals(action) && level >= 0) {
            int clamped = Math.max(0, Math.min(100, level));
            int target = Math.round((clamped / 100f) * maxVol);
            am.setStreamVolume(AudioManager.STREAM_MUSIC, target, AudioManager.FLAG_SHOW_UI);
            return new DeviceExecutor.ExecResult(true, "🔊 تم ضبط صوت الهاتف على " + clamped + "%.");
        }
        if ("volume_up".equals(action) || "vol_up".equals(action) || "up".equals(action)) {
            int target = Math.min(maxVol, curVol + steps);
            am.setStreamVolume(AudioManager.STREAM_MUSIC, target, AudioManager.FLAG_SHOW_UI);
            int pct = Math.round((target * 100f) / maxVol);
            return new DeviceExecutor.ExecResult(true, "🔊 تم رفع صوت الهاتف إلى " + pct + "%.");
        }
        if ("volume_down".equals(action) || "vol_down".equals(action) || "down".equals(action)) {
            int target = Math.max(0, curVol - steps);
            am.setStreamVolume(AudioManager.STREAM_MUSIC, target, AudioManager.FLAG_SHOW_UI);
            int pct = Math.round((target * 100f) / maxVol);
            return new DeviceExecutor.ExecResult(true, "🔉 تم خفض صوت الهاتف إلى " + pct + "%.");
        }
        if ("mute".equals(action)) {
            am.setStreamVolume(AudioManager.STREAM_MUSIC, 0, AudioManager.FLAG_SHOW_UI);
            return new DeviceExecutor.ExecResult(true, "🔇 تم كتم صوت الميديا على الهاتف.");
        }
        if ("unmute".equals(action)) {
            int target = Math.max(1, maxVol / 2);
            am.setStreamVolume(AudioManager.STREAM_MUSIC, target, AudioManager.FLAG_SHOW_UI);
            return new DeviceExecutor.ExecResult(true, "🔊 تم إلغاء كتم صوت الميديا على الهاتف.");
        }

        int keyCode = -1;
        String label = "تشغيل/إيقاف";
        if ("play_pause".equals(action) || "pause".equals(action) || "play".equals(action)) {
            keyCode = KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE;
            label = "تشغيل/إيقاف الميديا";
        } else if ("next".equals(action)) {
            keyCode = KeyEvent.KEYCODE_MEDIA_NEXT;
            label = "المقطع التالي";
        } else if ("prev".equals(action) || "previous".equals(action)) {
            keyCode = KeyEvent.KEYCODE_MEDIA_PREVIOUS;
            label = "المقطع السابق";
        } else if ("stop".equals(action)) {
            keyCode = KeyEvent.KEYCODE_MEDIA_STOP;
            label = "إيقاف الميديا";
        }

        if (keyCode > 0) {
            long now = SystemClock.uptimeMillis();
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0));
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0));
            return new DeviceExecutor.ExecResult(true, "🎵 تم تنفيذ: " + label + " على الهاتف.");
        }
        return new DeviceExecutor.ExecResult(false, "أمر ميديا غير معروف: " + action);
    }

    public static DeviceExecutor.ExecResult brightnessControl(Context ctx, JSONObject p) {
        String action = p.optString("brightness_action", p.optString("action", "get"))
                .trim().toLowerCase();
        int level = p.optInt("level", -1);

        int curRaw = 128;
        try {
            curRaw = Settings.System.getInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS);
        } catch (Exception ignored) {}
        int curPct = Math.round((Math.max(0, Math.min(255, curRaw)) * 100f) / 255f);

        if ("get".equals(action) || "status".equals(action)) {
            return new DeviceExecutor.ExecResult(true, "☀️ سطوع شاشة الهاتف حالياً: " + curPct + "%");
        }
        if (!Settings.System.canWrite(ctx)) {
            try {
                Intent i = new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS);
                i.setData(Uri.parse("package:" + ctx.getPackageName()));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                ctx.startActivity(i);
            } catch (Exception ignored) {}
            return new DeviceExecutor.ExecResult(
                    false,
                    "⚠️ لتعديل السطوع تلقائياً، فعّل صلاحية «تعديل إعدادات النظام» لتطبيق اعملي (فتحتلك صفحتها دلوقتي)."
            );
        }

        int targetPct = curPct;
        if ("set".equals(action) && level >= 0) {
            targetPct = Math.max(5, Math.min(100, level));
        } else if ("up".equals(action)) {
            targetPct = Math.min(100, curPct + 15);
        } else if ("down".equals(action)) {
            targetPct = Math.max(5, curPct - 15);
        } else {
            return new DeviceExecutor.ExecResult(false, "أمر سطوع غير معروف: " + action);
        }

        int rawVal = Math.max(10, Math.min(255, Math.round((targetPct / 100f) * 255f)));
        try {
            Settings.System.putInt(
                    ctx.getContentResolver(),
                    Settings.System.SCREEN_BRIGHTNESS_MODE,
                    Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL
            );
            Settings.System.putInt(
                    ctx.getContentResolver(),
                    Settings.System.SCREEN_BRIGHTNESS,
                    rawVal
            );
            return new DeviceExecutor.ExecResult(true, "☀️ تم ضبط سطوع شاشة الهاتف على " + targetPct + "%.");
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر تعديل سطوع الشاشة: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult calendarAdd(Context ctx, JSONObject p) {
        String title = p.optString("title", "").trim();
        if (title.isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "حدد عنوان الموعد لإضافته للتقويم.");
        }
        String desc = p.optString("description", "").trim();
        String loc = p.optString("location", "").trim();
        long startMs = p.optLong("start_ms", 0L);
        long endMs = p.optLong("end_ms", 0L);
        boolean allDay = p.optBoolean("all_day", false);

        if (startMs <= 0L) {
            startMs = System.currentTimeMillis() + 3600_000L;
        }
        if (endMs <= startMs) {
            endMs = startMs + 3600_000L;
        }

        try {
            Intent intent = new Intent(Intent.ACTION_INSERT);
            intent.setData(CalendarContract.Events.CONTENT_URI);
            intent.putExtra(CalendarContract.Events.TITLE, title);
            if (!desc.isEmpty()) {
                intent.putExtra(CalendarContract.Events.DESCRIPTION, desc);
            }
            if (!loc.isEmpty()) {
                intent.putExtra(CalendarContract.Events.EVENT_LOCATION, loc);
            }
            intent.putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, startMs);
            intent.putExtra(CalendarContract.EXTRA_EVENT_END_TIME, endMs);
            intent.putExtra(CalendarContract.EXTRA_EVENT_ALL_DAY, allDay);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(intent);
            return new DeviceExecutor.ExecResult(
                    true,
                    "📅 فتحتلك التقويم جاهز بالموعد «" + title + "» — اضغط حفظ للتأكيد!"
            );
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر فتح تطبيق التقويم: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult calendarOpen(Context ctx) {
        try {
            Uri.Builder builder = CalendarContract.CONTENT_URI.buildUpon();
            builder.appendPath("time");
            builder.appendPath(Long.toString(System.currentTimeMillis()));
            Intent intent = new Intent(Intent.ACTION_VIEW, builder.build());
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(intent);
            return new DeviceExecutor.ExecResult(true, "📅 تم فتح التقويم على الهاتف.");
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر فتح التقويم: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult deviceStats(Context ctx) {
        int batPct = -1;
        boolean charging = false;
        try {
            BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
            if (bm != null) {
                batPct = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
                charging = bm.isCharging();
            }
        } catch (Exception ignored) {}

        long availRamMb = -1;
        long totalRamMb = -1;
        try {
            ActivityManager actMgr = (ActivityManager) ctx.getSystemService(Context.ACTIVITY_SERVICE);
            if (actMgr != null) {
                ActivityManager.MemoryInfo mi = new ActivityManager.MemoryInfo();
                actMgr.getMemoryInfo(mi);
                availRamMb = mi.availMem / (1024L * 1024L);
                totalRamMb = mi.totalMem / (1024L * 1024L);
            }
        } catch (Exception ignored) {}

        long freeGb = -1;
        try {
            StatFs stat = new StatFs(Environment.getDataDirectory().getPath());
            freeGb = (stat.getAvailableBlocksLong() * stat.getBlockSizeLong()) / (1024L * 1024L * 1024L);
        } catch (Exception ignored) {}

        String net = "غير متصل";
        try {
            ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm != null && cm.getActiveNetwork() != null) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(cm.getActiveNetwork());
                if (nc != null) {
                    if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                        net = "Wi-Fi";
                    } else if (nc.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
                        net = "بيانات الهاتف";
                    } else {
                        net = "متصل";
                    }
                }
            }
        } catch (Exception ignored) {}

        int volPct = -1;
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                int max = Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
                volPct = Math.round((am.getStreamVolume(AudioManager.STREAM_MUSIC) * 100f) / max);
            }
        } catch (Exception ignored) {}

        StringBuilder sb = new StringBuilder("📱 حالة الهاتف الحالية:\n");
        if (batPct >= 0) {
            sb.append("• البطارية: ").append(batPct).append(charging ? "% (يشحن ⚡)\n" : "%\n");
        }
        sb.append("• الشبكة: ").append(net).append("\n");
        if (availRamMb >= 0 && totalRamMb > 0) {
            sb.append("• الذاكرة (RAM): متاح ").append(availRamMb).append(" MB من ").append(totalRamMb).append(" MB\n");
        }
        if (freeGb >= 0) {
            sb.append("• المساحة الفارغة: ").append(freeGb).append(" GB\n");
        }
        if (volPct >= 0) {
            sb.append("• الصوت: ").append(volPct).append("%");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }
}
