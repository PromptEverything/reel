package com.reelmedia.reel;

import android.app.*;
import android.content.*;
import android.graphics.Typeface;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.File;
import java.util.ArrayList;
import android.text.format.Formatter;
import org.json.*;
import static com.reelmedia.reel.ReelUi.*;

public final class DownloadsActivity extends Activity {
    private OfflineStore store;
    private String server,user;
    private LinearLayout list;
    private TextView status;
    private VideoView video;
    private OfflineControls controls;
    private JSONObject playing;
    private boolean completed,started,resumed;
    private long nextConversionCheck;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final Runnable refresh=new Runnable(){public void run(){if(video==null)rows();else save();handler.postDelayed(this,5000);}};
    public static void open(Activity parent,String server,String item){
        parent.startActivity(new Intent(parent,DownloadsActivity.class).putExtra("server",server).putExtra("item",item));
    }
    protected void onCreate(Bundle saved){
        super.onCreate(saved);store=OfflineStore.shared(this);server=getIntent().getStringExtra("server");
        if(server==null||server.isEmpty()){finish();return;}
        user=store.remembered(server);library();String item=saved==null?getIntent().getStringExtra("item"):null;
        new Thread(()->{
            try{
                OfflineStore.Session session=new OfflineStore.Session(server,store);
                JSONObject detail=item==null?null:(JSONObject)session.json("/api/items/"+item,null);
                runOnUiThread(()->{if(isFinishing()||isDestroyed())return;user=session.user;rows();DownloadJob.schedule(this);if(detail!=null)quality(session,detail);});
            }catch(Exception e){runOnUiThread(()->{if(!isDestroyed()&&video==null)status.setText(user.isEmpty()?"Connect and sign in to open your downloads.":item==null?"Offline library":"Connect to Reel to add this download.");});}
        },"reel-offline-account").start();
    }
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private void library() {
        if (controls != null) { controls.close(); controls = null; }
        video = null;
        playing = null;
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        scroll.setFitsSystemWindows(true);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(16), dp(12), dp(16), dp(24));
        scroll.addView(column);
        setContentView(scroll);

