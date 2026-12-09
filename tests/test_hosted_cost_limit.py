from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.family.beta_runtime import open_household
from src.family.planning_budget import PlanningLimit


class HostedCostLimitTests(TestCase):
    def test_multi_feature_holds_share_service_limit_across_families_and_restart(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        limits = (100_000,150_000,40_000)
        with open_household(root,'a'*32,live_providers=False,hosted_limits=limits) as first, \
                open_household(root,'b'*32,live_providers=False,hosted_limits=limits) as second:
            a,b = first.service.planning_budget,second.service.planning_budget
            audio = a.reserve_hosted('a'*32,'live-speech',50_000)
            a.workbench_remaining('a'*32,4,10,admit='fixture-id')
            with self.assertRaisesRegex(PlanningLimit,'HOSTED_DAILY_COST_LIMIT'):
                a.reserve_hosted('a'*32,'model',20_000)
            def reserve():
                try:
                    return bool(b.reserve_hosted('b'*32,'model',40_000))
                except PlanningLimit:
                    return False
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(lambda _: reserve(), range(2))), [False, True])
            a.settle_hosted('a'*32,audio,.01)
            b.reserve_hosted('b'*32,'model',40_000)
        with open_household(root,'a'*32,live_providers=False,hosted_limits=limits) as restored:
            with self.assertRaisesRegex(PlanningLimit,'HOSTED_DAILY_COST_LIMIT'):
                restored.service.planning_budget.reserve_hosted('a'*32,'model',30_000)
