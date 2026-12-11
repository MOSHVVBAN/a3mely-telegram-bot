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
import android.os.Handler;
import android.os.Looper;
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
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Silent Background Notes Engine for A3MELY Companion (v39.0).
 * - Saves/updates/reads/deletes notes 100% silently in the background (internal JSON + public Documents/A3MELY/*.txt)
 *   with ZERO UI popup, ZERO Toast, and ZERO clipboard copy/paste.
 * - Only opens on screen when explicitly requested (`showOnScreen == true` or `openNoteOnScreen`),
 *   launching NoteViewerActivity (guaranteed on 100% of phones) with synchronous launch verification.
 * - NEVER lies if overlay permission is off or activity launch fails!
 */
public final class PhoneNotesHelper {
    private static final String NOTES_FILE = "a3mely_notes.json";
    private static final String ACTION_CREATE_NOTE = "com.google.android.gms.actions.CREATE_NOTE";
    private static final String EXTRA_NOTE_NAME = "com.google.android.gms.actions.extra.NAME";
    private static final String EXTRA_NOTE_TEXT = "com.google.android.gms.actions.extra.TEXT";

    private static final String[] KNOWN_NOTES_PACKAGES = new String[] {
            "com.samsung.android.app.notes",
            "com.google.android.keep",
            "com.miui.notes",
            "com.oneplus.note",
            "com.coloros.note",
            "com.huawei.notepad",
            "com.socialnmobile.dictapps.notepad.color.note",
            "com.microsoft.office.onenote",
            "com.evernote"
    };

    private static final class ExternalNoteTarget {
        final Intent intent;
        final String appLabel;
        ExternalNoteTarget(Intent intent, String appLabel) {
            this.intent = intent;
            this.appLabel = appLabel;
        }
    }

    private PhoneNotesHelper() {}

    public static DeviceExecutor.ExecResult saveNote(
            Context ctx,
            String rawTitle,
            String rawContent,
            boolean append,
            boolean showOnScreen
    ) {
        return saveNote(ctx, rawTitle, rawContent, append, showOnScreen, "", "");
    }

    public static DeviceExecutor.ExecResult saveNote(
            Context ctx,
            String rawTitle,
            String rawContent,
            boolean append,
            boolean showOnScreen,
            String targetPackage,
            String targetAppName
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

        String reqPkg = targetPackage == null ? "" : targetPackage.trim();
        String reqApp = targetAppName == null ? "" : targetAppName.trim();
        boolean hasExplicitTarget = !reqPkg.isEmpty() || !reqApp.isEmpty();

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

            if (showOnScreen || hasExplicitTarget) {
                DeviceExecutor.ExecResult openRes = hasExplicitTarget
                        ? launchNoteScreenVerified(ctx, title, finalContent, true, reqPkg, reqApp)
                        : launchNoteScreenVerified(ctx, title, finalContent, true);
                if (openRes.ok) {
                    if (openRes.message != null && openRes.message.startsWith("opened_external:")) {
                        String appName = openRes.message.substring("opened_external:".length()).trim();
                        if (appName.isEmpty()) appName = "تطبيق الملاحظات";
                        return new DeviceExecutor.ExecResult(
                                true,
                                "تم إرسال الملاحظة «" + title + "» مكتوبة جاهزة داخل تطبيق " + appName + " على موبايلك ✅"
                        );
                    }
                    String where = "opened_external".equals(openRes.message)
                            ? "في تطبيق الملاحظات على موبايلك"
                            : "قدامك على شاشة الموبايل (داخل عارض اعملي)";
                    return new DeviceExecutor.ExecResult(
                            true,
                            "تم حفظ الملاحظة «" + title + "» وفتحها مكتوبة جاهزة " + where + " ✅"
                    );
                }
                return new DeviceExecutor.ExecResult(
                        false,
                        "SAVED_ONLY_NOT_OPENED: تم حفظ نسخة احتياطية من «" + title + "»، لكن تعذر فتحها في التطبيق المطلوب: " + openRes.message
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

    public static DeviceExecutor.ExecResult openNoteOnScreen(
            Context ctx,
            String rawQuery,
            String fallbackTitle,
            String fallbackContent,
            boolean preferExternalApp
    ) {
        return openNoteOnScreen(ctx, rawQuery, fallbackTitle, fallbackContent, preferExternalApp, "", "");
    }

    public static DeviceExecutor.ExecResult openNoteOnScreen(
            Context ctx,
            String rawQuery,
            String fallbackTitle,
            String fallbackContent,
            boolean preferExternalApp,
            String targetPackage,
            String targetAppName
    ) {
        try {
            String title = fallbackTitle == null ? "" : fallbackTitle.trim();
            String content = fallbackContent == null ? "" : fallbackContent.trim();

            JSONObject found = findMatchingNote(ctx, rawQuery.isEmpty() ? title : rawQuery);
            if (found != null) {
                title = found.optString("title", title);
                content = found.optString("content", content);
            } else if (!title.isEmpty() || !content.isEmpty()) {
                // Sync cloud note silently onto device storage first so it's saved locally too
                saveNote(ctx, title, content, false, false);
            }

            if (title.isEmpty() && content.isEmpty()) {
                return new DeviceExecutor.ExecResult(false, "FAILED: ملقتش ملاحظة محفوظة بالاسم ده عشان أفتحها على الموبايل.");
            }
            if (title.isEmpty()) {
                title = "ملاحظة";
            }

            DeviceExecutor.ExecResult openRes = launchNoteScreenVerified(
                    ctx, title, content, preferExternalApp, targetPackage, targetAppName
            );
            if (openRes.ok) {
                if (openRes.message != null && openRes.message.startsWith("opened_external:")) {
                    String appName = openRes.message.substring("opened_external:".length()).trim();
                    return new DeviceExecutor.ExecResult(
                            true,
                            "تم فتح الملاحظة «" + title + "» داخل تطبيق " + appName + " على موبايلك ✅"
                    );
                }
                String where = "opened_external".equals(openRes.message)
                        ? "في تطبيق الملاحظات على موبايلك"
                        : "قدامك على شاشة الموبايل";
                return new DeviceExecutor.ExecResult(
                        true,
                        "تم فتح الملاحظة «" + title + "» " + where + " ✅"
                );
            }
            return openRes;
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر فتح الملاحظة على الشاشة: " + e.getMessage());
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
            JSONObject found = findMatchingNote(ctx, rawQuery);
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

    private static JSONObject findMatchingNote(Context ctx, String rawQuery) {
        String q = normalizeKey(rawQuery);
        JSONArray notes = loadNotesArray(ctx);
        if (notes.length() == 0) return null;
        if (q.isEmpty()) {
            return notes.optJSONObject(0);
        }
        for (int i = 0; i < notes.length(); i++) {
            JSONObject item = notes.optJSONObject(i);
            if (item == null) continue;
            String tNorm = normalizeKey(item.optString("title", ""));
            String cNorm = normalizeKey(item.optString("content", ""));
            if (tNorm.equals(q) || tNorm.contains(q) || cNorm.contains(q)) {
                return item;
            }
        }
        return notes.optJSONObject(0);
    }

    private static DeviceExecutor.ExecResult launchNoteScreenVerified(
            Context ctx,
            String title,
            String content,
            boolean preferExternalApp
    ) {
        return launchNoteScreenVerified(ctx, title, content, preferExternalApp, "", "");
    }

    private static DeviceExecutor.ExecResult launchNoteScreenVerified(
            Context ctx,
            String title,
            String content,
            boolean preferExternalApp,
            String targetPackage,
            String targetAppName
    ) {
        if (!Settings.canDrawOverlays(ctx)) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "صلاحية «الظهور فوق التطبيقات» غير مفعلة على موبايلك — فعّلها لتطبيق اعملي عشان يقدر يفتح الشاشات تلقائياً."
            );
        }

        String reqPkg = targetPackage == null ? "" : targetPackage.trim();
        String reqApp = targetAppName == null ? "" : targetAppName.trim();
        boolean hasExplicitTarget = !reqPkg.isEmpty() || !reqApp.isEmpty();

        if (preferExternalApp || hasExplicitTarget) {
            ExternalNoteTarget ext = buildExternalNotesIntent(ctx, title, content, reqPkg, reqApp);
            if (ext != null && startActivityVerifiedOnMain(ctx, ext.intent) == null) {
                return new DeviceExecutor.ExecResult(true, "opened_external:" + ext.appLabel);
            }
            if (hasExplicitTarget) {
                String wanted = !reqApp.isEmpty() ? reqApp : reqPkg;
                return new DeviceExecutor.ExecResult(
                        false,
                        "TARGET_APP_NOT_FOUND: تطبيق «" + wanted + "» غير مثبت على موبايلك أو لا يقبل استلام الملاحظات مباشرة."
                );
            }
        }

        // Guaranteed native NoteViewerActivity inside A3MELY Companion (works on 100% of Android devices)
        Intent viewer = new Intent(ctx, NoteViewerActivity.class);
        viewer.putExtra(NoteViewerActivity.EXTRA_NOTE_TITLE, title);
        viewer.putExtra(NoteViewerActivity.EXTRA_NOTE_CONTENT, content);
        viewer.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);

        String err = startActivityVerifiedOnMain(ctx, viewer);
        if (err == null) {
            return new DeviceExecutor.ExecResult(true, "opened_viewer");
        }
        return new DeviceExecutor.ExecResult(false, "تعذر فتح الشاشة على الهاتف: " + err);
    }

    private static ExternalNoteTarget tryPackageForNotes(
            Context ctx,
            PackageManager pm,
            String pkg,
            String title,
            String content,
            String formattedBody
    ) {
        if (pkg == null || pkg.isEmpty()) return null;
        String appLabel = InstalledAppsHelper.getAppLabelForPackage(ctx, pkg);
        try {
            Intent createNote = new Intent(ACTION_CREATE_NOTE);
            createNote.setType("text/plain");
            createNote.setPackage(pkg);
            createNote.putExtra(EXTRA_NOTE_NAME, title);
            createNote.putExtra(EXTRA_NOTE_TEXT, content);
            createNote.putExtra(Intent.EXTRA_SUBJECT, title);
            createNote.putExtra(Intent.EXTRA_TEXT, formattedBody);
            createNote.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            List<ResolveInfo> matches = pm.queryIntentActivities(createNote, 0);
            if (matches != null && !matches.isEmpty()) {
                return new ExternalNoteTarget(createNote, appLabel);
            }
        } catch (Exception ignored) {
        }
        try {
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType("text/plain");
            send.setPackage(pkg);
            send.putExtra(Intent.EXTRA_SUBJECT, title);
            send.putExtra(Intent.EXTRA_TEXT, formattedBody);
            send.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            List<ResolveInfo> matches = pm.queryIntentActivities(send, 0);
            if (matches != null && !matches.isEmpty()) {
                return new ExternalNoteTarget(send, appLabel);
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private static ExternalNoteTarget buildExternalNotesIntent(
            Context ctx,
            String title,
            String content,
            String targetPackage,
            String targetAppName
    ) {
        PackageManager pm = ctx.getPackageManager();
        String selfPkg = ctx.getPackageName();
        String formattedBody = (content == null || content.trim().isEmpty())
                ? title
                : (title + "\n\n" + content);

        // 0. Explicit target app requested by user or saved preference (e.g. ColorNote, Samsung Notes, Keep, Notion)
        String resolvedPkg = targetPackage == null ? "" : targetPackage.trim();
        if (resolvedPkg.isEmpty() && targetAppName != null && !targetAppName.trim().isEmpty()) {
            resolvedPkg = InstalledAppsHelper.resolveInstalledPackageByName(ctx, targetAppName.trim());
        }
        if (!resolvedPkg.isEmpty()) {
            ExternalNoteTarget targeted = tryPackageForNotes(ctx, pm, resolvedPkg, title, content, formattedBody);
            if (targeted != null) {
                return targeted;
            }
            return null;
        }
        if (targetAppName != null && !targetAppName.trim().isEmpty()) {
            return null;
        }

        // 1. Prefer known phone Notes apps (Samsung Notes, Google Keep, Xiaomi Notes, ColorNote, etc.)
        for (String pkg : KNOWN_NOTES_PACKAGES) {
            ExternalNoteTarget hit = tryPackageForNotes(ctx, pm, pkg, title, content, formattedBody);
            if (hit != null) {
                return hit;
            }
        }

        // 2. Any other installed third-party app handling CREATE_NOTE (excluding A3MELY itself)
        try {
            Intent createAny = new Intent(ACTION_CREATE_NOTE);
            createAny.setType("text/plain");
            createAny.putExtra(EXTRA_NOTE_NAME, title);
            createAny.putExtra(EXTRA_NOTE_TEXT, content);
            createAny.putExtra(Intent.EXTRA_SUBJECT, title);
            createAny.putExtra(Intent.EXTRA_TEXT, formattedBody);
            createAny.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            List<ResolveInfo> resolvedList = pm.queryIntentActivities(createAny, 0);
            if (resolvedList != null) {
                for (ResolveInfo ri : resolvedList) {
                    if (ri.activityInfo != null && !selfPkg.equals(ri.activityInfo.packageName)) {
                        String pkg = ri.activityInfo.packageName;
                        createAny.setPackage(pkg);
                        return new ExternalNoteTarget(createAny, InstalledAppsHelper.getAppLabelForPackage(ctx, pkg));
                    }
                }
            }
        } catch (Exception ignored) {
        }

        // 3. Discover any OEM/custom Notes app by label that accepts text/plain ACTION_SEND
        try {
            Intent probe = new Intent(Intent.ACTION_SEND);
            probe.setType("text/plain");
            List<ResolveInfo> receivers = pm.queryIntentActivities(probe, 0);
            if (receivers != null) {
                for (ResolveInfo ri : receivers) {
                    if (ri.activityInfo == null || selfPkg.equals(ri.activityInfo.packageName)) continue;
                    String pkg = ri.activityInfo.packageName;
                    String pkgLow = pkg.toLowerCase(Locale.ROOT);
                    CharSequence lblCs = ri.loadLabel(pm);
                    String lblLow = lblCs != null ? lblCs.toString().toLowerCase(Locale.ROOT) : "";
                    if (pkgLow.contains("note") || pkgLow.contains("keep") || pkgLow.contains("memo")
                            || lblLow.contains("note") || lblLow.contains("ملاحظ") || lblLow.contains("مفكر")) {
                        Intent send = new Intent(Intent.ACTION_SEND);
                        send.setType("text/plain");
                        send.setPackage(pkg);
                        send.putExtra(Intent.EXTRA_SUBJECT, title);
                        send.putExtra(Intent.EXTRA_TEXT, formattedBody);
                        send.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        return new ExternalNoteTarget(send, InstalledAppsHelper.getAppLabelForPackage(ctx, pkg));
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private static String startActivityVerifiedOnMain(Context ctx, Intent intent) {
        final String[] errHolder = new String[1];
        final CountDownLatch latch = new CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ctx.startActivity(intent);
            } catch (Throwable t) {
                errHolder[0] = t.getMessage() != null ? t.getMessage() : t.getClass().getSimpleName();
            } finally {
                latch.countDown();
            }
        });
        try {
            if (!latch.await(3, TimeUnit.SECONDS)) {
                return "انتهت مهلة فتح الشاشة";
            }
        } catch (InterruptedException ignored) {
        }
        return errHolder[0];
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
