"""Небольшие синтетические ряды для проверки логики проекта."""

from datetime import date

from ozonewatch.evaluate import date_range


def constant_history(first_year=2018, last_year=2025):
    """Достаточно прошлых сезонов, чтобы рассчитать сезонные границы."""
    return {day: 10.0 for day in date_range(date(first_year, 1, 1), date(last_year, 12, 31))}
