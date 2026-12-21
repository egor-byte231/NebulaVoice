import unittest
import asyncio
from nebulla_text_diagnostics import (
    classify_error, response_error_label, catalog_match, probe_payload, extra_cooldown,
    DiagnosticProgress, diagnostic_progress_updates
)


class ErrorTests(unittest.IsolatedAsyncioTestCase):
    def test_fixed_labels_never_echo_error_body(self):
        secret='sk-secret-do-not-disclose'
        self.assertIn('GitHub', classify_error(403, '{"error":{"message":"GitHub verification required","secret":"'+secret+'"}}'))
        self.assertNotIn(secret, classify_error(403, secret))
        self.assertIn('upstream', classify_error(503, '{"error":{"code":"routing_failed"}}'))
        self.assertIn('модель', classify_error(404, '{"error":{"code":"model_not_available"}}'))
        self.assertIn('доступ заборонено', classify_error(403, 'unexpected content: '+secret))
        self.assertIn('параметрів', classify_error(400, '{"error":"unsupported parameter reasoning_effort"}'))

    def test_catalog_match_does_not_choose_paid_id(self):
        model='z-ai/glm-5.3-flash:free'
        self.assertIn('точний ID знайдено', catalog_match({model},model))
        self.assertIn('не перевірено ціни', catalog_match({'z-ai/glm-5.3-flash-free'},model))
        self.assertIn('немає', catalog_match({'z-ai/glm-5.3-flash'},model))

    def test_real_probe_is_synthetic_and_keeps_model(self):
        p=probe_payload('deepseek/deepseek-v4-flash:free',True)
        self.assertEqual(p['model'],'deepseek/deepseek-v4-flash:free')
        self.assertEqual(p['messages'],[{'role':'user','content':'Reply with only OK.'}])
        self.assertEqual(p['max_tokens'],256)
        self.assertEqual(p['reasoning_effort'],'low')
        self.assertNotIn('reasoning_effort',probe_payload('test'))

    def test_backoff(self):
        self.assertEqual(extra_cooldown(180,1),180)
        self.assertEqual(extra_cooldown(180,2),360)
        self.assertEqual(extra_cooldown(300,100),3600)

    async def test_response_body_read_once(self):
        class Content:
            calls=0
            async def read(self,n):
                self.calls+=1
                return b'{"error":{"code":"model_not_found","key":"sk-private"}}'
        class Response:
            status=404
            content=Content()
        r=Response()
        first=await response_error_label(r)
        self.assertEqual(first,await response_error_label(r))
        self.assertEqual(r.content.calls,1)
        self.assertNotIn('sk-private',first)


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    def test_progress_counts_and_current_stage(self):
        now=[0]
        progress=DiagnosticProgress(['DeepSeek','GLM','Claude','MiMo','Other'],clock=lambda:now[0])
        progress.set('DeepSeek','ok','HTTP 200 · 2.0 с')
        progress.set('GLM','active','очікування ліміту частоти')
        progress.set('Claude','skipped','спільний ключ або квота')
        now[0]=65
        initial=progress.render()
        self.assertIn('40% · 2/5',initial)
        self.assertIn('01:05',initial)
        self.assertIn('🔄 GLM — очікування ліміту частоти',initial)
        self.assertIn('✅ DeepSeek',initial)
        progress.fail_unfinished(['GLM','MiMo','Other'])
        final=progress.render(finished=True)
        self.assertIn('100% · 5/5',final)
        self.assertIn('Успішно: 1 · Помилки: 3 · Пропущено: 1',final)

    async def test_heartbeat_survives_failed_telegram_edit(self):
        progress=DiagnosticProgress(['A','B'])
        stop=asyncio.Event()
        frames=[]
        async def edit(body):
            frames.append(body)
            if len(frames)==1:
                raise RuntimeError('Telegram error')
            stop.set()
        await asyncio.wait_for(diagnostic_progress_updates(progress,edit,stop,interval=0.005),1)
        self.assertEqual(len(frames),2)
        self.assertIn('0/2',frames[-1])

    def test_no_models_and_catalog_only(self):
        self.assertIn('100% · 0/0',DiagnosticProgress([]).render(finished=True))
        p=DiagnosticProgress(['Routeway'])
        p.set('Routeway','catalog','лише каталог')
        self.assertIn('Лише каталог: 1',p.render(finished=True))


if __name__=='__main__':
    unittest.main()
