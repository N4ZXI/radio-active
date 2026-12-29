package com.n4zxi.radioactive;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Checks GitHub Releases at startup and offers to install a newer APK.
 *
 * The check runs on a background thread.  If the network is offline or the
 * check fails, the app continues without a message.  Installation always needs
 * the user to accept the offer and confirm Android's package installer prompt.
 */
public class UpdateManager {
    private static final String TAG = "RadioActiveUpdate";
    private static final String APK_MIME = "application/vnd.android.package-archive";
    private static final Pattern TAG_RE = Pattern.compile("^v?(\\d+\\.\\d+\\.\\d+)$");
    private static final Pattern VERSION_RE = Pattern.compile("^(\\d+)\\.(\\d+)\\.(\\d+)$");
    private static final long MAX_APK_BYTES = 150L * 1024 * 1024;
    private static final int MAX_RELEASE_JSON_BYTES = 2 * 1024 * 1024;
    private static final String USER_AGENT = "Radio-Active-Android-Updater";

    private final Activity activity;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean closed;
    private volatile boolean cancelled;
    private volatile HttpURLConnection activeConnection;
    private AlertDialog progressDialog;
    private ProgressBar progressBar;
    private TextView progressText;
    private File pendingApk;
    private String pendingVersion;

    public UpdateManager(Activity activity) {
        this.activity = activity;
    }

    private static class Release {
        final String tag;
        final String version;
        final String assetName;
        final String assetUrl;
        final long assetSize;

        Release(String tag, String version, String assetName, String assetUrl, long assetSize) {
            this.tag = tag;
            this.version = version;
            this.assetName = assetName;
            this.assetUrl = assetUrl;
            this.assetSize = assetSize;
        }
    }

    void checkAtStartup() {
        new Thread(() -> {
            Release release;
            try {
                String current = BuildConfig.VERSION_NAME;
                parseVersion(current);
                release = findUpdate(current);
            } catch (Exception exc) {
                Log.i(TAG, "Update check skipped: " + exc.getMessage());
                return;
            }
            if (release == null) {
                Log.i(TAG, "No newer APK release found (installed " + BuildConfig.VERSION_NAME + ").");
                return;
            }
            Log.i(TAG, "Update available: " + release.tag + " (installed " + BuildConfig.VERSION_NAME + ")");
            main.post(() -> {
                if (!closed && !activity.isFinishing() && !activity.isDestroyed()) {
                    showUpdateDialog(release);
                }
            });
        }, "radio-active-update-check").start();
    }

    void onResume() {
        if (pendingApk == null || closed) {
            return;
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O
                || activity.getPackageManager().canRequestPackageInstalls()) {
            installPending();
        }
    }

    void close() {
        closed = true;
        cancelled = true;
        HttpURLConnection connection = activeConnection;
        if (connection != null) {
            connection.disconnect();
        }
        dismissProgress();
        pendingApk = null;
        pendingVersion = null;
    }

    private Release findUpdate(String currentVersion) throws Exception {
        String body = readText(BuildConfig.UPDATE_API_URL, 5000, 8000);
        JSONArray releases = new JSONArray(body);
        int[] current = parseVersion(currentVersion);
        Release best = null;
        int[] bestVersion = null;
        for (int i = 0; i < releases.length(); i++) {
            JSONObject release = releases.optJSONObject(i);
            if (release == null || release.optBoolean("draft", false)) {
                continue;
            }
            String tag = release.optString("tag_name", "");
            Matcher match = TAG_RE.matcher(tag);
            if (!match.matches()) {
                continue;
            }
            String version = match.group(1);
            int[] parts;
            try {
                parts = parseVersion(version);
            } catch (IllegalArgumentException exc) {
                continue;
            }
            if (compare(parts, current) <= 0) {
                continue;
            }
            Release candidate = pickReleaseAsset(release, tag, version);
            if (candidate == null) {
                Log.i(TAG, "Release " + tag + " has no usable APK asset.");
                continue;
            }
            if (best == null || compare(parts, bestVersion) > 0) {
                best = candidate;
                bestVersion = parts;
            }
        }
        return best;
    }

