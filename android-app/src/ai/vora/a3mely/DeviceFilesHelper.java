package ai.vora.a3mely;

import android.content.ContentUris;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.StrictMode;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.List;
import java.util.Locale;

public class DeviceFilesHelper {

    private static File resolveSafeDirectory(Context ctx, String rawPath) {
        File storageRoot = Environment.getExternalStorageDirectory();
        if (storageRoot == null) {
            storageRoot = ctx.getFilesDir();
        }
        String p = rawPath == null ? "" : rawPath.trim();
        if (p.isEmpty() || ".".equals(p) || "/".equals(p)) {
            return storageRoot;
        }
        String low = p.toLowerCase(Locale.ROOT);
        if ("downloads".equals(low) || "download".equals(low) || "التنزيلات".equals(p)) {
            return Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
        }
        if ("documents".equals(low) || "docs".equals(low) || "المستندات".equals(p)) {
            return Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS);
        }
        if ("pictures".equals(low) || "images".equals(low) || "dcim".equals(low) || "الصور".equals(p)) {
            return Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DCIM);
        }
        File candidate = p.startsWith("/") ? new File(p) : new File(storageRoot, p);
        try {
            String rootCanon = storageRoot.getCanonicalPath();
            String appCanon = ctx.getFilesDir().getCanonicalPath();
            String candCanon = candidate.getCanonicalPath();
            if (candCanon.startsWith(rootCanon) || candCanon.startsWith(appCanon)) {
                return candidate;
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    public static DeviceExecutor.ExecResult listFiles(Context ctx, String relPath, String extFilter, int limit) {
        File dir = resolveSafeDirectory(ctx, relPath);
        if (dir == null) {
            return new DeviceExecutor.ExecResult(false, "FAILED: المسار المطلوب غير مسموح به أمنياً.");
        }
        if (!dir.exists() || !dir.isDirectory()) {
            return new DeviceExecutor.ExecResult(false, "FAILED: المجلد غير موجود على الجهاز: " + dir.getAbsolutePath());
        }
        File[] raw = dir.listFiles();
        if (raw == null) {
            return searchViaMediaStore(ctx, "", extFilter, limit);
        }
        Arrays.sort(raw, (a, b) -> Long.compare(b.lastModified(), a.lastModified()));
        String ext = extFilter == null ? "" : extFilter.trim().toLowerCase(Locale.ROOT).replace(".", "");
        int cap = Math.max(1, Math.min(limit <= 0 ? 25 : limit, 50));

        StringBuilder sb = new StringBuilder("📁 محتويات: ").append(dir.getAbsolutePath()).append("\n");
        SimpleDateFormat fmt = new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US);
        int shown = 0;
        for (File f : raw) {
            if (shown >= cap) break;
            if (!ext.isEmpty() && !f.isDirectory() && !f.getName().toLowerCase(Locale.ROOT).endsWith("." + ext)) {
                continue;
            }
            String icon = f.isDirectory() ? "📂" : "📄";
            String sizeLbl = f.isDirectory() ? "مجلد" : formatSize(f.length());
            sb.append(icon).append(" ").append(f.getName())
                    .append(" | ").append(sizeLbl)
                    .append(" | ").append(fmt.format(new Date(f.lastModified())))
                    .append("\n   PATH:").append(f.getAbsolutePath()).append("\n");
            shown++;
        }
        if (shown == 0) {
            sb.append("لا توجد ملفات مطابقة في هذا المجلد.");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult searchFiles(Context ctx, String query, String extFilter, int limit) {
        String q = normalizeSearch(query);
        String ext = extFilter == null ? "" : extFilter.trim().toLowerCase(Locale.ROOT).replace(".", "");
        int cap = Math.max(1, Math.min(limit <= 0 ? 15 : limit, 30));

        List<File> roots = new ArrayList<>();
        roots.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS));
        roots.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS));
        roots.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DCIM));
        roots.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES));
        File extRoot = Environment.getExternalStorageDirectory();
        if (extRoot != null) {
            roots.add(new File(extRoot, "Android/media/com.whatsapp/WhatsApp/Media"));
            roots.add(new File(extRoot, "WhatsApp/Media"));
        }
        roots.add(ctx.getFilesDir());

        List<File> matches = new ArrayList<>();
        for (File r : roots) {
            if (r != null && r.exists() && r.isDirectory()) {
                scanRecursive(r, q, ext, matches, cap, 0);
                if (matches.size() >= cap) break;
            }
        }
        if (matches.isEmpty()) {
            return searchViaMediaStore(ctx, query, extFilter, cap);
        }
        matches.sort((a, b) -> Long.compare(b.lastModified(), a.lastModified()));
        StringBuilder sb = new StringBuilder("🔎 نتائج البحث في ملفات الجهاز (" + matches.size() + "):\n");
        for (File f : matches) {
            sb.append("📄 ").append(f.getName())
                    .append(" (").append(formatSize(f.length())).append(")\n")
                    .append("   PATH:").append(f.getAbsolutePath()).append("\n");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    private static void scanRecursive(
            File dir, String normQuery, String ext, List<File> out, int cap, int depth
    ) {
        if (depth > 3 || out.size() >= cap) return;
        File[] list = dir.listFiles();
        if (list == null) return;
        for (File f : list) {
            if (out.size() >= cap) return;
            if (f.isDirectory()) {
                if (!f.getName().startsWith(".")) {
                    scanRecursive(f, normQuery, ext, out, cap, depth + 1);
                }
            } else {
                String nm = normalizeSearch(f.getName());
                boolean extOk = ext.isEmpty() || nm.endsWith("." + ext);
                boolean qOk = normQuery.isEmpty() || nm.contains(normQuery);
                if (extOk && qOk) {
                    out.add(f);
                }
            }
        }
    }

    private static DeviceExecutor.ExecResult searchViaMediaStore(Context ctx, String query, String extFilter, int limit) {
        String q = normalizeSearch(query);
        String ext = extFilter == null ? "" : extFilter.trim().toLowerCase(Locale.ROOT).replace(".", "");
        Uri uri = MediaStore.Files.getContentUri("external");
        String[] cols = new String[] {
                MediaStore.Files.FileColumns._ID,
                MediaStore.Files.FileColumns.DISPLAY_NAME,
                MediaStore.Files.FileColumns.SIZE,
                MediaStore.Files.FileColumns.DATA
        };
        StringBuilder sb = new StringBuilder("🔎 ملفات الجهاز (MediaStore):\n");
        int count = 0;
        try (Cursor c = ctx.getContentResolver().query(
                uri, cols, null, null, MediaStore.Files.FileColumns.DATE_MODIFIED + " DESC"
        )) {
            if (c != null) {
                while (c.moveToNext() && count < limit) {
                    String name = c.getString(1);
                    long sz = c.getLong(2);
                    String path = c.getString(3);
                    if (name == null) continue;
                    String low = normalizeSearch(name);
                    if (!ext.isEmpty() && !low.endsWith("." + ext)) continue;
                    if (!q.isEmpty() && !low.contains(q)) continue;
                    sb.append("📄 ").append(name).append(" (").append(formatSize(sz)).append(")\n");
                    if (path != null && !path.isEmpty()) {
                        sb.append("   PATH:").append(path).append("\n");
                    }
                    count++;
                }
            }
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(
                    false,
                    "PERMISSION_REQUIRED: يرجى منح تطبيق اعملي صلاحية الوصول للملفات والوسائط من إعدادات الموبايل (" + e.getMessage() + ")."
            );
        }
        if (count == 0) {
            return new DeviceExecutor.ExecResult(false, "لم يتم العثور على ملفات مطابقة لـ «" + query + "» على الجهاز.");
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult readFileInfo(Context ctx, String path) {
        File f = resolveSafeDirectory(ctx, path);
        if (f == null || !f.exists() || !f.isFile()) {
            return new DeviceExecutor.ExecResult(false, "FAILED: الملف غير موجود: " + path);
        }
        StringBuilder sb = new StringBuilder();
        sb.append("📄 الاسم: ").append(f.getName()).append("\n");
        sb.append("📦 الحجم: ").append(formatSize(f.length())).append("\n");
        sb.append("📍 PATH:").append(f.getAbsolutePath()).append("\n");

        String low = f.getName().toLowerCase(Locale.ROOT);
        if (low.endsWith(".txt") || low.endsWith(".md") || low.endsWith(".json")
                || low.endsWith(".csv") || low.endsWith(".log") || low.endsWith(".py")
                || low.endsWith(".xml") || low.endsWith(".html")) {
            try (BufferedReader br = new BufferedReader(
                    new InputStreamReader(new FileInputStream(f), StandardCharsets.UTF_8)
            )) {
                StringBuilder content = new StringBuilder();
                char[] buf = new char[2048];
                int n = br.read(buf);
                if (n > 0) content.append(buf, 0, n);
                sb.append("\n📝 معاينة المحتوى:\n").append(content.toString());
            } catch (Exception ignored) {
            }
        }
        return new DeviceExecutor.ExecResult(true, sb.toString().trim());
    }

    public static DeviceExecutor.ExecResult manageFile(
            Context ctx, String op, String path, String newName, String targetPkg, String extraText
    ) {
        String action = op == null ? "" : op.trim().toLowerCase(Locale.ROOT);
        File f = resolveSafeDirectory(ctx, path);
        if (f == null) {
            return new DeviceExecutor.ExecResult(false, "FAILED: مسار ملف غير صالح.");
        }
        if ("mkdir".equals(action)) {
            if (f.exists() || f.mkdirs()) {
                return new DeviceExecutor.ExecResult(true, "✅ تم إنشاء المجلد: " + f.getAbsolutePath());
            }
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر إنشاء المجلد.");
        }
        if ("rename".equals(action)) {
            if (!f.exists() || newName == null || newName.trim().isEmpty()) {
                return new DeviceExecutor.ExecResult(false, "FAILED: الملف غير موجود أو الاسم الجديد فارغ.");
            }
            String cleanName = newName.trim().replace("/", "_").replace("..", "_");
            File dest = new File(f.getParentFile(), cleanName);
            if (f.renameTo(dest)) {
                return new DeviceExecutor.ExecResult(true, "✅ تم تغيير الاسم إلى: " + dest.getAbsolutePath());
            }
            return new DeviceExecutor.ExecResult(false, "FAILED: تعذر إعادة تسمية الملف.");
        }
        if ("share".equals(action)) {
            if (!f.exists() || !f.isFile()) {
                return new DeviceExecutor.ExecResult(false, "FAILED: الملف المطلوب إرساله غير موجود: " + path);
            }
            Uri fileUri = findMediaStoreUri(ctx, f);
            if (fileUri == null) {
                StrictMode.VmPolicy.Builder b = new StrictMode.VmPolicy.Builder();
                StrictMode.setVmPolicy(b.build());
                fileUri = Uri.fromFile(f);
            }
            String mime = guessMime(f.getName());
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType(mime);
            send.putExtra(Intent.EXTRA_STREAM, fileUri);
            if (extraText != null && !extraText.trim().isEmpty()) {
                send.putExtra(Intent.EXTRA_TEXT, extraText.trim());
            }
            send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            if (targetPkg != null && !targetPkg.trim().isEmpty()) {
                send.setPackage(targetPkg.trim());
                if (send.resolveActivity(ctx.getPackageManager()) == null) {
                    send.setPackage(null);
                }
            }
            Intent finalIntent = send;
            new Handler(Looper.getMainLooper()).post(() -> {
                try {
                    ctx.startActivity(finalIntent);
                } catch (Throwable ignored) {
                }
            });
            return new DeviceExecutor.ExecResult(
                    true,
                    "📤 تم تجهيز وفتح مشاركة الملف «" + f.getName() + "» على موبايلك بنجاح ✅"
            );
        }
        return new DeviceExecutor.ExecResult(false, "FAILED: عملية ملفات غير مدعومة: " + action);
    }

    private static Uri findMediaStoreUri(Context ctx, File f) {
        try (Cursor c = ctx.getContentResolver().query(
                MediaStore.Files.getContentUri("external"),
                new String[] { MediaStore.Files.FileColumns._ID },
                MediaStore.Files.FileColumns.DATA + "=?",
                new String[] { f.getAbsolutePath() },
                null
        )) {
            if (c != null && c.moveToFirst()) {
                long id = c.getLong(0);
                return ContentUris.withAppendedId(MediaStore.Files.getContentUri("external"), id);
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private static String guessMime(String name) {
        int dot = name.lastIndexOf('.');
        if (dot >= 0 && dot < name.length() - 1) {
            String ext = name.substring(dot + 1).toLowerCase(Locale.ROOT);
            String m = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
            if (m != null) return m;
        }
        return "*/*";
    }

    private static String formatSize(long bytes) {
        if (bytes < 1024) return bytes + " B";
        if (bytes < 1024 * 1024) return String.format(Locale.US, "%.1f KB", bytes / 1024.0);
        return String.format(Locale.US, "%.1f MB", bytes / (1024.0 * 1024.0));
    }

    private static String normalizeSearch(String s) {
        if (s == null) return "";
        return s.trim().toLowerCase(Locale.ROOT)
                .replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا')
                .replace('ة', 'ه').replace('ى', 'ي');
    }
}
