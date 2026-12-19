"""Server-authoritative original Nebulla table games; no balance wagering."""
import copy, itertools, random
from collections import Counter
import chess

R=random.SystemRandom()
POKER_START_CHIPS=100
GAMES={'poker':'Покер','blackjack':'Блекджек','durak':'Дурень','domino':'Доміно','backgammon':'Нарди','chess':'Шахи','battleship':'Морський бій'}
SUITS='SHDC'
RANKS='23456789TJQKA'

def deck(minrank=0):
    d=[r+s for r in RANKS[minrank:] for s in SUITS]; R.shuffle(d); return d

def rank(c): return RANKS.index(c[0])+2

def done(s,w,why): s.update(winner=w,reason=why,turn=-1)

def action(id,label,**kw): return dict(id=id,label=label,**kw)

def bj_total(cards):
    n=sum(min(rank(c),10) if rank(c)!=14 else 11 for c in cards); a=sum(c[0]=='A' for c in cards)
    while n>21 and a: n-=10; a-=1
    return n

def poker_hand(cards):
    def five(cs):
        vs=sorted([rank(c) for c in cs],reverse=True); count=Counter(vs); groups=sorted(((v,k) for k,v in count.items()),reverse=True); flush=len({c[1] for c in cs})==1
        uniq=sorted(count,reverse=True); straight=uniq[0] if len(uniq)==5 and uniq[0]-uniq[-1]==4 else 5 if uniq==[14,5,4,3,2] else 0
        if flush and straight:return (8,straight)
        if groups[0][0]==4:return (7,groups[0][1],groups[1][1])
        if groups[0][0]==3 and groups[1][0]==2:return (6,groups[0][1],groups[1][1])
        if flush:return (5,*vs)
        if straight:return (4,straight)
        if groups[0][0]==3:return (3,groups[0][1],*sorted((k for k in count if count[k]==1),reverse=True))
        if groups[0][0]==2 and groups[1][0]==2:return (2,max(groups[0][1],groups[1][1]),min(groups[0][1],groups[1][1]),groups[2][1])
        if groups[0][0]==2:return (1,groups[0][1],*sorted((k for k in count if count[k]==1),reverse=True))
        return (0,*vs)
    return max(five(c) for c in itertools.combinations(cards,5))

def ship_fleet():
    for _ in range(100):
        fleet=[]; blocked=set()
        for size in [4,3,3,2,2,2,1,1,1,1]:
            options=[]
            for i in range(100):
                x,y=i%10,i//10
                for dx,dy in [(1,0),(0,1)]:
                    cells=[(x+j*dx,y+j*dy) for j in range(size)]
                    if all(0<=a<10 and 0<=b<10 and b*10+a not in blocked for a,b in cells): options.append(cells)
            if not options:break
            cells=R.choice(options);fleet.append([b*10+a for a,b in cells])
            for x,y in cells:
                blocked.update(b*10+a for a in range(max(0,x-1),min(10,x+2)) for b in range(max(0,y-1),min(10,y+2)))
        if len(fleet)==10:return fleet
    raise RuntimeError('fleet placement failed')

def roll():
    a,b=R.randint(1,6),R.randint(1,6); return [a]*4 if a==b else [a,b]

