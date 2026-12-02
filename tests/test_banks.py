"""Новые банки (страницы сайтов) и экран сравнения."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from bot.formatting import best_of, format_compare
from bot.keyboards import Cmp, compare_menu, converter_menu, rates_menu
from bot.services import sites
from bot.services.models import CurrencyRate
from bot.services.sources import Source, bank_sources, kind_sources
from tests.test_flow import cb, env, msg  # noqa: F401  (env — фикстура)

D = Decimal

# Текст страницы ПУМБ, как его видит браузер: таблица «тільки готівковий обмін» и коммерческий курс
PUMB_HTML = """
<html><head><script>var x = {"USD": 1};</script><style>.a{}</style></head><body>
<div class="single-page-rate" id="single-page-rate-1">
  <h3>Курс валют* <span>01.12.2026</span></h3>
  <table><tr><th>Пара валют</th><th>Купівля</th><th>Продаж</th></tr>
    <tr><td>USD</td><td>45.10</td><td>45.70</td></tr>
    <tr><td>EUR</td><td>49.30</td><td>50.00</td></tr>
    <tr><td>GBP</td><td>58.50</td><td>59.90</td></tr>
    <tr><td>PLN</td><td>10.850</td><td>11.150</td></tr>
  </table><p>*тільки готівковий валютообмін</p>
</div>
<div id="single-page-rate-2"><h3>Комерційний курс</h3>
  <table><tr><th>валюта</th><th>купівля</th><th>продаж</th></tr>
    <tr><td>USD</td><td>45.20</td><td>45.70</td></tr></table>
</div>
</body></html>
"""

UKRSIB_LABELLED = """
<div class="tabs"><span>UKRSIB online</span><span>У касі</span></div>
<div class="rate"><b>USD</b>
  <p>Купівля online <span>45.02</span></p><p>Купівля готівкою <span>44.85</span></p>
  <p>Продаж online <span>45.44</span></p><p>Продаж готівкою <span>45.45</span></p><p>НБУ <span>45.07</span></p>
</div>
<div class="rate"><b>EUR</b>
  <p>Купівля online <span>49.05</span></p><p>Купівля готівкою <span>48.90</span></p>
  <p>Продаж online <span>49.75</span></p><p>Продаж готівкою <span>49.80</span></p><p>НБУ <span>49.17</span></p>
</div>
<p>Цей курс актуальний станом на 02.12.2026</p>
"""

UKRSIB_TABLE = """
<table><tr><th></th><th>Купівля online</th><th>Купівля готівкою</th><th>Продаж online</th>
<th>Продаж готівкою</th><th>НБУ</th></tr>
<tr><td>USD</td><td>45,02</td><td>44,85</td><td>45,44</td><td>45,45</td><td>45,07</td></tr>
<tr><td>EUR</td><td>49,05</td><td>48,90</td><td>49,75</td><td>49,80</td><td>49,17</td></tr></table>
"""


def test_pumb_cash_and_commercial():
    got = sites.parse_pumb(PUMB_HTML)
    cash = {r.ccy: (r.buy, r.sale) for r in got[Source.PUMB_CASH]}
    assert cash == {"USD": (D("45.10"), D("45.70")), "EUR": (D("49.30"), D("50.00")),
                    "GBP": (D("58.50"), D("59.90")), "PLN": (D("10.850"), D("11.150"))}
    assert [(r.ccy, r.buy, r.sale) for r in got[Source.PUMB_CARD]] == [("USD", D("45.20"), D("45.70"))]


# Разметка коммерческого курса с живой страницы ПУМБ (02.12.2026)
PUMB_LIVE_COMMERCIAL = """
<a href="#single-page-rate-2" class="single-page-rate_head-link j-exchange-rate-link">
    Комерційний курс</a>
<div class="exchange-rate j-exchange-rate-body" id="single-page-rate-2"><table><tr>
    <td>USD</td>
    <td data-comcurrency-USDBuy>45.10</td>
    <td data-comcurrency-USDSell>45.60</td></tr></table>
