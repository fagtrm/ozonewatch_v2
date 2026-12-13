"""Различает нетипичную площадь и нетипичное изменение за семь суток."""

from datetime import timedelta

from .data import AREA_URL
from .seasonal import weekly_change

# Версия правила входит в идентификатор события, а две метрики проверяются отдельно.
RULE_VERSION = "seasonal-p05-p95-2days-v1"
KINDS = ("area", "weekly_change")


def signals(observations, history, days, kind):
    """Создать последовательность сравнений и явно пометить пропуски."""
    for day in days:
        # Сравниваем либо саму площадь, либо разницу между сегодняшней площадью
        # и площадью семь дней назад. Для этих величин строятся свои границы.
        value = (
            observations.get(day) if kind == "area" else weekly_change(observations, day)
        )
        bounds = history.reference(day, day.year, kind)
        # None вместо записи означает, что сравнение выполнить нельзя.
        # direction=None внутри записи означает, что факт есть и он в пределах нормы.
        if value is None or bounds is None:
            yield day, None
            continue

        lower, upper = bounds["lower"], bounds["upper"]
        # При нулевом историческом разбросе сотые доли не включают оповещение.
        margin = 0.10 if lower == upper else 0.0
        direction = None
        if value > upper + margin:
            direction = "high"
        elif value < lower - margin:
            direction = "low"
        yield day, {
            "date": day.isoformat(),
            "value": value,
            "lower": lower,
            "upper": upper,
            "n": bounds["n"],
            "years": bounds["years"],
            "direction": direction,
            "area_mkm2": observations.get(day),
            "area_7_days_before_mkm2": observations.get(day - timedelta(days=7)),
        }


def group_events(timeline, kind):
    """Открыть эпизод после двух календарных выходов одного направления."""
    events = []
    # candidate — первый выход за границу. active — событие, которое подтвердилось.
    candidate = active = None
    for day, point in timeline:
        if point is None:
            # Пропуск разрывает последовательность. Уже подтверждённое событие ждёт данных.
            candidate = None
            if active:
                active["status"] = "waiting_for_data"
            continue

        direction = point["direction"]
        if active is not None:
            # Пока показатель выходит в ту же сторону, продлеваем событие.
            # Возврат в норму или выход в другую сторону завершает старый эпизод.
            if active["direction"] == direction:
                active["status"] = "active"
                active["last_outside"] = point["date"]
                active["n_outside"] += 1
                continue
            active["status"] = "closed"
            active["closed_at"] = day.isoformat()
            active = None
        if direction is None:
            candidate = None
            continue

        if candidate is not None:
            # Аномалия подтверждается, если второй выход произошёл на следующий день
            # и в ту же сторону. Один резкий день остаётся кандидатом.
            prev_day, first = candidate
            if first["direction"] == direction and day - prev_day == timedelta(days=1):
                start = first["date"]
                # Повторный запуск даст тот же идентификатор, если правило и начало не изменились.
                # Отдельно храним первый выход и следующий день, когда появился сигнал.
                active = {
                    "event_id": f"{RULE_VERSION}:{kind}:{direction}:{start}",
                    "kind": kind,
                    "direction": direction,
                    "started_at": start,
                    "detected_at": day.isoformat(),
                    "last_outside": day.isoformat(),
                    "closed_at": None,
                    "status": "active",
                    "n_outside": 2,
                    "first": first,
                    "confirmation": point,
                    "source_url": AREA_URL.format(year=day.year),
                    "action": "Проверить карту NASA и решить, включать ли эпизод в обзор.",
                }
                events.append(active)
                candidate = None
                continue
        candidate = (day, point)
    return events