def new(game,variant='classic'):
    s={'game':game,'turn':0,'winner':None,'reason':'','variant':variant,'moves':0}
    if game=='blackjack':
        d=deck();s.update(deck=d,hands=[[d.pop(),d.pop()],[d.pop(),d.pop()]])
        if bj_total(s['hands'][0])==21 or bj_total(s['hands'][1])==21:
            a,b=map(bj_total,s['hands']);done(s,0 if a==21 and b!=21 else 1 if b==21 and a!=21 else 2,'Блекджек')
    elif game=='poker':
        d=deck();s.update(deck=d,hands=[[d.pop(),d.pop()],[d.pop(),d.pop()]],board=[],street=0,bets=[1,2],paid=[1,2],acted=0,raises=0,pot=3)
    elif game=='durak':
        d=deck(4);h=[[d.pop() for _ in range(6)] for i in range(2)]; t=d[0];s.update(deck=d,hands=h,trump=t,attacker=0,table=[],phase='attack',limit=min(6,len(h[1])),taken=False)
        trumpcards=[min([rank(c) for c in hand if c[1]==t[1]] or [99]) for hand in h];s['turn']=s['attacker']=0 if trumpcards[0]<=trumpcards[1] else 1
    elif game=='domino':
        d=[[a,b] for a in range(7) for b in range(a,7)];R.shuffle(d);s.update(deck=d[14:],hands=[d[:7],d[7:14]],chain=[],passes=0)
    elif game=='backgammon':
        points=[0]*24
        for i,n in [(23,2),(12,5),(7,3),(5,5)]:points[i]=n
        for i,n in [(0,2),(11,5),(16,3),(18,5)]:points[i]=-n
        if variant=='long':
            points=[0]*24;points[23]=15;points[11]=-15
        s.update(points=points,bar=[0,0],off=[0,0],dice=roll(),head_used=0,bg_turns=[0,0]);s['bg_open_double']=len(s['dice'])==4 and s['dice'][0] in (3,4,6)
    elif game=='chess':s.update(history=[],fen=chess.STARTING_FEN)
    elif game=='battleship':s.update(fleets=[ship_fleet(),ship_fleet()],shots=[[],[]])
    else: raise ValueError('game')
    return s

def beats(c,a,t): return c[1]==a[1] and rank(c)>rank(a) or c[1]==t and a[1]!=t

def chessboard(s):
    b=chess.Board()
    for m in s['history']:b.push_uci(m)
    return b

def bg_raw(points,bar,off,p,d):
    sign=1 if p==0 else -1; out=[]
    if bar[p]:
        dest=24-d if p==0 else d-1
        return [(-1,dest,d)] if points[dest]*sign>=-1 else []
    home=all(v*sign<=0 or (i<6 if p==0 else i>=18) for i,v in enumerate(points));
    for i,v in enumerate(points):
        if v*sign<=0:continue
        dest=i-sign*d
        if 0<=dest<24:
            if points[dest]*sign>=-1:out.append((i,dest,d))
        elif home:
            exact=dest==-1 if p==0 else dest==24
            far=not any(points[j]*sign>0 for j in (range(i+1,6) if p==0 else range(18,i)))
            if exact or far:out.append((i,24,d))
    return out

def bg_apply(points,bar,off,p,m):
    points=points[:];bar=bar[:];off=off[:];i,j,d=m;sign=1 if p==0 else -1
    if i==-1:bar[p]-=1
    else:points[i]-=sign
    if j==24:off[p]+=1
    else:
        if points[j]==-sign:points[j]=0;bar[1-p]+=1
        points[j]+=sign
    return points,bar,off

def long_raw(points,off,p,d,head_used,head_limit):
    sign=1 if p==0 else -1;rel=lambda i:(i-12*p)%24;absolute=lambda r:(r+12*p)%24
    home=all(v*sign<=0 or rel(i)<6 for i,v in enumerate(points));out=[]
    for i,v in enumerate(points):
        if v*sign<=0:continue
        r=rel(i)
        if r==23 and head_used>=head_limit:continue
        j=r-d
        if j<0:
            if home and (j==-1 or not any(points[absolute(k)]*sign>0 for k in range(r+1,6))):out.append((i,24,d))
            continue
        dest=absolute(j)
        if points[dest]*sign<0:continue
        # No six-point blockade unless an opposing checker has passed it.
        nextpoints=points[:];nextpoints[i]-=sign;nextpoints[dest]+=sign
        opponent_path=[nextpoints[(k+12*(1-p))%24]*sign for k in range(24)]
        if any(all(v>0 for v in opponent_path[k:k+6]) and not off[1-p] and not any(v<0 for v in opponent_path[:k]) for k in range(19)):continue
        out.append((i,dest,d))
    return out

