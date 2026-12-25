"""Ответ на сообщение вида «100 usd»: пересчёт сразу по всем банкам."""
import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal

from aiogram import F, Router
from aiogram.types import Message

from ..formatting import FLAGS, money, stale_after
from ..i18n import N_, _
from ..keyboards import main_menu
from ..quick import Query, cross, parse_query
from ..services.provider import DataProvider
from ..services.sources import Source, kind_sources

log = logging.getLogger(__name__)

# Все банки (наличные и карта) и НБУ для справки
QUICK_SOURCES = [*kind_sources("cash"), *kind_sources("card"), Source.NBU]
HELP = N_("Не понял сообщение. Можно написать сумму с валютой, например <code>100 usd</code>, "
          "<code>2500 грн в eur</code> или <code>50 € в zł</code>. Меню: /menu, подсказка: /help")


def quick_filter(message: Message) -> bool | dict[str, Query]:
    q = parse_query(message.text or "")
    return {"query": q} if q else False


def _amount(v: Decimal) -> str:
    return money(v, "0.01")


def _is_stale(provider, source: Source, now: datetime) -> bool:
    freshness = getattr(provider, "freshness", None)
    at = freshness(source) if freshness else None
    return at is not None and now - at > stale_after(source)


async def answer_query(provider: DataProvider, q: Query) -> str:
    """Лучший банк выбираем по тем же правилам, что и /compare (best_of): без устаревших курсов и кросс-курсов."""
    to = q.to_ccy or ("USD" if q.from_ccy == "UAH" else "UAH")
    results = await asyncio.gather(*(provider.rates(s) for s in QUICK_SOURCES), return_exceptions=True)
    lines = [f"{FLAGS.get(q.from_ccy, '')} <b>{_amount(q.amount)} {q.from_ccy} → {to}</b>".strip(), ""]
    best: tuple[Source, Decimal] | None = None
    banks = 0
    any_old = any_cross = False
    now = datetime.now(timezone.utc)
    for source, res in zip(QUICK_SOURCES, results, strict=True):
        if isinstance(res, BaseException):
            lines.append(f"{source.short}: " + _("не отвечает"))
            continue
        rates = {r.ccy: r for r in res}
        value = cross(q.amount, q.from_ccy, to, rates)
        if value is None:
            continue
        old = _is_stale(provider, source, now)
        # Одно число вместо покупки и продажи (Монобанк, редкие валюты): по нему банк не покупает и не продаёт
        single = source is not Source.NBU and any(rates[c].buy == rates[c].sale for c in (q.from_ccy, to) if c in rates)
        any_old, any_cross = any_old or old, any_cross or single
        lines.append(f"{source.short}: <b>{_amount(value)}</b> {to}" + (" *" if old else "") + (" ~" if single else ""))
        # НБУ и средний по обменникам для справки
        if source is not Source.NBU and not source.is_reference and not old and not single:
            banks += 1
            if best is None or value > best[1]:
                best = (source, value)
    if len(lines) == 2:
        return _("Ни один банк сейчас не даёт курс {pair}.").format(pair=f"{q.from_ccy} → {to}")
    if best is not None and banks > 1:
        lines += ["", "🟢 " + _("Выгоднее всего: {bank}").format(bank=best[0].title)]
    lines += ["", _("<i>Банк покупает валюту по курсу покупки, продаёт по курсу продажи. НБУ и средний курс обменников для справки.</i>")]
    if any_old:
        lines.append(_("<i>* банк сейчас не отвечает, это последний полученный курс, в выборе лучшего не участвует</i>"))
    if any_cross:
        lines.append(_("<i>~ кросс-курс для справки, в выборе лучшего не участвует</i>"))
    return "\n".join(lines)


async def msg_quick(message: Message, provider: DataProvider, query: Query) -> None:
    try:
        text = await answer_query(provider, query)
    except Exception:
        log.exception("Быстрый пересчёт: %r", message.text)
        text = _("Не получилось посчитать, попробуйте позже.")
    await message.answer(text)


async def msg_unknown(message: Message) -> None:
    await message.answer(_(HELP), reply_markup=main_menu())


def get_router() -> Router:
    router = Router()
    router.message.register(msg_quick, quick_filter)
    return router


def get_fallback_router() -> Router:
    """Последним: текст, который никто не понял."""
    router = Router()
    # Только в личке: в группе, где бот видит все сообщения, он отвечал бы на каждую реплику
    router.message.register(msg_unknown, F.text & ~F.text.startswith("/"), F.chat.type == "private")
    return router
