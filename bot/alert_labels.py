"""Подпись уведомления о курсе: в списке уведомлений и в сообщении о том, что оно сработало ночью."""
from . import asset_alerts, best_alerts
from .db.models import Alert
from .formatting import rate_str
from .i18n import _
from .services.sources import Source


def _cond(a: Alert) -> str:
    if a.mode == "pct" and a.threshold_pct is not None:
        return f"±{a.threshold_pct.normalize():f}%"
    if a.target is not None:
        return f"{'≥' if a.mode == 'above' else '≤'} {rate_str(a.target)}"
    return "?"


def alert_label(a: Alert) -> str:
    if asset_alerts.is_asset(a.kind):
        unit = "" if a.mode == "pct" else " " + asset_alerts.UNITS[a.kind]
        return f"{asset_alerts.code_title(a.kind, a.ccy)}, {_cond(a)}{unit}"
    if best_alerts.is_best(a.kind):
        what = _("купить") if a.side == "sale" else _("продать")
        sign = "≤" if a.side == "sale" else "≥"
        target = rate_str(a.target) if a.target is not None else "?"
        return f"{a.ccy}, ⭐ {best_alerts.title(a.kind)}, {what} {sign} {target}"
    source = Source(a.kind)
    side = "" if source is Source.NBU else ", " + (_("покупка") if a.side == "buy" else _("продажа"))
    return f"{a.ccy}, {source.title}{side}, {_cond(a)}"
