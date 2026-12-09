package ai.vora.a3mely;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.webkit.CookieManager;
import android.webkit.JsResult;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * On-Device Chrome WebView Portal for A3MELY | اعملي (v48.0).
 * Runs 100% on the user's phone using their real IP and locally-persisted Cookies
 * (passwords NEVER leave the phone or touch any server!).
 * Modes:
 * - "login": User signs in once privately, cookies persist for background operations.
 * - "read": Reads page text if needed.
 * - "autofill": Opens the page and AUTOMATICALLY pre-fills all form/proposal fields via JS so the user
 *   can pass any CAPTCHA/Cloudflare check and submit with a single tap!
 */
public class WebPortalActivity extends Activity {
    public static final String EXTRA_URL = "portal_url";
    public static final String EXTRA_MODE = "portal_mode"; // "login", "read", or "autofill"
    public static final String EXTRA_FIELDS_JSON = "portal_fields_json";
    public static final String EXTRA_CLICK_TEXT = "portal_click_text";

    private static volatile CountDownLatch activeLatch;
    private static final AtomicReference<String> extractedText = new AtomicReference<>("");

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private WebView webView;
    private TextView titleView;
    private boolean autoReadMode = false;
    private boolean autoFillMode = false;
    private String pendingFieldsJson = "[]";
    private String pendingClickText = "";
    private boolean extractedOnce = false;
    private boolean autofillApplied = false;

    public static void prepareReadSession() {
        extractedText.set("");
        activeLatch = new CountDownLatch(1);
    }

