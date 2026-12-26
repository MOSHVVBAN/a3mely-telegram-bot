package ai.vora.a3mely;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.JsResult;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Industrial-Grade Silent Background WebView Reader & Autonomous Form Engine (v49.0).
 * Key root-cause engineering guarantees:
 * 1. Real 1080x1920 offscreen viewport layout + clean Mobile Chrome UA (strips `; wv` WAF flag).
 * 2. Smart DOM readiness polling (handles 301/302 redirects, Cloudflare interstitials & SPA hydration).
 * 3. Lazy-load hydrator + image alt / aria-label / title extraction for dynamic portfolio/gig cards (Fiverr/Upwork).
 * 4. 100% crash-proof JSON passing via `JSON.parse(JSONObject.quote(...))` (immune to Arabic/newlines/quotes).
 * 5. Multi-framework field filler (Native HTML, React, Vue, jQuery, TinyMCE, Quill, CKEditor, contenteditable).
 * 6. Navigation-safe post-submit verification + WebChromeClient auto-confirm + CAPTCHA detection.
 */
public class BackgroundWebReader {
    private final Context ctx;
    private final String url;
    private final String fieldsJson;
    private final String clickText;
    private final boolean interactMode;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final CountDownLatch latch = new CountDownLatch(1);
    private final AtomicReference<String> resultRef = new AtomicReference<>("");
    private final AtomicReference<String> actionLogRef = new AtomicReference<>("");
    private final AtomicReference<String> lastErrorRef = new AtomicReference<>("");
    private final AtomicBoolean pollStarted = new AtomicBoolean(false);
    private final AtomicBoolean primaryActionFired = new AtomicBoolean(false);
    private final AtomicBoolean finalExtractFired = new AtomicBoolean(false);
    private final AtomicBoolean lazyHydrated = new AtomicBoolean(false);
    private final AtomicBoolean destroyed = new AtomicBoolean(false);

    private WebView webView;
    private int pollAttempts = 0;
    private int extractRetries = 0;

    private BackgroundWebReader(Context ctx, String url, String fieldsJson, String clickText, boolean interactMode) {
        this.ctx = ctx.getApplicationContext();
        this.url = url;
        this.fieldsJson = fieldsJson == null ? "" : fieldsJson;
        this.clickText = clickText == null ? "" : clickText;
        this.interactMode = interactMode;
    }

