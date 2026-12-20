from nebulla_text_diagnostics import extra_cooldown
import ast
import json
import unittest
from pathlib import Path
from nebulla_text_stats import model_stats, model_pairs, page_selection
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

    def test_page_selection(self):
        self.assertEqual(page_selection('owner:ai', 26), (0, 4, None))
        self.assertEqual(page_selection('owner:ai:0:3', 26), (0, 4, 3))
        self.assertEqual(page_selection('owner:ai:0:9', 26), (0, 4, None))
        self.assertEqual(page_selection('owner:ai:99:25', 26), (3, 4, 25))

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
