package ua.nebulla.monitor;

import android.content.*;
import android.database.Cursor;
import android.database.sqlite.*;
import org.json.*;
import java.util.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicLong;

/** Private, durable journal cache; never stores the bearer token. */
final class LogStore extends SQLiteOpenHelper {
    private static LogStore instance;
    static final AtomicLong revision=new AtomicLong();
    static synchronized LogStore get(Context c){
        if(instance==null)instance=new LogStore(c.getApplicationContext());
        return instance;
    }
    private LogStore(Context c){super(c,"monitor-journal.db",null,2);setWriteAheadLoggingEnabled(true);}
    @Override public void onCreate(SQLiteDatabase db){
        db.execSQL("CREATE TABLE logs (endpoint TEXT NOT NULL, event_key TEXT NOT NULL, ts REAL NOT NULL, category TEXT NOT NULL, level TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(endpoint,event_key))");
        db.execSQL("CREATE INDEX logs_time ON logs(endpoint,ts DESC)");
        db.execSQL("CREATE TABLE sync_state (endpoint TEXT PRIMARY KEY, through_ts REAL NOT NULL)");
        createErrorIndexes(db);
    }
    private void createErrorIndexes(SQLiteDatabase db){
        db.execSQL("CREATE INDEX IF NOT EXISTS logs_ai_errors ON logs(endpoint,ts DESC) WHERE category='ai' AND level IN ('error','warning')");
        db.execSQL("CREATE INDEX IF NOT EXISTS logs_bot_errors ON logs(endpoint,ts DESC) WHERE category!='ai' AND level IN ('error','warning')");
    }
    @Override public void onUpgrade(SQLiteDatabase db,int oldVersion,int newVersion){if(oldVersion<2)createErrorIndexes(db);}
    static String hash(String s){
        try{byte[] bytes=MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));
            char[] out=new char[bytes.length*2];String hex="0123456789abcdef";for(int i=0;i<bytes.length;i++){int b=bytes[i]&255;out[2*i]=hex.charAt(b>>>4);out[2*i+1]=hex.charAt(b&15);}return new String(out);
        }catch(Exception e){throw new IllegalStateException(e);}
    }
    static String endpoint(Context c){try{return hash(Secrets.url(c)+"\n"+Secrets.token(c));}catch(Exception e){throw new IllegalStateException("Ключ недоступний",e);}}
    static String key(JSONObject e){
        if(e.optBoolean("note"))return "note:"+e.optString("id");
        String id=e.optString("journal_id");
        return id.isEmpty()?hash(e.optDouble("ts")+"\n"+e.optString("category")+"\n"+e.optString("level")+"\n"+e.optString("message")):"j:"+id;
    }
    private boolean put(SQLiteDatabase db,String endpoint,JSONObject e){
        if(!e.has("message")||!Double.isFinite(e.optDouble("ts")))return false;
        String id=key(e);String payload=e.toString();
        ContentValues v=new ContentValues();v.put("endpoint",endpoint);v.put("event_key",id);v.put("ts",e.optDouble("ts"));v.put("category",e.optString("category"));v.put("level",e.optString("level"));v.put("payload",payload);
        if(db.insertWithOnConflict("logs",null,v,SQLiteDatabase.CONFLICT_IGNORE)!=-1)return true;
        // A live traceback can be shorter than the final assembled historical record.
        return db.update("logs",v,"endpoint=? AND event_key=? AND length(payload)<?",new String[]{endpoint,id,String.valueOf(payload.length())})>0;
    }
    void add(String endpoint,JSONObject e){if(put(getWritableDatabase(),endpoint,e))revision.incrementAndGet();}
    void addBatch(String endpoint,List<JSONObject> events){
        if(events.isEmpty())return;
        SQLiteDatabase db=getWritableDatabase();boolean changed=false;db.beginTransaction();
        try{for(JSONObject e:events)changed|=put(db,endpoint,e);db.setTransactionSuccessful();}
        finally{db.endTransaction();}
        if(changed)revision.incrementAndGet();
    }
    double through(String endpoint){
        try(Cursor c=getReadableDatabase().rawQuery("SELECT through_ts FROM sync_state WHERE endpoint=?",new String[]{endpoint})){return c.moveToFirst()?c.getDouble(0):0;}
    }
    void checkpoint(String endpoint,double stamp){
        if(stamp<=0)return;
        SQLiteDatabase db=getWritableDatabase();db.execSQL("INSERT OR IGNORE INTO sync_state VALUES (?,0)",new Object[]{endpoint});
        db.execSQL("UPDATE sync_state SET through_ts=max(through_ts,?) WHERE endpoint=?",new Object[]{stamp,endpoint});
    }
    private static String filter(String scope){
        switch(scope){
            case "server": return " AND category='system'";
            case "ai": return " AND category='ai'";
            case "groups": return " AND category='command'";
            case "bot": return " AND category NOT IN ('ai','command')";
            case "errors_ai": return " AND category='ai' AND level IN ('error','warning')";
            case "errors_bot": return " AND category!='ai' AND level IN ('error','warning')";
            default:return "";
        }
    }
    List<JSONObject> recent(String endpoint,String scope,int limit){
        List<JSONObject> out=new ArrayList<>();
        try(Cursor c=getReadableDatabase().rawQuery("SELECT payload FROM logs WHERE endpoint=?"+filter(scope)+" ORDER BY ts DESC,rowid DESC LIMIT ?",new String[]{endpoint,String.valueOf(limit)})){
            while(c.moveToNext())try{out.add(new JSONObject(c.getString(0)));}catch(JSONException ignored){}
        }return out;
    }
    Cursor export(String endpoint,String scope,double start,double end){
        return getReadableDatabase().rawQuery("SELECT payload FROM logs WHERE endpoint=? AND ts>=? AND ts<?"+filter(scope)+" ORDER BY ts,rowid",
            new String[]{endpoint,String.valueOf(Double.isFinite(start)?start:-1e15),String.valueOf(Double.isFinite(end)?end:1e15)});
    }
}
