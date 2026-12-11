package ai.vora.a3mely;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Universal Installed-App Discovery Helper for A3MELY Companion (v52.0).
 * Discovers REAL installed apps on the user's phone for ANY category (notes, music, browser,
 * email, maps, calendar, pdf, chat, video, files, shopping, camera, calculator, clock)
 * or free-text app name query — excluding A3MELY itself and deduplicating by package name.
 */
public final class InstalledAppsHelper {
    private static final String ACTION_CREATE_NOTE = "com.google.android.gms.actions.CREATE_NOTE";

    private static final class AppEntry {
        final String label;
        final String packageName;
        AppEntry(String label, String packageName) {
            this.label = label;
            this.packageName = packageName;
        }
    }

    private InstalledAppsHelper() {}

    public static DeviceExecutor.ExecResult findMatchingApps(
            Context ctx,
            String rawCategory,
            String rawQuery,
            int limit
    ) {
        try {
            String category = normalize(rawCategory);
            String query = normalize(rawQuery);
            int maxResults = Math.max(1, Math.min(limit <= 0 ? 20 : limit, 50));

            List<AppEntry> matches = collectMatchingApps(ctx, category, query);
            if (matches.size() > maxResults) {
                matches = matches.subList(0, maxResults);
            }

            JSONArray arr = new JSONArray();
            StringBuilder human = new StringBuilder();
            for (AppEntry item : matches) {
                JSONObject o = new JSONObject();
                o.put("label", item.label);
                o.put("package", item.packageName);
                arr.put(o);
                human.append("• ").append(item.label).append(" (").append(item.packageName).append(")\n");
            }

            JSONObject payload = new JSONObject();
            payload.put("category", category);
            payload.put("query", query);
            payload.put("count", matches.size());
            payload.put("apps", arr);

            String summary = matches.isEmpty()
                    ? "لم يتم العثور على تطبيقات مثبتة مطابقة على موبايلك."
                    : ("التطبيقات المثبتة المطابقة (" + matches.size() + "):\n" + human.toString().trim());
            return new DeviceExecutor.ExecResult(true, "APPS_JSON:" + payload.toString() + "\n" + summary);
        } catch (Exception e) {
            return new DeviceExecutor.ExecResult(false, "تعذر فحص التطبيقات المثبتة: " + e.getMessage());
        }
    }

    public static String resolveInstalledPackageByName(Context ctx, String targetName) {
        String norm = normalize(targetName);
        if (norm.isEmpty()) return "";
        String compact = norm.replace(" ", "");
        PackageManager pm = ctx.getPackageManager();
        String selfPkg = ctx.getPackageName();

        // Exact package check first
        if (targetName.contains(".") && !targetName.contains(" ")) {
            try {
                if (pm.getLaunchIntentForPackage(targetName.trim()) != null) {
                    return targetName.trim();
                }
            } catch (Exception ignored) {
            }
        }

        List<AppEntry> all = getAllLauncherApps(ctx);
        String bestPartial = "";
        for (AppEntry app : all) {
            if (selfPkg.equals(app.packageName)) continue;
            String lblNorm = normalize(app.label);
            String lblCompact = lblNorm.replace(" ", "");
            String pkgLow = app.packageName.toLowerCase(Locale.ROOT);
            if (lblNorm.equals(norm) || lblCompact.equals(compact)) {
                return app.packageName;
            }
            if (bestPartial.isEmpty() && (
                    lblNorm.contains(norm) || norm.contains(lblNorm)
                            || lblCompact.contains(compact)
                            || pkgLow.contains(compact)
            )) {
                bestPartial = app.packageName;
            }
        }
        return bestPartial;
    }

    public static String getAppLabelForPackage(Context ctx, String packageName) {
        if (packageName == null || packageName.trim().isEmpty()) return "";
        try {
            PackageManager pm = ctx.getPackageManager();
            CharSequence cs = pm.getApplicationLabel(pm.getApplicationInfo(packageName.trim(), 0));
            return cs != null ? cs.toString().trim() : packageName.trim();
        } catch (Exception e) {
            return packageName.trim();
        }
    }

