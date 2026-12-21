"""Owner-only text API statistics; no credentials or provider response bodies."""
import math
from nebulla_text_providers import quota_description, MUNITO_MODELS

PAGE_SIZE = 8

# Public free-tier figures; Groq keys can belong to the same organization.
# Count one budget per model across keys unless independent limits are known.
GROQ_FREE_DAILY = {'openai/gpt-oss-120b': 200_000, 'openai/gpt-oss-20b': 200_000,
                   'qwen/qwen3.8-27b': 200_000}


def quota_summary(rows, aether, munito_used, vaaya_used):
    """Estimate currently configured capacity, never double-count shared pools.

    Usage follows each provider's quota window when available, otherwise a
    conservative estimate. The main UTC statistics remain a separate ledger.
    """
    pools = {}
    unknown = {}
    inactive = []
    eligible = {'configured', 'paused', 'unverified'}

    def describe(row):
        return dict(name=row['name'],provider=row['provider'],state=row['state'],
                    tokens=row['tokens'],attempts=row['attempts'])

    for row in rows:
        name, provider, state = row['name'], row['provider'], row['state']
        if row.get('kind') == 'external' or state == 'local' or name == 'Local Qwen':
            continue  # weather/search and local hardware are not text API token budgets
        if name in MUNITO_MODELS:
            identifier, limit = name, MUNITO_MODELS[name][1]
            used = max(munito_used.get(name,0),row['tokens'])
            label, basis = name.removeprefix('Munito '), 'UTC · облік з резервами'
        elif provider == 'AetherComputee':
            identifier, limit, used = provider, aether['limit'], aether['used']
            label, basis = 'Спільна квота', 'IST · облік з резервами'
        elif provider == 'Vaaya':
            identifier, limit, used = provider, 200_000, vaaya_used
            label, basis = 'Спільна квота', 'IST · верхня оцінка витрат'
        elif provider == 'Groq' and row['model'] in GROQ_FREE_DAILY:
            identifier, limit = 'Groq:'+row['model'], GROQ_FREE_DAILY[row['model']]
            used = sum(r['tokens'] for r in rows if r['provider']=='Groq' and r['model']==row['model'])
            label, basis = row['model'], 'UTC · оцінка, обидва ключі разом'
        else:
            reason = {'SandBase':'200 запитів/добу, не токени',
                      'SilvR':'$3,50/добу, не токени',
                      'Vireonix':'Погодинний ліміт, добовий не підтверджено'}.get(provider,'Добова квота токенів не підтверджена')
            group = unknown.setdefault(provider,dict(provider=provider,reason=reason,tokens=0,attempts=0,routes=[]))
            group['tokens']+=row['tokens'];group['attempts']+=row['attempts'];group['routes'].append(describe(row))
            continue
        if state not in eligible:
            inactive.append(describe(row))
            continue
        pool = pools.setdefault(identifier,dict(provider=provider,label=label,limit=limit,used=used,
                                                remaining=max(0,limit-used),basis=basis,ready=False,routes=[]))
        pool['ready'] |= state=='configured'
        pool['routes'].append(name)

    return dict(pools=list(pools.values()),unknown=list(unknown.values()),inactive=inactive)



def provider_name(name):
    if name == 'Local Qwen':
        return 'Local Qwen'
    return name.split(' ', 1)[0]


