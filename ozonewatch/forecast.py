"""Выпуск прогноза по доступному прошлому и проверка по следующим дням."""

from datetime import date, timedelta
from functools import lru_cache
from importlib.metadata import version
from math import isfinite, sqrt

from .models import MODEL_SPECS, missing_model_files, model_directory

MODEL_ID, MODEL_REVISION = MODEL_SPECS["chronos"]
BOLT_ID, BOLT_REVISION = MODEL_SPECS["bolt"]
ONE_DAY = timedelta(days=1)
# Три квантили дают центральную оценку p50 и границы прогнозной полосы p10 и p90.
QUANTILES = [0.1, 0.5, 0.9]


def context_until(observations: dict[date, float | None], origin: date, days: int):
    """Вернуть последние days календарных наблюдений до origin включительно."""
    if days < 1:
        raise ValueError("Длина контекста должна быть положительной.")
    # Дата выпуска входит в историю. Первый прогнозный день наступит после неё.
    start = origin - (days - 1) * ONE_DAY
    context = []
    for i in range(days):
        day = start + i * ONE_DAY
        area = observations.get(day)
        # Один шаг модели равен одному дню. Если пропустить дату, шкала времени сдвинется.
        if area is None:
            raise ValueError(f"Для {day} нет площади в контексте прогноза.")
        context.append((day, area))
    return context


# При сравнении сотен выпусков переиспользуем уже загруженные веса в текущем процессе.
@lru_cache(maxsize=1)
def load_chronos():
    """Один раз загрузить Chronos-2 из models/chronos-2 и переиспользовать на CPU."""
    if missing_model_files("chronos"):
        raise FileNotFoundError("Не хватает файлов Chronos-2. Запустите python app.py models --download.")
    # Импортируем нейросетевую часть здесь, чтобы простая база обходилась без загрузки модели.
    from chronos import Chronos2Pipeline

    return Chronos2Pipeline.from_pretrained(
        str(model_directory("chronos")), device_map="cpu", local_files_only=True
    )


def chronos_points(context: list[tuple[date, float]], targets: list[date]):
    """Получить p10, p50 и p90 модели для заранее заданных будущих дат."""
    import pandas as pd

    # Chronos-2 ждёт таблицу с датой, числом и именем ряда. В проекте ряд только один.
    frame = pd.DataFrame(context, columns=["timestamp", "area_mkm2"])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"])
    frame["item_id"] = "antarctic_ozone_hole"

    pipeline = load_chronos()
    forecast = pipeline.predict_df(
        frame,
        prediction_length=len(targets),
        quantile_levels=QUANTILES,
        id_column="item_id",
        timestamp_column="timestamp",
        target="area_mkm2",
    )
    # Chronos-2 сама возвращает даты. Проверка не даст приписать прогноз чужому дню.
    if forecast["timestamp"].dt.date.tolist() != targets:
        raise ValueError("Модель вернула даты, отличающиеся от запрошенных.")

    points = []
    for _, row in forecast.iterrows():
        points.append(pack_quantiles(*(row[str(q)] for q in QUANTILES)))
    return points, model_metadata(MODEL_ID, MODEL_REVISION)


def pack_quantiles(lower, median, upper):
    """Проверить квантили и ограничить площадь физическим минимумом."""
    raw = {"p10": float(lower), "p50": float(median), "p90": float(upper)}
    if not all(isfinite(n) for n in raw.values()):
        raise ValueError("Модель вернула нечисловой прогноз.")
    if not raw["p10"] <= raw["p50"] <= raw["p90"]:
        raise ValueError("Модель вернула квантили вне ожидаемого порядка.")
    # Модель может предложить отрицательную площадь. Для прикладного вывода ставим ноль,
    # а исходные числа сохраняем в raw, чтобы было видно, что вернула модель.
    return {**{key: max(0.0, value) for key, value in raw.items()}, "raw": raw}


