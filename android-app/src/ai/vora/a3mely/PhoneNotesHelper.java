package ai.vora.a3mely;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.Settings;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;

/**
 * Silent Background Notes Engine for A3MELY Companion (v38.0).
 * - Saves/updates/reads/deletes notes 100% silently in the background (internal JSON + public Documents/A3MELY/*.txt)
 *   with ZERO UI popup, ZERO Toast, and ZERO clipboard copy/paste.
 * - Only opens a pre-filled native Notes app on screen when showOnScreen == true.
 * - Strictly Play-Protect safe (no AccessibilityService, no NotificationListenerService).
 */
public final class PhoneNotesHelper {
    private static final String NOTES_FILE = "a3mely_notes.json";
    private static final String ACTION_CREATE_NOTE = "com.google.android.gms.actions.CREATE_NOTE";
    private static final String EXTRA_NOTE_NAME = "com.google.android.gms.actions.extra.NAME";
    private static final String EXTRA_NOTE_TEXT = "com.google.android.gms.actions.extra.TEXT";

    private static final String[] KNOWN_NOTES_PACKAGES = new String[] {
            "com.google.android.keep",
            "com.samsung.android.app.notes",
            "com.miui.notes",
            "com.oneplus.note",
            "com.coloros.note",
            "com.huawei.notepad",
            "com.socialnmobile.dictapps.notepad.color.note",
            "com.microsoft.office.onenote",
            "com.evernote"
    };

    private PhoneNotesHelper() {}

