"""Проверить появление событий при поступлении следующего наблюдения."""

from datetime import date
import unittest

from ozonewatch.update import build_snapshot
from tests.fixtures import constant_history


class UpdateTest(unittest.TestCase):
    def test_later_observation_creates_only_two_new_alerts(self):
        observations = constant_history()
        observations[date(2024, 8, 20)] = observations[date(2024, 8, 21)] = 8.0
        before = build_snapshot(observations, date(2024, 8, 20), "persistence", {})
        after = build_snapshot(observations, date(2024, 8, 21), "persistence", before)
        repeated = build_snapshot(observations, date(2024, 8, 21), "persistence", after)
        self.assertEqual(after["latest_observation"], "2024-08-21")
        self.assertEqual(len(after["new_event_ids"]), 2)
        self.assertTrue(all(r["observed"] is None for r in after["forecast"]["daily"]))
        self.assertEqual(after["events"], repeated["events"])
        self.assertEqual(repeated["new_event_ids"], [])