def model_metadata(model_id, revision):
    # Сохраняем версию модели и библиотек рядом с результатом для повторного расчёта.
    return {
        "id": model_id,
        "revision": revision,
        "chronos_forecasting": version("chronos-forecasting"),
        "torch": version("torch"),
        "pandas": version("pandas"),
        "device": "cpu",
    }


@lru_cache(maxsize=1)
def load_bolt():
    """Один раз загрузить Tiny из models/chronos-bolt-tiny."""
    if missing_model_files("bolt"):
        raise FileNotFoundError("Не хватает файлов Tiny. Запустите python app.py models --download.")
    # Для Tiny используется общий загрузчик семейства Chronos и свой способ прогнозирования.
    from chronos import BaseChronosPipeline

    return BaseChronosPipeline.from_pretrained(
        str(model_directory("bolt")), device_map="cpu", local_files_only=True
    )


def bolt_points(context, targets):
    """Вычислить те же квантили на том же входном ряде с помощью Bolt Tiny."""
    import torch

    # Tiny получает последовательность чисел. Даты уже проверены при сборке контекста.
    values = torch.tensor([area for _, area in context], dtype=torch.float32)
    quantiles, _ = load_bolt().predict_quantiles(
        values, prediction_length=len(targets), quantile_levels=QUANTILES
    )
    # У результата ожидаем один ряд, нужное число дней и три квантили на день.
    if tuple(quantiles.shape) != (1, len(targets), 3):
        raise ValueError("Chronos-Bolt Tiny вернула неожиданный размер прогноза.")
    points = [pack_quantiles(*row) for row in quantiles[0].tolist()]
    return points, model_metadata(BOLT_ID, BOLT_REVISION)


def evaluate(points: list[dict], predictions_key: str) -> dict:
    """Посчитать MAE и RMSE в млн км² на доступных датах."""
    # Если NASA ещё не опубликовала факт, эту дату нельзя использовать для расчёта ошибки.
    errors = [
        row[predictions_key] - row["observed"]
        for row in points
        if row["observed"] is not None
    ]
    # MAE усредняет величину отклонений. RMSE придаёт больший вес крупным ошибкам.
    count = len(errors)
    return {
        "n_pairs": count,
        "mae_mkm2": sum(abs(error) for error in errors) / count if count else None,
        "rmse_mkm2": sqrt(sum(error**2 for error in errors) / count) if count else None,
    }


def issue_forecast(observations, origin, context_days, horizon, *, method, context_observations=None):
    """Сначала выпустить прогноз, затем присоединить факты для ретроспективы."""
    # observations содержит факты, а context_observations может содержать подстановки.
    # Подстановки разрешены на входе модели, но для базы на дату выпуска нужен реальный факт.
    history = observations if context_observations is None else context_observations
    context = context_until(history, origin, context_days)
    targets = [origin + i * ONE_DAY for i in range(1, horizon + 1)]
    persistence = observations.get(origin)
    if persistence is None:
        raise ValueError(f"На дату выпуска {origin} нет фактического наблюдения.")
    # Простая база повторяет последнее фактическое значение в каждый прогнозный день.
    # Строки этой базы также служат каркасом для результатов Chronos.
    rows = [
        {"target_date": day.isoformat(), "horizon_day": i, "persistence": persistence}
        for i, day in enumerate(targets, start=1)
    ]
    metadata = None
    if method in ("chronos", "bolt"):
        predictor = chronos_points if method == "chronos" else bolt_points
        model_points, metadata = predictor(context, targets)
        for row, point in zip(rows, model_points, strict=True):
            row.update(point)

    # Будущие факты используются исключительно после формирования прогнозных строк.
    for row, day in zip(rows, targets, strict=True):
        row["observed"] = observations.get(day)

    metrics = {"persistence": evaluate(rows, "persistence")}
    if metadata is not None:
        metrics[method] = evaluate(rows, "p50")
    return {
        "origin_date": origin.isoformat(),
        "context_start": context[0][0].isoformat(),
        "context_days": len(context),
        "units": "million km²",
        "model": metadata,
        "daily": rows,
        "metrics": metrics,
    }
