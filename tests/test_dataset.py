"""Проверки перехода из оригинального TXT в проверенный CSV."""

from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from ozonewatch.dataset import fetch_years, load_input, prepare_dataset
from ozonewatch.quality import audit_daily
from ozonewatch.update import download_area_bytes


class RawDatasetTest(unittest.TestCase):
    def test_first_download_prepares_data_and_is_reused(self):
        source = (
            b"Name: Ozone Hole Area\nUnits: Million km!U2!N\nMissing: -9999.0\n"
            b"Date Data Mean\n2024-08-01 10 18\n2024-08-03 14 18\n"
        )
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with (
                patch("ozonewatch.dataset.RAW", root / "RAW"),
                patch("ozonewatch.dataset.PROCESSED", root / "processed"),
                patch("ozonewatch.dataset.RUNS", root / "runs"),
                patch("ozonewatch.dataset.download_area_bytes", return_value=source) as download,
            ):
                [(path, _)] = list(fetch_years([2024]))
                self.assertEqual(path.read_bytes(), source)
                self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertEqual(list(fetch_years([2024]))[0][0], path)
                download.assert_called_once_with(2024)

                observed, model_input, quality = prepare_dataset(load_input(first_year=2024, last_year=2024))
                self.assertIsNone(observed[date(2024, 8, 2)])
                self.assertEqual(model_input[date(2024, 8, 2)], 10)
                self.assertTrue((root / "processed" / quality["prepared_file"]).is_file())
                self.assertTrue((root / "processed" / quality["imputed_file"]).is_file())
                self.assertTrue((root / "runs" / "dataset_quality.json").is_file())

    def test_duplicates_and_source_missing_marker_reach_the_audit(self):
        source = """Name: Ozone Hole Area
Units: Million km!U2!N
Missing: -99
Date Data Mean
2024-08-01 0 18.00
2024-08-01 0 18.00
2024-08-02 -99 18.00
2024-08-04 10.00 18.00
2024-08-04 11.00 18.00
"""
        with TemporaryDirectory() as folder:
            path = Path(folder)
            with (
                patch("ozonewatch.dataset.RAW", path),
                patch("ozonewatch.dataset.download_area_bytes", return_value=source.encode()),
            ):
                list(fetch_years([2024]))
                payload = load_input("raw", first_year=2024, last_year=2024)

        quality, _, _ = audit_daily(payload.decode())
        self.assertEqual(quality["duplicate_dates"], 2)
        self.assertEqual(quality["conflicting_dates"], 1)
        self.assertEqual(quality["missing_value_count"], 1)
        self.assertEqual(quality["missing_date_count"], 1)
        self.assertEqual(quality["zero_observations"], 1)


class DownloadTest(unittest.TestCase):
    def test_nasa_timeout_is_retried(self):
        error = URLError(TimeoutError("timed out"))
        with (
            patch("ozonewatch.update.urlopen", side_effect=[error, BytesIO(b"table")]) as request,
            patch("ozonewatch.update.sleep") as delay,
        ):
            self.assertEqual(download_area_bytes(2024), b"table")
        self.assertEqual(request.call_count, 2)
        delay.assert_called_once()

    def test_exhausted_timeout_reports_year_and_manual_file(self):
        with (
            patch("ozonewatch.update.urlopen", side_effect=URLError("timed out")) as request,
            patch("ozonewatch.update.sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, r"NASA за 2024.*dataset/RAW/nasa_area_2024\.txt"):
                download_area_bytes(2024)
        self.assertEqual(request.call_count, 3)