    private Release pickReleaseAsset(JSONObject release, String tag, String version) {
        JSONArray assets = release.optJSONArray("assets");
        if (assets == null) {
            return null;
        }
        Release fallback = null;
        for (int i = 0; i < assets.length(); i++) {
            JSONObject asset = assets.optJSONObject(i);
            if (asset == null) {
                continue;
            }
            String name = asset.optString("name", "");
            String lower = name.toLowerCase(Locale.US);
            if (!lower.endsWith(".apk")) {
                continue;
            }
            String url = asset.optString("browser_download_url", "");
            if (!isAllowedUrl(url)) {
                Log.i(TAG, "Skipping APK asset with an unsupported URL: " + name);
                continue;
            }
            long size = asset.optLong("size", 0);
            if (size > MAX_APK_BYTES) {
                Log.i(TAG, "Skipping APK asset that is too large: " + name);
                continue;
            }
            Release candidate = new Release(tag, version, name, url, size);
            if (lower.contains("arm64")) {
                return candidate;
            }
            if (fallback == null) {
                fallback = candidate;
            }
        }
        return fallback;
    }

    private String readText(String url, int connectTimeout, int readTimeout) throws IOException {
        HttpURLConnection connection = openConnection(url, connectTimeout, readTimeout);
        try (InputStream in = connection.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[16 * 1024];
            int total = 0;
            int count;
            while ((count = in.read(buffer)) != -1) {
                total += count;
                if (total > MAX_RELEASE_JSON_BYTES) {
                    throw new IOException("Release list is too large");
                }
                out.write(buffer, 0, count);
            }
            return out.toString(StandardCharsets.UTF_8.name());
        } finally {
            activeConnection = null;
            connection.disconnect();
        }
    }

    private HttpURLConnection openConnection(String url, int connectTimeout, int readTimeout)
            throws IOException {
        String current = url;
        for (int redirects = 0; redirects <= 5; redirects++) {
            if (!isAllowedUrl(current)) {
                throw new IOException("Update URL is not HTTPS");
            }
            HttpURLConnection connection = (HttpURLConnection) new URL(current).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(connectTimeout);
            connection.setReadTimeout(readTimeout);
            connection.setRequestProperty("User-Agent", USER_AGENT);
            connection.setRequestProperty(
                    "Accept", "application/vnd.github+json, application/octet-stream");
            activeConnection = connection;
            int code;
            try {
                code = connection.getResponseCode();
            } catch (IOException exc) {
                activeConnection = null;
                connection.disconnect();
                throw exc;
            }
            if (code == HttpURLConnection.HTTP_MOVED_PERM
                    || code == HttpURLConnection.HTTP_MOVED_TEMP
                    || code == HttpURLConnection.HTTP_SEE_OTHER
                    || code == 307
                    || code == 308) {
                String location = connection.getHeaderField("Location");
                activeConnection = null;
                connection.disconnect();
                if (location == null || location.isEmpty()) {
                    throw new IOException("Redirect is missing a location");
                }
                current = new URL(new URL(current), location).toString();
                continue;
            }
            if (code < 200 || code >= 300) {
                activeConnection = null;
                connection.disconnect();
                throw new IOException("GitHub returned HTTP " + code);
            }
            return connection;
        }
        throw new IOException("Too many redirects");
    }

    private static boolean isAllowedUrl(String url) {
        if (url == null) {
            return false;
        }
        Uri uri = Uri.parse(url);
        String scheme = uri.getScheme();
        if ("https".equalsIgnoreCase(scheme)) {
            return true;
        }
        if ((BuildConfig.DEBUG || BuildConfig.ALLOW_LOCAL_UPDATE_URL)
                && "http".equalsIgnoreCase(scheme)) {
            String host = uri.getHost();
            return "127.0.0.1".equals(host) || "localhost".equals(host);
        }
        return false;
    }

    private void showUpdateDialog(Release release) {
        new AlertDialog.Builder(activity)
                .setTitle("Update available")
                .setMessage("Radio-Active " + release.version + " is available. You have "
                        + BuildConfig.VERSION_NAME + ".\n\nDownload and install the update?\n\n"
                        + "Android will ask you to confirm the install. Radio-Active closes during the update.")
                .setPositiveButton("Download & Install", (dialog, which) -> startDownload(release))
                .setNegativeButton("Later", null)
                .show();
    }

