package ai.vora.a3mely;

import android.app.admin.DeviceAdminReceiver;
import android.content.Context;
import android.content.Intent;
import android.widget.Toast;

public class A3melyDeviceAdminReceiver extends DeviceAdminReceiver {
    @Override
    public void onEnabled(Context context, Intent intent) {
        Toast.makeText(context, "تم تفعيل صلاحية قفل الشاشة ✓", Toast.LENGTH_SHORT).show();
    }

    @Override
    public void onDisabled(Context context, Intent intent) {
        Toast.makeText(context, "تم إيقاف صلاحية قفل الشاشة", Toast.LENGTH_SHORT).show();
    }

    @Override
    public void onPasswordFailed(Context context, Intent intent) {
        boolean armed = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
                .getBoolean(AntiTheftHelper.KEY_ARMED, false);
        if (armed) {
            PendingResult pr = goAsync();
            AntiTheftHelper.triggerSecurityAlert(context, "محاولة فتح شاشة بكلمة سر خاطئة! 🔐", pr);
        }
    }
}
