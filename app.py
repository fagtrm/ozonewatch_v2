"""Текстовый интерфейс проекта OzoneWatch AI 2.0."""

# Этот файл связывает команды терминала с функциями из пакета ozonewatch.
# Здесь читаем параметры и печатаем результаты. Подготовка данных и прогноз находятся в пакете.
import argparse
from datetime import date
import json
from pathlib import Path
import sys

from ozonewatch.data import parse_area, parse_excerpt
from ozonewatch.dataset import fetch_years, load_input, prepare_dataset, stored_observations
from ozonewatch.evaluate import run_events
from ozonewatch.experiment import overall, recalculate_results, saved_results
from ozonewatch.forecast import issue_forecast
from ozonewatch.imputation import fill_history
from ozonewatch.models import check_models
from ozonewatch.paths import RUNS
from ozonewatch.quality import audit_daily
from ozonewatch.update import build_snapshot, download_area, write_snapshot

# Короткие ключи совпадают с ключами в отчётах. Подписи справа читает человек.
NAMES = {
    "chronos": "Chronos-2",
    "bolt": "Chronos-Bolt Tiny",
    "persistence": "Последнее наблюдение",
    "seasonal": "Сезонная медиана",
}


def format_area(value):
    """Округлить площадь для консоли. Прочерк означает отсутствие факта."""
    # 0.000 — измеренная площадь, поэтому проверяем именно None.
    return "—" if value is None else f"{value:.3f}"


def print_forecast(report):
    """Вывести дату выпуска, прогноз, интервал, факт и ошибки одной таблицей."""
    model = report["model"]
    method = model["id"] if model else NAMES["persistence"]
    print(f"Выпуск {report['origin_date']} | история {report['context_days']} дней | {method}")
    print("Площадь, млн км²")
    print(f"{'Дата':12} {'Прогноз':>9} {'p10':>9} {'p90':>9} {'Факт NASA':>10} {'Простая база':>12}")
    # Для Chronos печатаем медиану p50, для простого метода — факт на дату выпуска.
    # У простого метода отсутствуют границы интервала, а у свежего выпуска могут отсутствовать факты.
    for row in report["daily"]:
        print(f"{row['target_date']:12} {format_area(row.get('p50', row['persistence'])):>9} "
              f"{format_area(row.get('p10')):>9} {format_area(row.get('p90')):>9} "
              f"{format_area(row['observed']):>10} {format_area(row['persistence']):>12}")
    for method, metrics in report["metrics"].items():
        print(f"{NAMES[method]}: MAE {format_area(metrics['mae_mkm2'])}, "
              f"RMSE {format_area(metrics['rmse_mkm2'])}, проверено дат {metrics['n_pairs']}")


def print_results(result, comparison):
    """Показать прирост числа пар отдельно от сравнения ошибок."""
    variants = result["test_by_variant"]
    before = overall(variants["365_strict"], "chronos")
    after = overall(variants["365_filled"], "chronos")
    baseline = overall(variants["365_filled"], "persistence")
    # Сначала берём пересечение пар до и после заполнения. Сравнение на пересечении
    # показывает изменение ошибки при одном наборе дат, независимо от прироста покрытия.
    common = result["test_common_long_context"]
    previous_mae = overall({"metrics": common["by_strategy"]["strict"]}, "chronos")["mae_mkm2"]
    new_mae = overall({"metrics": common["by_strategy"]["filled"]}, "chronos")["mae_mkm2"]
    print("Тест: август–ноябрь 2023–2025, прогноз на 1–7 дней")
    print(f"365 дней истории | пар до заполнения: {before['n_pairs']} | после: {after['n_pairs']}")
    print(f"На {common['n_common_pairs']} общих парах MAE до/после: "
          f"{format_area(previous_mae)} / {format_area(new_mae)} млн км²")
    print(f"На расширенном наборе MAE Chronos-2 / простой базы: "
          f"{format_area(after['mae_mkm2'])} / {format_area(baseline['mae_mkm2'])} млн км²")
    # У двух моделей здесь одинаковый 90-дневный вход. None обозначает итог по всем горизонтам.
    print("\nСравнение с 90 днями истории")
    for row in comparison["metrics"]:
        if row["horizon_day"] is None:
            print(f"{NAMES[row['method']]:24} | пар: {row['n_pairs']:4} | "
                  f"MAE: {format_area(row['mae_mkm2'])} млн км²")


def add_source_options(parser):
    """Общие параметры команд, работающих с архивом или годовыми TXT."""
    # Годы уточняют диапазон локальных TXT. Режим snapshot берёт весь комплектный CSV.
    parser.add_argument("--source", choices=("snapshot", "raw"), default="raw",
                        help="raw — годовые файлы NASA, snapshot — ранее сохранённая локальная выписка")
    parser.add_argument("--start", type=int, default=2005, help="первый год для RAW")
    parser.add_argument("--end", type=int, default=2025, help="последний год для RAW")


