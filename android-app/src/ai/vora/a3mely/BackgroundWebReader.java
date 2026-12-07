package ai.vora.a3mely;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Silent, 100% Invisible Background WebView Reader.
 * Loads URLs completely in the background using the phone's real IP & locally saved Cookies
 * WITHOUT opening any visible screen or interrupting the user, and returns both visible text
 * AND real clickable links (so the AI never guesses 404 URLs!).
 */
public class BackgroundWebReader {
    private final Context ctx;
    private final String url;
    private final CountDownLatch latch = new CountDownLatch(1);
    private final AtomicReference<String> resultRef = new AtomicReference<>("");
    private WebView webView;
    private boolean extracted = false;

    private BackgroundWebReader(Context ctx, String url) {
        this.ctx = ctx.getApplicationContext();
        this.url = url;
    }

    public static String readSilently(Context ctx, String url, long timeoutSec) {
        BackgroundWebReader reader = new BackgroundWebReader(ctx, url);
        new Handler(Looper.getMainLooper()).post(new StartRunnable(reader));
        try {
            reader.latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        new Handler(Looper.getMainLooper()).post(new DestroyRunnable(reader));
        return reader.resultRef.get();
    }

    void startOnMainThread() {
        try {
            webView = new WebView(ctx);
            WebSettings ws = webView.getSettings();
            ws.setJavaScriptEnabled(true);
            ws.setDomStorageEnabled(true);
            ws.setDatabaseEnabled(true);

            CookieManager cm = CookieManager.getInstance();
            cm.setAcceptCookie(true);
            cm.setAcceptThirdPartyCookies(webView, true);

            webView.setWebViewClient(new SilentClient(this));
            webView.loadUrl(url);
        } catch (Exception e) {
            resultRef.set("");
            latch.countDown();
        }
    }

    void onPageLoaded() {
        CookieManager.getInstance().flush();
        if (!extracted) {
            extracted = true;
            new Handler(Looper.getMainLooper()).postDelayed(new ExtractRunnable(this), 2400L);
        }
    }

    void extractContent() {
        if (webView == null) {
            latch.countDown();
            return;
        }
        String js =
                "(function(){"
                + "var txt = document.body ? document.body.innerText.trim().substring(0, 3200) : '';"
                + "var links = [];"
                + "var seen = {};"
                + "var as = document.querySelectorAll('a[href]');"
                + "for (var i = 0; i < as.length && links.length < 25; i++) {"
                + "  var h = as[i].href || '';"
                + "  var t = (as[i].innerText || as[i].getAttribute('aria-label') || '').trim().replace(/\\s+/g,' ');"
                + "  if (h.indexOf('http') === 0 && t.length > 1 && !seen[h]) {"
                + "    seen[h] = 1; links.push(t.substring(0,40) + ' -> ' + h);"
                + "  }"
                + "}"
                + "return 'URL: ' + location.href + '\\n\\nTEXT:\\n' + txt + '\\n\\nLINKS:\\n' + links.join('\\n');"
                + "})();";
        webView.evaluateJavascript(js, val -> onJsResult(val));
    }

    void onJsResult(String rawJson) {
        String clean = "";
        if (rawJson != null && !"null".equals(rawJson)) {
            try {
                clean = new JSONArray("[" + rawJson + "]").getString(0);
            } catch (Exception e) {
                clean = rawJson;
            }
        }
        resultRef.set(clean.trim());
        latch.countDown();
    }

    void destroyOnMainThread() {
        try {
            if (webView != null) {
                webView.stopLoading();
                webView.destroy();
                webView = null;
            }
        } catch (Exception ignored) {
        }
    }

    private static class StartRunnable implements Runnable {
        private final BackgroundWebReader r;
        StartRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.startOnMainThread(); }
    }

    private static class ExtractRunnable implements Runnable {
        private final BackgroundWebReader r;
        ExtractRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.extractContent(); }
    }

    private static class DestroyRunnable implements Runnable {
        private final BackgroundWebReader r;
        DestroyRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.destroyOnMainThread(); }
    }

    private static class SilentClient extends WebViewClient {
        private final BackgroundWebReader r;
        SilentClient(BackgroundWebReader r) { this.r = r; }
        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            r.onPageLoaded();
        }
    }
}
