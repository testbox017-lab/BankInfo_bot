"""Тихие часы: в это время (по Киеву) уведомления о курсе не приходят.

Уведомление «±%» просто проверяется снова после тихих часов. Разовое («≥», «≤», лучший курс),
сработавшее ночью, запоминается (alerts.night_at) и приходит, когда тихие часы закончатся:
с текущим курсом, а если порог уже не держится, коротким сообщением о том, что ночью он сработал.
"""
from .i18n import _

# Готовые варианты (с, до): кнопки в настройках
PRESETS = [(22, 7), (22, 8), (23, 7), (23, 8), (0, 7), (0, 9)]


def is_quiet(start: int | None, end: int | None, hour: int) -> bool:
    """hour: текущий час по Киеву. Промежуток может переходить через полночь (23–8)."""
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def code(start: int, end: int) -> str:
    """«2308» для кнопки."""
    return f"{start:02d}{end:02d}"


def parse(value: str) -> tuple[int, int] | None:
    if len(value) == 4 and value.isdigit():
        start, end = int(value[:2]), int(value[2:])
        if (start, end) in PRESETS:
            return start, end
    return None


def title(start: int | None, end: int | None) -> str:
    if start is None or end is None:
        return _("выключены")
    return f"{start:02d}:00–{end:02d}:00"
