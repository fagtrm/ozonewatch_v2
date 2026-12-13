"""Загрузка, проверка и сохранение датасета в папках RAW и processed."""

import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .data import AREA_URL, read_area_rows
from .imputation import export_filled, fill_history
from .paths import ARCHIVE, PROCESSED, RAW, RUNS
from .quality import ISSUE_COLUMNS, audit_daily, write_csv
from .update import download_area_bytes


def fetch_years(years):
    """Записать полученный TXT без изменений. Уже скачанный файл берём с диска."""
    RAW.mkdir(parents=True, exist_ok=True)
    for year in years:
        path = RAW / f"nasa_area_{year}.txt"
        if path.is_file():
            try:
                read_area_rows(path.read_text(encoding="utf-8-sig"), year)
            except ValueError as error:
                raise ValueError(f"Не удалось прочитать {path}: {error} Замените файл оригинальным TXT NASA.") from error
            yield path, AREA_URL.format(year=year)
            continue

        payload = download_area_bytes(year)
        try:
            # Проверяем структуру TXT. Дубли и подозрительные значения оставляем для аудита.
            read_area_rows(payload.decode("utf-8-sig"), year)
        except ValueError as error:
            raise ValueError(f"NASA вернула неверный TXT за {year}: {error}") from error

        # Переименовываем только готовый файл, чтобы прерванная запись не стала частью RAW.
        temporary = None
        try:
            with NamedTemporaryFile(dir=RAW, prefix=f".{path.stem}.", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        yield path, AREA_URL.format(year=year)


def load_input(source="raw", *, first_year=2005, last_year=2025):
    """Вернуть компактный CSV как байты, сохранив происхождение загруженных строк."""
    # Два источника приводим к одному формату, чтобы подготовка и оценка работали одинаково.
    if source == "snapshot":
        if not ARCHIVE.is_file():
            raise FileNotFoundError("Локальная выписка отсутствует. Скачайте данные командой python app.py fetch "
                                    "и используйте источник raw.")
        return ARCHIVE.read_bytes()
    if source != "raw":
        raise ValueError(f"Неизвестный источник: {source}.")
    if first_year > last_year:
        raise ValueError("Начальный год должен быть не позже конечного.")

    text = StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(("date", "area_mkm2"))
    for year in range(first_year, last_year + 1):
        path = RAW / f"nasa_area_{year}.txt"
        if not path.is_file():
            raise FileNotFoundError(f"Нет dataset/RAW/{path.name}. Выполните python app.py fetch "
                                    f"--start {first_year} --end {last_year}.")
        payload = path.read_text(encoding="utf-8-sig")
        # Сохраняем повторяющиеся строки до аудита. Если собрать словарь здесь,
        # одинаковые даты схлопнутся и проверка качества их пропустит.
        missing, rows = read_area_rows(payload, year)
        for day, area in rows:
            try:
                # У разных TXT могут быть разные маркеры. В общем CSV используем -9999.0.
                marker = float(area) == missing
            except ValueError:
                # Подозрительное значение сохраняем. Аудит отметит строку как некорректную.
                marker = False
            writer.writerow((day, "-9999.0" if marker else area))
    return text.getvalue().encode("utf-8")


def prepare_dataset(payload):
    """Сохранить проверенный календарь, подстановки и журнал качества."""
    # audit_daily возвращает фактический ряд. Пропуски в нём остаются пустыми.
    quality, observed, issues = audit_daily(payload.decode("utf-8-sig"))
    # Подстановки нужны модели на входе. Ошибку считаем по отдельному ряду observed.
    model_input, provenance = fill_history(observed, "carry")
    # Первый CSV оставляет пустые дни. Во втором помечено, откуда взялась каждая подстановка.
    years = f"{min(observed).year}_{max(observed).year}"
    prepared_path = PROCESSED / f"nasa_area_{years}_prepared.csv"
    imputed_path = PROCESSED / f"nasa_area_{years}_imputed.csv"
    write_csv(prepared_path, ("date", "area_mkm2"), observed.items())
    export_filled(imputed_path, observed, model_input, provenance)
    write_csv(RUNS / "dataset_issues.csv", ISSUE_COLUMNS, issues)
    # Контрольная сумма связывает отчёт качества с конкретной версией входного CSV.
    quality["input_sha256"] = sha256(payload).hexdigest()
    quality["prepared_file"] = prepared_path.name
    quality["imputed_file"] = imputed_path.name
    (RUNS / "dataset_quality.json").write_text(
        json.dumps(quality, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return observed, model_input, quality


def stored_observations(source="raw"):
    """Прочитать фактический ряд для журнала и оперативного выпуска."""
    # Эти команды используют ту же проверку, что и prepare, без записи файлов и заполнения.
    _, observed, _ = audit_daily(load_input(source).decode("utf-8-sig"))
    return observed
