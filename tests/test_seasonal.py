"""Проверки сезонного окна и жизненного цикла уведомлений."""

from datetime import date, timedelta
import unittest

from ozonewatch.evaluate import run_backtest, run_events
from ozonewatch.events import group_events, signals
from ozonewatch.seasonal import SeasonalHistory
from tests.fixtures import constant_history


class SeasonalTest(unittest.TestCase):
    def setUp(self):
        self.day = date(2024, 8, 21)
        self.observations = {
            date(year, 8, day): 10.0
            for year in range(2019, 2024)
            for day in range(7, 30)
        }

    def test_seasonal_reference_ignores_current_and_future_year(self):
        self.observations[self.day] = 1000.0
        self.observations[date(2025, 8, 21)] = 2000.0
        ref = SeasonalHistory(self.observations).reference(self.day, 2024)
        self.assertEqual((ref["lower"], ref["median"], ref["upper"]), (10, 10, 10))
        self.assertEqual(ref["n"], 75)

    def test_fast_growth_can_be_detected_at_typical_area(self):
        self.observations[self.day] = 10.0
        self.observations[self.day - timedelta(days=7)] = 7.0
        history = SeasonalHistory(self.observations)
        _, level = next(signals(self.observations, history, [self.day], "area"))
        _, change = next(signals(self.observations, history, [self.day], "weekly_change"))
        self.assertIsNone(level["direction"])
        self.assertEqual(change["value"], 3.0)
        self.assertEqual(change["direction"], "high")

    def test_gap_interrupts_confirmation_and_keeps_open_episode_waiting(self):
        days = [self.day + timedelta(days=i) for i in range(6)]
        directions = ["low", "missing", "low", "low", "missing", None]
        timeline = [
            (day, None if value == "missing" else {"date": day.isoformat(), "direction": value})
            for day, value in zip(days, directions, strict=True)
        ]
        (event,) = group_events(timeline[:-1], "area")
        self.assertEqual(event["status"], "waiting_for_data")
        self.assertEqual(event["detected_at"], days[3].isoformat())
        (closed,) = group_events(timeline, "area")
        self.assertEqual(closed["closed_at"], days[5].isoformat())
        self.assertEqual(closed["event_id"], event["event_id"])
        self.assertEqual(group_events(timeline, "area"), [closed])


class ArchiveTest(unittest.TestCase):
    def test_common_pairs_and_known_episode(self):
        observations = constant_history()
        observations[date(2024, 8, 20)] = observations[date(2024, 8, 21)] = 8.0
        report = run_backtest(observations, "test", 90)
        persistence, seasonal = report["metrics"][:2]
        self.assertEqual(persistence["n_pairs"], seasonal["n_pairs"])
        self.assertEqual(persistence["n_pairs"], 2513)
        events = run_events(observations, "test")["events"]
        first = next(event for event in events if event["kind"] == "area")
        self.assertEqual(first["detected_at"], "2024-08-21")
        self.assertEqual(first["confirmation"]["lower"], 10)
