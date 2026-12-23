package com.reelmedia.reel;

import android.app.job.*;
import android.content.*;
import java.io.*;
import java.net.HttpURLConnection;
import java.util.List;
import org.json.*;

/** Network-constrained transfers survive process death and resume partial copies. */
public final class DownloadJob extends JobService {
    static final String CONVERSION_FAILED="Conversion failed · tap to retry";
    static final String RETRY_REQUESTED="Retry queued";
    static final String PREPARING="Preparing on computer";
    private volatile int generation;
    // Job callbacks and foreground requests run on the main thread.
    private static boolean running, retryAfterRun;
    static void checkNow(Context context) {
        // Replace an idle job's backoff, but never cancel another active download.
        if(running){retryAfterRun=true;return;}
        submit((JobScheduler)context.getSystemService(JOB_SCHEDULER_SERVICE),context);
    }
    static void schedule(Context context) {
        JobScheduler jobs=(JobScheduler)context.getSystemService(JOB_SCHEDULER_SERVICE);
        if(jobs.getPendingJob(7027)!=null)return;
        submit(jobs,context);
    }
    private static void submit(JobScheduler jobs,Context context){
        jobs.schedule(new JobInfo.Builder(7027,new ComponentName(context,DownloadJob.class))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
            .setBackoffCriteria(15000,JobInfo.BACKOFF_POLICY_LINEAR).build());
    }
    public boolean onStartJob(JobParameters params){
        running=true;
        int ticket=++generation;
        new Thread(()->{
            boolean retry=false;
            try(OfflineStore store=new OfflineStore(this)){
                String server=getSharedPreferences("reel",MODE_PRIVATE).getString("server","");
                if(!server.isEmpty()&&!OfflineStore.cookie(server).isEmpty()){
                    OfflineStore.Session session=new OfflineStore.Session(server,store);
                    for(JSONObject row:store.entries(server,session.user)){
                        if(ticket!=generation)return;
                        if(row.optLong("changed")>0){
                            try{sync(store,session,row);}catch(Exception e){retry=true;continue;}
                        }
                        if("Removed".equals(row.optString("state"))){
                            store.getWritableDatabase().delete("downloads","file=? AND changed=0 AND state='Removed'",new String[]{row.getString("file")});continue;
                        }
                        String state=row.optString("state");
                        if(!"Ready".equals(state)&&!"No longer in library".equals(state)&&!CONVERSION_FAILED.equals(state))
                            retry=!transfer(store,session,row,ticket)||retry;
                    }
                }
            }catch(Exception e){retry=true;}
            boolean reschedule=retry;
            new android.os.Handler(getMainLooper()).post(()->{
                if(ticket!=generation)return;
                running=false;
                jobFinished(params,reschedule);
                if(retryAfterRun){retryAfterRun=false;checkNow(this);}
            });
        },"reel-download-job").start();return true;
    }
    public boolean onStopJob(JobParameters params){generation++;running=retryAfterRun=false;return true;}
    private void sync(OfflineStore store,OfflineStore.Session session,JSONObject row) throws Exception {
        long changed=row.getLong("changed");
        JSONObject reply=null;
        try{reply=(JSONObject)session.json("/api/items/"+row.getString("item")+"/progress",new JSONObject().put("position",row.getDouble("position"))
            .put("watched",row.optInt("watched")==1).put("offlineUpdated",changed/1000.0));}catch(OfflineStore.ResponseError e){if(e.status!=404)throw e;}
        ContentValues update=new ContentValues();
        update.put("changed",0);
        if(!"Removed".equals(row.optString("state"))){
            JSONObject detail=new JSONObject(row.optString("detail","{}"));
            detail.remove("superseded");
            if(reply!=null&&reply.optBoolean("superseded")){
                update.put("position",reply.getDouble("position"));
                update.put("watched",reply.getInt("watched"));
                detail.put("superseded",true);
            }
            update.put("detail",detail.toString());
        }
        // A newer local play during the request still needs to sync.
        int saved=store.getWritableDatabase().update("downloads",update,"file=? AND changed=?",
                new String[]{row.getString("file"),Long.toString(changed)});
        if(saved==1&&update.containsKey("detail"))row.put("detail",update.getAsString("detail"));
    }
    private boolean transfer(OfflineStore store,OfflineStore.Session session,JSONObject row,int ticket) throws Exception {
        String file=row.getString("file"),path="/api/items/"+row.getString("item")+"/download/"+row.getString("quality");
        try {
            JSONObject prep;
            JSONObject request=new JSONObject();
            boolean retryRequested=RETRY_REQUESTED.equals(row.optString("state"));
            if(retryRequested)request.put("retry",true);
            try { prep=(JSONObject)session.json(path,request); }
            catch(OfflineStore.ResponseError e){
                // Keep the user's request queued until the server can accept it.
                if(retryRequested&&(e.status==429||e.status>=500))return false;
                if(e.status!=422)throw e;
                store.state(row,CONVERSION_FAILED);
                return true;
            }catch(IOException e){
                if(retryRequested)return false;
                throw e;
            }
            if(!"ready".equals(prep.getString("state"))){store.state(row,PREPARING);return false;}
            String rev=prep.getString("revision");if(!rev.matches("[a-f0-9]{24}"))throw new IOException("Invalid download revision.");
            long size=prep.getLong("bytes");File partial=store.media(file+"."+rev+".part");
            long start=partial.length();
            if(start>size){if(!partial.delete())throw new IOException("Cannot replace incomplete download.");start=0;}
            if(start<size){
                if(partial.getParentFile().getUsableSpace()<size-start+8*1024*1024){store.state(row,"Waiting for storage");return false;}
                store.state(row,"Downloading");HttpURLConnection http=session.connection(path+"?revision="+rev);
                try{
                    if(start>0)http.setRequestProperty("Range","bytes="+start+"-");
                    int code=http.getResponseCode();if(code!=200&&code!=206)throw new IOException("Download returned "+code);
                    boolean append=code==206&&start>0;
                    if(code==206&&!("bytes "+start+"-"+(size-1)+"/"+size).equals(http.getHeaderField("Content-Range")))throw new IOException("Unexpected download range.");
                    try(InputStream in=http.getInputStream();OutputStream out=new FileOutputStream(partial,append)){
                        byte[] b=new byte[65536];int n;long checked=0;
                        while((n=in.read(b))!=-1){
                            if(ticket!=generation)return false;
                            if(checked<=0){if(!store.exists(file)||!session.cookie.equals(OfflineStore.cookie(session.server)))return false;checked=1024*1024;}
                            out.write(b,0,n);checked-=n;
                        }
                    }
                }finally{http.disconnect();}
            }
            JSONObject detail=(JSONObject)session.json("/api/items/"+row.getString("item"),null);
            JSONObject playback=new JSONObject();
            if(new JSONObject(row.optString("detail","{}")).optBoolean("superseded"))playback.put("superseded",true);
            for(String k:new String[]{"markers","series","season","episode"})playback.put(k,detail.opt(k));
            synchronized(OfflineStore.class){
                if(!store.exists(file)){partial.delete();return true;}
                if(partial.length()!=size||size==0)throw new IOException("Incomplete download.");
                if(!partial.renameTo(store.media(file)))throw new IOException("Could not save the download.");
                store.getWritableDatabase().execSQL("UPDATE downloads SET state='Ready',detail=?,position=CASE WHEN changed=0 THEN ? ELSE position END,watched=CASE WHEN changed=0 THEN ? ELSE watched END WHERE file=? AND state<>'Removed'",new Object[]{playback.toString(),detail.optDouble("position",0),detail.optInt("watched",0),file});
            }
            return true;
        }catch(OfflineStore.ResponseError e){
            if(e.status==404){store.state(row,"No longer in library");return true;}
            store.state(row,"Paused · waiting to retry");return false;
        }catch(Exception e){store.state(row,"Paused · waiting to retry");return false;}
        finally{
            if(ticket!=generation)store.getWritableDatabase().execSQL(
                "UPDATE downloads SET state='Paused · waiting to resume' WHERE file=? AND state='Downloading'",new Object[]{file});
        }
    }
}