def model_stats(routes, usage, performance, last, config, cooldown, allowed, now,
                local_slots=None, verified=lambda name: True):
    rows = []
    for index, route in enumerate([*routes, ('Local Qwen',)]):
        name = route[0]
        local = name == 'Local Qwen'
        key, url, model = (True, 'local', 'qwen3.5:2b') if local else config(route)
        remaining = max(0, math.ceil(cooldown('text:'+name)-now))
        state = ('disabled' if not (key and url and model) or (not local and not url.startswith('https://'))
                 else 'test' if not allowed(name) else 'unverified' if not verified(name)
                 else 'paused' if remaining else 'local' if local else 'configured')
        tokens, attempts = usage.get(name, (0, 0))
        ok, errors, ms = performance.get(name, (0, 0, 0))
        measured = ok + errors
        quota = GROQ_FREE_DAILY.get(model) if name.startswith('Groq ') else None
        quota_note = (f'{quota:,} ток./добу на організацію (оцінка); спільний облік ключів у добовій таблиці'.replace(',', ' ')
                      if quota else quota_description(name) or
                      ('Погодинна квота; окремий звіт' if name == 'Vireonix' else
                       'Локальний резерв' if local else 'Невідомий'))
        shared = None
        if name.startswith('SandBase '):
            shared = f"Спроб усіх SandBase за UTC: {sum(a for n, (_, a) in usage.items() if n.startswith('SandBase '))}"
        if name.startswith('Vaaya '):
            shared = f"Токенів усіх Vaaya за UTC: {sum(t for n, (t, _) in usage.items() if n.startswith('Vaaya '))}; квота скидається за IST"
        if name.startswith('SilvR '):
            shared = 'Точний залишок у доларах доступний у кабінеті провайдера'
        rows.append(dict(name=name, provider=provider_name(name), priority=None if local else index+1, model=model, state=state, cooldown=remaining,
                         tokens=tokens, attempts=attempts, ok=ok if measured else None,
                         errors=errors if measured else None, rate=round(100*ok/measured, 1) if measured else None,
                         latency=round(ms/ok) if ok else None, quota=quota_note,
                         shared=shared, last=last.get(name),
                         slots=local_slots if local else None))
    return rows


STATES = {'configured': '🟢 Налаштовано', 'paused': '🟠 Пауза',
          'disabled': '⚪ Вимкнено', 'test': '🧪 Лише тест', 'unverified':'🔴 Потрібна перевірка', 'local': '🖥 Локальний резерв'}


def model_pairs(row):
    def fmt(value, suffix=''):
        return '—' if value is None else str(value)+suffix
    pairs = [('ID моделі', row['model']), ('Стан', STATES[row['state']]),
             ('Спроби API', str(row['attempts'])), ('Токени', str(row['tokens'])),
             ('Успішні API-відповіді', fmt(row['ok'])), ('Помилки API', fmt(row['errors'])),
             ('Успішність виміряних API', fmt(row['rate'], '%')),
             ('Середній час успішних API', fmt(row['latency'], ' мс')),
             ('Останній результат', row['last'] or '—'), ('Ліміт', row['quota'])]
    if row.get('quality_priority') is not None:
        pairs[2:2]=[('Пріоритет звичайних запитів',str(row['priority'])),('Пріоритет складних запитів',str(row['quality_priority']))]
    if row.get('kind')=='external':
        pairs=[('Сервіс' if k=='ID моделі' else k,v) for k,v in pairs if k!='Токени']
        pairs.extend([('Запитів за місяць',str(row['monthly_attempts'])),('Усього після оновлення',str(row['total_attempts']))])
    if row['state']=='unverified':
        pairs.append(('Активація','Автоперевірка або /ai_diagnose — після успішного тесту'))
    if row['cooldown']:
        pairs.append(('Пауза ще', fmt(row['cooldown'], ' с')))
    if row['shared']:
        pairs.append(('Спільна квота', row['shared']))
    if row['slots']:
        pairs.append(('Слоти', row['slots']))
    return pairs


def page_selection(action, count):
    total = max(1, math.ceil(count/PAGE_SIZE))
    parts = action.split(':')
    page = min(total-1, int(parts[2])) if len(parts) > 2 and parts[2].isdecimal() else 0
    selected = int(parts[3]) if len(parts) == 4 and parts[3].isdecimal() else None
    if selected is not None and not page*PAGE_SIZE <= selected < min(count, (page+1)*PAGE_SIZE):
        selected = None
    return page, total, selected
