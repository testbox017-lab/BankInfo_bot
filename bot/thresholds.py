"""Порог уведомления, написанный пользователем: в чате бота или в приложении."""
from decimal import Decimal

from .keyboards import TARGET_RE

# Порог в процентах: до 50% (больше не бывает и не влезет в Numeric(6, 2))
MAX_PCT = Decimal(50)


def parse_threshold(text: str) -> tuple[str, Decimal] | None:
    """«41.85» или «41,85» -> ("level", 41.85); «1.5%» -> ("pct", 1.5). None, если не похоже на порог."""
    raw = text.strip().replace(",", ".").replace(" ", "")
    pct = raw.endswith("%")
    raw = raw.removesuffix("%")
    if not TARGET_RE.match(raw):
        return None
    value = Decimal(raw)
    if pct:  # в базе сотые доли: «0.001%» стало бы нулём, и сообщение приходило бы на каждой проверке
        value = value.quantize(Decimal("0.01"))
    if value <= 0 or (pct and value > MAX_PCT):
        return None
    return ("pct" if pct else "level", value)
