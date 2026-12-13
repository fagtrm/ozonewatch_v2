"""Защита от утечки будущих фактов при заполнении входа модели."""

from datetime import date, timedelta
import unittest
from unittest.mock import patch

from ozonewatch.evaluate import run_backtest
from ozonewatch.forecast import issue_forecast
from ozonewatch.imputation import fill_history
from tests.fixtures import constant_history


class ImputationTest(unittest.TestCase):
    def test_long_gap_uses_only_prior_observed_seasons(self):
        observations = {
            date(year, 8, d): 10.0
            for year in range(2019, 2024)
            for d in range(7, 30)
        }
        last = date(2024, 8, 16)
        observations[last] = 4.0
        observations[date(2024, 8, 24)] = 80.0
        filled, provenance = fill_history(observations, "seasonal_after_3")
        self.assertEqual(filled[last + timedelta(days=3)], 4.0)
        fourth = last + timedelta(days=4)
        self.assertEqual(filled[fourth], 10.0)
        self.assertEqual(provenance[fourth][0], "seasonal_median")
        self.assertEqual(provenance[fourth][2], list(range(2019, 2024)))
        future_changed = {**observations, date(2024, 8, 24): 90.0}
        self.assertEqual(fill_history(future_changed, "seasonal_after_3")[0][fourth], 10.0)

    def test_model_gets_filled_input_but_metrics_use_actual_targets(self):
        origin = date(2024, 8, 16)
        yesterday, tomorrow = [origin + timedelta(days=offset) for offset in (-1, 1)]
        observed = {yesterday: None, origin: 4.0, tomorrow: None}
        model_input = {**observed, yesterday: 6.0, tomorrow: 8.0}
        points = [{"p10": 0.0, "p50": 3.0, "p90": 9.0}]
        with patch("ozonewatch.forecast.chronos_points", return_value=(points, {"mock": True})) as model:
            release = issue_forecast(observed, origin, 2, 1, method="chronos",
                                     context_observations=model_input)
        self.assertEqual(model.call_args.args[0], [(yesterday, 6.0), (origin, 4.0)])
        self.assertIsNone(release["daily"][0]["observed"])
        self.assertEqual(release["metrics"]["chronos"]["n_pairs"], 0)

    def test_calendar_repair_recovers_season_2024(self):
        observed = constant_history()
        del observed[date(2024, 2, 29)]
        filled, sources = fill_history(observed, "seasonal_after_3")
        self.assertEqual(set(sources), {date(2024, 2, 29)})
        strict = run_backtest(observed, "test", 365)
        prepared = run_backtest(observed, "test", 365, context_observations=filled)
        self.assertEqual(strict["years"]["2024"]["metrics"][0]["n_pairs"], 0)
        self.assertEqual(prepared["years"]["2024"]["metrics"][0]["n_pairs"], 854)
