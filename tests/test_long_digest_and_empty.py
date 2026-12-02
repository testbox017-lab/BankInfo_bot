"""Длинная сводка, длинные настройки сводки и пустой ответ банка."""
from datetime import datetime, time
from decimal import Decimal

import pytest

from bot import digest_prefs, notifications
from bot.db import repo
from bot.messages import split_message
from bot.services import provider as provider_mod
from bot.services import sites
from bot.services.models import CurrencyRate
from bot.services.provider import DataProvider, EmptyRates
from bot.services.sources import Source
from tests.test_notifications import Outbox, sm  # noqa: F401  (фикстура sm)

MON = datetime(2026, 11, 30, 9, 0)
CCYS = ["USD", "EUR", "PLN", "GBP", "CHF", "CZK"]


class AllBanks:
    """Каждый источник отдает все валюты: самая длинная сводка, какую можно настроить."""

    async def rates(self, source):
        return [CurrencyRate(c, "UAH", Decimal("44.123"), Decimal("45.456")) for c in CCYS]

    async def metals(self):
        return []


def test_split_keeps_blocks_whole_and_fits_limit():
    blocks = [f"<b>Курсы: банк {i}</b>\n\n" + "\n".join(f"строка {j}" * 5 for j in range(20)) for i in range(8)]
    text = "☀️ <b>Ежедневная сводка</b>\n\n" + "\n\n".join(blocks)
    parts = split_message(text, limit=1500)
    assert len(parts) > 1 and all(len(p) <= 1500 for p in parts)
    assert "\n\n".join(parts) == text  # ничего не потеряли
    for p in parts[1:]:
        assert p.startswith("<b>Курсы:")  # блок банка не разрезан пополам
    assert split_message("коротко") == ["коротко"]


def test_split_cuts_huge_block_by_lines():
    text = "<b>Один блок</b>\n" + "\n".join("x" * 50 for _ in range(200))
    parts = split_message(text, limit=1000)
    assert all(len(p) <= 1000 for p in parts) and "\n".join(parts) == text


async def test_full_digest_is_sent_in_several_messages(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.set_daily_time(s, 1, time(9, 0), MON.replace(hour=8))
        await repo.update_digest(s, 1, digest_sources=",".join(digest_prefs.SOURCE_KEYS), digest_ccys=",".join(CCYS))
    out = Outbox()
    assert await notifications.send_daily(sm, AllBanks(), out, MON) == 1
    assert len(out.messages) >= 2 and all(len(t) <= 4096 for _, t in out.messages)
    assert {c for c, _ in out.messages} == {100}
    assert out.messages[0][1].startswith("☀️")


async def test_all_digest_sources_fit_in_db(sm):  # noqa: F811
    # на PostgreSQL VARCHAR(64) не вмещал полный список источников (112 символов)
    full = ",".join(digest_prefs.SOURCE_KEYS + ["crypto", "future_source_x"])
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.update_digest(s, 1, digest_sources=full)
    async with sm() as s:
        assert (await repo.get_user(s, 1)).digest_sources == full


USD = CurrencyRate("USD", "UAH", Decimal("45.10"), Decimal("45.60"))


async def test_empty_table_is_not_fresh(monkeypatch):
    pages = [
        {Source.PUMB_CASH: [USD], Source.PUMB_CARD: [USD]},
        {Source.PUMB_CASH: [USD], Source.PUMB_CARD: []},  # разметка карточной таблицы поменялась
    ]

    async def fetch_bank(session, bank):
        return pages.pop(0)

    monkeypatch.setattr(sites, "fetch_bank", fetch_bank)
    p = DataProvider(0)
    monkeypatch.setattr(sites, "MIN_TTL", 0)  # каждый вызов идет на «сайт»
    try:
        assert await p.rates(Source.PUMB_CARD) == [USD]
        first = p.freshness(Source.PUMB_CARD)
        assert first is not None
        assert await p.rates(Source.PUMB_CASH) == [USD]  # второй ответ: наличные есть, карты пусто
        assert await p.rates(Source.PUMB_CARD) == [USD]  # показываем прошлый курс
        assert p.freshness(Source.PUMB_CARD) == first     # и время прошлого курса: через час мониторинг напишет
        assert p.freshness(Source.PUMB_CASH) >= first
    finally:
        await p.close()


async def test_empty_without_history_raises(monkeypatch):
    async def fetch_bank(session, bank):
        return {Source.PUMB_CASH: [USD], Source.PUMB_CARD: []}

    monkeypatch.setattr(sites, "fetch_bank", fetch_bank)
    monkeypatch.setattr(provider_mod, "RETRY_DELAY", 0)
    p = DataProvider(300)
    try:
        with pytest.raises(EmptyRates):
            await p.rates(Source.PUMB_CARD)
        assert p.freshness(Source.PUMB_CARD) is None
        assert await p.rates(Source.PUMB_CASH) == [USD]
    finally:
        await p.close()
