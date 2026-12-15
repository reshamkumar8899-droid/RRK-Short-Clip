package com.rrkclips.app;

import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.webkit.JavascriptInterface;
import androidx.activity.EdgeToEdge;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.SystemBarStyle;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    private volatile String shared = "";

    /** The page asks for the link, so none is lost while it is still loading. */
    public class Share {

        @JavascriptInterface
        public String take() {
            String text = shared;
            shared = "";
            return text;
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // Light icons: the app is always dark.
        SystemBarStyle dark = SystemBarStyle.dark(Color.TRANSPARENT);
        EdgeToEdge.enable(this, dark, dark);
        if (savedInstanceState == null) keep(getIntent());
        getBridge().getWebView().addJavascriptInterface(new Share(), "RrkShare");
        // The page closes what is open on top; with nothing open, Back leaves the app.
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                getBridge().eval("Boolean(window.closeTop && window.closeTop())", (closed) -> {
                    if (!"true".equals(closed)) moveTaskToBack(true);
                });
            }
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (keep(intent)) {
            getBridge().eval("window.dispatchEvent(new Event('shared-link'))", null);
        }
    }

    private boolean keep(Intent intent) {
        if (intent == null || !Intent.ACTION_SEND.equals(intent.getAction())) return false;
        String text = intent.getStringExtra(Intent.EXTRA_TEXT);
        if (text == null) return false;
        shared = text;
        return true;
    }
}
