package ai.vora.a3mely;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Lightweight Android Share-Sheet Activity (ACTION_SEND for text/URLs and images).
 * Lets users share directly from YouTube, Chrome, WhatsApp, or Gallery to A3MELY
 * and pick an instant action without opening Telegram.
 */
public class ShareReceiverActivity extends Activity {
    private String sharedText = "";
    private String sharedTitle = "";
    private Uri sharedImageUri = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
        if (token.isEmpty()) {
            Toast.makeText(this, "اربط تطبيق اعملي أولاً من /phone 📲", Toast.LENGTH_LONG).show();
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }

        Intent intent = getIntent();
        String act = intent != null ? intent.getAction() : "";
        String type = intent != null ? intent.getType() : "";

        if (Intent.ACTION_SEND.equals(act) && type != null) {
            if (type.startsWith("text/")) {
                String txt = intent.getStringExtra(Intent.EXTRA_TEXT);
                String subj = intent.getStringExtra(Intent.EXTRA_SUBJECT);
                sharedText = txt != null ? txt.trim() : "";
                sharedTitle = subj != null ? subj.trim() : "";
            } else if (type.startsWith("image/")) {
                sharedImageUri = intent.getParcelableExtra(Intent.EXTRA_STREAM);
                String cap = intent.getStringExtra(Intent.EXTRA_TEXT);
                if (cap != null) sharedText = cap.trim();
            }
        }

        if (sharedText.isEmpty() && sharedImageUri == null) {
            Toast.makeText(this, "لا يوجد محتوى مدعوم للمشاركة", Toast.LENGTH_SHORT).show();
            finish();
            return;
        }

        buildSheetUi(token);
    }

    private void buildSheetUi(final String token) {
        LinearLayout backdrop = new LinearLayout(this);
        backdrop.setOrientation(LinearLayout.VERTICAL);
        backdrop.setGravity(Gravity.BOTTOM);
        backdrop.setBackgroundColor(Color.parseColor("#AA0F172A"));
        backdrop.setPadding(dp(16), dp(24), dp(16), dp(24));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#1E293B"));
        bg.setCornerRadius(dp(18));
        bg.setStroke(dp(1), Color.parseColor("#334155"));
        card.setBackground(bg);
        card.setPadding(dp(18), dp(18), dp(18), dp(16));
        card.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);

        TextView header = new TextView(this);
        header.setText("A3MELY | اعملي — إجراء سريع ⚡");
        header.setTextColor(Color.parseColor("#F8FAFC"));
        header.setTextSize(16);
        header.setTypeface(Typeface.DEFAULT_BOLD);
        header.setPadding(0, 0, 0, dp(6));
        card.addView(header);

        TextView preview = new TextView(this);
        String pv = sharedImageUri != null
                ? ("🖼️ صورة جاهزة للإرسال" + (sharedText.isEmpty() ? "" : "\n" + sharedText))
                : sharedText;
        if (pv.length() > 140) pv = pv.substring(0, 140) + "...";
        preview.setText(pv);
        preview.setTextColor(Color.parseColor("#94A3B8"));
        preview.setTextSize(12.5f);
        preview.setPadding(0, 0, 0, dp(14));
        card.addView(preview);

        addActionButton(card, "✨ إرسال للمساعد (تنفيذ ذكي)", "#1CC8A0", "#0F172A", token, "agent");
        if (sharedImageUri != null) {
            addActionButton(card, "📄 سكانر وتحسين المستند", "#2B3648", "#F8FAFC", token, "scan");
            addActionButton(card, "🔐 حفظ في الخزنة", "#2B3648", "#F8FAFC", token, "vault");
        } else {
            addActionButton(card, "📝 تلخيص فوري", "#2B3648", "#F8FAFC", token, "summarize");
            addActionButton(card, "🏷️ مراقبة السعر / الصفحة", "#2B3648", "#F8FAFC", token, "watch");
            addActionButton(card, "🔐 حفظ في الخزنة", "#2B3648", "#F8FAFC", token, "vault");
        }

        Button cancelBtn = new Button(this);
        cancelBtn.setText("إلغاء");
        cancelBtn.setAllCaps(false);
        cancelBtn.setTextColor(Color.parseColor("#94A3B8"));
        cancelBtn.setBackgroundColor(Color.TRANSPARENT);
        cancelBtn.setOnClickListener(v -> finish());
        card.addView(cancelBtn);

        backdrop.addView(card);
        setContentView(backdrop);
    }

    private void addActionButton(
            LinearLayout parent, String label, String bgHex, String textHex,
            final String token, final String actionKey
    ) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(Color.parseColor(textHex));
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(bgHex));
        gd.setCornerRadius(dp(11));
        b.setBackground(gd);
        b.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, 0, 0, dp(8));
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> dispatchShareToFirebase(token, actionKey));
        parent.addView(b);
    }

    private void dispatchShareToFirebase(final String token, final String actionKey) {
        Toast.makeText(this, "جاري الإرسال إلى A3MELY ⚡", Toast.LENGTH_SHORT).show();
        final String textCopy = sharedText;
        final String titleCopy = sharedTitle;
        final Uri uriCopy = sharedImageUri;

        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("type", "shared_item");
                body.put("action", actionKey);
                body.put("text", textCopy);
                body.put("title", titleCopy);
                body.put("ts", System.currentTimeMillis() / 1000L);

                if (uriCopy != null) {
                    String imgB64 = encodeImageUriToBase64(uriCopy);
                    if (imgB64 != null) {
                        body.put("image_b64", imgB64);
                    }
                }

                long ts = System.currentTimeMillis();
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/inbox/share_" + ts + ".json");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("PUT");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(10000);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }
                int code = conn.getResponseCode();
                runOnUiThread(() -> {
                    Toast.makeText(
                            ShareReceiverActivity.this,
                            code == 200 ? "تم الإرسال إلى A3MELY بنجاح ✅" : "تعذر الإرسال حالياً",
                            Toast.LENGTH_SHORT
                    ).show();
                    finish();
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    Toast.makeText(ShareReceiverActivity.this, "تعذر الإرسال، تأكد من الإنترنت", Toast.LENGTH_SHORT).show();
                    finish();
                });
            }
        }, "A3melyShareSend").start();
    }

    private String encodeImageUriToBase64(Uri uri) {
        try (InputStream is = getContentResolver().openInputStream(uri)) {
            if (is == null) return null;
            Bitmap bmp = BitmapFactory.decodeStream(is);
            if (bmp == null) return null;
            int maxDim = 1280;
            int w = bmp.getWidth();
            int h = bmp.getHeight();
            if (w > maxDim || h > maxDim) {
                float scale = Math.min((float) maxDim / w, (float) maxDim / h);
                bmp = Bitmap.createScaledBitmap(bmp, Math.round(w * scale), Math.round(h * scale), true);
            }
            ByteArrayOutputStream baos = new ByteArrayOutputStream();
            bmp.compress(Bitmap.CompressFormat.JPEG, 80, baos);
            return Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP);
        } catch (Exception ignored) {
            return null;
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