def bg_legal(s):
    p=s['turn']; dice=s['dice']; points=s['points'];bar=s['bar'];off=s['off'];long=s['variant']=='long';used=s.get('head_used',0)
    head=(23+12*p)%24;limit=2 if s.get('bg_open_double',False) else 1
    def raw(points,bar,off,d,used):return long_raw(points,off,p,d,used,limit) if long else bg_raw(points,bar,off,p,d)
    def search(points,bar,off,dice,used):
        best=0
        for d in set(dice):
            for m in raw(points,bar,off,d,used):
                left=dice[:];left.remove(d);a,b,c=bg_apply(points,bar,off,p,m);best=max(best,1+search(a,b,c,left,used+int(m[0]==head)))
        return best
    possibilities=[]
    for d in set(dice):
        for m in raw(points,bar,off,d,used):
            left=dice[:];left.remove(d);a,b,c=bg_apply(points,bar,off,p,m);possibilities.append((1+search(a,b,c,left,used+int(m[0]==head)),m))
    if not possibilities:return []
    best=max(n for n,m in possibilities); moves=[m for n,m in possibilities if n==best]
    if best==1 and len(set(dice))==2:moves=[m for m in moves if m[2]==max(x[2] for x in moves)]
    return moves

def legal(s):
    if s['winner'] is not None:return []
    g=s['game'];p=s['turn'];o=1-p
    if g=='blackjack':return [action('hit','Взяти карту'),action('stand','Зупинитися')]
    if g=='poker':
        due=max(s['bets'])-s['bets'][p];a=[action('call' if due else 'check',f'Зрівняти +{due}' if due else 'Чек'),action('fold','Пас')]
        if s['raises']<2:a.append(action('raise','Підняти +'+str(4 if s['street']<2 else 8)))
        return a
    if g=='durak':
        h=s['hands'][p];t=s['table'];a=[]
        if s['phase']=='attack':
            ranks={c[0] for pair in t for c in pair if c};
            if len(t)<s['limit']:a=[action('card:'+c,c,card=c) for c in h if not t or c[0] in ranks]
            if t:a.append(action('end','Бито' if not s['taken'] else 'Забрати'))
        else:
            attack=next(pair[0] for pair in t if pair[1] is None);a=[action('card:'+c,c,card=c) for c in h if beats(c,attack,s['trump'][1])]
            if s['variant']=='transfer' and all(not pair[1] for pair in t) and len(t)<min(6,len(s['hands'][o])):
                a += [action('transfer:'+c,'Перевести '+c,card=c,transfer=True) for c in h if c[0]==attack[0]]
            a.append(action('take','Забрати карти'))
        return a
    if g=='domino':
        a=[];chain=s['chain']
        for i,(x,y) in enumerate(s['hands'][p]):
            if not chain:a.append(action(f'tile:{i}:R','Покласти',tile=i,side='R'))
            else:
                if chain[0][0] in (x,y):a.append(action(f'tile:{i}:L','Ліворуч',tile=i,side='L'))
                if chain[-1][1] in (x,y):a.append(action(f'tile:{i}:R','Праворуч',tile=i,side='R'))
        return a or [action('draw' if s['deck'] else 'pass','Взяти кісточку' if s['deck'] else 'Пропустити')]
    if g=='backgammon':return [action(f'bg:{i}:{j}:{d}',f'{"Бар" if i==-1 else i+1} → {"Дім" if j==24 else j+1} · {d}',src=i,dst=j,die=d) for i,j,d in bg_legal(s)] or [action('pass','Передати хід')]
    if g=='chess':
        b=chessboard(s);return [action(m.uci(),b.san(m),src=m.from_square,dst=m.to_square,promotion=m.promotion) for m in b.legal_moves]
    if g=='battleship':return [action('fire:'+str(i),'Вогонь',cell=i) for i in range(100) if i not in s['shots'][p]]
    return []

def finish_durak(s):
    a=s['attacker'];d=1-a
    if s['taken']:s['hands'][d].extend(c for pair in s['table'] for c in pair if c)
    for p in (a,d):
        while len(s['hands'][p])<6 and s['deck']:s['hands'][p].append(s['deck'].pop())
    if not s['deck']:
        empty=[p for p in (0,1) if not s['hands'][p]]
        if empty:done(s,empty[0] if len(empty)==1 else 2,'Карти закінчилися');return
    if not s['taken']:a=d
    s.update(attacker=a,turn=a,table=[],phase='attack',limit=min(6,len(s['hands'][1-a])),taken=False)