def main(argv=None):
    # argparse разбирает команду, проверяет допустимые значения и показывает справку.
    # При обычном запуске argv приходит из терминала, а при вызове из Python его можно передать явно.
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    fetch = commands.add_parser("fetch", help="скачать годовые TXT NASA в dataset/RAW")
    fetch.add_argument("--start", type=int, default=2005)
    fetch.add_argument("--end", type=int, default=2025)
    add_source_options(commands.add_parser("prepare", help="проверить и подготовить датасет"))
    models = commands.add_parser("models", help="проверить наличие двух моделей")
    models.add_argument("--download", action="store_true", help="скачать недостающие файлы")
    forecast = commands.add_parser("forecast", help="показать семидневный прогноз")
    add_source_options(forecast)
    # Значение по умолчанию воспроизводит учебный выпуск, для которого известны последующие факты.
    forecast.add_argument("--as-of", type=date.fromisoformat, default=date(2025, 9, 15))
    forecast.add_argument("--method", choices=("chronos", "bolt", "persistence"), default="chronos")
    forecast.add_argument("--context-days", type=int, choices=(90, 365), default=365)
    results = commands.add_parser("results", help="показать результаты сравнения")
    add_source_options(results)
    results.add_argument("--recalculate", action="store_true", help="полностью пересчитать эксперимент")
    events = commands.add_parser("events", help="показать архивные эпизоды")
    events.add_argument("--year", type=int, choices=(2023, 2024, 2025))
    update = commands.add_parser("update", help="выпустить прогноз на актуальную дату")
    update.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    # Обновление может работать только по архиву, по указанному TXT или скачать данные само.
    source = update.add_mutually_exclusive_group()
    source.add_argument("--archive-only", action="store_true")
    source.add_argument("--nasa-txt", type=Path)
    update.add_argument("--method", choices=("chronos", "persistence"), default="chronos")
    args = parser.parse_args(argv)
    try:
        return dispatch(args, parser)
    except (ValueError, OSError, ImportError, RuntimeError) as error:
        # Код 1 сообщает оболочке, что команда завершилась ошибкой.
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1


def dispatch(args, parser):
    """Направить каждую команду к тому же коду, который использует ноутбук."""
    if not args.command:
        parser.print_help()
    elif args.command == "fetch":
        if args.start > args.end:
            raise ValueError("Начальный год должен быть не позже конечного.")
        for path, url in fetch_years(range(args.start, args.end + 1)):
            print(f"{path.name} | {url}", flush=True)
    elif args.command == "prepare":
        # Функция сохраняет CSV и журнал на диск. В консоли достаточно сводки проверок.
        _, _, quality = prepare_dataset(load_input(args.source, first_year=args.start, last_year=args.end))
        print(f"Наблюдений: {quality['observations']} | пропусков: {quality['missing_after_preparation']} | "
              f"дат с дублями: {quality['duplicate_dates']}")
        print("Подготовленные CSV: dataset/processed/ | отчёт проверки: runs/")
    elif args.command == "models":
        statuses = check_models(download=args.download)
        for model in statuses:
            print(f"{model['model']} | models/{model['folder']} | {model['missing'] or 'файлы найдены'}")
        return int(any(model["missing"] for model in statuses))
    elif args.command == "forecast":
        # В прогноз передаём два ряда. Подстановки заполняют вход модели,
        # а исходные измерения остаются основой для простого прогноза и оценки.
        payload = load_input(args.source, first_year=args.start, last_year=args.end)
        _, observed, _ = audit_daily(payload.decode("utf-8-sig"))
        history, _ = fill_history(observed, "carry")
        print_forecast(issue_forecast(observed, args.as_of, args.context_days, 7,
                                      method=args.method, context_observations=history))
    elif args.command == "results":
        # Сохранённые результаты подходят только к тому архиву, на котором их считали.
        # Полный пересчёт запускается по явному флагу, так как требует многих выпусков моделей.
        payload = load_input(args.source, first_year=args.start, last_year=args.end)
        if args.recalculate:
            observed, _, _ = prepare_dataset(payload)
            print_results(*recalculate_results(observed, payload))
        else:
            print_results(*saved_results(payload))
    elif args.command == "events":
        # Фильтр года ограничивает вывод уже рассчитанных тестовых событий.
        events = run_events(stored_observations(), "test")["events"]
        for event in events:
            if args.year is None or event["detected_at"].startswith(str(args.year)):
                kind = "площадь" if event["kind"] == "area" else "изменение за 7 дней"
                direction = "выше нормы" if event["direction"] == "high" else "ниже нормы"
                point = event["confirmation"]
                print(f"{event['detected_at']} | {kind} {direction} | "
                      f"{point['value']:.2f} при границах {point['lower']:.2f}…{point['upper']:.2f} млн км²")
    elif args.command == "update":
        print_forecast(update_forecast(args))
    return 0


def update_forecast(args):
    """Добавить свежие наблюдения и обновить журнал. Для файла указывают год в --as-of."""
    observed = stored_observations()
    if args.nasa_txt is not None:
        observed.update(parse_area(args.nasa_txt.read_text(encoding="utf-8-sig"), args.as_of.year))
    elif not args.archive_only:
        # Для свежей даты дополняем архив годами, которых в нём ещё нет.
        # При выборе исторической даты обновляем год, к которому она относится.
        last_year = max(observed).year
        for year in range(min(args.as_of.year, last_year + 1), args.as_of.year + 1):
            observed.update(download_area(year))

    # Снимок хранит прежние идентификаторы событий. По ним отличаем новые сигналы.
    path = RUNS / "latest.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    snapshot = build_snapshot(observed, args.as_of, args.method, previous)
    write_snapshot(path, snapshot)
    print(f"Последнее наблюдение: {snapshot['latest_observation']} | "
          f"новых эпизодов: {len(snapshot['new_event_ids'])} | журнал: runs/latest.json")
    return snapshot["forecast"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
