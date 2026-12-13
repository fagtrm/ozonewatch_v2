"""Скользящая ретроспективная проверка прогноза и сезонных сигналов."""

from collections import Counter
from datetime import date, timedelta

from .events import KINDS, RULE_VERSION, group_events, signals
from .forecast import context_until, evaluate, issue_forecast
from .seasonal import SeasonalHistory

# Валидация нужна для выбора конфигурации. Тестовые годы оставляем для итоговой оценки.
SPLITS = {"validation": range(2019, 2023), "test": range(2023, 2026)}
TECHNICAL_EXAMPLE = (date(2025, 9, 16), date(2025, 9, 22))
DAY = timedelta(days=1)


def date_range(start, end):
    # В календарную последовательность входят и начало, и конец периода.
    for offset in range((end - start).days + 1):
        yield start + offset * DAY


def metric_table(rows, methods, model_name="chronos"):
    """Считать метрики каждого метода на одних и тех же парах."""
    table = []
    for horizon in (None, 1, 3, 7):
        # None означает общий результат. Остальные строки позволяют увидеть, например,
        # насколько труднее предсказывать на неделю вперёд, чем на один день.
        subset = [row for row in rows if horizon is None or row["horizon_day"] == horizon]
        for method in methods:
            # У моделей p50 служит точечным прогнозом, а p10 и p90 дают интервал.
            # У простых методов есть только одно значение на дату.
            name, interval = {
                "p50": (model_name, ("p10", "p90")),
                "bolt_p50": ("bolt", ("bolt_p10", "bolt_p90")),
            }.get(method, (method, None))
            result = {
                "method": name,
                "horizon_day": horizon,
                **evaluate(subset, method),
                # На одну дату могут приходиться выпуски за один, три или семь дней до неё.
                "n_target_dates": len({row["target_date"] for row in subset}),
            }
            if interval and subset:
                # Для интервала считаем долю фактов между нижней и верхней границами.
                lower, upper = interval
                result["coverage80"] = sum(
                    row[lower] <= row["observed"] <= row[upper] for row in subset
                ) / len(subset)
                result["mean_width80_mkm2"] = sum(
                    row[upper] - row[lower] for row in subset
                ) / len(subset)
            table.append(result)
    return table


def run_backtest(observations, split, context_days, *, method="persistence",
                 context_observations=None):
    """Сравнить модели на общих наблюдаемых датах августа–ноября."""
    # Для каждого дня выпуска имитируем отдельный прогноз, который мог быть сделан тогда.
    # Сезонную базу и ошибки считаем по измерениям. Заполненный ряд подходит только модели.
    history = SeasonalHistory(observations)
    model_input = observations if context_observations is None else context_observations
    pairs = []
    campaigns = {}
    metadata = None
    # В режиме compare Chronos-2 формирует основные строки, Tiny добавляет свои квантили.
    primary = "chronos" if method == "compare" else method
    methods = ["persistence", "seasonal"]
    if primary != "persistence":
        methods.append("p50")
    if method == "compare":
        methods.append("bolt_p50")
    for year in SPLITS[split]:
        season_start, season_end = date(year, 8, 1), date(year, 11, 30)
        coverage = Counter()
        season_pairs = []
        # Начинаем запускать прогнозы за неделю до сезона. Так у первого дня августа
        # тоже будут прогнозы на разных горизонтах.
        for origin in date_range(season_start - 7 * DAY, season_end - DAY):
            coverage["possible_origins"] += 1
            # Даже после заполнения нужен факт на дату выпуска. Отдельно считаем,
            # сколько выпусков пропущено из-за этой даты или из-за неполной истории.
            if context_observations is not None and observations.get(origin) is None:
                coverage["skipped_missing_origin"] += 1
                continue
            try:
                context_until(model_input, origin, context_days)
            except ValueError:
                coverage["skipped_context"] += 1
                continue
            release = issue_forecast(observations, origin, context_days, 7, method=primary,
                                     context_observations=context_observations)
            metadata = release["model"]
            if method == "compare":
                # Обе модели получают тот же календарь и тот же ряд. Объединяем прогнозы
                # по дням, чтобы метрики не сравнивали случайно разные цели.
                bolt = issue_forecast(observations, origin, context_days, 7, method="bolt",
                                      context_observations=context_observations)
                metadata = {"chronos": metadata, "bolt": bolt["model"]}
                for first, second in zip(release["daily"], bolt["daily"], strict=True):
                    if first["target_date"] != second["target_date"]:
                        raise ValueError("Модели вернули разные даты прогноза.")
                    first.update({f"bolt_{key}": second[key] for key in ("p10", "p50", "p90")})
            coverage["calculated_origins"] += 1
            for row in release["daily"]:
                target = date.fromisoformat(row["target_date"])
                if not season_start <= target <= season_end:
                    continue
                # Убираем неделю из демонстрационного примера из итогового теста.
                if split == "test" and TECHNICAL_EXAMPLE[0] <= target <= TECHNICAL_EXAMPLE[1]:
                    coverage["excluded_technical_example"] += 1
                    continue
                # Сезонная база берёт медиану близких дат прошлых лет.
                # В общую таблицу входят только цели с фактом и с сезонной базой.
                reference = history.reference(target, origin.year)
                if reference is None or row["observed"] is None:
                    coverage["skipped_missing_reference_or_fact"] += 1
                    continue
                season_pairs.append({
                    **row,
                    "origin_date": origin.isoformat(),
                    "seasonal": reference["median"],
                })
        # Сохраняем разрез по годам и общий список пар для итогового сравнения.
        pairs.extend(season_pairs)
        campaigns[str(year)] = {
            "coverage": dict(coverage),
            "metrics": metric_table(season_pairs, methods, primary),
        }
    return {
        "split": split,
        "context_days": context_days,
        "model": metadata,
        "season": "August–November",
        "metrics": metric_table(pairs, methods, primary),
        "years": campaigns,
        "pairs": pairs,
    }


def run_events(observations, split):
    """Симулировать детекцию по дням и посчитать покрытие по каждому правилу."""
    # Для поиска событий используются наблюдения, а не значения, которые выдали модели.
    history = SeasonalHistory(observations)
    events, coverage = [], {}
    for year in SPLITS[split]:
        coverage[str(year)] = {}
        for kind in KINDS:
            days = date_range(date(year, 8, 1), date(year, 11, 30))
            timeline = list(signals(observations, history, days, kind))
            detected = group_events(timeline, kind)
            # Делим число событий на дни, в которые можно было сравнить факт с нормой.
            # Дни без данных или без достаточной истории отдельно видны в coverage.
            eligible = sum(point is not None for _, point in timeline)
            coverage[str(year)][kind] = {
                "days": len(timeline),
                "eligible_days": eligible,
                "events": len(detected),
                "events_per_100_eligible_days": 100 * len(detected) / eligible if eligible else None,
            }
            events.extend(detected)
    return {
        "rule_version": RULE_VERSION,
        "split": split,
        "coverage": coverage,
        "events": sorted(events, key=lambda event: event["detected_at"]),
    }
