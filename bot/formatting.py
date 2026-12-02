from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape

from .services import sites
from .services.crypto import MIN_TTL as CRYPTO_TTL
from .services.crypto import CryptoPrice
from .services.models import CurrencyRate, MetalPrice
from .services.sources import BANK_TITLES, Source

FLAGS = {
    "USD": "🇺🇸", "EUR": "🇪🇺", "PLN": "🇵🇱", "GBP": "🇬🇧", "CHF": "🇨🇭", "CZK": "🇨🇿",
    "CAD": "🇨🇦", "JPY": "🇯🇵", "CNY": "🇨🇳", "TRY": "🇹🇷", "BTC": "₿",
}

# Названия валют: показываем в скобках после кода
CURRENCY_NAMES = {
    "USD": "доллар США", "EUR": "евро", "PLN": "польский злотый", "GBP": "британский фунт",
    "CHF": "швейцарский франк", "CZK": "чешская крона", "CAD": "канадский доллар", "JPY": "японская иена",
    "CNY": "китайский юань", "TRY": "турецкая лира", "BTC": "биткоин", "UAH": "гривна",
}


def ccy_name(ccy: str) -> str:
    """«USD» -> «USD (доллар США)»; неизвестный код остаётся как есть."""
    name = CURRENCY_NAMES.get(ccy)
    return f"{ccy} ({name})" if name else ccy


def money(value: Decimal, places: str = "0.01") -> str:
    q = value.quantize(Decimal(places), rounding=ROUND_HALF_UP)
    whole, _, frac = f"{q:f}".partition(".")
    sign = "-" if whole.startswith("-") else ""
    whole = f"{abs(int(whole)):,}".replace(",", " ")
    return f"{sign}{whole}.{frac}" if frac else sign + whole


def rate_str(value: Decimal) -> str:
    """Курс: 2 знака, для дешёвых валют (иена) 4."""
    return money(value, "0.0001" if abs(value) < 1 else "0.01")


def change_str(delta: Decimal | None) -> str:
    """«▲0.15», «▼0.0021» или пусто, если курс не изменился или сравнить не с чем."""
    if delta is None or delta == 0:
        return ""
    d = abs(delta)
    return f" {'▲' if delta > 0 else '▼'}{money(d, '0.01' if d >= Decimal('0.01') else '0.0001')}"


def rate_line(r: CurrencyRate, change: Decimal | None = None) -> str:
    flag = FLAGS.get(r.ccy, "💱")
    head = f"{flag} <b>{escape(r.ccy)}</b> ({_name(r.ccy)})"
    if r.buy == r.sale:
        return f"{head}: {rate_str(r.sale)} {escape(r.base_ccy)}{change_str(change)}"
    return f"{head}: покупка {rate_str(r.buy)} / продажа {rate_str(r.sale)} {escape(r.base_ccy)}{change_str(change)}"


def _name(ccy: str) -> str:
    return escape(CURRENCY_NAMES.get(ccy, "валюта"))


# Данные старше этого считаем устаревшими: обычно кэш обновляется раз в 5 минут
STALE_AFTER = timedelta(minutes=15)


def stale_after(source: Source) -> timedelta:
    """Сайты банков читаем раз в полчаса, поэтому и устаревшими их данные становятся позже."""
    if source.bank in sites.SITES:
        return timedelta(seconds=sites.MIN_TTL) + STALE_AFTER
    return STALE_AFTER


def freshness_line(now: datetime, fetched_at: datetime | None, stale: timedelta = STALE_AFTER) -> str:
    """«Обновлено 14:20» или предупреждение, что банк не отвечает и данные старые."""
    if fetched_at is None:
        return f"<i>Обновлено {now:%d.%m.%Y %H:%M}</i>"
    local = fetched_at.astimezone(now.tzinfo)
    if now - fetched_at > stale:
        when = f"{local:%H:%M}" if local.date() == now.date() else f"{local:%d.%m.%Y %H:%M}"
        return f"⚠️ <i>Источник сейчас не отвечает, показаны данные на {when}</i>"
    return f"<i>Обновлено {local:%d.%m.%Y %H:%M}</i>"


def format_rates(
    rates: list[CurrencyRate],
    source: Source,
    now: datetime,
    only: list[str] | None = None,
    fetched_at: datetime | None = None,
    changes: dict[str, Decimal] | None = None,
) -> str:
    lines = [f"<b>Курсы: {source.title}</b>", ""]
    if only is not None:
        rates = [r for r in rates if r.ccy in only]
    if not rates:
        lines.append("Банк сейчас не вернул курсы.")
    changes = changes or {}
    lines += [rate_line(r, changes.get(r.ccy)) for r in rates]
    if any(changes.get(r.ccy) for r in rates):
        what = "курса" if source is Source.NBU else "курса продажи"
        lines += ["", f"<i>▲▼ изменение {what} за сутки</i>"]
    if source is Source.MONO and any(r.buy == r.sale for r in rates):
        lines += ["", "<i>Где одно число, это кросс-курс Монобанка.</i>"]
    lines += ["", freshness_line(now, fetched_at, stale_after(source))]
    return "\n".join(lines)


KIND_TITLES = {"cash": "наличные в отделении", "card": "карта / онлайн"}


