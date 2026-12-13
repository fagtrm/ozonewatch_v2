"""Контроль первого выпуска на синтетическом ряду и проверка утечки."""

from datetime import date, timedelta
import unittest
from unittest.mock import patch

from ozonewatch.data import parse_area
from ozonewatch.forecast import context_until, issue_forecast


class ForecastTest(unittest.TestCase):
    def setUp(self):
        self.origin = date(2025, 9, 15)
        # 90 дней вплоть до выпуска и семь известных целей для подсчёта ошибки.
        self.observations = {self.origin - timedelta(days=i): 20 for i in range(90)}
        self.observations.update({self.origin + timedelta(days=i): 20 + i / 10 for i in range(1, 8)})

    def test_baseline_on_known_data(self):
        run = issue_forecast(self.observations, self.origin, 90, 7, method="persistence")
        self.assertEqual(run["context_start"], "2025-06-18")
        self.assertEqual(len(run["daily"]), 7)
        self.assertEqual(run["daily"][0]["target_date"], "2025-09-16")
        self.assertEqual(run["daily"][-1]["target_date"], "2025-09-22")
        self.assertEqual(run["daily"][0]["persistence"], 20)
        self.assertAlmostEqual(run["daily"][0]["observed"] - 20, 0.1)
        self.assertEqual(run["metrics"]["persistence"]["n_pairs"], 7)
        self.assertAlmostEqual(run["metrics"]["persistence"]["mae_mkm2"], 0.4)

    def test_model_only_receives_past_data(self):
        expected_dates = [self.origin + timedelta(days=i) for i in range(1, 8)]
        points = [{"p10": 10.0, "p50": 20.0, "p90": 30.0}] * 7
        with patch("ozonewatch.forecast.chronos_points", return_value=(points, {"mock": True})) as model:
            issue_forecast(self.observations, self.origin, 90, 7, method="chronos")
        context, targets = model.call_args.args
        self.assertEqual(context[-1], (self.origin, 20))
        self.assertTrue(all(day <= self.origin for day, _ in context))
        self.assertEqual(targets, expected_dates)

    def test_context_requires_observed_dates(self):
        self.observations[self.origin - timedelta(days=1)] = None
        with self.assertRaisesRegex(ValueError, "2025-09-14"):
            context_until(self.observations, self.origin, 90)


class DataTest(unittest.TestCase):
    def test_nasa_parser_uses_data_column_not_climatology(self):
        source = """Name: Ozone Hole Area
Units: Million km!U2!N
Missing: -9999.0
Climatology: 1979 to 2025
Date Data Mean
2024-02-29 0.00 14
2024-03-01 -9999.0 28
"""
        values = parse_area(source, 2024)
        self.assertEqual(values[date(2024, 2, 29)], 0.0)
        self.assertIsNone(values[date(2024, 3, 1)])
