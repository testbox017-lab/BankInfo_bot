"""Настройки из Android-приложения: сводка, тихие часы, уведомления о курсе."""
from datetime import datetime, time
from decimal import Decimal

import pytest

from bot.db import repo
from tests.test_app_api import phone  # noqa: F401  (фикстура)
from tests.test_notifications import sm  # noqa: F401  (фикстура)


@pytest.fixture
async def app(phone):  # noqa: F811
    """Подключённый телефон: app(path, тело) -> (статус, ответ)."""
    token = await phone.link()

    async def call(path, body=None):
        return await phone.call(path, token, "GET" if body is None else "POST", json=body)
    call.phone = phone
    return call


async def test_defaults(app):
    status, s = await app("settings?lang=uk")
    assert status == 200 and s["alerts"] == [] and s["quiet"] is None and s["daily"]["time"] is None
    assert "cash" in s["daily"]["sources"] and s["daily"]["ccys"] == ["USD", "EUR", "PLN", "GBP"]
    assert [a["kind"] for a in s["assets"]] == ["metal", "crypto"] and s["assets"][0]["codes"][0]["code"] == "XAU"
    assert {o["id"]: o["title"] for o in s["daily"]["source_options"]}["metals"] == "Метали"


async def test_daily_and_quiet_are_saved(app):
    status, s = await app("settings", {"daily_time": "08:30", "weekdays": True, "digest_ccys": ["EUR", "USD"],
                                       "digest_sources": ["week", "nbu"], "quiet": [23, 8]})
    assert status == 200 and s["quiet"] == [23, 8]
    assert (s["daily"]["time"], s["daily"]["weekdays"]) == ("08:30", True)
    assert s["daily"]["ccys"] == ["USD", "EUR"] and s["daily"]["sources"] == ["nbu", "week"]  # порядок как в боте
    async with app.phone.sm() as db:
        user = await repo.get_user(db, 1)
        assert user.daily_time == time(8, 30) and (user.quiet_from, user.quiet_to) == (23, 8)

    _, s = await app("settings", {"daily_time": None})  # остальное не меняется
    assert s["daily"]["time"] is None and s["quiet"] == [23, 8] and s["daily"]["weekdays"]
    assert (await app("settings", {"quiet": None}))[1]["quiet"] is None


@pytest.mark.parametrize(("body", "error"), [
    ({}, "bad_field"), ({"lang": "uk"}, "bad_field"), ([1], "bad_json"),
    ({"daily_time": "25:00"}, "bad_time"), ({"daily_time": "8:30"}, "bad_time"), ({"daily_time": 830}, "bad_time"),
    ({"weekdays": 1}, "bad_weekdays"), ({"digest_sources": []}, "bad_sources"), ({"digest_sources": ["x"]}, "bad_sources"),
    ({"digest_ccys": [["USD"]]}, "bad_ccys"), ({"digest_ccys": "USD"}, "bad_ccys"),
    ({"quiet": [8, 8]}, "bad_quiet"), ({"quiet": [0, 24]}, "bad_quiet"), ({"quiet": [True, 5]}, "bad_quiet"),
])
async def test_bad_settings_change_nothing(app, body, error):
    if isinstance(body, dict) and body and error not in ("bad_field", "bad_quiet"):
        body = {"quiet": [22, 7], **body}
    assert await app("settings", body) == (400, {"error": error})
    assert (await app("settings"))[1]["quiet"] is None


