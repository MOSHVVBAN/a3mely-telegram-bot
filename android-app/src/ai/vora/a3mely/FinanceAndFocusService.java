package ai.vora.a3mely;

import android.app.Notification;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONObject;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Local privacy-preserving assistant for:
 * 1) Parsing InstaPay / bank / wallet debit amounts locally (never sends raw text or OTPs).
 * 2) Counting missed notifications by app & alerting on urgent keywords during Focus Secretary Mode.
 */
public class FinanceAndFocusService extends NotificationListenerService {
    private static volatile boolean secretaryActive = false;
    private static final Map<String, Integer> missedByApp = new LinkedHashMap<>();
    private static final Map<String, Integer> senderBurstCount = new LinkedHashMap<>();
    private static long lastExpenseHashTime = 0;
    private static String lastExpenseSig = "";

    private static final Pattern AMOUNT_RE = Pattern.compile(
            "(?:egp|ج\\.م|جم|جنيه|sar|ريال|usd|\\$)\\s*([0-9][0-9,]*(?:\\.[0-9]{1,2})?)|([0-9][0-9,]*(?:\\.[0-9]{1,2})?)\\s*(?:egp|ج\\.م|جم|جنيه|sar|ريال)",
            Pattern.CASE_INSENSITIVE);

    public static synchronized void setSecretaryMode(boolean enable) {
        secretaryActive = enable;
        if (enable) {
            missedByApp.clear();
            senderBurstCount.clear();
        }
    }

    public static synchronized String finishAndBuildSummary() {
        secretaryActive = false;
        if (missedByApp.isEmpty()) {
            return "تم إنهاء وضع السكرتير وإعادة الصوت العام — لم تصلك أي إشعارات أثناء انشغالك.";
        }
        StringBuilder sb = new StringBuilder("تم إنهاء وضع السكرتير وإعادة الصوت العام.\nملخص الإشعارات الفائتة:\n");
        for (Map.Entry<String, Integer> e : missedByApp.entrySet()) {
            sb.append("• ").append(e.getKey()).append(": ").append(e.getValue()).append(" إشعار\n");
        }
        missedByApp.clear();
        senderBurstCount.clear();
        return sb.toString().trim();
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null || sbn.isOngoing()) return;
        String pkg = sbn.getPackageName();
        if (pkg == null || pkg.equals(getPackageName()) || "android".equals(pkg)) return;

        Bundle extras = sbn.getNotification().extras;
        if (extras == null) return;
        CharSequence csTitle = extras.getCharSequence(Notification.EXTRA_TITLE);
        CharSequence csText = extras.getCharSequence(Notification.EXTRA_TEXT);
        String title = csTitle != null ? csTitle.toString() : "";
        String body = csText != null ? csText.toString() : "";
        if (body.isEmpty() && title.isEmpty()) return;

        // 1. Local Financial Transaction Parser (InstaPay / Wallets / Banks)
        checkLocalFinanceAlert(pkg, title, body);

        // 2. Smart Focus Secretary Mode (count locally + break through for emergencies!)
        if (secretaryActive) {
            handleSecretaryFilter(pkg, title, body);
        }
    }

    private void checkLocalFinanceAlert(String pkg, String title, String body) {
        String combinedLower = (pkg + " " + title + " " + body).toLowerCase(Locale.ROOT);
        // Never touch OTP / verification code messages
        if (combinedLower.contains("otp") || combinedLower.contains("كود") || combinedLower.contains("رمز التحقق")) {
            return;
        }

        String provider = detectFinanceProvider(pkg.toLowerCase(Locale.ROOT), title.toLowerCase(Locale.ROOT));
        if (provider == null) return;

        boolean isDebit = combinedLower.contains("خصم") || combinedLower.contains("تحويل")
                || combinedLower.contains("سحب") || combinedLower.contains("شراء")
                || combinedLower.contains("دفع") || combinedLower.contains("تم ارسال")
                || combinedLower.contains("debited") || combinedLower.contains("paid")
                || combinedLower.contains("transfer") || combinedLower.contains("purchase");
        if (!isDebit) return;

        Matcher m = AMOUNT_RE.matcher(body + " " + title);
        if (!m.find()) return;
        String numRaw = m.group(1) != null ? m.group(1) : m.group(2);
        if (numRaw == null) return;

        double amount;
        try {
            amount = Double.parseDouble(numRaw.replace(",", ""));
        } catch (NumberFormatException e) {
            return;
        }
        if (amount <= 0) return;

        String sig = provider + ":" + amount;
        long now = System.currentTimeMillis();
        if (sig.equals(lastExpenseSig) && (now - lastExpenseHashTime) < 45_000L) {
            return;
        }
        lastExpenseSig = sig;
        lastExpenseHashTime = now;

        String curr = combinedLower.contains("sar") || combinedLower.contains("ريال") ? "SAR"
                : (combinedLower.contains("usd") || combinedLower.contains("$") ? "USD" : "EGP");
        uploadParsedExpense(amount, curr, provider);
    }

    private String detectFinanceProvider(String pkg, String title) {
        if (pkg.contains("instapay") || title.contains("instapay") || title.contains("انستاباي")) return "InstaPay";
        if (title.contains("vodafone cash") || title.contains("فودافون كاش") || title.contains("vf cash")) return "فودافون كاش";
        if (pkg.contains("fawry") || title.contains("fawry") || title.contains("فوري")) return "فوري";
        if (pkg.contains("telda") || title.contains("telda") || title.contains("تيلدا")) return "Telda";
        if (pkg.contains("klivvr") || title.contains("klivvr")) return "Klivvr";
        if (title.contains("cib") || title.contains("nbe") || title.contains("البنك الاهلي")
                || title.contains("بنك مصر") || title.contains("banque misr") || title.contains("qnb")
                || title.contains("bank")) return "بطاقة بنكية";
        return null;
    }

    private void uploadParsedExpense(double amount, String curr, String provider) {
        SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        final String token = sp.getString("device_token", "");
        if (token.isEmpty()) return;

        new Thread(() -> {
            try {
                URL url = new URL(MainActivity.SERVER_URL + "/api/device/auto_expense");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("POST");
                conn.setRequestProperty("Authorization", "Bearer " + token);
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(8000);

                JSONObject payload = new JSONObject();
                payload.put("amount", amount);
                payload.put("currency", curr);
                payload.put("provider", provider);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(payload.toString().getBytes(StandardCharsets.UTF_8));
                }
                conn.getResponseCode();
            } catch (Exception ignored) {
            }
        }).start();
    }

    private synchronized void handleSecretaryFilter(String pkg, String title, String body) {
        String appName = getReadableAppLabel(pkg);
        missedByApp.put(appName, missedByApp.getOrDefault(appName, 0) + 1);

        String senderKey = pkg + ":" + title;
        int burst = senderBurstCount.getOrDefault(senderKey, 0) + 1;
        senderBurstCount.put(senderKey, burst);

        String low = body.toLowerCase(Locale.ROOT);
        boolean urgentWord = low.contains("ضروري") || low.contains("مستعجل") || low.contains("عاجل")
                || low.contains("طوارئ") || low.contains("كلمني حالا") || low.contains("urgent")
                || low.contains("emergency");

        if (urgentWord || burst == 3) {
            try {
                Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
                Ringtone r = RingtoneManager.getRingtone(this, uri);
                if (r != null) r.play();
            } catch (Exception ignored) {
            }
        }
    }

    private String getReadableAppLabel(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
            CharSequence lbl = pm.getApplicationLabel(ai);
            return lbl != null ? lbl.toString() : pkg;
        } catch (Exception e) {
            return pkg;
        }
    }
}
