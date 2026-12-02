"""Уведомление о лучшем курсе среди всех банков."""
from decimal import Decimal

from sqlalchemy import select

from bot import notifications
from bot.db import repo
from bot.db.models import Alert
from bot.keyboards import BestAlert, Settings, alert_kind_menu
from tests.test_flow import cb, env  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401  (фикстура sm)


def test_callback_data_fits_and_is_checked():
    assert len(BestAlert(step="set", kind="best_card", ccy="USD", side="sale", target="12345.12345").pack()) <= 64
    assert "bst:" in str(alert_kind_menu())
    for bad in ["bst:set:best_cash:USD:sale:", "bst:side:best_cash:XYZ::", "bst:ccy:best_x:::"]:
        try:
            BestAlert.unpack(bad)
        except (ValueError, TypeError):
            continue
        raise AssertionError(bad)


async def test_create_best_alert_in_bot(env):  # noqa: F811
    dp, bot, session, sm_ = env
    await dp.feed_update(bot, cb(Settings(action="alert_new").pack()))
    await dp.feed_update(bot, cb(BestAlert(step="ccy", kind="best_cash").pack()))
    await dp.feed_update(bot, cb(BestAlert(step="side", kind="best_cash", ccy="USD").pack()))
    await dp.feed_update(bot, cb(BestAlert(step="thr", kind="best_cash", ccy="USD", side="sale").pack()))
    screen = session.calls[-2]
    assert "42.00" in screen.text and "ПриватБанк" in screen.text  # в FakeProvider наличные есть только у Привата
    assert "≤ 41.5" in str(screen.reply_markup) and "≥" not in str(screen.reply_markup)
    # порог хуже текущего курса не принимаем
    await dp.feed_update(bot, cb(BestAlert(step="set", kind="best_cash", ccy="USD", side="sale", target="43").pack()))
    assert "уже 42.00" in session.calls[-1].text
    await dp.feed_update(bot, cb(BestAlert(step="set", kind="best_cash", ccy="USD", side="sale", target="41.5").pack()))
    assert "Готово" in session.calls[-2].text and "лучший курс, наличные" in session.calls[-2].text
    async with sm_() as s:
        alert = (await s.scalars(select(Alert))).one()
    assert (alert.kind, alert.side, alert.mode, alert.target) == ("best_cash", "sale", "below", Decimal("41.5"))


async def test_best_alert_fires_once(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "best_cash", "USD", None, Decimal("43"), side="sale", mode="below", target=Decimal("42.5"))
        await repo.upsert_alert(s, 1, "best_cash", "USD", None, Decimal("41"), side="buy", mode="above", target=Decimal("41.5"))
    out = Outbox()
    assert await notifications.check_alerts(sm, FakeProvider(), out) == 1
    text = out.messages[0][1]
    assert "купить" in text and "42.00" in text and "ПриватБанк" in text and "сработало" in text
    async with sm() as s:
        left = list(await s.scalars(select(Alert)))
    assert [(a.side, a.mode) for a in left] == [("buy", "above")]  # не сработавшее осталось
    assert await notifications.check_alerts(sm, FakeProvider(), Outbox()) == 0
