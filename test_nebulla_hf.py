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
        session.get.side_effect=[reply({}),reply({'subdomain':'lightricks-ltx-2-3'}),reply({'named_endpoints':{'/generate_video':{'parameters':[{}]*8}}})]
        with patch.dict(hf.os.environ,HF_TOKEN='hf_fake'):
            url,_=await hf.endpoint(session)
        self.assertTrue(url.endswith('/gradio_api/call/generate_video'))
        self.assertEqual(session.get.call_args.kwargs['headers'],{'X-HF-Authorization':'Bearer hf_fake'})
        session.post.assert_not_called()
        self.assertNotIn('headers',session.get.call_args_list[1].kwargs)

    async def test_unavailable_ltx_does_not_block_wan(self):
        async def info(session,url,label,headers=None):
            if 'whoami' in url: return {}
            if hf.SPACE in url: return {'runtime':{'stage':'RUNTIME_ERROR'}}
            if hf.WAN in url: return {'host':'https://zerogpu-aoti-wan2-2-fp8da-aoti-faster.hf.space'}
            return {'named_endpoints':{'/generate_video':{}}}
        with patch.object(hf,'get_info',info),patch.dict(hf.os.environ,HF_TOKEN='hf_fake'):
            text=await hf.report(None)
            self.assertIn('RUNTIME_ERROR',text)
            self.assertIn('Wan — ✅',text)

    def test_wan_path(self):
        for path in ['/tmp/gradio/abc/out.mp4','/tmp/../secret.mp4','https://other.invalid/out.mp4']:
            raw=b'event: complete\ndata: '+json.dumps([{'video':{'path':path}},42]).encode()
            if 'abc' in path: self.assertEqual(hf.decode_sse(raw,True),path)
            else:
                with self.assertRaises(hf.Problem): hf.decode_sse(raw,True)

    async def test_wan_roundtrip(self):
        from unittest.mock import Mock
        def reply(data=None,body=b''):
            r=Mock(status=200)
            r.__aenter__=AsyncMock(return_value=r)
            r.__aexit__=AsyncMock(return_value=False)
            r.json=AsyncMock(return_value=data)
            async def chunks(size):
                yield body
            r.content.iter_chunked=chunks
            return r
        s=Mock()
        s.post.side_effect=[reply(['/tmp/gradio/abc/photo.jpg']),reply({'event_id':'xyz'})]
        s.get.side_effect=[reply(body=b'event: complete\ndata: [{"video":{"path":"/tmp/gradio/abc/out.mp4"}},42]'),reply(body=b'0000ftypabcd')]
        url='https://example.invalid/gradio_api/call/generate_video'
        self.assertEqual(await hf.generate(s,url,{},b'image','test'),b'0000ftypabcd')
        self.assertEqual(s.post.call_args.kwargs['json']['data'][4],5)
        self.assertTrue(s.get.call_args.args[0].endswith('/gradio_api/file=/tmp/gradio/abc/out.mp4'))

        s=Mock()
        s.post.side_effect=[reply(['/tmp/gradio/abc/photo.jpg']),reply({'event_id':'xyz'})]
        s.get.side_effect=[reply(body=b'event: complete\ndata: [{"video":{"path":"/tmp/gradio/abc/out.mp4"}},42]'),reply(body=b'0000ftypabcd')]
        url='https://lightricks-ltx-2-3.hf.space/gradio_api/call/generate_video'
        self.assertEqual(await hf.generate(s,url,{},b'image','test'),b'0000ftypabcd')
        self.assertEqual(s.post.call_args.kwargs['json']['data'][1:],['test',5,False,42,True,1024,1024])
        self.assertTrue(s.get.call_args.args[0].endswith('/gradio_api/file=/tmp/gradio/abc/out.mp4'))

    async def test_video_priority(self):
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)),patch.dict(hf.os.environ,OWNER_ID='42'):
            source=hf.backup('hit',b'\xff\xd8\xffjpeg')
            img=hf.activate_photo('hit',source)
            self.assertEqual(img.read_bytes(),source.read_bytes())
            bot=AsyncMock()
            await hf.send_event(bot,-1,42,'hit')
            bot.send_photo.assert_awaited_once()
            img.with_suffix('.mp4').write_bytes(b'video')
            await hf.send_event(bot,-1,42,'hit')
            bot.send_animation.assert_awaited_once()
            bot.send_photo.assert_awaited_once()
            bot.send_animation.side_effect=FileNotFoundError()
            await hf.send_event(bot,-1,42,'hit')
            self.assertEqual(bot.send_photo.await_count,2)
            self.assertIsNone(await hf.send_event(bot,-1,12,'hit'))
            self.assertEqual(bot.send_animation.await_count,2)

    async def test_pair(self):
        dp=Obj(message=Obj(register=lambda *args:None),callback_query=Obj(register=lambda fn,*a:setattr(self,'decide',fn)))
        hf.register(dp,42)
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)):
            src=hf.backup('hit',b'\xff\xd8\xffjpeg')
            folder=Path(d)/'drafts'
            folder.mkdir()
            ref='hit-'+'c'*16
            video=folder/(ref+'.mp4')
            video.write_bytes(b'test video')
            hf.os.link(src,video.with_suffix('.jpg'))
            q=Obj(data='hfskin:yes:'+ref,from_user=Obj(id=42),message=Obj(chat=Obj(id=42),edit_caption=AsyncMock()),answer=AsyncMock())
            await self.decide(q)
            self.assertEqual(hf.fallback('hit').read_bytes(),src.read_bytes())
            self.assertEqual((Path(d)/'wrath/hit.mp4').read_bytes(),b'test video')

    async def test_progress(self):
        status=AsyncMock()
        val=await hf.track(status,asyncio.sleep(0,result=5),"VPS",[42])
        self.assertEqual(val,5)
        self.assertIn("42%",status.edit_text.call_args.args[0])

    def owner_handler(self):
        dp=Obj(message=Obj(register=lambda fn,*a:setattr(self,'handle',fn)),callback_query=Obj(register=lambda *a:None))
        hf.register(dp,42)
        self.msg=Obj(chat=Obj(id=42),from_user=Obj(id=42),reply_to_message=Obj(photo=[Obj(file_size=12)]),
                     answer=AsyncMock(),bot=AsyncMock())

    async def test_missing_prompt_no_request(self):
        self.owner_handler()
        with patch.object(hf,'endpoint') as endpoint:
            for cmd in ('animate','animatewan'):
                for args in ('hit','hit  \n ',None,'unknown abc'):
                    await self.handle(self.msg,Obj(command=cmd,args=args))
                    self.assertIn('/'+cmd+' hit ',self.msg.answer.call_args.args[0])
            self.msg.bot.download.assert_not_awaited()
            endpoint.assert_not_awaited()

    async def test_prompt_passed_without_rewriting(self):
        self.owner_handler()
        import io
        prompt='Демон Б’Є по щиту!  Two sparks.\nCamera stays still.'
        self.msg.bot.download.return_value=io.BytesIO(b'\xff\xd8\xfftest')
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)),patch.object(hf,'endpoint',return_value=('url',{})),patch.object(hf,'generate',side_effect=hf.Problem('stop')) as generate,patch.object(hf.shutil,'which',return_value='ffmpeg'):
            for cmd in ('animate','animatewan'):
                await self.handle(self.msg,Obj(command=cmd,args='HiT  '+prompt))
                self.assertEqual(generate.await_args.args[-1],prompt)
            self.assertEqual(generate.await_count,2)

    async def test_parallel_slots_and_encoder(self):
        import io
        self.owner_handler()
        self.msg.bot.download.return_value=io.BytesIO(b'\xff\xd8\xffimage')
        ready,release=asyncio.Event(),asyncio.Event()
        started=[]
        encoders=[]
        async def generate(*args):
            started.append(args[-1])
            if len(started)==3:
                ready.set()
            await release.wait()
            return args[-1].encode()
        async def convert(src,out,*args):
            encoders.append(1)
            await asyncio.sleep(.02)
            out.write_bytes(src.read_bytes()+bytes([len(encoders)]))
            encoders.pop()
        def run(key,cmd='animatewan'):
            return self.handle(self.msg,Obj(command=cmd,args=key+' '+key))
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)),patch.object(hf,'endpoint',return_value=('url',{})),patch.object(hf,'generate',generate),patch.object(hf,'convert',convert),patch.object(hf.shutil,'which',return_value='ffmpeg'):
            jobs=[asyncio.create_task(run(key)) for key in ('hit','kiss','burn')]
            try:
                await asyncio.wait_for(ready.wait(),3)
                await asyncio.wait_for(run('kill','animate'),1)
                self.assertIn('3 слоти',self.msg.answer.call_args.args[0])
                self.assertEqual(len(started),3)
            finally:
                release.set()
                await asyncio.gather(*jobs)
            await run('kill','animate')
            drafts=list((Path(d)/'drafts').glob('*.mp4'))
            self.assertEqual(len(drafts),4)
            self.assertEqual(self.msg.bot.send_animation.await_count,4)
            for draft in drafts:
                self.assertEqual(draft.read_bytes(),draft.stem.split('-')[0].encode()+b'\x01')
                self.assertTrue(draft.with_suffix('.jpg').exists())

    def test_space_details(self):
        for value in ('GPU quota exceeded. Retry in 02:15',{'error':{'message':'Retry in 02:15'}}):
            raw=b'event:error\r\ndata: '+json.dumps(value).encode()+b'\r\n\r\n'
            with self.assertRaisesRegex(hf.Problem,'Retry in 02:15'):
                hf.decode_sse(raw,True)
        with self.assertRaisesRegex(hf.Problem,'не надав опису'):
            hf.decode_sse(b'event: error\ndata: null\n\n',True)

    def test_hide_secrets(self):
        raw=b'{"error":"GPU busy hf_secret https://example.com/private?sig=abc Bearer privateKey token=hidden","trace":"stack"}'
        self.assertEqual(hf.error_detail(raw),'GPU busy [приховано] [посилання] [приховано] [приховано]')
        self.assertEqual(hf.error_detail(b'<html>502</html>'),'')
        self.assertLessEqual(len(hf.error_detail(b'x'*9000)),600)

    async def test_http_details(self):
        r=AsyncMock()
        r.status=429
        r.content.readexactly.side_effect=asyncio.IncompleteReadError(b'{"detail":"Try again in 39s"}',8192)
        with self.assertRaises(hf.Problem) as seen:
            await hf.check_response(r,'Wan')
        self.assertIn('Wan · HTTP 429',str(seen.exception))
        self.assertIn('Try again in 39s',str(seen.exception))

    def test_only_session_videos_removed(self):
        import cleanup_hf_session as clean
        import os
        with tempfile.TemporaryDirectory() as d,patch.object(hf,'ROOT',Path(d)):
            src=hf.backup('hit',b'\xff\xd8\xffimage')
            photo=hf.activate_photo('hit',src)
            drafts=hf.ROOT/'drafts'
            drafts.mkdir()
            recent=photo.with_suffix('.mp4')
            draft=drafts/('hit-'+'a'*16+'.mp4')
            old=drafts/('hit-'+'b'*16+'.mp4')
            later=drafts/('hit-'+'c'*16+'.mp4')
            unrelated=drafts/('hit-'+'d'*16+'.mp4')
            for path,mtime in [(recent,clean.START),(draft,clean.END-1),(old,clean.START-1),(later,clean.END),(unrelated,clean.START)]:
                path.write_bytes(b'video')
                os.utime(path,(mtime,mtime))
                if path not in (recent,unrelated):
                    os.link(src,path.with_suffix('.jpg'))
            symlink=drafts/('hit-'+'e'*16+'.mp4')
            symlink.symlink_to(unrelated)
            with patch('builtins.print'):
                clean.cleanup(hf.ROOT)
                self.assertTrue(recent.exists() and draft.exists())
                clean.cleanup(hf.ROOT,True)
                clean.cleanup(hf.ROOT,True)
            self.assertFalse(recent.exists() or draft.exists())
            for path in (old,later,unrelated,symlink,src,photo,draft.with_suffix('.jpg')):
                self.assertTrue(path.exists())
