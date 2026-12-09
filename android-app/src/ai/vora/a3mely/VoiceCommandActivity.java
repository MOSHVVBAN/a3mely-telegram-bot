package ai.vora.a3mely;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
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
 * Quiet, Modern On-Device Voice Command overlay (v42.0).
 * - Uses Android's built-in SpeechRecognizer ($0) while silencing the loud start/stop
 *   system earcon beeps (temporarily muting system/music/notification streams only if
 *   unmuted, and always restoring cleanly in onDestroy).
 * - Clean vector mic badge + soft haptic feedback, zero emojis in header.
 */
public class VoiceCommandActivity extends Activity {
    private static final int REQ_MIC = 204;
    private static final int[] EARCON_STREAMS = new int[] {
            AudioManager.STREAM_MUSIC,
            AudioManager.STREAM_SYSTEM,
            AudioManager.STREAM_NOTIFICATION
    };

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final boolean[] mutedByUs = new boolean[EARCON_STREAMS.length];
    private final Runnable unmuteRunnable = this::restoreMutedStreams;

    private SpeechRecognizer recognizer;
    private AudioManager audioManager;
    private View rootBackdrop;
    private TextView statusTv;
    private TextView resultTv;
    private String token = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
        if (token.isEmpty()) {
            Toast.makeText(this, "اربط تطبيق اعملي أولاً من /phone", Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        audioManager = (AudioManager) getSystemService(AUDIO_SERVICE);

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
        backdrop.setBackgroundColor(Color.parseColor("#990B1220"));
        backdrop.setPadding(dp(16), dp(24), dp(16), dp(26));
        backdrop.setOnClickListener(v -> finish());
        rootBackdrop = backdrop;

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#0F172A"));
        bg.setCornerRadius(dp(24));
        bg.setStroke(dp(1), Color.parseColor("#1E3A5F"));
        card.setBackground(bg);
        card.setPadding(dp(22), dp(22), dp(22), dp(16));
        card.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        card.setOnClickListener(v -> {}); // Prevent dismiss when tapping card itself

        // Sleek header with custom vector mic icon (zero emoji)
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER);

        SmallMicBadge micBadge = new SmallMicBadge(this);
        LinearLayout.LayoutParams badgeLp = new LinearLayout.LayoutParams(dp(34), dp(34));
        badgeLp.setMarginEnd(dp(10));
        header.addView(micBadge, badgeLp);

        TextView title = new TextView(this);
        title.setText("A3MELY | اعملي");
        title.setTextColor(Color.parseColor("#2DD4BF"));
        title.setTextSize(17);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        header.addView(title);
        card.addView(header);

        statusTv = new TextView(this);
        statusTv.setText("اتكلم دلوقتي...");
        statusTv.setTextColor(Color.parseColor("#F8FAFC"));
        statusTv.setTextSize(15);
        statusTv.setGravity(Gravity.CENTER);
        statusTv.setPadding(0, dp(12), 0, dp(6));
        card.addView(statusTv);

        resultTv = new TextView(this);
        resultTv.setText("");
        resultTv.setTextColor(Color.parseColor("#CBD5E1"));
        resultTv.setTextSize(14);
        resultTv.setGravity(Gravity.CENTER);
        resultTv.setPadding(0, dp(4), 0, dp(12));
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

    /**
     * Silences Android SpeechRecognizer's loud start/end system beep safely.
     * Tracks which streams were unmuted so user's existing mute preferences are never altered.
     */
    void silenceEarconBriefly(long durationMs) {
        if (audioManager == null) return;
        mainHandler.removeCallbacks(unmuteRunnable);
        for (int i = 0; i < EARCON_STREAMS.length; i++) {
            int stream = EARCON_STREAMS[i];
            try {
                if (!mutedByUs[i] && !audioManager.isStreamMute(stream)) {
                    audioManager.adjustStreamVolume(stream, AudioManager.ADJUST_MUTE, 0);
                    mutedByUs[i] = true;
                }
            } catch (Exception ignored) {
            }
        }
        mainHandler.postDelayed(unmuteRunnable, durationMs);
    }

    void restoreMutedStreams() {
        mainHandler.removeCallbacks(unmuteRunnable);
        if (audioManager == null) return;
        for (int i = 0; i < EARCON_STREAMS.length; i++) {
            if (mutedByUs[i]) {
                try {
                    audioManager.adjustStreamVolume(EARCON_STREAMS[i], AudioManager.ADJUST_UNMUTE, 0);
                } catch (Exception ignored) {
                }
                mutedByUs[i] = false;
            }
        }
    }

    private void startListening() {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Toast.makeText(this, "التعرف الصوتي غير متاح على هذا الجهاز", Toast.LENGTH_SHORT).show();
            finish();
            return;
        }
        // Mute the loud Android start-listening beep and give a gentle silent haptic cue instead
        silenceEarconBriefly(600L);
        if (rootBackdrop != null) {
            try { rootBackdrop.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP); } catch (Exception ignored) {}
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
        restoreMutedStreams();
        if (spoken == null || spoken.trim().isEmpty()) {
            finish();
            return;
        }
        final String clean = spoken.trim();
        statusTv.setText("جاري تنفيذ أمرك...");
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
                            code == 200 ? "تم إرسال أمرك إلى اعملي ✅" : "تعذر إرسال الأمر الصوتي",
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
        restoreMutedStreams();
        statusTv.setText("مسمعتش صوت واضح، جرب تاني.");
        statusTv.postDelayed(this::finish, 950);
    }

