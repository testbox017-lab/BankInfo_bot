import os
from datetime import datetime, time
from decimal import Decimal

import pytest

from bot import notifications
from bot.db import repo
from bot.db.engine import create_tables, make_engine, make_sessionmaker
from bot.db.models import Base
from bot.keyboards import (
    alert_ccy_menu,
    alert_kind_menu,
    alert_message_menu,
    alert_side_menu,
    alert_threshold_menu,
    alerts_menu,
    chart_menu,
    converter_menu,
    daily_menu,
    main_menu,
    rates_menu,
    settings_menu,
)
from bot.services.models import CurrencyRate, MetalPrice
from bot.services.sources import Source


class FakeProvider:
    def __init__(self):
        self.sale = {Source.PRIVAT_CASH: {"USD": Decimal("42.00"), "EUR": Decimal("49.00")},
                     Source.PRIVAT_CASHLESS: {"USD": Decimal("41.80")},
                     Source.MONO: {"USD": Decimal("41.90"), "PLN": Decimal("11.50")},
                     Source.NBU: {"USD": Decimal("41.70"), "JPY": Decimal("0.2781")}}

    async def rates(self, source):
        spread = 0 if source is Source.NBU else 1
        return [CurrencyRate(c, "UAH", v - spread, v) for c, v in self.sale.get(source, {}).items()]

    async def nbu_history(self, ccy, days, today):
        from datetime import timedelta
        return [(today - timedelta(days=days - i), Decimal("41") + Decimal(i) / 10) for i in range(days + 1)]

    async def metals(self):
        return [MetalPrice("XAU", "Золото", Decimal("170000"), datetime(2026, 12, 1).date())]

    async def crypto(self):
        from bot.services.crypto import CryptoPrice
        return [CryptoPrice("BTC", "Bitcoin", Decimal("97000"), Decimal("4045000"), Decimal("1.5"))]


@pytest.fixture
async def sm():
    engine = make_engine(os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:"))
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
    await create_tables(engine)
    yield make_sessionmaker(engine)
    await engine.dispose()


class Outbox:
    def __init__(self):
        self.messages = []
        self.markups = []

    async def __call__(self, chat_id, text, reply_markup=None):
        self.messages.append((chat_id, text))
        self.markups.append(reply_markup)


async def test_daily_sent_only_at_chosen_time(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        await repo.set_daily_time(s, 1, time(9, 0), datetime(2026, 12, 1, 8, 0))
    out = Outbox()
    p = FakeProvider()
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 8, 59)) == 0
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 0)) == 1
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 1)) == 0  # сегодня уже отправили
    chat, text = out.messages[0]
    assert chat == 100
    assert "наличный" in text and "безналичный" in text and "Золото" in text
    assert "Монобанк" in text and "НБУ" in text and "JPY" not in text  # в сводке только основные валюты


async def test_alert_fires_once_and_resets_baseline(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("42.00"))
    p, out = FakeProvider(), Outbox()

    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.30")  # +0.71% — меньше порога
    assert await notifications.check_alerts(sm, p, out) == 0

    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.50")  # +1.19%
    assert await notifications.check_alerts(sm, p, out) == 1
    assert "USD" in out.messages[0][1] and "42.50" in out.messages[0][1]

    # базовое значение сдвинулось, повторно не шлём
    assert await notifications.check_alerts(sm, p, out) == 0
    async with sm() as s:
        (alert,) = await repo.list_alerts(s, 1)
        assert alert.baseline == Decimal("42.50")

    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.00")  # -1.18% — падение тоже считается
    assert await notifications.check_alerts(sm, p, out) == 1
    assert "📉" in out.messages[1][1]


async def test_alert_upsert_and_delete(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("42"))
        a = await repo.upsert_alert(s, 1, "cash", "USD", Decimal("2"), Decimal("43"))
        alerts = await repo.list_alerts(s, 1)
        assert len(alerts) == 1 and alerts[0].threshold_pct == Decimal("2")
        await repo.delete_alert(s, 2, a.id)  # чужое не удаляется
        assert len(await repo.list_alerts(s, 1)) == 1
        await repo.delete_alert(s, 1, a.id)
        assert await repo.list_alerts(s, 1) == []


