package ai.vora.a3mely;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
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

    public static void clearAllSessions(Context ctx) {
        CountDownLatch done = new CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                CookieManager cm = CookieManager.getInstance();
                cm.removeAllCookies(null);
                cm.flush();
                WebStorage.getInstance().deleteAllData();
            } catch (Exception ignored) {
            } finally {
                done.countDown();
            }
        });
        try {
            done.await(3, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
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
                + "var txt = document.body ? document.body.innerText.trim().substring(0, 4200) : '';"
                + "var fields = [];"
                + "var els = document.querySelectorAll('textarea, input, select');"
                + "for (var j = 0; j < els.length && fields.length < 30; j++) {"
                + "  var el = els[j];"
                + "  var tp = (el.type || '').toLowerCase();"
                + "  var nm = (el.name || el.id || el.placeholder || '').toLowerCase();"
                + "  if (tp === 'password' || tp === 'hidden' || tp === 'submit' || tp === 'button' || tp === 'file' || nm.indexOf('token') >= 0 || nm.indexOf('csrf') >= 0) continue;"
                + "  var v = '';"
                + "  if (el.tagName === 'SELECT') { v = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : ''; }"
                + "  else if (tp === 'checkbox' || tp === 'radio') { if (!el.checked) continue; v = el.value || 'checked'; }"
                + "  else { v = (el.value || '').trim(); }"
                + "  if (!v) continue;"
                + "  var lbl = el.placeholder || el.getAttribute('aria-label') || el.name || el.id || el.tagName;"
                + "  if (el.id) { var lb = document.querySelector('label[for=\"' + el.id + '\"]'); if (lb && lb.textContent) lbl = lb.textContent.trim(); }"
                + "  fields.push(lbl.replace(/\\s+/g,' ').substring(0,45) + ': ' + v.replace(/\\s+/g,' ').substring(0,400));"
                + "}"
                + "var prio = []; var rest = []; var seen = {};"
                + "var as = document.querySelectorAll('a[href]');"
                + "for (var i = 0; i < as.length; i++) {"
                + "  var h = as[i].href || '';"
                + "  if (h.indexOf('http') !== 0 || seen[h]) continue;"
                + "  var t = (as[i].innerText || as[i].textContent || as[i].getAttribute('aria-label') || as[i].getAttribute('title') || '').trim().replace(/\\s+/g,' ');"
                + "  if (t.length < 2) t = h.replace(/^https?:\\/\\/[^\\/]+/, '');"
                + "  seen[h] = 1;"
                + "  var entry = t.substring(0,45) + ' -> ' + h;"
                + "  var hl = h.toLowerCase();"
                + "  if (hl.indexOf('/user') >= 0 || hl.indexOf('/profile') >= 0 || hl.indexOf('/account') >= 0 || hl.indexOf('/settings') >= 0 || hl.indexOf('/message') >= 0 || hl.indexOf('/order') >= 0 || hl.indexOf('/dashboard') >= 0 || hl.indexOf('logout') >= 0) {"
                + "    if (prio.length < 20) prio.push(entry);"
                + "  } else if (rest.length < 25) { rest.push(entry); }"
                + "}"
                + "var allLinks = prio.concat(rest);"
                + "var out = 'URL: ' + location.href + '\\n\\nTEXT:\\n' + txt;"
                + "if (fields.length > 0) out += '\\n\\nFORM_FIELDS:\\n' + fields.join('\\n');"
                + "out += '\\n\\nLINKS:\\n' + allLinks.join('\\n');"
                + "return out;"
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