async def test_alerts(app):
    assert (await app("alerts/value?kind=cash&ccy=USD&side=buy"))[1] == {"value": "41"}
    status, s = await app("alerts", {"kind": "cash", "ccy": "USD", "side": "buy", "threshold": "41,5"})
    assert status == 200 and [a["label"] for a in s["alerts"]] == ["USD, ПриватБанк, наличный, покупка, ≥ 41.50"]
    await app("alerts", {"kind": "cash", "ccy": "USD", "side": "sale", "threshold": "1.5%"})
    await app("alerts", {"kind": "crypto", "ccy": "BTC", "threshold": "90000"})
    _, s = await app("alerts", {"kind": "best_cash", "ccy": "USD", "side": "sale", "threshold": "40"})
    assert {a["group"] for a in s["alerts"]} == {"bank", "best", "asset"}
    assert {a["label"]: a["once"] for a in s["alerts"]}["USD, ПриватБанк, наличный, продажа, ±1.5%"] is False
    # порог для линии на графике; у «изменится на %» его нет
    assert {(a["kind"], a["ccy"], a["side"]): a["target"] for a in s["alerts"]} == {
        ("cash", "USD", "buy"): "41.5", ("cash", "USD", "sale"): None, ("crypto", "BTC", "sale"): "90000", ("best_cash", "USD", "sale"): "40"}
    async with app.phone.sm() as db:
        by_kind = {(a.kind, a.side): a for a in await repo.list_alerts(db, 1)}
        assert by_kind["crypto", "sale"].mode == "below" and by_kind["crypto", "sale"].baseline == 97000
        assert by_kind["best_cash", "sale"].mode == "below" and by_kind["cash", "buy"].target == Decimal("41.5")

    # тот же вид заменяет прежнее, и ночная отметка прежнего порога стирается
    async with app.phone.sm() as db:
        alert = next(a for a in await repo.list_alerts(db, 1) if a.kind == "crypto")
        alert.night_at = datetime(2026, 12, 1)
        await db.commit()
    _, s = await app("alerts", {"kind": "crypto", "ccy": "BTC", "threshold": "91000"})
    (btc,) = [a for a in s["alerts"] if a["group"] == "asset"]
    assert "91 000" in btc["label"] and not btc["night"]

    _, s = await app("alerts/delete", {"id": btc["id"]})
    assert len(s["alerts"]) == 3
    assert (await app("alerts/delete", {"id": btc["id"]}))[0] == 200  # уже удалено: не ошибка


async def test_foreign_alert_is_safe(app):
    async with app.phone.sm() as db:
        await repo.upsert_user(db, 2, 2, "b")
        foreign = await repo.upsert_alert(db, 2, "cash", "USD", Decimal(1), Decimal(42))
        assert (await app("alerts/delete", {"id": foreign.id}))[1]["alerts"] == []
        assert len(await repo.list_alerts(db, 2)) == 1


async def test_nbu_has_one_side(app):
    _, s = await app("alerts", {"kind": "nbu", "ccy": "USD", "side": "buy", "threshold": "45"})
    assert [a["label"] for a in s["alerts"]] == ["USD, НБУ, официальный, ≥ 45.00"]


@pytest.mark.parametrize(("body", "error"), [
    ({"kind": "x", "ccy": "USD", "threshold": "1"}, "bad_target"), ({"ccy": "USD", "threshold": "1"}, "bad_target"),
    ({"kind": "crypto", "ccy": "USD", "threshold": "1"}, "bad_target"),
    ({"kind": "best_cash", "ccy": "JPY", "threshold": "1"}, "bad_target"),
    ({"kind": "cash", "ccy": "USD", "side": "x", "threshold": "1"}, "bad_side"),
    ({"kind": "cash", "ccy": "USD", "side": ["buy"], "threshold": "1"}, "bad_side"),
    ({"kind": "cash", "ccy": "USD", "threshold": "abc"}, "bad_threshold"), ({"kind": "cash", "ccy": "USD"}, "bad_threshold"),
    ({"kind": "cash", "ccy": "USD", "threshold": "60%"}, "bad_threshold"),
    ({"kind": "best_cash", "ccy": "USD", "threshold": "1%"}, "bad_threshold"),
    ({"kind": "cash", "ccy": "USD", "threshold": "42"}, "already_reached"),
    ({"kind": "best_cash", "ccy": "USD", "side": "sale", "threshold": "50"}, "already_reached"),
    ({"kind": "best_cash", "ccy": "USD", "side": "buy", "threshold": "30"}, "already_reached"),
])
async def test_bad_alerts(app, body, error):
    assert await app("alerts", body) == (400, {"error": error})
    assert (await app("settings"))[1]["alerts"] == []


async def test_no_rate_and_bad_id(app):
    assert await app("alerts/value?kind=mono&ccy=GBP") == (503, {"error": "source_unavailable"})
    app.phone.deps.provider.down = True
    assert (await app("alerts", {"kind": "cash", "ccy": "USD", "threshold": "50"}))[0] == 503
    for bad in (None, "1", True, 0, 2**40):
        assert await app("alerts/delete", {"id": bad}) == (400, {"error": "bad_id"})
