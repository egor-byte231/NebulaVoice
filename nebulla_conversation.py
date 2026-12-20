"""Small, conservative social-intent detector for addressed Telegram messages.

This selects a writing style, not a moderation decision or permission to reply.
It intentionally does not infer a target from unaddressed group messages.
"""
import re

_END = r"[\s.!?…(),😂🤣🙂😅😏🙃😭]*"
_LAUGH = re.compile(r"(?:[хh][аaхhвvпp]{2,}|[апaрp][хh][ахвпaхhvp]{1,}|[😂🤣]+|(?:x+d+|лол+|кек+|lmao|rofl|ахах+))" + _END, re.I)
_REACTION = re.compile(
    r"(?:ага+|угу+|ок(?:ей)?|okay|ясно|понятно|поняв|поняла|понял|зрозумів|зрозуміла|"
    r"ого+|йой|жесть|капець|піздець|пиздец|пхпх|хз|не знаю|ну і шо|ну и что|"
    r"так і є|це точно|база|жиза|факт|буває|бывает|та ну|серйозно|серьезно|"
    r"шо|що|чо|че|чё|а ти|а ты|і шо|и что|сам такий|сам такой|"
    r"дякую|спасибо|спс|красава|харош|молодець|молодец|👍|👌)"
    + _END, re.I)
_GREETING = re.compile(
    r"(?:привіт|привет|прив|ку|куку|хай|hello|hi|hej|cześć|здоров|здаров|здарова|"
    r"добрий день|добрый день|як справи|как дела|що робиш|что делаешь)"
    + _END, re.I)
_BANTER = re.compile(
    r"(?:(?:ну\s+|ой\s+|ля\s+|бля\s+|ахах\s+)?(?:ти|ты)\s+(?:такий\s+|такой\s+|ще\s+|ещё\s+|просто\s+|реально\s+)?)?"
    r"(?:гандон|гондон|клоун|душнила|дурень|дурак|лох|тупий|тупой|засранець|засранец|"
    r"довбень|ідіот|идиот|дебіл|дебил|балбес|мудило|сволоч(?:ь)?|падлюка|"
    r"дурко|засранка|тупиця|тупица)(?:\s+(?:бот|небулла|небула))?"
    + _END, re.I)

def conversational_intent(question):
    """Known social acts only; never classify a full request just for a keyword."""
    text = " ".join(question.strip().split()).casefold()
    if not text or len(text) > 160:
        return None
    if _LAUGH.fullmatch(text):
        return "laughter"
    if _BANTER.fullmatch(text):
        return "banter"
    if _GREETING.fullmatch(text):
        return "greeting"
    if _REACTION.fullmatch(text):
        return "reaction"
    return None

SOCIAL_STYLE = (
    "Розмовляй як свій у Telegram, а не як служба підтримки: коротко, невимушено, "
    "розумій рофл, іронію, суржик, сміх і грубі слова за контекстом. "
    "На побутове повідомлення краще одна жива репліка, ніж пояснення очевидного; "
    "не повторюй слова людини, не моралізуй, не пропонуй допомогу без запиту. "
    "Можна розмовні «ну», «та», «шо», «ага», дужку або емодзі, але не в кожній репліці. "
    "Дружній підкол і самоіронія доречні; на реальну агресію реагуй спокійно, "
    "не принижуй людей, не погрожуй покаранням і не приписуй собі прав чи дій. "
    "Не вигадуй подій, учасників, власний людський досвід. Серйозні питання не перетворюй на жарти."
)

_INTENT_RULES = {
    "laughter": "Людина сміється або підтримує жарт. Підхопи настрій короткою реплікою, не розшифровуй її сміх і не став питання без потреби.",
    "banter": "Підкол може бути звернений до тебе. Реагуй легко й самоіронічно, якщо контекст дружній; інакше коротко й спокійно познач межу. Не відповідай образою і не вдавай модераційну дію.",
    "greeting": "Звичайне привітання або коротке побутове питання. Відповідай природно, без представлення чи переліку можливостей.",
    "reaction": "Прийми коротку реакцію на найближчу репліку. Не повторюй стару тему, якщо діалог уже завершився; не допитуй співрозмовника.",
}

def social_style(intent):
    return SOCIAL_STYLE + (" " + _INTENT_RULES[intent] if intent in _INTENT_RULES else "")

def casual_temperature(simple, local=False):
    """Only call for providers that already support temperature."""
    return (0.55 if simple else 0.1) if local else (0.65 if simple else 0.2)
