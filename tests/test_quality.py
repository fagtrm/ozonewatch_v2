"""Проверки календаря, дублей и очищенного входного архива."""

from datetime import date
import unittest

from ozonewatch.quality import audit_daily


class QualityTest(unittest.TestCase):
    def test_distinguishes_zero_duplicates_conflicts_and_gaps(self):
        report, clean, issues = audit_daily(
            "date,area_mkm2\n"
            "2024-02-27,0\n2024-02-27,0\n"
            "2024-02-28,-9999.0\n"
            "2024-03-01,10\n2024-03-01,11\n"
            "2024-03-02,-1\n"
        )
        self.assertEqual(report["duplicate_rows"], 1)
        self.assertEqual(report["duplicate_dates"], 2)
        self.assertEqual(report["conflicting_dates"], 1)
        self.assertEqual(report["invalid_value_rows"], 1)
        self.assertEqual(report["missing_date_count"], 1)
        self.assertEqual(report["missing_value_count"], 1)
        self.assertEqual(clean[date(2024, 2, 27)], 0.0)
        self.assertIsNone(clean[date(2024, 2, 29)])
        self.assertIsNone(clean[date(2024, 3, 1)])
        self.assertTrue(any(issue[:2] == (date(2024, 2, 29), "missing_date") for issue in issues))

    def test_prepared_calendar_keeps_original_measurements(self):
        source = "date,area_mkm2\n2024-02-27,0.0\n2024-03-01,10.5\n"
        report, clean, _ = audit_daily(source)
        self.assertEqual(report["missing_after_preparation"], 2)
        self.assertEqual(report["observations"], 2)
        self.assertEqual(
            {day: value for day, value in clean.items() if value is not None},
            {date(2024, 2, 27): 0.0, date(2024, 3, 1): 10.5},
        )
