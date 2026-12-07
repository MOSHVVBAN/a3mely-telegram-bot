package ai.vora.a3mely;

import android.app.Activity;
import android.app.NotificationManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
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
    private Button overlayBtn;
    private Button dndBtn;
    private Button batBtn;
    private Button locBtn;
    private Button camBtn;
    private Button adminBtn;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 101);
        }
        getWindow().setStatusBarColor(Color.parseColor("#FFFFFF"));

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#F5F6F8"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        root.setPadding(pad, dp(32), pad, pad);

        TextView title = new TextView(this);
        title.setText("اعملي");
        title.setTextSize(26);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(Color.parseColor("#111827"));
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("إعدادات ربط الهاتف والتحكم المباشر");
        sub.setTextSize(14);
        sub.setTextColor(Color.parseColor("#6B7280"));
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(4), 0, dp(20));
        root.addView(sub);

        // Card 1: Connection & Pairing
        LinearLayout pairCard = makeCard();
        statusLabel = new TextView(this);
        statusLabel.setTextSize(14);
        statusLabel.setTypeface(Typeface.DEFAULT_BOLD);
        statusLabel.setGravity(Gravity.CENTER);
        statusLabel.setPadding(dp(8), dp(6), dp(8), dp(12));
        pairCard.addView(statusLabel);

        codeInput = new EditText(this);
        codeInput.setHint("أدخل كود الربط (6 أرقام)");
        codeInput.setHintTextColor(Color.parseColor("#9CA3AF"));
        codeInput.setTextColor(Color.parseColor("#111827"));
        codeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        codeInput.setGravity(Gravity.CENTER);
        codeInput.setTextSize(17);
        codeInput.setPadding(dp(12), dp(12), dp(12), dp(12));
        codeInput.setBackground(borderedBox("#F9FAFB", "#D1D5DB", 10));
        LinearLayout.LayoutParams inLp = new LinearLayout.LayoutParams(-1, -2);
        inLp.setMargins(0, dp(4), 0, dp(12));
        pairCard.addView(codeInput, inLp);

        Button pairBtn = makePrimaryBtn("ربط الهاتف الآن");
        pairBtn.setOnClickListener(v -> pairWithServer());
        pairCard.addView(pairBtn);
        root.addView(pairCard);

        // Card 2: Required System Permissions
        LinearLayout permCard = makeCard();
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(-1, -2);
        cardLp.setMargins(0, dp(16), 0, 0);
        permCard.setLayoutParams(cardLp);

        TextView permHeader = new TextView(this);
        permHeader.setText("الصلاحيات المطلوبة للتشغيل");
        permHeader.setTextColor(Color.parseColor("#111827"));
        permHeader.setTypeface(Typeface.DEFAULT_BOLD);
        permHeader.setTextSize(15);
        permHeader.setPadding(0, 0, 0, dp(10));
        permCard.addView(permHeader);

        overlayBtn = makeOutlineBtn("");
        overlayBtn.setOnClickListener(v -> {
            if (!Settings.canDrawOverlays(this)) {
                startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } else {
                Toast.makeText(this, "صلاحية الظهور فوق التطبيقات مفعلة بالفعل", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(overlayBtn);

        dndBtn = makeOutlineBtn("");
        dndBtn.setOnClickListener(v -> {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null && !nm.isNotificationPolicyAccessGranted()) {
                startActivity(new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS));
            } else {
                Toast.makeText(this, "صلاحية التحكم في الصامت مفعلة بالفعل", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(dndBtn);

        batBtn = makeOutlineBtn("");
        batBtn.setOnClickListener(v -> {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
                startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                        Uri.parse("package:" + getPackageName())));
            } else {
                Toast.makeText(this, "التشغيل المستمر في الخلفية مفعل بالفعل", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(batBtn);

        locBtn = makeOutlineBtn("");
        locBtn.setOnClickListener(v -> {
            if (checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{
                        "android.permission.ACCESS_FINE_LOCATION",
                        "android.permission.ACCESS_COARSE_LOCATION"
                }, 102);
            } else {
                Toast.makeText(this, "ميزة العثور على الهاتف على الخريطة مفعلة بالفعل", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(locBtn);

        camBtn = makeOutlineBtn("");
        camBtn.setOnClickListener(v -> {
            if (checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.CAMERA"}, 103);
            } else {
                Toast.makeText(this, "صلاحية الكاميرا للتصوير عن بُعد مفعلة بالفعل ✓", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(camBtn);

        adminBtn = makeOutlineBtn("");
        adminBtn.setOnClickListener(v -> {
            DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
            ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
            if (dpm != null && !dpm.isAdminActive(comp)) {
                Intent i = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
                        .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, comp)
                        .putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, "مطلوب للسماح للبوت بقفل شاشة الهاتف وقت المذاكرة أو عند الطلب.");
                startActivity(i);
            } else {
                Toast.makeText(this, "صلاحية قفل الشاشة مفعلة بالفعل ✓", Toast.LENGTH_SHORT).show();
            }
        });
        permCard.addView(adminBtn);

        root.addView(permCard);
        scroll.addView(root);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshUiState();
    }

    private void refreshUiState() {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        String tok = sp.getString("device_token", "");
        if (!tok.isEmpty()) {
            statusLabel.setText("الحالة: متصل وجاهز للتنفيذ");
            statusLabel.setTextColor(Color.parseColor("#15803D"));
            startForegroundService(new Intent(this, BridgeService.class));
        } else {
            statusLabel.setText("الحالة: غير مربوط (اطلب الكود عبر /phone)");
            statusLabel.setTextColor(Color.parseColor("#B45309"));
        }

        boolean ov = Settings.canDrawOverlays(this);
        overlayBtn.setText(ov ? "الظهور فوق التطبيقات والمنبهات (مفعل ✓)" : "تفعيل الظهور فوق التطبيقات (مطلوب للمنبهات)");
        overlayBtn.setTextColor(Color.parseColor(ov ? "#15803D" : "#1D4ED8"));

        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        boolean dnd = nm != null && nm.isNotificationPolicyAccessGranted();
        dndBtn.setText(dnd ? "التحكم في الوضع الصامت (مفعل ✓)" : "تفعيل التحكم في الوضع الصامت");
        dndBtn.setTextColor(Color.parseColor(dnd ? "#15803D" : "#374151"));

        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        boolean bat = pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
        batBtn.setText(bat ? "العمل المستمر بالخلفية (مفعل ✓)" : "السماح بالعمل المستمر في الخلفية");
        batBtn.setTextColor(Color.parseColor(bat ? "#15803D" : "#374151"));

        boolean loc = checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission("android.permission.ACCESS_COARSE_LOCATION") == PackageManager.PERMISSION_GRANTED;
        locBtn.setText(loc ? "ميزة العثور على الهاتف بالخريطة (مفعل ✓)" : "تفعيل العثور على هاتفي على الخريطة");
        locBtn.setTextColor(Color.parseColor(loc ? "#15803D" : "#374151"));

        boolean cam = checkSelfPermission("android.permission.CAMERA") == PackageManager.PERMISSION_GRANTED;
        camBtn.setText(cam ? "الكاميرا عن بُعد والحماية (مفعلة ✓)" : "تفعيل صلاحية الكاميرا (للتصوير والأمان)");
        camBtn.setTextColor(Color.parseColor(cam ? "#15803D" : "#374151"));

        DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
        boolean adm = dpm != null && dpm.isAdminActive(comp);
        adminBtn.setText(adm ? "قفل شاشة الهاتف عن بُعد (مفعل ✓)" : "تفعيل قفل شاشة الهاتف (Device Admin)");
        adminBtn.setTextColor(Color.parseColor(adm ? "#15803D" : "#1D4ED8"));
    }

    private void pairWithServer() {
        final String code = codeInput.getText().toString().trim();
        if (code.length() < 6) {
            Toast.makeText(this, "أدخل الكود المكون من 6 أرقام أولاً", Toast.LENGTH_SHORT).show();
            return;
        }
        statusLabel.setText("جاري الاتصال...");
        statusLabel.setTextColor(Color.parseColor("#4B5563"));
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
                        Toast.makeText(this, "تم ربط الهاتف بنجاح", Toast.LENGTH_SHORT).show();
                        refreshUiState();
                        if (!Settings.canDrawOverlays(this)) {
                            Toast.makeText(this, "يرجى تفعيل الظهور فوق التطبيقات لتسجيل المنبهات", Toast.LENGTH_LONG).show();
                            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                    Uri.parse("package:" + getPackageName())));
                        }
                    });
                } else {
                    runOnUiThread(() -> {
                        statusLabel.setText("الكود غير صحيح أو منتهي — اطلب /phone مجدداً");
                        statusLabel.setTextColor(Color.parseColor("#DC2626"));
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    statusLabel.setText("تعذر الاتصال بالسيرفر");
                    statusLabel.setTextColor(Color.parseColor("#DC2626"));
                });
            }
        }).start();
    }

    private LinearLayout makeCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(borderedBox("#FFFFFF", "#E5E7EB", 14));
        int p = dp(16);
        card.setPadding(p, p, p, p);
        return card;
    }

    private Button makePrimaryBtn(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(15);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor("#1A73E8"));
        gd.setCornerRadius(dp(10));
        b.setBackground(gd);
        b.setPadding(dp(12), dp(12), dp(12), dp(12));
        return b;
    }

    private Button makeOutlineBtn(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setBackground(borderedBox("#F9FAFB", "#D1D5DB", 10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(6), 0, dp(4));
        b.setLayoutParams(lp);
        b.setPadding(dp(12), dp(12), dp(12), dp(12));
        return b;
    }

    private GradientDrawable borderedBox(String fillHex, String strokeHex, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(fillHex));
        gd.setCornerRadius(dp(radiusDp));
        gd.setStroke(dp(1), Color.parseColor(strokeHex));
        return gd;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
