package ua.nebulla.monitor;

import android.app.*;
import android.content.*;
import android.os.*;
import org.json.*;
import java.util.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

public final class MonitorService extends Service {
    static final String ACTION="ua.nebulla.monitor.CHANGED", STOP="ua.nebulla.monitor.STOP";
    static volatile JSONObject snapshot=new JSONObject();
    static volatile String status="Не підключено", streamStatus="Не підключено";
    static volatile boolean running=false;
    static final ArrayDeque<JSONObject> logs=new ArrayDeque<>();
    static final ArrayDeque<Float> cpuHistory=new ArrayDeque<>();
    private final AtomicBoolean alive=new AtomicBoolean();
    private ExecutorService streamExecutor;
    private ScheduledExecutorService pollExecutor;
    private volatile HttpsURLConnection streamConnection,pollConnection;
    private String cursor="",lastBotState="";
    private long lastAlert=0,lastBroadcast=0;
    private final Handler notifications=new Handler(Looper.getMainLooper());
    private final Runnable pushChange=this::changed;
    static synchronized List<JSONObject> logCopy(){return new ArrayList<>(logs);}
    static synchronized List<Float> chartCopy(){return new ArrayList<>(cpuHistory);}
    static synchronized void clearData(){snapshot=new JSONObject();logs.clear();cpuHistory.clear();status="Не підключено";streamStatus="Не підключено";}
    private void changed(){
        Intent i=new Intent(ACTION).setPackage(getPackageName());
        sendBroadcast(i);
    }
    @Override public void onCreate(){
        super.onCreate();
        NotificationManager m=getSystemService(NotificationManager.class);
        m.createNotificationChannel(new NotificationChannel("monitor","Nebulla Monitor",NotificationManager.IMPORTANCE_LOW));
        m.createNotificationChannel(new NotificationChannel("alerts","Помилки Nebulla",NotificationManager.IMPORTANCE_HIGH));
    }
    private PendingIntent open(){return PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);}
    private Notification foreground(){
        PendingIntent stop=PendingIntent.getService(this,1,new Intent(this,MonitorService.class).setAction(STOP),PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this,"monitor").setSmallIcon(ua.nebulla.monitor.R.drawable.ic_nebulla)
            .setContentTitle("Nebulla Monitor").setContentText(status+" · "+streamStatus).setContentIntent(open())
            .setOngoing(true).addAction(new Notification.Action.Builder(null,"Зупинити",stop).build()).build();
    }
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        if(intent!=null && STOP.equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        if(!alive.compareAndSet(false,true)) return START_NOT_STICKY;
        running=true;status="Підключення…";streamStatus="Потік: підключення";
        startForeground(17,foreground());
        streamExecutor=Executors.newSingleThreadExecutor();
        pollExecutor=Executors.newSingleThreadScheduledExecutor();
        pollExecutor.scheduleWithFixedDelay(this::poll,0,5,TimeUnit.SECONDS);
        streamExecutor.submit(this::streamLoop);changed();
        return START_NOT_STICKY;
    }
    private HttpsURLConnection connect(String path,int time) throws Exception {
        URL url=new URL(Secrets.url(this)+path);
        HttpsURLConnection c=(HttpsURLConnection)url.openConnection();
        c.setInstanceFollowRedirects(false);c.setConnectTimeout(10000);c.setReadTimeout(time);
        c.setRequestProperty("Authorization","Bearer "+Secrets.token(this));
        c.setRequestProperty("Cache-Control","no-cache");
        return c;
    }
    private static String body(InputStream input,int limit)throws IOException{
        ByteArrayOutputStream o=new ByteArrayOutputStream();byte[] b=new byte[4096];int n;
        while((n=input.read(b))!=-1){if(o.size()+n>limit)throw new IOException("Response too large");o.write(b,0,n);}
        return o.toString(StandardCharsets.UTF_8.name());
    }
    private void poll(){
        if(!alive.get())return;
        try{
            HttpsURLConnection c=connect("v1/snapshot",15000);pollConnection=c;
            int code=c.getResponseCode();
            if(code==401){status="Ключ відхилено (401)";changed();return;}
            if(code!=200){status="API HTTP "+code;changed();return;}
            JSONObject data;
            try(InputStream in=c.getInputStream()){data=new JSONObject(body(in,2_000_000));}
            if(!alive.get())return;
            snapshot=data;status="VPS онлайн";
            JSONObject sys=data.optJSONObject("system");
            if(sys!=null){
                String bot=sys.optString("bot_state","unknown");
                if("active".equals(lastBotState)&&!"active".equals(bot)&&!"unknown".equals(bot)) alert("Nebulla зупинилась","Перевір стан служби та журнал.");
                lastBotState=bot;
                double cpu=sys.optDouble("cpu",Double.NaN);
                if(Double.isFinite(cpu)){synchronized(MonitorService.class){cpuHistory.add((float)cpu);while(cpuHistory.size()>60)cpuHistory.removeFirst();}}
            }
        }catch(Exception e){if(alive.get()){if("VPS онлайн".equals(status))alert("Втрачено з'єднання","Моніторинг VPS тимчасово недоступний.");status="VPS недоступний";}}
        finally{HttpsURLConnection c=pollConnection;pollConnection=null;if(c!=null)c.disconnect();if(alive.get()){changed();getSystemService(NotificationManager.class).notify(17,foreground());}}
    }
    private void streamLoop(){
        long delay=1500;
        while(alive.get()){
            try{
                HttpsURLConnection c=connect("v1/logs",35000);streamConnection=c;
                c.setRequestProperty("Accept","text/event-stream");
                if(!cursor.isEmpty())c.setRequestProperty("Last-Event-ID",cursor);
                int code=c.getResponseCode();
                if(code!=200){streamStatus="Потік HTTP "+code;changed();throw new IOException();}
                streamStatus="Потік наживо";changed();delay=1500;
                long connected=System.currentTimeMillis();
                try(BufferedReader r=new BufferedReader(new InputStreamReader(c.getInputStream(),StandardCharsets.UTF_8))){
                    String line,id="",event="",data="";
                    while(alive.get()&&(line=r.readLine())!=null){
                        if(line.length()>2_100_000)throw new IOException();
                        if(line.startsWith("id:"))id=line.substring(3).trim();
                        else if(line.startsWith("event:"))event=line.substring(6).trim();
                        else if(line.startsWith("data:"))data=line.substring(5).trim();
                        else if(line.isEmpty()){
                            if("gap".equals(event)){
                                JSONObject g=new JSONObject();g.put("ts",System.currentTimeMillis()/1000.0);g.put("level","warning");g.put("category","system");g.put("message","Перепідключення: частина давніх логів могла бути пропущена");append(g);
                            }else if(!data.isEmpty()){
                                JSONObject log=new JSONObject(data);
                                if(!id.isEmpty()&&!id.equals(cursor)){
                                    append(log);cursor=id;
                                    if("error".equals(log.optString("level")) && log.optDouble("ts")*1000>=connected-2000)
                                        alert("Помилка Nebulla","Відкрий журнал для діагностики.");
                                }
                            }
                            id="";event="";data="";
                        }
                        if(System.currentTimeMillis()-lastBroadcast>=180){lastBroadcast=System.currentTimeMillis();notifications.postDelayed(pushChange,180);}
                    }
                }
            }catch(Exception ignored){}
            finally{HttpsURLConnection c=streamConnection;streamConnection=null;if(c!=null)c.disconnect();}
            if(!alive.get())break;
            if(!streamStatus.contains("HTTP"))streamStatus="Потік: повторне підключення";
            changed();try{Thread.sleep(delay);}catch(InterruptedException e){break;}delay=Math.min(30000,delay*2);
        }
    }
    private static synchronized void append(JSONObject item){logs.add(item);while(logs.size()>750)logs.removeFirst();}
    private synchronized void alert(String title,String message){
        if(System.currentTimeMillis()-lastAlert<20000)return;
        lastAlert=System.currentTimeMillis();
        try{getSystemService(NotificationManager.class).notify(18,new Notification.Builder(this,"alerts")
            .setSmallIcon(ua.nebulla.monitor.R.drawable.ic_nebulla).setContentTitle(title).setContentText(message)
            .setContentIntent(open()).setAutoCancel(true).build());}catch(SecurityException ignored){}
    }
    @Override public void onTimeout(int startId,int fgsType){stopSelf();}
    @Override public void onDestroy(){
        alive.set(false);notifications.removeCallbacks(pushChange);running=false;status="Моніторинг зупинено";streamStatus="Потік зупинено";
        if(streamConnection!=null)streamConnection.disconnect();if(pollConnection!=null)pollConnection.disconnect();
        if(streamExecutor!=null)streamExecutor.shutdownNow();if(pollExecutor!=null)pollExecutor.shutdownNow();
        stopForeground(STOP_FOREGROUND_REMOVE);changed();super.onDestroy();
    }
    @Override public IBinder onBind(Intent intent){return null;}
}