def _act(s,aid):
    valid={a['id']:a for a in legal(s)}
    if aid not in valid:raise ValueError('Хід недоступний')
    a=valid[aid];g=s['game'];p=s['turn'];o=1-p;s['moves']+=1
    if g=='blackjack':
        if aid=='hit':
            s['hands'][0].append(s['deck'].pop());n=bj_total(s['hands'][0]);
            if n>21:done(s,1,'Перебір');return
            if n<21:return
        while bj_total(s['hands'][1])<17:s['hands'][1].append(s['deck'].pop())
        x,y=map(bj_total,s['hands']);done(s,0 if y>21 or x>y else 1 if x<y else 2,'Підрахунок очок');return
    if g=='poker':
        # Public action events never include hole cards or the shuffled deck.
        event={'seq':s['moves'],'actor':p,'kind':aid,'board_before':len(s['board'])}
        trail=s.setdefault('poker_events',[]);trail.append(event);del trail[:-24]
        if aid=='fold':done(s,o,'Пас');return
        due=max(s['bets'])-s['bets'][p]; inc=due+(4 if s['street']<2 else 8) if aid=='raise' else due if aid=='call' else 0
        event['chips']=inc;s['bets'][p]+=inc;s['paid'][p]+=inc;s['pot']+=inc
        if aid=='raise':s['raises']+=1;s['acted']=1
        else:s['acted']+=1
        if s['acted']>=2 and s['bets'][0]==s['bets'][1]:
            if s['street']==3:
                x,y=[poker_hand(h+s['board']) for h in s['hands']];done(s,0 if x>y else 1 if x<y else 2,'Розкриття карт');return
            s['street']+=1;s['deck'].pop();s['board'].extend(s['deck'].pop() for _ in range(3 if s['street']==1 else 1));event['board_after']=len(s['board']);s.update(bets=[0,0],acted=0,raises=0,turn=1)
        else:s['turn']=o
        return
    if g=='durak':
        if aid=='end':finish_durak(s);return
        if aid=='take':s.update(taken=True,phase='attack',turn=s['attacker']);return
        c=a['card'];s['hands'][p].remove(c)
        if a.get('transfer'):
            s['table'].append([c,None]);s.update(attacker=p,turn=o,limit=min(6,len(s['hands'][o])));return
        if s['phase']=='attack':
            s['table'].append([c,None]);
            if not s['taken']:s.update(phase='defend',turn=o)
        else:
            # In transfer mode multiple attacks can remain unanswered.
            for pair in s['table']:
                if pair[1] is None:pair[1]=c;break
            if all(pair[1] for pair in s['table']):s.update(phase='attack',turn=s['attacker'])
        if s['phase']=='attack' and len(s['table'])>=s['limit']:finish_durak(s)
        return
    if g=='domino':
        if aid=='draw':s['hands'][p].append(s['deck'].pop());return
        if aid=='pass':
            s['passes']+=1
            if s['passes']>=2:
                x,y=[sum(sum(t) for t in h) for h in s['hands']];done(s,0 if x<y else 1 if y<x else 2,'Риба');return
        else:
            x,y=s['hands'][p].pop(a['tile']);chain=s['chain'];s['passes']=0
            if not chain:chain.append([x,y])
            elif a['side']=='L':chain.insert(0,[y,x] if x==chain[0][0] else [x,y])
            else:chain.append([x,y] if x==chain[-1][1] else [y,x])
            if not s['hands'][p]:done(s,p,'Усі кісточки викладено');return
        s['turn']=o;return
    if g=='backgammon':
        if aid!='pass':
            m=(a['src'],a['dst'],a['die']);s['points'],s['bar'],s['off']=bg_apply(s['points'],s['bar'],s['off'],p,m);s['dice'].remove(a['die']);s['head_used']+=int(m[0]==(23+12*p)%24)
            if s['off'][p]==15:done(s,p,'Усі шашки виведено');return
            if s['dice'] and bg_legal(s):return
        s['bg_turns'][p]+=1;s['turn']=o;s['dice']=roll();s['head_used']=0;s['bg_open_double']=s['bg_turns'][o]==0 and len(s['dice'])==4 and s['dice'][0] in (3,4,6);return
    if g=='chess':
        b=chessboard(s);b.push_uci(aid);s['history'].append(aid);s['fen']=b.fen();out=b.outcome(claim_draw=True)
        if out:done(s,2 if out.winner is None else 0 if out.winner else 1,'Мат' if b.is_checkmate() else 'Нічия');return
        s['turn']=o;return
    if g=='battleship':
        i=a['cell'];s['shots'][p].append(i);cells=set(itertools.chain.from_iterable(s['fleets'][o]));hits=set(s['shots'][p]);
        if cells<=hits:done(s,p,'Флот знищено');return
        if i not in cells:s['turn']=o

