package com.n4zxi.radioactive;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.view.Window;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.util.Arrays;

public class MainActivity extends Activity {
    private static final String TAG = "RadioActive";
    private static final int FILE_CHOOSER = 41;
    private static final int PORT = 8765;
    private static final int BACKGROUND = Color.rgb(11, 17, 23);

    private WebView webView;
    private TextView status;
    private ValueCallback<Uri[]> filePathCallback;
    private UpdateManager updateManager;
    private volatile boolean destroyed;

    private static final String DEBUG_STATE_SCRIPT =
            "(function(){"
            + "var ss=document.getElementById('startupSplash');"
            + "var appEl=document.getElementById('app');"
            + "function vis(el){if(!el)return null;var cs=getComputedStyle(el);"
            + "return cs.display!=='none'&&cs.visibility!=='hidden'&&cs.opacity!=='0';}"
            + "return JSON.stringify({"
            + "title:document.title,url:location.href,readyState:document.readyState,"
            + "startupSplashVisible:vis(ss),bodyClass:document.body.className,"
            + "appVisible:vis(appEl),"
            + "version:(document.getElementById('appVersion')||{}).textContent||'',"
            + "hint:(document.getElementById('splashModelHint')||{}).textContent||'',"
            + "text:(document.body.innerText||'').replace(/\\s+/g,' ').slice(0,240)"
            + "});})()";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        UsbSerialBridge.setActivity(this);

        Window window = getWindow();
        window.setStatusBarColor(BACKGROUND);
        window.setNavigationBarColor(BACKGROUND);
        window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(BACKGROUND);

        if (BuildConfig.DEBUG) {
            WebView.setWebContentsDebuggingEnabled(true);
        }
        webView = new WebView(this);
        webView.setBackgroundColor(BACKGROUND);
        webView.setVisibility(View.INVISIBLE);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setUserAgentString(
                settings.getUserAgentString() + " RadioActiveAndroid/" + BuildConfig.VERSION_NAME);
        webView.addJavascriptInterface(new AndroidBridge(this), "AndroidApp");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost();
                String scheme = uri.getScheme();
                if (("http".equals(scheme) || "https".equals(scheme))
                        && ("127.0.0.1".equals(host) || "localhost".equals(host))) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (ActivityNotFoundException ignored) {
                    // Leave unsupported links alone.
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                Log.i(TAG, "WebView loaded: " + url);
                view.postDelayed(() -> {
                    if (destroyed || webView == null) {
                        return;
                    }
                    webView.evaluateJavascript(DEBUG_STATE_SCRIPT, value -> Log.i(TAG, "WebView state: " + value));
                }, 4000);
            }

            @Override
            public void onReceivedError(
                    WebView view, WebResourceRequest request, android.webkit.WebResourceError error) {
                Log.e(TAG, "WebView error: " + request.getUrl() + " " + error.getDescription());
            }

