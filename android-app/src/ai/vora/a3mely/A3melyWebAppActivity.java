package ai.vora.a3mely;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * All-in-One A3MELY Mobile App Activity hosting https://a3mely-ai.vercel.app/
 * with an origin-locked <20ms Native Android JS Bridge (`window.A3melyAndroid`).
 * Pure Android SDK 34 Java — ZERO AndroidX, ZERO Play Protect risk.
 */
public class A3melyWebAppActivity extends Activity {

    private static final String APP_URL = "https://a3mely-ai.vercel.app/";
    private static final String TRUSTED_HOST = "a3mely-ai.vercel.app";
    private static final int APP_VERSION_CODE = 57;
    private static final int REQ_MEDIA_PERMS = 4091;

    private static final Set<String> ALLOWED_LOCAL_ACTIONS = new HashSet<>(Arrays.asList(
            "status", "device_stats", "open_app", "find_apps", "media_control",
            "brightness_control", "set_alarm", "dismiss_alarm", "set_timer",
            "flashlight", "ringer", "calendar_add", "calendar_open", "calendar_list",
            "save_note", "list_notes", "clipboard", "open_url"
    ));

    private WebView webView;
    private ProgressBar progressBar;
    private PermissionRequest pendingPermReq;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService bgPool = Executors.newFixedThreadPool(2);
    private volatile String currentLoadedUrl = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        configureLightStatusBar();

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
            SharedPreferences sp = getSharedPreferences("a3mely_bridge", MODE_PRIVATE);
            String token = sp.getString("device_token", "");
            JSONObject obj = new JSONObject();
            obj.put("platform", "android");
            obj.put("ver", APP_VERSION_CODE);
            obj.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
            obj.put("paired", token != null && !token.trim().isEmpty());
            return obj.toString();
        } catch (Exception e) {
            return "{\"platform\":\"android\",\"ver\":57,\"paired\":false}";
        }
    }

    void openCompanionDashboard() {
        mainHandler.post(() -> {
            Intent i = new Intent(this, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP);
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
        public void openCompanionSettings() {
            if (isTrustedAppUrl(host.currentLoadedUrl)) {
                host.openCompanionDashboard();
            }
        }
    }
}
