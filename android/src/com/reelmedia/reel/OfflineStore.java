package com.reelmedia.reel;

import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.webkit.CookieManager;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.json.*;

/** Private to this installation. Each offline library belongs to a server and Reel account. */
final class OfflineStore extends SQLiteOpenHelper {
    final Context context;
    OfflineStore(Context context) { super(context,"downloads.db",null,1);this.context=context.getApplicationContext(); }
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE downloads(server TEXT,user TEXT,item TEXT,title TEXT,quality TEXT,detail TEXT,file TEXT,state TEXT,position REAL,changed INTEGER DEFAULT 0,watched INTEGER DEFAULT 0,PRIMARY KEY(server,user,item))");
    }
    public void onUpgrade(SQLiteDatabase db,int from,int to) { throw new IllegalStateException("Unsupported download database version"); }
    private static OfflineStore shared;
    static synchronized OfflineStore shared(Context context){
        if(shared==null)shared=new OfflineStore(context);return shared;
    }
    SharedPreferences prefs(){return context.getSharedPreferences("offline-sessions",Context.MODE_PRIVATE);}
    static String digest(String value) {
        try {
            byte[] hash=MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
            StringBuilder hex=new StringBuilder();for(byte b:hash)hex.append(String.format(Locale.US,"%02x",b&255));return hex.toString();
        }catch(Exception e){throw new IllegalStateException(e);}
    }
    static String cookie(String server) {
        String all=CookieManager.getInstance().getCookie(server);
        if(all!=null)for(String part:all.split(";"))if(part.trim().startsWith("reel_session=")&&part.trim().length()>13)return part.trim();
        return "";
    }
    String remembered(String server) {
        String value=cookie(server);
        return value.isEmpty()?"":prefs().getString(digest(server+"\n"+value),"");
    }
    File media(String name){return new File(context.getFilesDir(),"offline-"+name);}
    List<JSONObject> entries(String server,String user) throws JSONException {
        List<JSONObject> rows=new ArrayList<>();
        try(Cursor c=getReadableDatabase().query("downloads",null,"server=? AND user=?",new String[]{server,user},null,null,"rowid")){
            while(c.moveToNext()){
                JSONObject row=new JSONObject();
                for(String column:c.getColumnNames())row.put(column,c.getString(c.getColumnIndexOrThrow(column)));
                rows.add(row);
            }
        }
        return rows;
    }
    void enqueue(String server,String user,JSONObject item,String quality) throws JSONException {
        String id=item.getString("id");if(!id.matches("[a-f0-9]{32}"))throw new JSONException("Invalid title");
        ContentValues v=new ContentValues();v.put("server",server);v.put("user",user);v.put("item",id);
        v.put("title",item.optString("title"));v.put("quality",quality);v.put("file",UUID.randomUUID().toString()+".mp4");
        v.put("state","Queued");v.put("position",item.optDouble("position",0));if(getWritableDatabase().insertWithOnConflict("downloads",null,v,SQLiteDatabase.CONFLICT_IGNORE)==-1){
            getWritableDatabase().execSQL("UPDATE downloads SET state='Queued',quality=? WHERE server=? AND user=? AND item=? AND state='Removed'",new Object[]{quality,server,user,id});
        }
    }
    void state(JSONObject row,String state) throws JSONException {
        ContentValues v=new ContentValues();v.put("state",state);
        getWritableDatabase().update("downloads",v,"file=? AND state<>'Removed'",new String[]{row.getString("file")});
    }
    void position(JSONObject row,int millis,boolean watched) throws JSONException {
        String server=row.getString("server");ContentValues v=new ContentValues();v.put("position",millis/1000.0);
        v.put("changed",System.currentTimeMillis()+prefs().getLong("clock:"+server,0));v.put("watched",watched?1:0);
        getWritableDatabase().update("downloads",v,"file=? AND (abs(position-?)>.05 OR watched<>?)",new String[]{row.getString("file"),String.valueOf(millis/1000.0),watched?"1":"0"});
    }
    void remove(JSONObject row) throws JSONException {
        String file=row.getString("file");
        synchronized(OfflineStore.class){
            getWritableDatabase().delete("downloads","file=? AND changed=0",new String[]{file});
            getWritableDatabase().execSQL("UPDATE downloads SET state='Removed' WHERE file=?",new Object[]{file});
            media(file).delete();File[] partial=context.getFilesDir().listFiles((dir,name)->name.startsWith("offline-"+file+"."));
            if(partial!=null)for(File p:partial)p.delete();
        }
    }
    boolean exists(String file) {
        try(Cursor c=getReadableDatabase().rawQuery("SELECT 1 FROM downloads WHERE file=? AND state<>'Removed'",new String[]{file})){return c.moveToFirst();}
    }
    static final class ResponseError extends IOException {
        final int status;
        ResponseError(int status){super("Reel returned "+status+".");this.status=status;}
    }
    static final class Session {
        final String server, cookie;String user,csrf;
        Session(String server,OfflineStore store) throws Exception {
            this.server=ServerAddress.normalize(server);ServerAddress.verifyResolution(this.server);
            cookie=cookie(this.server);if(cookie.isEmpty())throw new IOException("Sign in to Reel first.");
            JSONObject me=(JSONObject)json("/api/me",null);user=me.getString("id");csrf=me.getString("csrf");
            if(!cookie.equals(cookie(server)))throw new IOException("Your Reel account changed. Open Downloads again.");
            SharedPreferences.Editor edit=store.prefs().edit().putString(digest(server+"\n"+cookie),user);
            if(me.has("serverTime"))edit.putLong("clock:"+server,(long)(me.getDouble("serverTime")*1000)-System.currentTimeMillis());
            edit.apply();
        }
        HttpURLConnection connection(String path) throws Exception {
            if(!cookie.equals(cookie(server)))throw new IOException("Sign in to Reel again.");
            HttpURLConnection http=(HttpURLConnection)new URL(server+path).openConnection();
            http.setConnectTimeout(8000);http.setReadTimeout(20000);http.setInstanceFollowRedirects(false);
            http.setRequestProperty("Cookie",cookie);http.setRequestProperty("X-Reel-Request","1");return http;
        }
        Object json(String path,JSONObject body) throws Exception {
            HttpURLConnection http=connection(path);
            try{
                if(body!=null){
                    http.setRequestMethod("POST");http.setDoOutput(true);http.setRequestProperty("X-Reel-CSRF",csrf);
                    http.setRequestProperty("Content-Type","application/json");try(OutputStream out=http.getOutputStream()){out.write(body.toString().getBytes(StandardCharsets.UTF_8));}
                }
                int code=http.getResponseCode();
                if(code<200||code>=300)throw new ResponseError(code);
                try(InputStream in=http.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
                    byte[] b=new byte[8192];int n;
                    while((n=in.read(b))!=-1){out.write(b,0,n);if(out.size()>4*1024*1024)throw new IOException("Response too large.");}
                    return new JSONTokener(out.toString("UTF-8")).nextValue();
                }
            }finally{http.disconnect();}
        }
    }
}
