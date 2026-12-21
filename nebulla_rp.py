import asyncio
from nebulla_profile_links import profile_link
from nebulla_conversation import rp_greeting_is_addressed_to_bot
import html
import json
import random
import re
import sqlite3
import time
from pathlib import Path
from contextlib import closing
from aiogram import F
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile

RP_PHOTOS = {"обійняти":"hug.jpg","цьом":"cheek.jpg","погладити":"pat.jpg","поцілувати":"kiss.jpg","потиснути руку":"handshake.jpg","полоскотати":"tickle.jpg","нагодувати":"feed.jpg","подарувати квіти":"flowers.jpg","фліртувати":"flirt.jpg","воскресити":"revive.jpg","притиснути":"hold.jpg","взяти":"take.jpg","зігріти":"warm.jpg","лайкнути":"like.jpg","дати пять":"highfive.jpg","вибач":"sorry.jpg","привіт":"congratulate.jpg","дякую":"thanks.jpg","пригорнутися":"cuddle.jpg","поніжитись":"snuggle.jpg","масаж":"massage.jpg","спокусити":"seduce.jpg","посидіти під пледом":"blanket.jpg","засосати":"makeout.jpg","вкусити":"bite.jpg","дати ляпаса":"slap.jpg","копнути":"kick.jpg","вбити":"kill.jpg","отруїти":"poison.jpg","викрасти":"kidnap.jpg","здати в дурдом":"hospital.jpg","кусь":"nom.jpg","ударити":"hit.jpg","шльопнути":"spank.jpg","заткнути":"silence.jpg","посваритись":"argue.jpg","плюнути":"spit.jpg","послати":"dismiss.jpg","покарати":"punish.jpg","заморозити":"freeze.jpg","проклясти":"curse.jpg","закопати":"bury.jpg","повісити":"hang.jpg","застрелити":"shoot.jpg","задушити":"choke.jpg","налякати":"scare.jpg","відпиздити":"beat.jpg","втопити":"drown.jpg","спалити":"burn.jpg","зв'язати":"tie.jpg","каструвати":"castrate.jpg","взяти в рабство":"enslave.jpg","здати на органи":"organs.jpg","потанцювати":"dance.jpg","випити":"drink.jpg","добраніч":"goodnight.jpg","добрий ранок":"goodmorning.jpg","покурити":"smoke.jpg","поспати":"sleep.jpg","прийняти ванну":"bath.jpg","мур":"purr.jpg","прогулятися":"walk.jpg","пук":"fart.jpg","заплакати":"cry.jpg"}
RP_PHOTO_DIR = Path(__file__).resolve().parent / 'rp_photos'

def rp_photo_path(name):
    return RP_PHOTO_DIR / RP_PHOTOS[name] if name in RP_PHOTOS else None

