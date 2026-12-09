"""Owner sandbox for classic Mafia. Virtual players only."""
from collections import Counter
from random import SystemRandom
rng=SystemRandom()
LIGHT_DISGUISES=('Мирний житель','Слідчий','Детектив','Лікар','Фельдшер','Дипломат','Ангел','Спокусниця','Мандрівник','Диверсант','Фартовий','Репортерка')
class Game:
    def __init__(self, count=8, selected_role=None, ratio=3):
        if not 4 <= count <= 35:
            raise ValueError('Кількість гравців: 4–35')
        if ratio != 3: raise ValueError('Недоступний баланс')
        dark=max(1,count//(ratio+1))
        roles=['Дон']+['Мафія']*(dark-1)+['Лікар']
        thresholds=[('Фартовий',5),('Слідчий',6),('Спокусниця',8),('Самовбивця',9),('Мандрівник',10),('Диверсант',12),('Репортерка',13),('Фантом',14),('Детектив',15),('Фельдшер',18),('Ангел',20),('Смерть',20),('Отруювач',22),('Найманець',24),('Ляльковод',25),('Дипломат',21)]
        for pair,minimum in [(('Маніяк','Чаклун'),16),(('Адвокат','Провокатор'),17)]:
            if count>=minimum:
                role=selected_role if selected_role in pair else rng.choice(pair)
                if minimum==17:
                    roles.append(role)
                else: thresholds.append((role,minimum))
        if count>=18:
            roles.append('Чорна вдова')
        for role,minimum in sorted(thresholds,key=lambda x:x[1]):
            if count>=minimum and len(roles)<count-1:
                roles.append(role)
        roles=[r if r in ('Дон','Мафія','Лікар','Слідчий','Фартовий','Спокусниця','Провокатор','Адвокат','Чорна вдова','Самовбивця','Мандрівник','Репортерка','Детектив','Фельдшер','Маніяк','Диверсант','Чаклун','Отруювач','Ангел','Найманець','Фантом','Смерть','Ляльковод','Дипломат') else 'Мирний житель' for r in roles]
        roles+=['Мирний житель']*(count-len(roles))
        if selected_role=='Мафія' and 'Мафія' not in roles:
            raise ValueError('Роль недоступна за балансом 1:3')
        if selected_role is not None:
            if selected_role not in roles: raise ValueError('Роль недоступна')
            roles.remove(selected_role)
            rng.shuffle(roles)
            roles.insert(0,selected_role)
        else:
            rng.shuffle(roles)
        self.roles=dict(enumerate(roles,1))
        self.alive=set(self.roles)
        self.phase='night'
        self.round=1
        self.self_healed=False
        self.last_heal={}
        self.last_target={}
        self.extra_votes=Counter()
        self.private_results=[]
        self.personal_winners=set()
        self.charged=set()
        self.sorcerer_active=set()
        self.widow_declined=set()
        self.sorcerer_reflect=set()
        self.sorcerer_reflected=set()
        self.sorcerer_killed=set()
        self.poisoned={}
        self.angel_used=set()
        self.diplomat_used=set()
        self.night_dead=set()
        self.death_tokens=Counter()
        self.death_powers={i:set() for i in self.alive if self.roles[i]=='Смерть'}
        self.puppet_goals={i:set(rng.sample(sorted(self.alive-{i}),2)) for i in self.alive if self.roles[i]=='Ляльковод'}
        self.exiled=set()
        self.redirects=[]
        self.phantom_healers=set()
        self.phantom_goals={i:next((j for j in self.alive if self.roles[j]=='Спокусниця'),None) for i in self.alive if self.roles[i]=='Фантом'}
        self.protected_until={}
        self.contract_replaced=set()
        self.contracts={i:rng.choice(sorted(self.alive-{i})) for i in self.alive if self.roles[i]=='Найманець'}
        self.last_visits={}
        self.investigations={}
        self.winner=None
        self.last_population_change_round=1
        names=['Ти','Андрій','Олена','Дмитро','Софія','Іван','Марія','Артем','Максим','Анна','Олексій','Катерина','Роман','Юлія','Віктор','Ірина','Богдан','Наталія','Павло','Оксана','Денис','Валерія','Сергій','Дарина','Микола','Вікторія','Тарас','Христина','Олег','Аліна','Владислав','Поліна','Євген','Лілія','Руслан']
        self.names=dict(enumerate(names[:count],1))
        self.suspicion=Counter()
        self.knowledge={}
        self.accused=None
        self.history=[]
    def targets(self):
        if 1 not in self.alive and self.phase not in ('sabotage','inherit'): return []
        if self.phase=='night':
            return self.night_targets(1)
        if self.phase=='inherit': return [0,1]
        if self.phase=='sabotage': return sorted(self.alive)
        if self.phase=='vote': return sorted(self.alive-{1})
        if self.phase=='trial':
            options=[0,1] if self.accused!=1 else []
            if self.roles[1]=='Дипломат' and 1 not in self.diplomat_used: options += [2,3]
            return options
        return []
    def use_luck(self):
        self.lucky_used=True
        return rng.random()<0.5
    def dark(self,i):
        return self.roles[i] in ('Дон','Мафія','Адвокат','Провокатор','Чорна вдова')
    def faction(self,i):
        if self.dark(i): return 'dark'
        if self.roles[i] in ('Самовбивця','Фантом','Маніяк','Чаклун','Смерть','Отруювач','Найманець','Ляльковод'): return 'neutral'
        return 'light'
    def check(self):
        dark=sum(self.dark(i) for i in self.alive)
        light=sum(self.faction(i)=='light' for i in self.alive)
        killers={i for i in self.alive if self.roles[i]=='Маніяк'}
        if killers and len(self.alive)<=2 and not dark:
            self.winner='Маніяк'
            self.personal_winners.update(killers)
        elif not dark and not killers: self.winner='Мирні'
        elif dark>=len(self.alive)-dark and not killers: self.winner='Мафія'
        if not self.winner and self.round-self.last_population_change_round>=10:
            self.winner='Нічия'
        if self.winner:
            self.personal_winners.update(i for i in self.alive if self.roles[i]=='Отруювач')
            self.personal_winners.update(i for i in self.alive if self.roles[i]=='Чаклун' and i in getattr(self,'sorcerer_reflected',set()) and i in getattr(self,'sorcerer_killed',set()))
            self.phase='end'
    def night_targets(self,i):
        role=self.roles[i]
        if role not in ('Дон','Мафія','Лікар','Слідчий','Адвокат','Провокатор','Чорна вдова','Спокусниця','Мандрівник','Репортерка','Детектив','Маніяк','Отруювач','Ангел','Найманець','Фантом','Смерть','Ляльковод','Чаклун'): return []
        choices=set(self.alive)-{i}
        if role=='Чаклун':
            if i not in self.sorcerer_active: return [9100,9101]
            choices={j for j in choices if self.roles[j]!='Мафія'}
        if role=='Ангел' and i in self.angel_used: return []
        if role=='Ангел': choices.update(self.night_dead-self.alive-set(getattr(self,'withdrawn',())))
        if role=='Смерть':
            choices=set(self.roles)-self.alive-set(getattr(self,'withdrawn',())) if self.death_tokens[i]>=2 else set()
            if self.death_tokens[i]>=3: choices.update(self.alive-{i})
        if role=='Найманець':
            return sorted(choices & {self.contracts.get(i)})+([9000] if i not in self.contract_replaced and choices-{self.contracts.get(i)} else [])
        if role in ('Дон','Мафія'): choices={j for j in choices if not self.dark(j)}
        if role=='Адвокат': choices={j for j in self.alive if self.dark(j)}
        if (role=='Лікар' or i in self.phantom_healers) and self.round-self.last_heal.get(i,-99)>=3: choices.add(i)
        if role in ('Лікар','Адвокат','Спокусниця'): choices.discard(self.last_target.get(i))
        if role=='Чаклун': return [9100,9101]+sorted(choices)
        if role=='Ляльковод': return [5000+a*36+b for a in sorted(choices) for b in sorted(self.alive-{a})]
        if role=='Адвокат': return [3000+j*16+k for j in sorted(choices) for k in range(len(LIGHT_DISGUISES))]
        if role=='Репортерка': return [1000+a*36+b for a in sorted(choices) for b in sorted(choices) if a<b]
        if role=='Слідчий': return sorted(choices)+[100+j for j in sorted(choices)]
        return sorted(choices)
    def action_label(self,i,action):
        if self.roles[i]=='Ляльковод':
            a,b=divmod(action-5000,36)
            return self.names[a]+' → '+self.names[b]
        if action==9100: return 'Пробачити нападника'
        if action==9101: return 'Відбити напад'
        if self.roles[i]=='Адвокат':
            j,k=divmod(action-3000,16)
            return self.names[j]+' — '+LIGHT_DISGUISES[k]
        if action==9000: return '🔄 Замінити контракт'
        if self.roles[i]=='Репортерка':
            a,b=divmod(action-1000,36)
            return self.names[a]+' + '+self.names[b]
        if action>=100 and self.roles[i]=='Слідчий': return '⚔️ Усунути: '+self.names[action-100]
        if self.roles[i]=='Слідчий': return '🔎 Перевірити: '+self.names[action]
        return self.names[action]
    def night_choice(self,i):
        choices=self.night_targets(i)
        return rng.choice(choices) if choices else None
    def advance(self,target,night_actions=None, *, ballots_by_player=None, trial_by_player=None):
        if self.phase=='end' or (target is not None and target not in self.targets()):
            raise ValueError('Недоступний хід')
        result=[]
        self.private_results={}
        def notify(i,message):
            self.private_results.setdefault(i,[]).append(message)
            if i==1 and not getattr(self,'multiplayer',False): result.append(message)
        alive_before=set(self.alive)
        if self.phase=='night':
            actions={i:j for i,j in (night_actions or {}).items() if i in self.alive and j in self.night_targets(i)}
            if night_actions is None:
                for i in self.alive-{1}:
                    j=self.night_choice(i)
                    if j is not None: actions[i]=j
            if target is not None: actions[1]=target
            special={i for i,j in actions.items() if j in (9000,9100,9101)}
            preliminary_blocked={j for i,j in actions.items() if self.roles[i] in ('Спокусниця','Чорна вдова') and j in self.alive and not (self.roles[i]=='Спокусниця' and self.roles[j]=='Дон' and actions.get(j)==i)}
            for i in special & preliminary_blocked:
                del actions[i]
            for i,j in list(actions.items()):
                if j==9000 and self.roles[i]=='Найманець':
                    self.contract_replaced.add(i)
                    self.contracts[i]=rng.choice(sorted(self.alive-{i,self.contracts[i]}))
                    del actions[i]
                    notify(i,'Перевірка: 📜 Новий контракт\nЦіль: '+self.names[self.contracts[i]])
            for i,j in list(actions.items()):
                if self.roles[i]=='Чаклун' and j in (9100,9101):
                    if j==9101: self.sorcerer_reflect.add(i)
                    else: self.sorcerer_reflect.discard(i)
                    del actions[i]
            puppet_choices={i:divmod(j-5000,36) for i,j in actions.items() if self.roles[i]=='Ляльковод'}
            actions={i:(puppet_choices[i][0] if i in puppet_choices else j) for i,j in actions.items()}
            lawyer_choices={i:divmod(j-3000,16) for i,j in actions.items() if self.roles[i]=='Адвокат'}
            actions={i:(lawyer_choices[i][0] if i in lawyer_choices else j) for i,j in actions.items()}
            reporter_pairs={i:divmod(j-1000,36) for i,j in actions.items() if self.roles[i]=='Репортерка'}
            actions={i:(reporter_pairs[i][0] if i in reporter_pairs else j) for i,j in actions.items()}
            investigator_attacks={i for i,j in actions.items() if self.roles[i]=='Слідчий' and j>=100}
            actions={i:(j-100 if i in investigator_attacks else j) for i,j in actions.items()}
            blocked={j for i,j in actions.items() if self.roles[i] in ('Спокусниця','Чорна вдова') and not (self.roles[i]=='Спокусниця' and self.roles[j]=='Дон' and actions.get(j)==i)}
            for i,j in actions.items():
                if i not in blocked: self.last_target[i]=j
                if i not in blocked and self.roles[i]=='Спокусниця':
                    notify(i,'Перевірка: 🔎 Перевірка здібності\n'+self.names[j]+(' має активну здібність' if self.roles[j] in ('Дон','Мафія','Лікар','Слідчий','Адвокат','Провокатор','Чорна вдова','Спокусниця') else ' не має активної нічної здібності'))
            for i in self.alive:
                if self.roles[i]=='Маніяк' and i not in actions:
                    self.charged.add(i)
            actions={i:j for i,j in actions.items() if i not in blocked or (self.roles[i]=='Маніяк' and i in self.charged)}
            for i,j in actions.items():
                self.history.append(f'Ніч {self.round}: {self.names[i]} ({self.roles[i]}) → {self.names[j]}')
            for j in sorted(blocked):
                self.history.append(f'Ніч {self.round}: заблокована здібність — {self.names[j]}')
            self.last_visits={j:[i for i,t in actions.items() if t==j] for j in self.alive}
            votes=Counter(j for i,j in actions.items() if self.roles[i] in ('Дон','Мафія'))
            saved=None
            phantom_saved=set()
            disguised={j:LIGHT_DISGUISES[lawyer_choices[i][1]] for i,j in actions.items() if i in lawyer_choices}
            for i,j in actions.items():
                role=self.roles[i]
                if role=='Лікар':
                    saved=j
                    if i==j: self.last_heal[i]=self.round
                elif role=='Фантом':
                    if i in self.phantom_healers:
                        phantom_saved.add(j)
                        if i==j: self.last_heal[i]=self.round
                    elif self.roles[j]=='Лікар':
                        self.phantom_healers.add(i)
                        notify(i,'Перевірка: 💉 Нова здібність\nТи отримав здібність лікування.')
                elif role=='Ангел':
                    self.angel_used.add(i)
                    if j in self.alive:
                        self.protected_until[j]=self.round+1
                        result.append('🪽 Ангел надав захист одному з мешканців.')
                    else:
                        self.alive.add(j)
                        result.append('Ангел воскресив '+self.names[j])
                elif role=='Смерть' and j not in self.alive and self.death_tokens[i]>=2:
                    self.death_tokens[i]-=2
                    self.death_powers[i].add('revive')
                    self.alive.add(j)
                    result.append('Воскресіння: '+self.names[j])
                elif role=='Ляльковод':
                    self.redirects.append(puppet_choices[i])
                elif role=='Провокатор': self.extra_votes[j]+=1
                elif role=='Мандрівник':
                    visitors=[v for v in self.last_visits.get(j,[]) if v!=i]
                    notify(i,'Перевірка: 👣 Спостереження за відвідувачами\n'+self.names[j]+' — '+(self.names[rng.choice(visitors)] if visitors else 'відвідувачів не помічено'))
                elif role=='Детектив':
                    visited=any(v!=i for v in self.last_visits.get(j,[]))
                    notify(i,'Перевірка: 🔎 Твоє розслідування\n'+self.names[j]+(' — були відвідувачі' if visited else ' — відвідувачів не було'))
                elif role=='Репортерка':
                    others=[reporter_pairs[i][1]] if i in reporter_pairs else []
                    if others:
                        other=others[0]
                        same=self.faction(j)==self.faction(other)
                        notify(i,'Перевірка: ⚖️ Порівняння кланів\n'+self.names[j]+' і '+self.names[other]+(' — один клан' if same else ' — різні клани'))
                elif role=='Слідчий' and i not in investigator_attacks:
                    shown=disguised.get(j,self.roles[j])
                    self.knowledge[j]=self.dark(j) and j not in disguised
                    self.investigations[j]=shown
                    notify(i,'Перевірка: 🔎 Твоя перевірка ролі\n'+self.names[j]+' — '+shown)
                    for detective in self.alive:
                        if self.roles[detective]=='Детектив': notify(detective,'Перевірка: 📋 Таємний звіт Слідчого\nСлідчий перевірив: '+self.names[j]+' — '+shown)
            if saved is not None:
                for medic in self.alive:
                    if self.roles[medic]=='Фельдшер': notify(medic,'Перевірка: 📋 Таємний звіт Лікаря\nЛікар обрав '+self.names[saved])
            attacks=[j for i,j in actions.items() if self.roles[i] in ('Маніяк','Найманець') or i in investigator_attacks]
            for i,j in actions.items():
                if self.roles[i]=='Смерть' and j in alive_before and self.death_tokens[i]>=3:
                    self.death_tokens[i]-=3
                    self.death_powers[i].add('attack')
                    attacks.append(j)
                if self.roles[i]=='Фантом' and j==self.phantom_goals.get(i): attacks.append(j)
            for i,goal in self.phantom_goals.items():
                if i not in self.alive or goal not in self.alive: continue
                if self.roles[goal]=='Спокусниця' and actions.get(goal)==i: attacks.append(goal)
                if i in blocked or i not in actions: continue
                if actions.get(goal)==i: attacks.append(goal)
                elif actions.get(goal)==actions[i]: attacks.append(actions[i])
                if any(self.roles[a]=='Слідчий' and t==actions[i] for a,t in actions.items()):
                    self.suspicion[i]+=3
                    result.append('Слідчий викрив Фантома: '+self.names[i])
            for victim,due in list(self.poisoned.items()):
                if due<=self.round:
                    if victim in self.alive and victim!=saved and victim not in phantom_saved: attacks.append(victim)
                    del self.poisoned[victim]
            for i,j in actions.items():
                if self.roles[i]=='Отруювач' and j not in self.poisoned and j!=saved and j not in phantom_saved:
                    self.poisoned[j]=self.round+1
                    result.append('☠️ Отруювач залишив небезпечний слід.')
            for i in actions:
                if self.roles[i]=='Маніяк': self.charged.discard(i)
            if votes:
                top=max(votes.values())
                tied=[j for j,v in votes.items() if v==top]
                don=next((i for i in actions if self.roles[i]=='Дон'),None)
                victim=actions[don] if don is not None and actions[don] in tied else rng.choice(tied)
                attacks.append(victim)
            for i in self.alive:
                if self.roles[i]=='Чаклун' and (self.last_visits.get(i) or len(self.alive)<=4):
                    self.sorcerer_active.add(i)
            attacks.extend(j for i,j in actions.items() if self.roles[i]=='Чаклун')
            for victim in set(attacks):
                if self.roles[victim]=='Чаклун':
                    self.sorcerer_active.add(victim)
            self.sorcerer_reflected=getattr(self,'sorcerer_reflected',set())
            self.sorcerer_killed=getattr(self,'sorcerer_killed',set())
            reflected=set()
            for victim in set(attacks)&self.sorcerer_reflect:
                attackers={i for i,j in actions.items() if j==victim and (self.roles[i] in ('Дон','Мафія','Маніяк','Найманець','Чаклун') or i in investigator_attacks)}
                if attackers: self.sorcerer_reflected.add(victim)
                reflected.update(attackers)
            attacks.extend(reflected)
            if reflected: result.append('🔮 Чаклун відбив напад.')
            for victim in sorted(set(attacks)):
                if victim not in self.alive: continue
                if self.protected_until.get(victim,0)>=self.round or self.roles[victim]=='Чаклун':
                    result.append('🪽 Ангельський захист відвернув напад.' if self.protected_until.get(victim,0)>=self.round else '🔮 Чаклун пережив напад.')
                    continue
                if victim!=saved and victim not in phantom_saved and not (self.roles[victim]=='Фартовий' and not getattr(self,'lucky_used',False) and self.use_luck()):
                    self.alive.remove(victim)
                    self.sorcerer_killed.update(i for i,j in actions.items() if j==victim and self.roles[i]=='Чаклун')
                    for actor,goal in self.phantom_goals.items():
                        if goal==victim and actor in self.alive and (actions.get(actor)==victim or actions.get(victim)==actor): self.personal_winners.add(actor)
                    for actor,goal in self.contracts.items():
                        if goal==victim and actions.get(actor)==victim and actor in self.alive:
                            self.personal_winners.add(actor)
                            result.append('Особиста перемога: '+self.names[actor])
                    result.append(f'🕯 Жертва ночі: {self.names[victim]} — {self.roles[victim]}. '+rng.choice(['Місто втратило ще одного мешканця.','Цей світанок став останнім.','Ніч залишила по собі ще одну таємницю.']))
                    self.history.append(f'Ніч {self.round}: вибуття — {self.names[victim]}')
                else:
                    if victim==saved or victim in phantom_saved:
                        result.append('💉 Лікування врятувало життя одного з мешканців.')
                        self.history.append(f'Ніч {self.round}: врятовано — {self.names[victim]}')
                    else: result.append('🍀 Удача допомогла пережити напад.')
            for actor,goal in list(self.phantom_goals.items()):
                if actor in self.alive and goal not in self.alive and actor not in self.personal_winners:
                    candidates=sorted(self.alive-{actor})
                    self.phantom_goals[actor]=rng.choice(candidates) if candidates else None
                    if candidates: notify(actor,'Перевірка: 👻 Нова ціль Фантома\nТвоя ціль — '+self.names[self.phantom_goals[actor]])
            self.night_dead=alive_before-self.alive
            self.phase='day'
        elif self.phase=='inherit':
            if target==1:
                self.roles[getattr(self,'special_actor',1)]='Дон'
                result.append('Перевірка: 🖤 Спадщина Дона\nТи успадкувала роль Дона.')
            else: self.widow_declined.add(getattr(self,'special_actor',1))
            self.phase=self.inherit_resume
        elif self.phase=='sabotage':
            victim=target if target in self.alive else (rng.choice(sorted(self.alive)) if self.alive else None)
            if getattr(self,'special_actor',1) in getattr(self,'withdrawn',()): victim=None
            if victim is not None:
                self.alive.remove(victim)
                result.append('💥 Жертва Диверсанта: '+self.names[victim]+' — '+self.roles[victim])
            self.phase='night'; self.round+=1
        elif self.phase=='day':
            self.phase='vote'
            result.append('Обговорення завершено. Починається голосування.')
        elif self.phase=='vote':
            votes=Counter({j:v for j,v in self.extra_votes.items() if j in self.alive})
            self.extra_votes.clear()
            ballots={}
            if target is not None: ballots[1]=target
            for i in sorted(self.alive-{1}) if ballots_by_player is None else []:
                choices=[j for j in sorted(self.alive-{i}) if not (self.dark(i) and self.dark(j))]
                if not choices: continue
                def score(j):
                    return self.suspicion[j]+(5 if self.roles[i]=='Слідчий' and self.knowledge.get(j) else 0)+rng.random()*2
                ballots[i]=max(choices,key=score)
            if ballots_by_player is not None:
                ballots={i:j for i,j in ballots_by_player.items() if i in self.alive and j in self.alive and i!=j}
            for voter,destination in self.redirects:
                if voter in ballots and destination in self.alive and voter!=destination: ballots[voter]=destination
            self.redirects.clear()
            votes.update(ballots.values())
            top=max(votes.values(),default=0)
            tied=[j for j,v in votes.items() if v==top]
            result.append('Голоси: '+', '.join(f'{self.names[j]} — {v}' for j,v in votes.most_common()))
            if len(tied)==1:
                self.accused=tied[0]
                self.suspicion[self.accused]+=1
                self.phase='trial'
                result.append('Суд Лінча: '+self.names[self.accused])
            else:
                self.phase='night';self.round+=1
                result.append('Нічия. Ніхто не вибув.')
        elif self.phase=='trial':
            eligible=self.alive-{self.accused}
            yes=int(target==1 and 1 in eligible)
            for i in sorted(eligible-{1}) if trial_by_player is None else []:
                probability=0.25 if self.dark(i) and self.dark(self.accused) else 0.65
                if self.roles[i]=='Слідчий' and self.accused in self.knowledge:
                    probability=0.95 if self.knowledge[self.accused] else 0.1
                yes+=int(rng.random()<probability)
            if trial_by_player is not None:
                yes=sum(trial_by_player.get(i)==1 for i in eligible)
            diplomat_choice=next(((i,v) for i,v in sorted((trial_by_player or {}).items()) if i in eligible and self.roles[i]=='Дипломат' and i not in self.diplomat_used and v in (2,3)),None)
            if trial_by_player is None and target in (2,3) and self.roles[1]=='Дипломат' and 1 not in self.diplomat_used:
                diplomat_choice=(1,target)
            if diplomat_choice is not None:
                actor,decision=diplomat_choice
                self.diplomat_used.add(actor)
                self.accused=None
                if decision==3:
                    self.phase='vote'
                    return 'Дипломат призначив повторне голосування.'
                self.phase='night'; self.round+=1
                return 'Дипломат скасував вирок.'
            if yes>len(eligible)/2:
                if self.protected_until.get(self.accused,0)>=self.round:
                    self.phase='night'; self.round+=1
                    return '🪽 Ангельський захист відвернув вигнання.'
                diplomat=next((i for i in sorted(self.alive-{1}) if self.roles[i]=='Дипломат' and i not in self.diplomat_used),None)
                if trial_by_player is None and diplomat is not None and self.faction(self.accused)=='light':
                    self.diplomat_used.add(diplomat)
                    self.accused=None
                    self.phase='night'; self.round+=1
                    return 'Дипломат скасував вирок.'
                self.alive.remove(self.accused)
                self.exiled.add(self.accused)
                for actor,goals in self.puppet_goals.items():
                    if goals<=self.exiled: self.personal_winners.add(actor)
                if self.roles[self.accused]=='Диверсант' and (self.accused==1 or getattr(self,'multiplayer',False)) and self.alive:
                    self.special_actor=self.accused
                    self.phase='sabotage'
                    return 'Вигнано Диверсанта. Очікуємо вибір жертви.'
                if self.roles[self.accused]=='Диверсант':
                    choices=sorted(self.alive)
                    if choices:
                        victim=rng.choice(choices)
                        self.alive.remove(victim)
                        result.append('💥 Жертва Диверсанта: '+self.names[victim]+' — '+self.roles[victim])
                if self.roles[self.accused]=='Самовбивця':
                    self.personal_winners.add(self.accused)
                    result.append('Особиста перемога: '+self.names[self.accused])
                result.append(f'Вигнано: {self.names[self.accused]} — {self.roles[self.accused]}')
            else: result.append('Виправдано: '+self.names[self.accused])
            result.append(f'За вигнання: {yes} із {len(eligible)}')
            self.phase='night';self.round+=1
        if not any(self.roles[i]=='Дон' for i in self.alive):
            widow=next((i for i in sorted(self.alive) if self.roles[i]=='Чорна вдова' and i not in self.widow_declined),None)
            if widow is not None and (widow==1 or getattr(self,'multiplayer',False)) and self.phase!='inherit':
                self.special_actor=widow
                self.inherit_resume=self.phase
                self.phase='inherit'
                return '\n'.join(result)
            successor=widow if widow is not None and rng.random()<0.5 else next((i for i in sorted(self.alive) if self.roles[i]=='Мафія'),None)
            if widow is not None and successor!=widow: self.widow_declined.add(widow)
            if successor is not None: self.roles[successor]='Дон'
        for predecessor,successor_role in [('Слідчий','Детектив'),('Лікар','Фельдшер')]:
            if not any(self.roles[i]==predecessor for i in self.alive):
                successor=next((i for i in sorted(self.alive) if self.roles[i]==successor_role),None)
                if successor is not None:
                    self.roles[successor]=predecessor
                    notify(successor,'Перевірка: 🎭 Зміна ролі\nТвоя нова роль — '+predecessor)
        for i in self.alive:
            if self.roles[i]=='Смерть': self.death_tokens[i]+=len(alive_before-self.alive)
        if alive_before!=self.alive: self.last_population_change_round=self.round
        self.check()
        if self.winner:
            self.personal_winners.update(i for i,powers in self.death_powers.items() if i in self.alive and powers=={'revive','attack'})
        return '\n'.join(result)
