"""Построить графики для отчёта по сохранённому архиву NASA."""

from datetime import date, timedelta

from .evaluate import date_range
from .seasonal import SeasonalHistory, weekly_change


def plot_forecast(observations, release, *, comparison=None):
    """Показать историю слева, прогнозы и проверочные факты справа."""
    import matplotlib.pyplot as plt

    # 45 дней на рисунке — удобный фрагмент истории для чтения, а длина входа модели
    # может быть больше. Вертикальная линия показывает границу между историей и прогнозом.
    origin = date.fromisoformat(release["origin_date"])
    history = list(date_range(origin - timedelta(days=44), origin))
    rows = release["daily"]
    dates = [date.fromisoformat(row["target_date"]) for row in rows]
    fig, axis = plt.subplots(figsize=(11, 4), layout="constrained")
    axis.plot(history, [observations.get(day) for day in history], label="Наблюдения NASA")
    axis.axvline(origin, linestyle=":", color="gray", label="Дата выпуска")
    axis.plot(dates, [row["persistence"] for row in rows], "--", label="Последнее наблюдение")
    if release["model"]:
        axis.plot(dates, [row["p50"] for row in rows], color="tab:green", label="Chronos-2, медиана")
        # Ширина полосы показывает разброс прогноза по дням, а не значения прошлых сезонов.
        axis.fill_between(dates, [row["p10"] for row in rows], [row["p90"] for row in rows],
                          color="tab:green", alpha=0.15, label="Интервал p10–p90")
    if comparison:
        axis.plot(dates, [row["p50"] for row in comparison["daily"]],
                  color="tab:purple", label="Chronos-Bolt Tiny, медиана")
    # Точки после даты выпуска показываем только там, где фактические данные уже опубликованы.
    known = [(day, row["observed"]) for day, row in zip(dates, rows, strict=True)
             if row["observed"] is not None]
    if known:
        fact_dates, facts = zip(*known)
        axis.scatter(fact_dates, facts, color="black", zorder=3, label="Факт после выпуска")
    axis.set(xlabel="Дата", ylabel="Площадь, млн км²")
    axis.grid(alpha=0.2)
    axis.legend(fontsize=9)
    # Возвращаем рисунок вызывающему коду, который решает, отображать его или сохранять.
    return fig


def plot_event(observations):
    """Разобрать один подтверждённый эпизод на двух шкалах."""
    import matplotlib.pyplot as plt

    # Обе панели показывают один период, чтобы можно было сопоставить площадь
    # и её изменение на дату подтверждения эпизода.
    history = SeasonalHistory(observations)
    days = list(date_range(date(2024, 8, 11), date(2024, 8, 31)))
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(10, 6), layout="constrained")
    for ax, kind, label in zip(
        axes, ("area", "weekly_change"), ("Площадь, млн км²", "Изменение за 7 дней, млн км²"),
        strict=True,
    ):
        bounds = [history.reference(day, 2024, kind) for day in days]
        values = [
            observations.get(day) if kind == "area" else weekly_change(observations, day)
            for day in days
        ]
        # Голубая полоса берётся из прошлых сезонов, оранжевая отмечает даты события.
        # NaN оставляет разрыв там, где сезонную границу рассчитать нельзя.
        ax.fill_between(days, [r["lower"] if r else float("nan") for r in bounds],
                        [r["upper"] if r else float("nan") for r in bounds],
                        color="#bfd8e6", label="Исторический диапазон p5–p95")
        ax.plot(days, values, color="#185673", marker="o", markersize=3, label="NASA, 2024")
        ax.axvspan(date(2024, 8, 20), date(2024, 8, 24), color="#e79845", alpha=0.22,
                   label="Эпизод 20–23 августа")
        ax.set_ylabel(label)
        ax.grid(axis="y", alpha=0.2)
    axes[0].legend(loc="upper left")
    axes[-1].set_xticks(days[::3], [day.strftime("%d.%m") for day in days[::3]])
    fig.suptitle("Антарктида · необычно слабое развитие озоновой дыры")
    return fig
