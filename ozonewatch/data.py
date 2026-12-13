"""Разбор и проверка ежедневной площади озоновой дыры по NASA."""

import csv
from datetime import date
from io import StringIO
from math import isfinite

# NASA публикует отдельный TXT для каждого года. {year} задаёт нужный выпуск.
AREA_URL = (
    "https://ozonewatch.gsfc.nasa.gov/meteorology/figures/ozone/"
    "to3areas_{year}_toms%2Bomi%2Bomps.txt"
)


def read_area_rows(payload: str, year: int):
    """Прочитать строки Date и Data, сохранив дубли для проверки качества."""
    # Заголовок Date Data отделяет описание файла от таблицы. Его позиция может меняться
    # в зависимости от числа строк с метаданными перед таблицей.
    lines = payload.splitlines()
    header_index = next(
        (i for i, line in enumerate(lines) if line.split()[:2] == ["Date", "Data"]),
        None,
    )
    if header_index is None:
        raise ValueError("В TXT NASA отсутствует заголовок Date Data.")

    metadata = {}
    for line in lines[:header_index]:
        key, _, value = line.partition(":")
        metadata[key.strip()] = value.strip()
    # Проверяем, что получили площадь в ожидаемых единицах. Маркер пропуска берём из файла.
    if metadata.get("Name") != "Ozone Hole Area":
        raise ValueError("Ожидался показатель Ozone Hole Area.")
    if metadata.get("Units") != "Million km!U2!N":
        raise ValueError("Ожидалась площадь в млн км².")
    if "Missing" not in metadata:
        raise ValueError("В заголовке отсутствует маркер пропуска.")
    missing = float(metadata["Missing"])

    rows = []
    for line in lines[header_index + 1 :]:
        columns = line.split()
        if not columns:
            continue
        if len(columns) < 2:
            raise ValueError(f"Неполная строка NASA: {line!r}")
        # Data — фактическое наблюдение. Остальные столбцы — сводки других сезонов.
        if date.fromisoformat(columns[0]).year != year:
            raise ValueError(f"Дата {columns[0]} не относится к {year} году.")
        rows.append((columns[0], columns[1]))
    if not rows:
        raise ValueError("В TXT NASA отсутствуют наблюдения.")
    return missing, rows


def parse_area(payload: str, year: int) -> dict[date, float | None]:
    """Прочитать проверенный ряд из оригинального TXT для загрузки и обновления."""
    # После чтения строк строим словарь «дата → площадь или None» для быстрого поиска.
    missing, source_rows = read_area_rows(payload, year)
    observations = {}
    for day, area in source_rows:
        _insert(observations, day, area, year=year, missing=missing)
    return observations


def parse_excerpt(payload: str) -> dict[date, float | None]:
    """Прочитать компактную выборку из колонок Date и Data NASA."""
    # В подготовленном CSV остаются только дата и площадь. В нём принят маркер -9999.0.
    reader = csv.DictReader(StringIO(payload))
    if reader.fieldnames != ["date", "area_mkm2"]:
        raise ValueError("Ожидаются колонки date,area_mkm2.")
    rows = {}
    for row in reader:
        if row["date"] is None or row["area_mkm2"] is None or None in row:
            raise ValueError("Некорректная строка CSV.")
        _insert(rows, row["date"], row["area_mkm2"], year=None, missing=-9999.0)
    if not rows:
        raise ValueError("В CSV отсутствуют наблюдения.")
    return rows


def _insert(rows, raw_date, raw_value, *, year, missing):
    # Переводим строку даты и числа в Python-типы. Отрицательная или бесконечная площадь
    # означает ошибку формата, кроме специально оговорённого маркера пропуска.
    day = date.fromisoformat(raw_date)
    value = float(raw_value) if raw_value.strip() else missing
    if year is not None and day.year != year:
        raise ValueError(f"Дата {day} не относится к {year} году.")
    if value != missing and (not isfinite(value) or value < 0):
        raise ValueError(f"Некорректная площадь для {day}: {value}.")
    area = None if value == missing else value
    # Одинаковая запись за ту же дату допустима. При конфликте останавливаем чтение,
    # поскольку выбор одного значения повлияет на прогноз и итоговые метрики.
    if day in rows and rows[day] != area:
        raise ValueError(f"Противоречащие наблюдения для {day}.")
    rows[day] = area
