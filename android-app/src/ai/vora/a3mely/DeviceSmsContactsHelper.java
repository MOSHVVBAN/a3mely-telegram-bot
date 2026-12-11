package ai.vora.a3mely;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.ContactsContract;
import android.provider.Telephony;
import android.telephony.SmsManager;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;

public class DeviceSmsContactsHelper {

    public static DeviceExecutor.ExecResult searchContacts(Context ctx, String query, int limit) {
        if (ctx.checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "PERMISSION_REQUIRED: صلاحية «جهات الاتصال» غير مفعلة لتطبيق اعملي — فعّلها من إعدادات التطبيق على موبايلك."
            );
        }
        String normQ = normalizeArabic(query);
        int cap = Math.max(1, Math.min(limit <= 0 ? 15 : limit, 30));
        StringBuilder sb = new StringBuilder("📇 نتائج جهات الاتصال:\n");
        Set<String> seen = new LinkedHashSet<>();
        int count = 0;

        String[] cols = new String[] {
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                ContactsContract.CommonDataKinds.Phone.NUMBER
        };
        try (Cursor c = ctx.getContentResolver().query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                cols,
                null,
                null,
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC"
        )) {
            if (c != null) {
                while (c.moveToNext() && count < cap) {
                    String name = c.getString(0);
                    String num = c.getString(1);
                    if (name == null || num == null) continue;
                    String cleanNum = num.replaceAll("\\s+", "");
                    String key = name + "|" + cleanNum;
                    if (seen.contains(key)) continue;
                    if (normQ.isEmpty()
                            || normalizeArabic(name).contains(normQ)
                            || cleanNum.contains(normQ)) {
                        seen.add(key);
                        sb.append("• ").append(name).append(" — ").append(cleanNum).append("\n");
                        count++;
                    }
                }
            }
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر قراءة جهات الاتصال: " + e.getMessage());
        }
        if (count == 0) {
            return new DeviceExecutor.ExecResult(false, "لم أجد جهة اتصال مطابقة لـ «" + query + "».");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult readSmsInbox(Context ctx, String query, String sender, int limit) {
        if (ctx.checkSelfPermission(Manifest.permission.READ_SMS) != PackageManager.PERMISSION_GRANTED) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "PERMISSION_REQUIRED: صلاحية «قراءة الرسائل القصيرة SMS» غير مفعلة لتطبيق اعملي — فعّلها من إعدادات التطبيق."
            );
        }
        String normQ = normalizeArabic(query);
        String normSender = normalizeArabic(sender);
        int cap = Math.max(1, Math.min(limit <= 0 ? 10 : limit, 25));

        StringBuilder sb = new StringBuilder("📩 أحدث الرسائل القصيرة (SMS):\n");
        SimpleDateFormat fmt = new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US);
        int count = 0;

        String[] cols = new String[] {
                Telephony.Sms.ADDRESS,
                Telephony.Sms.BODY,
                Telephony.Sms.DATE
        };
        try (Cursor c = ctx.getContentResolver().query(
                Telephony.Sms.Inbox.CONTENT_URI,
                cols,
                null,
                null,
                Telephony.Sms.DEFAULT_SORT_ORDER
        )) {
            if (c != null) {
                while (c.moveToNext() && count < cap) {
                    String addr = c.getString(0);
                    String body = c.getString(1);
                    long dt = c.getLong(2);
                    if (addr == null) addr = "غير معروف";
                    if (body == null) body = "";
                    if (!normSender.isEmpty() && !normalizeArabic(addr).contains(normSender)) continue;
                    if (!normQ.isEmpty()
                            && !normalizeArabic(body).contains(normQ)
                            && !normalizeArabic(addr).contains(normQ)) {
                        continue;
                    }
                    String snippet = body.length() > 220 ? (body.substring(0, 220) + "…") : body;
                    sb.append("• [").append(fmt.format(new Date(dt))).append("] ")
                            .append(addr).append(": ").append(snippet).append("\n");
                    count++;
                }
            }
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر قراءة رسائل SMS: " + e.getMessage());
        }
        if (count == 0) {
            return new DeviceExecutor.ExecResult(true, "📩 لا توجد رسائل SMS مطابقة للبحث حالياً.");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult sendSmsMessage(Context ctx, String phone, String text) {
        String cleanPhone = phone == null ? "" : phone.replaceAll("[^0-9+]", "").trim();
        String body = text == null ? "" : text.trim();
        if (cleanPhone.isEmpty() || body.isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "FAILED: رقم المستلم أو نص الرسالة فارغ.");
        }
        if (ctx.checkSelfPermission(Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED) {
            try {
                SmsManager sm = SmsManager.getDefault();
                ArrayList<String> parts = sm.divideMessage(body);
                if (parts.size() > 1) {
                    sm.sendMultipartTextMessage(cleanPhone, null, parts, null, null);
                } else {
                    sm.sendTextMessage(cleanPhone, null, body, null, null);
                }
                return new DeviceExecutor.ExecResult(
                        true,
                        "✅ تم إرسال رسالة SMS مباشرة إلى " + cleanPhone + " بنجاح."
                );
            } catch (Exception e) {
                return openSmsComposerFallback(ctx, cleanPhone, body, e.getMessage());
            }
        }
        return openSmsComposerFallback(ctx, cleanPhone, body, "صلاحية SEND_SMS غير مفعلة");
    }

    private static DeviceExecutor.ExecResult openSmsComposerFallback(
            Context ctx, String cleanPhone, String body, String reason
    ) {
        Intent i = new Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + Uri.encode(cleanPhone)));
        i.putExtra("sms_body", body);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ctx.startActivity(i);
            } catch (Throwable ignored) {
            }
        });
        return new DeviceExecutor.ExecResult(
                true,
                "📱 فتحتلك تطبيق الرسائل جاهز بالرقم " + cleanPhone + " والنص مكتوب (السبب: " + reason + ") — اضغط إرسال."
        );
    }

    private static String normalizeArabic(String s) {
        if (s == null) return "";
        return s.trim().toLowerCase(Locale.ROOT)
                .replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا')
                .replace('ة', 'ه').replace('ى', 'ي');
    }
}