def test_callback_data_fits_telegram_limit():
    kbs = [main_menu(), settings_menu(), daily_menu(), alerts_menu([(10**9, "x")]), alert_kind_menu(),
           *(rates_menu(s) for s in Source),
           chart_menu(Source.PRIVAT_CASHLESS, "USD", 365, ["USD", "EUR", "PLN", "GBP", "CHF", "CZK"]),
           converter_menu(Source.PRIVAT_CASHLESS, "USD", "sell", ["USD", "EUR", "PLN", "GBP", "CHF", "CZK"]),
           alert_ccy_menu(Source.PRIVAT_CASHLESS, ["USD", "EUR", "PLN", "GBP"]),
           alert_threshold_menu(Source.PRIVAT_CASHLESS, "USD", "sale", Decimal("41.85")),
           alert_threshold_menu(Source.PRIVAT_CASHLESS, "JPY", "buy", Decimal("0.2781")),
           alert_side_menu(Source.PRIVAT_CASHLESS, "USD"), alert_message_menu(Source.PRIVAT_CASHLESS, 10**9)]
    for kb in kbs:
        for row in kb.inline_keyboard:
            for btn in row:
                assert len(btn.callback_data.encode()) <= 64, btn.callback_data


async def test_alert_for_nbu_and_mono(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "nbu", "USD", Decimal("1"), Decimal("41.00"))
        await repo.upsert_alert(s, 1, "mono", "PLN", Decimal("5"), Decimal("11.50"))
    out = Outbox()
    assert await notifications.check_alerts(sm, FakeProvider(), out) == 1
    assert "НБУ" in out.messages[0][1] and "курс 41.00 → 41.70" in out.messages[0][1]


async def test_digest_can_include_crypto():
    from bot.constants import KYIV
    text = await notifications.build_digest(FakeProvider(), datetime(2026, 12, 2, 9, 0, tzinfo=KYIV), sources=["crypto"])
    assert "Криптовалюты" in text and "BTC" in text


class FlakyOutbox(Outbox):
    """Первые fail отправок падают с сетевой ошибкой Telegram, дальше доставляются."""

    def __init__(self, fail: int):
        super().__init__()
        self.fail = fail

    async def __call__(self, chat_id, text, reply_markup=None):
        from aiogram.exceptions import TelegramNetworkError
        if self.fail:
            self.fail -= 1
            raise TelegramNetworkError(None, "Request timeout error")
        await super().__call__(chat_id, text, reply_markup)


async def test_one_shot_alert_survives_network_failure(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", None, Decimal("42"), mode="above", target=Decimal("42.5"))
        await repo.upsert_alert(s, 1, "mono", "USD", Decimal("1"), Decimal("41"))
    p, out = FakeProvider(), FlakyOutbox(fail=2)
    p.sale[Source.PRIVAT_CASH]["USD"] = Decimal("42.60")
    # оба сообщения не дошли: разовое уведомление не удаляется, у «±%» база прежняя
    assert await notifications.check_alerts(sm, p, out) == 0
    async with sm() as s:
        alerts = {a.kind: a for a in await repo.list_alerts(s, 1)}
        assert set(alerts) == {"cash", "mono"} and alerts["mono"].baseline == Decimal("41")
    # на следующей проверке связь есть: оба приходят, разовое удаляется
    assert await notifications.check_alerts(sm, p, out) == 2
    async with sm() as s:
        assert [a.kind for a in await repo.list_alerts(s, 1)] == ["mono"]


async def test_daily_retried_after_network_failure(sm):
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.set_daily_time(s, 1, time(9, 0), datetime(2026, 12, 1, 8, 0))
    p, out = FakeProvider(), FlakyOutbox(fail=1)
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 0)) == 0
    assert out.messages == []
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 1)) == 1
    assert len(out.messages) == 1
    assert await notifications.send_daily(sm, p, out, datetime(2026, 12, 1, 9, 2)) == 0  # второй раз не шлём


async def test_blocked_user_still_disables_notifications(sm):
    from aiogram.exceptions import TelegramForbiddenError

    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("41"))

    async def send(chat_id, text, reply_markup=None):
        raise TelegramForbiddenError(None, "Forbidden: bot was blocked by the user")

    assert await notifications.check_alerts(sm, FakeProvider(), send) == 1
    async with sm() as s:
        assert await repo.list_alerts(s, 1) == []
