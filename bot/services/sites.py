"""Курсы банков, у которых нет открытого API: читаем страницу курсов на сайте банка.
Сюда же средний курс обменников с Минфина: он устроен так же (страница, 30 минут кэша).

Разметку страниц банк может поменять в любой момент, поэтому разбираем не теги, а видимый
текст страницы, и проверяем каждое число на правдоподобие. Если ничего не нашли, бросаем
ParseError: кэш покажет прошлые данные, а мониторинг через час напишет админу.
"""
import json
import logging
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from zoneinfo import ZoneInfo

import aiohttp

from .cache import SourceError
from .models import CurrencyRate
from .sources import Source

log = logging.getLogger(__name__)

# Сайты банков отдают страницу браузерам; с «ботовым» User-Agent некоторые отвечают 403
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8",
}
MIN_TTL = 1800  # банки меняют курс на сайте пару раз в день, чаще читать незачем

PUMB_URL = "https://about.pumb.ua/info/currency_converter"
UKRSIB_URL = "https://ukrsibbank.com/currency-cash/"

NUM = r"(\d{1,3}(?:[.,]\d{1,4})?)"


class ParseError(SourceError):
    """На странице банка не нашлось ни одного курса: скорее всего, поменялась разметка."""


def html_to_text(html: str) -> str:
    """Видимый текст страницы одной строкой: без скриптов, стилей и тегов."""
    html = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"\s+", " ", text).strip()


