"""Каузальное заполнение пропусков и оценка на фактических наблюдениях NASA."""

from .evaluate import date_range, metric_table, run_backtest
from .quality import write_csv
from .seasonal import SeasonalHistory

# carry переносит последнее измерение. seasonal_after_3 пробует сезонную медиану
# с четвёртого пропущенного дня и при нехватке истории тоже переносит последнее измерение.
POLICIES = ("carry", "seasonal_after_3")
FILL_COLUMNS = ("date", "area_mkm2", "observed_area_mkm2", "imputation_method",
                "last_observed_date", "reference_years", "reference_count")


def fill_history(observations, policy):
    """Заполнить только входной ряд, используя факты строго до пропуска."""
    if policy not in POLICIES:
        raise ValueError(f"Неизвестная стратегия заполнения: {policy}.")
    seasonal = SeasonalHistory(observations)
    # filled — новый ряд для модели. provenance объясняет подстановки по датам,
    # чтобы в отчёте можно было отличить их от измерений NASA.
    filled, provenance = {}, {}
    last_date = last_value = None
    streak = 0
    for day in date_range(min(observations), max(observations)):
        value = observations.get(day)
        filled[day] = value
        # Последним фактом считается только измерение. Созданные подстановки
        # не заменяют его и не добавляются в сезонную историю.
        if value is not None:
            last_date, last_value = day, value
            streak = 0
            continue
        streak += 1
        # Для альтернативной стратегии первые три пропуска переносим как обычно.
        # При более длинном разрыве пробуем медиану близких дат прошлых сезонов.
        reference = (
            seasonal.reference(day, day.year)
            if policy == "seasonal_after_3" and streak > 3
            else None
        )
        if reference is not None:
            filled[day] = reference["median"]
            provenance[day] = ("seasonal_median", None, reference["years"], reference["n"])
        elif last_date is not None:
            filled[day] = last_value
            provenance[day] = ("last_observation", last_date, [], 1)
        # Если ни сезонной нормы, ни раннего измерения нет, день остаётся пустым.
    return filled, provenance


def export_filled(path, observations, filled, provenance):
    """Отделить оценённые значения от настоящих и сохранить происхождение."""
    rows = []
    for day, value in filled.items():
        # В одной строке CSV видно, чем пользовалась модель, что измерила NASA
        # и из каких дат или сезонов взяли замену.
        method, last_day, years, count = provenance.get(day, (None, None, [], None))
        rows.append((day, value, observations.get(day), method, last_day,
                     ";".join(str(year) for year in years), count))
    write_csv(path, FILL_COLUMNS, rows)


def run_imputation_backtest(observations, split, strategy, days=365):
    """Использовать заполнение на входе Chronos-2 и оставить реальные цели."""
    # strict оставляет исходные разрывы, поэтому запуск с пропуском в истории будет пропущен.
    # В остальных режимах передаём отдельный вход, а наблюдения сохраняем для оценки.
    if strategy == "strict":
        model_input, provenance = None, {}
    else:
        model_input, provenance = fill_history(observations, strategy)
    report = run_backtest(observations, split, days, method="chronos",
                          context_observations=model_input)
    report["imputation"] = strategy
    report["filled_dates"] = len(provenance)
    return report


def compare_on_common_pairs(reports):
    """Сопоставить варианты по датам выпуска и цели, сохраняя одно множество фактов."""
    # Делаем словарь по составному ключу, чтобы сравнить одинаковые выпуски и цели.
    indexed = {
        name: {(row["origin_date"], row["target_date"]): row for row in report["pairs"]}
        for name, report in reports.items()
    }
    # Пара — это дата выпуска плюс дата цели. Одна цель может встретиться много раз.
    identical_dates = sorted(set.intersection(*(set(rows) for rows in indexed.values())))
    # Совпадения дат недостаточно, если версии исходных измерений различаются.
    for key in identical_dates:
        if len({rows[key]["observed"] for rows in indexed.values()}) != 1:
            raise ValueError(f"Фактические значения расходятся для пары {key}.")
    return {
        "n_common_pairs": len(identical_dates),
        "by_strategy": {
            name: metric_table([rows[key] for key in identical_dates], ["persistence", "p50"])
            for name, rows in indexed.items()
        },
    }