    private void startDownload(Release release) {
        cancelled = false;
        File dir = updatesDir(activity);
        if (dir == null) {
            showError("Could not prepare storage for the update.");
            return;
        }
        cleanupUpdates(dir);
        showProgressDialog(release.version);
        new Thread(() -> {
            File part = new File(dir, "radio-active-" + release.version + ".apk.part");
            File apk = new File(dir, "radio-active-" + release.version + ".apk");
            try {
                downloadApk(release, part);
                if (cancelled) {
                    part.delete();
                    return;
                }
                if (release.assetSize > 0 && part.length() != release.assetSize) {
                    throw new IOException("Downloaded size does not match the release asset");
                }
                if (apk.exists() && !apk.delete()) {
                    throw new IOException("Could not replace the old update file");
                }
                if (!part.renameTo(apk)) {
                    throw new IOException("Could not finish saving the update file");
                }
                String problem = validateApk(apk, release);
                if (problem != null) {
                    apk.delete();
                    throw new IOException(problem);
                }
                Log.i(TAG, "Downloaded " + release.assetName + " (" + apk.length() + " bytes)");
                main.post(() -> {
                    dismissProgress();
                    if (closed) {
                        return;
                    }
                    beginInstall(apk, release.version);
                });
            } catch (Exception exc) {
                part.delete();
                if (!cancelled) {
                    apk.delete();
                    Log.e(TAG, "Update download failed", exc);
                    main.post(() -> {
                        dismissProgress();
                        if (!closed) {
                            showError("Could not download the update: " + exc.getMessage());
                        }
                    });
                }
            }
        }, "radio-active-update-download").start();
    }

    private void downloadApk(Release release, File part) throws IOException {
        HttpURLConnection connection = openConnection(release.assetUrl, 15000, 30000);
        try {
            long length = connection.getContentLengthLong();
            if (length > MAX_APK_BYTES) {
                throw new IOException("Update file is too large");
            }
            try (InputStream in = connection.getInputStream();
                 FileOutputStream out = new FileOutputStream(part)) {
                byte[] buffer = new byte[64 * 1024];
                long total = 0;
                int lastPercent = -1;
                long lastTick = 0;
                int count;
                while ((count = in.read(buffer)) != -1) {
                    if (cancelled) {
                        return;
                    }
                    total += count;
                    if (total > MAX_APK_BYTES) {
                        throw new IOException("Update file is too large");
                    }
                    out.write(buffer, 0, count);
                    long now = System.currentTimeMillis();
                    if (length > 0) {
                        int percent = (int) Math.min(100, total * 100 / length);
                        if (percent != lastPercent) {
                            lastPercent = percent;
                            main.post(() -> updateProgress(percent, release.version));
                        }
                    } else if (now - lastTick >= 250) {
                        lastTick = now;
                        main.post(() -> updateProgress(-1, release.version));
                    }
                }
                if (length > 0 && total != length) {
                    throw new IOException("Download was incomplete");
                }
            }
        } finally {
            activeConnection = null;
            connection.disconnect();
        }
    }

    private String validateApk(File apk, Release release) {
        PackageManager pm = activity.getPackageManager();
        PackageInfo info = pm.getPackageArchiveInfo(apk.getAbsolutePath(), 0);
        if (info == null) {
            return "The download is not a valid APK file.";
        }
        if (!activity.getPackageName().equals(info.packageName)) {
            return "The download is for a different app.";
        }
        long code = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
                ? info.getLongVersionCode()
                : info.versionCode;
        if (code <= BuildConfig.VERSION_CODE) {
            return "The update APK is not newer than the installed app.";
        }
        if (!release.version.equals(info.versionName)) {
            return "The update APK version does not match release " + release.tag + ".";
        }
        return null;
    }

