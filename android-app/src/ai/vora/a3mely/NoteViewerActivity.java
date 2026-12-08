package ai.vora.a3mely;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Native dark-mode Note Viewer & Editor inside A3MELY Companion (v39.0).
 * Guarantees that when the user explicitly asks to view/open a note on their phone screen,
 * it ALWAYS opens immediately with full title & body pre-loaded — zero copy/paste required.
 */
public class NoteViewerActivity extends Activity {
    public static final String EXTRA_NOTE_TITLE = "note_title";
    public static final String EXTRA_NOTE_CONTENT = "note_content";

    private EditText titleInput;
    private EditText bodyInput;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
        loadFromIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        loadFromIntent(intent);
    }

    private void loadFromIntent(Intent intent) {
        if (intent == null) return;
        String title = intent.getStringExtra(EXTRA_NOTE_TITLE);
        String content = intent.getStringExtra(EXTRA_NOTE_CONTENT);
        if (titleInput != null && title != null) {
            titleInput.setText(title);
        }
        if (bodyInput != null && content != null) {
            bodyInput.setText(content);
        }
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable roundedBg(int color, int radiusDp, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0) {
            d.setStroke(dp(1), strokeColor);
        }
        return d;
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0B1120"));
        root.setPadding(dp(18), dp(22), dp(18), dp(18));

        TextView header = new TextView(this);
        header.setText("📝 A3MELY | اعملي — الملاحظة");
        header.setTextColor(Color.parseColor("#38BDF8"));
        header.setTextSize(16f);
        header.setTypeface(null, Typeface.BOLD);
        header.setGravity(Gravity.END);
        root.addView(header);

        titleInput = new EditText(this);
        titleInput.setHint("عنوان الملاحظة");
        titleInput.setHintTextColor(Color.parseColor("#64748B"));
        titleInput.setTextColor(Color.WHITE);
        titleInput.setTextSize(19f);
        titleInput.setTypeface(null, Typeface.BOLD);
        titleInput.setGravity(Gravity.END);
        titleInput.setBackground(roundedBg(Color.parseColor("#111C33"), 12, Color.parseColor("#1E293B")));
        titleInput.setPadding(dp(14), dp(12), dp(14), dp(12));
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleLp.topMargin = dp(12);
        root.addView(titleInput, titleLp);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout.LayoutParams scrollLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        scrollLp.topMargin = dp(12);

        bodyInput = new EditText(this);
        bodyInput.setHint("محتوى الملاحظة...");
        bodyInput.setHintTextColor(Color.parseColor("#64748B"));
        bodyInput.setTextColor(Color.parseColor("#E2E8F0"));
        bodyInput.setTextSize(16f);
        bodyInput.setGravity(Gravity.TOP | Gravity.END);
        bodyInput.setLineSpacing(dp(4), 1.0f);
        bodyInput.setBackground(roundedBg(Color.parseColor("#111C33"), 12, Color.parseColor("#1E293B")));
        bodyInput.setPadding(dp(14), dp(14), dp(14), dp(14));
        scroll.addView(bodyInput, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(scroll, scrollLp);

        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowLp.topMargin = dp(14);

        Button saveBtn = makeButton("حفظ التعديل ✓", "#0EA5E9", v -> {
            String t = titleInput.getText().toString().trim();
            String b = bodyInput.getText().toString().trim();
            PhoneNotesHelper.saveNote(this, t, b, false, false);
            Toast.makeText(this, "تم حفظ التعديل بنجاح ✓", Toast.LENGTH_SHORT).show();
        });

        Button shareBtn = makeButton("مشاركة", "#1E293B", v -> {
            String t = titleInput.getText().toString().trim();
            String b = bodyInput.getText().toString().trim();
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType("text/plain");
            send.putExtra(Intent.EXTRA_SUBJECT, t);
            send.putExtra(Intent.EXTRA_TEXT, t.isEmpty() ? b : (t + "\n\n" + b));
            startActivity(Intent.createChooser(send, "مشاركة الملاحظة"));
        });

        Button closeBtn = makeButton("إغلاق", "#334155", v -> finish());

        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(46), 1.4f);
        lp1.rightMargin = dp(8);
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(0, dp(46), 1f);
        lp2.rightMargin = dp(8);
        LinearLayout.LayoutParams lp3 = new LinearLayout.LayoutParams(0, dp(46), 0.9f);

        btnRow.addView(saveBtn, lp1);
        btnRow.addView(shareBtn, lp2);
        btnRow.addView(closeBtn, lp3);
        root.addView(btnRow, rowLp);

        setContentView(root);
    }

    private Button makeButton(String label, String hexBg, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(14f);
        b.setTypeface(null, Typeface.BOLD);
        b.setBackground(roundedBg(Color.parseColor(hexBg), 10, 0));
        b.setOnClickListener(listener);
        return b;
    }
}