<script>if($(`[data-comcurrency-${rate}`)) { $(`[data-comcurrency-${rate}`).text(currencyCommercial[rate]) }</script>
</div>
"""


def test_pumb_commercial_from_live_markup():
    cash_table = PUMB_HTML.split('<div id="single-page-rate-2">')[0]
    got = sites.parse_pumb(cash_table + cash_table + PUMB_LIVE_COMMERCIAL)
    assert [(r.ccy, r.buy, r.sale) for r in got[Source.PUMB_CARD]] == [("USD", D("45.10"), D("45.60"))]
    assert len(got[Source.PUMB_CASH]) == 4


def test_pumb_duplicated_cash_table_is_not_commercial():
    cash_table = PUMB_HTML.split('<div id="single-page-rate-2">')[0]
    got = sites.parse_pumb(cash_table + cash_table + PUMB_HTML)  # таблица выведена ещё раз
    assert [(r.ccy, r.buy) for r in got[Source.PUMB_CARD]] == [("USD", D("45.20"))]
    assert sites.parse_pumb(cash_table + cash_table)[Source.PUMB_CARD] == []


@pytest.mark.parametrize("html", [UKRSIB_LABELLED, UKRSIB_TABLE])
def test_ukrsib_cash_and_online(html):
    got = sites.parse_ukrsib(html)
    assert {r.ccy: (r.buy, r.sale) for r in got[Source.UKRSIB_CASH]} == {
        "USD": (D("44.85"), D("45.45")), "EUR": (D("48.90"), D("49.80"))}
    assert {r.ccy: (r.buy, r.sale) for r in got[Source.UKRSIB_CARD]} == {
        "USD": (D("45.02"), D("45.44")), "EUR": (D("49.05"), D("49.75"))}


@pytest.mark.parametrize("parse", [sites.parse_pumb, sites.parse_ukrsib])
def test_changed_page_raises(parse):
    with pytest.raises(sites.ParseError):
        parse("<html><body>Сайт на обслуговуванні 02.12.2026</body></html>")


def test_implausible_numbers_are_skipped():
    # покупка выше продажи или спред больше 20% — это не курс
    got = sites.parse_pumb("<td>USD</td><td>45.10</td><td>45.70</td> <td>EUR</td><td>60</td><td>50</td>")
    assert [r.ccy for r in got[Source.PUMB_CASH]] == ["USD"]


def test_source_groups():
    assert bank_sources("privat") == [Source.PRIVAT_CASH, Source.PRIVAT_CASHLESS]
    assert bank_sources("ukrsib") == [Source.UKRSIB_CASH, Source.UKRSIB_CARD]
    assert kind_sources("cash") == [Source.PRIVAT_CASH, Source.PUMB_CASH, Source.UKRSIB_CASH, Source.ABANK_CASH,
                                    Source.OSCHAD_CASH, Source.EXCHANGE]
    assert kind_sources("card") == [Source.PRIVAT_CASHLESS, Source.MONO, Source.PUMB_CARD, Source.UKRSIB_CARD,
                                    Source.ABANK_CARD, Source.OTP_CARD]
    assert all(len(s.value) <= 16 for s in Source)  # колонка в БД String(16)


def _r(ccy, buy, sale):
    return CurrencyRate(ccy, "UAH", D(buy), D(sale))


NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def test_compare_marks_best_and_skips_stale():
    rows = [
        (Source.PRIVAT_CASH, _r("USD", "45.00", "45.60"), NOW),
        (Source.PUMB_CASH, _r("USD", "45.10", "45.70"), NOW),
        (Source.UKRSIB_CASH, _r("USD", "45.30", "45.40"), NOW - timedelta(hours=5)),  # старые данные
    ]
    text = format_compare("USD", "cash", rows, D("45.07"), NOW)
    assert "Купить USD дешевле всего: <b>ПриватБанк</b>, 45.60" in text
    assert "Продать USD дороже всего: <b>ПУМБ</b>, 45.10" in text
    assert "45.40*" in text and "банк сейчас не отвечает" in text
    assert "НБУ: 45.07" in text


def test_compare_ties_and_missing_bank():
    rows = [
        (Source.PRIVAT_CASH, _r("USD", "45.00", "45.60"), NOW),
        (Source.PUMB_CASH, _r("USD", "45.00", "45.60"), NOW),
        (Source.UKRSIB_CASH, None, None),
    ]
    cheapest, _, dearest, _ = best_of(rows, NOW)
    assert cheapest == dearest == [Source.PRIVAT_CASH, Source.PUMB_CASH]
    assert "Укрсиббанк" in format_compare("USD", "cash", rows, None, NOW)


def test_scraped_data_not_stale_within_cache_window():
    rows = [(Source.PUMB_CASH, _r("USD", "45.10", "45.70"), NOW - timedelta(minutes=25))]
    assert "*" not in format_compare("USD", "cash", rows, None, NOW)


def test_keyboards():
    kb = str(rates_menu(Source.UKRSIB_CARD))
    for title in ("ПриватБанк", "Монобанк", "ПУМБ", "✅ Укрсиббанк", "НБУ", "Наличный", "✅ Безналичный"):
        assert title in kb
    assert "Наличный" not in str(rates_menu(Source.MONO))
    assert "✅ EUR" in str(compare_menu("EUR", "card")) and "✅ 💳" in str(compare_menu("EUR", "card"))
    assert "Укрсиб нал" in str(converter_menu(Source.PRIVAT_CASH, "USD", "buy", ["USD"]))
    assert Cmp.unpack(Cmp(ccy="USD", kind="card").pack()).kind == "card"


async def test_compare_screen_in_bot(env):  # noqa: F811
    dp, bot, session, sm = env
    provider = dp["provider"]
    provider.sale[Source.PUMB_CASH] = {"USD": D("41.50")}
    provider.sale[Source.UKRSIB_CASH] = {"USD": D("42.50")}
    await dp.feed_update(bot, msg("/compare"))
    text = session.calls[-1].text
    assert "ПУМБ" in text and "Укрсиббанк" in text
    assert "дешевле всего: <b>ПУМБ</b>, 41.50" in text
    await dp.feed_update(bot, cb(Cmp(ccy="USD", kind="card").pack()))
    assert "карта / онлайн" in session.calls[-2].text and "Монобанк" in session.calls[-2].text


# --- А-Банк: скрипт с главной страницы, сохранённой с сервера 02.12.2026 -----------------

ABANK_PAGE = (__import__("pathlib").Path(__file__).parent / "fixtures" / "abank.html").read_text(encoding="utf-8")


def test_abank_real_page():
    got = sites.parse_abank(ABANK_PAGE)
    cash = {r.ccy: (r.buy, r.sale) for r in got[Source.ABANK_CASH]}
    card = {r.ccy: (r.buy, r.sale) for r in got[Source.ABANK_CARD]}
    assert cash == {"EUR": (D("49.2"), D("49.9")), "USD": (D("44.9"), D("45.6"))}
    assert card == {"EUR": (D("49"), D("49.72")), "USD": (D("44.9"), D("45.43"))}  # EUR/USD пропущены


def test_abank_broken_page():
    with pytest.raises(sites.ParseError):
        sites.parse_abank("<html>Схоже, цієї сторінки немає</html>")
    with pytest.raises(sites.ParseError):
        sites.parse_abank('<script>x = {"exchangeRates":{"data":[], "processing": "oops"}}</script>')
    with pytest.raises(sites.ParseError):
        sites.parse_abank('<script>x = {"exchangeRates":{"data":[{"rateA": 1, "rateB": </script>')


def test_abank_in_menus():
    assert bank_sources("abank") == [Source.ABANK_CASH, Source.ABANK_CARD]
    assert Source.ABANK_CASH in kind_sources("cash") and Source.ABANK_CARD in kind_sources("card")
    texts = [b.text for row in rates_menu(Source.ABANK_CARD).inline_keyboard for b in row]
    assert "✅ А-Банк" in texts


# --- Ощадбанк: фрагмент страницы 404, сохранённой с сервера 02.12.2026 -----------------------

OSCHAD_PAGE = (__import__("pathlib").Path(__file__).parent / "fixtures" / "oschad404.html").read_text(encoding="utf-8")
INCAPSULA = '<html><head><script src="/_Incapsula_Resource?SWJIYLWA=1"></script><body></body></html>'


def test_oschad_real_page():
    got = sites.parse_oschad(OSCHAD_PAGE)
    assert {r.ccy: (r.buy, r.sale) for r in got[Source.OSCHAD_CASH]} == {
        "USD": (D("44.95"), D("45.45")), "EUR": (D("48.90"), D("49.70"))}


def test_oschad_order_of_sides_does_not_matter():
    html = 'header:{currency:{USD:{in:{number:"44.1",icon:h},out:{number:"44.6",icon:h}}},logo:E'
    assert sites.parse_oschad(html)[Source.OSCHAD_CASH] == [CurrencyRate("USD", "UAH", D("44.1"), D("44.6"))]


def test_oschad_incapsula_stub():
    with pytest.raises(sites.ParseError):
        sites.parse_oschad(INCAPSULA)


def test_oschad_in_menus():
    assert bank_sources("oschad") == [Source.OSCHAD_CASH]
    texts = [b.text for row in rates_menu(Source.OSCHAD_CASH).inline_keyboard for b in row]
    assert "✅ Ощадбанк" in texts and "Наличный" not in " ".join(texts)  # один курс, без переключателя


# --- Обменники: таблица «Средний курс в обменных пунктах» с minfin.com.ua/currency/, 02.12.2026 --

MINFIN_PAGE = (__import__("pathlib").Path(__file__).parent / "fixtures" / "minfin_exchange.html").read_text(encoding="utf-8")


def test_minfin_exchange_real_page():
    got = sites.parse_minfin_exchange(MINFIN_PAGE)
    assert {r.ccy: (r.buy, r.sale) for r in got[Source.EXCHANGE]} == {
        "USD": (D("45.05"), D("45.20")), "EUR": (D("49.35"), D("49.65")), "PLN": (D("11.00"), D("11.20")),
        "GBP": (D("58.80"), D("59.69")), "CHF": (D("53.90"), D("54.73"))}


def test_minfin_ignores_bank_table_before_exchangers():
    bank_table = '<table><tr><td><a href="/currency/usd/">USD</a></td><td><div type="exchanger">40,00</div></td>' \
                 '<td><div type="exchanger">41,00</div></td></tr></table>'
    got = sites.parse_minfin_exchange(bank_table + MINFIN_PAGE)
    assert got[Source.EXCHANGE][0].buy == D("45.05")


def test_minfin_without_block_or_rows():
    with pytest.raises(sites.ParseError):
        sites.parse_minfin_exchange("<html>Just a moment...</html>")
    with pytest.raises(sites.ParseError):
        sites.parse_minfin_exchange('<section id="CurrencyExchangeTable"><table></table></section>')


def test_exchange_in_menus():
    assert bank_sources("obmen") == [Source.EXCHANGE]
    texts = [b.text for row in rates_menu(Source.EXCHANGE).inline_keyboard for b in row]
    assert "✅ Обменники" in texts and "Наличный" not in " ".join(texts)