    private void beginInstall(File apk, String version) {
        pendingApk = apk;
        pendingVersion = version;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                && !activity.getPackageManager().canRequestPackageInstalls()) {
            Log.i(TAG, "Install permission is not granted; opening settings prompt");
            new AlertDialog.Builder(activity)
                    .setTitle("Allow app installs")
                    .setMessage("Android needs your permission to install Radio-Active updates. "
                            + "Turn on \"Allow from this source\", then come back to Radio-Active.")
                    .setPositiveButton("Open settings", (dialog, which) -> openInstallSettings())
                    .setNegativeButton("Cancel", (dialog, which) -> clearPending())
                    .show();
            return;
        }
        installPending();
    }

    private void openInstallSettings() {
        try {
            Intent intent = new Intent(
                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName()));
            activity.startActivity(intent);
        } catch (ActivityNotFoundException exc) {
            Log.e(TAG, "Could not open install settings", exc);
            showError("Could not open Android's install settings.");
        }
    }

    private void installPending() {
        File apk = pendingApk;
        String version = pendingVersion;
        pendingApk = null;
        pendingVersion = null;
        if (apk == null || !apk.isFile()) {
            showError("The downloaded update file is missing.");
            return;
        }
        Uri uri = UpdateFileProvider.uriFor(activity, apk);
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(uri, APK_MIME);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.setClipData(ClipData.newRawUri("Radio-Active update", uri));
        try {
            activity.startActivity(intent);
            Log.i(TAG, "Opened the Android installer for " + version);
        } catch (Exception exc) {
            Log.e(TAG, "Could not open the Android installer", exc);
            showError("Could not open the Android installer: " + exc.getMessage());
        }
    }

    private void clearPending() {
        pendingApk = null;
        pendingVersion = null;
    }

    private void showProgressDialog(String version) {
        if (closed || activity.isFinishing() || activity.isDestroyed()) {
            return;
        }
        float density = activity.getResources().getDisplayMetrics().density;
        int pad = (int) (20 * density);
        LinearLayout layout = new LinearLayout(activity);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(pad, pad / 2, pad, 0);
        progressText = new TextView(activity);
        progressText.setText("Starting download...");
        progressBar = new ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setIndeterminate(true);
        LinearLayout.LayoutParams textParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        layout.addView(progressText, textParams);
        LinearLayout.LayoutParams barParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barParams.topMargin = pad / 2;
        layout.addView(progressBar, barParams);
        progressDialog = new AlertDialog.Builder(activity)
                .setTitle("Downloading Radio-Active " + version)
                .setView(layout)
                .setNegativeButton("Cancel", (dialog, which) -> cancelDownload())
                .setOnCancelListener(dialog -> cancelDownload())
                .create();
        progressDialog.setCanceledOnTouchOutside(false);
        progressDialog.show();
    }

    private void updateProgress(int percent, String version) {
        if (closed || progressDialog == null || !progressDialog.isShowing()) {
            return;
        }
        if (percent >= 0) {
            progressBar.setIndeterminate(false);
            progressBar.setProgress(percent);
            progressText.setText("Downloading Radio-Active " + version + "... " + percent + "%");
        } else {
            progressBar.setIndeterminate(true);
            progressText.setText("Downloading Radio-Active " + version + "...");
        }
    }

    private void cancelDownload() {
        cancelled = true;
        HttpURLConnection connection = activeConnection;
        if (connection != null) {
            connection.disconnect();
        }
        dismissProgress();
    }

    private void dismissProgress() {
        AlertDialog dialog = progressDialog;
        progressDialog = null;
        progressBar = null;
        progressText = null;
        if (dialog != null && dialog.isShowing()) {
            try {
                dialog.dismiss();
            } catch (Exception ignored) {
                // The dialog is already gone.
            }
        }
    }

    private void showError(String message) {
        if (closed || activity.isFinishing() || activity.isDestroyed()) {
            return;
        }
        new AlertDialog.Builder(activity)
                .setTitle("Update failed")
                .setMessage(message + "\n\nYou can try again the next time Radio-Active starts.")
                .setPositiveButton("OK", null)
                .show();
    }

    private static void cleanupUpdates(File dir) {
        File[] files = dir.listFiles();
        if (files == null) {
            return;
        }
        for (File file : files) {
            String name = file.getName();
            if ((name.endsWith(".apk") || name.endsWith(".part")) && !file.delete()) {
                Log.w(TAG, "Could not remove old update file " + name);
            }
        }
    }

    static File updatesDir(Context context) {
        File dir = new File(context.getCacheDir(), "updates");
        if (!dir.exists() && !dir.mkdirs()) {
            return null;
        }
        return dir.isDirectory() ? dir : null;
    }

    private static int[] parseVersion(String value) {
        Matcher match = VERSION_RE.matcher(value == null ? "" : value.trim());
        if (!match.matches()) {
            throw new IllegalArgumentException("Not a version in 0.feature.patch format: " + value);
        }
        return new int[]{
                Integer.parseInt(match.group(1)),
                Integer.parseInt(match.group(2)),
                Integer.parseInt(match.group(3)),
        };
    }

    private static int compare(int[] left, int[] right) {
        for (int i = 0; i < 3; i++) {
            if (left[i] != right[i]) {
                return Integer.compare(left[i], right[i]);
            }
        }
        return 0;
    }
}
