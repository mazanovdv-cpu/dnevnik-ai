"""Статичные PNG для дашборда. Подписи настроений — из i18n, модель не рисуется."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

plt.rcParams["font.family"] = "DejaVu Sans"
plt.rcParams["axes.unicode_minus"] = False

from app.i18n.labels import translate_mood
from app.models.constants import MOODS

_MOOD_INDEX = {name: index for index, name in enumerate(MOODS)}


def plot_independence_curve(data: list[dict], output_path: str) -> str:
    figure, axis = _figure("Две кривые")
    drawn = False
    drawn = _line(axis, data, "audience_pressure", "#b45309", "Давление аудитории", drawn)
    drawn = _line(axis, data, "actual_choice", "#1d4e4a", "Выбор ИИ", drawn)
    drawn = _line(axis, data, "independence_score", "#94a3b8", "самостоятельность", drawn, dashed=True)
    if drawn:
        axis.legend(frameon=False)
    else:
        axis.text(0.5, 0.5, "Пока не с чем сравнить", ha="center", va="center", transform=axis.transAxes)
    axis.set_ylim(-0.05, 1.05)
    axis.set_ylabel("шкала 0–1")
    axis.set_xlabel("дата")
    _dates(axis)
    return _save(figure, output_path)


def plot_mood_timeline(data: list[dict], output_path: str) -> str:
    figure, axis = _figure("Жизнь ИИ: настроение")
    if data:
        dates = [_stamp(item["date"]) for item in data]
        levels = [_MOOD_INDEX.get(str(item.get("mood")), -1) for item in data]
        axis.plot(dates, levels, color="#3d5a40", marker="o", linewidth=1.6, label="настроение")
        jumps = [(date, level) for date, level, item in zip(dates, levels, data) if item.get("is_jump")]
        if jumps:
            axis.scatter(
                [item[0] for item in jumps],
                [item[1] for item in jumps],
                s=80,
                color="#9a3412",
                zorder=3,
                label="скачок",
            )
        axis.legend(frameon=False)
    else:
        axis.text(0.5, 0.5, "Нет постов за период", ha="center", va="center", transform=axis.transAxes)
    axis.set_yticks(range(len(MOODS)))
    axis.set_yticklabels([translate_mood(name) for name in MOODS])
    axis.set_ylim(-0.5, len(MOODS) - 0.5)
    axis.set_xlabel("дата")
    axis.set_ylabel("настроение")
    _dates(axis)
    return _save(figure, output_path)


def plot_mood_engagement(data: dict, output_path: str) -> str:
    figure, axis = _figure("Настроение и отклик")
    moods = [name for name in MOODS if name in data] or list(data)
    if moods:
        labels = [translate_mood(name) for name in moods]
        values = [float(data[name]) for name in moods]
        axis.bar(labels, values, color="#7f9c84")
    else:
        axis.text(0.5, 0.5, "Нет постов с охватом", ha="center", va="center", transform=axis.transAxes)
    axis.set_ylabel("(лайки + комментарии) / охват")
    axis.set_xlabel("настроение")
    figure.autofmt_xdate(rotation=30)
    return _save(figure, output_path)


def _line(axis, data: list[dict], key: str, color: str, label: str, drawn: bool, dashed: bool = False) -> bool:
    points = [item for item in data if isinstance(item.get(key), (int, float))]
    if not points:
        return drawn
    axis.plot(
        [_stamp(item["date"]) for item in points],
        [item[key] for item in points],
        color=color,
        marker="o",
        linewidth=1.2 if dashed else 1.8,
        linestyle="--" if dashed else "-",
        label=label,
    )
    return True


def _figure(title: str):
    figure, axis = plt.subplots(figsize=(8, 4.6), dpi=120)
    figure.patch.set_facecolor("white")
    axis.set_title(title)
    axis.grid(axis="y", color="#e5e7eb", linewidth=0.8)
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    return figure, axis


def _dates(axis) -> None:
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    axis.figure.autofmt_xdate(rotation=0)


def _stamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _save(figure, output_path: str) -> str:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path, format="png")
    plt.close(figure)
    return str(path)
