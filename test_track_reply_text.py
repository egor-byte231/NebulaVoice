"""Offline checks for reply routing, without Telegram or external lyrics APIs."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

source=ast.parse(Path(__file__).with_name('nebulla_recognition.py').read_text())
node=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='recognition_input')
ns={}
exec(compile(ast.Module(body=[node],type_ignores=[]),'<recognition_input>','exec'),ns)
recognition_input=ns['recognition_input']


def reply(**fields):
    defaults=dict(audio=None,voice=None,video=None,video_note=None,document=None,text=None,caption=None)
    defaults.update(fields)
    return SimpleNamespace(**defaults)


class TrackReplyTests(unittest.TestCase):
    def test_text_reply(self):
        self.assertEqual(recognition_input('',reply(text='  рядок пісні  ')),('рядок пісні',None))

    def test_caption_without_recognizable_media(self):
        self.assertEqual(recognition_input(None,reply(caption='Назва пісні')),('Назва пісні',None))

    def test_explicit_query_wins(self):
        self.assertEqual(recognition_input(' явний запит ',reply(text='інше',audio=object())),('явний запит',None))

    def test_media_precedence_and_documents(self):
        for field in ('audio','voice','video','video_note'):
            media=object()
            self.assertEqual(recognition_input('',reply(**{field:media},caption='текст')),('',media))
        doc=SimpleNamespace(mime_type='audio/mp3')
        self.assertEqual(recognition_input('',reply(document=doc,caption='текст')),('',doc))

    def test_missing_and_non_media(self):
        self.assertEqual(recognition_input('',None),('',None))
        self.assertEqual(recognition_input('',reply(document=SimpleNamespace(mime_type='application/pdf'))),('',None))

    def test_handler_uses_helper(self):
        handler=next(n for n in ast.walk(source) if isinstance(n,ast.AsyncFunctionDef) and n.name=='recognition')
        calls=[n.func.id for n in ast.walk(handler) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)]
        self.assertIn('recognition_input',calls)
        self.assertIn('lyric_search',calls)
        self.assertIn('audio_search',calls)