    public static String awaitReadResult(long timeoutSec) {
        CountDownLatch latch = activeLatch;
        if (latch == null) return "";
        try {
            latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        return extractedText.get();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#222B3A"));

        String url = getIntent().getStringExtra(EXTRA_URL);
        String mode = getIntent().getStringExtra(EXTRA_MODE);
        autoReadMode = "read".equals(mode);
        autoFillMode = "autofill".equals(mode);
        String fJson = getIntent().getStringExtra(EXTRA_FIELDS_JSON);
        String cTxt = getIntent().getStringExtra(EXTRA_CLICK_TEXT);
        pendingFieldsJson = (fJson != null && !fJson.trim().isEmpty()) ? fJson : "[]";
        pendingClickText = cTxt != null ? cTxt : "";

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#222B3A"));

        // Clean A3MELY top bar
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(Color.parseColor("#222B3A"));
        bar.setPadding(dp(14), dp(10), dp(14), dp(10));

        titleView = new TextView(this);
        if (autoReadMode) {
            titleView.setText("A3MELY — جاري قراءة الصفحة...");
        } else if (autoFillMode) {
            titleView.setText("A3MELY — جاري تعبئة بياناتك تلقائياً...");
        } else {
            titleView.setText("A3MELY — متصفح الدخول الآمن");
        }
        titleView.setTextColor(Color.parseColor("#F1F5F9"));
        titleView.setTextSize(14);
        titleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(0, -2, 1f);
        bar.addView(titleView, tLp);

        Button doneBtn = new Button(this);
        doneBtn.setText(autoReadMode ? "إغلاق" : (autoFillMode ? "تم الإرسال ✓" : "تم التسجيل ✓"));
        doneBtn.setAllCaps(false);
        doneBtn.setTextSize(13);
        doneBtn.setTextColor(Color.WHITE);
        doneBtn.setBackgroundColor(Color.parseColor("#0A84FF"));
        doneBtn.setPadding(dp(12), dp(6), dp(12), dp(6));
        doneBtn.setOnClickListener(new DoneClickListener(this));
        bar.addView(doneBtn);
        root.addView(bar);

        webView = new WebView(this);
        BackgroundWebReader.configureStealthSettings(webView);
        webView.setWebChromeClient(new PortalChromeClient());
        webView.setWebViewClient(new PortalWebClient(this));

        LinearLayout.LayoutParams wLp = new LinearLayout.LayoutParams(-1, 0, 1f);
        root.addView(webView, wLp);
        setContentView(root);

        if (url != null && !url.isEmpty()) {
            webView.loadUrl(url);
        } else {
            finishWithResult("");
        }
    }

    void onPageLoaded() {
        CookieManager.getInstance().flush();
        if (autoReadMode && !extractedOnce) {
            extractedOnce = true;
            mainHandler.postDelayed(new ExtractRunnable(this), 2200L);
        } else if (autoFillMode && !autofillApplied) {
            // Delay 1.4s for page JS hydration, then inject all fields automatically (without auto-clicking so user solves any CAPTCHA or confirms)
            mainHandler.postDelayed(new AutoFillRunnable(this), 1400L);
        }
    }

    void runAutoFillInjection() {
        if (webView == null || autofillApplied) return;
        String js = BackgroundWebReader.buildFillAndClickJs(pendingFieldsJson, pendingClickText, false);
        webView.evaluateJavascript(js, raw -> {
            String log = "";
            if (raw != null && !"null".equals(raw)) {
                try {
                    log = new JSONArray("[" + raw + "]").getString(0);
                } catch (Exception ignored) {
                }
            }
            if (log.contains("SET_OK:")) {
                autofillApplied = true;
                if (titleView != null) {
                    titleView.setText("A3MELY — تم تعبئة العرض جاهز للإرسال ✓");
                }
                Toast.makeText(this, "تم تعبئة بيانات عرضك تلقائياً — اضغط زر الإرسال في الصفحة ✅", Toast.LENGTH_LONG).show();
            } else {
                // Retry once more in 2.5s in case Cloudflare or SPA was still loading
                mainHandler.postDelayed(() -> {
                    if (webView != null && !autofillApplied) {
                        autofillApplied = true;
                        webView.evaluateJavascript(js, r2 -> {
                            if (titleView != null) {
                                titleView.setText("A3MELY — الصفحة جاهزة للإرسال ✓");
                            }
                        });
                    }
                }, 2500L);
            }
        });
    }

    void runTextExtraction() {
        if (webView == null) {
            finishWithResult("");
            return;
        }
        String js = "(function(){ var t = document.body ? document.body.innerText : ''; return t.substring(0, 4500); })();";
        webView.evaluateJavascript(js, val -> onJsExtracted(val));
    }

    void onJsExtracted(String rawJson) {
        String clean = "";
        if (rawJson != null && !"null".equals(rawJson)) {
            try {
                clean = new JSONArray("[" + rawJson + "]").getString(0);
            } catch (Exception e) {
                clean = rawJson;
            }
        }
        String finalOut = "URL: " + (webView != null ? webView.getUrl() : "") + "\n\n" + clean.trim();
        finishWithResult(finalOut);
    }

    void onDoneClicked() {
        CookieManager.getInstance().flush();
        if (!autoReadMode && !autoFillMode) {
            String curUrl = webView != null && webView.getUrl() != null ? webView.getUrl() : "";
            notifyBotLoginSuccess(curUrl);
            Toast.makeText(this, "تم حفظ جلسة الدخول وإبلاغ البوت بنجاح ✅", Toast.LENGTH_SHORT).show();
        } else if (autoFillMode) {
            Toast.makeText(this, "تم الحفظ والإغلاق ✅", Toast.LENGTH_SHORT).show();
        }
        finishWithResult("");
    }

    private void notifyBotLoginSuccess(String currentUrl) {
        String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
        if (token == null || token.isEmpty()) return;
        new Thread(new NotifyLoginRunnable(token, currentUrl)).start();
    }

    private static class NotifyLoginRunnable implements Runnable {
        private final String token;
        private final String currentUrl;

        NotifyLoginRunnable(String token, String currentUrl) {
            this.token = token;
            this.currentUrl = currentUrl;
        }

        @Override
        public void run() {
            try {
                long ts = System.currentTimeMillis();
                java.net.URL u = new java.net.URL(
                        MainActivity.SERVER_URL + "/devices/" + token + "/inbox/login_" + ts + ".json");
                java.net.HttpURLConnection conn = (java.net.HttpURLConnection) u.openConnection();
                conn.setRequestMethod("PUT");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(8000);
                org.json.JSONObject body = new org.json.JSONObject();
                body.put("type", "web_login_done");
                body.put("url", currentUrl);
                body.put("ts", ts / 1000L);
                try (java.io.OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
                }
                conn.getResponseCode();
            } catch (Exception ignored) {
            }
        }
    }

    private void finishWithResult(String text) {
        extractedText.set(text != null ? text : "");
        CountDownLatch latch = activeLatch;
        if (latch != null) latch.countDown();
        finish();
    }

    @Override
    protected void onDestroy() {
        mainHandler.removeCallbacksAndMessages(null);
        CookieManager.getInstance().flush();
        CountDownLatch latch = activeLatch;
        if (latch != null) latch.countDown();
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private static class PortalChromeClient extends WebChromeClient {
        @Override
        public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
            result.confirm();
            return true;
        }
    }

    private static class PortalWebClient extends WebViewClient {
        private final WebPortalActivity act;

        PortalWebClient(WebPortalActivity act) {
            this.act = act;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return false;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            act.onPageLoaded();
        }
    }

    private static class ExtractRunnable implements Runnable {
        private final WebPortalActivity act;
        ExtractRunnable(WebPortalActivity act) { this.act = act; }
        @Override public void run() { act.runTextExtraction(); }
    }

    private static class AutoFillRunnable implements Runnable {
        private final WebPortalActivity act;
        AutoFillRunnable(WebPortalActivity act) { this.act = act; }
        @Override public void run() { act.runAutoFillInjection(); }
    }

    private static class DoneClickListener implements android.view.View.OnClickListener {
        private final WebPortalActivity act;
        DoneClickListener(WebPortalActivity act) { this.act = act; }
        @Override public void onClick(android.view.View v) { act.onDoneClicked(); }
    }
}