            @Override
            public void onReceivedHttpError(
                    WebView view, WebResourceRequest request, android.webkit.WebResourceResponse errorResponse) {
                Log.e(TAG, "WebView HTTP error " + errorResponse.getStatusCode() + ": " + request.getUrl());
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(
                    WebView view,
                    ValueCallback<Uri[]> callback,
                    FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                if (destroyed) {
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                }
                try {
                    startActivityForResult(
                            Intent.createChooser(intent, "Select a Radio-Active file"),
                            FILE_CHOOSER);
                } catch (ActivityNotFoundException exc) {
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });

        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));

        status = new TextView(this);
        status.setText("Starting Radio-Active...");
        status.setTextColor(Color.rgb(185, 198, 211));
        status.setTextSize(15);
        status.setGravity(android.view.Gravity.CENTER);
        status.setPadding(32, 32, 32, 32);
        status.setTextIsSelectable(true);
        root.addView(status, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));

        setContentView(root);

        try {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }
        } catch (Throwable exc) {
            showError("Python failed to start.", exc);
            return;
        }
        startServer();
        updateManager = new UpdateManager(this);
        updateManager.checkAtStartup();
    }

    private void startServer() {
        new Thread(() -> {
            try {
                File filesDir = getFilesDir();
                File staticDir = new File(filesDir, "static");
                File dataDir = new File(filesDir, "data");
                File modelsDir = new File(filesDir, "models");
                File bundledModelsDir = new File(filesDir, "bundled-models");
                File bundledChirpDir = new File(filesDir, "bundled-chirp");
                copyAssets("static", staticDir);
                copyAssets("data", dataDir);
                copyAssets("models", bundledModelsDir);
                copyAssets("vendor", bundledChirpDir);
                removeUnchangedCopies(bundledModelsDir, modelsDir);
                if (!modelsDir.exists() && !modelsDir.mkdirs()) {
                    throw new IOException("Cannot create " + modelsDir);
                }

                int port = Python.getInstance()
                        .getModule("android_bootstrap")
                        .callAttr(
                                "start",
                                filesDir.getAbsolutePath(),
                                staticDir.getAbsolutePath(),
                                dataDir.getAbsolutePath(),
                                modelsDir.getAbsolutePath(),
                                bundledModelsDir.getAbsolutePath(),
                                bundledChirpDir.getAbsolutePath(),
                                PORT)
                        .toInt();
                Log.i(TAG, "Local server ready on port " + port);
                runOnUiThread(() -> {
                    if (destroyed || webView == null || status == null) {
                        return;
                    }
                    status.setVisibility(View.GONE);
                    webView.setVisibility(View.VISIBLE);
                    webView.loadUrl("http://127.0.0.1:" + port + "/");
                });
            } catch (Throwable exc) {
                showError("Radio-Active server failed to start.", exc);
            }
        }, "radio-active-startup").start();
    }

    private void showError(String message, Throwable exc) {
        Log.e(TAG, message, exc);
        runOnUiThread(() -> {
            if (destroyed || status == null) {
                return;
            }
            status.setText(message + "\n\n" + exc + "\n\nCheck the Android log with:\n"
                    + "adb logcat -s RadioActive");
            status.setVisibility(View.VISIBLE);
            if (webView != null) {
                webView.setVisibility(View.INVISIBLE);
            }
        });
    }

    private void copyAssets(String assetPath, File destination) throws IOException {
        String[] children = getAssets().list(assetPath);
        if (children == null || children.length == 0) {
            File parent = destination.getParentFile();
            if (parent != null && !parent.exists() && !parent.mkdirs()) {
                throw new IOException("Cannot create " + parent);
            }
            try (InputStream in = getAssets().open(assetPath);
                 FileOutputStream out = new FileOutputStream(destination)) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = in.read(buffer)) != -1) {
                    out.write(buffer, 0, count);
                }
            }
            return;
        }
        if (!destination.exists() && !destination.mkdirs()) {
            throw new IOException("Cannot create " + destination);
        }
        for (String child : children) {
            copyAssets(assetPath + "/" + child, new File(destination, child));
        }
    }

    /**
     * Remove old copies of bundled models left in the user models folder by
     * earlier app versions.  Files that differ from the bundled copy are user
     * edits or imports and stay in place.
     */
    private static void removeUnchangedCopies(File source, File destination) throws IOException {
        File[] files = source.listFiles();
        if (files == null) {
            return;
        }
        for (File file : files) {
            File existing = new File(destination, file.getName());
            if (file.isDirectory()) {
                removeUnchangedCopies(file, existing);
            } else if (existing.isFile() && sameContent(file, existing) && !existing.delete()) {
                Log.w(TAG, "Could not remove old bundled model copy: " + existing);
            }
        }
    }

    private static boolean sameContent(File first, File second) throws IOException {
        if (first.length() != second.length()) {
            return false;
        }
        return Arrays.equals(
                Files.readAllBytes(first.toPath()),
                Files.readAllBytes(second.toPath()));
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == FILE_CHOOSER && filePathCallback != null) {
            Uri[] result = WebChromeClient.FileChooserParams.parseResult(resultCode, data);
            filePathCallback.onReceiveValue(result);
            filePathCallback = null;
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (updateManager != null) {
            updateManager.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        destroyed = true;
        if (updateManager != null) {
            updateManager.close();
            updateManager = null;
        }
        WebView view = webView;
        webView = null;
        status = null;
        filePathCallback = null;
        if (view != null) {
            view.destroy();
        }
        UsbSerialBridge.clearActivity(this);
        super.onDestroy();
    }
}
