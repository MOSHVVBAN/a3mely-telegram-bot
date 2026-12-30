package ai.vora.a3mely;

import android.app.Activity;
import android.app.NotificationManager;
import android.app.admin.DevicePolicyManager;
import android.content.ClipData;
import android.content.ClipboardManager;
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
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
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
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MainActivity extends Activity {
    public static final String PREFS = "a3mely_prefs";
    public static final String SERVER_URL = "https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay";

    private LinearLayout rootLayout;
    private Button langBtn;
    private TextView subLabel;
    private TextView statusLabel;
    private LinearLayout pairInputBox;
    private EditText codeInput;
    private Button pastePairBtn;
    private Button pairBtn;
    private Button repairToggleBtn;
    private Button disconnectBtn;
    private TextView permHeader;
    private TextView permSubHeader;
    private Button overlayBtn;
    private Button dndBtn;
    private Button batBtn;
    private Button locBtn;
    private Button camBtn;
    private Button micBtn;
    private Button voiceBubbleBtn;
    private Button adminBtn;
    private TextView logHeader;
    private TextView logBody;
    private TextView privacyHeader;
    private TextView privacyBody;
    private boolean forceShowPairBox = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 101);
        }
        getWindow().setStatusBarColor(Color.parseColor("#FFFFFF"));
        if (Build.VERSION.SDK_INT >= 23) {
            getWindow().getDecorView().setSystemUiVisibility(android.view.View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#FFFFFF"));

        rootLayout = new LinearLayout(this);
        rootLayout.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        rootLayout.setPadding(pad, dp(16), pad, dp(32));

        // Top bar with Language Toggle pill
        LinearLayout topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.END);
        langBtn = new Button(this);
        langBtn.setAllCaps(false);
        langBtn.setTextSize(12);
        langBtn.setTextColor(Color.parseColor("#374151"));
        langBtn.setBackground(borderedBox("#F3F4F6", "#E5E7EB", 20));
        langBtn.setPadding(dp(14), dp(6), dp(14), dp(6));
        langBtn.setMinHeight(0);
        langBtn.setMinimumHeight(0);
        langBtn.setOnClickListener(v -> toggleLanguage());
        topBar.addView(langBtn);
        rootLayout.addView(topBar);

        // Seamless transparent A3MELY logo
        ImageView logoView = new ImageView(this);
        logoView.setImageResource(R.drawable.a3mely_logo);
        logoView.setAdjustViewBounds(true);
        logoView.setScaleType(ImageView.ScaleType.FIT_CENTER);
        LinearLayout.LayoutParams logoLp = new LinearLayout.LayoutParams(dp(220), dp(80));
        logoLp.gravity = Gravity.CENTER_HORIZONTAL;
        logoLp.setMargins(0, dp(4), 0, dp(4));
        rootLayout.addView(logoView, logoLp);

        subLabel = new TextView(this);
        subLabel.setTextSize(13);
        subLabel.setTextColor(Color.parseColor("#6B7280"));
        subLabel.setGravity(Gravity.CENTER);
        subLabel.setPadding(0, 0, 0, dp(18));
        rootLayout.addView(subLabel);

        // Card 1: Connection & Pairing
        LinearLayout pairCard = makeCard();
        statusLabel = new TextView(this);
        statusLabel.setTextSize(15);
        statusLabel.setTypeface(Typeface.DEFAULT_BOLD);
        statusLabel.setGravity(Gravity.CENTER);
        statusLabel.setPadding(dp(8), dp(6), dp(8), dp(10));
        pairCard.addView(statusLabel);

        pairInputBox = new LinearLayout(this);
        pairInputBox.setOrientation(LinearLayout.VERTICAL);

        codeInput = new EditText(this);
        codeInput.setHintTextColor(Color.parseColor("#9CA3AF"));
        codeInput.setTextColor(Color.parseColor("#111827"));
        codeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        codeInput.setGravity(Gravity.CENTER);
        codeInput.setTextSize(18);
        codeInput.setPadding(dp(12), dp(14), dp(12), dp(14));
        codeInput.setBackground(borderedBox("#FFFFFF", "#D1D5DB", 12));
        LinearLayout.LayoutParams inLp = new LinearLayout.LayoutParams(-1, -2);
        inLp.setMargins(0, dp(4), 0, dp(10));
        pairInputBox.addView(codeInput, inLp);

        pastePairBtn = makeSecondaryAccentBtn("");
        pastePairBtn.setOnClickListener(v -> pasteAndPair());
        LinearLayout.LayoutParams ppLp = new LinearLayout.LayoutParams(-1, -2);
        ppLp.setMargins(0, 0, 0, dp(8));
        pairInputBox.addView(pastePairBtn, ppLp);

        pairBtn = makePrimaryBtn("");
        pairBtn.setOnClickListener(v -> pairWithServer());
        pairInputBox.addView(pairBtn);
        pairCard.addView(pairInputBox);

        Button openWebAppBtn = makePrimaryBtn("💬 فتح شات ومكالمة اعملي");
        LinearLayout.LayoutParams webLp = new LinearLayout.LayoutParams(-1, -2);
        webLp.setMargins(0, dp(10), 0, dp(8));
        openWebAppBtn.setOnClickListener(v -> startActivity(new Intent(this, A3melyWebAppActivity.class)));
        pairCard.addView(openWebAppBtn, webLp);

        repairToggleBtn = makeOutlineBtn("");
        repairToggleBtn.setTextColor(Color.parseColor("#4B5563"));
        repairToggleBtn.setOnClickListener(v -> {
            forceShowPairBox = !forceShowPairBox;
            refreshUiState();
        });
        pairCard.addView(repairToggleBtn);
        rootLayout.addView(pairCard);

        // Card 2: Required System Permissions
        LinearLayout permCard = makeCard();
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(-1, -2);
        cardLp.setMargins(0, dp(16), 0, 0);
        permCard.setLayoutParams(cardLp);

        permHeader = new TextView(this);
        permHeader.setTextColor(Color.parseColor("#111827"));
        permHeader.setTypeface(Typeface.DEFAULT_BOLD);
        permHeader.setTextSize(15);
        permHeader.setPadding(0, 0, 0, dp(4));
        permCard.addView(permHeader);

        permSubHeader = new TextView(this);
        permSubHeader.setTextColor(Color.parseColor("#6B7280"));
        permSubHeader.setTextSize(12);
        permSubHeader.setPadding(0, 0, 0, dp(10));
        permCard.addView(permSubHeader);

        Button accessBtn = makePrimaryBtn("🤖 تفعيل التحكم الكامل بالشاشة (Accessibility)");
        LinearLayout.LayoutParams accLp = new LinearLayout.LayoutParams(-1, -2);
        accLp.setMargins(0, 0, 0, dp(8));
        accessBtn.setOnClickListener(v -> {
            try {
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
            } catch (Exception ignored) {}
        });
        permCard.addView(accessBtn, accLp);

        overlayBtn = makeOutlineBtn("");
        overlayBtn.setOnClickListener(v -> {
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName())));
        });
        permCard.addView(overlayBtn);

        dndBtn = makeOutlineBtn("");
        dndBtn.setOnClickListener(v -> {
            startActivity(new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS));
        });
        permCard.addView(dndBtn);

        batBtn = makeOutlineBtn("");
        batBtn.setOnClickListener(v -> {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
                startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                        Uri.parse("package:" + getPackageName())));
            } else {
                startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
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
                openAppPermissionsSettings();
            }
        });
        permCard.addView(locBtn);

        camBtn = makeOutlineBtn("");
        camBtn.setOnClickListener(v -> {
            if (checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.CAMERA"}, 103);
            } else {
                openAppPermissionsSettings();
            }
        });
        permCard.addView(camBtn);

        micBtn = makeOutlineBtn("");
        micBtn.setOnClickListener(v -> {
            if (checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, 104);
            } else {
                openAppPermissionsSettings();
            }
        });
        permCard.addView(micBtn);

        voiceBubbleBtn = makeOutlineBtn("");
        voiceBubbleBtn.setOnClickListener(v -> toggleFloatingVoiceBubble());
        permCard.addView(voiceBubbleBtn);

        adminBtn = makeOutlineBtn("");
        adminBtn.setOnClickListener(v -> {
            DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
            ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
            if (dpm != null && !dpm.isAdminActive(comp)) {
                Intent i = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
                        .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, comp)
                        .putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                                t("مطلوب فقط لو عايز قفل الشاشة وقت المذاكرة أو وضع ضد السرقة.",
                                        "Only needed if you want Focus Screen Lock or Anti-Theft."));
                startActivity(i);
            } else if (dpm != null) {
                dpm.removeActiveAdmin(comp);
                getSharedPreferences(PREFS, MODE_PRIVATE).edit().putBoolean(AntiTheftHelper.KEY_ARMED, false).apply();
                Toast.makeText(this, t("تم إيقاف صلاحية قفل الشاشة ✓", "Screen lock permission disabled ✓"), Toast.LENGTH_SHORT).show();
                refreshUiState();
            }
        });
        permCard.addView(adminBtn);

        rootLayout.addView(permCard);

        // Transparent Activity Log Card (last 5 commands)
        LinearLayout logCard = makeCard();
        LinearLayout.LayoutParams logLp = new LinearLayout.LayoutParams(-1, -2);
        logLp.setMargins(0, dp(14), 0, 0);
        logCard.setLayoutParams(logLp);

        logHeader = new TextView(this);
        logHeader.setTextColor(Color.parseColor("#111827"));
        logHeader.setTypeface(Typeface.DEFAULT_BOLD);
        logHeader.setTextSize(15);
        logHeader.setPadding(0, 0, 0, dp(6));
        logCard.addView(logHeader);

        logBody = new TextView(this);
        logBody.setTextColor(Color.parseColor("#4B5563"));
        logBody.setTextSize(12.5f);
        logBody.setLineSpacing(dp(4), 1.0f);
        logCard.addView(logBody);
        rootLayout.addView(logCard);

        // Privacy & Security Transparency Card + 1-Tap Disconnect & Wipe
        LinearLayout privCard = makeCard();
        LinearLayout.LayoutParams privLp = new LinearLayout.LayoutParams(-1, -2);
        privLp.setMargins(0, dp(14), 0, 0);
        privCard.setLayoutParams(privLp);

        privacyHeader = new TextView(this);
        privacyHeader.setTextColor(Color.parseColor("#111827"));
        privacyHeader.setTypeface(Typeface.DEFAULT_BOLD);
        privacyHeader.setTextSize(15);
        privacyHeader.setPadding(0, 0, 0, dp(6));
        privCard.addView(privacyHeader);

        privacyBody = new TextView(this);
        privacyBody.setTextColor(Color.parseColor("#4B5563"));
        privacyBody.setTextSize(12.5f);
        privacyBody.setLineSpacing(dp(4), 1.0f);
        privCard.addView(privacyBody);

        disconnectBtn = makeOutlineBtn("");
        disconnectBtn.setTextColor(Color.parseColor("#DC2626"));
        disconnectBtn.setOnClickListener(v -> disconnectAndWipeAll());
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(-1, -2);
        dlp.setMargins(0, dp(12), 0, 0);
        disconnectBtn.setLayoutParams(dlp);
        privCard.addView(disconnectBtn);
        rootLayout.addView(privCard);

        LinearLayout footerBox = new LinearLayout(this);
        footerBox.setOrientation(LinearLayout.VERTICAL);
        footerBox.setGravity(Gravity.CENTER_HORIZONTAL);
        LinearLayout.LayoutParams flp = new LinearLayout.LayoutParams(-1, -2);
        flp.setMargins(0, dp(22), 0, dp(8));
        footerBox.setLayoutParams(flp);

        TextView poweredLbl = new TextView(this);
        poweredLbl.setText("Powered by VORA");
        poweredLbl.setTextSize(13);
        poweredLbl.setTypeface(Typeface.DEFAULT_BOLD);
        poweredLbl.setTextColor(Color.parseColor("#374151"));
        poweredLbl.setGravity(Gravity.CENTER);
        poweredLbl.setOnClickListener(v -> openUrl("https://vora-portfolio.vercel.app"));
        footerBox.addView(poweredLbl);

        TextView handleLbl = new TextView(this);
        handleLbl.setText("@voracoded");
        handleLbl.setTextSize(11);
        handleLbl.setTextColor(Color.parseColor("#64748B"));
        handleLbl.setGravity(Gravity.CENTER);
        handleLbl.setPadding(0, dp(2), 0, dp(10));
        footerBox.addView(handleLbl);

        LinearLayout socialRow = new LinearLayout(this);
        socialRow.setOrientation(LinearLayout.HORIZONTAL);
        socialRow.setGravity(Gravity.CENTER);
        socialRow.setLayoutDirection(View.LAYOUT_DIRECTION_LTR);
        socialRow.addView(makeSocialPill("Facebook", "#94A3B8", "https://facebook.com/voracoded"));
        socialRow.addView(makeSocialPill("TikTok", "#94A3B8", "https://tiktok.com/@voracoded"));
        socialRow.addView(makeSocialPill("Instagram", "#94A3B8", "https://instagram.com/voracoded"));
        socialRow.addView(makeSocialPill("WhatsApp", "#94A3B8", "https://wa.me/201098290657"));
        footerBox.addView(socialRow);

        rootLayout.addView(footerBox);
        scroll.addView(rootLayout);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshUiState();
    }

    private boolean isEnglish() {
        return "en".equals(getSharedPreferences(PREFS, MODE_PRIVATE).getString("app_lang", "ar"));
    }

    private String t(String ar, String en) {
        return isEnglish() ? en : ar;
    }

    private void toggleLanguage() {
        String next = isEnglish() ? "ar" : "en";
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString("app_lang", next).apply();
        refreshUiState();
    }

    private void pasteAndPair() {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (cm != null && cm.hasPrimaryClip()) {
                ClipData clip = cm.getPrimaryClip();
                if (clip != null && clip.getItemCount() > 0 && clip.getItemAt(0).getText() != null) {
                    String raw = clip.getItemAt(0).getText().toString();
                    Matcher m = Pattern.compile("\\b(\\d{6})\\b").matcher(raw);
                    if (m.find()) {
                        codeInput.setText(m.group(1));
                        pairWithServer();
                        return;
                    }
                }
            }
        } catch (Exception ignored) {
        }
        Toast.makeText(this, t("انسخ الكود المكون من 6 أرقام من /phone أولاً", "Copy the 6-digit code from /phone first"), Toast.LENGTH_SHORT).show();
    }

    private void refreshUiState() {
        boolean en = isEnglish();
        rootLayout.setLayoutDirection(en ? View.LAYOUT_DIRECTION_LTR : View.LAYOUT_DIRECTION_RTL);
        langBtn.setText(en ? "عربي" : "EN");
        subLabel.setText("A3MELY — say it, done.");
        codeInput.setHint(t("أدخل كود الربط (6 أرقام)", "Enter 6-digit pairing code"));
        pastePairBtn.setText(t("لصق الكود والربط فوراً", "Paste Code & Pair"));
        pairBtn.setText(t("ربط الهاتف", "Pair Phone"));
        permHeader.setText(t("الصلاحيات الاختيارية", "Optional Permissions"));
        permSubHeader.setText(t(
                "فعّل بس اللي محتاجه — واضغط على أي صلاحية مفعّلة لإيقافها.",
                "Enable only what you need — tap any enabled permission to turn it off."
        ));
        logHeader.setText(t("آخر 5 أوامر منفّذة", "Last 5 Commands"));
        logBody.setText(ActivityLogHelper.formatLog(this, en));
        privacyHeader.setText(t("الخصوصية والأمان", "Privacy & Security"));
        privacyBody.setText(t(
                "• لا نطلب أبداً قراءة رسائلك (SMS)، جهات اتصالك، إشعاراتك، أو صور ومعرض موبايلك.\n"
                        + "• كل صلاحية اختيارية تماماً وتقدر توقفها في أي لحظة.\n"
                        + "• أي أمر بيتنفذ بيظهر فوق في السجل بوقته.",
                "• We never ask for SMS, Contacts, Notifications, or Photos/Gallery.\n"
                        + "• Every permission is optional and revocable anytime.\n"
                        + "• Every executed command appears in the log above."
        ));
        disconnectBtn.setText(t("فصل الموبايل وإلغاء الصلاحيات", "Disconnect & Revoke Permissions"));

        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        String tok = sp.getString("device_token", "");
        boolean isPaired = !tok.isEmpty();
        disconnectBtn.setVisibility(isPaired ? View.VISIBLE : View.GONE);

        if (isPaired) {
            statusLabel.setText(t("● متصل وجاهز للتنفيذ", "● Connected & Ready"));
            statusLabel.setTextColor(Color.parseColor("#059669"));
            startForegroundService(new Intent(this, BridgeService.class));
            pairInputBox.setVisibility(forceShowPairBox ? View.VISIBLE : View.GONE);
            repairToggleBtn.setVisibility(View.VISIBLE);
            repairToggleBtn.setText(forceShowPairBox
                    ? t("إخفاء خانة إعادة الربط", "Hide Re-pair Box")
                    : t("تغيير الربط بحساب آخر", "Switch / Re-pair Account"));
        } else {
            statusLabel.setText(t("○ غير مربوط — اطلب الكود من /phone", "○ Not Paired — Get code via /phone"));
            statusLabel.setTextColor(Color.parseColor("#B45309"));
            pairInputBox.setVisibility(View.VISIBLE);
            repairToggleBtn.setVisibility(View.GONE);
        }

        boolean ov = Settings.canDrawOverlays(this);
        overlayBtn.setText(ov ? t("الظهور فوق التطبيقات مفعلة ✓ (اضغط للإيقاف)", "Display Over Apps ✓ (Tap to disable)")
                : t("لو عايز منبهات ومؤقتات ← فعّل الظهور فوق التطبيقات", "For Alarms & Timers → Enable Display Over Apps"));
        overlayBtn.setTextColor(Color.parseColor(ov ? "#059669" : "#374151"));

        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        boolean dnd = nm != null && nm.isNotificationPolicyAccessGranted();
        dndBtn.setText(dnd ? t("التحكم في الصامت مفعل ✓ (اضغط للإيقاف)", "Silent / DND Control ✓ (Tap to disable)")
                : t("لو عايز تحويل الموبايل لصامت ← فعّل التحكم في الصوت", "For Silent Mode → Enable DND Control"));
        dndBtn.setTextColor(Color.parseColor(dnd ? "#059669" : "#374151"));

        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        boolean bat = pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
        batBtn.setText(bat ? t("العمل بالخلفية مفعل ✓ (اضغط للإيقاف)", "Background Keep-Alive ✓ (Tap to disable)")
                : t("لو عايز استجابة فورية دايماً ← فعّل العمل في الخلفية", "For Instant Response → Allow Background"));
        batBtn.setTextColor(Color.parseColor(bat ? "#059669" : "#374151"));

        boolean loc = checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission("android.permission.ACCESS_COARSE_LOCATION") == PackageManager.PERMISSION_GRANTED;
        locBtn.setText(loc ? t("العثور على الهاتف مفعل ✓ (اضغط للإيقاف)", "Find My Phone (GPS) ✓ (Tap to disable)")
                : t("لو عايز العثور على موبايلك ← فعّل صلاحية الموقع", "For Find My Phone → Enable Location"));
        locBtn.setTextColor(Color.parseColor(loc ? "#059669" : "#374151"));

        boolean cam = checkSelfPermission("android.permission.CAMERA") == PackageManager.PERMISSION_GRANTED;
        camBtn.setText(cam ? t("الكاميرا والحماية مفعلة ✓ (اضغط للإيقاف)", "Camera & Safety Snap ✓ (Tap to disable)")
                : t("لو عايز سيلفي الأمان وضد السرقة ← فعّل الكاميرا", "For Safety Selfie & Anti-Theft → Enable Camera"));
        camBtn.setTextColor(Color.parseColor(cam ? "#059669" : "#374151"));

        boolean mic = checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED;
        micBtn.setText(mic ? t("الأوامر الصوتية السريعة مفعلة ✓ (اضغط للإيقاف)", "Quick Voice Commands ✓ (Tap to disable)")
                : t("لو عايز أوامر صوتية من أي شاشة ← فعّل الميكروفون", "For Quick Voice Commands → Enable Mic"));
        micBtn.setTextColor(Color.parseColor(mic ? "#059669" : "#374151"));

        boolean bubbleOn = sp.getBoolean(FloatingVoiceService.KEY_BUBBLE_ENABLED, false) && ov;
        voiceBubbleBtn.setText(bubbleOn ? t("الزر العائم للأوامر الصوتية مفعل ✓ (اضغط للإخفاء)", "Floating Voice Bubble ON ✓ (Tap to hide)")
                : t("إظهار زر عائم للأوامر الصوتية السريعة 🎙️", "Show Floating Quick-Voice Bubble 🎙️"));
        voiceBubbleBtn.setTextColor(Color.parseColor(bubbleOn ? "#059669" : "#374151"));

        DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
        boolean adm = dpm != null && dpm.isAdminActive(comp);
        adminBtn.setText(adm ? t("قفل الشاشة والأمان مفعل ✓ (اضغط للإيقاف)", "Screen Lock Admin ✓ (Tap to disable)")
                : t("لو عايز قفل الشاشة للمذاكرة وضد السرقة ← فعّل قفل الشاشة", "For Focus Lock & Anti-Theft → Enable Screen Lock"));
        adminBtn.setTextColor(Color.parseColor(adm ? "#059669" : "#374151"));
    }

    private void toggleFloatingVoiceBubble() {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        boolean currentlyOn = sp.getBoolean(FloatingVoiceService.KEY_BUBBLE_ENABLED, false);
        if (currentlyOn) {
            sp.edit().putBoolean(FloatingVoiceService.KEY_BUBBLE_ENABLED, false).apply();
            stopService(new Intent(this, FloatingVoiceService.class));
            refreshUiState();
            return;
        }
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, t("فعّل صلاحية الظهور فوق التطبيقات أولاً", "Enable Display Over Apps first"), Toast.LENGTH_SHORT).show();
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
            return;
        }
        sp.edit().putBoolean(FloatingVoiceService.KEY_BUBBLE_ENABLED, true).apply();
        startService(new Intent(this, FloatingVoiceService.class));
        refreshUiState();
    }

    private void pairWithServer() {
        final String code = codeInput.getText().toString().trim();
        if (code.length() < 6) {
            Toast.makeText(this, t("أدخل الكود المكون من 6 أرقام أولاً", "Enter the 6-digit code first"), Toast.LENGTH_SHORT).show();
            return;
        }
        statusLabel.setText(t("جاري الاتصال...", "Connecting..."));
        statusLabel.setTextColor(Color.parseColor("#6B7280"));
        new Thread(() -> {
            try {
                URL url = new URL(SERVER_URL + "/pair_codes/" + code + ".json");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("GET");
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(10000);

                if (conn.getResponseCode() == 200) {
                    Scanner sc = new Scanner(conn.getInputStream(), "UTF-8").useDelimiter("\\A");
                    String raw = sc.hasNext() ? sc.next().trim() : "null";
                    if ("null".equals(raw) || raw.isEmpty()) {
                        runOnUiThread(() -> {
                            statusLabel.setText(t("الكود غير صحيح أو منتهي — اطلب /phone مجدداً", "Invalid or expired code — run /phone again"));
                            statusLabel.setTextColor(Color.parseColor("#F87171"));
                        });
                        return;
                    }
                    JSONObject resp = new JSONObject(raw);
                    long exp = resp.optLong("expires_at", 0L);
                    String token = resp.optString("device_token", "");
                    if (token.isEmpty() || (exp > 0L && (System.currentTimeMillis() / 1000L) > exp)) {
                        runOnUiThread(() -> {
                            statusLabel.setText(t("الكود منتهي الصلاحية — اطلب /phone مجدداً", "Code expired — run /phone again"));
                            statusLabel.setTextColor(Color.parseColor("#F87171"));
                        });
                        return;
                    }

                    // Register device info directly in Firebase Relay
                    JSONObject info = new JSONObject();
                    info.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
                    info.put("last_seen", System.currentTimeMillis() / 1000L);
                    info.put("ver", 84);
                    info.put("paired", true);
                    URL infoUrl = new URL(SERVER_URL + "/devices/" + token + "/info.json");
                    HttpURLConnection ic = (HttpURLConnection) infoUrl.openConnection();
                    ic.setRequestMethod("PUT");
                    ic.setRequestProperty("Content-Type", "application/json");
                    ic.setDoOutput(true);
                    try (OutputStream os = ic.getOutputStream()) {
                        os.write(info.toString().getBytes(StandardCharsets.UTF_8));
                    }
                    ic.getResponseCode();

                    // Consume one-time pairing code
                    try {
                        HttpURLConnection dc = (HttpURLConnection) url.openConnection();
                        dc.setRequestMethod("DELETE");
                        dc.getResponseCode();
                    } catch (Exception ignored) {}

                    getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString("device_token", token).apply();
                    runOnUiThread(() -> {
                        codeInput.setText("");
                        forceShowPairBox = false;
                        Toast.makeText(this, t("تم ربط الهاتف بنجاح ✅", "Phone paired successfully ✅"), Toast.LENGTH_SHORT).show();
                        refreshUiState();
                    });
                } else {
                    runOnUiThread(() -> {
                        statusLabel.setText(t("الكود غير صحيح أو منتهي — اطلب /phone مجدداً", "Invalid or expired code — run /phone again"));
                        statusLabel.setTextColor(Color.parseColor("#F87171"));
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    statusLabel.setText(t("تعذر الاتصال بالسيرفر", "Could not reach server"));
                    statusLabel.setTextColor(Color.parseColor("#F87171"));
                });
            }
        }).start();
    }

    private LinearLayout makeCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(borderedBox("#F9F9FB", "#E5E7EB", 14));
        int p = dp(16);
        card.setPadding(p, p, p, p);
        return card;
    }

    private Button makePrimaryBtn(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.parseColor("#FFFFFF"));
        b.setTextSize(14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor("#18181B"));
        gd.setCornerRadius(dp(10));
        b.setBackground(gd);
        b.setPadding(dp(12), dp(13), dp(12), dp(13));
        return b;
    }

    private Button makeSecondaryAccentBtn(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.parseColor("#111827"));
        b.setTextSize(14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(borderedBox("#F3F4F6", "#D1D5DB", 10));
        b.setPadding(dp(12), dp(12), dp(12), dp(12));
        return b;
    }

    private Button makeOutlineBtn(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(13.5f);
        b.setBackground(borderedBox("#FFFFFF", "#E5E7EB", 10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(6), 0, dp(4));
        b.setLayoutParams(lp);
        b.setPadding(dp(14), dp(12), dp(14), dp(12));
        return b;
    }

    private GradientDrawable borderedBox(String fillHex, String strokeHex, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(fillHex));
        gd.setCornerRadius(dp(radiusDp));
        gd.setStroke(dp(1), Color.parseColor(strokeHex));
        return gd;
    }

    private TextView makeSocialPill(String label, String textHex, String url) {
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(12);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setTextColor(Color.parseColor("#374151"));
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(borderedBox("#F3F4F6", "#E5E7EB", 18));
        tv.setPadding(dp(11), dp(7), dp(11), dp(7));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        lp.setMargins(dp(4), 0, dp(4), 0);
        tv.setLayoutParams(lp);
        tv.setOnClickListener(v -> openUrl(url));
        return tv;
    }

    private void openAppPermissionsSettings() {
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Exception ignored) {
        }
    }

    private void disconnectAndWipeAll() {
        final String oldToken = getSharedPreferences(PREFS, MODE_PRIVATE).getString("device_token", "");
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .remove("device_token")
                .putBoolean(AntiTheftHelper.KEY_ARMED, false)
                .putBoolean(FloatingVoiceService.KEY_BUBBLE_ENABLED, false)
                .putLong("focus_lock_until", 0L)
                .putLong("focus_lock_elapsed_until", 0L)
                .apply();
        ActivityLogHelper.clear(this);
        stopService(new Intent(this, FloatingVoiceService.class));
        stopService(new Intent(this, BridgeService.class));

        // 1. Remove Device Admin immediately
        try {
            DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
            ComponentName comp = new ComponentName(this, A3melyDeviceAdminReceiver.class);
            if (dpm != null && dpm.isAdminActive(comp)) {
                dpm.removeActiveAdmin(comp);
            }
        } catch (Exception ignored) {
        }

        // 2. Schedule runtime permissions revocation (takes effect immediately when process exits)
        if (Build.VERSION.SDK_INT >= 33) {
            try {
                revokeSelfPermissionsOnKill(java.util.Arrays.asList(
                        "android.permission.CAMERA",
                        "android.permission.RECORD_AUDIO",
                        "android.permission.ACCESS_FINE_LOCATION",
                        "android.permission.ACCESS_COARSE_LOCATION",
                        "android.permission.POST_NOTIFICATIONS"
                ));
            } catch (Exception ignored) {
            }
        }

        Toast.makeText(this, t("جاري فصل الموبايل وإلغاء الصلاحيات...", "Disconnecting & revoking permissions..."), Toast.LENGTH_SHORT).show();

        // 3. Notify Telegram via Firebase, clear web sessions, then exit process so revoked permissions apply immediately
        new Thread(() -> {
            BackgroundWebReader.clearAllSessions(this);
            if (!oldToken.isEmpty()) {
                try {
                    long ts = System.currentTimeMillis();
                    URL inboxUrl = new URL(SERVER_URL + "/devices/" + oldToken + "/inbox/disc_" + ts + ".json");
                    HttpURLConnection ic = (HttpURLConnection) inboxUrl.openConnection();
                    ic.setRequestMethod("PUT");
                    ic.setRequestProperty("Content-Type", "application/json");
                    ic.setDoOutput(true);
                    ic.setConnectTimeout(4000);
                    ic.setReadTimeout(4000);
                    JSONObject body = new JSONObject();
                    body.put("type", "device_disconnected");
                    body.put("ts", ts / 1000L);
                    try (OutputStream os = ic.getOutputStream()) {
                        os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                    }
                    ic.getResponseCode();
                } catch (Exception ignored) {
                }
                try {
                    URL infoUrl = new URL(SERVER_URL + "/devices/" + oldToken + "/info.json");
                    HttpURLConnection dc = (HttpURLConnection) infoUrl.openConnection();
                    dc.setRequestMethod("DELETE");
                    dc.setConnectTimeout(3000);
                    dc.getResponseCode();
                } catch (Exception ignored) {
                }
            }
            runOnUiThread(() -> {
                finishAndRemoveTask();
                android.os.Process.killProcess(android.os.Process.myPid());
            });
        }, "A3melyDisconnect").start();
    }

    private void openUrl(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception ignored) {
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
