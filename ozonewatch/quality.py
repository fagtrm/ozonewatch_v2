"""Проверка качества ежедневного архива перед прогнозированием."""

from collections import Counter, defaultdict
import csv
from datetime import date
from io import StringIO
from math import isfinite

from .evaluate import date_range
from .seasonal import SeasonalHistory, percentile

# В журнале для каждого замечания храним дату, причину и границы, если были статистические сравнения.
ISSUE_COLUMNS = ("date", "kind", "area_mkm2", "lower", "upper", "detail")


def read_daily_rows(payload):
    """Посчитать дубли на исходных строках до преобразования в словарь."""
    reader = csv.DictReader(StringIO(payload))
    if reader.fieldnames != ["date", "area_mkm2"]:
        raise ValueError("Ожидаются колонки date,area_mkm2.")
    # Список измерений для каждой даты позволяет отличить одинаковый дубль
    # от двух противоречащих друг другу значений.
    by_day = defaultdict(list)
    # exact считает совпадения исходного текста. invalid хранит причину, по которой
    # некорректное число не попадёт в числовой ряд.
    exact = Counter()
    invalid = []
    for line_no, row in enumerate(reader, start=2):
        if row["date"] is None or row["area_mkm2"] is None or None in row:
            raise ValueError(f"Строка {line_no}: ожидаются ровно два поля CSV.")
        try:
            day = date.fromisoformat(row["date"])
        except ValueError as exc:
            raise ValueError(f"Строка {line_no}: неверная календарная дата.") from exc

        text = row["area_mkm2"].strip()
        exact[(row["date"], row["area_mkm2"])] += 1
        try:
            value = float(text) if text else -9999.0
        except ValueError:
            value = float("nan")
        # Пустая ячейка и -9999.0 обозначают пропуск, а 0 остаётся допустимым измерением.
        if value != -9999.0 and (not isfinite(value) or value < 0):
            invalid.append((day, "invalid_value", None, None, None,
                            f"Строка {line_no}: {text}"))
        by_day[day].append(None if value == -9999.0 or not isfinite(value) or value < 0 else value)
    if not by_day:
        raise ValueError("Архив не содержит наблюдений.")
    return by_day, exact, invalid


def audit_daily(payload):
    """Проверить календарь, уникальность дат и статистические выбросы."""
    by_day, exact, issues = read_daily_rows(payload)
    invalid_days = {row[0] for row in issues}
    # Создаём календарь самостоятельно, поэтому замечаем даты, которых нет в файле вообще.
    dates = list(date_range(min(by_day), max(by_day)))
    clean = {}
    conflicts = 0
    for day in dates:
        entries = by_day.get(day)
        if entries is None:
            issues.append((day, "missing_date", None, None, None, "Даты нет в таблице"))
            clean[day] = None
            continue

        values = set(entries)
        if len(entries) > 1:
            issues.append((day, "duplicate_date", None, None, None,
                            f"Строк с одной датой: {len(entries)}"))
        if len(values) > 1:
            # При противоречии оставляем дату пустой и записываем конфликт в отчёт.
            conflicts += 1
            issues.append((day, "conflicting_duplicate", None, None, None,
                            "Разные значения для одной даты"))
            clean[day] = None
        else:
            clean[day] = entries[0]
            if entries[0] is None and day not in invalid_days:
                issues.append((day, "missing_value", None, None, None, "Пустое значение или -9999.0"))

    measured = sorted(value for value in clean.values() if value is not None)
    if not measured:
        raise ValueError("В архиве нет ни одной корректной площади.")
    # IQR — ширина центральных 50% измерений. Выход за 1,5 IQR отмечаем для проверки.
    # Площадь естественно меняется по сезону, поэтому ниже повторяем проверку по прошлым годам.
    q25, q75 = (percentile(measured, q) for q in (0.25, 0.75))
    global_iqr = q75 - q25
    lower, upper = q25 - 1.5 * global_iqr, q75 + 1.5 * global_iqr
    history = SeasonalHistory(clean)
    calendar_counts = Counter(day.year for day in clean)
    missing_counts = Counter(day.year for day, value in clean.items() if value is None)
    flag_counts = Counter()
    seasonal_checked = 0
    for day, value in clean.items():
        if value is None:
            continue
        if global_iqr > 0 and (value < lower or value > upper):
            issues.append((day, "global_iqr", value, lower, upper, "Общий диапазон Тьюки"))
        # Квартили прошлых лет дают диапазон для этого времени года.
        # Статистически необычное значение отмечаем, но сохраняем в ряду для проверки.
        reference = history.reference(day, day.year, tail=0.25)
        if reference is None:
            continue
        iqr = reference["upper"] - reference["lower"]
        # При одинаковых квартилях правило Тьюки не даёт полезной ширины окна.
        if iqr == 0:
            continue
        seasonal_checked += 1
        seasonal_lower = reference["lower"] - 1.5 * iqr
        seasonal_upper = reference["upper"] + 1.5 * iqr
        if value < seasonal_lower or value > seasonal_upper:
            flag_counts[day.year] += 1
            issues.append((day, "seasonal_iqr", value, seasonal_lower, seasonal_upper,
                           "Проверить значение на фоне календарного окна предыдущих лет"))

    # Журнал содержит отдельные замечания, а report даёт общий итог и разрез по годам.
    counts = Counter(issue[1] for issue in issues)
    maximum_day = max((day for day in clean if clean[day] is not None), key=clean.get)
    report = {
        "date_start": dates[0].isoformat(),
        "date_end": dates[-1].isoformat(),
        "input_rows": sum(exact.values()),
        "calendar_days": len(dates),
        "observations": len(measured),
        "zero_observations": sum(value == 0 for value in measured),
        "duplicate_rows": sum(count - 1 for count in exact.values()),
        "duplicate_dates": counts["duplicate_date"],
        "conflicting_dates": conflicts,
        "invalid_value_rows": counts["invalid_value"],
        "missing_date_count": counts["missing_date"],
        "missing_value_count": counts["missing_value"],
        "missing_after_preparation": len(dates) - len(measured),
        "global_iqr_lower_mkm2": lower,
        "global_iqr_upper_mkm2": upper,
        "global_outlier_candidates": counts["global_iqr"],
        "seasonal_checked_observations": seasonal_checked,
        "seasonal_outlier_candidates": counts["seasonal_iqr"],
        "min_mkm2": measured[0],
        "max_mkm2": measured[-1],
        "first_date_at_maximum": maximum_day.isoformat(),
        "years": {
            str(year): {
                "calendar_days": n_days,
                "missing_after_preparation": missing_counts[year],
                "seasonal_outlier_candidates": flag_counts[year],
            }
            for year, n_days in sorted(calendar_counts.items())
        },
    }
    return report, clean, sorted(issues, key=lambda row: (row[0], row[1]))


def write_csv(path, columns, rows):
    # Сохраняем UTF-8 для русских подписей и LF, чтобы формат был одинаков на разных ОС.
    # Модуль csv сам добавит кавычки там, где в значении есть запятая.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)
