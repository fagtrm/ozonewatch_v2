"""Пути к файлам проекта в одном месте."""

from pathlib import Path

# Пути строятся от расположения кода. CLI можно запускать из другой папки.
ROOT = Path(__file__).resolve().parents[1]
# MODELS хранит веса, RAW — годовые файлы NASA, PROCESSED — компактные таблицы проекта.
MODELS = ROOT / "models"
RAW = ROOT / "dataset" / "RAW"
PROCESSED = ROOT / "dataset" / "processed"
# REPORTS содержит зафиксированные метрики, RUNS — результаты локального пересчёта.
REPORTS = ROOT / "reports"
RUNS = ROOT / "runs"
# ARCHIVE относится к прежнему режиму snapshot. Обычный запуск собирает ряд из RAW.
ARCHIVE = PROCESSED / "nasa_area_2005_2025.csv"
EXCERPT = PROCESSED / "nasa_area_2025_excerpt.csv"
PREPARED = PROCESSED / "nasa_area_2005_2025_prepared.csv"