    public static String readSilently(Context ctx, String url, long timeoutSec) {
        BackgroundWebReader reader = new BackgroundWebReader(ctx, url, "", "", false);
        reader.mainHandler.post(new StartRunnable(reader));
        try {
            reader.latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        reader.mainHandler.post(new DestroyRunnable(reader));
        return reader.buildFinalFallbackResult();
    }

    public static String interactSilently(Context ctx, String url, String fieldsJson, String clickText, long timeoutSec) {
        BackgroundWebReader reader = new BackgroundWebReader(ctx, url, fieldsJson, clickText, true);
        reader.mainHandler.post(new StartRunnable(reader));
        try {
            reader.latch.await(timeoutSec, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        reader.mainHandler.post(new DestroyRunnable(reader));
        return reader.buildFinalFallbackResult();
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

    public static boolean isSafeHttpUrl(String rawUrl) {
        if (rawUrl == null) return false;
        String u = rawUrl.trim().toLowerCase(java.util.Locale.ROOT);
        return u.startsWith("https://") || u.startsWith("http://");
    }

    public static void configureStealthSettings(WebView wv) {
        WebSettings ws = wv.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setUseWideViewPort(true);
        ws.setLoadWithOverviewMode(true);
        ws.setJavaScriptCanOpenWindowsAutomatically(true);
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(false);
        ws.setAllowFileAccessFromFileURLs(false);
        ws.setAllowUniversalAccessFromFileURLs(false);
        ws.setGeolocationEnabled(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        try {
            String ua = ws.getUserAgentString();
            if (ua != null && !ua.isEmpty()) {
                String cleanUa = ua.replace("; wv", "").replace("Version/4.0 ", "");
                ws.setUserAgentString(cleanUa);
            }
        } catch (Exception ignored) {
        }
        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(wv, true);
    }

    /**
     * Shared blocking CAPTCHA / Cloudflare challenge detector used by BackgroundWebReader & WebPortalActivity HITL mode.
     */
    public static final String CAPTCHA_CHECK_JS =
            "(function(){"
            + "var t = (document.body ? (document.body.innerText || '') : '').trim();"
            + "var low = t.toLowerCase();"
            + "var cfText = (low.indexOf('just a moment') >= 0 || low.indexOf('checking your browser') >= 0 || low.indexOf('verify you are human') >= 0 || low.indexOf('press & hold') >= 0 || low.indexOf('press and hold') >= 0 || low.indexOf('attention required') >= 0 || low.indexOf('تحقق أنك إنسان') >= 0);"
            + "var cfDom = !!(document.querySelector('#challenge-running, .cf-turnstile, iframe[src*=\"challenges.cloudflare.com\"], iframe[src*=\"hcaptcha\"], iframe[src*=\"recaptcha/api2/bframe\"], .px-captcha, #px-captcha'));"
            + "var hasPwd = !!(document.querySelector('input[type=\"password\"]'));"
            + "var blocking = cfText || (cfDom && !hasPwd && t.length < 700);"
            + "return JSON.stringify({blocking: blocking, url: location.href || '', len: t.length, snippet: t.substring(0, 300)});"
            + "})();";

    /**
     * Shared crash-proof JS form filler used by BOTH silent BackgroundWebReader AND visible WebPortalActivity autofill!
     */
    public static String buildFillAndClickJs(String fieldsJson, String clickText, boolean autoClick) {
        String safeFields = (fieldsJson == null || fieldsJson.trim().isEmpty()) ? "[]" : fieldsJson.trim();
        String quotedFields = JSONObject.quote(safeFields);
        String quotedClick = JSONObject.quote(clickText == null ? "" : clickText.trim());

        return "(function(){"
                + "var edits = [];"
                + "try { edits = JSON.parse(" + quotedFields + "); } catch(e) { return 'ERR_JSON: ' + e; }"
                + "if (!Array.isArray(edits)) edits = [];"
                + "var clickTarget = " + quotedClick + ";"
                + "var autoClick = " + (autoClick ? "true" : "false") + ";"
                + "var log = []; var lastForm = null;"
                + "var hasCaptcha = !!(document.querySelector('.g-recaptcha, iframe[src*=\"recaptcha\"], .cf-turnstile, iframe[src*=\"challenges.cloudflare.com\"], .h-captcha, iframe[src*=\"hcaptcha\"]'));"
                + "if (hasCaptcha) log.push('CAPTCHA_DETECTED');"
                + "function isVis(e){ if(!e) return false; try { var r = e.getBoundingClientRect(); var s = window.getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' && (r.width > 0 || r.height > 0 || e.offsetParent !== null); } catch(err){ return true; } }"
                + "function setNative(el, val) {"
                + "  try { el.scrollIntoView({block:'center'}); } catch(e) {}"
                + "  try { el.focus(); } catch(e) {}"
                + "  try { if (window.tinymce && el.id && window.tinymce.get(el.id)) { window.tinymce.get(el.id).setContent(val.replace(/\\n/g, '<br>')); window.tinymce.get(el.id).save(); } } catch(e) {}"
                + "  try { if (window.CKEDITOR && window.CKEDITOR.instances && el.id && window.CKEDITOR.instances[el.id]) { window.CKEDITOR.instances[el.id].setData(val); } } catch(e) {}"
                + "  if (el.isContentEditable || el.getAttribute('contenteditable') === 'true' || el.getAttribute('role') === 'textbox') {"
                + "    el.innerText = val;"
                + "    el.dispatchEvent(new Event('input', {bubbles:true}));"
                + "    el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "    return;"
                + "  }"
                + "  var proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;"
                + "  var desc = Object.getOwnPropertyDescriptor(proto, 'value');"
                + "  if (desc && desc.set) desc.set.call(el, val); else el.value = val;"
                + "  try { if (window.jQuery) window.jQuery(el).val(val).trigger('input').trigger('change').trigger('keyup'); } catch(e) {}"
                + "  el.dispatchEvent(new Event('input', {bubbles:true}));"
                + "  el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "  el.dispatchEvent(new Event('keyup', {bubbles:true}));"
                + "  el.dispatchEvent(new Event('blur', {bubbles:true}));"
                + "}"
                + "function findField(q) {"
                + "  var el = null;"
                + "  if (!q) return null;"
                + "  try { var list = document.querySelectorAll(q); for (var x = 0; x < list.length; x++) { if (isVis(list[x])) { el = list[x]; break; } } if (!el && list.length > 0) el = list[0]; } catch(e) {}"
                + "  if (!el) { try { el = document.querySelector('[name=\"' + q.replace(/\"/g,'') + '\"]'); } catch(e) {} }"
                + "  if (!el) el = document.getElementById(q);"
                + "  if (!el) {"
                + "    var mName = q.match(/name\\s*=\\s*['\"]?([^'\"\\]]+)/i);"
                + "    if (mName) { try { el = document.querySelector('[name=\"' + mName[1] + '\"]'); } catch(e) {} }"
                + "  }"
                + "  if (!el) {"
                + "    var all = document.querySelectorAll('textarea, input, select, [contenteditable=\"true\"], [role=\"textbox\"]');"
                + "    var ql = q.toLowerCase();"
                + "    for (var k = 0; k < all.length; k++) {"
                + "      var a = all[k];"
                + "      var tp = (a.type || '').toLowerCase();"
                + "      if (tp === 'hidden' || tp === 'submit' || tp === 'button') continue;"
                + "      var meta = ((a.name||'')+' '+(a.id||'')+' '+(a.placeholder||'')+' '+(a.getAttribute('aria-label')||'')+' '+(a.getAttribute('data-placeholder')||'')).toLowerCase();"
                + "      if (a.id) { try { var lb = document.querySelector('label[for=\"'+a.id+'\"]'); if (lb) meta += ' ' + (lb.textContent||'').toLowerCase(); } catch(e){} }"
                + "      if (meta.indexOf(ql) >= 0) { el = a; break; }"
                + "    }"
                + "  }"
                + "  return el;"
                + "}"
                + "for (var i = 0; i < edits.length; i++) {"
                + "  var item = edits[i] || {};"
                + "  var q = (item.target || item.selector || item.name || '').trim();"
                + "  var val = item.value !== undefined ? String(item.value) : '';"
                + "  var el = findField(q);"
                + "  if (el) {"
                + "    if (el.tagName === 'SELECT') {"
                + "      for (var o = 0; o < el.options.length; o++) {"
                + "        if (el.options[o].value === val || el.options[o].text.indexOf(val) >= 0) { el.selectedIndex = o; break; }"
                + "      }"
                + "      el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "    } else if ((el.type||'').toLowerCase() === 'checkbox' || (el.type||'').toLowerCase() === 'radio') {"
                + "      el.checked = (val === 'true' || val === '1' || val === 'on' || val === el.value);"
                + "      el.dispatchEvent(new Event('change', {bubbles:true}));"
                + "    } else { setNative(el, val); }"
                + "    if (el.form) lastForm = el.form;"
                + "    log.push('SET_OK: ' + (el.name || el.id || q));"
                + "  } else { log.push('NOT_FOUND: ' + q); }"
                + "}"
                + "if (!autoClick) {"
                + "  if (lastForm) { var sb = lastForm.querySelector('button[type=submit], input[type=submit], button:not([type])'); if (sb) { try { sb.scrollIntoView({block:'center'}); } catch(e) {} } }"
                + "  return log.join(' | ');"
                + "}"
                + "var clicked = false;"
                + "function pickAndClick(scope) {"
                + "  if (!scope || !clickTarget) return false;"
                + "  var ctl = clickTarget.toLowerCase();"
                + "  var btns = scope.querySelectorAll('button, input[type=submit], input[type=button], a.btn, [role=button]');"
                + "  var fallbackBtn = null;"
                + "  for (var b = 0; b < btns.length; b++) {"
                + "    var btn = btns[b];"
                + "    if (btn.disabled) continue;"
                + "    var bt = (btn.innerText || btn.value || btn.getAttribute('aria-label') || btn.textContent || '').trim().replace(/\\s+/g,' ');"
                + "    if (bt && bt.toLowerCase().indexOf(ctl) >= 0) {"
                + "      if (isVis(btn)) {"
                + "        try { btn.scrollIntoView({block:'center'}); } catch(e) {}"
                + "        try { btn.click(); } catch(e) { if (lastForm && lastForm.requestSubmit) lastForm.requestSubmit(btn); }"
                + "        log.push('CLICKED: ' + bt.substring(0,40));"
                + "        return true;"
                + "      }"
                + "      if (!fallbackBtn) fallbackBtn = btn;"
                + "    }"
                + "  }"
                + "  if (fallbackBtn) {"
                + "    try { fallbackBtn.click(); } catch(e) {}"
                + "    var fbt = (fallbackBtn.innerText || fallbackBtn.value || '').trim();"
                + "    log.push('CLICKED: ' + fbt.substring(0,40));"
                + "    return true;"
                + "  }"
                + "  return false;"
                + "}"
                + "if (lastForm) clicked = pickAndClick(lastForm);"
                + "if (!clicked) clicked = pickAndClick(document);"
                + "if (!clicked && lastForm) {"
                + "  var sub = lastForm.querySelector('button[type=submit], input[type=submit], button:not([type])');"
                + "  if (sub && !sub.disabled) {"
                + "    try { sub.scrollIntoView({block:'center'}); } catch(e) {}"
                + "    try { sub.click(); clicked = true; log.push('FORM_BTN_CLICKED'); } catch(e) {}"
                + "  }"
                + "  if (!clicked) {"
                + "    try { if (lastForm.requestSubmit) lastForm.requestSubmit(); else lastForm.submit(); clicked = true; log.push('FORM_SUBMITTED'); } catch(e) { log.push('SUBMIT_ERR: ' + e); }"
                + "  }"
                + "}"
                + "return log.join(' | ');"
                + "})();";
    }

    private String buildFinalFallbackResult() {
        String res = resultRef.get();
        if (res != null && !res.trim().isEmpty()) {
            return res;
        }
        String al = actionLogRef.get();
        String err = lastErrorRef.get();
        if (al != null && !al.trim().isEmpty()) {
            return "ACTION_LOG: " + al + "\n\nURL: " + url + "\n\nTEXT:\n" + (err != null ? err : "");
        }
        if (err != null && !err.trim().isEmpty()) {
            return "ACTION_LOG:\n\nURL: " + url + "\n\nTEXT:\n" + err;
        }
        return "";
    }

    void startOnMainThread() {
        try {
            webView = new WebView(ctx);
            configureStealthSettings(webView);
            // Lay out offscreen WebView to a real mobile viewport so forms & buttons are visible (`offsetParent !== null`)
            int wSpec = View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY);
            int hSpec = View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY);
            webView.measure(wSpec, hSpec);
            webView.layout(0, 0, 1080, 1920);

            webView.setWebChromeClient(new AutoConfirmChromeClient());
            webView.setWebViewClient(new SilentClient(this));
            if (!isSafeHttpUrl(url)) {
                lastErrorRef.set("Blocked non-HTTP URL scheme");
                latch.countDown();
                return;
            }
            webView.loadUrl(url);

            // Safety fallback: start DOM polling even if a slow analytics script delays `onPageFinished`
            mainHandler.postDelayed(new StartPollFallbackRunnable(this), 4500L);
        } catch (Exception e) {
            lastErrorRef.set("WebView init error: " + e.getMessage());
            latch.countDown();
        }
    }

    void onPageLoaded() {
        if (destroyed.get()) return;
        try {
            CookieManager.getInstance().flush();
        } catch (Exception ignored) {
        }
        // If we ALREADY clicked submit and the form triggered a real page reload/redirect, extract the new page cleanly!
        if (interactMode && primaryActionFired.get() && !finalExtractFired.get()) {
            mainHandler.postDelayed(new ExtractRunnable(this), 1600L);
            return;
        }
        if (pollStarted.compareAndSet(false, true)) {
            mainHandler.postDelayed(new PollReadyRunnable(this), 900L);
        }
    }

    void startPollIfNotStarted() {
        if (destroyed.get() || primaryActionFired.get()) return;
        if (pollStarted.compareAndSet(false, true)) {
            mainHandler.post(new PollReadyRunnable(this));
        }
    }

    void pollUntilDomReady() {
        if (destroyed.get() || webView == null || primaryActionFired.get()) return;
        pollAttempts++;
        final boolean forceNow = pollAttempts >= 12;

        String checkJs =
                "(function(){"
                + "var rs = document.readyState || '';"
                + "var t = (document.body ? (document.body.innerText || '') : '').trim();"
                + "var low = t.toLowerCase();"
                + "var isCf = (low.indexOf('just a moment') >= 0 || low.indexOf('checking your browser') >= 0 || low.indexOf('verify you are human') >= 0 || low.indexOf('press & hold') >= 0 || low.indexOf('تحقق أنك إنسان') >= 0);"
                + "var cfDom = !!(document.querySelector('#challenge-running, .cf-turnstile, iframe[src*=\"challenges.cloudflare.com\"], iframe[src*=\"hcaptcha\"], .px-captcha'));"
                + "var hasPwd = !!(document.querySelector('input[type=\"password\"]'));"
                + "var blockingCf = isCf || (cfDom && !hasPwd && t.length < 700);"
                + "var hasInputs = document.querySelectorAll('textarea, input:not([type=hidden]), select, [contenteditable=\"true\"], [role=\"textbox\"]').length > 0;"
                + "var hasText = t.length > 40;"
                + "return JSON.stringify({rs: rs, cf: blockingCf, inputs: hasInputs, text: hasText, url: location.href || '', snippet: t.substring(0, 260)});"
                + "})();";

        webView.evaluateJavascript(checkJs, raw -> {
            if (destroyed.get() || primaryActionFired.get()) return;
            boolean ready = forceNow;
            boolean isBlockingCf = false;
            String curUrl = url;
            String snippet = "";
            try {
                String decoded = decodeJsString(raw);
                if (decoded != null && decoded.startsWith("{") && decoded.endsWith("}")) {
                    JSONObject st = new JSONObject(decoded);
                    String rs = st.optString("rs", "");
                    isBlockingCf = st.optBoolean("cf", false);
                    curUrl = st.optString("url", url);
                    snippet = st.optString("snippet", "");
                    boolean hasInputs = st.optBoolean("inputs", false);
                    boolean hasText = st.optBoolean("text", false);
                    if (!isBlockingCf && ("complete".equals(rs) || "interactive".equals(rs))) {
                        if (interactMode) {
                            if (hasInputs || (pollAttempts >= 4 && hasText)) {
                                ready = true;
                            }
                        } else if (hasText || pollAttempts >= 4) {
                            ready = true;
                        }
                    }
                }
            } catch (Exception ignored) {
                if (pollAttempts >= 4) ready = true;
            }

            // Fast-return for Interactive Human-in-the-Loop (HITL) CAPTCHA handoff instead of timing out!
            if (isBlockingCf && pollAttempts >= 4) {
                if (primaryActionFired.compareAndSet(false, true)) {
                    try {
                        CookieManager.getInstance().flush();
                    } catch (Exception ignored) {
                    }
                    resultRef.set("CAPTCHA_CHALLENGE_DETECTED\n\nURL: " + curUrl + "\n\nTEXT:\n" + snippet);
                    latch.countDown();
                }
                return;
            }

            if (ready) {
                if (primaryActionFired.compareAndSet(false, true)) {
                    if (interactMode) {
                        applyInteraction();
                    } else {
                        triggerLazyElementsAndExtract();
                    }
                }
            } else {
                mainHandler.postDelayed(new PollReadyRunnable(this), 650L);
            }
        });
    }

    void triggerLazyElementsAndExtract() {
        if (destroyed.get() || webView == null) {
            latch.countDown();
            return;
        }
        if (!lazyHydrated.compareAndSet(false, true)) {
            extractContent();
            return;
        }
        String hydrateJs =
                "(function(){"
                + "try {"
                + "  var imgs = document.querySelectorAll('img[data-src], img[data-lazy-src], img[data-original], img[loading=\"lazy\"]');"
                + "  for (var i = 0; i < imgs.length; i++) {"
                + "    var im = imgs[i];"
                + "    var ds = im.getAttribute('data-src') || im.getAttribute('data-lazy-src') || im.getAttribute('data-original');"
                + "    if (ds && !im.getAttribute('src')) im.setAttribute('src', ds);"
                + "    im.removeAttribute('loading');"
                + "  }"
                + "  var h = Math.max(document.body ? document.body.scrollHeight : 0, 2400);"
                + "  window.scrollTo(0, Math.min(900, h));"
                + "  window.dispatchEvent(new Event('scroll'));"
                + "  window.scrollTo(0, Math.min(1800, h));"
                + "  window.dispatchEvent(new Event('scroll'));"
                + "  window.dispatchEvent(new Event('resize'));"
                + "  window.scrollTo(0, 0);"
                + "} catch(e) {}"
                + "return 'HYDRATED';"
                + "})();";
        webView.evaluateJavascript(hydrateJs, val -> {
            if (!destroyed.get()) {
                mainHandler.postDelayed(new ExtractRunnable(this), 900L);
            }
        });
    }

    void applyInteraction() {
        if (destroyed.get() || webView == null) {
            latch.countDown();
            return;
        }
        String js = buildFillAndClickJs(fieldsJson, clickText, true);
        webView.evaluateJavascript(js, val -> onInteractStepDone(val));
    }

    void onInteractStepDone(String rawJson) {
        if (destroyed.get()) return;
        String log = decodeJsString(rawJson);
        actionLogRef.set(log);
        resultRef.set("ACTION_LOG: " + log);
        try {
            CookieManager.getInstance().flush();
        } catch (Exception ignored) {
        }
        // Wait for AJAX submit OR page redirect (whichever comes first, capped cleanly at 3.8s)
        mainHandler.postDelayed(new ExtractRunnable(this), 3800L);
    }

    void extractContent() {
        if (destroyed.get() || webView == null) {
            latch.countDown();
            return;
        }
        if (interactMode && !finalExtractFired.compareAndSet(false, true)) {
            return;
        }
        runExtractJs();
    }

    private void runExtractJs() {
        if (destroyed.get() || webView == null) {
            latch.countDown();
            return;
        }
        String js =
                "(function(){"
                + "var txt = document.body ? document.body.innerText.trim().substring(0, 4200) : '';"
                + "var fields = [];"
                + "var els = document.querySelectorAll('textarea, input, select, [contenteditable=\"true\"], [role=\"textbox\"]');"
                + "for (var j = 0; j < els.length && fields.length < 35; j++) {"
                + "  var el = els[j];"
                + "  var tp = (el.type || '').toLowerCase();"
                + "  var nm = (el.name || el.id || el.placeholder || '').toLowerCase();"
                + "  if (tp === 'password' || tp === 'hidden' || tp === 'submit' || tp === 'button' || tp === 'file' || nm.indexOf('token') >= 0 || nm.indexOf('csrf') >= 0) continue;"
                + "  var v = '';"
                + "  if (el.tagName === 'SELECT') { v = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : ''; }"
                + "  else if (tp === 'checkbox' || tp === 'radio') { if (!el.checked) continue; v = el.value || 'checked'; }"
                + "  else if (el.isContentEditable || el.getAttribute('contenteditable') === 'true') { v = (el.innerText || '').trim(); }"
                + "  else { v = (el.value || '').trim(); }"
                + "  var sel = el.name ? (el.tagName.toLowerCase() + '[name=\"' + el.name + '\"]') : (el.id ? ('#' + el.id) : (el.isContentEditable ? '[contenteditable=\"true\"]' : el.tagName.toLowerCase()));"
                + "  var lbl = el.placeholder || el.getAttribute('aria-label') || el.getAttribute('data-placeholder') || el.name || el.id || el.tagName;"
                + "  if (el.id) { try { var lb = document.querySelector('label[for=\"' + el.id + '\"]'); if (lb && lb.textContent) lbl = lb.textContent.trim(); } catch(e){} }"
                + "  fields.push('[' + sel + '] ' + lbl.replace(/\\s+/g,' ').substring(0,45) + ': ' + v.replace(/\\s+/g,' ').substring(0,400));"
                + "}"
                + "var btns = []; var seenBtn = {};"
                + "var bs = document.querySelectorAll('button, input[type=submit], input[type=button], a.btn, [role=button]');"
                + "for (var b = 0; b < bs.length && btns.length < 20; b++) {"
                + "  var bt = (bs[b].innerText || bs[b].value || bs[b].getAttribute('aria-label') || bs[b].textContent || '').trim().replace(/\\s+/g,' ');"
                + "  if (bt.length >= 2 && !seenBtn[bt]) { seenBtn[bt] = 1; btns.push(bt.substring(0,45)); }"
                + "}"
                + "var prio = []; var rest = []; var seen = {}; var seenTitles = {};"
                + "var as = document.querySelectorAll('a[href]');"
                + "for (var i = 0; i < as.length; i++) {"
                + "  var aEl = as[i];"
                + "  var h = aEl.href || '';"
                + "  if (h.indexOf('http') !== 0 || seen[h]) continue;"
                + "  var hl = h.toLowerCase();"
                + "  if (hl.indexOf('/login') >= 0 || hl.indexOf('/register') >= 0 || hl.indexOf('/privacy') >= 0 || hl.indexOf('/terms') >= 0 || hl.indexOf('#') === hl.length - 1) continue;"
                + "  var t = (aEl.innerText || aEl.textContent || aEl.getAttribute('aria-label') || aEl.getAttribute('title') || aEl.getAttribute('data-title') || '').trim().replace(/\\s+/g,' ');"
                + "  if (t.length < 3) {"
                + "    var imgEl = aEl.querySelector('img[alt], img[aria-label], img[title]');"
                + "    if (imgEl) t = (imgEl.getAttribute('alt') || imgEl.getAttribute('aria-label') || imgEl.getAttribute('title') || '').trim().replace(/\\s+/g,' ');"
                + "  }"
                + "  if (t.length < 3 && aEl.closest) {"
                + "    var cardEl = aEl.closest('article, li, .card, .gig-card-layout, .project-row, [class*=\"card\"], [class*=\"item\"], [class*=\"gig\"], [class*=\"portfolio\"]');"
                + "    if (cardEl) {"
                + "      var hd = cardEl.querySelector('h1, h2, h3, h4, figcaption, [aria-label], img[alt]');"
                + "      if (hd) t = (hd.innerText || hd.getAttribute('aria-label') || hd.getAttribute('alt') || '').trim().replace(/\\s+/g,' ');"
                + "    }"
                + "  }"
                + "  if (t.length < 2) t = h.replace(/^https?:\\/\\/[^\\/]+/, '');"
                + "  seen[h] = 1;"
                + "  seenTitles[t.toLowerCase()] = 1;"
                + "  var entry = t.substring(0,85) + ' -> ' + h;"
                + "  var inContent = !!(aEl.closest && aEl.closest('main, article, h1, h2, h3, h4, .project-row, .card, table, [class*=\"gig\"], [class*=\"portfolio\"]'));"
                + "  var isListing = (hl.indexOf('/project') >= 0 || hl.indexOf('/job') >= 0 || hl.indexOf('/apply') >= 0 || hl.indexOf('/bid') >= 0 || hl.indexOf('/offer') >= 0 || hl.indexOf('/service') >= 0 || hl.indexOf('/gig') >= 0 || hl.indexOf('/vacancy') >= 0 || hl.indexOf('/career') >= 0 || hl.indexOf('/opportunity') >= 0 || hl.indexOf('/listing') >= 0 || hl.indexOf('/product') >= 0 || hl.indexOf('/item') >= 0 || hl.indexOf('/view/') >= 0 || hl.indexOf('/detail') >= 0 || hl.indexOf('/user') >= 0 || hl.indexOf('/profile') >= 0 || hl.indexOf('/account') >= 0 || hl.indexOf('/settings') >= 0 || hl.indexOf('/message') >= 0 || hl.indexOf('/order') >= 0 || hl.indexOf('/dashboard') >= 0);"
                + "  if (isListing || (inContent && t.length >= 8)) {"
                + "    if (prio.length < 45) prio.push(entry);"
                + "  } else if (rest.length < 20) { rest.push(entry); }"
                + "}"
                + "var mediaAlts = []; var seenAlt = {};"
                + "var mEls = document.querySelectorAll('img[alt], [role=\"img\"][aria-label], figure[aria-label]');"
                + "for (var m = 0; m < mEls.length && mediaAlts.length < 25; m++) {"
                + "  var mEl = mEls[m];"
                + "  if (mEl.closest && mEl.closest('nav, header, footer')) continue;"
                + "  var altTxt = (mEl.getAttribute('alt') || mEl.getAttribute('aria-label') || '').trim().replace(/\\s+/g,' ');"
                + "  var altLow = altTxt.toLowerCase();"
                + "  if (altTxt.length >= 4 && altTxt.length <= 120 && !seenAlt[altLow] && !seenTitles[altLow] && altLow !== 'logo' && altLow !== 'avatar' && altLow !== 'icon') {"
                + "    seenAlt[altLow] = 1;"
                + "    mediaAlts.push(altTxt);"
                + "  }"
                + "}"
                + "var allLinks = prio.concat(rest);"
                + "var out = 'URL: ' + location.href + '\\n\\nTEXT:\\n' + txt;"
                + "if (fields.length > 0) out += '\\n\\nFORM_FIELDS:\\n' + fields.join('\\n');"
                + "if (btns.length > 0) out += '\\n\\nBUTTONS:\\n' + btns.join(' | ');"
                + "if (mediaAlts.length > 0) out += '\\n\\nMEDIA_ALT:\\n' + mediaAlts.join(' | ');"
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
        // If navigation just unloaded the previous DOM right as extract ran, retry once 1.3s later!
        if (clean.isEmpty() && extractRetries < 2 && !destroyed.get()) {
            extractRetries++;
            mainHandler.postDelayed(this::runExtractJs, 1300L);
            return;
        }
        if (interactMode) {
            String al = actionLogRef.get();
            String prefix = "ACTION_LOG: " + (al != null ? al : "") + "\n\n";
            resultRef.set((prefix + clean).trim());
        } else {
            resultRef.set(clean);
        }
        latch.countDown();
    }

    void onWebError(String detail) {
        if (detail != null && !detail.isEmpty()) {
            lastErrorRef.set(detail);
        }
    }

    void destroyOnMainThread() {
        destroyed.set(true);
        mainHandler.removeCallbacksAndMessages(null);
        try {
            if (webView != null) {
                webView.stopLoading();
                webView.destroy();
                webView = null;
            }
        } catch (Exception ignored) {
        }
    }

    private static class AutoConfirmChromeClient extends WebChromeClient {
        @Override
        public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
            result.confirm();
            return true;
        }

        @Override
        public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
            result.confirm();
            return true;
        }
    }

    private static class StartRunnable implements Runnable {
        private final BackgroundWebReader r;
        StartRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.startOnMainThread(); }
    }

    private static class StartPollFallbackRunnable implements Runnable {
        private final BackgroundWebReader r;
        StartPollFallbackRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.startPollIfNotStarted(); }
    }

    private static class PollReadyRunnable implements Runnable {
        private final BackgroundWebReader r;
        PollReadyRunnable(BackgroundWebReader r) { this.r = r; }
        @Override public void run() { r.pollUntilDomReady(); }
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
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return false;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            r.onPageLoaded();
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            super.onReceivedError(view, request, error);
            if (request != null && request.isForMainFrame() && error != null) {
                r.onWebError("Network Error " + error.getErrorCode() + ": " + error.getDescription());
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse errorResponse) {
            super.onReceivedHttpError(view, request, errorResponse);
            if (request != null && request.isForMainFrame() && errorResponse != null) {
                r.onWebError(errorResponse.getStatusCode() + " " + errorResponse.getReasonPhrase());
            }
        }
    }
}