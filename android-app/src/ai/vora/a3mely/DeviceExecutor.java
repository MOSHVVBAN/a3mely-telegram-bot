package ai.vora.a3mely;

import android.content.Context;
import android.content.Intent;
import android.hardware.camera2.CameraManager;
import android.media.AudioManager;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.AlarmClock;
import android.provider.MediaStore;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;

import org.json.JSONObject;
import java.util.Locale;

public class DeviceExecutor {
    public static class ExecResult {
        public final boolean ok;
        public final String message;
        public ExecResult(boolean ok, String message) {
            this.ok = ok;
            this.message = message;
        }
    }

    private final Context ctx;
    private TextToSpeech tts;
    private volatile boolean ttsReady = false;

    public DeviceExecutor(Context context) {
        this.ctx = context;
        new Handler(Looper.getMainLooper()).post(() -> {
            tts = new TextToSpeech(ctx, status -> {
                if (status == TextToSpeech.SUCCESS) {
                    int res = tts.setLanguage(new Locale("ar"));
                    if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) {
                        tts.setLanguage(Locale.US);
                    }
                    ttsReady = true;
                }
            });
        });
    }

    public ExecResult execute(String action, JSONObject params) {
        try {
            switch (action) {
                case "set_alarm":
                    return setNativeAlarm(params);
                case "set_timer":
                    return setNativeTimer(params);
                case "flashlight":
                    return setFlashlight(params.optBoolean("on", true));
                case "ringer":
                    return setRinger(params.optString("mode", "normal"), params.optBoolean("max_volume", false));
                case "find_phone":
                    return ringFindPhone();
                case "status":
                    return getPhoneStatus();
                case "open_app":
                    return openApp(params.optString("package", ""), params.optString("label", ""));
                case "dial":
                    return dialNumber(params.optString("phone", ""));
                case "intent_action":
                    return runIntentAction(
                            params.optString("type", ""),
                            params.optString("target", ""),
                            params.optString("text", "")
                    );
                case "tts":
                    return speakOutLoud(params.optString("text", ""));
                default:
                    return new ExecResult(false, "أمر غير معروف: " + action);
            }
        } catch (Exception e) {
            return new ExecResult(false, "تعذر التنفيذ على الموبايل (تأكد من تفعيل الصلاحيات في التطبيق): " + e.getMessage());
        }
    }

    private ExecResult setNativeAlarm(JSONObject p) {
        int hour = p.optInt("hour", 8);
        int minute = p.optInt("minute", 0);
        String msg = p.optString("message", "منبه A3MELY");
        Intent i = new Intent(AlarmClock.ACTION_SET_ALARM)
                .putExtra(AlarmClock.EXTRA_HOUR, hour)
                .putExtra(AlarmClock.EXTRA_MINUTES, minute)
                .putExtra(AlarmClock.EXTRA_MESSAGE, msg)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
        return new ExecResult(true, String.format(Locale.US, "اتظبط منبه الساعة الأصلي على %02d:%02d (%s) ⏰", hour, minute, msg));
    }

    private ExecResult setNativeTimer(JSONObject p) {
        int secs = p.optInt("seconds", 60);
        String msg = p.optString("message", "مؤقت A3MELY");
        Intent i = new Intent(AlarmClock.ACTION_SET_TIMER)
                .putExtra(AlarmClock.EXTRA_LENGTH, secs)
                .putExtra(AlarmClock.EXTRA_MESSAGE, msg)
                .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
        return new ExecResult(true, "شغلت مؤقت الساعة الأصلي لمدة " + secs + " ثانية ⏳");
    }

    private ExecResult setFlashlight(boolean on) throws Exception {
        CameraManager cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
        if (cm == null || cm.getCameraIdList().length == 0) {
            return new ExecResult(false, "الموبايل مفيهوش فلاش متاح");
        }
        cm.setTorchMode(cm.getCameraIdList()[0], on);
        return new ExecResult(true, on ? "فتحت كشاف الموبايل فوراً ✅" : "قفلت كشاف الموبايل ✅");
    }

    private ExecResult setRinger(String mode, boolean maxVol) {
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return new ExecResult(false, "تعذر الوصول للصوت");
        if ("silent".equals(mode)) {
            am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
            return new ExecResult(true, "حولت الموبايل للوضع الصامت 🔇");
        } else if ("vibrate".equals(mode)) {
            am.setRingerMode(AudioManager.RINGER_MODE_VIBRATE);
            return new ExecResult(true, "حولت الموبايل لوضع الاهتزاز 📳");
        } else {
            am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
            if (maxVol) {
                am.setStreamVolume(AudioManager.STREAM_RING, am.getStreamMaxVolume(AudioManager.STREAM_RING), 0);
                am.setStreamVolume(AudioManager.STREAM_MUSIC, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC), 0);
            }
            return new ExecResult(true, "فتحت صوت الموبايل وعليته ع الآخر 🔊");
        }
    }

    private ExecResult ringFindPhone() {
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0);
            am.setStreamVolume(AudioManager.STREAM_RING, am.getStreamMaxVolume(AudioManager.STREAM_RING), 0);
        }
        Uri alarmUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
        if (alarmUri == null) alarmUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
        final Ringtone r = RingtoneManager.getRingtone(ctx, alarmUri);
        if (r != null) {
            r.play();
            new Handler(Looper.getMainLooper()).postDelayed(r::stop, 12000);
        }
        Vibrator vib = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
        if (vib != null) {
            vib.vibrate(VibrationEffect.createWaveform(new long[]{0, 600, 300, 600, 300, 800}, -1));
        }
        return new ExecResult(true, "موبايلك بيرن بأعلى صوت وبيهتز دلوقتي لمدة 12 ثانية! 🔔");
    }

    private ExecResult getPhoneStatus() {
        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        int bat = bm != null ? bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) : -1;
        boolean charging = bm != null && bm.isCharging();
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        String ringer = "عام 🔊";
        if (am != null) {
            if (am.getRingerMode() == AudioManager.RINGER_MODE_SILENT) ringer = "صامت 🔇";
            else if (am.getRingerMode() == AudioManager.RINGER_MODE_VIBRATE) ringer = "هزاز 📳";
        }
        String info = "الجهاز: " + Build.MANUFACTURER + " " + Build.MODEL
                + "\nالبطارية: " + bat + "%" + (charging ? " (بيشحن ⚡)" : "")
                + "\nوضع الصوت: " + ringer;
        return new ExecResult(true, info);
    }

    private ExecResult openApp(String pkg, String label) {
        Intent i;
        if ("ST_CAMERA".equals(pkg)) {
            i = new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA);
        } else if ("ST_SETTINGS".equals(pkg)) {
            i = new Intent(Settings.ACTION_SETTINGS);
        } else {
            i = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
        }
        if (i == null) {
            return new ExecResult(false, "التطبيق (" + (label.isEmpty() ? pkg : label) + ") مش متثبت على الموبايل");
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
        return new ExecResult(true, "فتحت «" + (label.isEmpty() ? pkg : label) + "» على موبايلك فوراً 🚀");
    }

    private ExecResult dialNumber(String phone) {
        Intent i = new Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(phone)))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
        return new ExecResult(true, "فتحت شاشة الاتصال بالرقم " + phone + " على الموبايل 📞");
    }

    private ExecResult runIntentAction(String type, String target, String extraText) {
        Intent i;
        if ("youtube".equals(type)) {
            i = new Intent(Intent.ACTION_SEARCH);
            i.setPackage("com.google.android.youtube");
            i.putExtra("query", target);
            if (i.resolveActivity(ctx.getPackageManager()) == null) {
                i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=" + Uri.encode(target)));
            }
        } else if ("maps".equals(type)) {
            i = new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(target)));
        } else if ("dial".equals(type)) {
            return dialNumber(target);
        } else if ("whatsapp".equals(type)) {
            String cleanPhone = target.replaceAll("[^0-9+]", "");
            if (cleanPhone.startsWith("01") && cleanPhone.length() == 11) cleanPhone = "2" + cleanPhone;
            String url = "https://api.whatsapp.com/send?phone=" + cleanPhone + "&text=" + Uri.encode(extraText);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        } else {
            String url = target.startsWith("http") ? target : ("https://" + target);
            i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
        return new ExecResult(true, "نفذت الأمر وفتحت «" + target + "» على الموبايل ✅");
    }

    private ExecResult speakOutLoud(String text) {
        if (!ttsReady || tts == null || text.isEmpty()) {
            return new ExecResult(false, "محرك النطق لسه بيجهز على الموبايل، جرب بعد ثواني");
        }
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            int max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            if (am.getStreamVolume(AudioManager.STREAM_MUSIC) < max / 2) {
                am.setStreamVolume(AudioManager.STREAM_MUSIC, (max * 3) / 4, 0);
            }
        }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "a3mely_tts");
        return new ExecResult(true, "الموبايل نطق الجملة بصوت عالي! 🔊");
    }

    public void shutdown() {
        if (tts != null) tts.shutdown();
    }
}