        Button back = button(this, "Back to Reel", 15, GOLD, BG, 0);
        back.setCompoundDrawablesRelative(new ReelIcon(this, RemoteButton.Icon.CLOSE, GOLD, 19), null, null, null);
        back.setCompoundDrawablePadding(dp(8));
        back.setPaddingRelative(0, 0, dp(10), 0);
        back.setOnClickListener(v -> finish());
        column.addView(back, new LinearLayout.LayoutParams(-2, -2));
        TextView title = text(this, "Downloads", 30, WHITE);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setLetterSpacing(-.04f);
        title.setPadding(0, dp(10), 0, dp(4));
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        column.addView(title);
        status = text(this, "", 15, MUTED);
        status.setLineSpacing(0, 1.12f);
        column.addView(status);
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        column.addView(list);
        rows();
    }

    private void rows() {
        if (list == null || video != null) return;
        list.removeAllViews();
        if (user.isEmpty() || !user.equals(store.remembered(server))) {
            status.setText("Sign in to Reel to open your downloads.");
            return;
        }
        try {
            ArrayList<JSONObject> watched = new ArrayList<>();
            boolean preparing=false;
            long reclaim = 0;
            for (JSONObject row : store.entries(server, user)) {
                if ("Removed".equals(row.optString("state"))) continue;
                if (DownloadJob.PREPARING.equals(row.optString("state"))) preparing=true;
                if ("Ready".equals(row.optString("state")) && row.optInt("watched")==1) {
                    long bytes=store.media(row.getString("file")).length();
                    if (bytes>0) { watched.add(row); reclaim+=bytes; }
                }
                LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-1, -2);
                at.topMargin = dp(10);
                list.addView(downloadRow(row), at);
            }
            // Android may batch the next job for minutes even with Downloads open.
            if (resumed && preparing && SystemClock.elapsedRealtime()>=nextConversionCheck) {
                nextConversionCheck=SystemClock.elapsedRealtime()+30000;
                DownloadJob.checkNow(this);
            }
            if (!watched.isEmpty()) {
                Button review=button(this,"Review watched · "+Formatter.formatFileSize(this,reclaim),14,GOLD,PANEL,0);
                review.setOnClickListener(v -> reviewWatched(watched));
                list.addView(review,0);
            }
            status.setText(list.getChildCount() == 0 ? "Open a movie or episode in Reel and choose Download to phone." : "On this phone");
        } catch (JSONException e) { message(e); }
    }

    private void reviewWatched(ArrayList<JSONObject> watched) {
        String owner=user;
        boolean[] selected=new boolean[watched.size()];
        String[] labels=new String[watched.size()];
        for (int i=0;i<labels.length;i++) {
            JSONObject row=watched.get(i);
            labels[i]=row.optString("title")+" · "+Formatter.formatFileSize(this,store.media(row.optString("file")).length());
        }
        new AlertDialog.Builder(this).setTitle("Remove watched phone copies?")
            .setMultiChoiceItems(labels,selected,(d,i,checked)->selected[i]=checked)
            .setNegativeButton("Keep",null).setPositiveButton("Remove selected",(d,which)->{
                if (!owner.equals(user)||!owner.equals(store.remembered(server))) return;
                try {
                    for (JSONObject current:store.entries(server,owner)) {
                        if (!"Ready".equals(current.optString("state"))||current.optInt("watched")!=1) continue;
                        for (int i=0;i<selected.length;i++) {
                            if (selected[i]&&current.getString("file").equals(watched.get(i).getString("file"))) {
                                store.remove(current);
                                break;
                            }
                        }
                    }
                    rows();
                } catch (JSONException e) { message(e); }
            }).show();
    }

    private View downloadRow(JSONObject row) throws JSONException {
        String title = row.getString("title"), state = row.getString("state");
        boolean ready = "Ready".equals(state);
        LinearLayout line = new LinearLayout(this);
        line.setGravity(Gravity.CENTER_VERTICAL);
        line.setBackground(panel(this, PANEL, EDGE, 16));
        line.setPadding(dp(2), dp(2), dp(4), dp(2));

        LinearLayout item = new LinearLayout(this);
        item.setOrientation(LinearLayout.VERTICAL);
        item.setPadding(dp(12), dp(12), dp(8), dp(12));
        item.setBackground(buttonBackground(this, PANEL, 0));
        item.setFocusable(true);
        TextView name = text(this, title, 16, WHITE);
        name.setTypeface(MEDIUM);
        item.addView(name);
        String description = row.getString("quality") + "p · " + state;
        if (ready && row.optLong("changed")==0 && info(row).optBoolean("superseded"))
            description += " · Newer server position replaced offline progress";
        TextView metadata = text(this, description, 14, ready ? GOLD : MUTED);
        metadata.setPadding(0, dp(5), 0, 0);
        metadata.setCompoundDrawablePadding(dp(6));
        metadata.setCompoundDrawablesRelative(new ReelIcon(this, ready ? RemoteButton.Icon.PLAY : RemoteButton.Icon.DOWNLOAD,
                ready ? GOLD : MUTED, 15), null, null, null);
        item.addView(metadata);
        item.setContentDescription((ready ? "Play " : "") + title + ". " + description);
        item.setOnClickListener(v -> {
            if (ready) play(row);
            else if (DownloadJob.CONVERSION_FAILED.equals(state)) {
                if (!user.equals(store.remembered(server))) return;
                store.getWritableDatabase().execSQL("UPDATE downloads SET state=? WHERE file=? AND state=?",
                        new Object[]{DownloadJob.RETRY_REQUESTED,row.optString("file"),DownloadJob.CONVERSION_FAILED});
                DownloadJob.checkNow(this);
                rows();
            }
            else { DownloadJob.schedule(this); Toast.makeText(this, state, Toast.LENGTH_SHORT).show(); }
        });
        line.addView(item, new LinearLayout.LayoutParams(0, -2, 1));

        Button remove = button(this, "Remove", 14, MUTED, PANEL, 0);
        remove.setContentDescription("Remove " + title + " from this phone");
        remove.setOnClickListener(v -> new AlertDialog.Builder(this)
                .setMessage("Remove this phone copy of " + title + "?")
                .setNegativeButton("Keep", null).setPositiveButton("Remove", (dialog, which) -> {
                    try { store.remove(row); rows(); } catch (Exception e) { message(e); }
                }).show());
        line.addView(remove);
        return line;
    }
    private void quality(OfflineStore.Session session,JSONObject detail){
        final String[] choices={"480","720","1080"};
        new AlertDialog.Builder(this).setTitle("Download quality").setItems(new String[]{"480p","720p","1080p"},(d,index)->{
            if(!"tv".equals(detail.optString("kind"))){enqueue(session,detail,choices[index],false);return;}
            new AlertDialog.Builder(this).setTitle(detail.optString("series")).setItems(new String[]{"This episode","Entire season "+detail.optInt("season")},
                (dialog,which)->enqueue(session,detail,choices[index],which==1)).show();
        }).show();
    }
    private void enqueue(OfflineStore.Session session,JSONObject item,String quality,boolean season){
        new Thread(()->{
            try{
                JSONArray items=season?(JSONArray)session.json("/api/items/"+item.getString("id")+"/season",null):new JSONArray().put(item);
                if(!session.user.equals(store.remembered(server)))return;
                store.getWritableDatabase().beginTransaction();
                try{for(int i=0;i<items.length();i++)store.enqueue(server,session.user,items.getJSONObject(i),quality);store.getWritableDatabase().setTransactionSuccessful();}
                finally{store.getWritableDatabase().endTransaction();}
                DownloadJob.schedule(this);runOnUiThread(()->{if(!isDestroyed())rows();});
            }catch(Exception e){runOnUiThread(()->message(e));}
        },"reel-download-season").start();
    }
    private void play(JSONObject row){
        if(!user.equals(store.remembered(server)))return;
        File file=store.media(row.optString("file"));if(!file.isFile()){Toast.makeText(this,"Phone copy missing. Remove it and download again.",Toast.LENGTH_LONG).show();return;}
        playing=row;completed=false;started=false;
        JSONObject info=info(row);JSONObject candidate=null;
        try{for(JSONObject entry:store.entries(server,user)){
            JSONObject other=info(entry);
            if("Ready".equals(entry.optString("state"))&&!info.optString("series").isEmpty()&&info.optString("series").equals(other.optString("series"))&&info.optInt("season")==other.optInt("season")&&other.optInt("episode")>info.optInt("episode")&&(candidate==null||other.optInt("episode")<info(candidate).optInt("episode")))candidate=entry;
        }}catch(JSONException e){message(e);}
        final JSONObject next=candidate;
        if(controls!=null)controls.close();
        controls=new OfflineControls(this,file,info,next!=null,new OfflineControls.Events(){
            public void back(){onBackPressed();}
            public void done(){completed=true;save();if(next!=null&&controls.autoplay())play(next);else library();}
        });
        video=controls.video;setContentView(controls);
        video.setOnPreparedListener(mp->{started=true;if(row.optInt("watched")==0)video.seekTo((int)(row.optDouble("position")*1000));if(resumed)video.start();});
        video.setOnCompletionListener(mp->{completed=true;save();if(next!=null&&controls.autoplay())play(next);else library();});
        video.setOnErrorListener((mp,a,b)->{Toast.makeText(this,"Android could not play this download.",Toast.LENGTH_LONG).show();library();return true;});
        video.setVideoPath(file.getAbsolutePath());
    }
    private JSONObject info(JSONObject row){try{return new JSONObject(row.optString("detail"));}catch(JSONException e){return new JSONObject();}}
    private void save(){
        if(video==null||!started||playing==null)return;
        try{int at=completed?video.getDuration():video.getCurrentPosition();if(at>=0)store.position(playing,at,completed);}catch(Exception e){message(e);}
    }
    private void message(Exception e){if(!isFinishing()&&!isDestroyed())Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show();}
    protected void onResume(){super.onResume();resumed=true;handler.postDelayed(refresh,5000);}
    protected void onPause(){resumed=false;handler.removeCallbacks(refresh);save();if(video!=null)video.pause();DownloadJob.schedule(this);super.onPause();}
    public void onBackPressed(){if(video==null){super.onBackPressed();return;}save();library();DownloadJob.schedule(this);}
    protected void onDestroy(){handler.removeCallbacks(refresh);if(controls!=null)controls.close();super.onDestroy();}
}
