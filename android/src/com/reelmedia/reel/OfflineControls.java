package com.reelmedia.reel;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.media.MediaMetadataRetriever;
import android.view.Gravity;
import android.widget.*;
import java.io.File;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.*;

/** Player chrome for a local MP4, including frame previews with no network connection. */
final class OfflineControls extends FrameLayout {
    interface Events {void done();void back();}
    final VideoView video;
    private final SeekBar seek;
    private final ImageView preview;
    private final TextView time;
    private final Button toggle,skip;
    private final ExecutorService frames=Executors.newSingleThreadExecutor();
    private final File file;
    private final JSONObject markers;
    private final Events events;
    private final boolean hasNext;
    private final android.content.SharedPreferences prefs;
    private boolean dragging,closed,auto;
    private volatile int frameRequest;
    private final Runnable tick=new Runnable(){public void run(){if(closed)return;update();postDelayed(this,400);}};
    OfflineControls(Activity activity,File file,JSONObject detail,boolean hasNext,Events events) {
        super(activity);this.file=file;this.events=events;this.hasNext=hasNext;
        markers=detail.optJSONObject("markers")==null?new JSONObject():detail.optJSONObject("markers");
        prefs=activity.getSharedPreferences("offline-player",0);auto=prefs.getBoolean("autoplay",true);
        setFitsSystemWindows(true);
        setBackgroundColor(Color.BLACK);video=new VideoView(activity);addView(video,new LayoutParams(-1,-1,Gravity.CENTER));
        LinearLayout controls=new LinearLayout(activity);controls.setOrientation(1);controls.setBackgroundColor(0xbb101318);
        controls.setPadding(dp(10), dp(4), dp(10), dp(8));
        addView(controls,new LayoutParams(-1,-2,Gravity.BOTTOM));preview=new ImageView(activity);
        preview.setVisibility(GONE);controls.addView(preview,new LinearLayout.LayoutParams(-1,dp(90)));
        time = ReelUi.text(activity, "", 14, ReelUi.WHITE);
        time.setPaddingRelative(dp(6), 0, 0, 0);
        controls.addView(time);
        seek = new SeekBar(activity);
        seek.setMax(1000);
        seek.setContentDescription("Seek through download");
        controls.addView(seek, new LinearLayout.LayoutParams(-1, dp(48)));
        HorizontalScrollView scroll=new HorizontalScrollView(activity);controls.addView(scroll);LinearLayout buttons=new LinearLayout(activity);scroll.addView(buttons);
        toggle=button(buttons,"Play",()->{if(video.isPlaying())video.pause();else video.start();update();});
        toggle.setTextColor(ReelUi.BG);
        toggle.setBackground(ReelUi.buttonBackground(activity, ReelUi.GOLD, 0));
        skip=button(buttons,"Skip intro",()->{if(inIntro())video.seekTo((int)(markers.optJSONArray("intro").optDouble(1)*1000));else events.done();});
        Button autoplay = action(buttons, auto ? "Autoplay on" : "Autoplay off");
        autoplay.setOnClickListener(v->{auto=!auto;prefs.edit().putBoolean("autoplay",auto).apply();autoplay.setText(auto?"Autoplay on":"Autoplay off");});
        button(buttons,"Downloads",events::back);
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onStartTrackingTouch(SeekBar unused){dragging=true;}
            public void onProgressChanged(SeekBar unused,int progress,boolean user){
                if(!user)return;int at=(int)(video.getDuration()*(progress/1000.0));
                if(!dragging){video.seekTo(at);return;}
                time.setText(clock(at));drawFrame(activity,at);
            }
            public void onStopTrackingTouch(SeekBar unused){
                video.seekTo((int)(video.getDuration()*(seek.getProgress()/1000.0)));
                dragging=false;frameRequest++;preview.setVisibility(GONE);
            }
        });
        post(tick);
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private Button action(LinearLayout row, String text) {
        Button b = ReelUi.button(getContext(), text, 15, ReelUi.WHITE, ReelUi.PANEL, ReelUi.EDGE);
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-2, -2);
        at.setMarginEnd(dp(6));
        row.addView(b, at);
        return b;
    }
    private Button button(LinearLayout row,String text,Runnable action){
        Button b = action(row, text);
        b.setOnClickListener(v -> action.run());
        return b;
    }
    private static String clock(int millis){return String.format(java.util.Locale.US,"%d:%02d",millis/60000,millis/1000%60);}
    private boolean inIntro(){JSONArray intro=markers.optJSONArray("intro");double at=video.getCurrentPosition()/1000.0;return intro!=null&&at>=intro.optDouble(0)&&at<intro.optDouble(1);}
    private void update(){
        int at=video.getCurrentPosition(),length=video.getDuration();
        if(!dragging&&length>0){seek.setProgress((int)(at*1000.0/length));time.setText(clock(at)+" / "+clock(length));}
        toggle.setText(video.isPlaying()?"Pause":"Play");
        JSONArray end=markers.optJSONArray("credits");boolean credits=end!=null&&length>0&&at>=end.optDouble(0)*1000;
        skip.setVisibility(inIntro()||credits?VISIBLE:GONE);skip.setText(inIntro()?"Skip intro":"Skip credits");
        if(credits&&hasNext&&auto&&video.isPlaying()&&!dragging)events.done();
    }
    private void drawFrame(Activity activity,int at){
        final int request=++frameRequest;
        frames.execute(()->{
            if(request!=frameRequest)return;
            MediaMetadataRetriever reader=new MediaMetadataRetriever();
            try{
                reader.setDataSource(file.getAbsolutePath());
                Bitmap frame=android.os.Build.VERSION.SDK_INT>=27 ? reader.getScaledFrameAtTime(at*1000L,MediaMetadataRetriever.OPTION_CLOSEST_SYNC,160,90) : reader.getFrameAtTime(at*1000L,MediaMetadataRetriever.OPTION_CLOSEST_SYNC);
                activity.runOnUiThread(()->{if(!closed&&dragging&&request==frameRequest&&frame!=null){preview.setImageBitmap(frame);preview.setVisibility(VISIBLE);}});
            }catch(Exception ignored){/* Playback and seeking still work without a frame. */}
            finally{try{reader.release();}catch(Exception ignored){}}
        });
    }
    boolean autoplay(){return auto;}
    void close(){closed=true;frameRequest++;removeCallbacks(tick);frames.shutdownNow();video.stopPlayback();}
}