    private static List<AppEntry> collectMatchingApps(Context ctx, String category, String query) {
        PackageManager pm = ctx.getPackageManager();
        String selfPkg = ctx.getPackageName();
        LinkedHashMap<String, AppEntry> found = new LinkedHashMap<>();

        // 1. Intent-based discovery for categories that Android exposes cleanly
        if ("notes".equals(category) || "note".equals(category)) {
            addIntentReceivers(pm, selfPkg, new Intent(ACTION_CREATE_NOTE).setType("text/plain"), found, false);
        } else if ("browser".equals(category)) {
            addIntentReceivers(pm, selfPkg, new Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com")), found, false);
        } else if ("email".equals(category) || "mail".equals(category)) {
            addIntentReceivers(pm, selfPkg, new Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:")), found, false);
        } else if ("maps".equals(category) || "navigation".equals(category)) {
            addIntentReceivers(pm, selfPkg, new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=Cairo")), found, false);
        } else if ("pdf".equals(category) || "docs".equals(category) || "office".equals(category)) {
            Intent pdfIntent = new Intent(Intent.ACTION_VIEW);
            pdfIntent.setDataAndType(Uri.parse("content://example/file.pdf"), "application/pdf");
            addIntentReceivers(pm, selfPkg, pdfIntent, found, false);
        } else if ("chat".equals(category) || "messaging".equals(category)) {
            addIntentReceivers(pm, selfPkg, new Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:")), found, false);
        }

        // 2. Scan ALL launcher apps (no 40-app cutoff!) by category keywords &/or free-text query
        List<AppEntry> launcherApps = getAllLauncherApps(ctx);
        String[] catKeywords = keywordsForCategory(category);
        String queryCompact = query.replace(" ", "");

        for (AppEntry app : launcherApps) {
            if (selfPkg.equals(app.packageName)) continue;
            String lblNorm = normalize(app.label);
            String lblCompact = lblNorm.replace(" ", "");
            String pkgLow = app.packageName.toLowerCase(Locale.ROOT);

            boolean matched = false;
            if (!query.isEmpty()) {
                if (lblNorm.contains(query) || lblCompact.contains(queryCompact) || pkgLow.contains(queryCompact)) {
                    matched = true;
                }
            } else if (catKeywords.length > 0) {
                for (String kw : catKeywords) {
                    if (lblNorm.contains(kw) || lblCompact.contains(kw) || pkgLow.contains(kw)) {
                        matched = true;
                        break;
                    }
                }
            } else {
                matched = true;
            }

            if (matched && !found.containsKey(app.packageName)) {
                found.put(app.packageName, app);
            }
        }

        // 3. If both category AND query were provided, filter intent matches to ones matching query if any exist
        if (!query.isEmpty() && !found.isEmpty()) {
            List<AppEntry> filtered = new ArrayList<>();
            for (AppEntry app : found.values()) {
                String lblNorm = normalize(app.label);
                String lblCompact = lblNorm.replace(" ", "");
                String pkgLow = app.packageName.toLowerCase(Locale.ROOT);
                if (lblNorm.contains(query) || lblCompact.contains(queryCompact) || pkgLow.contains(queryCompact)) {
                    filtered.add(app);
                }
            }
            if (!filtered.isEmpty()) {
                return filtered;
            }
        }

        return new ArrayList<>(found.values());
    }

    private static void addIntentReceivers(
            PackageManager pm,
            String selfPkg,
            Intent intent,
            LinkedHashMap<String, AppEntry> out,
            boolean requireLauncher
    ) {
        try {
            List<ResolveInfo> list = pm.queryIntentActivities(intent, 0);
            if (list == null) return;
            for (ResolveInfo ri : list) {
                if (ri.activityInfo == null) continue;
                String pkg = ri.activityInfo.packageName;
                if (pkg == null || pkg.isEmpty() || selfPkg.equals(pkg) || out.containsKey(pkg)) continue;
                if (pkg.startsWith("com.android.internal") || pkg.equals("android")) continue;
                if (requireLauncher && pm.getLaunchIntentForPackage(pkg) == null) continue;
                CharSequence lblCs = null;
                try {
                    lblCs = pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0));
                } catch (Exception ignored) {
                }
                if (lblCs == null) lblCs = ri.loadLabel(pm);
                String label = lblCs != null ? lblCs.toString().trim() : pkg;
                if (!label.isEmpty()) {
                    out.put(pkg, new AppEntry(label, pkg));
                }
            }
        } catch (Exception ignored) {
        }
    }

    private static List<AppEntry> getAllLauncherApps(Context ctx) {
        PackageManager pm = ctx.getPackageManager();
        Intent mainIntent = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> infos = pm.queryIntentActivities(mainIntent, 0);
        LinkedHashMap<String, AppEntry> map = new LinkedHashMap<>();
        if (infos != null) {
            for (ResolveInfo ri : infos) {
                if (ri.activityInfo == null) continue;
                String pkg = ri.activityInfo.packageName;
                if (pkg == null || pkg.isEmpty() || map.containsKey(pkg)) continue;
                CharSequence lbl = ri.loadLabel(pm);
                String label = lbl != null ? lbl.toString().trim() : pkg;
                map.put(pkg, new AppEntry(label, pkg));
            }
        }
        List<AppEntry> sorted = new ArrayList<>(map.values());
        Collections.sort(sorted, (a, b) -> a.label.compareToIgnoreCase(b.label));
        return sorted;
    }

    private static String[] keywordsForCategory(String category) {
        if ("notes".equals(category) || "note".equals(category)) {
            return new String[] {
                    "note", "notes", "keep", "memo", "notepad", "colornote", "notion",
                    "onenote", "evernote", "obsidian", "simplenote", "bundled",
                    "ملاحظ", "مفكر", "نوت"
            };
        }
        if ("music".equals(category) || "audio".equals(category)) {
            return new String[] {
                    "spotify", "anghami", "music", "soundcloud", "deezer", "tidal",
                    "shazam", "audio", "موسيقي", "اغاني", "انغامي", "سبوتيفاي"
            };
        }
        if ("browser".equals(category)) {
            return new String[] {
                    "chrome", "firefox", "opera", "brave", "edge", "sbrowser",
                    "samsung internet", "duckduckgo", "browser", "متصفح", "كروم"
            };
        }
        if ("email".equals(category) || "mail".equals(category)) {
            return new String[] {
                    "gmail", "outlook", "mail", "email", "proton", "yahoo", "بريد", "ايميل"
            };
        }
        if ("maps".equals(category) || "navigation".equals(category)) {
            return new String[] {
                    "maps", "waze", "uber", "careem", "indrive", "navigation", "gps", "خرائط", "خرايط"
            };
        }
        if ("calendar".equals(category)) {
            return new String[] {
                    "calendar", "agenda", "schedule", "تقويم", "التقويم"
            };
        }
        if ("chat".equals(category) || "messaging".equals(category)) {
            return new String[] {
                    "whatsapp", "telegram", "messenger", "signal", "viber", "discord",
                    "slack", "teams", "messages", "واتساب", "تليجرام", "رسائل", "ماسنجر"
            };
        }
        if ("pdf".equals(category) || "docs".equals(category) || "office".equals(category)) {
            return new String[] {
                    "pdf", "adobe", "acrobat", "wps", "office", "word", "docs", "drive",
                    "reader", "xodo", "camscanner", "مستند", "قارئ"
            };
        }
        if ("video".equals(category)) {
            return new String[] {
                    "youtube", "vlc", "mxplayer", "netflix", "shahid", "watchit", "video", "فيديو"
            };
        }
        if ("files".equals(category)) {
            return new String[] {
                    "files", "myfiles", "filemanager", "zarchiver", "explorer", "ملفات", "مدير الملفات"
            };
        }
        if ("shopping".equals(category)) {
            return new String[] {
                    "amazon", "noon", "jumia", "talabat", "breadfast", "instashop", "امازون", "نون", "جوميا", "طلبات"
            };
        }
        return new String[0];
    }

    private static String normalize(String s) {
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
