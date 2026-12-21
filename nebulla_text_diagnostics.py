"""Safe diagnostics: never emit upstream response bodies, prompts or credentials."""
import asyncio
import re
import time


def classify_error(status, body=''):
    """Only fixed labels can leave this function, even for hostile error bodies."""
    body = body.lower()[:8192]
    rules = [
        (r"free_daily_limit_exceeded", "денна квота Munito вичерпана"),
        (r'(?:github).{0,80}(?:verif|connect|link|age|90\s*days)|(?:verif|connect|link).{0,80}github',
         'потрібна верифікація GitHub'),
        (r'free[_ -]?(?:llm|tier|plan|access).{0,100}(?:verif|activat|enable|eligible|required|not|denied)|not[_ -]?eligible',
         'безкоштовний доступ не активовано або недоступний'),
        (r'(?:tool|router|permission).{0,80}(?:disabled|forbidden|not[_ -]?allowed|denied|not[_ -]?enabled|not[_ -]?permitted)|(?:disabled|forbidden|not[_ -]?allowed|denied).{0,80}(?:tool|router)',
         'обмеження дозволів ключа або LLM router'),
        (r'invalid[_ -]?(?:api[_ -]?)?key|unauthorized|authentication[_ -]?failed|invalid[_ -]?token',
         'помилка автентифікації ключа'),
        (r'model[_ -]?(?:not[_ -]?(?:found|available|supported)|unavailable|disabled)|(?:unknown|unsupported)\s+model|no such model',
         'модель не знайдена або вимкнена'),
        (r'no[_ -]?(?:available[_ -]?)?(?:upstream|provider|route)|all[_ -]?providers?.{0,60}(?:fail|unavailable)|routing[_ -]?failed|upstream[_ -]?(?:unavailable|error|timeout)',
         'немає доступного upstream-маршруту'),
        (r'(?:reasoning_effort|reasoning effort|unsupported[_ -]?parameter|invalid[_ -]?parameter|unknown[_ -]?parameter)',
         'можлива несумісність параметрів запиту'),
        (r'insufficient[_ -]?(?:balance|credit|funds)|payment[_ -]?required|spending[_ -]?limit',
         'обмеження балансу або витрат'),
        (r'rate[_ -]?limit|quota[_ -]?(?:exceeded|exhausted)|too many requests',
         'обмеження частоти або квоти'),
    ]
    for pattern, label in rules:
        if re.search(pattern, body):
            return label
    return {
        400:'запит відхилено', 401:'автентифікація відхилена', 402:'потрібна перевірка балансу',
        403:'доступ заборонено; точну причину API не вказав',
        404:'ID або маршрут не знайдено; перевірити каталог',
        408:'час очікування вичерпано', 429:'ліміт API',
        500:'внутрішня помилка API', 502:'помилка upstream', 503:'сервіс або upstream недоступний',
        504:'тайм-аут upstream',
    }.get(status, 'причину не розпізнано')


async def response_error_label(response):
    cached = getattr(response, '_nebulla_error_summary', None)
    if cached is not None:
        return cached
    try:
        # Never wait for a long error stream; do not persist or show its contents.
        body = (await asyncio.wait_for(response.content.read(8192), timeout=0.4)).decode('utf-8', 'replace')
    except Exception:
        body = ''
    label = classify_error(response.status, body)
    response._nebulla_error_summary = label
    return label


def catalog_match(ids, model):
    """Compare only explicitly configured identity and its possible free spelling.
    A matching alias is information for the owner, not authorization to call it.
    """
    if model in ids:
        return 'точний ID знайдено'
    if model.endswith(':free') and model[:-5]+'-free' in ids:
        return 'точного ID немає; у каталозі є '+model[:-5]+'-free (не перевірено ціни)'
    return 'точного ID у каталозі немає'


def probe_payload(model, reasoning=False):
    data = {'model':model, 'messages':[{'role':'user','content':'Reply with only OK.'}],
            'max_tokens':256, 'stream':False}
    if reasoning:
        data['reasoning_effort']='low'
    return data


def extra_cooldown(seconds, failures):
    """Preserve first outage delay; extend repeated failures to at most an hour."""
    return min(3600, seconds * 2**min(5, max(0, failures-1)))


class DiagnosticProgress:
    """One safe, bounded status view for concurrent provider diagnostics."""
    terminal = frozenset({'ok','error','skipped','catalog'})
    icons = {'waiting':'⏳', 'active':'🔄', 'ok':'✅', 'error':'❌', 'skipped':'⏭', 'catalog':'📋'}

    def __init__(self, names, clock=time.monotonic):
        self.clock=clock
        self.started=clock()
        self.rows={name:('waiting','очікує') for name in names}

    def set(self,name,state,detail):
        if name in self.rows:
            self.rows[name]=(state,detail)

    def fail_unfinished(self,names):
        for name in names:
            if self.rows.get(name,('error',''))[0] not in self.terminal:
                self.set(name,'error','діагностику перервано')

    def render(self,finished=False):
        total=len(self.rows)
        done=sum(state in self.terminal for state,_ in self.rows.values())
        pct=100*done//total if total else 100
        bars=pct//10
        elapsed=max(0,int(self.clock()-self.started))
        lines=['✅ Діагностику завершено' if finished else '🔎 Діагностика API',
               f'[{"█"*bars}{"░"*(10-bars)}] {pct}% · {done}/{total}',
               f'⏱ Час: {elapsed//60:02d}:{elapsed%60:02d}', '']
        if finished:
            lines.append('Успішно: '+str(sum(s=='ok' for s,_ in self.rows.values()))+' · Помилки: '+str(sum(s=='error' for s,_ in self.rows.values()))+' · Пропущено: '+str(sum(s=='skipped' for s,_ in self.rows.values()))+' · Лише каталог: '+str(sum(s=='catalog' for s,_ in self.rows.values())))
        for name,(state,detail) in self.rows.items():
            lines.append(f'{self.icons[state]} {name} — {detail}')
        if not total:
            lines.append('Немає моделей для перевірки.')
        return '\n'.join(lines)[:3900]


async def diagnostic_progress_updates(progress,edit,stop,interval=4):
    """Heartbeat keeps elapsed time visible; Telegram failures cannot stop probes."""
    while True:
        try:
            await asyncio.wait_for(stop.wait(),timeout=interval)
            break
        except asyncio.TimeoutError:
            pass
        try:
            await asyncio.wait_for(edit(progress.render()),timeout=8)
        except Exception:
            pass