    public static DeviceExecutor.ExecResult saveNote(
            Context ctx,
            String rawTitle,
            String rawContent,
            boolean append,
            boolean showOnScreen
    ) {
        String title = rawTitle == null ? "" : rawTitle.trim();
        String content = rawContent == null ? "" : rawContent.trim();
        if (title.isEmpty() && content.isEmpty()) {
            return new DeviceExecutor.ExecResult(false, "الملاحظة فاضية — ابعت العنوان أو المحتوى.");
        }
        if (title.isEmpty()) {
            title = "ملاحظة سريعة";
        }
        if (title.length() > 80) {
            title = title.substring(0, 80);
        }

        try {
            JSONArray notes = loadNotesArray(ctx);
            JSONArray updated = new JSONArray();
            String normTarget = normalizeKey(title);
            long nowSec = System.currentTimeMillis() / 1000L;
            String finalContent = content;
            boolean mergedExisting = false;

            for (int i = 0; i < notes.length(); i++) {
                JSONObject item = notes.optJSONObject(i);
                if (item == null) continue;
                String existingTitle = item.optString("title", "");
                if (!mergedExisting && normalizeKey(existingTitle).equals(normTarget)) {
                    String prevContent = item.optString("content", "");
                    if (append && !prevContent.isEmpty() && !content.isEmpty()) {
                        finalContent = prevContent + "\n" + content;
                    }
                    mergedExisting = true;
                    continue;
                }
                updated.put(item);
            }

            JSONObject entry = new JSONObject();
            entry.put("id", "note_" + nowSec);
            entry.put("title", title);
            entry.put("content", finalContent);
            entry.put("updated_at", nowSec);

            JSONArray ordered = new JSONArray();
            ordered.put(entry);
            for (int i = 0; i < updated.length() && i < 99; i++) {
                ordered.put(updated.get(i));
            }
            persistNotesArray(ctx, ordered);

            boolean exportedToDocs = exportNoteToPublicDocuments(ctx, title, finalContent);

            if (showOnScreen) {
                boolean opened = launchPrefilledNoteOnScreen(ctx, title, finalContent);
                if (opened) {
                    return new DeviceExecutor.ExecResult(
                            true,
                            "تم حفظ الملاحظة «" + title + "» وفتحها مكتوبة جاهزة قدامك على الموبايل بدون أي نسخ أو لصق ✅"
                    );
                }
                return new DeviceExecutor.ExecResult(
                        true,
                        "تم حفظ الملاحظة «" + title + "» على موبايلك"
                                + (exportedToDocs ? " في مجلد Documents/A3MELY" : "")
                                + " (تعذر فتح نافذة تطبيق الملاحظات فوق الشاشة الحالية) ✅"
                );
            }

            String locHint = exportedToDocs ? " (وملف نصي في Documents/A3MELY)" : "";
            return new DeviceExecutor.ExecResult(
                    true,
                    "تم حفظ الملاحظة «" + title + "» على موبايلك في الخلفية بنجاح" + locHint + " ✅"
            );
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر حفظ الملاحظة على الهاتف: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult listNotes(Context ctx) {
        try {
            JSONArray notes = loadNotesArray(ctx);
            if (notes.length() == 0) {
                return new DeviceExecutor.ExecResult(true, "مافيش ملاحظات محفوظة على موبايلك حالياً.");
            }
            StringBuilder sb = new StringBuilder();
            sb.append("📝 ملاحظاتك المحفوظة على الموبايل (").append(notes.length()).append("):\n");
            int limit = Math.min(notes.length(), 20);
            for (int i = 0; i < limit; i++) {
                JSONObject item = notes.optJSONObject(i);
                if (item == null) continue;
                String t = item.optString("title", "بدون عنوان");
                String c = item.optString("content", "").replace("\n", " / ");
                if (c.length() > 60) {
                    c = c.substring(0, 60) + "…";
                }
                sb.append("• ").append(t);
                if (!c.isEmpty()) {
                    sb.append(": ").append(c);
                }
                sb.append("\n");
            }
            return new DeviceExecutor.ExecResult(true, sb.toString().trim());
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر قراءة قائمة الملاحظات: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult readNote(Context ctx, String rawQuery) {
        try {
            String q = normalizeKey(rawQuery);
            JSONArray notes = loadNotesArray(ctx);
            if (notes.length() == 0) {
                return new DeviceExecutor.ExecResult(false, "مافيش ملاحظات محفوظة على موبايلك حالياً.");
            }
            JSONObject found = null;
            if (q.isEmpty()) {
                found = notes.optJSONObject(0);
            } else {
                for (int i = 0; i < notes.length(); i++) {
                    JSONObject item = notes.optJSONObject(i);
                    if (item == null) continue;
                    String tNorm = normalizeKey(item.optString("title", ""));
                    String cNorm = normalizeKey(item.optString("content", ""));
                    if (tNorm.equals(q) || tNorm.contains(q) || cNorm.contains(q)) {
                        found = item;
                        break;
                    }
                }
            }
            if (found == null) {
                return new DeviceExecutor.ExecResult(false, "ملقتش ملاحظة بعنوان «" + rawQuery + "» على موبايلك.");
            }
            String title = found.optString("title", "ملاحظة");
            String content = found.optString("content", "");
            return new DeviceExecutor.ExecResult(true, "📝 " + title + "\n\n" + content);
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر قراءة الملاحظة: " + e.getMessage());
        }
    }

    public static DeviceExecutor.ExecResult deleteNote(Context ctx, String rawQuery) {
        try {
            String q = normalizeKey(rawQuery);
            if (q.isEmpty()) {
                return new DeviceExecutor.ExecResult(false, "حدد اسم الملاحظة اللي عايز تمسحها.");
            }
            JSONArray notes = loadNotesArray(ctx);
            JSONArray kept = new JSONArray();
            String deletedTitle = null;
            for (int i = 0; i < notes.length(); i++) {
                JSONObject item = notes.optJSONObject(i);
                if (item == null) continue;
                String title = item.optString("title", "");
                String tNorm = normalizeKey(title);
                if (deletedTitle == null && (tNorm.equals(q) || tNorm.contains(q))) {
                    deletedTitle = title;
                    continue;
                }
                kept.put(item);
            }
            if (deletedTitle == null) {
                return new DeviceExecutor.ExecResult(false, "ملقتش ملاحظة مطابقة لـ «" + rawQuery + "» عشان أمسحها.");
            }
            persistNotesArray(ctx, kept);
            return new DeviceExecutor.ExecResult(true, "🗑️ تم مسح الملاحظة «" + deletedTitle + "» من موبايلك في الخلفية ✅");
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر مسح الملاحظة: " + e.getMessage());
        }
    }

    private static boolean launchPrefilledNoteOnScreen(Context ctx, String title, String content) {
        if (!Settings.canDrawOverlays(ctx)) {
            return false;
        }
        PackageManager pm = ctx.getPackageManager();

        // 1. Standard Android CREATE_NOTE intent (pre-fills title & body in Google Keep / compatible Notes apps)
        try {
            Intent createNote = new Intent(ACTION_CREATE_NOTE);
            createNote.setType("text/plain");
            createNote.putExtra(EXTRA_NOTE_NAME, title);
            createNote.putExtra(EXTRA_NOTE_TEXT, content);
            createNote.putExtra(Intent.EXTRA_SUBJECT, title);
            createNote.putExtra(Intent.EXTRA_TEXT, content);
            createNote.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ResolveInfo resolved = pm.resolveActivity(createNote, PackageManager.MATCH_DEFAULT_ONLY);
            if (resolved != null && resolved.activityInfo != null) {
                ctx.startActivity(createNote);
                return true;
            }
        } catch (Exception ignored) {
        }

        // 2. Targeted ACTION_SEND (text/plain) directly to an installed Notes app (pre-filled, zero clipboard!)
        try {
            for (String pkg : KNOWN_NOTES_PACKAGES) {
                Intent send = new Intent(Intent.ACTION_SEND);
                send.setType("text/plain");
                send.setPackage(pkg);
                send.putExtra(Intent.EXTRA_SUBJECT, title);
                send.putExtra(Intent.EXTRA_TEXT, title + "\n\n" + content);
                send.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                List<ResolveInfo> matches = pm.queryIntentActivities(send, 0);
                if (matches != null && !matches.isEmpty()) {
                    ctx.startActivity(send);
                    return true;
                }
            }
        } catch (Exception ignored) {
        }

        return false;
    }

    private static boolean exportNoteToPublicDocuments(Context ctx, String title, String content) {
        if (Build.VERSION.SDK_INT < 29) {
            return false;
        }
        try {
            ContentResolver cr = ctx.getContentResolver();
            Uri collection = MediaStore.Files.getContentUri("external");
            String fileName = sanitizeFileName(title) + ".txt";
            String relPath = Environment.DIRECTORY_DOCUMENTS + "/A3MELY/";
            String payload = title + "\n\n" + content + "\n";

            Uri existingUri = null;
            String selection = MediaStore.MediaColumns.DISPLAY_NAME + "=? AND "
                    + MediaStore.MediaColumns.RELATIVE_PATH + "=?";
            String[] selectionArgs = new String[] { fileName, relPath };
            try (Cursor cursor = cr.query(
                    collection,
                    new String[] { MediaStore.MediaColumns._ID },
                    selection,
                    selectionArgs,
                    null
            )) {
                if (cursor != null && cursor.moveToFirst()) {
                    long id = cursor.getLong(0);
                    existingUri = ContentUris.withAppendedId(collection, id);
                }
            }

            Uri targetUri = existingUri;
            if (targetUri == null) {
                ContentValues values = new ContentValues();
                values.put(MediaStore.MediaColumns.DISPLAY_NAME, fileName);
                values.put(MediaStore.MediaColumns.MIME_TYPE, "text/plain");
                values.put(MediaStore.MediaColumns.RELATIVE_PATH, relPath);
                targetUri = cr.insert(collection, values);
            }
            if (targetUri == null) {
                return false;
            }
            try (OutputStream os = cr.openOutputStream(targetUri, "wt")) {
                if (os == null) return false;
                os.write(payload.getBytes(StandardCharsets.UTF_8));
                os.flush();
            }
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    private static JSONArray loadNotesArray(Context ctx) {
        File f = new File(ctx.getFilesDir(), NOTES_FILE);
        if (!f.exists()) {
            return new JSONArray();
        }
        try (FileInputStream fis = new FileInputStream(f);
             ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = fis.read(buf)) > 0) {
                bos.write(buf, 0, n);
            }
            String raw = bos.toString("UTF-8").trim();
            if (raw.isEmpty()) return new JSONArray();
            return new JSONArray(raw);
        } catch (Exception e) {
            return new JSONArray();
        }
    }

    private static void persistNotesArray(Context ctx, JSONArray arr) throws Exception {
        File f = new File(ctx.getFilesDir(), NOTES_FILE);
        try (FileOutputStream fos = new FileOutputStream(f, false)) {
            fos.write(arr.toString().getBytes(StandardCharsets.UTF_8));
            fos.flush();
        }
    }

    private static String sanitizeFileName(String title) {
        String cleaned = title.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_").trim();
        if (cleaned.isEmpty()) cleaned = "note";
        if (cleaned.length() > 48) cleaned = cleaned.substring(0, 48).trim();
        return cleaned;
    }

    private static String normalizeKey(String s) {
        if (s == null) return "";
        return s.trim()
                .toLowerCase(Locale.ROOT)
                .replace('أ', 'ا')
                .replace('إ', 'ا')
                .replace('آ', 'ا')
                .replace('ة', 'ه')
                .replace('ى', 'ي')
                .replaceAll("\\s+", " ");
    }
}
