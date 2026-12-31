package ai.vora.a3mely;

import android.Manifest;
import android.app.Activity;
import android.app.PictureInPictureParams;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Rational;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Scanner;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Primary Launcher Activity for A3MELY Android App: hosts https://a3mely-ai.vercel.app/
 * directly, keeps background BridgeService + Watchdog alive for screen-off remote control,
 * manages the Floating Control Overlay, and exposes an origin-locked <20ms JS Bridge.
 * Pure Android SDK 34 Java — ZERO AndroidX, ZERO Play Protect risk.
 */
public class A3melyWebAppActivity extends Activity {

    private static final String APP_URL = "https://a3mely-ai.vercel.app/";
    private static final String TRUSTED_HOST = "a3mely-ai.vercel.app";
    private static final int APP_VERSION_CODE = 97;
    private static final int REQ_MEDIA_PERMS = 4091;
    private static final int REQ_FILE_CHOOSER = 4092;
    private static final String KEY_OVERLAY_ENABLED = FloatingVoiceService.KEY_BUBBLE_ENABLED;
    private volatile boolean callActive = false;
    public static volatile A3melyWebAppActivity activeInstance;

    private static final Set<String> ALLOWED_LOCAL_ACTIONS = new HashSet<>(Arrays.asList(
            "status", "device_stats", "open_app", "find_apps", "media_control",
            "brightness_control", "set_alarm", "dismiss_alarm", "set_timer",
            "flashlight", "ringer", "free_ram", "calendar_add", "calendar_open", "calendar_list",
            "save_note", "list_notes", "clipboard", "open_url", "open_uri", "launch_intent", "maps_search",
            "unlock_phone", "screen_read", "screen_automate", "screen_capture"
    ));

