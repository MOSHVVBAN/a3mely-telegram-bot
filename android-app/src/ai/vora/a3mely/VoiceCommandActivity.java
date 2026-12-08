package ai.vora.a3mely;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;

/**
 * Lightweight On-Device Voice Command overlay using Android's free built-in SpeechRecognizer ($0).
 * Captures Egyptian Arabic / English commands from any screen and pushes them to Firebase inbox
 * for immediate execution by A3MELY without opening Telegram.
 */
public class VoiceCommandActivity extends Activity {
    private static final int REQ_MIC = 204;
    private SpeechRecognizer recognizer;
    private TextView statusTv;
    private TextView resultTv;
    private String token = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
        if (token.isEmpty()) {
            Toast.makeText(this, "اربط تطبيق اعملي أولاً من /phone 📲", Toast.LENGTH_LONG).show();
            finish();
            return;
        }

        buildUi();

        if (checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_MIC);
        } else {
            startListening();
        }
    }

    private void buildUi() {
        LinearLayout backdrop = new LinearLayout(this);
        backdrop.setOrientation(LinearLayout.VERTICAL);
        backdrop.setGravity(Gravity.BOTTOM);
        backdrop.setBackgroundColor(Color.parseColor("#AA0F172A"));
        backdrop.setPadding(dp(18), dp(24), dp(18), dp(28));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#1E293B"));
        bg.setCornerRadius(dp(20));
        bg.setStroke(dp(1), Color.parseColor("#334155"));
        card.setBackground(bg);
        card.setPadding(dp(20), dp(22), dp(20), dp(18));
        card.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);

        TextView title = new TextView(this);
        title.setText("🎙️ A3MELY | اعملي");
        title.setTextColor(Color.parseColor("#1CC8A0"));
        title.setTextSize(17);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        card.addView(title);

        statusTv = new TextView(this);
        statusTv.setText("اتكلم دلوقتي... سامعك 👂");
        statusTv.setTextColor(Color.parseColor("#F8FAFC"));
        statusTv.setTextSize(15);
        statusTv.setGravity(Gravity.CENTER);
        statusTv.setPadding(0, dp(10), 0, dp(6));
        card.addView(statusTv);

        resultTv = new TextView(this);
        resultTv.setText("");
        resultTv.setTextColor(Color.parseColor("#CBD5E1"));
        resultTv.setTextSize(14);
        resultTv.setGravity(Gravity.CENTER);
        resultTv.setPadding(0, dp(4), 0, dp(14));
        card.addView(resultTv);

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

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_MIC && grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            startListening();
        } else {
            Toast.makeText(this, "مطلوب صلاحية الميكروفون للأوامر الصوتية", Toast.LENGTH_SHORT).show();
            finish();
        }
    }

    private void startListening() {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Toast.makeText(this, "التعرف الصوتي غير متاح على هذا الجهاز", Toast.LENGTH_SHORT).show();
            finish();
            return;
        }
        recognizer = SpeechRecognizer.createSpeechRecognizer(this);
        recognizer.setRecognitionListener(new VoiceListener(this));
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ar-EG");
        intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        recognizer.startListening(intent);
    }

    void onPartialText(String partial) {
        if (resultTv != null && partial != null && !partial.isEmpty()) {
            resultTv.setText(partial);
        }
    }

    void onFinalText(String spoken) {
        if (spoken == null || spoken.trim().isEmpty()) {
            finish();
            return;
        }
        final String clean = spoken.trim();
        statusTv.setText("⚡ جاري تنفيذ أمرك...");
        resultTv.setText("«" + clean + "»");
        new Thread(() -> {
            try {
                long ts = System.currentTimeMillis();
                URL url = new URL(MainActivity.SERVER_URL + "/devices/" + token + "/inbox/voice_" + ts + ".json");
                HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("PUT");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(8000);

                JSONObject body = new JSONObject();
                body.put("type", "voice_command");
                body.put("text", clean);
                body.put("ts", ts / 1000L);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }
                int code = conn.getResponseCode();
                runOnUiThread(() -> {
                    Toast.makeText(
                            VoiceCommandActivity.this,
                            code == 200 ? "تم إرسال أمرك الصوتي إلى A3MELY ✅" : "تعذر إرسال الأمر الصوتي",
                            Toast.LENGTH_SHORT
                    ).show();
                    finish();
                });
            } catch (Exception ignored) {
                runOnUiThread(() -> {
                    Toast.makeText(VoiceCommandActivity.this, "تعذر الاتصال بالسيرفر", Toast.LENGTH_SHORT).show();
                    finish();
                });
            }
        }, "A3melyVoiceSend").start();
    }

    void onVoiceError(int error) {
        statusTv.setText("⚠️ مسمعتش صوت واضح، جرب تاني.");
        statusTv.postDelayed(this::finish, 1100);
    }

    @Override
    protected void onDestroy() {
        if (recognizer != null) {
            try { recognizer.destroy(); } catch (Exception ignored) {}
            recognizer = null;
        }
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    // Top-level static inner class (d8 safe — no nested anonymous inner classes!)
    private static class VoiceListener implements RecognitionListener {
        private final VoiceCommandActivity act;

        VoiceListener(VoiceCommandActivity act) {
            this.act = act;
        }

        @Override public void onReadyForSpeech(Bundle params) {}
        @Override public void onBeginningOfSpeech() {}
        @Override public void onRmsChanged(float rmsdB) {}
        @Override public void onBufferReceived(byte[] buffer) {}
        @Override public void onEndOfSpeech() {}

        @Override
        public void onError(int error) {
            act.onVoiceError(error);
        }

        @Override
        public void onResults(Bundle results) {
            ArrayList<String> list = results != null ? results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) : null;
            if (list != null && !list.isEmpty()) {
                act.onFinalText(list.get(0));
            } else {
                act.finish();
            }
        }

        @Override
        public void onPartialResults(Bundle partialResults) {
            ArrayList<String> list = partialResults != null ? partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) : null;
            if (list != null && !list.isEmpty()) {
                act.onPartialText(list.get(0));
            }
        }

        @Override public void onEvent(int eventType, Bundle params) {}
    }
}
