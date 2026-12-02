"""Closed owner-only Mafia sandbox. No real payments or group moderation."""
import random
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

ROLES = {
'Темний клан': ['Дон','Мафія','Адвокат','Баламут','Домініка'],
'Світлий клан': ['Мирний житель','Слідчий','Сержант','Лікар','Інтерн','Дипломат','Ангел','Повія','Волоцюга','Камікадзе','Щасливчик','Журналістка'],
'Нейтральний клан': ['Маніяк','Чаклун','Самовбивця','Джек-Різник','Сутенер','Отруювач','Смерть','Кілер']}
BUFFS={'Документи':200,'Захист':200,'Таксі Bolt':250,'Міна':450,'Рація Baofeng':200,'Контрацептив':250,'Кухонний ніж':400,'Тактична аптечка':300,'Фейк дія':250,'Турнікет':300,'Байрактар':1000,'FPV':700,'РЕБ':500}
MODES=['Без модифікації','Руїна','Обмін ролями','Половинки']
THRESHOLDS={'Лікар':4,'Щасливчик':5,'Слідчий':6,'Повія':8,'Самовбивця':9,'Волоцюга':10,'Камікадзе':12,'Журналістка':13,'Джек-Різник':14,'Сержант':15,'Маніяк':16,'Чаклун':16,'Адвокат':17,'Баламут':17,'Домініка':18,'Інтерн':18,'Смерть':20,'Ангел':20,'Отруювач':22,'Кілер':24,'Сутенер':25}
def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,callback_data='mafb:'+key) for label,key in row] for row in rows])
def install(dp,owner):
    router=Router(name='mafia_beta')
    router.message.filter(F.from_user.id==owner,F.chat.type=='private')
    router.callback_query.filter(F.from_user.id==owner,F.message.chat.type=='private')
    state={'mode':0,'ratio':3,'limit':12}
    def menu():
        return keyboard([[('🎭 Ролі','roles'),('🎒 Бафи','buffs')],[('⚙️ Режим','mode'),('⚖️ Баланс','ratio')],[('👥 Ліміт','limit'),('🧪 Тест розподілу','deal')]])
    @router.message(Command('mafia'))
    async def open_mafia(m):
        await m.answer('🎩 Nebulla Mafia · закритий стенд власника\nКаталог і тест розподілу ролей. Партії та платежі ще недоступні.',reply_markup=menu())
    @router.callback_query(F.data.startswith('mafb:'))
    async def action(c):
        key=c.data.split(':',1)[1]
        await c.answer()
        if key=='roles':
            msg='\n\n'.join(k+':\n'+', '.join(v) for k,v in ROLES.items())
        elif key=='buffs':
            msg='🎒 Каталог (ціни за гайдом, купівля ще недоступна)\n'+'\n'.join(f'{k}: {v} мафкоїнів' for k,v in BUFFS.items())+'\nАктивна роль: 1 корона'
        elif key=='mode':
            state['mode']=(state['mode']+1)%len(MODES)
            msg='Режим стенда: '+MODES[state['mode']]
        elif key=='ratio':
            state['ratio']=7-state['ratio']
            msg='Баланс: 1 мафія на '+str(state['ratio'])+' мирних'
        elif key=='limit':
            limits=[12,25,35]
            state['limit']=limits[(limits.index(state['limit'])+1)%3]
            msg='Тестовий ліміт: '+str(state['limit'])+' (не придбаний преміум)'
        elif key=='deal':
            n=state['limit']
            dark=max(1,n//(state['ratio']+1))
            roles=['Дон']+['Мафія']*(dark-1)
            for role,threshold in THRESHOLDS.items():
                if n>=threshold and role not in ('Чаклун','Баламут') and role not in ROLES['Темний клан'] and len(roles)<n-1:
                    roles.append(role)
            roles+=['Мирний житель']*(n-len(roles))
            random.SystemRandom().shuffle(roles)
            msg='🧪 Симуляція (не справжня партія)\n'+'\n'.join(f'{i+1}. {r}' for i,r in enumerate(roles))
        else:
            return
        await c.message.answer(msg,reply_markup=menu())
    dp.include_router(router)
