from nebulla_text_diagnostics import extra_cooldown
import ast
import json
import unittest
from pathlib import Path
from nebulla_text_stats import model_stats, model_pairs, page_selection, quota_summary
from nebulla_text_providers import NEW_TEXT_ROUTES, NEW_ROUTE_NAMES, rate_limit_routes, live_text_timeout, NEW_TEXT_BUDGET_SIMPLE


class TextStatsTest(unittest.TestCase):
    def setUp(self):
        self.names = [r[0] for r in NEW_TEXT_ROUTES]
        self.glm, self.silvr, self.flash, self.vaaya = self.names[:4]
        self.rows = model_stats(
            NEW_TEXT_ROUTES + [('Groq 1', 'KEY', 'https://test.invalid', 'gpt')],
            {self.glm: (100, 4), self.flash: (20, 2), self.vaaya: (50, 1)},
            {self.glm: (2, 1, 2000), self.flash: (0, 2, 0)},
            {self.glm: 'HTTP 404'},
            lambda r: ('SECRET', r[2], r[3]) if r[0] != self.silvr else (None, r[2], r[3]),
            lambda n: 130 if n == 'text:' + self.glm else 0,
            lambda n: n != self.names[4], 100, '0/1')
        self.by_name = {r['name']: r for r in self.rows}

    def test_order_and_secret_exclusion(self):
        self.assertEqual([r['name'] for r in self.rows[:len(NEW_TEXT_ROUTES)]], self.names)
        self.assertEqual(self.rows[-1]['name'], 'Local Qwen')
        self.assertNotIn('SECRET', json.dumps(self.rows))
        self.assertNotIn('https://', json.dumps(self.rows))

    def test_usage_and_failure(self):
        glm = self.by_name[self.glm]
        self.assertEqual((glm['state'], glm['cooldown'], glm['attempts'], glm['tokens']), ('paused', 30, 4, 100))
        self.assertEqual((glm['rate'], glm['latency'], glm['last']), (66.7, 1000, 'HTTP 404'))
        self.assertIn('6', glm['shared'])
        self.assertEqual(self.by_name[self.flash]['rate'], 0)
        self.assertIsNone(self.by_name[self.flash]['latency'])
        self.assertEqual(self.by_name[self.silvr]['state'], 'disabled')
        self.assertEqual(self.by_name[self.names[4]]['state'], 'test')
        self.assertIsNone(self.by_name['Local Qwen']['errors'])
        self.assertIn(('Помилки API', '—'), model_pairs(self.by_name['Local Qwen']))

    def test_two_priorities_in_details(self):
        row=dict(self.by_name[self.glm],priority=12,quality_priority=5)
        pairs=model_pairs(row)
        self.assertIn(('Пріоритет звичайних запитів','12'),pairs)
        self.assertIn(('Пріоритет складних запитів','5'),pairs)

    def test_page_selection(self):
        self.assertEqual(page_selection('owner:ai', 26), (0, 4, None))
        self.assertEqual(page_selection('owner:ai:0:3', 26), (0, 4, 3))
        self.assertEqual(page_selection('owner:ai:0:9', 26), (0, 4, None))
        self.assertEqual(page_selection('owner:ai:99:25', 26), (3, 4, 25))

    def test_quota_totals_shared_unknown_and_disabled(self):
        def row(name,provider,model='m',state='configured',tokens=10):
            return dict(name=name,provider=provider,model=model,state=state,tokens=tokens,attempts=2)
        rows=[row('AetherComputee one','AetherComputee'),row('AetherComputee two','AetherComputee',state='unverified'),
              row('Vaaya one','Vaaya'),row('Vaaya two','Vaaya'),
              row('Munito DeepSeek V4.1 Flash 1017','Munito'),row('Munito Qwen4 35B-A3B','Munito',state='test'),
              row('Groq 1','Groq','openai/gpt-oss-120b'),row('Groq 2','Groq','openai/gpt-oss-120b'),
              row('Groq 1 ALLAM','Groq','allam-2-7b'),row('SandBase one','SandBase'),row('ModelScope DeepSeek','ModelScope',state='disabled'),
              dict(row('Exa','Exa'),kind='external'),row('Local Qwen','Local Qwen',state='local')]
        q=quota_summary(rows,{'limit':1_500_000,'used':1_000},{'Munito DeepSeek V4.1 Flash 1017':500},200)
        self.assertEqual(len(q['pools']),4)
        self.assertEqual(sum(p['limit'] for p in q['pools']),3_900_000)
        self.assertEqual(sum(p['used'] for p in q['pools']),1720)
        self.assertEqual([x['provider'] for x in q['unknown']],['Groq','SandBase','ModelScope'])
        self.assertEqual(q['inactive'][0]['name'],'Munito Qwen4 35B-A3B')
        self.assertEqual(next(p for p in q['pools'] if p['provider']=='Groq')['used'],20)
        self.assertNotIn('Exa',str(q))
    def test_timeout_budget(self):
        self.assertEqual(NEW_TEXT_BUDGET_SIMPLE, 12)
        self.assertEqual(live_text_timeout(self.silvr, True, 12), 6)
        self.assertEqual(live_text_timeout(self.flash, True, 2), 2)
        self.assertEqual(live_text_timeout(self.glm, False, 20), 12)
        self.assertEqual(live_text_timeout('Groq 1', True, 0), 20)

    def test_failure_handler(self):
        main = ast.parse(Path(__file__).with_name('main.py').read_text())
        handler = next(n for n in main.body if isinstance(n, ast.FunctionDef) and n.name == 'text_api_failure')
        blocks = []
        ns = {'text_api_health': {}, 'block': lambda n, t: blocks.append((n,t)),
              'rate_limit_routes': rate_limit_routes, 'NEW_ROUTE_NAMES': NEW_ROUTE_NAMES, 'extra_cooldown': extra_cooldown, 'text_set_verified': lambda *a: None}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), '<handler>', 'exec'), ns)
        ns['text_api_failure'](self.vaaya, 403, label='потрібна верифікація GitHub')
        self.assertEqual(set(blocks), {('text:'+n,900) for n in rate_limit_routes(self.vaaya)})
        blocks.clear()
        ns['text_api_failure'](self.vaaya, 403, label='доступ заборонено; точну причину API не вказав')
        self.assertEqual(blocks, [('text:'+self.vaaya,600)])
        blocks.clear()
        ns['text_api_failure'](self.silvr, 408)
        self.assertEqual(blocks, [('text:'+self.silvr,180)])
        blocks.clear()
        ns['text_api_failure'](self.glm, 404)
        self.assertEqual(blocks, [('text:'+self.glm,300)])


if __name__ == '__main__':
    unittest.main()
