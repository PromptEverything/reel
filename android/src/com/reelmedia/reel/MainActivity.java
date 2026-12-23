package com.reelmedia.reel;

import android.app.*;
import android.os.*;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.text.InputType;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.net.Uri;
import android.net.http.SslError;
import android.content.*;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.io.*;
import org.json.JSONObject;
import static com.reelmedia.reel.ReelUi.*;

/** Reel's native connection shell and private, origin-restricted media surface. */
public class MainActivity extends Activity {
    private LinearLayout root,bar; private FrameLayout content; private WebView web;
    private View fullScreen; private WebChromeClient.CustomViewCallback fullScreenCallback;
    private static final int AUDIO_PICKER_REQUEST=8207;
    private ValueCallback<Uri[]> audioPickerCallback;
    private int previousOrientation, previousSystemUi, previousWindowFlags, previousCutoutMode;
    private String playerCss, playerScript;
    private EditText address; private TextView status; private Button connect; private String server=""; private int attempt=0;
    private android.content.SharedPreferences preferences;
    private FrameLayout stage;
    private LaunchView launch;
    private final Handler launchHandler=new Handler(Looper.getMainLooper());
    private int launchGeneration=0;
    private String serverVersion="unknown";
    private boolean posterUpdateNeeded=false;
    private TextView updateNotice;
    private RemoteScreen remote;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);preferences=getSharedPreferences("reel",MODE_PRIVATE);
        getWindow().setStatusBarColor(BG);getWindow().setNavigationBarColor(BG);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        if(Build.VERSION.SDK_INT>=30)getWindow().setDecorFitsSystemWindows(false);
        else getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE|View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN|View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        try {playerCss=readAsset("player-fullscreen.css");playerScript=readAsset("player-fullscreen.js");}
        catch(IOException e){throw new IllegalStateException("Reel player assets are missing. Reinstall the APK.",e);}
        WebView.setWebContentsDebuggingEnabled(false);
        stage=new FrameLayout(this);stage.setBackgroundColor(BG);setContentView(stage);
        root=new LinearLayout(this);root.setOrientation(LinearLayout.VERTICAL);root.setBackgroundColor(BG);stage.addView(root,new FrameLayout.LayoutParams(-1,-1));
        root.setOnApplyWindowInsetsListener((v,insets)->{if(fullScreen!=null)v.setPadding(0,0,0,0);else v.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());return insets;});
        content=new FrameLayout(this);showConnect("");
        // An explicitly configured private build may provide an initial address.
        if(!savedOrDefaultServer().isEmpty())connect();
    }
    private void showLaunch(){
        launchGeneration++;
        if(launch!=null)stage.removeView(launch);
        launch=new LaunchView(this);stage.addView(launch,new FrameLayout.LayoutParams(-1,-1));
        final int generation=launchGeneration;
        launchHandler.postDelayed(()->{if(launch!=null&&generation==launchGeneration&&!isFinishing())showConnect("Connecting took too long. "+reachHint());},22000);
    }
    private String savedOrDefaultServer(){return preferences.getString("server",BuildInfo.DEFAULT_SERVER);}
    private String appVersion(){try{return getPackageManager().getPackageInfo(getPackageName(),0).versionName;}catch(Exception e){return "unknown";}}
    /** What to check when Reel cannot be reached, naming this phone's Wi-Fi address when it has one. */
    private String reachHint(){
        String phone=PhoneAddress.wifi(this);
        if(phone==null)return "This phone is not on Wi-Fi. At home, join the home Wi-Fi; away from home, turn on your mesh VPN. Then try again.";
        return "Check that the Reel computer is on. If this phone has not connected before, the Reel computer must allow it first: its Wi-Fi address is "+phone+".";
    }
    /** A Reel answer that is not a working server; its message is shown as is. */
    private static final class ReelResponseException extends IOException{ReelResponseException(String message){super(message);}}
    private void dismissLaunch(){
        if(launch==null)return;
        stage.removeView(launch);
        launch=null;
    }
    private void awaitLibrary(WebView current,int remaining){
        if(current!=web||launch==null||isFinishing())return;
        current.evaluateJavascript("Boolean(window.ReelLaunchReady || (!document.getElementById('reel-launch') && ((document.querySelector('#main')?.children.length>0) || (document.querySelector('#auth') && !document.querySelector('#auth').hidden && document.querySelector('#login-error')?.textContent))))",result->{
            if(current!=web||isFinishing())return;
            if("true".equals(result)||remaining<=0)dismissLaunch();
            else launchHandler.postDelayed(()->awaitLibrary(current,remaining-1),100);
        });
    }
    private int dp(int value){return (int)(value*getResources().getDisplayMetrics().density+.5f);}
    private String readAsset(String name)throws IOException{
        try(InputStream in=getAssets().open(name);ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buffer=new byte[4096];int n;while((n=in.read(buffer))!=-1)out.write(buffer,0,n);
            return out.toString("UTF-8");
        }
    }
    // Bundle the media UI so an existing Reel 2.0 server needs no Windows update.
    // Only fixed local assets execute, with no JavaScript-to-Java bridge.
    private void installPlayerUi(WebView view,String url){
        if(view!=web||!ServerAddress.sameOrigin(server,url)||!ServerAddress.sameOrigin(server,view.getUrl()))return;
        view.evaluateJavascript("(()=>{if(location.origin!==new URL("+JSONObject.quote(server)+").origin||!document.querySelector('#player-shell'))return;document.documentElement.classList.add('reel-android-player');const old=document.getElementById('reel-player-style');const s=document.createElement('style');s.id='reel-player-style';s.textContent="+JSONObject.quote(playerCss)+";if(old)old.replaceWith(s);else document.head.appendChild(s);"+playerScript+"})()",null);
    }
    private void disposeWeb(){hideFullScreen();if(audioPickerCallback!=null){audioPickerCallback.onReceiveValue(null);audioPickerCallback=null;}if(web!=null){web.stopLoading();web.loadUrl("about:blank");web.destroy();web=null;}getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);}
    private LinearLayout.LayoutParams line(int top) {
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-1, -2);
        at.topMargin = dp(top);
        return at;
    }

    private Button shortcut(String title, RemoteButton.Icon icon) {
        Button button = button(this, title, 16, WHITE, PANEL, EDGE);
        button.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        button.setMinHeight(dp(56));
        button.setCompoundDrawablesRelative(new ReelIcon(this, icon, GOLD, 24), null,
                new ReelIcon(this, RemoteButton.Icon.RIGHT, MUTED, 18), null);
        button.setCompoundDrawablePadding(dp(12));
        return button;
    }

    /** A cropped film reel fades out above the form. It scrolls with the heading. */
    private LinearLayout connectionForm() {
        LinearLayout form = new LinearLayout(this) {
            private final Paint rim = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
                super.onSizeChanged(w, h, oldW, oldH);
                int side = Math.max(dp(24), (w - dp(500)) / 2);
                setPadding(side, dp(34), side, dp(22));
                rim.setStyle(Paint.Style.STROKE);
                rim.setStrokeWidth(dp(1));
                rim.setShader(new LinearGradient(0, 0, 0, dp(136), 0x5af2c577, 0x00f2c577, Shader.TileMode.CLAMP));
            }
            @Override protected void onDraw(Canvas canvas) {
                super.onDraw(canvas);
                float r = Math.min(getWidth() * .29f, dp(112));
                float x = getWidth() - .43f * r, y = .31f * r;
                canvas.drawCircle(x, y, r, rim);
                canvas.drawCircle(x, y, r * .91f, rim);
                canvas.drawCircle(x, y, r * .13f, rim);
                for (int i = 0; i < 5; i++) {
                    double angle = i * Math.PI * .4 + .2;
                    canvas.drawCircle(x + (float) Math.cos(angle) * r * .55f,
                            y + (float) Math.sin(angle) * r * .55f, r * .25f, rim);
                }
            }
        };
        GradientDrawable light = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[] { 0xff342a20, 0xff16181b, BG });
        light.setGradientType(GradientDrawable.RADIAL_GRADIENT);
        light.setGradientCenter(.95f, 0f);
        light.setGradientRadius(dp(290));
        form.setBackground(light);
        form.setWillNotDraw(false);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(24), dp(34), dp(24), dp(22));
        return form;
    }

    private void showConnect(String message) {
        attempt++;disposeWeb();root.removeAllViews();updateNotice=null;
        dismissLaunch();
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout form = connectionForm();
        scroll.addView(form, new ScrollView.LayoutParams(-1, -2));
        root.addView(scroll, new LinearLayout.LayoutParams(-1, -1));

        form.addView(LaunchView.wordmark(this), new LinearLayout.LayoutParams(-1, dp(42)));
        TextView heading = text(this, "Your collection.\nWherever you are.", 34, WHITE);
        heading.setTypeface(Typeface.DEFAULT_BOLD);
        heading.setLetterSpacing(-.045f);
        heading.setIncludeFontPadding(false);
        heading.setLineSpacing(0, .98f);
        if (Build.VERSION.SDK_INT >= 28) heading.setAccessibilityHeading(true);
        form.addView(heading, line(34));

        TextView label = text(this, "Reel computer address", 14, WHITE);
        label.setTypeface(MEDIUM);
        form.addView(label, line(30));
        address = field(this, BuildInfo.DEFAULT_SERVER.isEmpty() ? "Reel server address" : BuildInfo.DEFAULT_SERVER,
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setText(savedOrDefaultServer());
        address.setId(View.generateViewId());
        label.setLabelFor(address.getId());
        form.addView(address, line(8));

        status = text(this, "", 14, MUTED);
        status.setLineSpacing(0, 1.14f);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        if (message.isEmpty()) status.setText("At home, join the same Wi-Fi as your computer. Away, turn on your mesh VPN and use your computer’s VPN address.");
        else connectionStatus(message, true);
        form.addView(status, line(12));

        connect = button(this, "Connect to Reel", 16, BG, GOLD, 0);
        connect.setMinHeight(dp(54));
        connect.setOnClickListener(v -> connect());
        form.addView(connect, line(20));

        String phone = PhoneAddress.wifi(this);
        TextView phoneLine = text(this, phone == null ? "This phone is not on Wi-Fi right now." : "This phone’s Wi-Fi address: " + phone, 14, MUTED);
        if (phone != null) {
            SpannableStringBuilder value = new SpannableStringBuilder(phoneLine.getText());
            value.setSpan(new ForegroundColorSpan(WHITE), value.length() - phone.length(), value.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            phoneLine.setText(value);
            phoneLine.setCompoundDrawablesRelative(new ReelIcon(this, RemoteButton.Icon.WIFI, MUTED, 18), null, null, null);
            phoneLine.setCompoundDrawablePadding(dp(8));
        }
        phoneLine.setTextIsSelectable(true);
        phoneLine.setGravity(Gravity.CENTER_VERTICAL);
        form.addView(phoneLine, line(16));

        // Downloads and the remote stay available when the server cannot be reached.
        form.addView(new Space(this), new LinearLayout.LayoutParams(-1, dp(28), 1));
        Button offline = shortcut("Downloads", RemoteButton.Icon.DOWNLOAD);
        offline.setOnClickListener(v -> {
            String saved = savedOrDefaultServer();
            if (saved.isEmpty()) connectionStatus("Connect to Reel once to set up this phone’s downloads.", false);
            else DownloadsActivity.open(this, saved, null);
        });
        form.addView(offline);
        Button tvRemote = shortcut("TV remote", RemoteButton.Icon.REMOTE);
        tvRemote.setContentDescription("Open the TV remote");
        tvRemote.setOnClickListener(v -> openRemote());
        form.addView(tvRemote, line(10));
        Button help = shortcut("Connection help", RemoteButton.Icon.HELP);
        help.setOnClickListener(v -> showConnectionHelp(phone));
        form.addView(help, line(10));

        TextView privacy = text(this, "Reel connects directly to your server.\nNo Reel cloud account, ads or analytics.", 13, MUTED);
        privacy.setLineSpacing(0, 1.14f);
        privacy.setGravity(Gravity.CENTER);
        form.addView(privacy, line(24));
    }

    private void section(SpannableStringBuilder details, String heading, String value) {
        if (details.length() > 0) details.append("\n\n");
        details.append(heading, new ForegroundColorSpan(GOLD), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        details.append("\n").append(value);
    }

    private void showConnectionHelp(String phone) {
        SpannableStringBuilder help = new SpannableStringBuilder();
        section(help, "At home", "Join the same Wi-Fi as your Reel computer. The first time, give this phone’s Wi-Fi address"
                + (phone == null ? " (shown once you join Wi-Fi)" : " (" + phone + ")")
                + " to whoever runs Reel. They can allow it in the server and firewall settings."
                + "\n\nTap Connect to Reel and sign in with your Reel name and password.");
        section(help, "Away from home", "Turn on your mesh VPN on this phone and the computer. Use Enable-MeshVpn.ps1 "
                + "on the computer to allow the phone’s mesh VPN address. Enter http:// followed by the computer’s mesh VPN address and :8097.");
        help.append("\n\nIf this phone’s Wi-Fi address changes, allow the new one on the computer. A reserved address on the router keeps it the same.");
        new AlertDialog.Builder(this).setTitle("Connecting to Reel").setMessage(help).setPositiveButton("Got it", null).show();
    }

    private void connectionStatus(String message, boolean error) {
        status.setTextColor(error ? ERROR : MUTED);
        status.setText(message);
    }
    private void connect() {
        final String base;
        try {base=ServerAddress.normalize(address.getText().toString());}catch(IllegalArgumentException e){connectionStatus(e.getMessage(),true);dismissLaunch();return;}
        if(launch==null)showLaunch();
        final int ticket=++attempt;connect.setEnabled(false);connectionStatus("Checking your Reel server…",false);
        new Thread(()->{
            String error=null;
            String checkedVersion="unknown";boolean needsPosterUpdate=true;
            try {
                ServerAddress.verifyResolution(base);
                HttpURLConnection c=(HttpURLConnection)new URL(base+"/api/status").openConnection();
                try {
                    c.setConnectTimeout(8000);c.setReadTimeout(8000);c.setInstanceFollowRedirects(false);c.setRequestProperty("Accept","application/json");
                    if(c.getResponseCode()!=200)throw new ReelResponseException("The address did not return a Reel server. Check the address and port.");
                    ByteArrayOutputStream out=new ByteArrayOutputStream();byte[] buffer=new byte[1024];
                    try(InputStream in=c.getInputStream()){int n;while((n=in.read(buffer))!=-1){out.write(buffer,0,n);if(out.size()>16384)throw new ReelResponseException("Unexpected server response.");}}
                    JSONObject data=new JSONObject(out.toString("UTF-8"));
                    if(!data.optString("app").equals("ReelMedia") || data.optInt("apiVersion")!=1)throw new ReelResponseException("This address is not a compatible Reel server.");
                    if(data.optBoolean("setupRequired"))throw new ReelResponseException("Finish first-time setup in the browser on your Windows server, then connect again.");
                    checkedVersion=data.optString("version","unknown");
                    JSONObject features=data.optJSONObject("features");
                    needsPosterUpdate=features==null||features.optInt("posterArtwork",0)<2;
                }finally{c.disconnect();}
            } catch(ReelResponseException e){error=e.getMessage();}
            catch(org.json.JSONException e){error="This address is not a compatible Reel server.";}
            catch(IOException e){error="Cannot reach Reel at "+base+". "+reachHint();}
            catch(Exception e){error=e.getMessage()==null?"Cannot reach Reel at "+base+". "+reachHint():e.getMessage();}
            final String result=error;
            final String version=checkedVersion;final boolean needsUpdate=needsPosterUpdate;
            runOnUiThread(()->{if(isFinishing()||ticket!=attempt)return;connect.setEnabled(true);if(result!=null){connectionStatus(result,true);dismissLaunch();return;}
                serverVersion=version;posterUpdateNeeded=needsUpdate;
                String old=preferences.getString("server","");preferences.edit().putString("server",base).apply();
                if(!old.equals(base)){CookieManager.getInstance().removeAllCookies(done->{if(ticket==attempt&&!isFinishing())openServer(base);});WebStorage.getInstance().deleteAllData();}else openServer(base);
            });
        },"reel-connect").start();
    }
    private void showSettings() {
        String phone = PhoneAddress.wifi(this);
        SpannableStringBuilder details = new SpannableStringBuilder();
        section(details, "Server connection", server);
        section(details, "This phone’s Wi-Fi address", phone == null ? "Not on Wi-Fi" : phone);
        details.append("\n\nAndroid app ").append(appVersion()).append("\nWindows server ").append(serverVersion);
        details.append(posterUpdateNeeded ? "\n\nUpdate the Windows server to 2.1.1 or newer for corrected posters." : "\n\nPoster update installed.");
        new AlertDialog.Builder(this).setTitle("Settings").setMessage(details)
                .setPositiveButton("Change server", (d, w) -> showConnect(""))
                .setNeutralButton("Reload", (d, w) -> { showConnect(""); connect(); })
                .setNegativeButton("Close", null).show();
    }

    private ImageButton toolbarAction(String label, RemoteButton.Icon icon, Runnable action) {
        ImageButton button = new ImageButton(this);
        button.setContentDescription(label);
        button.setTooltipText(label);
        button.setScaleType(ImageView.ScaleType.CENTER);
        button.setImageDrawable(new ReelIcon(this, icon, WHITE, 23));
        button.setBackground(buttonBackground(this, BG, 0));
        button.setPadding(0, 0, 0, 0);
        button.setOnClickListener(v -> action.run());
        return button;
    }

    /** Keep all three actions at 48 dp without taking any extra room from the player. */
    private LinearLayout navigationBar() {
        LinearLayout header = new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(18), 0, dp(8), 0);
        header.setBackgroundColor(BG);
        header.addView(LaunchView.wordmark(this), new LinearLayout.LayoutParams(0, dp(30), 1));
        header.addView(toolbarAction("Downloads", RemoteButton.Icon.DOWNLOAD,
                () -> DownloadsActivity.open(this, server, null)), new LinearLayout.LayoutParams(dp(48), dp(48)));
        RemoteButton tv = new RemoteButton(this, RemoteButton.Icon.REMOTE, RemoteButton.Shape.FLAT, "TV remote")
                .colors(GOLD, PANEL).onPress(this::openRemote);
        header.addView(tv, new LinearLayout.LayoutParams(dp(48), dp(48)));
        header.addView(toolbarAction("Settings", RemoteButton.Icon.GEAR, this::showSettings),
                new LinearLayout.LayoutParams(dp(48), dp(48)));
        return header;
    }

    @android.annotation.SuppressLint("SetJavaScriptEnabled")
    private void openServer(String base) {
        server=base;root.removeAllViews();
        bar=navigationBar();
        root.addView(bar);
        updateNotice=null;
        if(posterUpdateNeeded){
            updateNotice=text(this,"Windows poster update required · Tap for steps",13,GOLD);updateNotice.setFocusable(true);updateNotice.setPadding(dp(14),dp(10),dp(14),dp(10));updateNotice.setBackground(buttonBackground(this,PANEL,0));
            updateNotice.setOnClickListener(v->new AlertDialog.Builder(this).setTitle("Update posters on Windows").setMessage("Update Reel on the server, then reconnect this phone. Set up local artwork or configure TMDB in Server > Movie & TV posters.").setPositiveButton("Got it",null).show());
            root.addView(updateNotice,new LinearLayout.LayoutParams(-1,-2));
        }
        content=new FrameLayout(this);root.addView(content,new LinearLayout.LayoutParams(-1,0,1));
        web=new WebView(this);web.setBackgroundColor(BG);content.addView(web,new FrameLayout.LayoutParams(-1,-1));
        WebSettings s=web.getSettings();s.setUserAgentString(s.getUserAgentString()+" ReelOffline/1");s.setJavaScriptEnabled(true);s.setDomStorageEnabled(true);s.setMediaPlaybackRequiresUserGesture(false);s.setAllowFileAccess(false);s.setAllowContentAccess(true);s.setAllowFileAccessFromFileURLs(false);s.setAllowUniversalAccessFromFileURLs(false);s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);s.setSafeBrowsingEnabled(true);s.setSupportMultipleWindows(false);s.setJavaScriptCanOpenWindowsAutomatically(false);
        // Honor Reel's no-store API responses and immutable, versioned assets.
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        CookieManager.getInstance().setAcceptCookie(true);CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
        web.setWebViewClient(new WebViewClient(){
            @Override public void onPageFinished(WebView v,String url){installPlayerUi(v,url);awaitLibrary(v,80);}
            @Override public void onPageStarted(WebView v,String url,android.graphics.Bitmap icon){hideFullScreen();}
            @Override public boolean shouldOverrideUrlLoading(WebView v,WebResourceRequest r){
                if(v!=web||!ServerAddress.sameOrigin(server,r.getUrl().toString()))return true;
                String path=r.getUrl().getPath();
                if(r.isForMainFrame() && path!=null && path.matches("/phone-download/[a-f0-9]{32}")){
                    DownloadsActivity.open(MainActivity.this,server,path.substring("/phone-download/".length()));return true;
                }
                return false;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView v,WebResourceRequest r){
                if(!ServerAddress.sameOrigin(server,r.getUrl().toString()))return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",null,new ByteArrayInputStream(new byte[0]));
                // Substitute before execution: an older server's player script must
                // not install competing listeners ahead of the bundled version.
                if("GET".equals(r.getMethod())){
                    String path=r.getUrl().getPath();
                    if("/player-fullscreen.js".equals(path))return bundledResponse("application/javascript","document.documentElement.classList.add('reel-android-player');\n"+playerScript);
                    if("/player-fullscreen.css".equals(path))return bundledResponse("text/css",playerCss);
                }
                return null;
            }
            @Override public void onReceivedSslError(WebView v,SslErrorHandler handler,SslError error){handler.cancel();showConnect("TLS certificate validation failed. Use a certificate trusted by Android, or the computer's Wi-Fi or mesh VPN IPv4 address over http.");}
            @Override public void onReceivedError(WebView v,WebResourceRequest r,WebResourceError e){if(r.isForMainFrame())showConnect("Connection lost. "+reachHint());}
            @Override public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail detail){showConnect("The media view stopped. Reconnect to resume from your saved position.");return true;}
        });
        web.setWebChromeClient(new WebChromeClient(){
            @Override public void onShowCustomView(View view,CustomViewCallback callback){showFullScreen(view,callback);}
            @Override public void onHideCustomView(){hideFullScreen();}
            @Override public void onPermissionRequest(PermissionRequest request){request.deny();}
            @Override public boolean onShowFileChooser(WebView view,ValueCallback<Uri[]> callback,FileChooserParams params){
                if(audioPickerCallback!=null){audioPickerCallback.onReceiveValue(null);audioPickerCallback=null;}
                if(view!=web||!ServerAddress.sameOrigin(server,view.getUrl())||(params.getMode()!=FileChooserParams.MODE_OPEN&&params.getMode()!=FileChooserParams.MODE_OPEN_MULTIPLE)){callback.onReceiveValue(null);return true;}
                audioPickerCallback=callback;
                Intent picker=new Intent(Intent.ACTION_OPEN_DOCUMENT);
                picker.addCategory(Intent.CATEGORY_OPENABLE);
                picker.setType("audio/*");
                picker.putExtra(Intent.EXTRA_ALLOW_MULTIPLE,params.getMode()==FileChooserParams.MODE_OPEN_MULTIPLE);
                picker.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                try{startActivityForResult(picker,AUDIO_PICKER_REQUEST);}
                catch(ActivityNotFoundException error){audioPickerCallback.onReceiveValue(null);audioPickerCallback=null;Toast.makeText(MainActivity.this,"No audio file picker is available.",Toast.LENGTH_LONG).show();}
                return true;
            }
        });
        web.loadUrl(server+"/");
    }
    private WebResourceResponse bundledResponse(String mime,String text){
        return new WebResourceResponse(mime,"UTF-8",new ByteArrayInputStream(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
    }
    @Override protected void onActivityResult(int requestCode,int resultCode,Intent data){
        if(requestCode==AUDIO_PICKER_REQUEST){
            ValueCallback<Uri[]> callback=audioPickerCallback;audioPickerCallback=null;
            if(callback!=null){
                Uri[] selected=WebChromeClient.FileChooserParams.parseResult(resultCode,data);
                if(selected!=null){
                    java.util.ArrayList<Uri> audio=new java.util.ArrayList<>();
                    for(Uri uri:selected)if(uri!=null&&"content".equals(uri.getScheme()))audio.add(uri);
                    selected=audio.isEmpty()?null:audio.toArray(new Uri[0]);
                }
                callback.onReceiveValue(selected);
            }
            return;
        }
        super.onActivityResult(requestCode,resultCode,data);
    }
    private void showFullScreen(View view,WebChromeClient.CustomViewCallback callback){
        if(fullScreen!=null){callback.onCustomViewHidden();return;}
        previousOrientation=getRequestedOrientation();
        previousSystemUi=getWindow().getDecorView().getSystemUiVisibility();
        previousWindowFlags=getWindow().getAttributes().flags;
        if(Build.VERSION.SDK_INT>=28)previousCutoutMode=getWindow().getAttributes().layoutInDisplayCutoutMode;
        fullScreen=view;fullScreenCallback=callback;
        view.setBackgroundColor(Color.BLACK);
        // Use the window's full content area, outside the padded connection shell.
        ((FrameLayout)findViewById(android.R.id.content)).addView(view,new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
        if(bar!=null)bar.setVisibility(View.GONE);
        if(updateNotice!=null)updateNotice.setVisibility(View.GONE);
        root.setPadding(0,0,0,0);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN|WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if(Build.VERSION.SDK_INT>=28){WindowManager.LayoutParams p=getWindow().getAttributes();p.layoutInDisplayCutoutMode=Build.VERSION.SDK_INT>=30?WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS:WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;getWindow().setAttributes(p);}
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
        applyImmersiveMode();view.requestFocus();view.requestApplyInsets();
    }
    private void applyImmersiveMode(){
        if(fullScreen==null)return;
        if(Build.VERSION.SDK_INT>=30){
            WindowInsetsController controller=getWindow().getInsetsController();
            if(controller!=null){controller.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);controller.hide(WindowInsets.Type.systemBars());}
        }else getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE|View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN|View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION|View.SYSTEM_UI_FLAG_FULLSCREEN|View.SYSTEM_UI_FLAG_HIDE_NAVIGATION|View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }
    private void hideFullScreen(){
        if(fullScreen==null)return;
        View old=fullScreen;WebChromeClient.CustomViewCallback callback=fullScreenCallback;
        // Clear state before notifying WebView, whose callback may re-enter here.
        fullScreen=null;fullScreenCallback=null;
        if(old.getParent() instanceof ViewGroup)((ViewGroup)old.getParent()).removeView(old);
        int mask=WindowManager.LayoutParams.FLAG_FULLSCREEN|WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        getWindow().setFlags(previousWindowFlags&mask,mask);
        if(Build.VERSION.SDK_INT>=28){WindowManager.LayoutParams p=getWindow().getAttributes();p.layoutInDisplayCutoutMode=previousCutoutMode;getWindow().setAttributes(p);}
        getWindow().getDecorView().setSystemUiVisibility(previousSystemUi);
        if(Build.VERSION.SDK_INT>=30){WindowInsetsController controller=getWindow().getInsetsController();if(controller!=null)controller.show(WindowInsets.Type.systemBars());}
        if(bar!=null)bar.setVisibility(View.VISIBLE);
        if(updateNotice!=null)updateNotice.setVisibility(View.VISIBLE);
        if(callback!=null)callback.onCustomViewHidden();
        setRequestedOrientation(previousOrientation);root.requestApplyInsets();
        if(web!=null)web.requestFocus();
    }
    @Override public void onConfigurationChanged(Configuration config){super.onConfigurationChanged(config);applyImmersiveMode();root.requestApplyInsets();}
    @Override public void onWindowFocusChanged(boolean hasFocus){super.onWindowFocusChanged(hasFocus);if(hasFocus)applyImmersiveMode();}
    /** The TV remote covers the app (the media view keeps its place underneath). */
    private void openRemote(){
        if(remote==null){
            remote=new RemoteScreen(this,preferences,this::closeRemote);
            remote.setVisibility(View.GONE);
            stage.addView(remote,stage.indexOfChild(root)+1,new FrameLayout.LayoutParams(-1,-1));
        }
        remote.show();
    }
    private void closeRemote(){if(remote!=null)remote.hide();}
    private boolean remoteOpen(){return remote!=null&&remote.open();}
    @Override public boolean dispatchKeyEvent(KeyEvent event){
        if(remoteOpen()&&remote.volumeKey(event))return true;
        return super.dispatchKeyEvent(event);
    }
    @Override public void onBackPressed(){
        if(remoteOpen()){remote.back();return;}
        if(launch!=null){showConnect("Connection cancelled. You can reconnect or change the server address.");return;}
        if(web!=null){
            final WebView current=web;
            current.evaluateJavascript("(()=>{const artwork=document.querySelector('#poster-picker');if(artwork?.open){artwork.close();return true}if(window.ReelPlayerUi)return ReelPlayerUi.handleBack();for(const pair of [['#player','#close-player'],['#detail','#close-detail']]){const p=document.querySelector(pair[0]);if(p&&p.open){document.querySelector(pair[1]).click();return true}}return false})()",result->{
                if(current!=web||isFinishing())return;
                if(!"true".equals(result)){
                    if(fullScreen!=null){hideFullScreen();return;}
                    new AlertDialog.Builder(this).setMessage("Leave Reel?").setPositiveButton("Leave",(d,w)->finish()).setNegativeButton("Stay",null).show();
                }
            });return;
        }
        if(fullScreen!=null){hideFullScreen();return;}
        super.onBackPressed();
    }
    @Override protected void onPause(){if(remote!=null)remote.pause();if(web!=null){web.evaluateJavascript("document.querySelectorAll('video').forEach(v=>v.pause())",null);CookieManager.getInstance().flush();web.onPause();}super.onPause();}
    @Override protected void onResume(){super.onResume();if(web!=null)web.onResume();if(remote!=null)remote.resume();applyImmersiveMode();}
    @Override protected void onDestroy(){attempt++;launchHandler.removeCallbacksAndMessages(null);disposeWeb();if(remote!=null)remote.destroy();super.onDestroy();}
}
