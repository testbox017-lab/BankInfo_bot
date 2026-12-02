"""Уведомления «курс выше / ниже», по курсу покупки, и кнопки под уведомлением."""
from decimal import Decimal

from bot import notifications
from bot.db import repo
from bot.keyboards import Settings, parse_spec, target_presets
from bot.services.sources import Source
from tests.test_flow import cb, env  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401  (фикстура sm)


def test_presets_are_round_and_on_the_right_side():
    above, below = target_presets(Decimal("41.85"))
    assert above == [Decimal("42.0"), Decimal("42.5"), Decimal("43.0")]
    assert below == [Decimal("41.5"), Decimal("41.0"), Decimal("40.5")]
    above, below = target_presets(Decimal("42.00"))  # ровно на пороге: его не предлагаем
    assert above[0] == Decimal("42.5") and below[0] == Decimal("41.5")
    above, _ = target_presets(Decimal("0.2781"))
    assert above[0] == Decimal("0.279")


def test_parse_spec():
    assert parse_spec("p1") == ("pct", Decimal("1"))
    assert parse_spec("a42.5") == ("above", Decimal("42.5"))
    assert parse_spec("b0.278") == ("below", Decimal("0.278"))
    for bad in ["p3", "a", "a-1", "b0", "x42", "a1e5", "a42.123456"]:
        assert parse_spec(bad) is None, bad


async def test_above_alert_fires_once_and_is_removed(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", None, Decimal("42"), mode="above", target=Decimal("42.5"))
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("5"), Decimal("42"))  # ±5% живёт рядом
    p, out = FakeProvider(), Outbox()
    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.40")
    assert await notifications.check_alerts(sm, p, out) == 0
    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.60")
    assert await notifications.check_alerts(sm, p, out) == 1
    text = out.messages[0][1]
    assert "продажа поднялась до 42.60" in text and "порог 42.50" in text
    buttons = [b.text for row in out.markups[0].inline_keyboard for b in row]
    assert buttons == ["💵 Курсы", "🔔 Уведомления"]  # разовое уже удалено, отключать нечего
    assert await notifications.check_alerts(sm, p, out) == 0
    async with sm() as s:
        (left,) = await repo.list_alerts(s, 1)
        assert left.mode == "pct"


async def test_buy_side_and_pct_alert_has_disable_button(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", None, Decimal("41"), side="buy", mode="below",
                                target=Decimal("40.5"))
        a = await repo.upsert_alert(s, 1, "mono", "USD", Decimal("1"), Decimal("40.90"), side="buy")
    p, out = FakeProvider(), Outbox()
    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("41.40")  # покупка 40.40 (спред 1), продажа выше порога
    p.sale[Source.MONO]["USD"] = Decimal("42.40")         # покупка 41.40: +1.2% к 40.90
    assert await notifications.check_alerts(sm, p, out) == 2
    texts = "\n".join(t for _, t in out.messages)
    assert "покупка опустилась до 40.40" in texts and "покупка 40.90 → 41.40" in texts
    disable = [b for m in out.markups for row in m.inline_keyboard for b in row if b.text == "🔕 Отключить"]
    assert len(disable) == 1 and disable[0].callback_data == Settings(action="alert_del", value=str(a.id)).pack()


async def test_flow_side_and_target(env):  # noqa: F811
    dp, bot, session, sm_ = env
    await dp.feed_update(bot, cb(Settings(action="alert_ccy", value="cash|USD").pack()))
    assert "Продажа" in str(session.calls[-2].reply_markup)
    await dp.feed_update(bot, cb(Settings(action="alert_side", value="cash|USD|buy").pack()))
    assert "покупка сейчас <b>41.00</b>" in session.calls[-2].text
    assert "≥ 41.5" in str(session.calls[-2].reply_markup)
    # порог, который курс уже прошёл, не принимаем
    await dp.feed_update(bot, cb(Settings(action="alert_thr", value="cash|USD|buy|a40.5").pack()))
    assert "уже выше" in session.calls[-1].text
    await dp.feed_update(bot, cb(Settings(action="alert_thr", value="cash|USD|buy|a41.5").pack()))
    assert "поднимется до 41.50" in session.calls[-2].text
    # у НБУ сразу экран порогов, без выбора покупки/продажи
    await dp.feed_update(bot, cb(Settings(action="alert_ccy", value="nbu|USD").pack()))
    assert "курс сейчас" in session.calls[-2].text
    async with sm_() as s:
        (alert,) = await repo.list_alerts(s, 1)
        assert (alert.side, alert.mode, alert.target) == ("buy", "above", Decimal("41.5"))
