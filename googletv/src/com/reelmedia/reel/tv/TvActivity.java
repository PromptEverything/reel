package com.reelmedia.reel.tv;

import android.app.Activity;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Reel for Google TV (Android TV and Google TV).
 * Opens the Reel TV companion's remote-friendly page full screen, the same page the LG TV uses.
 * The page signs in to Reel itself and registers as a cast receiver, so the phone can send titles here.
 */
public class TvActivity extends Activity {
    static final String DEFAULT_SERVER="";
    static final String USER_AGENT_TOKEN=" ReelAndroidTV/1.0";
    private static final int BG=Color.rgb(11,14,19), PANEL=Color.rgb(25,29,36), FIELD=Color.rgb(36,41,50), GOLD=Color.rgb(234,183,85), WHITE=Color.rgb(240,242,246), MUTED=Color.rgb(160,166,176);
    // Back: leave the sign-in screen for the address screen; anywhere else, send the page the Escape key it already treats as Back.
    private static final String BACK_SCRIPT="(function(){var app=document.getElementById('app'),auth=document.getElementById('auth'),player=document.getElementById('player'),overlay=document.getElementById('overlay');"
        +"if(!app||!auth)return 'none';if(!auth.hidden&&(!player||player.hidden)&&(!overlay||overlay.hidden))return 'signin';"
        +"var target=document.activeElement||document.body;target.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',code:'Escape',keyCode:27,which:27,bubbles:true,cancelable:true}));return 'page';})()";
    private static final String PLAYING_SCRIPT="(function(){var v=document.getElementById('video'),p=document.getElementById('player');return !!(v&&p&&!p.hidden&&!v.paused&&!v.ended);})()";

