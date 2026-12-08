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
import org.json.JSONObject;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Silent, 100% Invisible Background WebView Reader & Form Interactor.
 * Loads URLs completely in the background using the phone's real IP & locally saved Cookies
 * WITHOUT opening any visible screen or interrupting the user.
 * Supports:
 * - readSilently: extracts TEXT, FORM_FIELDS (with selectors), BUTTONS, and LINKS (including dropdowns)
 * - interactSilently: fills form fields (React/Vue/standard compatible) and clicks Save/Submit, then verifies result
 * - clearAllSessions: logs out by wiping WebView cookies & storage
 */
public class BackgroundWebReader {
    private final Context ctx;
    private final String url;
    private final String fieldsJson;
    private final String clickText;
    private final boolean interactMode;
    private final CountDownLatch latch = new CountDownLatch(1);
    private final AtomicReference<String> resultRef = new AtomicReference<>("");
    private WebView webView;
    private boolean stepStarted = false;
    private boolean interactApplied = false;

    private BackgroundWebReader(Context ctx, String url, String fieldsJson, String clickText, boolean interactMode) {
        this.ctx = ctx.getApplicationContext();
        this.url = url;
        this.fieldsJson = fieldsJson == null ? "" : fieldsJson;
        this.clickText = clickText == null ? "" : clickText;
        this.interactMode = interactMode;
    }

