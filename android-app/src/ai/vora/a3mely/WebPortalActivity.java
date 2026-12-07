package ai.vora.a3mely;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebSettings;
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
 * On-Device Chrome WebView Portal for A3MELY | اعملي.
 * Runs 100% on the user's phone using their real IP and locally-persisted Cookies
 * (passwords NEVER leave the phone or touch any server!).
 */
public class WebPortalActivity extends Activity {
    public static final String EXTRA_URL = "portal_url";
    public static final String EXTRA_MODE = "portal_mode"; // "login" or "read"

    private static volatile CountDownLatch activeLatch;
    private static final AtomicReference<String> extractedText = new AtomicReference<>("");

    private WebView webView;
    private boolean autoReadMode = false;
    private boolean extractedOnce = false;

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

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#222B3A"));

        // Clean A3MELY top bar
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(Color.parseColor("#222B3A"));
        bar.setPadding(dp(14), dp(10), dp(14), dp(10));

        TextView title = new TextView(this);
        title.setText(autoReadMode ? "A3MELY — جاري قراءة الصفحة..." : "A3MELY — متصفح الدخول الآمن");
        title.setTextColor(Color.parseColor("#F1F5F9"));
        title.setTextSize(14);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(0, -2, 1f);
        bar.addView(title, tLp);

        Button doneBtn = new Button(this);
        doneBtn.setText(autoReadMode ? "إغلاق" : "تم التسجيل ✓");
        doneBtn.setAllCaps(false);
        doneBtn.setTextSize(13);
        doneBtn.setTextColor(Color.WHITE);
        doneBtn.setBackgroundColor(Color.parseColor("#0A84FF"));
        doneBtn.setPadding(dp(12), dp(6), dp(12), dp(6));
        doneBtn.setOnClickListener(new DoneClickListener(this));
        bar.addView(doneBtn);
        root.addView(bar);

        webView = new WebView(this);
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setUseWideViewPort(true);
        ws.setLoadWithOverviewMode(true);

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(webView, true);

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
            // Wait 2.2s for JS/SPA content to finish rendering, then extract visible text
            new Handler(Looper.getMainLooper()).postDelayed(new ExtractRunnable(this), 2200L);
        }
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
        if (!autoReadMode) {
            String curUrl = webView != null && webView.getUrl() != null ? webView.getUrl() : "";
            notifyBotLoginSuccess(curUrl);
            Toast.makeText(this, "تم حفظ جلسة الدخول وإبلاغ البوت بنجاح ✅", Toast.LENGTH_SHORT).show();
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
        CookieManager.getInstance().flush();
        CountDownLatch latch = activeLatch;
        if (latch != null) latch.countDown();
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private static class PortalWebClient extends WebViewClient {
        private final WebPortalActivity act;

        PortalWebClient(WebPortalActivity act) {
            this.act = act;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            act.onPageLoaded();
        }
    }

    private static class ExtractRunnable implements Runnable {
        private final WebPortalActivity act;

        ExtractRunnable(WebPortalActivity act) {
            this.act = act;
        }

        @Override
        public void run() {
            act.runTextExtraction();
        }
    }

    private static class DoneClickListener implements android.view.View.OnClickListener {
        private final WebPortalActivity act;

        DoneClickListener(WebPortalActivity act) {
            this.act = act;
        }

        @Override
        public void onClick(android.view.View v) {
            act.onDoneClicked();
        }
    }
}