def _names(sources: list[Source]) -> str:
    return ", ".join(BANK_TITLES[s.bank] for s in sources)


Row = tuple[Source, CurrencyRate | None, datetime | None]


def best_of(rows: list[Row], now: datetime) -> tuple[list[Source], Decimal, list[Source], Decimal] | None:
    """(где дешевле купить, цена, где дороже продать, цена) среди свежих курсов с покупкой и продажей."""
    fresh = [
        (s, r) for s, r, at in rows
        if r is not None and r.buy != r.sale and not (at is not None and now - at > stale_after(s))
    ]
    if not fresh:
        return None
    best_sale = min(r.sale for _, r in fresh)
    best_buy = max(r.buy for _, r in fresh)
    return [s for s, r in fresh if r.sale == best_sale], best_sale, [s for s, r in fresh if r.buy == best_buy], best_buy


def format_compare(
    ccy: str,
    kind: str,
    rows: list[tuple[Source, CurrencyRate | None, datetime | None]],
    nbu: Decimal | None,
    now: datetime,
) -> str:
    """Одна валюта во всех банках: таблица покупка/продажа и где выгоднее.

    rows: (источник, курс или None, когда данные получены). Устаревшие данные помечаем
    звёздочкой и не выбираем «лучшими».
    """
    lines = [f"<b>📊 {escape(ccy_name(ccy))}: {KIND_TITLES[kind]}</b>", ""]
    width = max(len(BANK_TITLES[s.bank]) for s, _, _ in rows) if rows else 10
    table = [f"{'Банк':<{width}} {'Покупка':>8} {'Продажа':>8}"]
    stale_at: list[datetime] = []
    for source, rate, fetched_at in rows:
        name = BANK_TITLES[source.bank]
        if rate is None:
            table.append(f"{name:<{width}} {'—':>8} {'—':>8}")
            continue
        old = fetched_at is not None and now - fetched_at > stale_after(source)
        mark = "*" if old else ""
        table.append(f"{name:<{width}} {rate_str(rate.buy):>8} {rate_str(rate.sale):>8}{mark}")
        if old and fetched_at is not None:
            stale_at.append(fetched_at)
    lines.append("<pre>" + escape("\n".join(table)) + "</pre>")

    best = best_of(rows, now)
    if best:
        cheapest, best_sale, dearest, best_buy = best
        lines.append(f"🛒 Купить {ccy} дешевле всего: <b>{escape(_names(cheapest))}</b>, {rate_str(best_sale)}")
        lines.append(f"💰 Продать {ccy} дороже всего: <b>{escape(_names(dearest))}</b>, {rate_str(best_buy)}")
    else:
        lines.append("Сейчас ни один банк не вернул свежий курс этой валюты.")
    if nbu is not None:
        lines.append(f"🏛 НБУ: {rate_str(nbu)}")
    lines += ["", "<i>Покупка: банк покупает валюту у вас. Продажа: банк продаёт её вам.</i>"]
    if stale_at:
        oldest = min(stale_at).astimezone(now.tzinfo)
        lines.append(f"<i>* банк сейчас не отвечает, показаны данные на {oldest:%d.%m %H:%M}</i>")
    lines.append(f"<i>Обновлено {now:%d.%m.%Y %H:%M}</i>")
    return "\n".join(lines)


def format_metals(metals: list[MetalPrice], now: datetime | None = None, fetched_at: datetime | None = None) -> str:
    lines = ["<b>Банковские металлы, курс НБУ</b>", ""]
    if not metals:
        lines.append("НБУ сейчас не вернул цены на металлы.")
    for m in metals:
        lines.append(
            f"<b>{m.name}</b>: {money(m.uah_per_ounce)} ₴ за унцию ({money(m.uah_per_gram)} ₴ за грамм)"
        )
    if metals:
        lines += ["", f"<i>Курс на {metals[0].date:%d.%m.%Y}</i>"]
        if now and fetched_at and now - fetched_at > STALE_AFTER:
            lines.append(freshness_line(now, fetched_at))
    return "\n".join(lines)


def crypto_price(value: Decimal) -> str:
    """$97 000 у биткоина, $1.0003 у стейблкоина, $0.1234 у дешёвых монет."""
    if value >= 1000:
        return money(value, "1")
    return money(value, "0.01" if value >= 10 else "0.0001")


def _pct(change: Decimal | None) -> str:
    if change is None:
        return ""
    q = change.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if q == 0:
        return " · 0.0%"
    return f" · {'▲' if q > 0 else '▼'}{abs(q)}%"


def format_crypto(prices: list[CryptoPrice], now: datetime, fetched_at: datetime | None = None) -> str:
    lines = ["<b>Криптовалюты</b>", ""]
    for p in prices:
        uah = f" · {money(p.uah, '1')} ₴" if p.uah is not None else ""
        lines.append(f"<b>{escape(p.code)}</b> ({escape(p.name)}): ${crypto_price(p.usd)}{uah}{_pct(p.change_24h)}")
    lines += ["", "<i>Изменение за 24 часа, к доллару. Источник: CoinGecko (запасной: Binance)</i>"]
    lines.append(freshness_line(now, fetched_at, timedelta(seconds=CRYPTO_TTL) + STALE_AFTER))
    return "\n".join(lines)
