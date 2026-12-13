import asyncio
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('carrdorder', Path(__file__).resolve().parents[1] / 'cogs/carrdorder.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CarrdPricingTests(unittest.TestCase):
    def test_prices_and_recurring_hosting(self):
        async def check():
            modal = module.CarrdOrderModal()
            for tier, price in [('free', '$0.00'), ('pro lite', '$2.25'), ('pro standard', '$4.75'), ('pro plus', '$12.25')]:
                for hosting in ('client', 'viluna'):
                    violations, costs, review = modal._check_tier_compatibility(tier, 1, hosting, [])
                    self.assertFalse(violations)
                    self.assertFalse(review)
                    total = modal._calculate_total_cost(tier, costs)
                    self.assertIn('one-time design total: ' + price, total)
                    self.assertEqual('$2/month' in total, hosting == 'viluna' and tier != 'pro plus')
            issues, costs, review = modal._check_tier_compatibility('free', 2, 'client', ['custom code', 'attribution removal'])
            self.assertTrue(review)
            self.assertEqual(len(issues), 4)
            self.assertEqual(costs, [])
            _, costs, _ = modal._check_tier_compatibility('pro standard', 1, 'viluna', ['additional revision'])
            total = modal._calculate_total_cost('pro standard', costs)
            self.assertIn('$5.75', total)
            self.assertIn('$2/month', total)
        asyncio.run(check())

    def test_tier_names(self):
        self.assertEqual(module.normalize_carrd_tier('Pro-Standard'), 'pro standard')
        self.assertEqual(module.normalize_carrd_tier('PLUS'), 'pro plus')
        self.assertNotIn('custom', module.CARRD_TIERS)
        self.assertNotIn('premium', module.CARRD_TIERS)


if __name__ == '__main__':
    unittest.main()