RP_TTL = 24 * 60 * 60
CHAT = -1003926014033
ACTIONS = [["обійняти","обнять","🤗","ніжно обіймає","цьом"],["цьом","чмок","😘","дарує цьом","обійняти"],["погладити","погладить","🥰","ніжно гладить по голові","обійняти"],["поцілувати","поцеловать","💋","дарує поцілунок","цьом"],["потиснути руку","пожать руку","🤝","тисне руку","потиснути руку"],["полоскотати","пощекотать","😂","лоскоче","вкусити"],["нагодувати","накормить","🍕","пригощає піцою","потиснути руку"],["подарувати квіти","подарить цветы","💐","дарує квіти","обійняти"],["фліртувати","флиртовать","😏","загадково підморгує","цьом"],["вкусити","укусить","🦷","кусає","полоскотати"],["дати ляпаса","дать пощёчину","👋","дає ляпаса","копнути"],["копнути","пнуть","🦵","дає копняка","дати ляпаса"],["вбити","убить","☠️","відправляє на той світ","воскресити"],["отруїти","отравить","🧪","отруює","воскресити"],["воскресити","воскресить","✨","повертає до життя","обійняти"],["викрасти","похитить","🚐","викрадає","воскресити"],["здати в дурдом","сдать в дурдом","🏥","відправляє до психлікарні","копнути"],["потанцювати","потанцевать","💃","запрошує на танець","обійняти"],["випити","выпить","🍻","піднімає келих за дружбу","потиснути руку"],["добраніч","спокойной ночи","🌙","бажає солодких снів","обійняти"]]
ACTIONS += [["притиснути","прижать","🤗","притискає до себе","обійняти"],["взяти","взять","🤝","бере за руку","обійняти"],["зігріти","согреть","🧣","зігріває","обійняти"],["лайкнути","лайкнуть","👍","ставить лайк","обійняти"],["дати пять","дать пять","✋","дає п’ять","обійняти"],["вибач","прости","🙏","просить вибачення","обійняти"],["привіт","привет","👋","привітався(-лася) з","обійняти"],["дякую","спасибо","💛","дякує","обійняти"],["пригорнутися","прижаться","🤗","пригортається","обійняти"],["поніжитись","понежиться","🥰","ніжиться поруч","обійняти"],["масаж","массаж","💆","робить масаж","обійняти"],["добрий ранок","доброе утро","☀️","бажає доброго ранку","обійняти"],["кусь","кусь","🦷","кусає","обійняти"],["ударити","ударить","👊","ударяє","обійняти"],["шльопнути","шлёпнуть","👋","шльопає","обійняти"],["заткнути","заткнуть","🤫","просить замовкнути","обійняти"],["посваритись","поссориться","😤","свариться","обійняти"],["плюнути","плюнуть","💦","плює","обійняти"],["послати","послать","🙄","посилає","обійняти"],["налякати","напугать","😱","лякає","обійняти"],["відпиздити","отпиздить","👊","відпизджує","обійняти"],["покарати","наказать","⚡","карає","обійняти"],["заморозити","заморозить","❄️","заморожує","обійняти"],["заплакати","заплакать","😢","плаче поруч","обійняти"],["проклясти","проклясть","🔮","проклинає","обійняти"],["спокусити","соблазнить","🌹","зачаровує","обійняти"],["задушити","задушить","☠️","душить","обійняти"],["втопити","утопить","🌊","топить","обійняти"],["спалити","сжечь","🔥","спалює","обійняти"],["закопати","закопать","🪦","закопує","обійняти"],["повісити","повесить","☠️","вішає","обійняти"],["застрелити","застрелить","💥","стріляє","обійняти"],["покурити","покурить","🚬","запрошує покурити","обійняти"],["поспати","поспать","💤","засинає поруч","обійняти"],["прийняти ванну","принять ванну","🛁","готує ванну","обійняти"],["мур","мур","🐈","муркоче","обійняти"],["посидіти під пледом","посидеть под пледом","🧣","ділить плед","обійняти"],["прогулятися","прогуляться","🚶","запрошує на прогулянку","обійняти"],["пук","пук","💨","пукає поруч","обійняти"],["засосати","засосать","💋","цілує","обійняти"],["зв'язати","связать","🪢","зв’язує","обійняти"],["каструвати","кастрировать","✂️","каструє","обійняти"],["взяти в рабство","взять в рабство","⛓️","бере в полон","обійняти"],["здати на органи","сдать на органы","🏥","здає на органи","обійняти"]]
PHRASES = {
    "обійняти": [
        "{a} ніжно обіймає {b}, даруючи тепло та затишок! ❤️",
        "{a} міцно обіймає {b} і не хоче відпускати! 🥰",
        "{a} огортає {b} найтеплішими обіймами у світі! ✨"
    ],
    "цьом": [
        "{a} дарує {b} ніжний цьом у щічку! 💕",
        "{a} залишає маленький поцілунок на щічці {b}! 🥰",
        "{a} підкрадається до {b} і несподівано дарує цьом! ❤️"
    ],
    "погладити": [
        "{a} ніжно гладить {b} по голові, даруючи тепло! 💗",
        "{a} лагідно гладить волосся {b}! ✨",
        "{a} гладить {b} по голові, наче маленьке кошеня! 😻"
    ],
    "поцілувати": [
        "{a} дарує {b} ніжний поцілунок, сповнений почуттів! ❤️",
        "{a} заплющує очі та ніжно цілує {b}! 💞",
        "{a} дарує {b} поцілунок, від якого завмирає серце! 🥰"
    ],
    "потиснути руку": [
        "{a} міцно тисне руку {b} на знак поваги! 💪",
        "{a} простягає руку для дружнього рукостискання з {b}! 😎",
        "{a} вітає {b} міцним рукостисканням! ✨"
    ],
    "полоскотати": [
        "{a} лоскоче {b} до сліз від сміху! 🤣",
        "{a} влаштовує несподівану атаку лоскотання на {b}! 😆",
        "{a} лоскоче {b}, не залишаючи шансів не засміятися! 😂"
    ],
    "нагодувати": [
        "{a} пригощає {b} піцою з подвійним сиром! 😋",
        "{a} готує для {b} щось неймовірно смачне! ❤️",
        "{a} влаштовує справжній бенкет для {b}! 🤤"
    ],
    "подарувати квіти": [
        "{a} дарує {b} розкішний букет свіжих квітів! 🌷",
        "{a} підносить {b} букет червоних троянд! ❤️",
        "{a} приємно дивує {b} красивим букетом! 🥰"
    ],
    "фліртувати": [
        "{a} загадково підморгує {b} і чарівно усміхається! 💕",
        "{a} засипає {b} милими компліментами! ❤️",
        "{a} намагається підкорити серце {b} своїм шармом! ✨"
    ],
    "вкусити": [
        "{a} кусає {b}.",
        "{a} боляче кусає {b}.",
        "{a} залишає слід укусу на {b}."
    ],
    "дати ляпаса": [
        "{a} дає {b} ляпаса.",
        "{a} різко дає ляпаса {b}.",
        "{a} відважує {b} ляпаса."
    ],
    "копнути": [
        "{a} копає {b}.",
        "{a} штовхає {b} ногою.",
        "{a} завдає {b} удару ногою."
    ],
    "вбити": [
        "{a} вбиває {b}.",
        "{a} позбавляє {b} життя.",
        "{a} завдає {b} смертельного удару."
    ],
    "отруїти": [
        "{a} отруює {b}.",
        "{a} застосовує отруту проти {b}.",
        "{a} піддає {b} дії отрути."
    ],
    "воскресити": [
        "{a} використовує магічні сили та повертає {b} до життя! 🔮",
        "{a} відкриває портал у світ живих і рятує {b}! 🌌",
        "{a} дарує {b} другий шанс на життя! 💖"
    ],
    "викрасти": [
        "{a} викрадає {b}.",
        "{a} захоплює {b} у полон.",
        "{a} утримує {b} у полоні."
    ],
    "здати в дурдом": [
        "{a} відправляє {b} до психіатричної лікарні.",
        "{a} домагається госпіталізації {b}.",
        "{a} відправляє {b} до психіатричного закладу."
    ],
    "потанцювати": [
        "{a} запрошує {b} на танець під улюблену музику! 🎶",
        "{a} відкриває танцмайданчик спеціально для {b}! ✨",
        "{a} пропонує {b} закружляти у веселому танці! 💃"
    ],
    "випити": [
        "{a} піднімає келих разом із {b} за дружбу! 🥂",
        "{a} пропонує {b} тост за чудовий вечір! ✨",
        "{a} запрошує {b} посидіти за келихом напою! 🍻"
    ],
    "добраніч": [
        "{a} бажає {b} найсолодших снів і затишної ночі! 🌙",
        "{a} надсилає {b} обійми перед сном! 💤",
        "{a} бажає {b} заснути під світлом зірок! ✨"
    ],
    "притиснути": [
        "{a} міцно притискає {b} до себе, даруючи тепло! ❤️",
        "{a} ніжно притискає {b} до своїх грудей! 🥰",
        "{a} притискає {b} до себе та не хоче відпускати! 💗"
    ],
    "взяти": [
        "{a} ніжно бере {b} за руку та веде назустріч пригодам! ✨",
        "{a} переплітає свої пальці з пальцями {b}! 🥰",
        "{a} бере {b} за руку, щоб більше не загубитися! ❤️"
    ],
    "зігріти": [
        "{a} зігріває {b} теплими обіймами! ❤️",
        "{a} приносить гарячий чай і теплий плед для {b}! 🥰",
        "{a} ділиться теплом із {b}, проганяючи холод! 💕"
    ],
    "лайкнути": [
        "{a} ставить величезний лайк для {b}! 🔥",
        "{a} дарує {b} заслужений лайк та порцію позитиву! ✨",
        "{a} офіційно схвалює {b} на всі 100%! 👍"
    ],
    "дати пять": [
        "{a} дає {b} гучну п’ятірку! 🔥",
        "{a} дає п’ять {b} на знак чудової командної роботи! 😎",
        "{a} простягає долоню для епічної п’ятірки з {b}! 💥"
    ],
    "вибач": [
        "{a} щиро просить вибачення у {b} і сподівається на примирення! ❤️",
        "{a} простягає руку миру до {b}! 🕊️",
        "{a} шкодує про свої вчинки та просить {b} пробачити! 🥺"
    ],
    "привіт": [
        "{a} радісно вітається з {b} і дарує широку усмішку! 😊",
        "{a} передає величезний привіт для {b}! 💛",
        "{a} вітається з {b} та бажає чудового настрою! ✨"
    ],
    "дякую": [
        "{a} щиро дякує {b} від усього серця! 🥰",
        "{a} висловлює величезну подяку та дарує {b} теплу усмішку! ❤️",
        "{a} передає тисячу слів вдячності для {b}! ✨"
    ],
    "пригорнутися": [
        "{a} ніжно пригортається до {b}, насолоджуючись моментом! 💞",
        "{a} затишно вмощується поруч із {b}! ❤️",
        "{a} пригортається до {b} у пошуках тепла та ніжності! ✨"
    ],
    "поніжитись": [
        "{a} ніжиться поруч із {b}, забувши про всі турботи! 💕",
        "{a} проводить затишні хвилини разом із {b}! 🌸",
        "{a} пропонує {b} насолодитися хвилиною ніжності! ✨"
    ],
    "масаж": [
        "{a} робить розслаблювальний масаж для {b}! 🌿",
        "{a} влаштовує справжній сеанс релаксації для {b}! ✨",
        "{a} допомагає {b} позбутися втоми після важкого дня! 😌"
    ],
    "добрий ранок": [
        "{a} бажає {b} сонячного ранку та гарного настрою! ☀️",
        "{a} приносить ранкову каву для {b}! ☕",
        "{a} надсилає {b} промінчик ранкового сонця! 💛"
    ],
    "кусь": [
        "{a} кусає {b}.",
        "{a} різко кусає {b}.",
        "{a} боляче кусає {b}."
    ],
    "ударити": [
        "{a} ударяє {b}.",
        "{a} завдає удару {b}.",
        "{a} різко б'є {b}."
    ],
    "шльопнути": [
        "{a} шльопає {b}.",
        "{a} різко шльопає {b}.",
        "{a} дає {b} шльопка."
    ],
    "заткнути": [
        "{a} наказує {b} замовкнути.",
        "{a} змушує {b} замовкнути.",
        "{a} різко обриває слова {b}."
    ],
    "посваритись": [
        "{a} свариться з {b}.",
        "{a} вступає в конфлікт із {b}.",
        "{a} розпочинає гостру суперечку з {b}."
    ],
    "плюнути": [
        "{a} плює на {b}.",
        "{a} зневажливо плює в бік {b}.",
        "{a} виражає зневагу до {b} плювком."
    ],
    "послати": [
        "{a} посилає {b} нахуй.",
        "{a} відправляє {b} у пизду.",
        "{a} грубо посилає {b} нахуй."
    ],
    "налякати": [
        "{a} лякає {b}.",
        "{a} наганяє страх на {b}.",
        "{a} змушує {b} здригнутися від страху."
    ],
    "відпиздити": [
        "{a} відпизджує {b}.",
        "{a} жорстко б'є {b}.",
        "{a} завдає {b} серії ударів."
    ],
    "покарати": [
        "{a} карає {b}.",
        "{a} призначає покарання для {b}.",
        "{a} піддає {b} покаранню."
    ],
    "заморозити": [
        "{a} заморожує {b}.",
        "{a} сковує {b} кригою.",
        "{a} накладає на {b} закляття морозу."
    ],
    "заплакати": [
        "{a} плаче поруч із {b}, шукаючи підтримки! 🥺",
        "{a} ділиться своїм сумом із {b}! 💙",
        "{a} влаштовує маленький дощ зі сліз поруч із {b}! 🌧️"
    ],
    "проклясти": [
        "{a} накладає темне прокляття на {b}.",
        "{a} проклинає {b}.",
        "{a} насилає на {b} давнє прокляття."
    ],
    "спокусити": [
        "{a} намагається зачарувати {b} своїм поглядом! 😏",
        "{a} використовує весь свій шарм, щоб підкорити серце {b}! 💋",
        "{a} загадково усміхається, привертаючи увагу {b}! ❤️"
    ],
    "задушити": [
        "{a} душить {b}.",
        "{a} задушує {b}.",
        "{a} позбавляє {b} можливості дихати."
    ],
    "втопити": [
        "{a} топить {b}.",
        "{a} відправляє {b} на дно.",
        "{a} занурює {b} під воду."
    ],
    "спалити": [
        "{a} спалює {b}.",
        "{a} охоплює {b} полум'ям.",
        "{a} насилає вогонь на {b}."
    ],
    "закопати": [
        "{a} закопує {b}.",
        "{a} ховає {b} під землею.",
        "{a} засипає {b} землею."
    ],
    "повісити": [
        "{a} вішає {b}.",
        "{a} відправляє {b} на шибеницю.",
        "{a} страчує {b} через повішення."
    ],
    "застрелити": [
        "{a} стріляє в {b}.",
        "{a} застрілює {b}.",
        "{a} завдає {b} смертельного пострілу."
    ],
    "покурити": [
        "{a} запрошує {b} на перекур і розмову! 💬",
        "{a} пропонує {b} зробити паузу на перекур! 🌙",
        "{a} влаштовує з {b} коротку перерву на свіжому повітрі! 🍃"
    ],
    "поспати": [
        "{a} затишно засинає поруч із {b}! 🌙",
        "{a} пропонує {b} відпочити під теплим пледом! 🧸",
        "{a} вирушає у світ снів поруч із {b}! ✨"
    ],
    "прийняти ванну": [
        "{a} готує для {b} теплу ванну з піною! 🫧",
        "{a} запрошує {b} на вечір відпочинку у ванні! 🌿",
        "{a} влаштовує домашній спа-вечір для {b}! 🛁"
    ],
    "мур": [
        "{a} муркоче поруч із {b}, наче задоволене кошеня! 😻",
        "{a} вмикає режим котика спеціально для {b}! 🐾",
        "{a} дарує {b} порцію ніжного муркотіння! 💕"
    ],
    "посидіти під пледом": [
        "{a} запрошує {b} під теплий плед із чашкою какао! ☕",
        "{a} пропонує {b} переглянути фільм під пледом! 🍿",
        "{a} ділиться теплим пледом із {b}, поки за вікном дощ! 🌧️"
    ],
    "прогулятися": [
        "{a} запрошує {b} на затишну вечірню прогулянку! 🌙",
        "{a} пропонує {b} разом дослідити місто! 🗺️",
        "{a} кличе {b} прогулятися та поговорити про все на світі! 🍃"
    ],
    "пук": [
        "{a} пукає поруч із {b} і робить невинний вигляд! 😂",
        "{a} влаштовує для {b} несподівану газову атаку в стилі мультфільму! 🤣",
        "{a} пукає поруч із {b} та підозріло дивиться на кота! 🐈"
    ],
    "засосати": [
        "{a} дарує {b} довгий та пристрасний поцілунок! 🔥",
        "{a} захоплює {b} у вир романтичного поцілунку! 💞",
        "{a} цілує {b} так, що весь світ навколо завмирає! ✨"
    ],
    "зв'язати": [
        "{a} зв'язує {b}.",
        "{a} сковує рухи {b}.",
        "{a} позбавляє {b} свободи руху."
    ],
    "каструвати": [
        "{a} каструє {b}.",
        "{a} піддає {b} кастрації.",
        "{a} здійснює кастрацію {b}."
    ],
    "взяти в рабство": [
        "{a} поневолює {b}.",
        "{a} бере {b} у рабство.",
        "{a} позбавляє {b} свободи."
    ],
    "здати на органи": [
        "{a} здає {b} на органи.",
        "{a} віддає {b} на вилучення органів.",
        "{a} передає {b} для вилучення органів."
    ]
}
ALIASES = {alias: i for i, row in enumerate(ACTIONS) for alias in row[:2]}
NEGATIVE = set(["вкусити","дати ляпаса","копнути","вбити","отруїти","викрасти","здати в дурдом","кусь","ударити","шльопнути","заткнути","посваритись","плюнути","послати","налякати","відпиздити","покарати","заморозити","проклясти","задушити","втопити","спалити","закопати","повісити","застрелити","зв'язати","каструвати","взяти в рабство","здати на органи"])
FRIENDLY = {"потиснути руку","дати пять","привіт","дякую","вибач","лайкнути","добрий ранок","добраніч"}
NEUTRAL = {"нагодувати","воскресити","прогулятися","випити","покурити","пук","заплакати"}
ROMANTIC = {"обійняти","цьом","погладити","поцілувати","полоскотати","подарувати квіти","фліртувати","потанцювати","притиснути","взяти","зігріти","пригорнутися","поніжитись","масаж","спокусити","посидіти під пледом","засосати","поспати","прийняти ванну","мур"}
# Unknown actions are never automatically recommended.
def category(name):
    if name in NEGATIVE: return 'negative'
    if name in FRIENDLY: return 'friendly'
    if name in NEUTRAL: return 'neutral'
    if name in ROMANTIC: return 'romantic'
    return 'unknown'

