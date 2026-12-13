"""Сформировать единый локальный снимок наблюдений, выпуска и уведомлений."""

from datetime import UTC, date, datetime, timedelta
from http.client import IncompleteRead
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .data import AREA_URL, parse_area
from .evaluate import date_range
from .events import KINDS, group_events, signals
from .forecast import issue_forecast
from .seasonal import SeasonalHistory


def download_area_bytes(year):
    """Скачать таблицу NASA с повторами при временном сбое сети."""
    url = AREA_URL.format(year=year)
    request = Request(url, headers={"User-Agent": "OzoneWatch-AI/2.0", "Accept": "text/plain"})
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            # Читаем максимум лимит плюс один байт, чтобы заметить слишком большой ответ.
            with urlopen(request, timeout=30) as response:
                payload = response.read(1_000_001)
            if len(payload) > 1_000_000:
                raise ValueError(f"Годовой TXT NASA за {year} превышает ожидаемый размер.")
            return payload
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            # Тайм-аут, обрыв и ответы об ошибке сервера могут быть временными.
            # Например, отсутствующий файл с кодом 404 повторными запросами не появится.
            retryable = not isinstance(error, HTTPError) or error.code in {408, 429} or 500 <= error.code < 600
            if attempt == attempts or not retryable:
                reason = error.reason if isinstance(error, URLError) else error
                raise RuntimeError(
                    f"Не удалось скачать NASA за {year} ({reason}). "
                    f"Откройте {url} в браузере и сохраните файл как "
                    f"dataset/RAW/nasa_area_{year}.txt либо повторите запуск при доступной сети."
                ) from error
            sleep(2 ** (attempt - 1))


def download_area(year):
    """Преобразовать скачанный TXT NASA в словарь наблюдений."""
    return parse_area(download_area_bytes(year).decode("utf-8-sig"), year)


def build_snapshot(observations, cutoff, method, previous):
    """Воспроизвести состояние по данным с датами не позднее cutoff."""
    # Запрошенная дата может быть позднее фактической публикации NASA. Тогда прогноз
    # стартует от самого свежего измерения, доступного к этой дате.
    available = {day: value for day, value in observations.items() if day <= cutoff}
    last = max((day for day, value in available.items() if value is not None), default=None)
    if last is None:
        raise ValueError("До выбранной даты нет наблюдений NASA.")
    current = date(last.year, 1, 1)
    history = SeasonalHistory(available)
    events = []
    coverage = {}
    # Сезонная норма использует доступную историю, а журнал строим за год последнего измерения.
    for kind in KINDS:
        timeline = list(signals(available, history, date_range(current, last), kind))
        coverage[kind] = sum(point is not None for _, point in timeline)
        events.extend(group_events(timeline, kind))
    events.sort(key=lambda event: event["detected_at"])
    # На повторном запуске те же идентификаторы остаются в журнале.
    known = {event["event_id"] for event in previous.get("events", [])}
    # В оперативном режиме берём последние 90 дней и сохраняем их рядом с выпуском на неделю.
    release = issue_forecast(available, last, 90, 7, method=method)
    recent = [
        {"date": day.isoformat(), "area_mkm2": available.get(day)}
        for day in date_range(last - timedelta(days=89), last)
    ]
    return {
        "updated_at_utc": datetime.now(UTC).isoformat(),
        "requested_date": cutoff.isoformat(),
        "first_observation": min(available).isoformat(),
        "latest_observation": last.isoformat(),
        "forecast": release,
        "recent_observations": recent,
        "source_url": AREA_URL.format(year=last.year),
        "seasonal_days_checked": coverage,
        "events": events,
        "new_event_ids": [event["event_id"] for event in events if event["event_id"] not in known],
    }


def write_snapshot(path: Path, snapshot):
    """Заменить JSON атомарно после формирования всех разделов."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # Сначала целиком пишем JSON во временный файл рядом со снимком.
        # После закрытия файла заменяем снимок, чтобы читатель не увидел половину записи.
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(snapshot, file, indent=2, ensure_ascii=False, allow_nan=False)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        # Если запись прервалась, убираем оставшийся временный файл.
        if temporary is not None:
            temporary.unlink(missing_ok=True)