def _num(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return None


def _rate(ccy: str, buy_raw: str, sale_raw: str) -> CurrencyRate | None:
    """Пара покупка/продажа, если она похожа на курс: оба числа > 0, покупка не выше продажи, спред до 20%."""
    buy, sale = _num(buy_raw), _num(sale_raw)
    if buy is None or sale is None or buy <= 0 or sale <= 0 or buy > sale or sale > buy * Decimal("1.2"):
        return None
    return CurrencyRate(ccy=ccy, base_ccy="UAH", buy=buy, sale=sale)


# --- ПУМБ ---------------------------------------------------------------------------------
# На странице две таблицы: «тільки готівковий обмін» (USD, EUR, GBP, PLN) и «Комерційний курс»
# (только USD, для операций с картой). Строка наличной таблицы в тексте: «USD 45.10 45.70».
# Ячейки коммерческого курса помечены атрибутами без значения:
#   <td data-comcurrency-USDBuy>45.10</td> <td data-comcurrency-USDSell>45.60</td>
# Наличная таблица на странице выводится не один раз, поэтому повторы строк не считаем
# коммерческим курсом.

PUMB_ROW = re.compile(r"\b(USD|EUR|GBP|PLN|CHF)\s+" + NUM + r"\s+" + NUM + r"\b")
PUMB_COMMERCIAL = re.compile(r"<[a-z]+[^>]*\bdata-comcurrency-([A-Z]{3})(Buy|Sell)\b[^>]*>\s*" + NUM + r"\s*<", re.I)


def parse_pumb(html: str) -> dict[Source, list[CurrencyRate]]:
    text = html_to_text(html)
    cash: dict[str, CurrencyRate] = {}
    # Повторная строка той же валюты с другими числами: это таблица коммерческого курса.
    # Точный повтор наличной строки пропускаем: сайт может выводить таблицу дважды (мобильная версия).
    later: dict[str, CurrencyRate] = {}
    for m in PUMB_ROW.finditer(text):
        r = _rate(*m.groups())
        if r is None:
            continue
        if r.ccy not in cash:
            cash[r.ccy] = r
        elif r.ccy not in later and r != cash[r.ccy]:
            later[r.ccy] = r
    cells: dict[str, dict[str, str]] = {}
    for ccy, side, value in PUMB_COMMERCIAL.findall(html):
        cells.setdefault(ccy.upper(), {}).setdefault(side.lower(), value)
    card: dict[str, CurrencyRate] = {}
    for ccy, sides in cells.items():
        if "buy" in sides and "sell" in sides and (r := _rate(ccy, sides["buy"], sides["sell"])):
            card[ccy] = r
    if not card:
        card = later

    if not cash and not card:
        raise ParseError("ПУМБ: на странице не найдено курсов")
    return {Source.PUMB_CASH: list(cash.values()), Source.PUMB_CARD: list(card.values())}


# --- Укрсиббанк ---------------------------------------------------------------------------
# Для каждой валюты пять чисел с подписями: «Купівля online 45.02 Купівля готівкою 44.85
# Продаж online 45.44 Продаж готівкою 45.45 НБУ 45.07». Если подписей рядом с числами нет,
# берём числа по порядку, в котором их показывает сайт.

UKRSIB_CCYS = ("USD", "EUR", "GBP", "CHF", "PLN", "CZK")
UKRSIB_BLOCK = re.compile(r"\b(" + "|".join(UKRSIB_CCYS) + r")\b(.*?)(?=\b(?:" + "|".join(UKRSIB_CCYS) + r")\b|$)")
UKRSIB_LABELS = {
    "buy_card": r"Купівля\s+online",
    "buy_cash": r"Купівля\s+готівкою",
    "sale_card": r"Продаж\s+online",
    "sale_cash": r"Продаж\s+готівкою",
}


def parse_ukrsib(html: str) -> dict[Source, list[CurrencyRate]]:
    text = html_to_text(html)
    cash: dict[str, CurrencyRate] = {}
    card: dict[str, CurrencyRate] = {}
    for m in UKRSIB_BLOCK.finditer(text):
        ccy, body = m.group(1), m.group(2)[:400]
        if ccy in cash or ccy in card:
            continue
        values = {}
        for key, label in UKRSIB_LABELS.items():
            lm = re.search(label + r"\s*:?\s*" + NUM, body, re.I)
            if lm:
                values[key] = lm.group(1)
        if len(values) < 4:
            nums = re.findall(r"(?<![\d.,])" + NUM + r"(?![\d.,])", body)
            if len(nums) < 4:
                continue
            values = dict(zip(("buy_card", "buy_cash", "sale_card", "sale_cash"), nums, strict=False))
        if r := _rate(ccy, values["buy_cash"], values["sale_cash"]):
            cash[ccy] = r
        if r := _rate(ccy, values["buy_card"], values["sale_card"]):
            card[ccy] = r
    if not cash and not card:
        raise ParseError("Укрсиббанк: на странице не найдено курсов")
    return {Source.UKRSIB_CASH: list(cash.values()), Source.UKRSIB_CARD: list(card.values())}


# --- А-Банк ------------------------------------------------------------------------------
# Сайт собран на React, но курсы приходят готовыми в серверной разметке главной страницы:
# в JSON-объекте "exchangeRates" списки "data" (в отделениях) и "processing" (для карт).
# Каждая запись это направление обмена: {"rateA": 1, "rateB": 44.9, "ccyA": "USD", "ccyB": "UAH"}
# значит «банк даёт 44.9 грн за 1 доллар» (покупка), а {"rateA": 45.6, "rateB": 1, "ccyA": "UAH",
# "ccyB": "USD"} значит «45.6 грн за 1 доллар» (продажа). Пары валюта/валюта (EUR/USD) пропускаем.

ABANK_URL = "https://a-bank.com.ua/"
ABANK_MARK = '"exchangeRates":'


def _abank_list(items: object) -> list[CurrencyRate]:
    buy: dict[str, str] = {}
    sale: dict[str, str] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        a, b = str(item.get("ccyA", "")), str(item.get("ccyB", ""))
        if b == "UAH" and a != "UAH":
            buy[a] = str(item.get("rateB"))
        elif a == "UAH" and b != "UAH":
            sale[b] = str(item.get("rateA"))
    return [r for ccy in buy if ccy in sale and (r := _rate(ccy, buy[ccy], sale[ccy]))]


def parse_abank(html: str) -> dict[Source, list[CurrencyRate]]:
    pos = html.find(ABANK_MARK)
    if pos < 0:
        raise ParseError("А-Банк: на странице нет блока exchangeRates")
    try:
        data, _ = json.JSONDecoder().raw_decode(html, pos + len(ABANK_MARK))
    except ValueError as e:
        raise ParseError(f"А-Банк: не разобрать exchangeRates: {e}") from e
    if not isinstance(data, dict):
        raise ParseError("А-Банк: exchangeRates не объект")
    cash, card = _abank_list(data.get("data")), _abank_list(data.get("processing"))
    if not cash and not card:
        raise ParseError("А-Банк: на странице не найдено курсов")
    return {Source.ABANK_CASH: cash, Source.ABANK_CARD: card}


# --- Ощадбанк ---------------------------------------------------------------------------
# Страницы сайта закрыты проверкой Incapsula (ботам отдаётся только JavaScript-заглушка),
# но страница «не найдено» отдаётся без неё и целиком: сайт на Nuxt кладёт в неё общие данные
# шапки, а в шапке курс USD и EUR в отделениях:
#   header:{currency:{USD:{out:{number:"45.45",...},in:{number:"44.95",...}},EUR:{...}}}
# in: банк покупает валюту, out: продаёт. Других валют в шапке нет.

OSCHAD_URL = "https://www.oschadbank.ua/api/currency-rate"  # несуществующий адрес: нужна именно страница 404
OSCHAD_START = "header:{currency:{"
OSCHAD_CCY = re.compile(r"\b([A-Z]{3}):\{")
OSCHAD_SIDE = r'\b{side}:\{{number:"(\d{{1,3}}(?:\.\d{{1,4}})?)"'


def parse_oschad(html: str) -> dict[Source, list[CurrencyRate]]:
    start = html.find(OSCHAD_START)
    cash: list[CurrencyRate] = []
    if start >= 0:
        start += len(OSCHAD_START)
        end = html.find("}}}", start)  # конец объекта currency
        block = html[start:end + 3 if end >= 0 else start + 1500]
        heads = list(OSCHAD_CCY.finditer(block))
        for i, m in enumerate(heads):
            body = block[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(block)]
            buy = re.search(OSCHAD_SIDE.format(side="in"), body)
            sale = re.search(OSCHAD_SIDE.format(side="out"), body)
            if buy and sale and (r := _rate(m.group(1), buy.group(1), sale.group(1))):
                cash.append(r)
    if not cash:
        raise ParseError("Ощадбанк: в данных страницы не найдено курсов (возможно, вернулась заглушка Incapsula)")
    return {Source.OSCHAD_CASH: cash}


async def fetch_oschad_page(session: aiohttp.ClientSession, url: str) -> str:
    """Страница 404 нам и нужна, поэтому код ответа не проверяем."""
    async with session.get(url, headers=BROWSER_HEADERS) as resp:
        return await resp.text(errors="replace")


# --- ОТП Банк ----------------------------------------------------------------------------
# Таблицу на странице курсов заполняет скрипт exchange_rate_smart.js: он берёт JSON с адреса
# ниже (параметры из атрибутов блока #exchange-smart). Ответ:
#   {"result":0,"curr_date":"02.12.2026","items":[{"NAME":"USD","CHANGE":"UAH","BUY":"45.1230","SELL":"45.4000"},…]}
# В списке и кросс-курсы (EUR/USD), их пропускаем. По сноске на странице это курс обмена
# в приложении OTP Bank UA, поэтому источник карточный.

OTP_URL = (
    "https://www.otpbank.com.ua/local/components/otp/utils.exchange_rate_smart/exchange_rate_by_date.php"
    "?curr_date={date}&ib_code=otpb_banking_exchange_rates&cache_time=60"
    "&settings_xml=/var/www/settings/local/modules/otpb.soap_client_requests/classes/general/SoapClientList.xml"
    "&juridical=N&show_buy=Y&show_sale=Y&show_instead=-"
)


def parse_otp(text: str) -> dict[Source, list[CurrencyRate]]:
    try:
        data = json.loads(text)
    except ValueError:
        raise ParseError("ОТП: ответ не JSON (возможно, вернулась страница-заглушка)") from None
    items = data.get("items") if isinstance(data, dict) else None
    rates: dict[str, CurrencyRate] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("CHANGE") != "UAH":
            continue
        ccy = str(item.get("NAME", ""))
        if re.fullmatch(r"[A-Z]{3}", ccy) and ccy not in rates and (r := _rate(ccy, str(item.get("BUY")), str(item.get("SELL")))):
            rates[ccy] = r
    if not rates:
        raise ParseError("ОТП: в ответе нет курсов к гривне")
    return {Source.OTP_CARD: list(rates.values())}


def otp_url(today: date | None = None) -> str:
    """Курсы на сегодня по Киеву; если на эту дату курсов нет, сайт отдаёт последние."""
    day = today or datetime.now(ZoneInfo("Europe/Kyiv")).date()
    return OTP_URL.format(date=f"{day:%d.%m.%Y}")


# --- Обменники (Минфин) -------------------------------------------------------------------
# Средний курс в обменных пунктах по всей Украине: блок «Средний курс в обменных пунктах»
# на minfin.com.ua/currency/ (вкладка «Все» открыта по умолчанию, Минфин обновляет раз в час).
# Таблица в секции id="CurrencyExchangeTable", строка валюты:
#   <a href="/currency/usd/">USD</a> ... <div type="exchanger">45,05<div>…<p>-0.03</p>…</div></div>
#   ... <div type="exchanger">45,20 …
# Первое число покупка, второе продажа; изменение за сутки в <p> внутри ячейки не берём.

MINFIN_URL = "https://minfin.com.ua/currency/"
MINFIN_SECTION = 'id="CurrencyExchangeTable"'
MINFIN_ROW = re.compile(r"(?is)<tr\b.*?</tr>")
MINFIN_CCY = re.compile(r">\s*([A-Z]{3})\s*</a>")
MINFIN_CELL = re.compile(r'<div[^>]*\btype="exchanger"[^>]*>\s*' + NUM)


def parse_minfin_exchange(html: str) -> dict[Source, list[CurrencyRate]]:
    start = html.find(MINFIN_SECTION)
    if start < 0:
        raise ParseError("Минфин: на странице нет блока курсов обменников (CurrencyExchangeTable)")
    end = html.find("</table>", start)
    table = html[start:end if end >= 0 else start + 20000]
    rates: dict[str, CurrencyRate] = {}
    for row in MINFIN_ROW.findall(table):
        ccy, cells = MINFIN_CCY.search(row), MINFIN_CELL.findall(row)
        if ccy and len(cells) >= 2 and ccy.group(1) not in rates and (r := _rate(ccy.group(1), cells[0], cells[1])):
            rates[r.ccy] = r
    if not rates:
        raise ParseError("Минфин: в таблице обменников не найдено курсов")
    return {Source.EXCHANGE: list(rates.values())}


# --- общее --------------------------------------------------------------------------------

SITES = {
    "pumb": (PUMB_URL, parse_pumb),
    "ukrsib": (UKRSIB_URL, parse_ukrsib),
    "abank": (ABANK_URL, parse_abank),
    "oschad": (OSCHAD_URL, parse_oschad),
    "obmen": (MINFIN_URL, parse_minfin_exchange),
    "otp": (OTP_URL, parse_otp),  # адрес с датой собирается в fetch_bank
}


async def fetch_page(session: aiohttp.ClientSession, url: str) -> str:
    async with session.get(url, headers=BROWSER_HEADERS) as resp:
        resp.raise_for_status()
        return await resp.text(errors="replace")


async def fetch_bank(session: aiohttp.ClientSession, bank: str) -> dict[Source, list[CurrencyRate]]:
    url, parse = SITES[bank]
    if bank == "otp":
        url = otp_url()
    fetch = fetch_oschad_page if bank == "oschad" else fetch_page
    result = parse(await fetch(session, url))
    log.info("%s: %s", bank, {s.value: [r.ccy for r in rates] for s, rates in result.items()})
    return result
