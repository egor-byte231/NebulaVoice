"""Recognize explicit transcription toggles, never inferred changes from context."""
import re

_ON = {'увімкни', 'увімкнути', 'ввімкни', 'ввімкнути', 'включи', 'включити',
       'включить', 'підключи', 'enable'}
_OFF = {'вимкни', 'вимкнути', 'виключи', 'виключити', 'відключи', 'відключити',
        'выключи', 'выключить', 'отключи', 'отключить', 'disable'}
_VOICE = r'(?:голосових|голосовых|голосові|голосовые|голосовух|голосовок|гс|войсів|войсов|voice)(?: повідомлень| сообщений| повідомлення| сообщения)?'
_CIRCLE = r'(?:(?:відео|видео)?круж(?:ечків|ків|ечки|ки|очков|ков|очки|ечок|ок)|відеоповідомлень|видеосообщений|circles?)'
_NOUN = r'(?:транскри(?:пц|піц|бц|пс|ц)(?:ію|ія|ию|ия)|розшифровку|расшифровку|розпізнавання мовлення|распознавание речи|transcription)'
_PLACE = r'(?:у|в|для) (?:(?:цьому|цього|цій|цієї|этом|этого|этой) )?(?:чаті|чате|чату|чата|групі|групи|группе|группы)'
_TARGET = re.compile(rf'({_VOICE}|{_CIRCLE})(?: (?:і|й|та|и|and) ({_VOICE}|{_CIRCLE}))?')


def transcription_toggle(text):
    if len(text) > 250 or '\n' in text:
        return None
    text = ' '.join(text.casefold().split()).rstrip('.! ')
    text = re.sub(r'^(?:небулла|небула|nebulla|nebula|@nebulavcbot)[,:! —-]+', '', text)
    text = re.sub(r'^(?:будь ласка|пожалуйста)[, ]+', '', text)
    text = re.sub(r'[, ]+(?:будь ласка|пожалуйста)$', '', text)
    verb, _, rest = text.partition(' ')
    if verb not in _ON and verb not in _OFF:
        return None
    value = 'on' if verb in _ON else 'off'
    rest = re.sub(rf'^{_PLACE} | {_PLACE}$', '', rest)
    match = re.fullmatch(rf'(?:(?:автоматичну|автоматическую|авто) ?)?{_NOUN}(?: (.+))?', rest)
    if not match:
        return None
    target = match[1]
    if not target:
        return {'voice': value, 'circle': value}
    target = re.sub(r'^(?:(?:лише|тільки|только) )?(?:для )?', '', target)
    kinds = _TARGET.fullmatch(target)
    if not kinds:
        return None
    return {'voice' if re.fullmatch(_VOICE, kind) else 'circle': value
            for kind in kinds.groups() if kind}
