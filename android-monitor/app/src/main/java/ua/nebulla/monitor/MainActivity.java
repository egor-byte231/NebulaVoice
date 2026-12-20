package ua.nebulla.monitor;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import org.json.*;
import java.util.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import javax.net.ssl.HttpsURLConnection;

public final class MainActivity extends Activity {
    private static final int BG=0xff0b0911,CARD=0xff171322,LINE=0xff30263f,WHITE=0xfff6f1ff,MUTED=0xffa99ebd,
        PURPLE=0xffaa8cff,GREEN=0xff6ce3af,RED=0xffff8195,AMBER=0xffffce77;
    private static final String[] TABS={"Сервер","Live Logs","ШІ","Групи","Помилки"};
    private final Set<String> expanded=new HashSet<>();
    private final Handler ui=new Handler(Looper.getMainLooper());
    private LinearLayout root,header,body,nav,panel,content;
    private TextView statusText,streamText;
    private ScrollView scroll;
    private ListView logList;
    private LogAdapter adapter;
    private int tab=0,errorTab=0,logTab=0;
    private boolean paused=false,registered=false,showingSettings=false;
    private double rendered=-1;
    private String renderedStatus="";
    private File pendingFile;
    private JSONArray notes=new JSONArray();
    private long nextNoteNumber=1,lastLogRevision=-1;
    private static final int LOG_PAGE_SIZE=200;
    private int logLimit=LOG_PAGE_SIZE;
    private final java.util.concurrent.ExecutorService logPool=java.util.concurrent.Executors.newSingleThreadExecutor();
    private int logGeneration=0;
    private boolean logReadRunning=false,logReadAgain=false,refreshScheduled=false;
    private String journalError="";
    private TextView moreLogs;
    private String groupSelected=null,groupPeriod="day",groupSearch="";
    private int groupFilter=0;
    private JSONObject groupDetails=null,groupHeader=null;
    private long groupLastFetch=0;
    private int groupGeneration=0;
    private boolean groupLoading=false;
    private String groupError="";
    private final android.util.LruCache<String,Bitmap> avatarCache=new android.util.LruCache<>(48);
    private final Set<String> avatarPending=new HashSet<>();
    private final java.util.concurrent.ExecutorService avatarPool=java.util.concurrent.Executors.newFixedThreadPool(3);
    private void loadNotes(){
        String key=Secrets.url(this);
        try{notes=new JSONArray(getPreferences(MODE_PRIVATE).getString("notes:"+key,"[]"));}catch(Exception e){notes=new JSONArray();}
        nextNoteNumber=Math.max(1,getPreferences(MODE_PRIVATE).getLong("note-sequence:"+key,1));
        List<JSONObject> ordered=sortedNotes();Collections.reverse(ordered);
        for(JSONObject n:ordered)nextNoteNumber=Math.max(nextNoteNumber,n.optLong("number",0)+1);
        boolean migrated=false;
        for(JSONObject n:ordered)if(n.optLong("number",0)<=0)try{n.put("number",nextNoteNumber++);migrated=true;}catch(JSONException ignored){}
        if(migrated)saveNotes();
    }
    private void saveNotes(){getPreferences(MODE_PRIVATE).edit().putString("notes:"+Secrets.url(this),notes.toString()).putLong("note-sequence:"+Secrets.url(this),nextNoteNumber).apply();}
    private void addNote(){
        EditText input=new EditText(this);input.setHint("Наприклад: виправив помилку");
        new AlertDialog.Builder(this).setTitle("Нова примітка").setView(input).setNegativeButton("Скасувати",null).setPositiveButton("Додати",(d,w)->{
            JSONObject n=new JSONObject();try{n.put("note",true);n.put("number",nextNoteNumber++);n.put("id",UUID.randomUUID().toString());n.put("ts",System.currentTimeMillis()/1000.0);n.put("message",input.getText().toString().trim());notes.put(n);saveNotes();refresh(true);if(logList!=null)logList.setSelection(0);}catch(JSONException e){toast("Не вдалося створити примітку");}
        }).show();
    }
    private static final Comparator<JSONObject> NEWEST_FIRST=Comparator
        .comparingDouble((JSONObject e)->e.optDouble("ts")).reversed();
    private List<JSONObject> sortedNotes(){
        List<JSONObject> result=new ArrayList<>();
        for(int i=0;i<notes.length();i++){JSONObject n=notes.optJSONObject(i);if(n!=null)result.add(n);}
        result.sort(NEWEST_FIRST);return result;
    }
    private String noteName(JSONObject n){
        String name=n.optString("message").trim();
        return name.isEmpty()?"Примітка "+n.optLong("number",1):name;
    }
    private String noteLabel(JSONObject n){return formatTime(n.optDouble("ts"))+" · "+noteName(n);}
    private void copyNoteRange(String selectedScope,double start,double end){
        if(end<=start){toast("Між цими примітками немає часового проміжку");return;}
        downloadHistory(selectedScope,(long)Math.floor(start),(long)Math.ceil(end),start,end);
    }
    private void chooseOtherNote(JSONObject n,String selectedScope){
        List<JSONObject> choices=sortedNotes();
        choices.removeIf(other->other.optString("id").equals(n.optString("id")));
        if(choices.isEmpty()){toast("Створи ще одну примітку");return;}
        String[] labels=new String[choices.size()];
        for(int i=0;i<labels.length;i++)labels[i]=noteLabel(choices.get(i));
        new AlertDialog.Builder(this).setTitle("Вибери другу примітку").setItems(labels,(d,w)->{
            double a=n.optDouble("ts"),b=choices.get(w).optDouble("ts");
            copyNoteRange(selectedScope,Math.min(a,b),Math.max(a,b));
        }).setNegativeButton("Скасувати",null).show();
    }
    private void noteMenu(JSONObject n){
        final String selectedScope=scope();
        String[] actions={"Копіювати від примітки до зараз","Копіювати між примітками","Перейменувати","Видалити"};
        new AlertDialog.Builder(this).setTitle(noteLabel(n)).setItems(actions,(d,w)->{
            if(w==0){copyNoteRange(selectedScope,n.optDouble("ts"),System.currentTimeMillis()/1000.0);return;}
            if(w==1){chooseOtherNote(n,selectedScope);return;}
            if(w==2){EditText input=new EditText(this);input.setText(n.optString("message"));input.setSelection(input.length());
                new AlertDialog.Builder(this).setTitle("Перейменувати примітку").setView(input).setNegativeButton("Скасувати",null).setPositiveButton("Зберегти",(a,b)->{
                    try{n.put("message",input.getText().toString().trim());saveNotes();refresh(true);}catch(JSONException e){toast("Не вдалося зберегти примітку");}
                }).show();return;}
            new AlertDialog.Builder(this).setTitle("Видалити примітку? Логи залишаться.").setNegativeButton("Ні",null).setPositiveButton("Видалити",(a,b)->{
                for(int i=0;i<notes.length();i++){JSONObject other=notes.optJSONObject(i);if(other!=null&&other.optString("id").equals(n.optString("id"))){notes.remove(i);break;}}
                saveNotes();refresh(true);
            }).show();
        }).show();
    }
    private void listNotes(){
        List<JSONObject> sorted=sortedNotes();
        if(sorted.isEmpty()){toast("Приміток ще немає");return;}
        String[] labels=new String[sorted.size()];for(int i=0;i<labels.length;i++)labels[i]=noteLabel(sorted.get(i));
        new AlertDialog.Builder(this).setTitle("Усі примітки").setItems(labels,(d,w)->noteMenu(sorted.get(w))).setNegativeButton("Закрити",null).show();
    }
    private static final int SAVE_FILE=43;
    private final BroadcastReceiver receiver=new BroadcastReceiver(){
        @Override public void onReceive(Context c,Intent i){scheduleRefresh();}
    };
    private final Runnable refreshTask=()->{refreshScheduled=false;refresh(false);};
    private void scheduleRefresh(){if(!refreshScheduled){refreshScheduled=true;ui.postDelayed(refreshTask,350);}}
    private int dp(float x){return Math.round(x*getResources().getDisplayMetrics().density);}
    private GradientDrawable bg(int color,int stroke,int radius){
        GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));if(stroke!=0)d.setStroke(dp(1),stroke);return d;
    }
    private LinearLayout vertical(){LinearLayout l=new LinearLayout(this);l.setOrientation(LinearLayout.VERTICAL);return l;}
    private LinearLayout horizontal(){LinearLayout l=new LinearLayout(this);l.setGravity(Gravity.CENTER_VERTICAL);return l;}
    private TextView text(String s,float size,int color){
        TextView v=new TextView(this);v.setText(s);v.setTextSize(size);v.setTextColor(color);v.setIncludeFontPadding(false);v.setLineSpacing(dp(2),1f);return v;
    }
    private TextView strong(String s,float size,int color){TextView v=text(s,size,color);v.setTypeface(android.graphics.Typeface.DEFAULT,1);return v;}
    private TextView button(String s,Runnable action,boolean active){
        TextView v=strong(s,13,active?WHITE:PURPLE);v.setGravity(Gravity.CENTER);v.setMinHeight(dp(43));v.setPadding(dp(9),dp(8),dp(9),dp(8));v.setBackground(bg(active?0xff59419a:CARD,active?PURPLE:LINE,13));v.setOnClickListener(w->action.run());return v;
    }
    private void weight(LinearLayout l,View v){LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-2,1);p.setMargins(dp(3),0,dp(3),0);l.addView(v,p);}
    private void space(LinearLayout l,int n){View v=new View(this);l.addView(v,new LinearLayout.LayoutParams(1,dp(n)));}
    private LinearLayout card(LinearLayout target){
        LinearLayout l=vertical();l.setPadding(dp(15),dp(14),dp(15),dp(14));l.setBackground(bg(CARD,LINE,17));
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.bottomMargin=dp(10);target.addView(l,lp);return l;
    }
    @Override public void onCreate(Bundle b){
        super.onCreate(b);
        root=vertical();root.setBackgroundColor(BG);
        root.setOnApplyWindowInsetsListener((v,insets)->{
            if(Build.VERSION.SDK_INT>=30){android.graphics.Insets a=insets.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());v.setPadding(a.left,a.top,a.right,a.bottom);}
            return insets;
        });
        if(Build.VERSION.SDK_INT>=30)getWindow().setDecorFitsSystemWindows(false);
        setContentView(root);buildShell();
        if(Secrets.configured(this)){startMonitor();showTab(0,false);}else settings();
    }
    @Override protected void onStart(){
        super.onStart();IntentFilter f=new IntentFilter(MonitorService.ACTION);
        if(Build.VERSION.SDK_INT>=33)registerReceiver(receiver,f,Context.RECEIVER_NOT_EXPORTED);else registerReceiver(receiver,f);
        registered=true;refresh(true);
    }
    @Override protected void onStop(){if(registered){unregisterReceiver(receiver);registered=false;}ui.removeCallbacks(refreshTask);refreshScheduled=false;super.onStop();}
    private void buildShell(){
        root.removeAllViews();header=vertical();header.setPadding(dp(18),dp(17),dp(18),dp(12));
        LinearLayout top=horizontal();TextView logo=strong("N",25,PURPLE);logo.setGravity(Gravity.CENTER);logo.setBackground(bg(0xff211638,0xff6945a7,12));top.addView(logo,new LinearLayout.LayoutParams(dp(42),dp(42)));
        LinearLayout title=vertical();title.setPadding(dp(12),0,0,0);title.addView(strong("Nebulla Monitor",22,WHITE));statusText=text("Підключення…",12,MUTED);title.addView(statusText);top.addView(title,new LinearLayout.LayoutParams(0,-2,1));
        TextView gear=button("⚙",this::settings,false);top.addView(gear,new LinearLayout.LayoutParams(dp(45),dp(43)));header.addView(top);
        root.addView(header);body=vertical();root.addView(body,new LinearLayout.LayoutParams(-1,0,1));
        nav=horizontal();nav.setPadding(dp(5),dp(7),dp(5),dp(9));nav.setBackgroundColor(0xff100c19);root.addView(nav);buildNav();
    }
    private void buildNav(){
        nav.removeAllViews();
        String[] icons={"◈","≡","✦","♟","!"};
        for(int i=0;i<TABS.length;i++){
            final int t=i;LinearLayout cell=vertical();cell.setGravity(Gravity.CENTER);cell.setPadding(0,dp(8),0,dp(8));
            cell.setBackground(bg(tab==i&&!showingSettings?0xff261b40:0xff100c19,0,12));
            TextView glyph=strong(icons[i],21,tab==i&&!showingSettings?PURPLE:MUTED);glyph.setGravity(Gravity.CENTER);cell.addView(glyph);
            TextView label=text(TABS[i],10,tab==i&&!showingSettings?WHITE:MUTED);label.setGravity(Gravity.CENTER);cell.addView(label);
            cell.setOnClickListener(v->showTab(t,true));weight(nav,cell);
        }
    }
    private void startMonitor(){
        if(!Secrets.configured(this)||MonitorService.running)return;
        try{
            startForegroundService(new Intent(this,MonitorService.class));
            if(Build.VERSION.SDK_INT>=33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},12);
        }catch(Exception e){toast("Не вдалося запустити монітор. Відкрий налаштування.");}
    }
    private void settings(){
        groupSelected=null;groupGeneration++;logGeneration++;showingSettings=true;buildNav();body.removeAllViews();ScrollView ss=new ScrollView(this);body.addView(ss,new LinearLayout.LayoutParams(-1,-1));LinearLayout l=vertical();l.setPadding(dp(18),dp(8),dp(18),dp(18));ss.addView(l);
        l.addView(strong("Підключення до VPS",26,WHITE));space(l,10);
        l.addView(text("Потрібні HTTPS-адреса монітора та окремий ключ власника з сервера. Ключ бота не вводь.",14,MUTED));space(l,17);
        LinearLayout c=card(l);c.addView(text("HTTPS URL",12,MUTED));
        EditText url=new EditText(this);url.setTextColor(WHITE);url.setTextSize(15);url.setSingleLine(true);url.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);url.setText(Secrets.url(this).isEmpty()?"https://nebullamusic.duckdns.org/nebulla-monitor":Secrets.url(this));c.addView(url);
        space(c,12);c.addView(text("Ключ монітора",12,MUTED));EditText key=new EditText(this);key.setTextColor(WHITE);key.setTextSize(15);key.setSingleLine(true);key.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);key.setHint(Secrets.configured(this)?"Введи для зміни":"64 символи");c.addView(key);
        space(c,12);
        LinearLayout keyHelp=vertical();keyHelp.setPadding(dp(12),dp(10),dp(12),dp(10));keyHelp.setBackground(bg(0xff211638,LINE,10));
        keyHelp.addView(strong("Як дізнатися ключ?",14,PURPLE));space(keyHelp,6);
        keyHelp.addView(text("Підключись до VPS через SSH під користувачем Guestmaxtop і виконай команду:",12,MUTED));space(keyHelp,8);
        final String keyCommand="cat ~/.nebulla-monitor/token";
        TextView commandText=text(keyCommand,13,WHITE);commandText.setTypeface(Typeface.MONOSPACE);commandText.setTextIsSelectable(true);keyHelp.addView(commandText);space(keyHelp,8);
        keyHelp.addView(button("Копіювати команду",()->clip(keyCommand),false));space(keyHelp,8);
        keyHelp.addView(text("Скопіюй отриманий 64-символьний ключ із термінала в поле вище. Не надсилай його в чат і не використовуй BOT_TOKEN.",12,MUTED));
        c.addView(keyHelp);
        space(c,10);c.addView(button("Зберегти та підключити",()->{
            try{
                String newUrl=Secrets.validate(url.getText().toString());
                String token=key.getText().toString().trim();
                if(token.isEmpty()&&Secrets.configured(this)){
                    if(!newUrl.equals(Secrets.url(this)))throw new Exception("Для іншої адреси введи ключ заново");
                    token=Secrets.token(this);
                }
                stopService(new Intent(this,MonitorService.class));MonitorService.clearData();Secrets.save(this,newUrl,token);
                key.setText("");ui.postDelayed(()->{startMonitor();showTab(0,true);},350);
            }catch(Exception e){toast("Перевір HTTPS-адресу та 64-символьний ключ");}
        },true));
        space(l,8);l.addView(button("Запустити моніторинг",()->{startMonitor();showTab(0,true);},false));
        space(l,8);l.addView(button("Зупинити моніторинг",()->{stopService(new Intent(this,MonitorService.class));toast("Моніторинг зупинено");},false));
        space(l,8);l.addView(button("Видалити підключення",()->new AlertDialog.Builder(this).setTitle("Видалити ключ з телефону?").setNegativeButton("Ні",null).setPositiveButton("Видалити",(d,w)->{
            stopService(new Intent(this,MonitorService.class));Secrets.clear(this);MonitorService.clearData();settings();}).show(),false));
        space(l,12);l.addView(text("Android може обмежувати роботу у фоні. VPS зберігає незалежний журнал; історію можна копіювати після повторного підключення.",13,MUTED));
    }
    private void showTab(int target,boolean animate){
        groupSelected=null;groupGeneration++;logGeneration++;journalError="";groupLoading=false;loadNotes();logLimit=LOG_PAGE_SIZE;lastLogRevision=-1;showingSettings=false;tab=target;rendered=-1;paused=false;buildNav();body.removeAllViews();
        panel=vertical();panel.setPadding(dp(16),dp(4),dp(16),dp(5));body.addView(panel,new LinearLayout.LayoutParams(-1,-2));
        String[] headings={"Стан інфраструктури","Журнал наживо","Текстові моделі","Активність груп","Помилки та попередження"};
        panel.addView(strong(headings[tab],24,WHITE));streamText=text("",12,MUTED);panel.addView(streamText);space(panel,9);
        LinearLayout tools=horizontal();weight(tools,button("Копіювати все",this::copyAll,false));weight(tools,button("За період",this::chooseRange,false));panel.addView(tools);
        if(tab==3)groupListControls();
        if(tab==1||tab==4){
            space(panel,8);LinearLayout switches=horizontal();
            if(tab==4){
                weight(switches,button("ШІ",()->{errorTab=0;showTab(4,false);},errorTab==0));
                weight(switches,button("Бот",()->{errorTab=1;showTab(4,false);},errorTab==1));
            }else{
                String[] choices={"Усі","ШІ","Команди","Бот / VPS"};
                for(int i=0;i<choices.length;i++){final int index=i;weight(switches,button(choices[i],()->{logTab=index;showTab(1,false);},logTab==i));}
            }
            panel.addView(switches);space(panel,5);
            LinearLayout noteTools=horizontal();weight(noteTools,button("+ Примітка",this::addNote,false));weight(noteTools,button("Усі примітки",this::listNotes,false));panel.addView(noteTools);space(panel,5);
            TextView pause=button("Пауза Ⅱ",()->{},false);pause.setOnClickListener(v->{paused=!paused;pause.setText(paused?"Продовжити ▶":"Пауза Ⅱ");if(!paused)refresh(true);});panel.addView(pause);
            logList=new ListView(this);logList.setBackgroundColor(BG);logList.setDivider(null);logList.setPadding(dp(16),dp(4),dp(16),dp(8));logList.setClipToPadding(false);
            moreLogs=button("Показати старіші логи",()->{logLimit+=LOG_PAGE_SIZE;refresh(true);},false);
            moreLogs.setVisibility(View.GONE);
            logList.addFooterView(moreLogs,null,false);
            adapter=new LogAdapter();logList.setAdapter(adapter);
            FrameLayout logFrame=new FrameLayout(this);logFrame.addView(logList,new FrameLayout.LayoutParams(-1,-1));
            TextView empty=text("Немає записів у вибраному розділі",14,MUTED);empty.setGravity(Gravity.CENTER);logFrame.addView(empty,new FrameLayout.LayoutParams(-1,-1));logList.setEmptyView(empty);
            body.addView(logFrame,new LinearLayout.LayoutParams(-1,0,1));
            logList.setOnItemClickListener((parent,v,pos,id)->{if(pos>=adapter.items.size())return;JSONObject item=adapter.items.get(pos);if(item.optBoolean("note")){noteMenu(item);return;}String raw=item.optString("message");new AlertDialog.Builder(this).setTitle(formatTime(item.optDouble("ts"))).setMessage(preview(raw,20000)).setPositiveButton("Закрити",null).setNeutralButton("Копіювати все",(d,w)->copyOrSave(formatEvent(item))).show();});
        }else{
            scroll=new ScrollView(this);scroll.setFillViewport(true);content=vertical();content.setPadding(dp(16),dp(4),dp(16),dp(14));scroll.addView(content);body.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        }
        refresh(true);if(animate){body.setAlpha(0.65f);body.animate().alpha(1f).setDuration(150).start();}
    }
    private void refresh(boolean force){
        if(statusText==null)return;statusText.setText("● "+MonitorService.status);
        statusText.setTextColor("VPS онлайн".equals(MonitorService.status)?GREEN:AMBER);
        if(showingSettings||streamText==null)return;
        JSONObject snap=MonitorService.snapshot;
        streamText.setText(MonitorService.streamStatus+"  ·  "+(snap.has("ts")?"Оновлено "+formatTime(snap.optDouble("ts")):"Очікування даних")+((tab==1||tab==4)&&!MonitorService.historyStatus.isEmpty()?"\n"+MonitorService.historyStatus:""));
        if(tab==3&&groupSelected!=null){fetchGroup(false);return;}
        if(tab==1||tab==4){
            if((paused&&!force)||adapter==null)return;
            if(!journalError.isEmpty())streamText.append("\n"+journalError);
            requestLogs(force);
            return;
        }
        double stamp=snap.optDouble("ts",-1);
        String state=MonitorService.status+"|"+snap.optString("journal_ready");
        if(!force&&stamp==rendered&&state.equals(renderedStatus))return;rendered=stamp;renderedStatus=state;
        if(content==null)return;int y=scroll.getScrollY();content.removeAllViews();
        if(!snap.has("system")){
            LinearLayout c=card(content);c.addView(strong("Дані ще не надійшли",18,WHITE));space(c,8);c.addView(text(MonitorService.status.contains("502")?"HTTP 502: Nginx відповідає, але сервер монітора недоступний. Перевір nebulla-monitor.service на VPS.":"Перевір адресу, ключ і стан сервісу на VPS.",14,MUTED));c.addView(button("Підключення",this::settings,false));return;
        }
        if(!"VPS онлайн".equals(MonitorService.status)){LinearLayout c=card(content);c.addView(text("Останні збережені дані. З'єднання неактивне.",13,AMBER));}
        if(tab==0&&snap.has("journal_ready")&&!snap.optBoolean("journal_ready")){LinearLayout c=card(content);c.addView(text("Архів логів ще не готовий. VPS імпортує журнал або сховище недоступне.",13,AMBER));}
        if(tab==0)server(snap.optJSONObject("system"));else if(tab==2)ai(snap);else groups(snap);
        scroll.post(()->scroll.scrollTo(0,y));
    }
    private static String preview(String raw,int limit){
        return raw.length()<=limit?raw:raw.substring(0,limit)+"\n… Повний запис доступний для копіювання";
    }
    private void requestLogs(boolean force){
        long revision=LogStore.revision.get();
        if(!force&&lastLogRevision==revision)return;
        if(logReadRunning){logReadAgain=true;return;}
        if(isFinishing()||isDestroyed()||logPool.isShutdown())return;
        logReadRunning=true;logReadAgain=false;
        final int generation=logGeneration,limit=logLimit;
        final String selectedScope=scope();
        final List<JSONObject> markers=sortedNotes();
        logPool.execute(()->{
            List<JSONObject> result=new ArrayList<>();boolean more=false;String failure="";
            try{
                result=LogStore.get(this).recent(LogStore.endpoint(this),selectedScope,limit+1);
                more=result.size()>limit;
                if(more)result.remove(result.size()-1);
                double oldest=more&&!result.isEmpty()?result.get(result.size()-1).optDouble("ts"):Double.NEGATIVE_INFINITY;
                for(JSONObject n:markers)if(n.optDouble("ts")>=oldest)result.add(n);
                result.sort(NEWEST_FIRST);
            }catch(Exception e){failure="Локальне сховище недоступне";}
            final List<JSONObject> rows=result;final boolean hasMore=more;final String error=failure;
            ui.post(()->{
                logReadRunning=false;
                if(isFinishing()||isDestroyed())return;
                if(generation==logGeneration&&!showingSettings&&(tab==1||tab==4)&&adapter!=null&&logList!=null){
                    journalError=error;
                    if(error.isEmpty()){
                        lastLogRevision=revision;
                        if(!paused)applyLogs(rows,hasMore);
                    }else{streamText.append("\n"+error);}
                }
                boolean again=logReadAgain;logReadAgain=false;
                if(again&&!showingSettings&&(tab==1||tab==4)&&!paused)requestLogs(true);
            });
        });
    }
    private void applyLogs(List<JSONObject> rows,boolean more){
        moreLogs.setVisibility(more?View.VISIBLE:View.GONE);
        int first=logList.getFirstVisiblePosition();View child=logList.getChildAt(0);
        int top=child==null?0:child.getTop();JSONObject anchor=first<adapter.items.size()?adapter.items.get(first):null;
        boolean atTop=adapter.items.isEmpty()||(first==0&&top>=logList.getPaddingTop()-dp(2));
        adapter.items=rows;adapter.notifyDataSetChanged();
        if(atTop&&!rows.isEmpty())logList.setSelection(0);
        else if(anchor!=null){
            String key=LogStore.key(anchor);
            for(int i=0;i<rows.size();i++)if(key.equals(LogStore.key(rows.get(i)))){logList.setSelectionFromTop(i,top-logList.getPaddingTop());break;}
        }
    }
    private boolean matches(JSONObject e){
        String c=e.optString("category"),l=e.optString("level");
        if(tab==4)return (l.equals("error")||l.equals("warning"))&&(errorTab==0?c.equals("ai"):!c.equals("ai"));
        if(logTab==0)return true;if(logTab==1)return c.equals("ai");if(logTab==2)return c.equals("command");return !c.equals("ai")&&!c.equals("command");
    }
    private void pair(LinearLayout l,String key,String value){LinearLayout r=horizontal();TextView a=text(key,13,MUTED),b=strong(value,13,WHITE);b.setGravity(Gravity.END);r.addView(a,new LinearLayout.LayoutParams(0,-2,1));r.addView(b,new LinearLayout.LayoutParams(0,-2,1));r.setPadding(0,dp(6),0,dp(6));l.addView(r);}
    private String value(JSONObject j,String key){return j==null||j.isNull(key)?"—":j.optString(key,"—");}
    private String bytes(long n){if(n<0)return "—";return String.format(Locale.US,"%.2f ГБ",n/1073741824.0);}
    private String duration(double x){if(!Double.isFinite(x)||x<0)return "—";long s=(long)x;return (s/86400>0?s/86400+" д ":"")+String.format(Locale.US,"%02d:%02d:%02d",s/3600%24,s/60%60,s%60);}
    private void server(JSONObject s){
        if(s==null)return;
        String state=s.optString("bot_state","unknown");LinearLayout c=card(content);c.addView(text("NEBULLA · SYSTEMD",11,MUTED));space(c,9);
        c.addView(strong("● "+("active".equals(state)?"Бот працює":"Стан: "+state),23,"active".equals(state)?GREEN:AMBER));
        pair(c,"PID",value(s,"bot_pid"));pair(c,"Перезапуски",value(s,"bot_restarts"));pair(c,"Час роботи бота",duration(s.optDouble("bot_uptime",Double.NaN)));
        LinearLayout metrics=card(content);metrics.addView(strong("Ресурси VPS",19,WHITE));space(metrics,10);
        TextView cpu=strong(value(s,"cpu")+"%",30,PURPLE);metrics.addView(cpu);metrics.addView(text("CPU · останні вимірювання",12,MUTED));space(metrics,8);
        metrics.addView(new CpuChart(this),new LinearLayout.LayoutParams(-1,dp(112)));space(metrics,8);
        long rt=s.optLong("ram_total",-1),ru=s.optLong("ram_used",-1),dt=s.optLong("disk_total",-1),du=s.optLong("disk_used",-1);
        meter(metrics,"RAM",ru,rt);meter(metrics,"Диск",du,dt);pair(metrics,"Час роботи VPS",duration(s.optDouble("uptime",Double.NaN)));
    }
    private void meter(LinearLayout l,String title,long used,long total){pair(l,title,bytes(used)+" / "+bytes(total));ProgressBar b=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);b.setMax(1000);b.setProgress(total>0&&used>=0?(int)(1000.0*used/total):0);b.setProgressTintList(android.content.res.ColorStateList.valueOf(PURPLE));l.addView(b,new LinearLayout.LayoutParams(-1,dp(8)));space(l,12);}
    private void ai(JSONObject snap){
        JSONArray models=snap.optJSONArray("models");if(models==null)return;long tokens=0,attempts=0,errors=0;
        for(int i=0;i<models.length();i++){JSONObject m=models.optJSONObject(i);if(m!=null){tokens+=m.optLong("tokens");attempts+=m.optLong("attempts");errors+=m.optLong("errors");}}
        LinearLayout total=card(content);total.addView(text("Сьогодні · "+snap.optString("day")+" UTC",12,MUTED));pair(total,"Запити сьогодні / загалом",value(snap,"text_requests")+" / "+value(snap,"text_requests_total"));pair(total,"Токени",String.valueOf(tokens));pair(total,"Спроби API",String.valueOf(attempts));pair(total,"Помилки API",String.valueOf(errors));space(content,4);
        for(int i=0;i<models.length();i++){JSONObject m=models.optJSONObject(i);if(m==null)continue;String key="ai:"+m.optString("name");LinearLayout c=card(content);
            boolean open=expanded.contains(key);String last=m.optString("last","");boolean ok=last.equals("HTTP 200 OK");
            TextView h=strong((open?"▾ ":"▸ ")+m.optString("name"),16,WHITE);c.addView(h);space(c,5);
            c.addView(text(m.optLong("attempts")+" спроб  ·  "+m.optLong("tokens")+" ток.  ·  "+(m.isNull("last")?"Немає даних":last),12,m.isNull("last")?MUTED:ok?GREEN:AMBER));
            c.setOnClickListener(v->{if(!expanded.add(key))expanded.remove(key);refresh(true);});
            if(open){space(c,10);pair(c,"ID моделі",value(m,"model"));pair(c,"Успішні",value(m,"ok"));pair(c,"Помилки",value(m,"errors"));pair(c,"Середній час",value(m,"latency_ms")+" мс");pair(c,"Останній стан",value(m,"last"));if(!m.isNull("verified"))pair(c,"Перевірено",m.optInt("verified")==1?"Так":"Ні");}
        }
        unavailable(snap);
    }
    private String groupName(JSONObject g){
        String title=value(g,"title");return title.equals("—")||title.trim().isEmpty()?"Група "+g.optString("chat"):title;
    }
    private String groupStatus(JSONObject g){return g.isNull("present")?"Статус невідомий":g.optBoolean("present")?"Бот присутній":"Бот відсутній";}
    private void groupListControls(){
        space(panel,8);EditText search=new EditText(this);search.setSingleLine(true);search.setTextSize(15);search.setTextColor(WHITE);
        search.setHintTextColor(MUTED);search.setHint("Пошук за назвою, @username або ID");search.setText(groupSearch);search.setPadding(dp(13),dp(9),dp(13),dp(9));search.setBackground(bg(CARD,LINE,12));panel.addView(search);
        search.addTextChangedListener(new android.text.TextWatcher(){
            public void beforeTextChanged(CharSequence s,int st,int count,int after){}
            public void onTextChanged(CharSequence s,int st,int before,int count){groupSearch=s.toString();if(content!=null&&tab==3&&groupSelected==null)refresh(true);}
            public void afterTextChanged(android.text.Editable e){}
        });
        space(panel,7);LinearLayout filters=horizontal();String[] labels={"Усі","Присутній","Відсутній","Невідомі"};
        for(int i=0;i<labels.length;i++){final int k=i;weight(filters,button(labels[i],()->{groupFilter=k;showTab(3,false);},groupFilter==i));}panel.addView(filters);
    }
    private void setAvatar(ImageView view,JSONObject g){
        if(!g.optBoolean("avatar"))return;
        String chat=g.optString("chat"),url=Secrets.url(this),key=url+chat+":"+g.optString("metadata_at");
        Bitmap cached=avatarCache.get(key);if(cached!=null){view.setImageBitmap(cached);return;}
        if(!avatarPending.add(key))return;
        avatarPool.execute(()->{
            Bitmap result=null;HttpsURLConnection c=null;
            try{
                if(!chat.matches("-[0-9]+"))throw new IOException();
                c=(HttpsURLConnection)new URL(url+"v1/groups/"+chat+"/avatar").openConnection();
                c.setInstanceFollowRedirects(false);c.setConnectTimeout(8000);c.setReadTimeout(8000);
                c.setRequestProperty("Authorization","Bearer "+Secrets.token(this));
                if(c.getResponseCode()==200){try(InputStream in=c.getInputStream()){result=BitmapFactory.decodeStream(in);}}
            }catch(Exception ignored){}finally{if(c!=null)c.disconnect();}
            Bitmap image=result;ui.post(()->{avatarPending.remove(key);if(image!=null&&url.equals(Secrets.url(this))){avatarCache.put(key,image);view.setImageBitmap(image);
                if(tab==3&&groupSelected==null&&!view.isAttachedToWindow())refresh(true);}});
        });
    }
    private View avatar(JSONObject g,int size){
        FrameLayout f=new FrameLayout(this);f.setBackground(bg(0xff35244e,0,size/2));f.setClipToOutline(true);
        TextView initial=strong(groupName(g).substring(0,1).toUpperCase(Locale.ROOT),size/2f,PURPLE);initial.setGravity(Gravity.CENTER);f.addView(initial,new FrameLayout.LayoutParams(-1,-1));
        ImageView image=new ImageView(this);image.setScaleType(ImageView.ScaleType.CENTER_CROP);f.addView(image,new FrameLayout.LayoutParams(-1,-1));setAvatar(image,g);return f;
    }
    private void groups(JSONObject snap){
        JSONArray list=snap.optJSONArray("groups");if(list==null)return;
        List<JSONObject> rows=new ArrayList<>();int active=0;
        for(int i=0;i<list.length();i++){JSONObject g=list.optJSONObject(i);if(g!=null){rows.add(g);if(g.optBoolean("present"))active++;}}
        rows.sort(Comparator.comparing((JSONObject g)->!g.optBoolean("present")).thenComparing(g->groupName(g).toLowerCase(Locale.ROOT)));
        LinearLayout total=card(content);pair(total,"Відомі групи / бот присутній",rows.size()+" / "+active);
        String query=groupSearch.trim().toLowerCase(Locale.ROOT);int shown=0;
        for(JSONObject g:rows){
            if(groupFilter==1&&!g.optBoolean("present")||groupFilter==2&&(g.isNull("present")||g.optBoolean("present"))||groupFilter==3&&!g.isNull("present"))continue;
            if(!query.isEmpty()&&!(groupName(g)+" "+g.optString("chat")+" @"+g.optString("username","")).toLowerCase(Locale.ROOT).contains(query))continue;
            shown++;LinearLayout c=card(content);LinearLayout row=horizontal();row.addView(avatar(g,48),new LinearLayout.LayoutParams(dp(48),dp(48)));
            LinearLayout label=vertical();label.setPadding(dp(12),0,dp(6),0);label.addView(strong(groupName(g),16,WHITE));
            label.addView(text(groupStatus(g),12,g.optBoolean("present")?GREEN:MUTED));label.addView(text(g.optString("chat"),11,MUTED));row.addView(label,new LinearLayout.LayoutParams(0,-2,1));row.addView(strong("›",24,PURPLE));c.addView(row);
            c.setOnClickListener(v->openGroup(g));
        }
        if(shown==0)content.addView(text("Груп не знайдено",15,MUTED));
    }
    private void openGroup(JSONObject g){
        groupSelected=g.optString("chat");groupHeader=g;groupPeriod="day";groupDetails=null;groupError="";groupLoading=false;groupLastFetch=0;groupGeneration++;
        body.removeAllViews();panel=vertical();panel.setPadding(dp(16),dp(4),dp(16),dp(8));body.addView(panel);
        LinearLayout top=horizontal();top.addView(button("‹ Назад",()->showTab(3,true),false));TextView head=strong(groupName(g),20,WHITE);head.setPadding(dp(12),0,0,0);top.addView(head,new LinearLayout.LayoutParams(0,-2,1));panel.addView(top);space(panel,8);
        LinearLayout controls=horizontal();weight(controls,button("Копіювати звіт",()->{if(groupDetails==null)toast("Дані ще не надійшли");else copyOrSave(groupDetails.toString());},false));
        weight(controls,button("Оновити",()->fetchGroup(true),false));panel.addView(controls);space(panel,8);
        LinearLayout periods=horizontal();String[] labels={"День","Тиждень","Місяць","Весь час"},keys={"day","week","month","all"};
        for(int k=0;k<keys.length;k++){final int index=k;weight(periods,button(labels[k],()->{
            if(groupPeriod.equals(keys[index]))return;groupPeriod=keys[index];groupGeneration++;groupLoading=false;groupDetails=null;groupError="";
            for(int n=0;n<periods.getChildCount();n++)periods.getChildAt(n).setBackground(bg(n==index?0xff59419a:CARD,n==index?PURPLE:LINE,13));
            renderGroup(false);fetchGroup(true);
        },k==0));}panel.addView(periods);
        scroll=new ScrollView(this);scroll.setFillViewport(true);content=vertical();content.setPadding(dp(16),dp(4),dp(16),dp(14));scroll.addView(content);body.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        renderGroup(false);body.setAlpha(.5f);body.animate().alpha(1f).setDuration(180).start();fetchGroup(true);
    }
    @Override protected void onDestroy(){groupGeneration++;logGeneration++;logPool.shutdownNow();avatarPool.shutdownNow();ui.removeCallbacks(refreshTask);super.onDestroy();}
    @Override public void onBackPressed(){if(tab==3&&groupSelected!=null){showTab(3,true);return;}super.onBackPressed();}
    private void fetchGroup(boolean force){
        if(groupSelected==null||groupLoading||!Secrets.configured(this))return;
        if(!force&&SystemClock.elapsedRealtime()-groupLastFetch<10000)return;
        groupLoading=true;groupLastFetch=SystemClock.elapsedRealtime();final int generation=groupGeneration;
        final String chat=groupSelected,period=groupPeriod,url=Secrets.url(this);
        new Thread(()->{
            JSONObject data=null;String error="";HttpsURLConnection c=null;
            try{
                if(!chat.matches("-[0-9]+"))throw new IOException();
                c=(HttpsURLConnection)new URL(url+"v1/groups/"+chat+"?period="+period).openConnection();
                c.setInstanceFollowRedirects(false);c.setConnectTimeout(10000);c.setReadTimeout(15000);c.setRequestProperty("Authorization","Bearer "+Secrets.token(this));
                int status=c.getResponseCode();if(status!=200)throw new IOException("HTTP "+status);
                try(InputStream in=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
                    byte[] b=new byte[8192];int n;while((n=in.read(b))!=-1){if(out.size()+n>4000000)throw new IOException();out.write(b,0,n);}data=new JSONObject(out.toString("UTF-8"));
                }
            }catch(Exception e){error="Не вдалося отримати статистику"+(e.getMessage()!=null&&e.getMessage().startsWith("HTTP")?" · "+e.getMessage():"")+". Перевір оновлення API на VPS.";}
            finally{if(c!=null)c.disconnect();}
            final JSONObject result=data;final String failure=error;
            ui.post(()->{
                if(isFinishing()||generation!=groupGeneration||!url.equals(Secrets.url(this))||groupSelected==null)return;
                groupLoading=false;boolean changed=!failure.equals(groupError)||result!=null&&(groupDetails==null||!result.toString().equals(groupDetails.toString()));
                groupError=failure;if(result!=null)groupDetails=result;if(changed||groupDetails==null)renderGroup(true);
            });
        },"group-stats").start();
    }
    private void renderGroup(boolean preserve){
        if(groupSelected==null||content==null)return;
        int y=preserve?scroll.getScrollY():0;content.removeAllViews();JSONObject g=groupDetails==null?groupHeader:groupDetails;
        LinearLayout h=card(content);LinearLayout row=horizontal();row.addView(avatar(g,64),new LinearLayout.LayoutParams(dp(64),dp(64)));
        LinearLayout title=vertical();title.setPadding(dp(12),0,0,0);title.addView(strong(groupName(g),19,WHITE));title.addView(text(groupStatus(g),13,g.optBoolean("present")?GREEN:MUTED));title.addView(text(g.optString("chat"),12,MUTED));row.addView(title,new LinearLayout.LayoutParams(0,-2,1));h.addView(row);
        String link=g.optString("link","");if(link.matches("https://t\\.me/[A-Za-z0-9_+/-]+")){space(h,10);h.addView(button("Відкрити чат у Telegram ↗",()->{
            try{startActivity(new Intent(Intent.ACTION_VIEW,android.net.Uri.parse(link)));}catch(Exception e){clip(link);}
        },false));}
        if(!groupError.isEmpty()){space(h,8);h.addView(text(groupError,13,AMBER));}
        if(groupDetails==null){space(h,8);h.addView(text(groupError.isEmpty()?"Завантажую статистику…":"Натисни «Оновити» для повторної спроби",14,MUTED));return;}
        JSONObject t=g.optJSONObject("totals");if(t==null)return;
        h.addView(text((g.isNull("start")?"Уся доступна історія":g.optString("start")+" — "+g.optString("end"))+" · UTC",12,MUTED));
        LinearLayout summary=card(content);summary.addView(strong("Активність",19,WHITE));space(summary,6);
        metricRow(summary,t,"Повідомлення (соц. облік)","historical_messages","Активні (соц. облік)","historical_active");
        metricRow(summary,t,"Отримано (новий облік)","messages","Активні (новий облік)","active_users");
        metricRow(summary,t,"Команди","received","Запити ШІ","requests");
        metricRow(summary,t,"Токени ШІ","tokens","Помилки команд","failed");
        pair(summary,"Учасники в локальному реєстрі",value(g,"roster_present")+" / "+value(g,"roster_known"));
        JSONArray series=g.optJSONArray("activity");if(series!=null&&series.length()>0){
            LinearLayout c=card(content);c.addView(strong("Динаміка активності",18,WHITE));c.addView(text("Фіолетовий — повідомлення (соц. облік) · зелений — команди · блакитний — запити ШІ. Лише дні з записами; довгі періоди згруповані.",11,MUTED));
            c.addView(new GroupChart(this,series),new LinearLayout.LayoutParams(-1,dp(132)));
            c.addView(text(series.optJSONObject(0).optString("day")+" — "+series.optJSONObject(series.length()-1).optString("day"),11,MUTED));
        }
        section(t,"Команди та відповіді",new String[]{"Отримано","З відповіддю","Мовчазні","Помилки"},new String[]{"received","replied","silent","failed"});
        JSONArray commands=g.optJSONArray("commands");if(commands!=null&&commands.length()>0){LinearLayout c=card(content);c.addView(strong("Усі зафіксовані команди",18,WHITE));for(int i=0;i<commands.length();i++){JSONObject q=commands.optJSONObject(i);if(q!=null)pair(c,q.optString("name"),value(q,"received")+" · "+value(q,"replied")+" відп. · "+value(q,"failed")+" пом.");}}
        section(t,"ШІ та транскрипції",new String[]{"Запити","Токени","Успішно завершені","Невдалі","Спроби API","Голосові (облік бота)","Кружечки (облік бота)","Отримані голосові","Отримані кружечки","Збережені результати транскрипцій","Збережені відповіді ШІ"},new String[]{"requests","tokens","ai_completed","ai_failed","ai_attempts","voices","circles","voice_received","circle_received","completed_transcripts","completed_text"});
        JSONArray models=g.optJSONArray("models");if(models!=null&&models.length()>0){LinearLayout c=card(content);c.addView(strong("Обрані моделі ШІ",18,WHITE));for(int i=0;i<models.length();i++){JSONObject m=models.optJSONObject(i);if(m!=null)pair(c,m.optString("name"),value(m,"count"));}}
        section(t,"Модерація",new String[]{"Команди модерації","Бани","Розбани","Зміни обмежень","Видалення (API-операції)","Закріплення","Помилки API бота","Записи журналу модерації"},new String[]{"moderation_commands","bans","unbans","restrictions","deletions","pins","bot_api_errors","moderation_log"});
        JSONArray mod=g.optJSONArray("moderation");if(mod!=null&&mod.length()>0){LinearLayout c=card(content);c.addView(strong("Дії за журналом модерації",18,WHITE));for(int i=0;i<mod.length();i++){JSONObject m=mod.optJSONObject(i);if(m!=null)pair(c,m.optString("name"),value(m,"count"));}}
        LinearLayout economy=card(content);economy.addView(strong("Економіка групи",18,WHITE));pair(economy,"Поточний бонусний баланс",value(g,"group_bonus"));
        section(t,"Ігри та економіка",new String[]{"Команди ігор","Команди економіки"},new String[]{"game_commands","economy_commands"});
        content.addView(text("Лічильники команд не є кількістю завершених партій або транзакцій. Глобальний баланс не належить окремому чату.",12,MUTED));space(content,8);
        section(t,"Події групи",new String[]{"Вступи","Виходи","API надсилання ботом"},new String[]{"joins","leaves","bot_sends"});
        LinearLayout coverage=card(content);coverage.addView(strong("Покриття даних",17,WHITE));coverage.addView(text("— означає відсутність вимірювань. Дані до початку обліку та пропуски під час простою не відновлюються.",13,MUTED));JSONObject cv=g.optJSONObject("coverage");if(cv!=null){
            String[] keys={"overview","tokens","commands","activity","social_messages","mod_log","completed_transcripts","completed_text"},labels={"ШІ / аудіо","Токени","Команди","Новий облік активності","Соціальні повідомлення","Журнал модерації","Транскрипції","Відповіді ШІ"};
            for(int i=0;i<keys.length;i++)pair(coverage,labels[i],value(cv,keys[i]));}
        ScrollView current=scroll;current.post(()->{if(current==scroll)current.scrollTo(0,y);});
    }
    private void metricRow(LinearLayout parent,JSONObject t,String a,String ak,String b,String bk){
        LinearLayout row=horizontal();String[] labels={a,b},keys={ak,bk};
        for(int k=0;k<2;k++){LinearLayout box=vertical();box.setPadding(dp(11),dp(10),dp(11),dp(10));box.setBackground(bg(0xff221a32,LINE,12));box.addView(text(labels[k],12,MUTED));box.addView(strong(value(t,keys[k]),23,keys[k].equals("failed")?AMBER:PURPLE));weight(row,box);}parent.addView(row);space(parent,6);
    }
    private void section(JSONObject t,String heading,String[] labels,String[] keys){
        LinearLayout c=card(content);c.addView(strong(heading,18,WHITE));for(int i=0;i<keys.length;i++)pair(c,labels[i],value(t,keys[i]));
    }
    private final class GroupChart extends View{
        final JSONArray data;final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
        GroupChart(Context c,JSONArray data){super(c);this.data=data;}
        @Override protected void onDraw(Canvas canvas){
            int n=data.length(),step=Math.max(1,(n+59)/60),count=(n+step-1)/step;float[][] values=new float[count][3];float max=1;
            String[] keys={"historical_messages","received","requests"};int[] colors={PURPLE,GREEN,0xff75b9ff};
            for(int i=0;i<n;i++){JSONObject row=data.optJSONObject(i);if(row==null)continue;for(int k=0;k<3;k++){values[i/step][k]+=row.optLong(keys[k]);max=Math.max(max,values[i/step][k]);}}
            float bottom=getHeight()-dp(8),height=bottom-dp(8),w=(float)getWidth()/count;
            p.setColor(LINE);for(int i=0;i<=4;i++)canvas.drawLine(0,bottom-height*i/4,getWidth(),bottom-height*i/4,p);
            for(int i=0;i<count;i++)for(int k=0;k<3;k++){float x=i*w+k*w/3;p.setColor(colors[k]);canvas.drawRect(x,bottom-height*values[i][k]/max,x+Math.max(1,w/3-1),bottom,p);}
        }
    }
    private void unavailable(JSONObject snap){JSONArray a=snap.optJSONArray("unavailable");if(a!=null&&a.length()>0){LinearLayout c=card(content);c.addView(text("Частина таблиць ще недоступна: "+a.toString()+". Нульові значення для них не підтверджено.",12,AMBER));}}
    private String scope(){if(tab==0)return "server";if(tab==2)return "ai";if(tab==3)return "groups";if(tab==4)return errorTab==0?"errors_ai":"errors_bot";return logTab==1?"ai":logTab==2?"groups":logTab==3?"bot":"all";}
    private void copyAll(){
        if(tab==1||tab==4){downloadHistory(scope(),0,0);return;}
        JSONObject snap=MonitorService.snapshot;if(!snap.has("ts")){toast("Немає даних");return;}
        StringBuilder b=new StringBuilder("Nebulla Monitor · "+TABS[tab]+"\n"+formatTime(snap.optDouble("ts"))+"\n");
        if(tab==0)b.append(snap.optJSONObject("system"));
        else if(tab==2)b.append("День UTC: ").append(snap.optString("day")).append("\n").append(snap.optJSONArray("models"));
        else b.append("День UTC: ").append(snap.optString("day")).append("\n").append(snap.optJSONArray("groups"));
        try{String json=tab==0?snap.optJSONObject("system").toString(2):tab==2?snap.optJSONArray("models").toString(2):snap.optJSONArray("groups").toString(2);int first=b.indexOf("{");if(tab!=0)first=b.indexOf("[");if(first>=0)b.replace(first,b.length(),json);}catch(Exception ignored){}
        copyOrSave(b.toString());
    }
    private void chooseRange(){
        Calendar end=Calendar.getInstance();end.set(Calendar.SECOND,0);end.set(Calendar.MILLISECOND,0);Calendar start=(Calendar)end.clone();start.add(Calendar.HOUR_OF_DAY,-1);
        LinearLayout l=vertical();l.setPadding(dp(18),dp(12),dp(18),dp(10));l.addView(text("Часовий пояс телефону. Вибери дату й час початку та завершення.",14,MUTED));space(l,10);
        addDateControls(l,"Від",start);space(l,8);addDateControls(l,"До",end);
        AlertDialog d=new AlertDialog.Builder(this).setTitle("Копіювати логи за період").setView(l).setNegativeButton("Скасувати",null).setPositiveButton("Копіювати",null).create();
        d.setOnShowListener(x->d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{long from=start.getTimeInMillis()/1000,to=end.getTimeInMillis()/1000+59;if(from>to){toast("Початок має бути раніше завершення");return;}d.dismiss();downloadHistory(scope(),from,to);}));d.show();
    }
    private void addDateControls(LinearLayout l,String title,Calendar cal){
        l.addView(strong(title,15,WHITE));LinearLayout row=horizontal();
        TextView date=button(new SimpleDateFormat("dd.MM.yyyy",Locale.getDefault()).format(cal.getTime()),()->{},false);
        TextView time=button(new SimpleDateFormat("HH:mm",Locale.getDefault()).format(cal.getTime()),()->{},false);
        date.setOnClickListener(v->new DatePickerDialog(this,(p,y,m,d)->{cal.set(y,m,d);date.setText(new SimpleDateFormat("dd.MM.yyyy",Locale.getDefault()).format(cal.getTime()));},cal.get(Calendar.YEAR),cal.get(Calendar.MONTH),cal.get(Calendar.DAY_OF_MONTH)).show());
        time.setOnClickListener(v->new TimePickerDialog(this,(p,h,m)->{cal.set(Calendar.HOUR_OF_DAY,h);cal.set(Calendar.MINUTE,m);cal.set(Calendar.SECOND,0);cal.set(Calendar.MILLISECOND,0);time.setText(new SimpleDateFormat("HH:mm",Locale.getDefault()).format(cal.getTime()));},cal.get(Calendar.HOUR_OF_DAY),cal.get(Calendar.MINUTE),true).show());
        weight(row,date);weight(row,time);l.addView(row);
    }
    private void downloadHistory(String scope,long start,long end){downloadHistory(scope,start,end,Double.NEGATIVE_INFINITY,Double.POSITIVE_INFINITY);}
    private void downloadHistory(String scope,long start,long end,double exactStart,double exactEnd){
        if(!Secrets.configured(this)){toast("Спочатку налаштуй підключення");return;}
        ProgressDialog p=new ProgressDialog(this);p.setMessage("Отримую історію журналу з VPS…");p.setCancelable(true);p.show();
        final java.util.concurrent.atomic.AtomicBoolean canceled=new java.util.concurrent.atomic.AtomicBoolean();
        final java.util.concurrent.atomic.AtomicReference<HttpsURLConnection> conn=new java.util.concurrent.atomic.AtomicReference<>();
        p.setOnCancelListener(d->{canceled.set(true);HttpsURLConnection c=conn.get();if(c!=null)new Thread(c::disconnect,"cancel-export").start();});
        final String base=Secrets.url(this),token,endpoint;
        try{token=Secrets.token(this);endpoint=LogStore.hash(base+"\n"+token);}catch(Exception e){p.dismiss();toast("Ключ недоступний");return;}
        new Thread(()->{
            File file=null;HttpsURLConnection c=null;boolean complete=false;
            LogStore db=LogStore.get(this);
            try{
                String suffix="v1/history?scope="+scope+(start>0?"&since="+start+"&until="+end:"");
                c=(HttpsURLConnection)new URL(base+suffix).openConnection();conn.set(c);c.setInstanceFollowRedirects(false);c.setConnectTimeout(15000);c.setReadTimeout(60000);c.setRequestProperty("Authorization","Bearer "+token);
                if(c.getResponseCode()!=200)throw new IOException("HTTP "+c.getResponseCode());
                int count=0;List<JSONObject> batch=new ArrayList<>();
                try(BufferedReader r=new BufferedReader(new InputStreamReader(c.getInputStream(),StandardCharsets.UTF_8))){
                    String line;
                    while(!canceled.get()&&(line=r.readLine())!=null){JSONObject obj=new JSONObject(line);
                        if("end".equals(obj.optString("type"))){complete=obj.optBoolean("complete")&&obj.optInt("count",-1)==count;break;}
                        if(obj.has("message")){count++;batch.add(obj);}
                        if(batch.size()>=200){db.addBatch(endpoint,batch);batch.clear();}
                    }
                    db.addBatch(endpoint,batch);
                }
            }catch(Exception ignored){complete=false;}
            finally{if(c!=null)c.disconnect();}
            try{
                if(canceled.get())return;
                double from=Math.max(exactStart,start>0?start:Double.NEGATIVE_INFINITY);
                double to=Math.min(exactEnd,end>0?end+1.0:Double.POSITIVE_INFINITY);
                file=File.createTempFile("nebulla-logs-",".txt",getCacheDir());
                int count=0;
                try(android.database.Cursor rows=db.export(endpoint,scope,from,to);
                    BufferedWriter w=new BufferedWriter(new OutputStreamWriter(new FileOutputStream(file),StandardCharsets.UTF_8))){
                    while(!canceled.get()&&rows.moveToNext()){w.write(formatEvent(new JSONObject(rows.getString(0))));w.newLine();count++;}
                }
                final File result=file;final int n=count;final boolean full=complete;
                ui.post(()->{p.dismiss();if(canceled.get()||isFinishing()){result.delete();return;}
                    if(n==0){result.delete();toast(full?"У цьому розділі немає логів за період":"Немає локальних логів; VPS недоступний");}
                    else if(!full)new AlertDialog.Builder(this).setTitle("Локальний журнал").setMessage("Не вдалося перевірити повну історію на VPS. Доступні збережені записи: "+n+".").setPositiveButton("Копіювати",(d,w)->deliverFile(result)).setNegativeButton("Скасувати",(d,w)->result.delete()).setOnCancelListener(d->result.delete()).show();
                    else deliverFile(result);refresh(false);});
            }catch(Exception e){if(file!=null)file.delete();ui.post(()->{p.dismiss();if(!canceled.get())toast("Не вдалося прочитати журнал.");});}
        },"history-export").start();
    }
    private void copyOrSave(String s){
        if(s.getBytes(StandardCharsets.UTF_8).length<350000){clip(s);return;}
        try{File f=File.createTempFile("nebulla-stats-",".txt",getCacheDir());try(FileOutputStream o=new FileOutputStream(f)){o.write(s.getBytes(StandardCharsets.UTF_8));}deliverFile(f);}catch(IOException e){toast("Не вдалося зберегти звіт");}
    }
    private void deliverFile(File f){
        try{
            if(f.length()<350000){ByteArrayOutputStream o=new ByteArrayOutputStream();try(InputStream in=new FileInputStream(f)){byte[] b=new byte[4096];int n;while((n=in.read(b))!=-1)o.write(b,0,n);}clip(o.toString("UTF-8"));f.delete();}
            else new AlertDialog.Builder(this).setTitle("Великий журнал").setMessage("Android не гарантує копіювання такого обсягу в буфер. Збережи весь журнал як TXT без скорочень.").setNegativeButton("Скасувати",(d,w)->f.delete()).setPositiveButton("Зберегти TXT",(d,w)->{pendingFile=f;Intent intent=new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("text/plain").addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_TITLE,"Nebulla-logs-"+new SimpleDateFormat("yyyyMMdd-HHmm",Locale.US).format(new Date())+".txt");startActivityForResult(intent,SAVE_FILE);}).show();
        }catch(Exception e){f.delete();toast("Не вдалося скопіювати");}
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);if(request!=SAVE_FILE||pendingFile==null)return;
        File f=pendingFile;pendingFile=null;
        if(result==RESULT_OK&&data!=null&&data.getData()!=null){
            final android.net.Uri destination=data.getData();
            new Thread(()->{
                boolean ok=false;
                try(InputStream in=new FileInputStream(f);OutputStream out=getContentResolver().openOutputStream(destination)){if(out==null)throw new IOException();byte[] b=new byte[16384];int n;while((n=in.read(b))!=-1)out.write(b,0,n);ok=true;}catch(Exception ignored){}
                finally{f.delete();}
                final boolean saved=ok;ui.post(()->toast(saved?"Журнал збережено":"Не вдалося зберегти файл"));
            },"save-log-file").start();
        }else f.delete();
    }
    private void clip(String s){
        try{ClipData d=ClipData.newPlainText("Nebulla Monitor",s);if(Build.VERSION.SDK_INT>=24){PersistableBundle meta=new PersistableBundle();meta.putBoolean("android.content.extra.IS_SENSITIVE",true);d.getDescription().setExtras(meta);}getSystemService(android.content.ClipboardManager.class).setPrimaryClip(d);toast("Скопійовано");}catch(Exception e){toast("Буфер обміну недоступний");}
    }
    private static String formatTime(double sec){return new SimpleDateFormat("dd.MM HH:mm:ss",Locale.getDefault()).format(new Date((long)(sec*1000)));}
    private static String formatEvent(JSONObject e){return new SimpleDateFormat("yyyy-MM-dd HH:mm:ss Z",Locale.getDefault()).format(new Date((long)(e.optDouble("ts")*1000)))+" ["+e.optString("level").toUpperCase(Locale.ROOT)+"] ["+e.optString("category")+"] "+e.optString("message");}
    private void toast(String s){Toast.makeText(this,s,Toast.LENGTH_SHORT).show();}
    private final class LogAdapter extends BaseAdapter {
        List<JSONObject> items=new ArrayList<>();
        public int getCount(){return items.size();}public Object getItem(int i){return items.get(i);}public long getItemId(int i){return i;}
        public View getView(int i,View old,android.view.ViewGroup parent){
            LinearLayout box=vertical();box.setPadding(dp(12),dp(10),dp(12),dp(8));JSONObject e=items.get(i);if(e.optBoolean("note")){box.setBackground(bg(0xff211638,PURPLE,10));box.addView(strong("⚑ Примітка · "+formatTime(e.optDouble("ts")),13,PURPLE));space(box,5);box.addView(text(noteName(e),14,WHITE));box.addView(text("Натисни для копіювання або редагування",11,MUTED));return box;}String level=e.optString("level","info");
            int color=level.equals("error")?RED:level.equals("warning")?AMBER:level.equals("debug")?MUTED:GREEN;
            LinearLayout h=horizontal();h.addView(strong(level.toUpperCase(Locale.ROOT)+" · "+e.optString("category"),11,color),new LinearLayout.LayoutParams(0,-2,1));h.addView(text(formatTime(e.optDouble("ts")),11,MUTED));box.addView(h);space(box,6);
            TextView line=text(preview(e.optString("message"),4000),13,WHITE);line.setTypeface(Typeface.MONOSPACE);line.setMaxLines(12);line.setEllipsize(android.text.TextUtils.TruncateAt.END);box.addView(line);space(box,6);View divider=new View(MainActivity.this);divider.setBackgroundColor(LINE);box.addView(divider,new LinearLayout.LayoutParams(-1,dp(1)));return box;
        }
    }
    private final class CpuChart extends View{
        Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);CpuChart(Context c){super(c);}
        @Override protected void onDraw(Canvas c){float w=getWidth(),h=getHeight();paint.setStrokeWidth(dp(1));paint.setColor(LINE);for(int i=0;i<=4;i++)c.drawLine(0,h*i/4,w,h*i/4,paint);
            List<Float> points=MonitorService.chartCopy();if(points.size()<2)return;Path path=new Path();for(int i=0;i<points.size();i++){float x=(float)i/(points.size()-1)*w,y=h*(1-Math.max(0,Math.min(100,points.get(i)))/100);if(i==0)path.moveTo(x,y);else path.lineTo(x,y);}paint.setColor(PURPLE);paint.setStyle(Paint.Style.STROKE);paint.setStrokeWidth(dp(2));c.drawPath(path,paint);paint.setStyle(Paint.Style.FILL);}
    }
}
