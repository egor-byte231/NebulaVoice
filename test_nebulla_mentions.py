import unittest
from types import SimpleNamespace as Obj
from nebulla_mentions import (collect_mentions, mention_prompt, without_mention_words,
    nominated_person, protect_nomination_answer, whole_person_mention)

def mention(text,label,kind='text_mention',**kwargs):
    start=text.index(label)
    units=lambda s:len(s.encode('utf-16-le'))//2
    return Obj(type=kind,offset=units(text[:start]),length=units(label),**kwargs)
def msg(text,*entities):
    return Obj(text=text,entities=list(entities))

class MentionTests(unittest.TestCase):
    def test_screenshot_name_is_person_not_admin(self):
        text='амінка🫶'
        current=collect_mentions(msg(text,mention(text,'амінка',user=Obj(id=441,is_bot=False))),999)
        self.assertEqual(current,[{'нік':'амінка','тип':'людина'}])
        prompt=mention_prompt(current)
        self.assertIn('амінка',prompt)
        self.assertIn('людина',prompt)
        self.assertNotIn('441',prompt)
        original='Хто з чату міг би вести власне шоу?'
        label=nominated_person(text,original,current)
        self.assertEqual(label,'амінка')
        bad='О, адмінка! Тоді шоу буде з елементами цензури та бан-хаммером'
        self.assertIn('«амінка»',protect_nomination_answer(bad,label,original))
        self.assertNotIn('адмінка',protect_nomination_answer(bad,label,original))
        good='Амінка? Цікаво, яке шоу вийшло б 😄'
        self.assertEqual(protect_nomination_answer(good,label,original),good)
        self.assertNotIn('бани',protect_nomination_answer('амінка? Тоді будуть бани!',label,original))
    def test_utf16_and_clickable_user_link(self):
        text='🫶 амінка та інші'
        entity=mention(text,'амінка','text_link',url='tg://user?id=54321')
        current=collect_mentions(msg(text,entity),999)
        self.assertEqual(current[0]['нік'],'амінка')
        self.assertNotIn('амінка',without_mention_words(text,current))
        self.assertNotIn('54321',mention_prompt(current))
        self.assertIsNone(whole_person_mention(text,current))
    def test_no_arbitrary_links_or_self_mentions(self):
        text='амінка'
        for url in ('https://example.com','https://t.me/example','tg://user?id=999','tg://user?id=incorrect'):
            self.assertEqual(collect_mentions(msg(text,mention(text,text,'text_link',url=url)),999),[])
        for user in (Obj(id=999,is_bot=True),Obj(id=999,is_bot=False),Obj(id=123,is_bot=True)):
            self.assertEqual(collect_mentions(msg(text,mention(text,text,user=user)),999),[])
    def test_multiple_names_and_username(self):
        text='@amina та @dasha'
        current=collect_mentions(msg(text,mention(text,'@amina','mention'),mention(text,'@dasha','mention')),999)
        self.assertEqual([x['нік'] for x in current],['@amina','@dasha'])
        self.assertIsNone(whole_person_mention(text,current))
        self.assertEqual(collect_mentions(msg('@Nebulavcbot',mention('@Nebulavcbot','@Nebulavcbot','mention')),999),[])
    def test_no_entities_no_inference(self):
        self.assertEqual(collect_mentions(msg('амінка')),[])
        self.assertEqual(mention_prompt([]),'')