    private WebView webView;
    private ProgressBar progressBar;
    private PermissionRequest pendingPermReq;
    private ValueCallback<Uri[]> pendingFileCallback;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService bgPool = Executors.newFixedThreadPool(2);
    private volatile String currentLoadedUrl = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        activeInstance = this;
        configureLightStatusBar();
        ensureBackgroundServicesRunning();

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);

        webView = new WebView(this);
        webView.setLayoutParams(new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
        ));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        FrameLayout.LayoutParams pbLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                dp(3)
        );
        progressBar.setLayoutParams(pbLp);
        progressBar.setMax(100);
        progressBar.setVisibility(View.VISIBLE);

        root.addView(webView);
        root.addView(progressBar);
        setContentView(root);

        configureWebView();
        webView.loadUrl(APP_URL);
    }

    private void ensureBackgroundServicesRunning() {
        try {
            SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
            String tok = sp.getString("device_token", "");
            if (tok != null && !tok.trim().isEmpty()) {
                BridgeKeepAliveReceiver.startBridgeSafe(this);
                BridgeKeepAliveReceiver.scheduleNextWatchdog(this, 180_000L);
            }
            if (sp.getBoolean(KEY_OVERLAY_ENABLED, false) && Settings.canDrawOverlays(this)) {
                startService(new Intent(this, FloatingVoiceService.class));
            }
        } catch (Exception ignored) {}
    }

    private void configureLightStatusBar() {
        Window win = getWindow();
        if (win != null) {
            win.setStatusBarColor(Color.WHITE);
            if (Build.VERSION.SDK_INT >= 26) {
                win.setNavigationBarColor(Color.WHITE);
                View decor = win.getDecorView();
                int flags = decor.getSystemUiVisibility()
                        | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                        | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                decor.setSystemUiVisibility(flags);
            }
        }
    }

    private void configureWebView() {
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(false);
        ws.setAllowFileAccessFromFileURLs(false);
        ws.setAllowUniversalAccessFromFileURLs(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        ws.setSupportMultipleWindows(false);

        webView.addJavascriptInterface(new AndroidJsBridge(this), "A3melyAndroid");
        webView.setWebViewClient(new TrustedWebViewClient(this));
        webView.setWebChromeClient(new TrustedWebChromeClient(this));
        webView.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) -> openExternalSafe(url));
    }

    static boolean isTrustedAppUrl(String rawUrl) {
        if (rawUrl == null || rawUrl.trim().isEmpty()) {
            return false;
        }
        try {
            Uri u = Uri.parse(rawUrl.trim());
            return "https".equalsIgnoreCase(u.getScheme())
                    && TRUSTED_HOST.equalsIgnoreCase(u.getHost());
        } catch (Exception e) {
            return false;
        }
    }

    static boolean isSafeExternalHttpUrl(String rawUrl) {
        if (rawUrl == null || rawUrl.trim().isEmpty()) {
            return false;
        }
        try {
            Uri u = Uri.parse(rawUrl.trim());
            String scheme = u.getScheme();
            return ("https".equalsIgnoreCase(scheme) || "http".equalsIgnoreCase(scheme))
                    && u.getHost() != null && !u.getHost().isEmpty();
        } catch (Exception e) {
            return false;
        }
    }

    void onUrlUpdated(String url) {
        currentLoadedUrl = url == null ? "" : url;
    }

    void onProgressUpdated(int progress) {
        if (progressBar == null) {
            return;
        }
        progressBar.setProgress(progress);
        progressBar.setVisibility(progress >= 100 ? View.GONE : View.VISIBLE);
    }

    void handleWebPermissionRequest(PermissionRequest request) {
        if (request == null || request.getOrigin() == null) {
            return;
        }
        if (!isTrustedAppUrl(request.getOrigin().toString())) {
            request.deny();
            return;
        }
        boolean needsAudio = false;
        boolean needsVideo = false;
        String[] resources = request.getResources();
        if (resources != null) {
            for (String r : resources) {
                if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)) {
                    needsAudio = true;
                } else if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)) {
                    needsVideo = true;
                }
            }
        }
        boolean hasAudio = !needsAudio
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        boolean hasVideo = !needsVideo
                || checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
        if (hasAudio && hasVideo) {
            request.grant(resources);
            return;
        }
        pendingPermReq = request;
        if (needsAudio && needsVideo) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA}, REQ_MEDIA_PERMS);
        } else if (needsAudio) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MEDIA_PERMS);
        } else {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_MEDIA_PERMS);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_MEDIA_PERMS && pendingPermReq != null) {
            PermissionRequest req = pendingPermReq;
            pendingPermReq = null;
            boolean allGranted = grantResults != null && grantResults.length > 0;
            if (allGranted) {
                for (int r : grantResults) {
                    if (r != PackageManager.PERMISSION_GRANTED) {
                        allGranted = false;
                        break;
                    }
                }
            }
            if (allGranted) {
                req.grant(req.getResources());
            } else {
                req.deny();
            }
        }
    }

    boolean handleShowFileChooser(ValueCallback<Uri[]> filePathCallback, WebChromeClient.FileChooserParams params) {
        if (pendingFileCallback != null) {
            try {
                pendingFileCallback.onReceiveValue(null);
            } catch (Exception ignored) {
            }
            pendingFileCallback = null;
        }
        pendingFileCallback = filePathCallback;
        try {
            Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            String primaryType = "*/*";
            if (params != null) {
                String[] acceptTypes = params.getAcceptTypes();
                if (acceptTypes != null && acceptTypes.length > 0) {
                    boolean onlyImages = true;
                    boolean hasNonEmpty = false;
                    for (String t : acceptTypes) {
                        String clean = t == null ? "" : t.trim().toLowerCase();
                        if (clean.isEmpty()) continue;
                        hasNonEmpty = true;
                        if (!clean.startsWith("image/")) {
                            onlyImages = false;
                            break;
                        }
                    }
                    if (hasNonEmpty && onlyImages) {
                        primaryType = "image/*";
                    }
                }
                if (params.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE) {
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                }
            }
            intent.setType(primaryType);
            startActivityForResult(Intent.createChooser(intent, "اختر ملفاً أو صورة"), REQ_FILE_CHOOSER);
            return true;
        } catch (Exception e) {
            if (pendingFileCallback != null) {
                try {
                    pendingFileCallback.onReceiveValue(null);
                } catch (Exception ignored) {
                }
                pendingFileCallback = null;
            }
            return false;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE_CHOOSER || pendingFileCallback == null) {
            return;
        }
        ValueCallback<Uri[]> cb = pendingFileCallback;
        pendingFileCallback = null;
        Uri[] results = null;
        try {
            if (resultCode == Activity.RESULT_OK && data != null) {
                ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    int count = clip.getItemCount();
                    results = new Uri[count];
                    for (int i = 0; i < count; i++) {
                        results[i] = clip.getItemAt(i).getUri();
                    }
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
        } catch (Exception ignored) {
            results = null;
        }
        try {
            cb.onReceiveValue(results);
        } catch (Exception ignored) {
        }
    }

    void dispatchJsBridgeAction(String reqId, String action, String paramsJson) {
        if (!isTrustedAppUrl(currentLoadedUrl)) {
            emitJsResult(reqId, false, "Untrusted origin blocked.");
            return;
        }
        String act = action == null ? "" : action.trim().toLowerCase();
        if (!ALLOWED_LOCAL_ACTIONS.contains(act)) {
            emitJsResult(reqId, false, "Action not allowed: " + act);
            return;
        }
        bgPool.execute(() -> {
            try {
                JSONObject params = (paramsJson != null && !paramsJson.trim().isEmpty())
                        ? new JSONObject(paramsJson)
                        : new JSONObject();
                DeviceExecutor exec = new DeviceExecutor(getApplicationContext());
                DeviceExecutor.ExecResult res = exec.execute(act, params);
                emitJsResult(reqId, res.ok, res.message);
            } catch (Exception e) {
                emitJsResult(reqId, false, "تعذر التنفيذ: " + e.getMessage());
            }
        });
    }

    void handleToggleFloatingOverlay(boolean enabled) {
        mainHandler.post(() -> {
            SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
            if (!enabled) {
                sp.edit().putBoolean(KEY_OVERLAY_ENABLED, false).apply();
                stopService(new Intent(this, FloatingVoiceService.class));
                Toast.makeText(this, "تم إيقاف الزرار العائم.", Toast.LENGTH_SHORT).show();
                return;
            }
            if (!Settings.canDrawOverlays(this)) {
                Toast.makeText(this, "فعّل صلاحية الظهور فوق التطبيقات لـ A3MELY.", Toast.LENGTH_LONG).show();
                try {
                    startActivity(new Intent(
                            Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + getPackageName())
                    ));
                } catch (Exception ignored) {}
                return;
            }
            sp.edit().putBoolean(KEY_OVERLAY_ENABLED, true).apply();
            startService(new Intent(this, FloatingVoiceService.class));
            Toast.makeText(this, "تم تفعيل الزرار العائم للتحكم فوق التطبيقات ✅", Toast.LENGTH_SHORT).show();
        });
    }

    void handleAutoPairWithCode(String rawCode) {
        String code = rawCode == null ? "" : rawCode.replaceAll("[^0-9]", "");
        if (code.length() != 6) {
            emitPairResult(false, "كود الربط يجب أن يكون 6 أرقام.");
            return;
        }
        bgPool.execute(() -> {
            HttpURLConnection c = null;
            HttpURLConnection ic = null;
            try {
                URL url = new URL(MainActivity.SERVER_URL + "/pair_codes/" + code + ".json");
                c = (HttpURLConnection) url.openConnection();
                c.setRequestMethod("GET");
                c.setConnectTimeout(10_000);
                c.setReadTimeout(10_000);
                String body = "";
                try (Scanner sc = new Scanner(c.getInputStream(), "UTF-8").useDelimiter("\\A")) {
                    body = sc.hasNext() ? sc.next() : "";
                }
                if (body.isEmpty() || "null".equals(body.trim())) {
                    emitPairResult(false, "كود الربط غير صالح أو منتهي.");
                    return;
                }
                JSONObject resp = new JSONObject(body);
                String token = resp.optString("device_token", "").trim();
                if (token.isEmpty()) {
                    emitPairResult(false, "تعذر استلام رمز الجهاز.");
                    return;
                }
                JSONObject info = new JSONObject();
                info.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
                info.put("last_seen", System.currentTimeMillis() / 1000L);
                info.put("ver", APP_VERSION_CODE);
                info.put("paired", true);

                URL infoUrl = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/info.json");
                ic = (HttpURLConnection) infoUrl.openConnection();
                ic.setRequestMethod("PUT");
                ic.setRequestProperty("Content-Type", "application/json");
                ic.setDoOutput(true);
                ic.setConnectTimeout(10_000);
                ic.setReadTimeout(10_000);
                try (OutputStream os = ic.getOutputStream()) {
                    os.write(info.toString().getBytes(StandardCharsets.UTF_8));
                }
                ic.getResponseCode();

                getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                        .edit()
                        .putString("device_token", token)
                        .apply();
                BridgeKeepAliveReceiver.startBridgeSafe(getApplicationContext());
                BridgeKeepAliveReceiver.scheduleNextWatchdog(getApplicationContext(), 180_000L);
                emitPairResult(true, "تم ربط الهاتف وتشغيل التحكم في الخلفية بنجاح 🟢");
            } catch (Exception e) {
                emitPairResult(false, "تعذر إتمام الربط: " + e.getMessage());
            } finally {
                if (c != null) c.disconnect();
                if (ic != null) ic.disconnect();
            }
        });
    }

    private void emitPairResult(boolean ok, String message) {
        try {
            JSONObject obj = new JSONObject();
            obj.put("ok", ok);
            obj.put("message", message == null ? "" : message);
            String js = "if (window.__a3melyAndroidPairResult) { window.__a3melyAndroidPairResult("
                    + obj.toString() + "); }";
            mainHandler.post(() -> {
                if (webView != null) {
                    webView.evaluateJavascript(js, null);
                }
            });
        } catch (Exception ignored) {}
    }

    private void emitJsResult(String reqId, boolean ok, String message) {
        try {
            JSONObject obj = new JSONObject();
            obj.put("ok", ok);
            obj.put("message", message == null ? "" : message);
            String safeId = JSONObject.quote(reqId == null ? "" : reqId);
            String payload = obj.toString();
            String js = "if (window.__a3melyAndroidResult) { window.__a3melyAndroidResult("
                    + safeId + ", " + payload + "); }";
            mainHandler.post(() -> {
                if (webView != null) {
                    webView.evaluateJavascript(js, null);
                }
            });
        } catch (Exception ignored) {}
    }

    String buildDeviceInfoJson() {
        try {
            SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
            String token = sp.getString("device_token", "");
            boolean overlayGranted = Settings.canDrawOverlays(this);
            boolean overlayEnabled = sp.getBoolean(KEY_OVERLAY_ENABLED, false) && overlayGranted;
            boolean batOk = false;
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                batOk = pm.isIgnoringBatteryOptimizations(getPackageName());
            }
            JSONObject obj = new JSONObject();
            obj.put("platform", "android");
            obj.put("ver", APP_VERSION_CODE);
            obj.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
            obj.put("paired", token != null && !token.trim().isEmpty());
            obj.put("overlay_granted", overlayGranted);
            obj.put("overlay_enabled", overlayEnabled);
            obj.put("accessibility_enabled", A3melyScreenAgentService.isConnected());
            obj.put("battery_unrestricted", batOk);
            return obj.toString();
        } catch (Exception e) {
            return "{\"platform\":\"android\",\"ver\":58,\"paired\":false}";
        }
    }

    void openCompanionDashboard() {
        mainHandler.post(() -> {
            Intent i = new Intent(this, MainActivity.class);
            startActivity(i);
        });
    }

    void openExternalSafe(String url) {
        if (!isSafeExternalHttpUrl(url)) {
            return;
        }
        try {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            startActivity(i);
        } catch (Exception e) {
            Toast.makeText(this, "تعذر فتح الرابط.", Toast.LENGTH_SHORT).show();
        }
    }

    public static void triggerCallToggleMute() {
        A3melyWebAppActivity inst = activeInstance;
        if (inst != null) {
            inst.mainHandler.post(() -> {
                if (inst.webView != null) {
                    inst.webView.evaluateJavascript("if(window.__a3melyCallToggleMute){window.__a3melyCallToggleMute();}", null);
                }
            });
        }
    }

    public static void triggerCallStop() {
        A3melyWebAppActivity inst = activeInstance;
        if (inst != null) {
            inst.callActive = false;
            inst.mainHandler.post(() -> {
                if (inst.webView != null) {
                    inst.webView.evaluateJavascript("if(window.__a3melyCallStop){window.__a3melyCallStop();}", null);
                }
            });
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            try {
                webView.resumeTimers();
                webView.onResume();
            } catch (Exception ignored) {}
        }
        // Never show a duplicate native overlay while A3MELY itself is in the foreground!
        if (callActive) {
            try { stopService(new Intent(this, FloatingVoiceService.class)); } catch (Exception ignored) {}
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        // Start Foreground MICROPHONE Call Capsule ONLY when leaving A3MELY onto other apps
        // so the live Voice Call mic + WebSocket stay 100% active in background!
        if (callActive && Settings.canDrawOverlays(this)) {
            try {
                Intent i = new Intent(this, FloatingVoiceService.class);
                i.putExtra("call_mode", true);
                if (Build.VERSION.SDK_INT >= 26) {
                    startForegroundService(i);
                } else {
                    startService(i);
                }
            } catch (Exception ignored) {}
        } else if (!callActive && webView != null) {
            // Freeze WebView JS timers & rendering when backgrounded outside a live call (0% idle battery/data drain!)
            try {
                webView.onPause();
                webView.pauseTimers();
            } catch (Exception ignored) {}
        }
    }

    public static void triggerCallText(String text) {
        A3melyWebAppActivity inst = activeInstance;
        if (inst != null && text != null && !text.trim().isEmpty()) {
            final String safe = JSONObject.quote(text.trim());
            inst.mainHandler.post(() -> {
                if (inst.webView != null) {
                    inst.webView.evaluateJavascript("if(window.__a3melyCallText){window.__a3melyCallText(" + safe + ");}", null);
                }
            });
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        bgPool.shutdownNow();
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private static class TrustedWebViewClient extends WebViewClient {
        private final A3melyWebAppActivity host;

        TrustedWebViewClient(A3melyWebAppActivity host) {
            this.host = host;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            String url = request != null && request.getUrl() != null ? request.getUrl().toString() : "";
            String lowerNoQuery = url.toLowerCase(java.util.Locale.ROOT).split("\\?", 2)[0];
            if (lowerNoQuery.contains("/download/")
                    || lowerNoQuery.endsWith(".apk")
                    || lowerNoQuery.endsWith(".exe")
                    || lowerNoQuery.endsWith(".zip")) {
                host.openExternalSafe(url);
                return true;
            }
            if (isTrustedAppUrl(url)) {
                host.onUrlUpdated(url);
                return false;
            }
            if (isSafeExternalHttpUrl(url)) {
                host.openExternalSafe(url);
            }
            return true;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            host.onUrlUpdated(url);
            if (isTrustedAppUrl(url)) {
                view.evaluateJavascript(
                        "window.__A3MELY_ANDROID__ = true; window.dispatchEvent(new Event('a3melyandroidready'));",
                        null
                );
            }
        }
    }

    private static class TrustedWebChromeClient extends WebChromeClient {
        private final A3melyWebAppActivity host;

        TrustedWebChromeClient(A3melyWebAppActivity host) {
            this.host = host;
        }

        @Override
        public void onProgressChanged(WebView view, int newProgress) {
            host.onProgressUpdated(newProgress);
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            host.mainHandler.post(() -> host.handleWebPermissionRequest(request));
        }

        @Override
        public boolean onShowFileChooser(
                WebView webView,
                ValueCallback<Uri[]> filePathCallback,
                FileChooserParams fileChooserParams
        ) {
            return host.handleShowFileChooser(filePathCallback, fileChooserParams);
        }
    }

    private static class AndroidJsBridge {
        private final A3melyWebAppActivity host;

        AndroidJsBridge(A3melyWebAppActivity host) {
            this.host = host;
        }

        @JavascriptInterface
        public int getVersion() {
            return APP_VERSION_CODE;
        }

        @JavascriptInterface
        public String getDeviceInfo() {
            if (!isTrustedAppUrl(host.currentLoadedUrl)) {
                return "{\"trusted\":false}";
            }
            return host.buildDeviceInfoJson();
        }

        @JavascriptInterface
        public void executeLocalAction(String reqId, String action, String paramsJson) {
            host.dispatchJsBridgeAction(reqId, action, paramsJson);
        }

        @JavascriptInterface
        public void toggleFloatingOverlay(boolean enabled) {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                host.handleToggleFloatingOverlay(enabled);
            }
        }

        @JavascriptInterface
        public void notifyApkUpdate(int latestVer) {
            BridgeService.notifyApkUpdateIfNewer(host, latestVer);
        }

        @JavascriptInterface
        public void updateCallStatus(String text, boolean isErr) {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                FloatingVoiceService.updateLiveStatus(text, isErr);
            }
        }

        @JavascriptInterface
        public void showCallFeedback(String text, boolean isErr) {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                FloatingVoiceService.showOverlayFeedback(text, isErr);
            }
        }

        @JavascriptInterface
        public void setCallMode(boolean active) {
            if (!isTrustedAppUrl(host.currentLoadedUrl)) {
                return;
            }
            host.callActive = active;
            // Inside A3MELY foreground, only show our single Web Orb+Capsule (zero duplicate!).
            // Native overlay appears ONLY onPause() when switching to other apps.
            host.mainHandler.post(() -> {
                if (!active) {
                    SharedPreferences sp = host.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
                    if (sp.getBoolean(KEY_OVERLAY_ENABLED, false) && Settings.canDrawOverlays(host)) {
                        Intent i = new Intent(host, FloatingVoiceService.class);
                        i.putExtra("call_mode", false);
                        host.startService(i);
                    } else {
                        host.stopService(new Intent(host, FloatingVoiceService.class));
                    }
                } else {
                    host.stopService(new Intent(host, FloatingVoiceService.class));
                }
            });
        }

        @JavascriptInterface
        public void autoPairWithCode(String code) {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                host.handleAutoPairWithCode(code);
            }
        }

        @JavascriptInterface
        public void openCompanionSettings() {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                host.openCompanionDashboard();
            }
        }

        @JavascriptInterface
        public void openAccessibilitySettings() {
            if (!isTrustedAppUrl(host.currentLoadedUrl)) {
                return;
            }
            host.mainHandler.post(() -> {
                try {
                    Intent i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                    host.startActivity(i);
                    Toast.makeText(host, "اختر A3MELY وفعّل التحكم الكامل بالشاشة ✅", Toast.LENGTH_LONG).show();
                } catch (Exception ignored) {}
            });
        }
    }
}