    @Override
    protected void onDestroy() {
        if (recognizer != null) {
            try { recognizer.destroy(); } catch (Exception ignored) {}
            recognizer = null;
        }
        restoreMutedStreams();
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    // Compact vector mic badge for the dark bottom-sheet header (d8-safe)
    private static class SmallMicBadge extends View {
        private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF cap = new RectF();
        private final RectF arc = new RectF();

        SmallMicBadge(Context ctx) {
            super(ctx);
            bgPaint.setColor(Color.parseColor("#134E4A"));
            fillPaint.setColor(Color.parseColor("#F8FAFC"));
            strokePaint.setStyle(Paint.Style.STROKE);
            strokePaint.setStrokeCap(Paint.Cap.ROUND);
            strokePaint.setColor(Color.parseColor("#2DD4BF"));
        }

        @Override
        protected void onDraw(Canvas c) {
            float w = getWidth();
            float h = getHeight();
            float cx = w * 0.5f;
            float cy = h * 0.5f;
            c.drawCircle(cx, cy, Math.min(cx, cy), bgPaint);

            float capW = w * 0.20f;
            float capH = h * 0.30f;
            float top = cy - h * 0.24f;
            cap.set(cx - capW * 0.5f, top, cx + capW * 0.5f, top + capH);
            c.drawRoundRect(cap, capW * 0.5f, capW * 0.5f, fillPaint);

            float arcW = w * 0.36f;
            float arcH = h * 0.30f;
            arc.set(cx - arcW * 0.5f, cy - h * 0.14f, cx + arcW * 0.5f, cy - h * 0.14f + arcH);
            strokePaint.setStrokeWidth(Math.max(2f, w * 0.06f));
            c.drawArc(arc, 15f, 150f, false, strokePaint);
            c.drawLine(cx, arc.bottom, cx, arc.bottom + h * 0.10f, strokePaint);
        }
    }

    // Top-level static inner class (d8 safe — no nested anonymous inner classes!)
    private static class VoiceListener implements RecognitionListener {
        private final VoiceCommandActivity act;

        VoiceListener(VoiceCommandActivity act) {
            this.act = act;
        }

        @Override public void onReadyForSpeech(Bundle params) {}
        @Override public void onBeginningOfSpeech() {
            act.restoreMutedStreams();
        }
        @Override public void onRmsChanged(float rmsdB) {}
        @Override public void onBufferReceived(byte[] buffer) {}

        @Override
        public void onEndOfSpeech() {
            // Silence Android's loud end-of-speech chime too
            act.silenceEarconBriefly(450L);
        }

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
                act.restoreMutedStreams();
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
