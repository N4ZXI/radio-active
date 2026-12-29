package com.n4zxi.radioactive;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;

/**
 * Small JavaScript bridge used by static/app.js to save exported files.
 * On Android 10+ files go to the public Downloads/Radio-Active folder through
 * MediaStore.  Older Android versions use the app's own Downloads folder.
 */
public class AndroidBridge {
    private static final String TAG = "RadioActive";
    private static final String FOLDER = "Radio-Active";

    private final Activity activity;

    public AndroidBridge(Activity activity) {
        this.activity = activity;
    }

    /**
     * Save one exported file.  Returns true when the file was written.
     * static/app.js uses the return value to show a failure message.
     */
    @JavascriptInterface
    public boolean saveFile(String filename, String mimeType, String base64Data) {
        try {
            String name = sanitize(filename);
            String mime = (mimeType == null || mimeType.trim().isEmpty())
                    ? "application/octet-stream"
                    : mimeType.trim();
            if (base64Data == null) {
                throw new IOException("No file data.");
            }
            byte[] data = Base64.decode(base64Data, Base64.DEFAULT);
            String location = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                    ? saveToDownloads(name, mime, data)
                    : saveToAppDownloads(name, data);
            toast("Saved to " + location);
            return true;
        } catch (Exception exc) {
            Log.e(TAG, "Could not save exported file", exc);
            String detail = exc.getMessage() == null
                    ? exc.getClass().getSimpleName()
                    : exc.getMessage();
            toast("Could not save file: " + detail);
            return false;
        }
    }

    private String saveToDownloads(String name, String mimeType, byte[] data) throws IOException {
        ContentResolver resolver = activity.getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
        values.put(MediaStore.Downloads.MIME_TYPE, mimeType);
        values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + FOLDER);
        values.put(MediaStore.Downloads.IS_PENDING, 1);
        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) {
            throw new IOException("Downloads is not available");
        }
        try {
            try (OutputStream out = resolver.openOutputStream(uri)) {
                if (out == null) {
                    throw new IOException("Could not open the download file");
                }
                out.write(data);
            }
            ContentValues ready = new ContentValues();
            ready.put(MediaStore.Downloads.IS_PENDING, 0);
            if (resolver.update(uri, ready, null, null) <= 0) {
                throw new IOException("Could not finish the download file");
            }
        } catch (Exception exc) {
            try {
                resolver.delete(uri, null, null);
            } catch (Exception ignored) {
                // Nothing more to clean up.
            }
            if (exc instanceof IOException) {
                throw (IOException) exc;
            }
            throw new IOException(exc.getMessage(), exc);
        }
        return "Downloads/" + FOLDER + "/" + savedName(resolver, uri, name);
    }

    /** Return the name MediaStore used; it adds " (1)" and so on for duplicates. */
    private static String savedName(ContentResolver resolver, Uri uri, String fallback) {
        try (Cursor cursor = resolver.query(
                uri, new String[]{MediaStore.MediaColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                String name = cursor.getString(0);
                if (name != null && !name.isEmpty()) {
                    return name;
                }
            }
        } catch (Exception ignored) {
            // Fall back to the requested name.
        }
        return fallback;
    }

    private String saveToAppDownloads(String name, byte[] data) throws IOException {
        File base = activity.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
        if (base == null) {
            base = activity.getFilesDir();
        }
        File folder = new File(base, FOLDER);
        if (!folder.exists() && !folder.mkdirs()) {
            throw new IOException("Could not create " + folder);
        }
        File target = new File(folder, name);
        try (FileOutputStream out = new FileOutputStream(target)) {
            out.write(data);
        }
        return target.getAbsolutePath();
    }

    private static String sanitize(String filename) {
        String name = filename == null ? "" : filename.trim();
        name = name.replace("/", "_").replace("\\", "_").replace("\u0000", "");
        if (name.isEmpty() || name.equals(".") || name.equals("..")) {
            name = "radio-active-export.json";
        }
        if (name.length() > 120) {
            int dot = name.lastIndexOf('.');
            String extension = dot > 0 && name.length() - dot <= 16 ? name.substring(dot) : "";
            name = name.substring(0, 120 - extension.length()) + extension;
        }
        return name;
    }

    private void toast(String message) {
        activity.runOnUiThread(
                () -> Toast.makeText(activity, message, Toast.LENGTH_LONG).show());
    }
}
