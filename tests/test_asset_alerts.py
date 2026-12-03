"""Уведомления о ценах металлов НБУ и криптовалют."""
from decimal import Decimal

from bot import notifications
from bot.db import repo
from bot.keyboards import AssetAlert, Settings, alert_kind_menu, asset_threshold_menu, target_presets
from tests.test_flow import cb, env, msg  # noqa: F401
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401


def test_presets_for_big_prices():
    above, below = target_presets(Decimal("170345"))
    assert above[0] == Decimal("171000") and below[0] == Decimal("170000")
    above, _ = target_presets(Decimal("97000"))
    assert above[0] == Decimal("97100")
    above, _ = target_presets(Decimal("41.7"))  # для валют как раньше
    assert above[0] == Decimal("42.0")


def test_menus():
    datas = [b.callback_data for row in alert_kind_menu().inline_keyboard for b in row]
    assert AssetAlert(step="code", kind="metal").pack() in datas
    kb = asset_threshold_menu("crypto", "BTC", Decimal("97000"))
    for row in kb.inline_keyboard:
        for b in row:
            assert len(b.callback_data.encode()) <= 64


async def test_set_metal_alert_and_custom_crypto(env):  # noqa: F811
    dp, bot, session, sm = env  # noqa: F811
    await dp.feed_update(bot, msg("/start"))
    await dp.feed_update(bot, cb(AssetAlert(step="thr", kind="metal", code="XAU").pack()))
    assert "Золото: сейчас <b>170 000.00</b> UAH за унцию" in session.calls[-2].text
    await dp.feed_update(bot, cb(AssetAlert(step="set", kind="metal", code="XAU", spec="a171000").pack()))
    assert "Готово" in session.calls[-2].text and "Золото, ≥ 171 000.00 UAH" in session.calls[-2].text
    # порог уже пройден
    await dp.feed_update(bot, cb(AssetAlert(step="set", kind="metal", code="XAU", spec="b171000").pack()))
    assert session.calls[-1].show_alert and "Цена уже" in session.calls[-1].text
    await dp.feed_update(bot, cb(AssetAlert(step="custom", kind="crypto", code="BTC").pack()))
    await dp.feed_update(bot, msg("3%"))
    assert "Готово" in session.calls[-1].text
    async with sm() as s:
        alerts = {a.kind: a for a in await repo.list_alerts(s, 1)}
    assert alerts["metal"].mode == "above" and alerts["metal"].target == Decimal("171000")
    assert alerts["crypto"].mode == "pct" and alerts["crypto"].baseline == Decimal("97000")


async def test_asset_alerts_fire(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "metal", "XAU", None, Decimal("170000"), mode="above", target=Decimal("171000"))
        await repo.upsert_alert(s, 1, "crypto", "BTC", Decimal("2"), Decimal("97000"))

    class Moving(FakeProvider):
        gold, btc = Decimal("170000"), Decimal("97000")

        async def metals(self):
            from datetime import date

            from bot.services.models import MetalPrice
            return [MetalPrice("XAU", "Золото", self.gold, date(2026, 12, 2))]

        async def crypto(self):
            from bot.services.crypto import CryptoPrice
            return [CryptoPrice("BTC", "Bitcoin", self.btc, None, None)]

    p, out = Moving(), Outbox()
    assert await notifications.check_alerts(sm, p, out) == 0
    p.gold, p.btc = Decimal("171500"), Decimal("99500")
    assert await notifications.check_alerts(sm, p, out) == 2
    texts = " ".join(t for _, t in out.messages)
    assert "Золото: цена поднялась до 171 500.00 UAH за унцию" in texts and "сработало и удалено" in texts
    assert "BTC (Bitcoin): цена изменилась на 2.58%: 97 000.00 → 99 500.00 USD" in texts
    buttons = [b.callback_data for kb in out.markups for row in kb.inline_keyboard for b in row]
    assert any(d.startswith("nav:metals") for d in buttons) and any(d.startswith("nav:crypto") for d in buttons)
    async with sm() as s:
        assert [a.kind for a in await repo.list_alerts(s, 1)] == ["crypto"]
    assert Settings(action="alerts").pack() in buttons


def test_asset_menu_with_seven_digit_prices():
    """Цена за миллион (биткоин в долларах, золото в гривнах при росте) не ломает кнопки порогов."""
    from decimal import Decimal

    from bot.keyboards import asset_threshold_menu, parse_spec

    kb = asset_threshold_menu("crypto", "BTC", Decimal("999999.9"))
    assert any("1000000" in b.text for row in kb.inline_keyboard for b in row)
    assert parse_spec("a1001000") == ("above", Decimal("1001000"))