    public static String readSilently(Context ctx, String url, long timeoutSec) {
        BackgroundWebReader reader = new BackgroundWebReader(ctx, url, "", "", false);
        new Handler(Looper.getMainLooper()).post(new StartRunnable(reader));
        try {
            reader.latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        new Handler(Looper.getMainLooper()).post(new DestroyRunnable(reader));
        return reader.resultRef.get();
    }

    public static String interactSilently(Context ctx, String url, String fieldsJson, String clickText, long timeoutSec) {
        BackgroundWebReader reader = new BackgroundWebReader(ctx, url, fieldsJson, clickText, true);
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
        if (!stepStarted) {
            stepStarted = true;
            if (interactMode) {
                new Handler(Looper.getMainLooper()).postDelayed(new InteractRunnable(this), 2400L);
            } else {
                new Handler(Looper.getMainLooper()).postDelayed(new ExtractRunnable(this), 2400L);
            }
        }
    }

    void applyInteraction() {
        if (webView == null) {
            latch.countDown();
            return;
        }
        interactApplied = true;
        String validatedFieldsJson = "[]";
        String trimmedFields = fieldsJson.trim();
        if (!trimmedFields.isEmpty()) {
            try {
                JSONArray parsedArr = new JSONArray(trimmedFields);
                validatedFieldsJson = parsedArr.toString();
            } catch (Exception e) {
                resultRef.set("ACTION_LOG: ERR_INVALID_FIELDS_JSON");
                latch.countDown();
                return;
            }
        }
        String quotedFields = JSONObject.quote(validatedFieldsJson);
        String safeClick = JSONObject.quote(clickText.trim());

        String js =
                "(function(){"
                + "var edits = [];"
                + "try { edits = JSON.parse(" + quotedFields + "); } catch(e) { return 'ERR_JSON: ' + e; }"
                + "if (!Array.isArray(edits)) return 'ERR_JSON: not_array';"
                + "var clickTarget = " + safeClick + ";"
                + "var log = []; var lastForm = null;"
                + "function setNative(el, val) {"
                + "  var proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;"
                + "  var desc = Object.getOwnPropertyDescriptor(proto, 'value');"
                + "  if (desc && desc.set) desc.set.call(el, val); else el.value = val;"
                + "  el.dispatchEvent(new Event('input', {bubbles:true}));"
                + "  el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "}"
                + "for (var i = 0; i < edits.length; i++) {"
                + "  var item = edits[i] || {};"
                + "  var q = (item.target || item.selector || item.name || '').trim();"
                + "  var val = item.value !== undefined ? String(item.value) : '';"
                + "  var el = null;"
                + "  if (q) {"
                + "    try { el = document.querySelector(q); } catch(e) {}"
                + "    if (!el) el = document.querySelector('[name=\"' + q + '\"]');"
                + "    if (!el) el = document.getElementById(q);"
                + "    if (!el) {"
                + "      var all = document.querySelectorAll('textarea, input, select');"
                + "      var ql = q.toLowerCase();"
                + "      for (var k = 0; k < all.length; k++) {"
                + "        var a = all[k];"
                + "        var meta = ((a.name||'')+' '+(a.id||'')+' '+(a.placeholder||'')+' '+(a.getAttribute('aria-label')||'')).toLowerCase();"
                + "        if (a.id) { var lb = document.querySelector('label[for=\"'+a.id+'\"]'); if (lb) meta += ' ' + (lb.textContent||'').toLowerCase(); }"
                + "        if (meta.indexOf(ql) >= 0) { el = a; break; }"
                + "      }"
                + "    }"
                + "  }"
                + "  if (el) {"
                + "    if (el.tagName === 'SELECT') {"
                + "      for (var o = 0; o < el.options.length; o++) {"
                + "        if (el.options[o].value === val || el.options[o].text.indexOf(val) >= 0) { el.selectedIndex = o; break; }"
                + "      }"
                + "      el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "    } else { setNative(el, val); }"
                + "    if (el.form) lastForm = el.form;"
                + "    log.push('SET_OK: ' + (el.name || el.id || q));"
                + "  } else { log.push('NOT_FOUND: ' + q); }"
                + "}"
                + "var clicked = false;"
                + "if (clickTarget) {"
                + "  var ctl = clickTarget.toLowerCase();"
                + "  var btns = document.querySelectorAll('button, input[type=submit], input[type=button], a.btn, a[role=button]');"
                + "  for (var b = 0; b < btns.length; b++) {"
                + "    var bt = (btns[b].innerText || btns[b].value || btns[b].textContent || '').trim();"
                + "    if (bt && bt.toLowerCase().indexOf(ctl) >= 0) { btns[b].click(); clicked = true; log.push('CLICKED: ' + bt.substring(0,40)); break; }"
                + "  }"
                + "}"
                + "if (!clicked && lastForm) {"
                + "  var sub = lastForm.querySelector('button[type=submit], input[type=submit], button:not([type])');"
                + "  if (sub) { sub.click(); clicked = true; log.push('FORM_BTN_CLICKED'); }"
                + "  else { lastForm.submit(); clicked = true; log.push('FORM_SUBMITTED'); }"
                + "}"
                + "return log.join(' | ');"
                + "})();";
        webView.evaluateJavascript(js, val -> onInteractStepDone(val));
    }

    void onInteractStepDone(String rawJson) {
        String log = decodeJsString(rawJson);
        resultRef.set("ACTION_LOG: " + log);
        CookieManager.getInstance().flush();
        // Wait 3.2s for save/submit network request or redirect to finish, then read final page state!
        new Handler(Looper.getMainLooper()).postDelayed(new ExtractRunnable(this), 3200L);
    }

    void extractContent() {
        if (webView == null) {
            latch.countDown();
            return;
        }
        String js =
                "(function(){"
                + "var txt = document.body ? document.body.innerText.trim().substring(0, 3800) : '';"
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
                + "  var sel = el.name ? (el.tagName.toLowerCase() + '[name=\"' + el.name + '\"]') : (el.id ? ('#' + el.id) : el.tagName.toLowerCase());"
                + "  var lbl = el.placeholder || el.getAttribute('aria-label') || el.name || el.id || el.tagName;"
                + "  if (el.id) { var lb = document.querySelector('label[for=\"' + el.id + '\"]'); if (lb && lb.textContent) lbl = lb.textContent.trim(); }"
                + "  fields.push('[' + sel + '] ' + lbl.replace(/\\s+/g,' ').substring(0,40) + ': ' + v.replace(/\\s+/g,' ').substring(0,400));"
                + "}"
                + "var btns = [];"
                + "var bs = document.querySelectorAll('button, input[type=submit]');"
                + "for (var b = 0; b < bs.length && btns.length < 12; b++) {"
                + "  var bt = (bs[b].innerText || bs[b].value || bs[b].textContent || '').trim().replace(/\\s+/g,' ');"
                + "  if (bt.length >= 2) btns.push(bt.substring(0,40));"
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
                + "if (btns.length > 0) out += '\\n\\nBUTTONS:\\n' + btns.join(' | ');"
                + "out += '\\n\\nLINKS:\\n' + allLinks.join('\\n');"
                + "return out;"
                + "})();";
        webView.evaluateJavascript(js, val -> onJsResult(val));
    }

    private String decodeJsString(String rawJson) {
        if (rawJson == null || "null".equals(rawJson)) return "";
        try {
            return new JSONArray("[" + rawJson + "]").getString(0);
        } catch (Exception e) {
            return rawJson;
        }
    }

    void onJsResult(String rawJson) {
        String clean = decodeJsString(rawJson).trim();
        String prefix = interactApplied ? (resultRef.get() + "\n\n") : "";
        resultRef.set((prefix + clean).trim());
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

    private static class InteractRunnable implements Runnable {
        private final BackgroundWebReader r;
        InteractRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.applyInteraction(); }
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