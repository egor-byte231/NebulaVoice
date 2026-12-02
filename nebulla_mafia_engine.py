"""Owner sandbox for classic Mafia. Virtual players only."""
from collections import Counter
from random import SystemRandom
rng=SystemRandom()
class Game:
    def __init__(self):
        roles=['Дон','Мафія','Лікар','Слідчий','Мирний житель','Мирний житель','Мирний житель','Мирний житель']
        rng.shuffle(roles)
        self.roles=dict(enumerate(roles,1))
        self.alive=set(self.roles)
        self.phase='night'
        self.round=1
        self.self_healed=False
        self.winner=None
    def dark(self,i):
        return self.roles[i] in ('Дон','Мафія')
    def check(self):
        dark=sum(self.dark(i) for i in self.alive)
        light=len(self.alive)-dark
        if not dark: self.winner='Мирні'
        elif dark>=light: self.winner='Мафія'
        if self.winner: self.phase='end'
    def advance(self,target):
        if self.phase=='end' or target not in self.alive or target==1 or 1 not in self.alive:
            raise ValueError('Недоступний хід')
        result=[]
        if self.phase=='night':
            actions={}
            for i in sorted(self.alive):
                role=self.roles[i]
                if role not in ('Дон','Мафія','Лікар','Слідчий'): continue
                choices=[j for j in sorted(self.alive) if j!=i and (not self.dark(j) if self.dark(i) else True)]
                if role=='Лікар' and not self.self_healed: choices.append(i)
                if choices: actions[i]=target if i==1 and target in choices else rng.choice(choices)
            votes=Counter(j for i,j in actions.items() if self.dark(i))
            doctor=next((i for i in actions if self.roles[i]=='Лікар'),None)
            saved=actions.get(doctor)
            if doctor is not None and saved==doctor: self.self_healed=True
            if self.roles[1]=='Слідчий' and 1 in actions: result.append('Перевірка: '+str(actions[1])+' — '+self.roles[actions[1]])
            if votes:
                top=max(votes.values())
                tied=[j for j,v in votes.items() if v==top]
                don=next((i for i in actions if self.roles[i]=='Дон'),None)
                victim=actions[don] if don is not None and actions[don] in tied else rng.choice(tied)
                if victim!=saved:
                    self.alive.remove(victim)
                    result.append(f'Вночі вибув гравець {victim}: {self.roles[victim]}')
                else: result.append('Лікар врятував жертву.')
            self.phase='day'
        else:
            votes=Counter([target]+[rng.choice([j for j in sorted(self.alive) if j!=i]) for i in sorted(self.alive) if i!=1])
            top=max(votes.values())
            tied=[j for j,v in votes.items() if v==top]
            if len(tied)==1 and top>len(self.alive)/2:
                victim=tied[0];self.alive.remove(victim)
                result.append(f'Місто вигнало {victim}: {self.roles[victim]}')
            else: result.append('Більшості немає. Ніхто не вибув.')
            self.phase='night';self.round+=1
        if not any(self.roles[i]=='Дон' for i in self.alive):
            successor=next((i for i in sorted(self.alive) if self.roles[i]=='Мафія'),None)
            if successor is not None: self.roles[successor]='Дон'
        self.check()
        return '\n'.join(result)
