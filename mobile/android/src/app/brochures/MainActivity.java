package app.brochures;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.text.InputType;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;

import org.json.JSONObject;

/**
 * Native shell around the bundled web frontend.
 *
 * First run: a plain-words screen (English + Urdu) asks for the PC address
 * shown by the Windows launcher (e.g. 192.168.1.10:8000), tests it against
 * the backend's /api/health, and remembers it on the phone. The address is
 * handed to the web app through its own localStorage key (app_server_url),
 * so the web sign-in screen never needs it typed again.
 *
 * Later runs open straight into the app. If the PC cannot be reached, an
 * offline screen offers Retry and Change address (PC addresses can change
 * when a router restarts). A small "PC" button in the corner reopens the
 * address screen at any time.
 */
public class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private static final int FILE_CHOOSER = 1001;
    private static final String PREFS = "brochures_native";
    private static final String KEY_ADDRESS = "pc_address";

    private static final int NAVY = 0xFF0B2A5B;
    private static final int INK = 0xFF16233B;
    private static final int MUTED = 0xFF5A6B84;
    private static final int GOOD = 0xFF177245;
    private static final int BAD = 0xFFB3261E;

    private WebView web;
    private ProgressBar progress;
    private LinearLayout overlay;
    private Button pcButton;
    private ValueCallback<Uri[]> fileCallback;
    private SharedPreferences prefs;
    private boolean addressInjected;
    private boolean webStarted;
    // Host of the page currently in the WebView main frame. The JS bridge
    // and the saved-address injection only act while this is our bundled
    // app host, never on some other page that ends up in the WebView.
    private volatile String currentHost = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);

        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        FrameLayout.LayoutParams pp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(4));
        pp.gravity = Gravity.TOP;
        root.addView(progress, pp);
        progress.setVisibility(View.GONE);

        pcButton = new Button(this);
        pcButton.setText("PC");
        pcButton.setTextSize(11);
        pcButton.setAlpha(0.85f);
        FrameLayout.LayoutParams bp = new FrameLayout.LayoutParams(dp(48), dp(48));
        bp.gravity = Gravity.BOTTOM | Gravity.START;
        bp.setMargins(dp(10), 0, 0, dp(10));
        root.addView(pcButton, bp);
        pcButton.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { showSetupScreen(savedAddress()); }
        });

        overlay = new LinearLayout(this);
        overlay.setOrientation(LinearLayout.VERTICAL);
        overlay.setBackgroundColor(Color.WHITE);
        root.addView(overlay, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        setupWebView();

        String saved = savedAddress();
        if (saved.isEmpty()) {
            showSetupScreen("");
        } else {
            hideOverlay();
            loadWebApp();
            checkHealth(saved, new HealthCallback() {
                @Override public void onResult(boolean ok, String message) {
                    if (!ok) runOnUiThread(new Runnable() { public void run() {
                        showOfflineScreen(message);
                    }});
                }
            });
        }
    }

    private void setupWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        // The bundled app is served from an https asset host but talks to
        // the user's PC over plain http on the home Wi-Fi (LAN design:
        // no certificate exists for a home PC address), so mixed content
        // and cleartext (AndroidManifest) must stay allowed for that.
        // External links open in the real browser, and the JS bridge is
        // gated to our asset host below.
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (!HOST.equals(url.getHost())) return null;
                String path = url.getPath();
                if (path == null || path.equals("/")) path = "/index.html";
                InputStream in = openAsset(path.substring(1));
                if (in == null && !path.contains(".")) in = openAsset("index.html");
                if (in == null) return new WebResourceResponse("text/plain", "utf-8",
                        404, "Not Found", null, new ByteArrayInputStream(new byte[0]));
                return new WebResourceResponse(mime(path), "utf-8", in);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (HOST.equals(url.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, url));
                } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url,
                                      android.graphics.Bitmap favicon) {
                currentHost = hostOf(url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                currentHost = hostOf(url);
                progress.setVisibility(View.GONE);
                syncAddressToWebApp();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    progress.setVisibility(View.GONE);
                    showOfflineScreen("The app page could not load.\n"
                            + "ایپ کا صفحہ لوڈ نہیں ہو سکا۔");
                }
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress < 100) {
                    progress.setVisibility(View.VISIBLE);
                    progress.setProgress(newProgress);
                } else {
                    progress.setVisibility(View.GONE);
                }
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), FILE_CHOOSER);
                } catch (Exception e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });
    }

    private void loadWebApp() {
        addressInjected = false;
        webStarted = true;
        web.loadUrl("https://" + HOST + "/");
    }

    private static String hostOf(String url) {
        try {
            String host = Uri.parse(url).getHost();
            return host == null ? "" : host;
        } catch (Exception e) {
            return "";
        }
    }

    private boolean onTrustedPage() {
        return HOST.equals(currentHost);
    }

    private void syncAddressToWebApp() {
        if (addressInjected || !onTrustedPage()) return;
        addressInjected = true;
        final String addr = normalizeAddress(savedAddress());
        final String want = addr.isEmpty() ? "" : "http://" + addr;
        // JSONObject.quote JSON-encodes the value (quotes/backslashes can
        // never break out of the string literal into injected JS); the
        // address itself is also validated host:port by normalizeAddress.
        String js = "(function(){try{var cur=localStorage.getItem('app_server_url')||'';"
                + "var want=" + JSONObject.quote(want) + ";"
                + "if(cur!==want){if(want){localStorage.setItem('app_server_url',want);}"
                + "else{localStorage.removeItem('app_server_url');}location.reload();}}"
                + "catch(e){}})()";
        web.evaluateJavascript(js, null);
    }

    private String savedAddress() {
        return prefs.getString(KEY_ADDRESS, "").trim();
    }

    private void saveAddress(String addr) {
        prefs.edit().putString(KEY_ADDRESS, addr).apply();
    }

    /**
     * Validate/normalize a typed PC address to "host:port", or "" if it
     * is not a plain host:port. Anything with quotes, spaces, userinfo,
     * paths or other URL tricks is rejected, so the value is safe to
     * store, fetch from, and hand to the web app.
     */
    static String normalizeAddress(String raw) {
        String t = raw == null ? "" : raw.trim();
        t = t.replaceFirst("(?i)^https?://", "");
        while (t.endsWith("/")) t = t.substring(0, t.length() - 1);
        int slash = t.indexOf('/');
        if (slash >= 0) t = t.substring(0, slash);
        t = t.trim().toLowerCase(java.util.Locale.ROOT);
        if (t.isEmpty()) return "";
        String host = t;
        String port = "8000";
        int colon = t.lastIndexOf(':');
        if (colon >= 0) {
            host = t.substring(0, colon);
            port = t.substring(colon + 1);
        }
        // Hostname or IPv4 only: letters/digits/hyphens/dots, no leading
        // or trailing dot/hyphen, no empty labels.
        if (!host.matches("[a-z0-9]([a-z0-9-]*[a-z0-9])?"
                + "(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")) return "";
        if (!port.matches("[0-9]{1,5}")) return "";
        int portNum;
        try {
            portNum = Integer.parseInt(port);
        } catch (NumberFormatException e) {
            return "";
        }
        if (portNum < 1 || portNum > 65535) return "";
        return host + ":" + portNum;
    }

    private interface HealthCallback {
        void onResult(boolean ok, String message);
    }

    private void checkHealth(final String address, final HealthCallback cb) {
        new Thread(new Runnable() { public void run() {
            HttpURLConnection conn = null;
            try {
                URL url = new URL("http://" + address + "/api/health");
                conn = (HttpURLConnection) url.openConnection();
                conn.setConnectTimeout(4000);
                conn.setReadTimeout(4000);
                conn.setRequestMethod("GET");
                int code = conn.getResponseCode();
                StringBuilder body = new StringBuilder();
                InputStream in = code >= 200 && code < 300
                        ? conn.getInputStream() : conn.getErrorStream();
                if (in != null) {
                    BufferedReader r = new BufferedReader(new InputStreamReader(in, "UTF-8"));
                    String line;
                    while ((line = r.readLine()) != null) body.append(line);
                    r.close();
                }
                if (code == 200 && body.toString().contains("\"status\"")) {
                    String version = "";
                    int vi = body.indexOf("\"version\"");
                    if (vi >= 0) {
                        int q1 = body.indexOf("\"", body.indexOf(":", vi) + 1);
                        int q2 = q1 >= 0 ? body.indexOf("\"", q1 + 1) : -1;
                        if (q1 >= 0 && q2 > q1) version = body.substring(q1 + 1, q2);
                    }
                    cb.onResult(true, "Connected to your PC"
                            + (version.isEmpty() ? "" : " (Brochures v" + version + ")")
                            + ".\nآپ کے کمپیوٹر سے رابطہ ہو گیا ہے۔");
                } else {
                    cb.onResult(false, "Something answered at that address, but it is not "
                            + "the Brochures app. Please check the address on the PC screen.\n"
                            + "اس پتے پر کچھ اور جواب دے رہا ہے، بروشرز ایپ نہیں۔ کمپیوٹر کی اسکرین پر دیا گیا پتہ دوبارہ دیکھیں۔");
                }
            } catch (UnknownHostException e) {
                cb.onResult(false, "That address does not look right. Copy the address "
                        + "exactly as the PC shows it, like 192.168.1.10:8000.\n"
                        + "یہ پتہ درست نہیں لگتا۔ کمپیوٹر پر دکھایا گیا پتہ بالکل ویسا ہی لکھیں، جیسے 192.168.1.10:8000۔");
            } catch (ConnectException e) {
                cb.onResult(false, "The PC refused the connection. Check: the PC is on "
                        + "and awake, Brochures is running on it (start-windows.bat), and "
                        + "Windows Firewall allowed it (click \"Allow access\" if Windows asked).\n"
                        + "کمپیوٹر نے رابطہ قبول نہیں کیا۔ دیکھیں: کمپیوٹر آن اور جاگ رہا ہو، اس پر بروشرز چل رہا ہو، اور ونڈوز فائر وال نے اجازت دی ہو۔");
            } catch (SocketTimeoutException e) {
                cb.onResult(false, "No answer from the PC. The phone and PC must be on "
                        + "the same Wi-Fi. Also check the PC is on, Brochures is running, "
                        + "and the address has not changed.\n"
                        + "کمپیوٹر سے کوئی جواب نہیں آیا۔ فون اور کمپیوٹر ایک ہی وائی فائی پر ہونے چاہئیں۔ کمپیوٹر آن ہو، بروشرز چل رہا ہو، اور پتہ بدلا نہ ہو۔");
            } catch (Exception e) {
                cb.onResult(false, "Could not reach the PC. Check the PC is on, Brochures "
                        + "is running on it, both are on the same Wi-Fi, and the address "
                        + "matches the one on the PC screen.\n"
                        + "کمپیوٹر تک رسائی نہیں ہو سکی۔ کمپیوٹر آن ہو، بروشرز چل رہا ہو، دونوں ایک ہی وائی فائی پر ہوں، اور پتہ کمپیوٹر کی اسکرین والا ہو۔");
            } finally {
                if (conn != null) conn.disconnect();
            }
        } }).start();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private TextView text(String s, float size, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(size);
        t.setTextColor(color);
        if (bold) t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        t.setPadding(0, dp(4), 0, dp(4));
        return t;
    }

    private void hideOverlay() {
        overlay.setVisibility(View.GONE);
        overlay.removeAllViews();
        pcButton.setVisibility(View.VISIBLE);
    }

    private LinearLayout overlayContent() {
        overlay.removeAllViews();
        overlay.setVisibility(View.VISIBLE);
        pcButton.setVisibility(View.GONE);
        ScrollView scroll = new ScrollView(this);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(24), dp(32), dp(24), dp(24));
        scroll.addView(col);
        overlay.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        return col;
    }

    private void showSetupScreen(final String prefill) {
        LinearLayout col = overlayContent();
        col.addView(text("Connect to your PC", 24, NAVY, true));
        col.addView(text("اپنے کمپیوٹر سے جوڑیں", 20, NAVY, true));
        col.addView(text("Brochures runs on your PC. On the PC, start it with "
                + "start-windows.bat — its window shows an address like "
                + "192.168.1.10:8000. Type that address here. Your phone and PC "
                + "must be on the same Wi-Fi. You only do this once.\n\n"
                + "بروشرز آپ کے کمپیوٹر پر چلتا ہے۔ کمپیوٹر پر start-windows.bat چلائیں — "
                + "اس کی ونڈو میں 192.168.1.10:8000 جیسا پتہ نظر آئے گا۔ وہ پتہ یہاں لکھیں۔ "
                + "فون اور کمپیوٹر ایک ہی وائی فائی پر ہوں۔ یہ صرف ایک بار کرنا ہے۔",
                15, INK, false));

        final EditText input = new EditText(this);
        input.setHint("192.168.1.10:8000");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine(true);
        input.setText(prefill);
        input.setTextSize(18);
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ip.setMargins(0, dp(12), 0, dp(4));
        col.addView(input, ip);

        final TextView status = text("", 14, MUTED, false);
        col.addView(status);

        final Button testBtn = new Button(this);
        testBtn.setText("Test connection  •  رابطہ جانچیں");
        col.addView(testBtn);

        final Button openBtn = new Button(this);
        openBtn.setText("Save and open app  •  محفوظ کریں اور ایپ کھولیں");
        col.addView(openBtn);

        final Button anywayBtn = new Button(this);
        anywayBtn.setText("Open anyway  •  پھر بھی کھولیں");
        anywayBtn.setVisibility(View.GONE);
        col.addView(anywayBtn);

        if (webStarted) {
            Button backBtn = new Button(this);
            backBtn.setText("Back  •  واپس");
            backBtn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { hideOverlay(); }
            });
            col.addView(backBtn);
        }

        testBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                final String addr = normalizeAddress(input.getText().toString());
                if (addr.isEmpty()) {
                    status.setTextColor(BAD);
                    status.setText("Please type the PC address like 192.168.1.10:8000.\nکمپیوٹر کا پتہ اس طرح لکھیں: 192.168.1.10:8000");
                    return;
                }
                input.setText(addr);
                status.setTextColor(MUTED);
                status.setText("Testing…  •  جانچ ہو رہی ہے…");
                testBtn.setEnabled(false);
                checkHealth(addr, new HealthCallback() {
                    @Override public void onResult(final boolean ok, final String message) {
                        runOnUiThread(new Runnable() { public void run() {
                            testBtn.setEnabled(true);
                            status.setTextColor(ok ? GOOD : BAD);
                            status.setText(message);
                            anywayBtn.setVisibility(ok ? View.GONE : View.VISIBLE);
                        }});
                    }
                });
            }
        });

        openBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                final String addr = normalizeAddress(input.getText().toString());
                if (addr.isEmpty()) {
                    status.setTextColor(BAD);
                    status.setText("Please type the PC address like 192.168.1.10:8000.\nکمپیوٹر کا پتہ اس طرح لکھیں: 192.168.1.10:8000");
                    return;
                }
                input.setText(addr);
                status.setTextColor(MUTED);
                status.setText("Testing…  •  جانچ ہو رہی ہے…");
                openBtn.setEnabled(false);
                checkHealth(addr, new HealthCallback() {
                    @Override public void onResult(final boolean ok, final String message) {
                        runOnUiThread(new Runnable() { public void run() {
                            openBtn.setEnabled(true);
                            if (ok) {
                                saveAddress(addr);
                                hideOverlay();
                                loadWebApp();
                            } else {
                                status.setTextColor(BAD);
                                status.setText(message);
                                anywayBtn.setVisibility(View.VISIBLE);
                            }
                        }});
                    }
                });
            }
        });

        anywayBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                String addr = normalizeAddress(input.getText().toString());
                if (!addr.isEmpty()) saveAddress(addr);
                // invalid typed address is never saved
                hideOverlay();
                loadWebApp();
            }
        });
    }

    private void showOfflineScreen(String message) {
        if (overlay.getVisibility() == View.VISIBLE && !webStarted) return;
        LinearLayout col = overlayContent();
        col.addView(text("Cannot reach your PC", 22, NAVY, true));
        col.addView(text("کمپیوٹر تک رسائی نہیں ہو رہی", 18, NAVY, true));
        col.addView(text(message, 15, INK, false));
        col.addView(text("Saved address: " + savedAddress()
                + "\nمحفوظ پتہ: " + savedAddress()
                + "\n\nIf the PC window shows a different address now, tap "
                + "\"Change address\" and type the new one.\n"
                + "اگر کمپیوٹر کی ونڈو میں اب کوئی اور پتہ نظر آ رہا ہے تو \"پتہ بدلیں\" دبائیں اور نیا پتہ لکھیں۔",
                14, MUTED, false));

        final TextView status = text("", 14, MUTED, false);
        col.addView(status);

        final Button retryBtn = new Button(this);
        retryBtn.setText("Retry  •  دوبارہ کوشش کریں");
        retryBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                status.setTextColor(MUTED);
                status.setText("Testing…  •  جانچ ہو رہی ہے…");
                retryBtn.setEnabled(false);
                checkHealth(savedAddress(), new HealthCallback() {
                    @Override public void onResult(final boolean ok, final String msg) {
                        runOnUiThread(new Runnable() { public void run() {
                            retryBtn.setEnabled(true);
                            if (ok) {
                                hideOverlay();
                                loadWebApp();
                            } else {
                                status.setTextColor(BAD);
                                status.setText(msg);
                            }
                        }});
                    }
                });
            }
        });
        col.addView(retryBtn);

        Button changeBtn = new Button(this);
        changeBtn.setText("Change address  •  پتہ بدلیں");
        changeBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { showSetupScreen(savedAddress()); }
        });
        col.addView(changeBtn);

        Button openBtn = new Button(this);
        openBtn.setText("Open app anyway  •  پھر بھی ایپ کھولیں");
        openBtn.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                hideOverlay();
                if (!webStarted) loadWebApp();
            }
        });
        col.addView(openBtn);
    }

    private InputStream openAsset(String name) {
        try { return getAssets().open(name); } catch (Exception e) { return null; }
    }

    private String mime(String path) {
        if (path.endsWith(".html")) return "text/html";
        if (path.endsWith(".js")) return "text/javascript";
        if (path.endsWith(".css")) return "text/css";
        if (path.endsWith(".json") || path.endsWith(".webmanifest")) return "application/json";
        if (path.endsWith(".svg")) return "image/svg+xml";
        if (path.endsWith(".png")) return "image/png";
        if (path.endsWith(".jpg") || path.endsWith(".jpeg")) return "image/jpeg";
        if (path.endsWith(".webp")) return "image/webp";
        if (path.endsWith(".wasm")) return "application/wasm";
        if (path.endsWith(".traineddata")) return "application/octet-stream";
        if (path.endsWith(".gz")) return "application/gzip";
        if (path.endsWith(".txt")) return "text/plain";
        if (path.endsWith(".ico")) return "image/x-icon";
        if (path.endsWith(".woff2")) return "font/woff2";
        if (path.endsWith(".woff")) return "font/woff";
        return "application/octet-stream";
    }

    public class Bridge {
        // Gated to our bundled app page: if some other page ever ends up
        // in the WebView main frame, it gets no bridge powers.
        @JavascriptInterface
        public void saveBase64(final String name, final String mimeType, final String base64) {
            if (!onTrustedPage()) return;
            new Thread(new Runnable() { public void run() {
                try {
                    byte[] data = Base64.decode(base64, Base64.DEFAULT);
                    String safe = name.replaceAll("[^A-Za-z0-9._-]", "_");
                    if (Build.VERSION.SDK_INT >= 29) {
                        ContentValues v = new ContentValues();
                        v.put(MediaStore.Downloads.DISPLAY_NAME, safe);
                        v.put(MediaStore.Downloads.MIME_TYPE, mimeType);
                        Uri uri = getContentResolver().insert(
                                MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                        try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                            out.write(data);
                        }
                    } else {
                        File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
                        try (OutputStream out = new FileOutputStream(new File(dir, safe))) {
                            out.write(data);
                        }
                    }
                    toast("Saved to Downloads: " + safe);
                } catch (Exception e) {
                    toast("Could not save the file. Please try again.");
                }
            } }).start();
        }

        @JavascriptInterface
        public void changeServer() {
            if (!onTrustedPage()) return;
            runOnUiThread(new Runnable() { public void run() {
                showSetupScreen(savedAddress());
            }});
        }
    }

    private void toast(final String msg) {
        runOnUiThread(new Runnable() { public void run() {
            Toast.makeText(MainActivity.this, msg, Toast.LENGTH_LONG).show(); } });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == FILE_CHOOSER && fileCallback != null) {
            Uri[] result = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    result = new Uri[data.getClipData().getItemCount()];
                    for (int i = 0; i < result.length; i++)
                        result[i] = data.getClipData().getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    result = new Uri[]{data.getData()};
                }
            }
            fileCallback.onReceiveValue(result);
            fileCallback = null;
        }
    }

    @Override
    public void onBackPressed() {
        if (overlay.getVisibility() == View.VISIBLE && webStarted) {
            hideOverlay();
        } else if (web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        web.saveState(outState);
    }
}
