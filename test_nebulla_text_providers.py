from nebulla_text_diagnostics import extra_cooldown
import ast
from pathlib import Path
import unittest

from nebulla_text_providers import (
    NEW_TEXT_ROUTES, NEW_ROUTE_NAMES, new_text_config, user_traffic_allowed,
    route_priority, provider_pace, rate_limit_routes, quota_description, LOW_REASONING_ROUTES,
    DEEPSEEK_ROUTES, generation_limits, generation_after_truncation,
    AETHER_ROUTES, live_text_timeout, route_wait_skip,
)


class FreeTextProviderTests(unittest.TestCase):
    def setUp(self):
        self.routes = {route[0]: route for route in NEW_TEXT_ROUTES}

    def test_priority_over_existing_providers(self):
        existing = [('Groq 1',), ('SenseNova',), ('Vireonix',), ('OpenRouter',)]
        active = [r for r in NEW_TEXT_ROUTES if user_traffic_allowed(r[0], {})]
        result = sorted(existing + list(reversed(active)), key=route_priority)
        self.assertEqual([r[0] for r in result[:4]], [
            'SandBase GLM 5.3 Flash', 'SilvR DeepSeek V4 Pro',
            'SandBase DeepSeek V4.1 Flash 1214', 'Vaaya DeepSeek V4 Flash',
        ])
        self.assertEqual(set(r[0] for r in result[:len(active)]),set(r[0] for r in active))
        self.assertEqual(result[len(active)][0], 'Groq 1')
        self.assertEqual(len(result), len(active) + len(existing))
        self.assertEqual(route_priority(('ModelScope DeepSeek V4 Pro',)),
                         route_priority(('SilvR DeepSeek V4 Pro',)))

    def test_aether_owner_measured_priority_and_latency(self):
        expected=['DeepSeek V4.1 Flash','GLM 5.4','MiMo 2.6 Flash','GLM 5.3 Flash','Claude Fable 5.2']
        names=['AetherComputee '+n for n in expected]
        self.assertEqual([r[0] for r in sorted(reversed(AETHER_ROUTES),key=route_priority)],names)
        self.assertEqual([live_text_timeout(n,False,20) for n in names],[12,15,18,20,20])
        self.assertIsNone(route_wait_skip(names[0],True,6))
        for n in names[1:]:
            self.assertIsNotNone(route_wait_skip(n,True,12))
            self.assertIsNotNone(route_wait_skip(n,False,5))
            self.assertIsNone(route_wait_skip(n,False,20))
        self.assertEqual(live_text_timeout(names[3],False,19),19)

    def test_deepseek_gets_bounded_reasoning_headroom(self):
        for name in DEEPSEEK_ROUTES:
            self.assertEqual(generation_limits(name, 256), (768, 1536))
            for base in (256, 512, 1024, 2048):
                initial, ceiling = generation_limits(name, base)
                self.assertGreater(initial, base)
                self.assertLessEqual(ceiling, 4096)
                limit = initial
                for _ in range(10):
                    limit = generation_after_truncation(limit, ceiling)
                self.assertEqual(limit, ceiling)
        for name in ('Groq 1', 'Vaaya Gemma 4 26B', 'Local Qwen'):
            for base in (256, 512, 1024, 2048):
                self.assertEqual(generation_limits(name, base), (base, base))
                self.assertEqual(generation_after_truncation(base, base), base)

    def test_no_keys_means_disabled(self):
        for route in NEW_TEXT_ROUTES:
            self.assertIsNone(new_text_config(route, {})[0])

    def test_free_ids_and_hosts_cannot_be_overwritten(self):
        for route in NEW_TEXT_ROUTES:
            if route[0].startswith(('ModelScope ', 'SilvR ', 'AetherComputee ')):
                continue
            key, url, model = new_text_config(route, {
                route[1]: 'test-key',
                'VAAYA_TEXT_MODEL': 'paid-model',
                'VAAYA_TEXT_URL': 'https://other.invalid',
                'SANDBASE_TEXT_MODEL': 'paid-model',
            })
            self.assertEqual(key, 'test-key')
            self.assertEqual(url, route[2])
            self.assertTrue(model.endswith(':free'))

    def test_modelscope_has_two_independent_opt_ins(self):
        route = self.routes['ModelScope DeepSeek V4 Pro']
        env = {'MODELSCOPE_API_KEY': 'token'}
        self.assertIsNone(new_text_config(route, env)[0])
        env['MODELSCOPE_FREE_PRO_ENABLED'] = '1'
        key, url, model = new_text_config(route, env)
        self.assertEqual(key, 'token')
        self.assertEqual(model, 'deepseek-ai/DeepSeek-V4-Pro')
        self.assertFalse(user_traffic_allowed(route[0], env))
        env['MODELSCOPE_USER_TRAFFIC'] = '1'
        self.assertTrue(user_traffic_allowed(route[0], env))
        self.assertTrue(user_traffic_allowed('Vaaya DeepSeek V4 Flash', {}))

    def test_silvr_requires_unfunded_free_plan_confirmation(self):
        route = self.routes['SilvR DeepSeek V4 Pro']
        env = {'SILVR_API_KEY': 'token'}
        self.assertIsNone(new_text_config(route, env)[0])
        env.update(SILVR_FREE_PLAN_CONFIRMED='1', SILVR_TEXT_MODEL='paid-alias',
                   SILVR_TEXT_URL='https://invalid.example')
        self.assertEqual(new_text_config(route, env), (
            'token', 'https://api.silvrai.net/v1/chat/completions', 'deepseek-v4-pro'))
        self.assertIn('$3.50/добу', quota_description(route[0]))
        self.assertIn(route[0], LOW_REASONING_ROUTES)

    def test_sandbase_new_model_shares_existing_key_and_cooldown(self):
        glm = 'SandBase GLM 5.3 Flash'
        flash = 'SandBase DeepSeek V4.1 Flash 1214'
        self.assertEqual(new_text_config(self.routes[flash], {'SANDBASE_API_KEY':'key'}), (
            'key', 'https://api.sandbase.ai/v1/chat/completions', 'deepseek/deepseek-v4.1-flash-1214:free'))
        self.assertEqual(provider_pace(glm), provider_pace(flash))
        self.assertEqual(set(rate_limit_routes(glm)), {glm, flash, 'SandBase DeepSeek V4.1 Flash'})
        self.assertEqual(set(rate_limit_routes(flash)), {glm, flash, 'SandBase DeepSeek V4.1 Flash'})
        self.assertEqual(quota_description(glm), quota_description(flash))
        self.assertIn(flash, LOW_REASONING_ROUTES)

    def test_shared_provider_pacing_and_cooldowns(self):
        vaaya = [name for name in NEW_ROUTE_NAMES if name.startswith('Vaaya ')]
        self.assertEqual(len(vaaya), 4)
        self.assertEqual({provider_pace(n) for n in vaaya}, {('Vaaya', 2.1)})
        for name in vaaya:
            self.assertEqual(set(rate_limit_routes(name)), set(vaaya))
        self.assertEqual(rate_limit_routes('Groq 1'), ['Groq 1'])
        self.assertGreaterEqual(provider_pace('SandBase GLM 5.3 Flash')[1], 3)
        self.assertIn('спільно', quota_description(vaaya[0]))

    def test_production_failure_handler_falls_back_on_shared_limits(self):
        # Execute the actual handler in isolation, avoiding startup, bot
        # credentials, and external calls.
        main = ast.parse(Path(__file__).with_name('main.py').read_text())
        handler = next(node for node in main.body if isinstance(node, ast.FunctionDef)
                       and node.name == 'text_api_failure')
        blocks = []
        ns = {'text_api_health': {}, 'block': lambda name, seconds: blocks.append((name, seconds)),
              'rate_limit_routes': rate_limit_routes, 'text_retry_delay': lambda headers: 41,
              'NEW_ROUTE_NAMES': NEW_ROUTE_NAMES, 'extra_cooldown': extra_cooldown, 'text_set_verified': lambda *a: None}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), '<handler>', 'exec'), ns)
        fail = ns['text_api_failure']
        fail('SandBase GLM 5.3 Flash', 429)
        self.assertEqual(set(blocks), {
            ('text:SandBase GLM 5.3 Flash', 41), ('text:SandBase DeepSeek V4.1 Flash 1214', 41), ('text:SandBase DeepSeek V4.1 Flash', 41)})
        blocks.clear()
        fail('SilvR DeepSeek V4 Pro', 402)
        self.assertEqual(blocks, [('text:SilvR DeepSeek V4 Pro', 1800)])
        blocks.clear()
        fail('SilvR DeepSeek V4 Pro', 503)
        self.assertEqual(blocks, [('text:SilvR DeepSeek V4 Pro', 240)])

    def test_routes_are_unique_and_fit_telegram_callback(self):
        self.assertEqual(len(NEW_ROUTE_NAMES), len(NEW_TEXT_ROUTES))
        for name in NEW_ROUTE_NAMES:
            self.assertLessEqual(len(('owner:testpick:text:' + name).encode()), 64)


if __name__ == '__main__':
    unittest.main()