def act(s, aid):
    """Record each public visual step, with a separate view for each player."""
    actor = s['turn']
    # Action identifiers are used only for visible board movement. Never
    # include opponent draw cards, undealt cards or hidden fleet locations.
    src = dst = None
    if s['game'] == 'chess':
        try:
            m = chess.Move.from_uci(aid)
            src, dst = m.from_square, m.to_square
        except ValueError:
            pass
    elif s['game'] == 'backgammon' and aid.startswith('bg:'):
        try:
            _, a, b, _ = aid.split(':')
            src, dst = int(a), int(b)
        except ValueError:
            pass
    _act(s, aid)
    event = {'seq': s['moves'], 'actor': actor}
    if src is not None:
        event.update(src=src, dst=dst)
    event['views'] = [copy.deepcopy(_view(s, p, include_legal=False)) for p in (0, 1)]
    trail = s.setdefault('visual_events', [])
    trail.append(event)
    del trail[:-24]


def bot(s):
    a=legal(s);g=s['game'];p=s['turn']
    if not a:return
    if g=='chess':
        b=chessboard(s); values={1:1,2:3,3:3,4:5,5:9,6:0};scores=[]
        for x in a:
            m=chess.Move.from_uci(x['id']);v=b.piece_type_at(m.to_square);sc=values.get(v,0)*5+(4 if m.promotion else 0)+R.random()*2;b.push(m)
            if b.is_checkmate():sc+=1000
            else:
                if b.is_check():sc+=1
                if b.is_attacked_by(b.turn,m.to_square):sc-=values.get(b.piece_type_at(m.to_square),0)*4
            b.pop();scores.append((sc,x))
        chosen=max(scores,key=lambda x:x[0])[1]
    elif g=='durak':
        cards=[x for x in a if x.get('card') and not x.get('transfer')];chosen=min(cards,key=lambda x:(x['card'][1]==s['trump'][1],rank(x['card']))) if cards else a[-1]
        if s['phase']=='attack' and s['table'] and R.random()<.30:chosen=next(x for x in a if x['id']=='end')
    elif g=='poker':
        choices=[x for x in a if x['id']!='fold'];h=s['hands'][p];strong=rank(h[0])==rank(h[1]) or max(map(rank,h))>=13 or len(s['board'])>=3 and poker_hand(h+s['board'])[0]>=2
        chosen=next((x for x in choices if x['id']=='raise'),choices[0]) if strong and R.random()<.45 else choices[0]
        if not strong and any(x['id']=='call' for x in choices) and R.random()<.12:chosen=next(x for x in a if x['id']=='fold')
    elif g=='battleship':
        # Only the bot's observed hit/miss history influences its targeting.
        shots=set(s['shots'][p]); fleet=s['fleets'][1-p];livehits=[i for ship in fleet if not set(ship)<=shots for i in ship if i in shots];targets=set()
        for i in livehits:
            x,y=i%10,i//10
            for u,v in [(x-1,y),(x+1,y),(x,y-1),(x,y+1)]:
                if 0<=u<10 and 0<=v<10 and v*10+u not in shots:targets.add(v*10+u)
        chosen=R.choice([x for x in a if x['cell'] in targets] or a)
    elif g=='domino':chosen=max(a,key=lambda x:sum(s['hands'][p][x['tile']]) if 'tile' in x else 0)
    elif g=='backgammon':
        def heuristic(x):
            if 'src' not in x:return 0
            i,j,d=x['src'],x['dst'],x['die'];sign=1 if p==0 else -1
            before=s['points'];after,bar,off=bg_apply(before,s['bar'],s['off'],p,(i,j,d))
            blots=sum(v==sign for v in after);made=sum(v*sign>=2 for v in after)
            progress=24 if i==-1 else (i-12*p)%24 if s['variant']=='long' else i if p==0 else 23-i
            return 15*(j==24)+10*(i==-1)+made*2-blots*1.6+progress*.18+d*.4+R.random()
        chosen=max(a,key=heuristic)
    else:chosen=R.choice(a)
    act(s,chosen['id'])

