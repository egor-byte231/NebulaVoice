import unittest, base64, json, tempfile, asyncio, subprocess
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as Obj
from pathlib import Path
import nebulla_hf as hf

class Tests(unittest.IsolatedAsyncioTestCase):
    def test_sse(self):
        mp4=b'0000ftypabcd'
        data=json.dumps([{'video':{'url':'data:video/mp4;base64,'+base64.b64encode(mp4).decode()}}]).encode()
        self.assertEqual(hf.decode_sse(b'event: heartbeat\n\nevent: complete\ndata: '+data+b'\n\n'),mp4)
        with self.assertRaises(hf.Problem): hf.decode_sse(b'event: error\ndata: quota')
        for s in [401,403,429,502]:
            with self.assertRaises(hf.Problem): hf.check(s)

    async def test_decision(self):
        dp=Obj(message=Obj(register=lambda *args:None),callback_query=Obj(register=lambda fn,*a:setattr(self,'decide',fn)))
        hf.register(dp,42)
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)):
            folder=Path(d)/'drafts'
            folder.mkdir()
            ref='hit-'+'a'*16
            draft=folder/(ref+'.mp4')
            draft.write_bytes(b'video')
            q=Obj(data='hfskin:yes:'+ref,from_user=Obj(id=12),message=Obj(chat=Obj(id=42),edit_caption=AsyncMock()),answer=AsyncMock())
            await self.decide(q)
            self.assertTrue(draft.exists())
            q.from_user.id=42
            await self.decide(q)
            await self.decide(q)
            self.assertEqual((Path(d)/'wrath/hit.mp4').read_bytes(),b'video')
            draft.write_bytes(b'new')
            q.data='hfskin:no:'+ref
            await self.decide(q)
            self.assertFalse(draft.exists())
            self.assertEqual((Path(d)/'wrath/hit.mp4').read_bytes(),b'video')

    async def test_check_only(self):
        def reply(data):
            r=AsyncMock()
            r.status=200
            r.json.return_value=data
            r.__aenter__.return_value=r
            return r
        from unittest.mock import Mock
        session=Mock()
        session.get.side_effect=[reply({}),reply({'subdomain':'shaundeooo-ltx-2-3-fast'}),reply({'named_endpoints':{'/generate':{}}})]
        with patch.dict(hf.os.environ,HF_TOKEN='hf_fake'):
            url,_=await hf.endpoint(session)
        self.assertTrue(url.endswith('/gradio_api/call/generate'))
        session.post.assert_not_called()
        self.assertNotIn('headers',session.get.call_args_list[1].kwargs)
