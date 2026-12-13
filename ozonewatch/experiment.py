"""Подтверждённые результаты и повтор полного исторического эксперимента."""

from hashlib import sha256
import json

from .evaluate import run_backtest
from .imputation import POLICIES, compare_on_common_pairs, run_imputation_backtest
from .paths import REPORTS, RUNS


def overall(report, method):
    """Взять метрику по всем горизонтам 1–7 дней сразу."""
    # В таблице есть итоговая строка и строки отдельных горизонтов. Итог помечен None.
    return next(row for row in report["metrics"]
                if row["method"] == method and row["horizon_day"] is None)


def saved_results(payload):
    """Проверить, что сохранённые числа относятся именно к загруженному архиву."""
    # Сравниваем контрольную сумму самих байтов, чтобы отклонить отчёт от другой версии данных.
    # Сначала ищем подходящую пару отчётов от локального пересчёта.
    digest = sha256(payload).hexdigest()
    for directory in (RUNS, REPORTS):
        try:
            imputation = json.loads((directory / "imputation-experiment.json").read_text(encoding="utf-8"))
            comparison = json.loads((directory / "compare-test-summary.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        if (imputation["test_by_variant"]["365_filled"]["sha256"] == digest
                and comparison["input"]["sha256"] == digest):
            return imputation, comparison
    raise ValueError("Для этих данных нет сохранённых результатов. Установите RUN_FULL_BACKTEST = True "
                     "в ноутбуке или выполните python app.py results --recalculate.")


def recalculate_results(observed, payload):
    """Подобрать заполнение на валидации, затем посчитать метрики на отложенных сезонах."""
    # observed содержит фактический ряд, а payload нужен для привязки отчётов к архиву.
    progress = {"carry": "перенос последнего измерения",
                "seasonal_after_3": "перенос и сезонная медиана"}
    validation = {}
    for policy in POLICIES:
        print(f"Валидация 2019–2022: {progress[policy]}...", flush=True)
        validation[policy] = run_imputation_backtest(observed, "validation", policy)

    # Оба способа заполнения оцениваем на одних парах. Выбор делаем до просмотра теста.
    matched_validation = compare_on_common_pairs(validation)
    validation_mae = {
        policy: overall({"metrics": metrics}, "chronos")["mae_mkm2"]
        for policy, metrics in matched_validation["by_strategy"].items()
    }
    if any(mae is None for mae in validation_mae.values()):
        raise ValueError("Для выбора способа заполнения нужны наблюдения на сезонах 2019–2022.")
    selected = min(validation_mae, key=validation_mae.get)

    # В первом тесте меняется способ подготовки 365 дней истории.
    # Во втором обе модели получают одинаковый исходный контекст из 90 дней.
    print("Тест 2023–2025: исходный и заполненный контекст по 365 дней...", flush=True)
    strict = run_imputation_backtest(observed, "test", "strict")
    filled = run_imputation_backtest(observed, "test", selected)
    common = compare_on_common_pairs({"strict": strict, "filled": filled})
    print("Тест 2023–2025: обе модели и базовые методы с 90 днями истории...", flush=True)
    comparison = run_backtest(observed, "test", 90, method="compare")
    digest = sha256(payload).hexdigest()
    comparison["input"] = {"sha256": digest}

    # Храним сводные метрики. Полные списки прогнозов нужны только для пересечения пар.
    result = {
        "selection": {"strategy": selected, "mae_mkm2": validation_mae},
        "validation_comparison": matched_validation,
        "test_by_variant": {
            "365_strict": {key: value for key, value in strict.items() if key != "pairs"},
            "365_filled": {key: value for key, value in filled.items() if key != "pairs"},
        },
        "test_common_long_context": common,
    }
    comparison.pop("pairs")
    result["test_by_variant"]["365_filled"]["sha256"] = digest
    # Результаты нового прогона идут в runs, чтобы сохранить опубликованные отчёты для сравнения.
    RUNS.mkdir(parents=True, exist_ok=True)
    for name, report in (("imputation-experiment.json", result), ("compare-test-summary.json", comparison)):
        (RUNS / name).write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    return result, comparison