    private FrameLayout root;
    private WebView web;
    private View fullScreen;
    private WebChromeClient.CustomViewCallback fullScreenCallback;
    private EditText address;
    private TextView status;
    private Button connect;
    private SharedPreferences preferences;
    private int attempt=0;
    private boolean resumed=false;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final Runnable keepAwakeCheck=new Runnable(){@Override public void run(){checkPlayback();}};

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        preferences=getSharedPreferences("reel-tv",MODE_PRIVATE);
        WebView.setWebContentsDebuggingEnabled(false);
        root=new FrameLayout(this);root.setBackgroundColor(BG);setContentView(root);
        boolean saved=!preferences.getString("server","").isEmpty();
        showConnect(saved?"Connecting to your library…":"");
        if(saved)connect();
    }

    // ---- Address screen -------------------------------------------------------------------

    private int dp(int value){return (int)(value*getResources().getDisplayMetrics().density+.5f);}
    private TextView text(String value,int size,int color,boolean bold){
        TextView view=new TextView(this);view.setText(value);view.setTextSize(size);view.setTextColor(color);view.setPadding(0,dp(6),0,dp(6));
        if(bold)view.setTypeface(Typeface.DEFAULT_BOLD);
        return view;
    }
    private GradientDrawable rounded(int fill,int strokeWidth,int strokeColor){
        GradientDrawable shape=new GradientDrawable();shape.setColor(fill);shape.setCornerRadius(dp(8));
        if(strokeWidth>0)shape.setStroke(strokeWidth,strokeColor);
        return shape;
    }
    private StateListDrawable focusable(GradientDrawable focused,GradientDrawable normal){
        StateListDrawable states=new StateListDrawable();
        states.addState(new int[]{android.R.attr.state_focused},focused);
        states.addState(new int[]{},normal);
        return states;
    }
    private void showConnect(String message) {
        attempt++;disposeWeb();root.removeAllViews();
        LinearLayout panel=new LinearLayout(this);panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(44),dp(32),dp(44),dp(32));panel.setBackground(rounded(PANEL,0,0));
        root.addView(panel,new FrameLayout.LayoutParams(dp(600),FrameLayout.LayoutParams.WRAP_CONTENT,Gravity.CENTER));
        panel.addView(text("reel.",40,GOLD,true));
        panel.addView(text("Your collection. The big screen.",20,WHITE,false));
        TextView label=text("Reel TV companion address",14,MUTED,false);label.setPadding(0,dp(18),0,dp(6));panel.addView(label);
        address=new EditText(this);address.setSingleLine(true);address.setTextSize(18);address.setTextColor(WHITE);address.setHintTextColor(MUTED);
        address.setHint("TV companion address");address.setText(preferences.getString("server",DEFAULT_SERVER));
        address.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);address.setImeOptions(EditorInfo.IME_ACTION_GO);
        address.setPadding(dp(14),dp(10),dp(14),dp(10));
        address.setBackground(focusable(rounded(FIELD,dp(3),GOLD),rounded(FIELD,dp(1),Color.rgb(70,76,88))));
        address.setOnEditorActionListener((view,id,event)->{if(id==EditorInfo.IME_ACTION_GO||id==EditorInfo.IME_ACTION_DONE){connect();return true;}return false;});
        panel.addView(address,new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,LinearLayout.LayoutParams.WRAP_CONTENT));
        status=text(message.isEmpty()?"Enter your Reel TV companion address. The default port is 8098.":message,15,message.isEmpty()?MUTED:WHITE,false);
        status.setPadding(0,dp(14),0,dp(14));panel.addView(status);
        connect=new Button(this);connect.setText("Connect");connect.setAllCaps(false);connect.setTextSize(18);
        connect.setBackground(focusable(rounded(GOLD,0,0),rounded(FIELD,0,0)));
        connect.setTextColor(new ColorStateList(new int[][]{{android.R.attr.state_focused},{}},new int[]{BG,WHITE}));
        connect.setOnClickListener(view->connect());
        panel.addView(connect,new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,dp(54)));
        panel.addView(text("Allow this TV’s private address in the gateway and firewall settings.",13,MUTED,false));
        if (address.length()==0) address.requestFocus(); else connect.requestFocus();
    }

    private void connect() {
        final String base;
        try {base=TvAddress.normalize(address.getText().toString());}
        catch(IllegalArgumentException e){status.setText(e.getMessage());status.setTextColor(WHITE);return;}
        final int ticket=++attempt;
        connect.setEnabled(false);status.setText("Checking "+base+" …");status.setTextColor(MUTED);
        new Thread(()->{
            String error=null;
            try {checkServer(base);}
            catch(IOException e){error=e.getMessage();}
            final String result=error;
            runOnUiThread(()->{
                if(isFinishing()||ticket!=attempt)return;
                connect.setEnabled(true);
                if(result!=null){status.setText(result);status.setTextColor(WHITE);connect.requestFocus();return;}
                String old=preferences.getString("server","");
                preferences.edit().putString("server",base).apply();
                if(!old.isEmpty()&&!old.equals(base)){
                    // A different server: drop the old sign-in and saved cast identity.
                    WebStorage.getInstance().deleteAllData();
                    CookieManager.getInstance().removeAllCookies(done->{if(ticket==attempt&&!isFinishing())openServer(base);});
                }else openServer(base);
            });
        },"reel-tv-connect").start();
    }

    private static String unreachable(String base){
        return "Cannot reach the Reel TV companion at "+base+". Check that the Reel computer is on. If this is the first time, or this TV's network address changed, check the gateway allowlist and firewall settings.";
    }

    private static void checkServer(String base) throws IOException {
        HttpURLConnection c=(HttpURLConnection)new URL(base+"/api/status").openConnection();
        try {
            c.setConnectTimeout(8000);c.setReadTimeout(8000);c.setInstanceFollowRedirects(false);c.setRequestProperty("Accept","application/json");
            int code;
            try {code=c.getResponseCode();} catch(IOException e){throw new IOException(unreachable(base));}
            if(code==502)throw new IOException("The TV companion answered, but Reel itself is not running on that computer.");
            if(code!=200)throw new IOException("That address answered, but not as the Reel TV companion (HTTP "+code+"). The companion uses port 8098.");
            JSONObject data=new JSONObject(readLimited(c.getInputStream(),16384));
            if(!"ReelMedia".equals(data.optString("app"))||data.optInt("apiVersion")!=1)throw new IOException("That address is not a compatible Reel server.");
            if(data.optBoolean("setupRequired"))throw new IOException("Finish setting up Reel on the computer first, then connect again.");
        } catch(JSONException e) {
            throw new IOException("That address is not a Reel server.");
        } finally {c.disconnect();}
    }

    private static String readLimited(InputStream stream,int limit) throws IOException {
        try(InputStream in=stream;ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buffer=new byte[8192];int n;
            while((n=in.read(buffer))!=-1){out.write(buffer,0,n);if(out.size()>limit)throw new IOException("Unexpected server response.");}
            return out.toString("UTF-8");
        }
    }

    // ---- Reel TV page ---------------------------------------------------------------------

    /** The page uses this to close the app from its "Exit Reel" button. Nothing else crosses into the app. */
    private final class Bridge {
        @JavascriptInterface public void exit(){runOnUiThread(()->{if(!isFinishing())finish();});}
    }

    @android.annotation.SuppressLint({"SetJavaScriptEnabled","JavascriptInterface","AddJavascriptInterface"})
    private void openServer(final String origin) {
        root.removeAllViews();
        final WebView view=new WebView(this);web=view;
        view.setBackgroundColor(BG);root.addView(view,new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT,FrameLayout.LayoutParams.MATCH_PARENT));
        WebSettings s=view.getSettings();
        s.setJavaScriptEnabled(true);s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false); // a title sent from the phone starts without a button press
        s.setAllowFileAccess(false);s.setAllowContentAccess(false);s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false);s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setUseWideViewPort(true);s.setLoadWithOverviewMode(true);s.setSupportZoom(false);s.setBuiltInZoomControls(false);s.setDisplayZoomControls(false);s.setTextZoom(100);
        s.setUserAgentString(s.getUserAgentString()+USER_AGENT_TOKEN);
        CookieManager.getInstance().setAcceptCookie(true);CookieManager.getInstance().setAcceptThirdPartyCookies(view,false);
        view.addJavascriptInterface(new Bridge(),"ReelAndroidTV");
        view.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView v,WebResourceRequest r){return !TvAddress.sameOrigin(origin,r.getUrl().toString());}
            @Override public WebResourceResponse shouldInterceptRequest(WebView v,WebResourceRequest r){
                Uri url=r.getUrl();String scheme=url.getScheme();
                boolean network="http".equalsIgnoreCase(scheme)||"https".equalsIgnoreCase(scheme)||"ws".equalsIgnoreCase(scheme)||"wss".equalsIgnoreCase(scheme);
                if(network&&!TvAddress.sameOrigin(origin,url.toString()))
                    return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",null,new ByteArrayInputStream(new byte[0]));
                if(network&&r.isForMainFrame()&&"GET".equals(r.getMethod())&&TvAddress.isTvPage(url.getPath()))return tvPage(url.toString());
                return null;
            }
            @Override public void onPageFinished(WebView v,String url){if(v==web)v.requestFocus();}
            @Override public void onReceivedError(WebView v,WebResourceRequest r,WebResourceError e){if(v==web&&r.isForMainFrame())later(unreachable(origin));}
            @Override public void onReceivedHttpError(WebView v,WebResourceRequest r,WebResourceResponse response){if(v==web&&r.isForMainFrame()&&response.getStatusCode()>=400)later("The Reel TV companion could not open its page (HTTP "+response.getStatusCode()+").");}
            @Override public void onReceivedSslError(WebView v,SslErrorHandler handler,SslError error){handler.cancel();if(v==web)later("The secure connection to "+origin+" could not be verified.");}
            @Override public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail detail){if(v==web)later("The Reel view stopped. Choose Connect to pick up where you left off.");return true;}
        });
        view.setWebChromeClient(new WebChromeClient(){
            @Override public void onPermissionRequest(PermissionRequest request){request.deny();}
            // Without this, Android draws a grey play button on every video before it starts.
            @Override public Bitmap getDefaultVideoPoster(){return Bitmap.createBitmap(1,1,Bitmap.Config.ARGB_8888);}
            @Override public void onShowCustomView(View custom,CustomViewCallback callback){
                if(fullScreen!=null||view!=web){callback.onCustomViewHidden();return;}
                fullScreen=custom;fullScreenCallback=callback;custom.setBackgroundColor(Color.BLACK);
                root.addView(custom,new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT,FrameLayout.LayoutParams.MATCH_PARENT));
                custom.requestFocus();
            }
            @Override public void onHideCustomView(){hideFullScreen();}
        });
        view.loadUrl(origin+"/tv/");
        view.requestFocus();
        scheduleKeepAwake();
    }

    /** Fetches the TV page and lays it out at 1280 CSS pixels; Google TV's WebView would otherwise use 960 and the narrow layout. */
    private static WebResourceResponse tvPage(String url){
        HttpURLConnection c=null;
        try {
            c=(HttpURLConnection)new URL(url).openConnection();
            c.setConnectTimeout(8000);c.setReadTimeout(10000);c.setInstanceFollowRedirects(false);c.setRequestProperty("Accept","text/html");
            String type=c.getContentType();
            if(c.getResponseCode()!=200||type==null||!type.toLowerCase(java.util.Locale.ROOT).startsWith("text/html"))return null;
            String html=TvAddress.tvViewport(readLimited(c.getInputStream(),512*1024));
            Map<String,String> headers=new HashMap<>();
            for(String name:new String[]{"Content-Security-Policy","X-Content-Type-Options","Referrer-Policy","Cache-Control","X-Frame-Options"}){
                String value=c.getHeaderField(name);if(value!=null)headers.put(name,value);
            }
            return new WebResourceResponse("text/html","UTF-8",200,"OK",headers,new ByteArrayInputStream(html.getBytes(StandardCharsets.UTF_8)));
        } catch(IOException e) {
            return null; // let the WebView load it normally and report the failure itself
        } finally {if(c!=null)c.disconnect();}
    }

    private void later(String message){handler.post(()->{if(!isFinishing()&&web!=null)showConnect(message);});}

    private void hideFullScreen(){
        if(fullScreen==null)return;
        View old=fullScreen;WebChromeClient.CustomViewCallback callback=fullScreenCallback;
        fullScreen=null;fullScreenCallback=null;
        root.removeView(old);
        if(callback!=null)callback.onCustomViewHidden();
        if(web!=null)web.requestFocus();
    }

    private void disposeWeb(){
        handler.removeCallbacks(keepAwakeCheck);setKeepAwake(false);
        if(fullScreen!=null){root.removeView(fullScreen);fullScreen=null;fullScreenCallback=null;}
        if(web!=null){
            WebView old=web;web=null;
            root.removeView(old);old.stopLoading();old.removeJavascriptInterface("ReelAndroidTV");old.destroy();
        }
    }

    // ---- Remote, screen and lifecycle -----------------------------------------------------

    @Override public boolean dispatchKeyEvent(KeyEvent event){
        if(event.getKeyCode()==KeyEvent.KEYCODE_BACK&&web!=null){
            if(event.getAction()==KeyEvent.ACTION_UP&&!event.isCanceled()){
                if(fullScreen!=null)hideFullScreen();
                else pageBack();
            }
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    private void pageBack(){
        final WebView current=web;
        current.evaluateJavascript(BACK_SCRIPT,result->{
            if(current!=web||isFinishing())return;
            if(!"\"page\"".equals(result))showConnect("");
        });
    }

    // Keep the TV from starting its screensaver during playback, and only then.
    private void scheduleKeepAwake(){handler.removeCallbacks(keepAwakeCheck);if(web!=null&&resumed)handler.postDelayed(keepAwakeCheck,4000);}
    private void checkPlayback(){
        final WebView current=web;
        if(current==null||!resumed){setKeepAwake(false);return;}
        current.evaluateJavascript(PLAYING_SCRIPT,result->{
            if(current!=web)return;
            setKeepAwake("true".equals(result));
            scheduleKeepAwake();
        });
    }
    private void setKeepAwake(boolean on){
        if(on)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    @Override protected void onResume(){super.onResume();resumed=true;if(web!=null)web.onResume();scheduleKeepAwake();}
    @Override protected void onPause(){
        resumed=false;handler.removeCallbacks(keepAwakeCheck);setKeepAwake(false);
        if(web!=null){CookieManager.getInstance().flush();web.onPause();}
        super.onPause();
    }
    @Override protected void onDestroy(){attempt++;handler.removeCallbacksAndMessages(null);disposeWeb();super.onDestroy();}
}
