package ai.vora.a3mely;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Scanner;

public class MainActivity extends Activity {
    public static final String PREFS = "a3mely_prefs";
    public static final String SERVER_URL = "https://moshvvban-a3mely-bot.hf.space";

    private TextView statusLabel;
    private EditText codeInput;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 101);
        }

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#0F172A"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(22);
        root.setPadding(pad, dp(42), pad, pad);

        TextView title = new TextView(this);
        title.setText("🤖 A3MELY | اعملي");
        title.setTextSize(26);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(Color.WHITE);
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("متحكم الموبايل الذكي عبر تليجرام • تطوير VORA");
        sub.setTextSize(14);
        sub.setTextColor(Color.parseColor("#94A3B8"));
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(6), 0, dp(24));
        root.addView(sub);

        statusLabel = new TextView(this);
        statusLabel.setTextSize(15);
        statusLabel.setPadding(dp(16), dp(14), dp(16), dp(14));
        statusLabel.setBackground(roundRect("#1E293B", 14));
        statusLabel.setGravity(Gravity.CENTER);
        root.addView(statusLabel);

        codeInput = new EditText(this);
        codeInput.setHint("اكتب كود الربط (6 أرقام من أمر /phone)");
        codeInput.setHintTextColor(Color.parseColor("#64748B"));
        codeInput.setTextColor(Color.WHITE);
        codeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        codeInput.setGravity(Gravity.CENTER);
        codeInput.setTextSize(18);
        codeInput.setPadding(dp(14), dp(14), dp(14), dp(14));
        codeInput.setBackground(roundRect("#1E293B", 12));
        LinearLayout.LayoutParams inLp = new LinearLayout.LayoutParams(-1, -2);
        inLp.setMargins(0, dp(20), 0, dp(12));
        root.addView(codeInput, inLp);

        Button pairBtn = makeBtn("🔗 ربط الموبايل وتشغيل التحكم الآن", "#6366F1");
        pairBtn.setOnClickListener(v -> pairWithServer());
        root.addView(pairBtn);

        TextView permHeader = new TextView(this);
        permHeader.setText("⚡ صلاحيات هامة لتنفيذ كل الأوامر في الخلفية:");
        permHeader.setTextColor(Color.parseColor("#CBD5E1"));
        permHeader.setTextSize(14);
        permHeader.setPadding(0, dp(26), 0, dp(8));
        root.addView(permHeader);

        Button overlayBtn = makeBtn("1️⃣ السماح بفتح التطبيقات والمنبهات بالخلفية", "#0EA5E9");
        overlayBtn.setOnClickListener(v -> {
            if (!Settings.canDrawOverlays(this)) {
                startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } else {
                Toast.makeText(this, "مفعلة بالفعل ✅", Toast.LENGTH_SHORT).show();
            }
        });
        root.addView(overlayBtn);

        Button dndBtn = makeBtn("2️⃣ صلاحية التحكم في الوضع الصامت (DND)", "#10B981");
        dndBtn.setOnClickListener(v -> {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null && !nm.isNotificationPolicyAccessGranted()) {
                startActivity(new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS));
            } else {
                Toast.makeText(this, "مفعلة بالفعل ✅", Toast.LENGTH_SHORT).show();
            }
        });
        root.addView(dndBtn);

        Button batBtn = makeBtn("3️⃣ منع النظام من إيقاف الخدمة بالخلفية", "#F59E0B");
        batBtn.setOnClickListener(v -> {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName()));
            startActivity(i);
        });
        root.addView(batBtn);

        scroll.addView(root);
        setContentView(scroll);
        refreshStatusAndStartIfPaired();
    }

    private void refreshStatusAndStartIfPaired() {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        String tok = sp.getString("device_token", "");
        if (!tok.isEmpty()) {
            statusLabel.setText("🟢 الموبايل مربوط بـ A3MELY وشغال في الخلفية!");
            statusLabel.setTextColor(Color.parseColor("#4ADE80"));
            Intent svc = new Intent(this, BridgeService.class);
            startForegroundService(svc);
        } else {
            statusLabel.setText("⚪ ابعت /phone لبوت تليجرام واكتب الكود هنا");
            statusLabel.setTextColor(Color.parseColor("#FACC15"));
        }
    }

    private void pairWithServer() {
        final String code = codeInput.getText().toString().trim();
        if (code.length() < 6) {
            Toast.makeText(this, "اكتب الكود المكون من 6 أرقام الأول", Toast.LENGTH_SHORT).show();
            return;
        }
        statusLabel.setText("⏳ جاري الربط بالسيرفر...");
        new Thread(() -> {
            try {
                URL url = new URL(SERVER_URL + "/api/device/pair");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("POST");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(10000);

                JSONObject body = new JSONObject();
                body.put("code", code);
                body.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);

                try (OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }

                if (conn.getResponseCode() == 200) {
                    Scanner sc = new Scanner(conn.getInputStream(), "UTF-8").useDelimiter("\\A");
                    JSONObject resp = new JSONObject(sc.hasNext() ? sc.next() : "{}");
                    String token = resp.getString("device_token");
                    getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString("device_token", token).apply();
                    runOnUiThread(() -> {
                        codeInput.setText("");
                        Toast.makeText(this, "تم ربط الموبايل بنجاح! 🚀", Toast.LENGTH_LONG).show();
                        refreshStatusAndStartIfPaired();
                    });
                } else {
                    runOnUiThread(() -> {
                        statusLabel.setText("❌ الكود غير صحيح أو انتهت صلاحيته — ابعت /phone من جديد");
                        statusLabel.setTextColor(Color.parseColor("#F87171"));
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    statusLabel.setText("⚠️ خطأ في الاتصال: " + e.getMessage());
                    statusLabel.setTextColor(Color.parseColor("#F87171"));
                });
            }
        }).start();
    }

    private Button makeBtn(String text, String hexColor) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(15);
        b.setBackground(roundRect(hexColor, 12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(8), 0, dp(4));
        b.setLayoutParams(lp);
        b.setPadding(dp(12), dp(13), dp(12), dp(13));
        return b;
    }

    private GradientDrawable roundRect(String hex, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(hex));
        gd.setCornerRadius(dp(radiusDp));
        return gd;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