def poker_chips(s):
    """The per-hand play chips are separate from Social's N-Coins."""
    paid = s['paid']
    pot = s['pot']
    payouts = [0, 0]
    winner = s['winner']
    if winner in (0, 1):
        payouts[winner] = pot
    elif winner == 2:
        payouts = [(pot + 1) // 2, pot // 2]
    return dict(initial_chips=POKER_START_CHIPS,
                stacks=[POKER_START_CHIPS - paid[i] + payouts[i] for i in (0, 1)],
                bank=pot - sum(payouts), payout=payouts)


def _view(s,p,include_legal=True):
    g=s['game'];o=1-p;v={k:s[k] for k in ('game','turn','winner','reason','moves','variant')};v['legal']=legal(s) if include_legal and s['turn']==p else [];v['you']=p
    if g in ('poker','blackjack','durak','domino'):
        v.update(hand=s['hands'][p],opponent_count=len(s['hands'][o]),deck_count=len(s['deck']))
        if g=='blackjack':v['opponent']=s['hands'][o] if s['winner'] is not None else s['hands'][o][:1];v['total']=bj_total(v['hand']);v['opponent_total']=bj_total(v['opponent'])
        if g=='poker':v.update(board=s['board'],pot=s['pot'],paid=s['paid'],street=s['street'],opponent=s['hands'][o] if s['winner'] is not None and s['reason']!='Пас' else [],events=s.get('poker_events',[]) if include_legal else [],**poker_chips(s))
        if g=='durak':v.update(table=s['table'],trump=s['trump'],attacker=s['attacker'],phase=s['phase'],taken=s['taken'])
        if g=='domino':v['chain']=s['chain']
    elif g=='chess':
        b=chessboard(s);v.update(board=[b.piece_at(i).symbol() if b.piece_at(i) else '' for i in range(64)],check=b.is_check(),last=s['history'][-1] if s['history'] else '')
    elif g=='backgammon':v.update(points=s['points'],bar=s['bar'],off=s['off'],dice=s['dice'])
    elif g=='battleship':
        own=set(itertools.chain.from_iterable(s['fleets'][p]));enemy=set(itertools.chain.from_iterable(s['fleets'][o]));myshots=set(s['shots'][p]);theirshots=set(s['shots'][o]);sunk={i for ship in s['fleets'][o] if set(ship)<=myshots for i in ship};v.update(own=['hit' if i in own and i in theirshots else 'ship' if i in own else 'miss' if i in theirshots else '' for i in range(100)],enemy=['sunk' if i in sunk else 'hit' if i in myshots and i in enemy else 'miss' if i in myshots else '' for i in range(100)],sunk=len([ship for ship in s['fleets'][o] if set(ship)<=myshots]))
    return v

def public(s, p):
    v = copy.deepcopy(_view(s, p))
    v['visual_events'] = [
        {**{k: e[k] for k in ('seq', 'actor', 'src', 'dst') if k in e},
         'state': e['views'][p]}
        for e in s.get('visual_events', [])
    ]
    return v
