package ai.vora.a3mely;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Transparent local Activity Log storing the last 5 executed commands
 * so the user can always verify every action performed on their phone.
 */
public class ActivityLogHelper {
    private static final String KEY_LOG = "activity_log_v1";
    private static final int MAX_ITEMS = 5;

    public static synchronized void record(Context ctx, String action) {
        if (ctx == null || action == null || action.isEmpty()) return;
        try {
            SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            JSONArray oldArr = new JSONArray(sp.getString(KEY_LOG, "[]"));
            JSONArray nextArr = new JSONArray();

            String timeStr = new SimpleDateFormat("hh:mm a", Locale.US).format(new Date());
            JSONObject entry = new JSONObject();
            entry.put("t", timeStr);
            entry.put("ar", labelAr(action));
            entry.put("en", labelEn(action));
            nextArr.put(entry);

            for (int i = 0; i < oldArr.length() && nextArr.length() < MAX_ITEMS; i++) {
                nextArr.put(oldArr.get(i));
            }
            sp.edit().putString(KEY_LOG, nextArr.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    public static synchronized String formatLog(Context ctx, boolean isEn) {
        try {
            SharedPreferences sp = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            JSONArray arr = new JSONArray(sp.getString(KEY_LOG, "[]"));
            if (arr.length() == 0) {
                return isEn ? "No commands executed yet." : "لا توجد أوامر منفّذة حتى الآن.";
            }
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) continue;
                if (sb.length() > 0) sb.append("\n");
                sb.append("• ")
                        .append(o.optString("t", ""))
                        .append(" — ")
                        .append(isEn ? o.optString("en", "") : o.optString("ar", ""));
            }
            return sb.toString();
        } catch (Exception e) {
            return isEn ? "No commands executed yet." : "لا توجد أوامر منفّذة حتى الآن.";
        }
    }

    public static synchronized void clear(Context ctx) {
        if (ctx == null) return;
        ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .edit().remove(KEY_LOG).apply();
    }

    private static String labelAr(String action) {
        switch (action) {
            case "set_alarm": return "ضبط منبه في الساعة";
            case "set_timer": return "تشغيل مؤقت";
            case "flashlight": return "تشغيل/إيقاف الكشاف";
            case "ringer": return "تغيير وضع الصوت";
            case "find_phone": return "رنين العثور على الهاتف";
            case "urgent_ring": return "رنة تنبيه عاجل";
            case "locate_phone": return "تحديد موقع الهاتف";
            case "open_app": return "فتح تطبيق";
            case "play_store_open": return "فتح صفحة تطبيق في المتجر";
            case "list_apps": return "عرض التطبيقات المثبّتة";
            case "dial": return "فتح شاشة الاتصال";
            case "clipboard": return "نسخ نص للحافظة";
            case "tts": return "نطق رسالة صوتية";
            case "status": return "فحص حالة الهاتف والبطارية";
            case "lock_phone": return "قفل شاشة الهاتف";
            case "focus_lock": return "تفعيل وضع التركيز";
            case "focus_unlock": return "إنهاء وضع التركيز";
            case "take_photo": return "التقاط صورة أمان";
            case "anti_theft": return "تعديل وضع ضد السرقة";
            case "web_login": return "فتح صفحة تسجيل دخول";
            case "web_read": return "قراءة صفحة ويب في الخلفية";
            case "web_interact": return "تعديل/إرسال نموذج على موقع";
            case "web_logout": return "مسح جلسات التصفح";
            case "shake_config": return "ضبط اختصار هز الهاتف";
            case "secretary": return "تعديل وضع السكرتير الذكي";
            default: return "تنفيذ أمر (" + action + ")";
        }
    }

    private static String labelEn(String action) {
        switch (action) {
            case "set_alarm": return "Set Clock Alarm";
            case "set_timer": return "Start Timer";
            case "flashlight": return "Toggle Flashlight";
            case "ringer": return "Change Ringer Mode";
            case "find_phone": return "Ring Find My Phone";
            case "urgent_ring": return "Urgent Alert Ring";
            case "locate_phone": return "Locate Phone GPS";
            case "open_app": return "Open App";
            case "play_store_open": return "Open Play Store Page";
            case "list_apps": return "List Installed Apps";
            case "dial": return "Open Dialer";
            case "clipboard": return "Copy to Clipboard";
            case "tts": return "Speak Text Aloud";
            case "status": return "Check Phone Status";
            case "lock_phone": return "Lock Phone Screen";
            case "focus_lock": return "Start Focus Lock";
            case "focus_unlock": return "Stop Focus Lock";
            case "take_photo": return "Capture Safety Photo";
            case "anti_theft": return "Toggle Anti-Theft";
            case "web_login": return "Open Web Login";
            case "web_read": return "Read Webpage";
            case "web_interact": return "Submit/Edit Web Form";
            case "web_logout": return "Clear Web Sessions";
            case "shake_config": return "Configure Shake Shortcut";
            case "secretary": return "Toggle Secretary Mode";
            default: return "Command (" + action + ")";
        }
    }
}
