package id.web.projectar.longsor;

import android.app.Activity;
import android.graphics.Insets;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.SslErrorHandler;
import android.webkit.WebBackForwardList;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.Collections;

public final class MainActivity extends Activity {
    static {
        System.loadLibrary("sensor_longsor");
    }

    private static native String dashboardUrl();
    private static native boolean isAllowedOrigin(String scheme, String authority);
    private static native int backOffset(int index, String current, String previous);

    private static final String DASHBOARD = dashboardUrl();
    private static final int BACKGROUND = 0xffe4edcf;

    private WebView dashboard;
    private LinearLayout errorPanel;
    private TextView errorMessage;
    private Button retryButton;
    private String loadingUrl = DASHBOARD;
    private String failedUrl;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xff203b28);
        if (Build.VERSION.SDK_INT >= 35) {
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
        }

        dashboard = new WebView(this);
        dashboard.setBackgroundColor(BACKGROUND);
        WebSettings settings = dashboard.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(dashboard, false);
        dashboard.setWebViewClient(new DashboardClient());

        root.addView(dashboard, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        errorPanel = makeErrorPanel();
        root.addView(errorPanel, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        setContentView(root);

        dashboard.evaluateJavascript(
                "typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function'",
                supported -> {
                    if (isFinishing() || isDestroyed()) return;
                    if ("true".equals(supported)) {
                        openDashboard(state);
                    } else {
                        showProblem("Perbarui Android System WebView atau Google Chrome melalui Play Store, "
                                + "lalu buka kembali Sensor Longsor.", false);
                    }
                });
    }

    private void openDashboard(Bundle state) {
        Bundle history = state == null ? null : state.getBundle("riwayat");
        if (history == null || dashboard.restoreState(history) == null) {
            dashboard.loadUrl(DASHBOARD);
        }
        if (state != null && state.getString("gagal") != null) {
            showError(state.getString("gagal"));
        }
    }

    private LinearLayout makeErrorPanel() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        panel.setBackgroundColor(BACKGROUND);
        int padding = Math.round(24 * getResources().getDisplayMetrics().density);
        panel.setPadding(padding, padding, padding, padding);
        panel.setVisibility(View.GONE);

        errorMessage = new TextView(this);
        errorMessage.setTextColor(0xff172b1c);
        errorMessage.setTextSize(17);
        errorMessage.setGravity(Gravity.CENTER);
        errorMessage.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        panel.addView(errorMessage);

        retryButton = new Button(this);
        retryButton.setText("Coba lagi");
        retryButton.setOnClickListener(view -> {
            String url = failedUrl;
            if (url == null) return;
            hideError();
            loadingUrl = url;
            dashboard.loadUrl(url);
        });
        panel.addView(retryButton);
        return panel;
    }

    private static boolean isDashboardOrigin(Uri uri) {
        return isAllowedOrigin(uri.getScheme(), uri.getEncodedAuthority());
    }

    private void showError(String url) {
        failedUrl = isDashboardOrigin(Uri.parse(url)) ? url : DASHBOARD;
        showProblem("Dasbor tidak dapat dimuat. Periksa koneksi internet dan coba lagi.", true);
    }

    private void showProblem(String message, boolean retry) {
        dashboard.setVisibility(View.INVISIBLE);
        errorMessage.setText(message);
        retryButton.setVisibility(retry ? View.VISIBLE : View.GONE);
        errorPanel.setVisibility(View.VISIBLE);
    }

    private void hideError() {
        failedUrl = null;
        errorPanel.setVisibility(View.GONE);
        dashboard.setVisibility(View.VISIBLE);
    }

    private final class DashboardClient extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return !isDashboardOrigin(request.getUrl());
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            if (isDashboardOrigin(request.getUrl())) return null;
            return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
                    Collections.emptyMap(), null);
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            if (isDashboardOrigin(Uri.parse(url))) {
                loadingUrl = url;
            } else {
                view.stopLoading();
                showError(DASHBOARD);
            }
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) showError(request.getUrl().toString());
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
            if (request.isForMainFrame()) showError(request.getUrl().toString());
        }

        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
            handler.cancel();
            if (loadingUrl.equals(error.getUrl()) || error.getUrl().equals(view.getUrl())) {
                showError(error.getUrl());
            }
        }
    }

    @Override
    public void onBackPressed() {
        WebBackForwardList history = dashboard.copyBackForwardList();
        int current = history.getCurrentIndex();
        if (current <= 0) {
            super.onBackPressed();
            return;
        }

        int offset = backOffset(current,
                Uri.parse(history.getItemAtIndex(current).getUrl()).getPath(),
                Uri.parse(history.getItemAtIndex(current - 1).getUrl()).getPath());
        hideError();
        dashboard.goBackOrForward(offset);
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        Bundle history = new Bundle();
        dashboard.saveState(history);
        state.putBundle("riwayat", history);
        state.putString("gagal", failedUrl);
    }

    @Override
    protected void onDestroy() {
        ((ViewGroup) dashboard.getParent()).removeView(dashboard);
        dashboard.destroy();
        super.onDestroy();
    }
}
