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
    private File pendingFile;
    private JSONArray notes=new JSONArray();
    private void loadNotes(){
        try{notes=new JSONArray(getPreferences(MODE_PRIVATE).getString("notes:"+Secrets.url(this),"[]"));}catch(Exception e){notes=new JSONArray();}
    }
    private void saveNotes(){getPreferences(MODE_PRIVATE).edit().putString("notes:"+Secrets.url(this),notes.toString()).apply();}
    private void addNote(){
        EditText input=new EditText(this);input.setHint("Наприклад: виправив помилку");
        new AlertDialog.Builder(this).setTitle("Нова примітка").setView(input).setNegativeButton("Скасувати",null).setPositiveButton("Додати",(d,w)->{
            JSONObject n=new JSONObject();try{n.put("note",true);n.put("id",UUID.randomUUID().toString());n.put("ts",System.currentTimeMillis()/1000.0);n.put("message",input.getText().toString().trim());notes.put(n);saveNotes();refresh(true);if(logList!=null)logList.setSelection(0);}catch(JSONException e){toast("Не вдалося створити примітку");}
        }).show();
    }
    private static final Comparator<JSONObject> NEWEST_FIRST=Comparator
        .comparingDouble((JSONObject e)->e.optDouble("ts")).reversed();
    private List<JSONObject> sortedNotes(){
        List<JSONObject> result=new ArrayList<>();
        for(int i=0;i<notes.length();i++){JSONObject n=notes.optJSONObject(i);if(n!=null)result.add(n);}
        result.sort(NEWEST_FIRST);return result;
    }
    private String noteLabel(JSONObject n){
        String name=n.optString("message").trim();
        return formatTime(n.optDouble("ts"))+" · "+(name.isEmpty()?"Без назви":name);
    }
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
    private final Runnable refreshTask=()->refresh(false);
    private void scheduleRefresh(){ui.removeCallbacks(refreshTask);ui.postDelayed(refreshTask,120);}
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
    @Override protected void onStop(){if(registered){unregisterReceiver(receiver);registered=false;}ui.removeCallbacks(refreshTask);super.onStop();}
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
        showingSettings=true;buildNav();body.removeAllViews();ScrollView ss=new ScrollView(this);body.addView(ss,new LinearLayout.LayoutParams(-1,-1));LinearLayout l=vertical();l.setPadding(dp(18),dp(8),dp(18),dp(18));ss.addView(l);
        l.addView(strong("Підключення до VPS",26,WHITE));space(l,10);
        l.addView(text("Потрібні HTTPS-адреса монітора та окремий ключ власника з сервера. Ключ бота не вводь.",14,MUTED));space(l,17);
        LinearLayout c=card(l);c.addView(text("HTTPS URL",12,MUTED));
        EditText url=new EditText(this);url.setTextColor(WHITE);url.setTextSize(15);url.setSingleLine(true);url.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);url.setText(Secrets.url(this).isEmpty()?"https://nebullamusic.duckdns.org/nebulla-monitor":Secrets.url(this));c.addView(url);
        space(c,12);c.addView(text("Ключ монітора",12,MUTED));EditText key=new EditText(this);key.setTextColor(WHITE);key.setTextSize(15);key.setSingleLine(true);key.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);key.setHint(Secrets.configured(this)?"Введи для зміни":"64 символи");c.addView(key);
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
        loadNotes();showingSettings=false;tab=target;rendered=-1;paused=false;buildNav();body.removeAllViews();
        panel=vertical();panel.setPadding(dp(16),dp(4),dp(16),dp(5));body.addView(panel,new LinearLayout.LayoutParams(-1,-2));
        String[] headings={"Стан інфраструктури","Журнал наживо","Текстові моделі","Активність груп","Помилки та попередження"};
        panel.addView(strong(headings[tab],24,WHITE));streamText=text("",12,MUTED);panel.addView(streamText);space(panel,9);
        LinearLayout tools=horizontal();weight(tools,button("Копіювати все",this::copyAll,false));weight(tools,button("За період",this::chooseRange,false));panel.addView(tools);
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
            adapter=new LogAdapter();logList.setAdapter(adapter);
            FrameLayout logFrame=new FrameLayout(this);logFrame.addView(logList,new FrameLayout.LayoutParams(-1,-1));
            TextView empty=text("Немає записів у вибраному розділі",14,MUTED);empty.setGravity(Gravity.CENTER);logFrame.addView(empty,new FrameLayout.LayoutParams(-1,-1));logList.setEmptyView(empty);
            body.addView(logFrame,new LinearLayout.LayoutParams(-1,0,1));
            logList.setOnItemClickListener((parent,v,pos,id)->{if(pos>=adapter.items.size())return;JSONObject item=adapter.items.get(pos);if(item.optBoolean("note")){noteMenu(item);return;}new AlertDialog.Builder(this).setTitle(formatTime(item.optDouble("ts"))).setMessage(item.optString("message")).setPositiveButton("Закрити",null).setNeutralButton("Копіювати",(d,w)->clip(formatEvent(item))).show();});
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
        streamText.setText(MonitorService.streamStatus+"  ·  "+(snap.has("ts")?"Оновлено "+formatTime(snap.optDouble("ts")):"Очікування даних"));
        if(tab==1||tab==4){
            if((paused&&!force)||adapter==null)return;List<JSONObject> source=MonitorService.logCopy();List<JSONObject> filtered=new ArrayList<>();
            for(JSONObject e:source)if(matches(e))filtered.add(e);filtered.addAll(sortedNotes());filtered.sort(NEWEST_FIRST);
            if(adapter.items.equals(filtered)&&!force)return;
            int first=logList.getFirstVisiblePosition();View child=logList.getChildAt(0);int top=child==null?0:child.getTop();JSONObject anchor=first<adapter.items.size()?adapter.items.get(first):null;
            boolean atTop=adapter.items.isEmpty()||(first==0&&top>=logList.getPaddingTop()-dp(2));adapter.items=filtered;adapter.notifyDataSetChanged();
            if(atTop&&!filtered.isEmpty())logList.setSelection(0);else if(anchor!=null){int index=filtered.indexOf(anchor);if(index>=0)logList.setSelectionFromTop(index,top-logList.getPaddingTop());}
            return;
        }
        double stamp=snap.optDouble("ts",-1);
        if(!force&&stamp==rendered)return;rendered=stamp;
        if(content==null)return;int y=scroll.getScrollY();content.removeAllViews();
        if(!snap.has("system")){
            LinearLayout c=card(content);c.addView(strong("Дані ще не надійшли",18,WHITE));space(c,8);c.addView(text("Перевір адресу, ключ і стан сервісу на VPS.",14,MUTED));c.addView(button("Підключення",this::settings,false));return;
        }
        if(!"VPS онлайн".equals(MonitorService.status)){LinearLayout c=card(content);c.addView(text("Останні збережені дані. З'єднання неактивне.",13,AMBER));}
        if(tab==0)server(snap.optJSONObject("system"));else if(tab==2)ai(snap);else groups(snap);
        scroll.post(()->scroll.scrollTo(0,y));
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
    private void groups(JSONObject snap){
        JSONArray list=snap.optJSONArray("groups");if(list==null)return;
        LinearLayout total=card(content);total.addView(text("Сьогодні · "+snap.optString("day")+" UTC",12,MUTED));long received=0,replied=0,failed=0,active=0;
        for(int i=0;i<list.length();i++){JSONObject g=list.optJSONObject(i);if(g!=null){received+=g.optLong("received");replied+=g.optLong("replied");failed+=g.optLong("failed");if(g.optBoolean("present"))active++;}}
        pair(total,"Групи (відомі / присутній)",list.length()+" / "+active);pair(total,"Отримано команд",String.valueOf(received));pair(total,"З відповіддю",String.valueOf(replied));pair(total,"Помилки виконання",String.valueOf(failed));
        for(int i=0;i<list.length();i++){JSONObject g=list.optJSONObject(i);if(g==null)continue;String key="group:"+g.optString("chat");boolean open=expanded.contains(key);LinearLayout c=card(content);c.addView(strong((open?"▾ ":"▸ ")+g.optString("chat"),16,WHITE));space(c,5);
            c.addView(text((g.isNull("present")?"Немає статусу":g.optBoolean("present")?"Бот присутній":"Бот відсутній")+" · "+g.optLong("received")+" команд",12,MUTED));
            c.setOnClickListener(v->{if(!expanded.add(key))expanded.remove(key);refresh(true);});
            if(open){space(c,8);pair(c,"ШІ-запити",value(g,"requests"));pair(c,"Токени",value(g,"tokens"));pair(c,"Голосові / кружечки",value(g,"voices")+" / "+value(g,"circles"));pair(c,"З відповіддю / мовчки",value(g,"replied")+" / "+value(g,"silent"));pair(c,"Помилки",value(g,"failed"));
                JSONArray cmd=g.optJSONArray("commands");if(cmd!=null)for(int j=0;j<cmd.length();j++){JSONObject q=cmd.optJSONObject(j);if(q!=null)pair(c,q.optString("name"),q.optLong("received")+" · "+q.optLong("replied")+" відп. · "+q.optLong("failed")+" пом.");}}
        }
        unavailable(snap);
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
        p.setOnCancelListener(d->{canceled.set(true);HttpsURLConnection c=conn.get();if(c!=null)c.disconnect();});
        new Thread(()->{
            File file=null;HttpsURLConnection c=null;
            try{
                String suffix="v1/history?scope="+scope+(start>0?"&since="+start+"&until="+end:"");
                c=(HttpsURLConnection)new URL(Secrets.url(this)+suffix).openConnection();conn.set(c);c.setInstanceFollowRedirects(false);c.setConnectTimeout(15000);c.setReadTimeout(60000);c.setRequestProperty("Authorization","Bearer "+Secrets.token(this));
                if(c.getResponseCode()!=200)throw new IOException("HTTP "+c.getResponseCode());
                file=File.createTempFile("nebulla-logs-",".txt",getCacheDir());boolean complete=false;int count=0;
                try(BufferedReader r=new BufferedReader(new InputStreamReader(c.getInputStream(),StandardCharsets.UTF_8));BufferedWriter w=new BufferedWriter(new OutputStreamWriter(new FileOutputStream(file),StandardCharsets.UTF_8))){
                    String line;
                    while(!canceled.get()&&(line=r.readLine())!=null){JSONObject obj=new JSONObject(line);
                        if("end".equals(obj.optString("type"))){complete=obj.optBoolean("complete")&&obj.optInt("count",-1)==count;break;}
                        if(obj.has("message")){count++;if(obj.optDouble("ts")>=exactStart&&obj.optDouble("ts")<exactEnd){w.write(formatEvent(obj));w.newLine();}}
                    }
                }
                if(canceled.get())throw new IOException();
                if(!complete)throw new IOException("Неповний журнал");
                final File result=file;final int n=file.length()>0?count:0;ui.post(()->{p.dismiss();if(canceled.get()||isFinishing()){result.delete();return;}if(n==0){result.delete();toast("У цьому розділі немає логів за період");}else deliverFile(result);});
            }catch(Exception e){if(file!=null)file.delete();ui.post(()->{p.dismiss();if(!canceled.get())toast("Не вдалося отримати повну історію. Перевір VPS.");});}
            finally{if(c!=null)c.disconnect();}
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
            try(InputStream in=new FileInputStream(f);OutputStream out=getContentResolver().openOutputStream(data.getData())){if(out==null)throw new IOException();byte[] b=new byte[16384];int n;while((n=in.read(b))!=-1)out.write(b,0,n);toast("Журнал збережено");}catch(Exception e){toast("Не вдалося зберегти файл");}
        }f.delete();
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
            LinearLayout box=vertical();box.setPadding(dp(12),dp(10),dp(12),dp(8));JSONObject e=items.get(i);if(e.optBoolean("note")){box.setBackground(bg(0xff211638,PURPLE,10));box.addView(strong("⚑ Примітка · "+formatTime(e.optDouble("ts")),13,PURPLE));space(box,5);box.addView(text(e.optString("message").isEmpty()?"Без назви":e.optString("message"),14,WHITE));box.addView(text("Натисни для копіювання або редагування",11,MUTED));return box;}String level=e.optString("level","info");
            int color=level.equals("error")?RED:level.equals("warning")?AMBER:level.equals("debug")?MUTED:GREEN;
            LinearLayout h=horizontal();h.addView(strong(level.toUpperCase(Locale.ROOT)+" · "+e.optString("category"),11,color),new LinearLayout.LayoutParams(0,-2,1));h.addView(text(formatTime(e.optDouble("ts")),11,MUTED));box.addView(h);space(box,6);
            TextView line=text(e.optString("message"),13,WHITE);line.setTypeface(Typeface.MONOSPACE);line.setMaxLines(12);line.setEllipsize(android.text.TextUtils.TruncateAt.END);box.addView(line);space(box,6);View divider=new View(MainActivity.this);divider.setBackgroundColor(LINE);box.addView(divider,new LinearLayout.LayoutParams(-1,dp(1)));return box;
        }
    }
    private final class CpuChart extends View{
        Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);CpuChart(Context c){super(c);}
        @Override protected void onDraw(Canvas c){float w=getWidth(),h=getHeight();paint.setStrokeWidth(dp(1));paint.setColor(LINE);for(int i=0;i<=4;i++)c.drawLine(0,h*i/4,w,h*i/4,paint);
            List<Float> points=MonitorService.chartCopy();if(points.size()<2)return;Path path=new Path();for(int i=0;i<points.size();i++){float x=(float)i/(points.size()-1)*w,y=h*(1-Math.max(0,Math.min(100,points.get(i)))/100);if(i==0)path.moveTo(x,y);else path.lineTo(x,y);}paint.setColor(PURPLE);paint.setStyle(Paint.Style.STROKE);paint.setStrokeWidth(dp(2));c.drawPath(path,paint);paint.setStyle(Paint.Style.FILL);}
    }
}
