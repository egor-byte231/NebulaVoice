import os
import unittest
from unittest.mock import patch

from nebulla_text_providers import (
    NEW_TEXT_ROUTES, NEW_ROUTE_NAMES, new_text_config, user_traffic_allowed,
    route_priority, provider_pace, rate_limit_routes, quota_description,
)


class FreeTextProviderTests(unittest.TestCase):
    def setUp(self):
        self.routes = {route[0]: route for route in NEW_TEXT_ROUTES}

    def test_priority_over_existing_providers(self):
        existing = [('Groq 1',), ('SenseNova',), ('Vireonix',), ('OpenRouter',)]
        result = sorted(existing + list(reversed(NEW_TEXT_ROUTES)), key=route_priority)
        self.assertEqual([r[0] for r in result[:3]], [
            'SandBase GLM 5.3 Flash', 'ModelScope DeepSeek V4 Pro',
            'Vaaya DeepSeek V4 Flash',
        ])
        self.assertEqual(result[3][0], 'Groq 1')
        self.assertEqual(len(result), len(NEW_TEXT_ROUTES) + len(existing))

    def test_no_keys_means_disabled(self):
        for route in NEW_TEXT_ROUTES:
            self.assertIsNone(new_text_config(route, {})[0])

    def test_free_ids_and_hosts_cannot_be_overwritten(self):
        for route in NEW_TEXT_ROUTES:
            if route[0].startswith('ModelScope '):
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

    def test_shared_provider_pacing_and_cooldowns(self):
        vaaya = [name for name in NEW_ROUTE_NAMES if name.startswith('Vaaya ')]
        self.assertEqual(len(vaaya), 4)
        self.assertEqual({provider_pace(n) for n in vaaya}, {('Vaaya', 2.1)})
        for name in vaaya:
            self.assertEqual(set(rate_limit_routes(name)), set(vaaya))
        self.assertEqual(rate_limit_routes('Groq 1'), ['Groq 1'])
        self.assertGreaterEqual(provider_pace('SandBase GLM 5.3 Flash')[1], 3)
        self.assertIn('спільно', quota_description(vaaya[0]))

    def test_routes_are_unique_and_fit_telegram_callback(self):
        self.assertEqual(len(NEW_ROUTE_NAMES), len(NEW_TEXT_ROUTES))
        for name in NEW_ROUTE_NAMES:
            self.assertLessEqual(len(('owner:testpick:text:' + name).encode()), 64)


if __name__ == '__main__':
    unittest.main()
