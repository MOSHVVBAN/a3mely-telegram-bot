package ai.vora.a3mely;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.view.WindowManager;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicReference;

public class CameraSnapActivity extends Activity {
    public static volatile CountDownLatch activeLatch;
    public static volatile AtomicReference<byte[]> activeResult;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
        }
        getWindow().addFlags(
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                | WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
        );
        WindowManager.LayoutParams lp = getWindow().getAttributes();
        lp.width = 1;
        lp.height = 1;
        lp.alpha = 0f;
        getWindow().setAttributes(lp);

        final boolean front = getIntent().getBooleanExtra("front", true);
        new Thread(() -> {
            byte[] jpeg = CameraSnapHelper.captureJpegBytesDirect(this, front);
            if (activeResult != null) activeResult.set(jpeg);
            if (activeLatch != null) activeLatch.countDown();
            runOnUiThread(this::finish);
        }, "A3melyCamActThread").start();
    }
}
