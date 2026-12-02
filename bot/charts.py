"""Рисует график курса в PNG (matplotlib, без GUI)."""
import io
from datetime import datetime, timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from .history import ChartData  # noqa: E402

# Палитра: первая серия синяя, вторая оранжевая; текст и сетка нейтральные
SERIES_COLORS = ["#257de0", "#f47230"]
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"


def render(data: ChartData, title: str, tz, footer: str = "UAH, построено {when}") -> bytes:
    """footer: подпись внизу (переведённая), {when} заменяется временем построения."""
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=120)
    fig.patch.set_facecolor("white")
    for series, color in zip(data.series, SERIES_COLORS, strict=False):
        xs = [x.astimezone(tz) for x in series.xs]
        ax.plot(xs, series.ys, color=color, linewidth=2, drawstyle="steps-post", label=series.label)
        if series.ys:
            ax.annotate(
                f"{series.ys[-1]:.4f}".rstrip("0").rstrip(".") if series.ys[-1] < 1 else f"{series.ys[-1]:.2f}",
                xy=(xs[-1], series.ys[-1]), xytext=(6, 0), textcoords="offset points",
                va="center", fontsize=10, color=TEXT,
            )

    ax.set_title(title, loc="left", fontsize=13, color=TEXT, pad=12)
    ax.set_xlim(data.start.astimezone(tz), data.end.astimezone(tz) + (data.end - data.start) * 0.08)
    span = data.end - data.start
    if span <= timedelta(days=10):
        ax.xaxis.set_major_locator(mdates.DayLocator(tz=tz))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m", tz=tz))
    else:
        locator = mdates.AutoDateLocator(tz=tz, maxticks=8)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m" if span <= timedelta(days=120) else "%m.%Y", tz=tz))
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelsize=9, length=0)
    ax.yaxis.get_major_formatter().set_useOffset(False)
    if len(data.series) > 1:
        ax.legend(loc="upper left", frameon=False, fontsize=10, labelcolor=TEXT, ncols=len(data.series))
    fig.text(0.99, 0.01, footer.format(when=f"{datetime.now(tz):%d.%m.%Y %H:%M}"), ha="right", fontsize=8, color=TEXT_MUTED)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def has_enough_points(data: ChartData) -> bool:
    """Нужно хотя бы час истории, иначе график из одной точки бессмыслен."""
    return any(len(s.xs) >= 2 and s.xs[-1] - s.xs[0] >= timedelta(hours=1) for s in data.series)