def recommendation_pool(i):
    kind=category(ACTIONS[i][0])
    allowed={'friendly','neutral'} if kind in ('friendly','neutral','unknown') else {kind}
    return [k for k,x in enumerate(ACTIONS) if k!=i and x[0]!='кусь' and category(x[0]) in allowed]
CONTROL = {'!рп','!rp','!вимкнути рп','!увімкнути рп','!ігнор рп','!зняти ігнор рп'}
PATTERN = re.compile(r'^('+'|'.join(re.escape(x) for x in sorted(ALIASES,key=len,reverse=True))+r')(?:\s+(@[a-zA-Z0-9_]{5,32}))?$',re.I)
def db():
    c=sqlite3.connect('nebulla_rp.sqlite3')
    c.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT, name TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS pending_actions_v2 (message_id TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS marriages (a INTEGER PRIMARY KEY, b INTEGER UNIQUE NOT NULL, an TEXT NOT NULL, bn TEXT NOT NULL, created INTEGER NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS marriage_proposals (id INTEGER PRIMARY KEY AUTOINCREMENT, a INTEGER NOT NULL, b INTEGER NOT NULL, an TEXT NOT NULL, bn TEXT NOT NULL, created INTEGER NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS marriage_chats (a INTEGER,b INTEGER,created INTEGER,chat_id INTEGER,PRIMARY KEY(a,b,created))')
    if 'chat_id' not in [x[1] for x in c.execute('PRAGMA table_info(marriages)')]:
        c.execute('BEGIN IMMEDIATE')
        if 'chat_id' not in [x[1] for x in c.execute('PRAGMA table_info(marriages)')]:
            c.execute('ALTER TABLE marriages RENAME TO marriages_legacy')
            c.execute('CREATE TABLE marriages (a INTEGER NOT NULL,b INTEGER NOT NULL,an TEXT NOT NULL,bn TEXT NOT NULL,created INTEGER NOT NULL,chat_id INTEGER NOT NULL,PRIMARY KEY(chat_id,a),UNIQUE(chat_id,b),UNIQUE(a,b,created))')
            c.execute('INSERT INTO marriages SELECT m.a,m.b,m.an,m.bn,m.created,COALESCE(g.chat_id,?) FROM marriages_legacy m LEFT JOIN marriage_chats g ON (m.a,m.b,m.created)=(g.a,g.b,g.created)',(CHAT,))
            c.execute('DROP TABLE marriages_legacy')
        c.commit()
    if 'chat_id' not in [x[1] for x in c.execute('PRAGMA table_info(marriage_proposals)')]:
        c.execute('ALTER TABLE marriage_proposals ADD COLUMN chat_id INTEGER NOT NULL DEFAULT '+str(CHAT))
        c.commit()
    return c
def setting(key, default=0):
    with db() as c:
        row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return row[0] if row else default
def put(key,value):
    with db() as c:
        c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,value))
def remember(u):
    if u:
        with db() as c:
            c.execute('INSERT OR REPLACE INTO users VALUES (?,?,?)',(u.id,(u.username or '').lower(),u.full_name))
def link(uid,name,*,notify=False):
    return profile_link(uid,name,notify=notify)
marriage_service=None

def recent_group_rp_target(chat,username,path='state.db'):
    """Only use a uniquely observed current-group member on Telegram lookup failure."""
    try:
        with closing(sqlite3.connect(path,timeout=1)) as conn:
            rows=conn.execute("""SELECT user_id,name FROM group_roster
                WHERE chat=? AND lower(username)=? AND present=1 AND last_seen>=?
                LIMIT 2""",(chat,username.lower(),time.time()-7*86400)).fetchall()
            return rows[0] if len(rows)==1 else None
    except sqlite3.Error:
        return None

async def resolve_rp_username(bot,chat,username):
    with db() as c:
        rows=c.execute('SELECT id,name FROM users WHERE username=?',(username.lower(),)).fetchall()
    local=recent_group_rp_target(chat,username)
    candidate=local or (rows[0] if len(rows)==1 else None)
    if not candidate:
        return None
    try:
        member=await bot.get_chat_member(chat,candidate[0])
    except Exception:
        # getChatMember for another user is not guaranteed for non-admin bots.
        # Never use an unrelated global RP user as the fallback.
        return local
    if member.status in ('left','kicked') or (member.status=='restricted' and not getattr(member,'is_member',False)):
        return None
    if (member.user.username or '').lower()==username.lower():
        return (member.user.id,member.user.full_name)
    return None

def install(dp):
    cooldown={}
    async def owned_photo(uid,name):
        try:
            from nebulla_social import selected_rp_photo
            return await selected_rp_photo(uid,name)
        except Exception:
            return None
    lock=asyncio.Lock()
    @dp.message.outer_middleware()
    async def rp_observe(handler,event,data):
        if event.chat.type in ('group','supergroup'):
            try:
                remember(event.from_user)
                if event.reply_to_message:
                    remember(event.reply_to_message.from_user)
            except Exception:
                pass
        return await handler(event,data)
    def matches(m):
        if not m.text or not m.from_user or m.from_user.is_bot or m.sender_chat:
            return False
        raw=m.text.strip().lower().removeprefix('!').strip()
        if '!'+raw in CONTROL:
            return True
        match=PATTERN.fullmatch(raw)
        if match and rp_greeting_is_addressed_to_bot(m,match.group(1),match.group(2),getattr(getattr(m,'bot',None),'id',None)):
            return False  # let the later text/AI handler process the greeting
        return bool(match and (match.group(2) or m.reply_to_message))
    async def send(bot,chat_id,actor,target,i,history=()):
        row=ACTIONS[i]
        a,b=link(*actor),link(*target)
        phrase=random.choice(PHRASES[row[0]]).format(a=a,b=b)
        pool=recommendation_pool(i)
        recent={k for pair in history[-10:] for k in pair}
        fresh=[k for k in pool if k not in recent]
        if len(fresh)<2:
            older=[k for k in pool if k not in fresh]
            random.shuffle(older)
            older.sort(key=lambda k: max((n for n,pair in enumerate(history) if k in pair),default=-1))
            fresh+=older[:2-len(fresh)]
        choices=tuple(random.sample(fresh,2))
        keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=ACTIONS[j][2]+' '+ACTIONS[j][0],callback_data=f'rp:{j}') for j in choices]])
        from nebulla_hf import send_event
        key=Path(RP_PHOTOS.get(row[0],"")).stem
        msg=await send_event(bot,chat_id,actor[0],key,caption=row[2]+' '+phrase,parse_mode='HTML',reply_markup=keys)
        photo=None if msg else await owned_photo(actor[0],row[0])
        if photo:
            msg=await bot.send_photo(chat_id,FSInputFile(photo),caption=row[2]+' '+phrase,parse_mode='HTML',reply_markup=keys)
        elif not msg:
            msg=await bot.send_message(chat_id,row[2]+' '+phrase,parse_mode='HTML',disable_web_page_preview=True,reply_markup=keys)
        try:
            from nebulla_social import record_daily_rp
            await record_daily_rp(actor[0],row[0])
        except Exception:
            __import__('logging').exception('Daily RP progress failed')
        now=time.time()
        with db() as conn:
            conn.execute('DELETE FROM pending_actions_v2 WHERE created<=?',(now-RP_TTL,))
            conn.execute('INSERT OR REPLACE INTO pending_actions_v2 VALUES (?,?,?)',(str(chat_id)+':'+str(msg.message_id),now,json.dumps((actor,target,choices,now,(*history[-9:],choices)),ensure_ascii=False)))

    def adoption_schema(c):
        c.execute('CREATE TABLE IF NOT EXISTS marriage_children (child INTEGER PRIMARY KEY,name TEXT,a INTEGER,b INTEGER,created INTEGER)')
        c.execute('CREATE TABLE IF NOT EXISTS adoption_requests (id INTEGER PRIMARY KEY AUTOINCREMENT,child INTEGER,name TEXT,a INTEGER,b INTEGER,created INTEGER,partner INTEGER,expires INTEGER,pc INTEGER DEFAULT 0,cc INTEGER DEFAULT 0)')
        c.execute('DELETE FROM marriage_children WHERE NOT EXISTS (SELECT 1 FROM marriages m WHERE m.a=marriage_children.a AND m.b=marriage_children.b AND m.created=marriage_children.created)')
    @dp.message(F.chat.type.in_({'group','supergroup'}),F.text.func(lambda t: bool(t) and ' '.join(t.strip().lower().removeprefix('!').split()) in ('усиновити','удочерити','усыновить','удочерить')))
    async def adopt(m):
        u=m.from_user
        child=m.reply_to_message.from_user if m.reply_to_message else None
        if not u or u.is_bot or m.sender_chat: return
        if not child or child.is_bot or child.id==u.id: return await m.reply('Відповідай на повідомлення учасника, якого хочеш усиновити.')
        with db() as c:
            adoption_schema(c)
            row=c.execute('SELECT a,b,created FROM marriages WHERE chat_id=? AND (a=? OR b=?)',(m.chat.id,u.id,u.id)).fetchone()
            if not row or child.id in row[:2]: return await m.reply('Потрібен шлюб та інший учасник.')
            if c.execute('SELECT 1 FROM marriage_children WHERE child=?',(child.id,)).fetchone(): return await m.reply('Учасник уже має RP-сім’ю.')
            a,b,created=row
            partner=b if u.id==a else a
            rid=c.execute('INSERT INTO adoption_requests(child,name,a,b,created,partner,expires) VALUES (?,?,?,?,?,?,?)',(child.id,child.full_name,a,b,created,partner,int(time.time())+600)).lastrowid
        await m.reply(f'👶 {link(u.id,u.full_name)} пропонує усиновити {link(child.id,child.full_name)}. Потрібна згода дитини та другого партнера.',parse_mode='HTML',disable_web_page_preview=True,reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Прийняти',callback_data=f'adopt:y:{rid}'),InlineKeyboardButton(text='Відхилити',callback_data=f'adopt:n:{rid}')]]))
    @dp.callback_query(F.data.startswith('adopt:'))
    async def adoption_callback(q):
        if not q.message or q.message.chat.type not in ('group','supergroup'): return await q.answer()
        _,op,rid=q.data.split(':')
        async with lock:
            with db() as c:
                adoption_schema(c)
                row=c.execute('SELECT child,name,a,b,created,partner,expires,pc,cc FROM adoption_requests WHERE id=?',(rid,)).fetchone()
                if not row or row[6]<time.time(): return await q.answer('Запрошення недійсне.',show_alert=True)
                child,name,a,b,created,partner,expires,pc,cc=row
                if q.from_user.id not in (child,partner): return await q.answer('Це не твоє запрошення.',show_alert=True)
                if op=='n':
                    c.execute('DELETE FROM adoption_requests WHERE id=?',(rid,))
                    await q.message.edit_text('Усиновлення відхилено.')
                    return await q.answer()
                col='cc' if q.from_user.id==child else 'pc'
                c.execute('UPDATE adoption_requests SET '+col+'=1 WHERE id=?',(rid,))
                if not (pc or col=='pc') or not (cc or col=='cc'): return await q.answer('Згоду збережено.')
            from nebulla_social import _rp_query
            paid=0
            if _rp_query:
                await _rp_query('CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER NOT NULL,ref TEXT,item TEXT,delta INTEGER NOT NULL,UNIQUE(uid,ref))')
                paid=(await _rp_query('SELECT COUNT(*) AS n FROM social_ledger WHERE item=? AND delta=-100',(f'marriage-boost:{a}:{b}:{created}',)))[0]['n']
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                if not c.execute('SELECT 1 FROM marriages WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone(): return await q.answer('Шлюб більше не існує.',show_alert=True)
                meta=c.execute('SELECT xp FROM marriage_meta WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE name='marriage_meta'").fetchone() else None
                level=min(10,((meta[0] if meta else 0)+paid)//10)
                limit=(0,1,2,2,3,3,4,4,5,6,8)[level]
                count=c.execute('SELECT COUNT(*) FROM marriage_children WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone()[0]
                if count>=limit: return await q.answer('Досягнуто ліміту дітей.',show_alert=True)
                if not c.execute('INSERT OR IGNORE INTO marriage_children VALUES (?,?,?,?,?)',(child,name,a,b,created)).rowcount: return await q.answer('Учасник уже має сім’ю.',show_alert=True)
                c.execute('DELETE FROM adoption_requests WHERE id=?',(rid,))
            await q.message.edit_text('👶 '+link(child,name)+' тепер у RP-сім’ї!',parse_mode='HTML',disable_web_page_preview=True)
            await q.answer()

    @dp.message(F.chat.type.in_({'group','supergroup'}),F.text.func(lambda t: bool(t) and ' '.join(t.strip().lower().removeprefix('!').split()) in ('романтичне побачення','романтическое свидание')))
    async def marriage_date(m):
        u=m.from_user
        if not u or u.is_bot or m.sender_chat: return
        with db() as conn:
            row=conn.execute('SELECT a,b,an,bn,created FROM marriages WHERE chat_id=? AND (a=? OR b=?)',(m.chat.id,u.id,u.id)).fetchone()
            if not row: return await m.answer('Ця дія доступна лише подружжю.')
            a,b,an,bn,created=row
            meta=conn.execute('SELECT xp FROM marriage_meta WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone() if conn.execute("SELECT 1 FROM sqlite_master WHERE name='marriage_meta'").fetchone() else None
        from nebulla_social import _rp_query
        paid=0
        if _rp_query:
            try:
                paid=(await _rp_query('SELECT COUNT(*) AS n FROM social_ledger WHERE item=? AND delta=-100',(f'marriage-boost:{a}:{b}:{created}',)))[0]['n']
            except Exception:
                pass
        if (meta[0] if meta else 0)+paid<60: return await m.answer('🔒 Романтичне побачення відкривається на 6 рівні шлюбу.')
        partner=(b,bn) if u.id==a else (a,an)
        now=time.monotonic()
        if now-cooldown.get(u.id,-100)<3: return
        cooldown[u.id]=now
        await m.answer(f'🌹 {link(u.id,u.full_name)} запросив(-ла) {link(*partner)} на романтичне побачення під зорями. ❤️',parse_mode='HTML',disable_web_page_preview=True)

    @dp.message(F.chat.type.in_({'group','supergroup'}),F.text.func(lambda t: bool(t) and ' '.join(t.strip().lower().removeprefix('!').split()) in ('запропонувати шлюб','запропнувати шлюб','одружити','одружитися','одружитись','взяти шлюб','укласти шлюб','розвестись','розвестися','розлучитись','розлучитися','розірвати шлюб','шлюби','мій шлюб','брак','предложить брак','предложить свадьбу','предложить руку и сердце','жениться','пожениться','поженить','женить','выйти замуж','заключить брак','вступить в брак','развестись','развестися','развод','расторгнуть брак','мой брак','браки','брак')))
    async def marriage_message(m):
        u=m.from_user
        if not u or u.is_bot or m.sender_chat: return
        raw=' '.join(m.text.strip().lower().removeprefix('!').split())
        if raw in ('мій шлюб','мой брак'):
            with db() as conn:
                row=conn.execute('SELECT a,b,an,bn,created FROM marriages WHERE chat_id=? AND (a=? OR b=?)',(m.chat.id,u.id,u.id)).fetchone()
            if not row: return await m.answer('💍 Ти поки не перебуваєш у шлюбі.')
            a,b,an,bn,created=row
            days=max(0,int((time.time()-created)//86400))
            date=time.strftime('%d.%m.%Y',time.gmtime(created))
            import os
            username=(await m.bot.get_me()).username
            name=os.getenv('NEBULA_MINIAPP_SHORT_NAME','nebula')
            keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='💍 Відкрити мій шлюб',url=f'https://t.me/{username}/{name}?startapp=marriage_{m.chat.id}')]])
            return await m.answer(f'💍 <b>Твій шлюб</b>\n\n{link(a,an)} ❤️ {link(b,bn)}\n📅 Дата шлюбу: {date}\n⏳ Разом: {days} дн.',parse_mode='HTML',disable_web_page_preview=True,reply_markup=keys)
        if raw in ('шлюби','браки'):
            with db() as conn:
                conn.execute('CREATE TABLE IF NOT EXISTS marriage_chats (a INTEGER,b INTEGER,created INTEGER,chat_id INTEGER,PRIMARY KEY(a,b,created))')
                rows=conn.execute('SELECT m.a,m.b,m.an,m.bn,m.created FROM marriages m LEFT JOIN marriage_chats g ON (m.a,m.b,m.created)=(g.a,g.b,g.created) WHERE m.chat_id=? ORDER BY m.created',(m.chat.id,)).fetchall()
            if not rows: return await m.answer('💍 У групі поки немає шлюбів.')
            for offset in range(0,len(rows),15):
                lines=[f'{offset+i+1}. {link(a,an)} ❤️ {link(b,bn)} — {time.strftime("%d.%m.%Y",time.gmtime(created))}' for i,(a,b,an,bn,created) in enumerate(rows[offset:offset+15])]
                await m.answer('💍 <b>Шлюби групи</b>\n\n<blockquote>'+'\n'.join(lines)+'</blockquote>',parse_mode='HTML',disable_web_page_preview=True)
            return
        if raw in ('розвестись','розвестися','розлучитись','розлучитися','розірвати шлюб','развестись','развестися','развод','расторгнуть брак'):
            with db() as conn:
                row=conn.execute('SELECT a,b,created FROM marriages WHERE chat_id=? AND (a=? OR b=?)',(m.chat.id,u.id,u.id)).fetchone()
            if not row: return await m.answer('Ти не перебуваєш у шлюбі.')
            keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='💔 Підтвердити',callback_data=f'mar:div:{u.id}:{row[2]}'),InlineKeyboardButton(text='Скасувати',callback_data=f'mar:cancel:{u.id}:{row[2]}')]])
            return await m.answer('Ти справді хочеш розірвати шлюб?',reply_markup=keys)
        v=m.reply_to_message.from_user if m.reply_to_message and not m.reply_to_message.sender_chat else None
        if not v or v.is_bot or v.id==u.id: return await m.answer('Відповідай на повідомлення іншого учасника.')
        if setting('ignore:'+str(v.id)): return await m.answer('Цей учасник вимкнув РП-дії щодо себе.')
        from nebulla_social import _rp_query, CUPID_ARROWS
        arrow='cupid:free'
        if _rp_query:
            try:
                picks=await _rp_query('SELECT item FROM social_rp_selection WHERE uid=? AND name=?',(u.id,'cupid'))
                if picks and picks[0]['item'] in CUPID_ARROWS:
                    candidate=picks[0]['item']
                    if await _rp_query('SELECT 1 FROM social_ledger WHERE uid=? AND item=? AND delta<0 AND NOT EXISTS (SELECT 1 FROM social_activations WHERE purchase_id=social_ledger.id)',(u.id,candidate)):
                        arrow=candidate
            except Exception:
                pass
        arrow_name,_,arrow_xp=CUPID_ARROWS.get(arrow,('🏹 Звичайна стріла',0,0))
        now=int(time.time())
        with db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS marriage_cupid_proposals (pid INTEGER PRIMARY KEY, arrow TEXT NOT NULL)')
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('DELETE FROM marriage_cupid_proposals WHERE pid IN (SELECT id FROM marriage_proposals WHERE created<=?)',(now-600,))
            conn.execute('DELETE FROM marriage_proposals WHERE created<=?',(now-600,))
            if conn.execute('SELECT 1 FROM marriages WHERE chat_id=? AND (a IN (?,?) OR b IN (?,?))',(m.chat.id,u.id,v.id,u.id,v.id)).fetchone():
                return await m.answer('Хтось із вас уже перебуває у шлюбі.')
            if conn.execute('SELECT 1 FROM marriage_proposals WHERE chat_id=? AND (a IN (?,?) OR b IN (?,?))',(m.chat.id,u.id,v.id,u.id,v.id)).fetchone():
                return await m.answer('У когось із вас уже є активна пропозиція.')
            pid=conn.execute('INSERT INTO marriage_proposals(a,b,an,bn,created,chat_id) VALUES (?,?,?,?,?,?)',(u.id,v.id,u.full_name,v.full_name,now,m.chat.id)).lastrowid
            conn.execute('INSERT INTO marriage_cupid_proposals VALUES (?,?)',(pid,arrow))
        keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='💍 Прийняти',callback_data=f'mar:yes:{pid}'),InlineKeyboardButton(text='❌ Відхилити',callback_data=f'mar:no:{pid}')]])
        caption=(f'💘 <b>Стріла Купідона!</b>\n\nКупідон випустив стрілу, і серце {link(u.id,u.full_name,notify=True)} обрало {link(v.id,v.full_name,notify=True)}!\n\n💍 {link(u.id,u.full_name,notify=True)} пропонує тобі укласти шлюб.\n{arrow_name} · +{arrow_xp} XP\n\nСтріла втратить силу через 10 хвилин.')
        try:
            from pathlib import Path
            from zipfile import ZipFile
            from io import BytesIO
            from PIL import Image
            from aiogram.types import BufferedInputFile
            with ZipFile(Path(__file__).with_name('cupid_arrows_webp.zip')) as archive:
                raw=archive.read(arrow.split(':')[-1]+'.webp')
            out=BytesIO()
            Image.open(BytesIO(raw)).convert('RGB').save(out,format='JPEG',quality=90)
            await m.answer_photo(BufferedInputFile(out.getvalue(),filename='cupid.jpg'),caption=caption,parse_mode='HTML',reply_markup=keys)
        except Exception:
            await m.answer(caption,parse_mode='HTML',reply_markup=keys)

    @dp.callback_query(F.data.startswith('mar:'))
    async def marriage_callback(c):
        if not c.message or c.message.chat.type not in ('group','supergroup'): return await c.answer('Недоступно.',show_alert=True)
        parts=c.data.split(':')
        action=parts[1]
        uid=c.from_user.id
        if action in ('div','cancel'):
            if len(parts)!=4 or not all(x.isdigit() for x in parts[2:]) or int(parts[2])!=uid:
                return await c.answer('Ця кнопка не для тебе.',show_alert=True)
            if action=='cancel':
                await c.answer()
                return await c.message.edit_text('Розлучення скасовано.')
            if marriage_service is None: return await c.answer('Сервіс тимчасово недоступний.',show_alert=True)
            changed=await marriage_service.marriage_divorce(uid,int(parts[3]),announce=False,chat_id=c.message.chat.id)
            await c.answer()
            return await c.message.edit_text(changed if changed else 'Шлюб уже не існує.',parse_mode='HTML',reply_markup=None)
        if action not in ('yes','no') or len(parts)!=3 or not parts[2].isdigit(): return await c.answer()
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT a,b,an,bn,created FROM marriage_proposals WHERE id=? AND chat_id=?',(int(parts[2]),c.message.chat.id)).fetchone()
            if not row or time.time()-row[4]>=600: return await c.answer('Пропозиція вже недійсна.',show_alert=True)
            a,b,an,bn,_=row
            conn.execute('CREATE TABLE IF NOT EXISTS marriage_cupid_proposals (pid INTEGER PRIMARY KEY, arrow TEXT NOT NULL)')
            arrow_row=conn.execute('SELECT arrow FROM marriage_cupid_proposals WHERE pid=?',(int(parts[2]),)).fetchone()
            arrow=arrow_row[0] if arrow_row else 'cupid:free'
            if uid!=b: return await c.answer('Ця пропозиція не для тебе.',show_alert=True)
            conn.execute('DELETE FROM marriage_proposals WHERE id=?',(int(parts[2]),))
            if action=='no': result='❌ Пропозицію відхилено.'
            elif conn.execute('SELECT 1 FROM marriages WHERE chat_id=? AND (a IN (?,?) OR b IN (?,?))',(c.message.chat.id,a,b,a,b)).fetchone():
                result='Хтось із вас уже перебуває у шлюбі.'
            else:
                from nebulla_social import _rp_query, CUPID_ARROWS
                xp=0
                if arrow in CUPID_ARROWS:
                    if not _rp_query:
                        conn.rollback()
                        return await c.answer('Сервіс стріл тимчасово недоступний.',show_alert=True)
                    try:
                        used=await _rp_query("""INSERT OR IGNORE INTO social_activations(purchase_id,uid,item,expires)
                            SELECT id,uid,item,0 FROM social_ledger WHERE uid=? AND item=? AND delta<0
                            AND NOT EXISTS (SELECT 1 FROM social_activations WHERE purchase_id=social_ledger.id)
                            ORDER BY id LIMIT 1 RETURNING purchase_id""",(a,arrow))
                    except Exception:
                        conn.rollback()
                        return await c.answer('Не вдалося використати стрілу. Спробуй ще раз.',show_alert=True)
                    if not used:
                        conn.rollback()
                        return await c.answer('Обрана стріла більше недоступна.',show_alert=True)
                    xp=CUPID_ARROWS[arrow][2]
                created=int(time.time())
                while conn.execute('SELECT 1 FROM marriage_chats WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone(): created+=1
                conn.execute('INSERT INTO marriages(a,b,an,bn,created,chat_id) VALUES (?,?,?,?,?,?)',(a,b,an,bn,created,c.message.chat.id))
                conn.execute('CREATE TABLE IF NOT EXISTS marriage_chats (a INTEGER,b INTEGER,created INTEGER,chat_id INTEGER,PRIMARY KEY(a,b,created))')
                conn.execute('INSERT OR REPLACE INTO marriage_chats VALUES (?,?,?,?)',(a,b,created,c.message.chat.id))
                conn.execute('CREATE TABLE IF NOT EXISTS marriage_meta (a INTEGER,b INTEGER,created INTEGER,xp INTEGER DEFAULT 0,va INTEGER DEFAULT 0,vb INTEGER DEFAULT 0,ba INTEGER DEFAULT -1,bb INTEGER DEFAULT -1,PRIMARY KEY(a,b,created))')
                conn.execute('INSERT INTO marriage_meta(a,b,created,xp) VALUES (?,?,?,?)',(a,b,created,xp))
                result=f'💞 <b>Купідон об’єднав два серця!</b>\n\n{link(a,an)} та {link(b,bn)} офіційно уклали шлюб! 💍\nНехай ваше кохання триває вічно!'
                if xp: result+=f'\n🎁 Бонус стріли: +{xp} XP.'
            conn.execute('DELETE FROM marriage_cupid_proposals WHERE pid=?',(int(parts[2]),))
        await c.answer()
        keys=None
        if result.startswith('💞 <b>Купідон'):
            import os
            username=(await c.bot.get_me()).username
            name=os.getenv('NEBULA_MINIAPP_SHORT_NAME','nebula')
            keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='💍 Відкрити мій шлюб',url=f'https://t.me/{username}/{name}?startapp=marriage_{c.message.chat.id}')]])
        if c.message.photo:
            await c.message.edit_caption(caption=result,parse_mode='HTML',reply_markup=keys)
        else:
            await c.message.edit_text(result,parse_mode='HTML',disable_web_page_preview=True,reply_markup=keys)

    @dp.message(F.chat.type.in_({'group','supergroup'}),F.text,matches)
    async def rp_message(m):
        u=m.from_user
        if not u or u.is_bot or m.sender_chat: return
        raw=m.text.strip().lower().removeprefix('!').strip()
        if '!'+raw in CONTROL:
            raw='!'+raw
            if raw in ('!рп','!rp'):
                return await m.answer('🎭 Nebulla RP — '+str(len(ACTIONS))+' дій\n\n'+'\n'.join(x[2]+' '+x[0]+' / '+x[1] for x in ACTIONS)+'\n\nВідповідай на повідомлення або додай @username.')
            if raw in ('!ігнор рп','!зняти ігнор рп'):
                put('ignore:'+str(u.id),int(raw=='!ігнор рп'))
                return await m.answer('Налаштування збережено.')
            from nebulla_admin_levels import group_permission
            if not await group_permission(m.bot,m.chat.id,u.id,minimum=5): return await m.answer('Лише адміністратор.')
            put('disabled:'+str(m.chat.id),int(raw=='!вимкнути рп'))
            return await m.answer('RP вимкнено.' if setting('disabled:'+str(m.chat.id)) else 'RP увімкнено.')
        match=PATTERN.fullmatch(raw)
        if not match: return
        if not match.group(2) and not m.reply_to_message: return
        if setting('disabled:'+str(m.chat.id)):
            return await m.reply('РП-команди вимкнені в групі.')
        i=ALIASES[match.group(1)]
        target=None
        if match.group(2):
            target=await resolve_rp_username(m.bot,m.chat.id,match.group(2)[1:])
        elif m.reply_to_message and m.reply_to_message.from_user and not m.reply_to_message.sender_chat:
            v=m.reply_to_message.from_user
            target=(v.id,v.full_name)
        if not target: return await m.reply('Вказаного користувача не знайдено.')
        if target[0]==u.id: return
        if setting('ignore:'+str(target[0])): return await m.reply('Цей учасник вимкнув РП-дії щодо себе.')
        now=time.monotonic()
        if now-cooldown.get(u.id,-100)<3: return await m.reply('Зачекай ще трохи перед наступною РП-дією.')
        cooldown[u.id]=now
        await send(m.bot,m.chat.id,(u.id,u.full_name),target,i)
    @dp.callback_query(F.data.startswith('rp:'))
    async def rp_callback(c):
        if not c.message or c.message.chat.type not in ('group','supergroup'): return await c.answer('Недоступно.',show_alert=True)
        async with lock:
            with db() as conn:
                stored=conn.execute('SELECT payload FROM pending_actions_v2 WHERE message_id=?',(str(c.message.chat.id)+':'+str(c.message.message_id),)).fetchone()
            item=json.loads(stored[0]) if stored else None
            if not item:
                if time.time()-c.message.date.timestamp()>=RP_TTL:
                    return await c.answer('Дія застаріла.',show_alert=True)
                return await c.answer('Дія вже використана або створена до оновлення.',show_alert=True)
            if time.time()-item[3]>=RP_TTL: return await c.answer('Дія застаріла.',show_alert=True)
            actor,target,choices,_,history=item
            if c.from_user.id!=target[0]: return await c.answer('Ця кнопка для іншого учасника.',show_alert=True)
            if setting('disabled:'+str(c.message.chat.id)) or setting('ignore:'+str(actor[0])): return await c.answer('Дія недоступна.',show_alert=True)
            if c.data not in {f'rp:{k}' for k in choices}: return await c.answer()
            j=int(c.data.split(':')[1])
            now=time.monotonic()
            if now-cooldown.get(target[0],-100)<3: return await c.answer('Зачекай 3 секунди.')
            cooldown[target[0]]=now
            with db() as conn:
                conn.execute('DELETE FROM pending_actions_v2 WHERE message_id=?',(str(c.message.chat.id)+':'+str(c.message.message_id),))
        await c.answer()
        await c.message.edit_reply_markup(reply_markup=None)
        await send(c.bot,c.message.chat.id,target,actor,j,history)
