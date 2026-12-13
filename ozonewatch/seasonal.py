"""Сезонная норма площади и недельного изменения по завершённым годам."""

from datetime import date, timedelta
from statistics import median


def weekly_change(observations, day):
    """Разница площадей в млн км² между датой и днём за семь суток до неё."""
    # Два измерения нужны на точных календарных датах. По одному из них рост не посчитать.
    current = observations.get(day)
    past = observations.get(day - timedelta(days=7))
    return None if current is None or past is None else current - past


def percentile(sorted_values, probability):
    """Линейная интерполяция между соседними порядковыми статистиками."""
    # Для p5 ищем позицию на 5% длины отсортированного ряда.
    # Если позиция лежит между двумя наблюдениями, берём промежуточное значение.
    index = probability * (len(sorted_values) - 1)
    lower = int(index)
    upper = min(lower + 1, len(sorted_values) - 1)
    return sorted_values[lower] + (index - lower) * (
        sorted_values[upper] - sorted_values[lower]
    )


class SeasonalHistory:
    def __init__(self, observations):
        # Запоминаем наблюдения по датам и список доступных лет.
        # В _windows будем хранить готовые выборки для повторных запросов.
        self.observations = observations
        self._years = sorted({day.year for day in observations})
        self._windows = {}

    def reference(self, day, cutoff_year, kind="area", *, tail=0.05):
        """Вернуть сезонное окно ±7 дней, используя даты до cutoff_year."""
        # Ключ учитывает день месяца, год отсечения и показатель. Сами значения
        # можно переиспользовать, даже если для оценки нужны другие процентили.
        key = (day.month, day.day, cutoff_year, kind)
        if key not in self._windows:
            self._windows[key] = self._collect(day, cutoff_year, kind)
        values, years = self._windows[key]
        # Одного или двух прошлых сезонов недостаточно для устойчивых границ.
        if len(years) < 5:
            return None
        # По умолчанию границы p5 и p95 нужны для эпизодов. Медиана служит сезонным прогнозом.
        return {
            "lower": percentile(values, tail),
            "median": median(values),
            "upper": percentile(values, 1 - tail),
            "n": len(values),
            "years": years,
        }

    def _collect(self, day, cutoff_year, kind):
        # Опорный високосный год сохраняет окно для 29 февраля.
        # В невисокосных годах отсутствующий 29 февраля пропускается.
        anchor = date(2000, day.month, day.day)
        values, years = [], []
        for year in self._years:
            if year >= cutoff_year:
                break
            season = []
            for offset in range(-7, 8):
                calendar_day = anchor + timedelta(days=offset)
                try:
                    # Смещение года сохраняет дни по обе стороны от конца декабря.
                    historical = calendar_day.replace(year=year + calendar_day.year - 2000)
                except ValueError:
                    continue
                if historical.year >= cutoff_year:
                    continue
                value = (
                    weekly_change(self.observations, historical)
                    if kind == "weekly_change"
                    else self.observations.get(historical)
                )
                if value is not None:
                    season.append(value)
            # Окно обычно содержит 15 дней. Требуем хотя бы 10 измерений в каждом сезоне.
            if len(season) >= 10:
                years.append(year)
                values.extend(season)
        return sorted(values), years
