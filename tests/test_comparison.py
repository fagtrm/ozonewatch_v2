"""Контроль общего набора дат для обеих предобученных моделей."""

import unittest
from unittest.mock import patch

from ozonewatch.evaluate import run_backtest
from tests.fixtures import constant_history


class ComparisonTest(unittest.TestCase):
    def test_both_models_use_the_same_dates_and_context(self):
        observations = constant_history()

        def predictor(context, targets):
            self.assertEqual(len(context), 90)
            self.assertLess(context[-1][0], targets[0])
            point = {"p10": 0.0, "p50": 12.0, "p90": 35.0}
            return [point.copy() for _ in targets], {"mock": True}

        with patch("ozonewatch.evaluate.SPLITS", {"test": [2024]}), \
                patch("ozonewatch.forecast.chronos_points", side_effect=predictor) as chronos, \
                patch("ozonewatch.forecast.bolt_points", side_effect=predictor) as bolt:
            report = run_backtest(observations, "test", 90, method="compare")
        self.assertGreater(chronos.call_count, 0)
        self.assertEqual(chronos.call_args_list, bolt.call_args_list)
        overall = {m["method"]: m for m in report["metrics"] if m["horizon_day"] is None}
        self.assertEqual(set(overall), {"chronos", "bolt", "persistence", "seasonal"})
        self.assertEqual({m["n_pairs"] for m in overall.values()}, {len(report["pairs"])})
        self.assertEqual(overall["chronos"]["mae_mkm2"], overall["bolt"]["mae_mkm2"])
        self.assertEqual(overall["bolt"]["coverage80"], 1.0)
