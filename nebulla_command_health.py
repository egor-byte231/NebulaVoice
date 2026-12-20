"""Owner-only, read-only review of known groups; never send test posts."""
import asyncio

_GROUP_TABLES=('publication_membership','group_roster','broadcast_chats','text_groups',
               'text_group_usage','group_overview_daily','nebulla_chat_owner','nebulla_command_levels')
_PUBLIC_PROBES=('/help','/limit','/detect','бот','хто я','хто ти','найти','топ')

def table_exists(db,table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())

def known_groups(db):
    candidates=set()
    for table in _GROUP_TABLES:
        if table_exists(db,table):
            candidates.update(row[0] for row in db.execute(f'SELECT DISTINCT chat FROM {table} WHERE chat<0'))
    departed=set()
    if table_exists(db,'publication_membership'):
        departed={r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE chat<0 AND present=0')}
    return sorted(candidates-departed),len(candidates&departed)

def group_config(db,groups):
    config={chat:dict(owner=False,ai=True,levels={}) for chat in groups}
    if table_exists(db,'nebulla_chat_owner'):
        for (chat,) in db.execute('SELECT chat FROM nebulla_chat_owner'):
            if chat in config: config[chat]['owner']=True
    if table_exists(db,'text_disabled'):
        for (chat,) in db.execute('SELECT chat FROM text_disabled'):
            if chat in config: config[chat]['ai']=False
    if table_exists(db,'nebulla_command_levels'):
        params=','.join('?'*len(_PUBLIC_PROBES))
        for chat,key,level in db.execute('SELECT chat,command,level FROM nebulla_command_levels WHERE level>0 AND command IN ('+params+')',_PUBLIC_PROBES):
            if chat in config: config[chat]['levels'][key]=level
    return config

def member_state(member,info=None):
    status=getattr(member.status,'value',member.status)
    if status in ('left','kicked') or (status=='restricted' and not getattr(member,'is_member',False)):
        return 'absent','бот не є учасником'
    if status=='restricted' and not getattr(member,'can_send_messages',False):
        return 'blocked','боту заборонено надсилати повідомлення'
    if status=='creator':
        return 'full','власник групи'
    if status=='administrator':
        rights=(('can_delete_messages','видалення'),('can_restrict_members','обмеження'),('can_pin_messages','закріплення'))
        missing=[label for right,label in rights if not getattr(member,right,False)]
        return ('partial','адмінка, відсутні: '+', '.join(missing)) if missing else ('full','адмінка, основні дозволи є')
    if status not in ('member','restricted'):
        return 'unknown','невідомий статус: '+str(status)
    permissions=getattr(info,'permissions',None)
    if status=='member' and permissions is not None and getattr(permissions,'can_send_messages',None) is False:
        return 'blocked','типові дозволи групи забороняють текстові повідомлення'
    return 'public','без адмінки — лише базові функції'

async def inspect_groups(bot,groups):
    slots=asyncio.Semaphore(4)
    async def inspect(chat):
        async with slots:
            try:
                member=await asyncio.wait_for(bot.get_chat_member(chat,bot.id),8)
            except Exception as exc:
                return dict(chat=chat,title=str(chat),state='unknown',detail=type(exc).__name__)
            info=None
            try:
                info=await asyncio.wait_for(bot.get_chat(chat),5)
            except Exception:
                pass
            if info is not None and getattr(info,'type',None) not in ('group','supergroup'):
                return dict(chat=chat,title=str(chat),state='other',detail='не група')
            state,detail=member_state(member,info)
            title=getattr(info,'title',None) or str(chat)
            return dict(chat=chat,title=' '.join(title.split()),state=state,detail=detail)
    # Limit concurrent Telegram calls; individual failures do not hide other groups.
    return await asyncio.gather(*(inspect(chat) for chat in groups))

def report_pages(rows,configs,excluded,testing,privacy,internal_enabled):
    counts={key:sum(r['state']==key for r in rows) for key in ('full','partial','public','blocked','absent','unknown','other')}
    header=('🔍 Доступність команд Nebulla\n'
            f'Перевірено відомих записів: {len(rows)}\n'
            f"✅ Основні права: {counts['full']} · ⚠️ Часткові права: {counts['partial']}\n"
            f"💬 Без адмінки: {counts['public']} · 🚫 Заборона надсилання: {counts['blocked']}\n"
            f"Відсутній / не група: {counts['absent']+counts['other']} · Не вдалося перевірити: {counts['unknown']}\n"
            f'Історичних виключено: {excluded}\n'
            'Тестовий режим: '+('УВІМКНЕНО' if testing else 'вимкнено')+'\n'
            'Privacy Mode: '+('вимкнено для акаунта' if privacy is True else 'увімкнено' if privacy is False else 'невідомо')+'\n\n'
            'Це перевірка доступу та конфігурації, а не підтвердження фактичної відповіді. '
            'Для перевірки доставки напиши /help@Nebulavcbot у потрібній групі.')
    icons={'full':'✅','partial':'⚠️','public':'💬','blocked':'🚫','absent':'🚪','unknown':'❔','other':'—'}
    pages=[header]
    for r in sorted(rows,key=lambda r:(r['title'].casefold(),r['chat'])):
        cfg=configs.get(r['chat'],{})
        notes=[]
        if r['state'] in ('full','partial','public'):
            if not cfg.get('ai',True): notes.append('ШІ вимкнено')
            if not internal_enabled(r['chat']): notes.append('внутрішня система рівнів вимкнена')
            elif not cfg.get('owner',False): notes.append('власник ще не синхронізований')
            if cfg.get('levels'): notes.append('мін. рівні: '+', '.join(f'{k}={v}' for k,v in sorted(cfg['levels'].items())))
        title=r['title'][:140]
        line=f"\n\n{icons[r['state']]} {title} ({r['chat']})\n{r['detail']}"+('\n'+ '; '.join(notes) if notes else '')
        if len((pages[-1]+line).encode('utf-16-le'))//2>3900:
            pages.append(line.lstrip())
        else: pages[-1]+=line
    return pages
