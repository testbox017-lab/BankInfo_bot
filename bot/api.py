"""HTTP API для приложений (Android и Windows): курсы (чтение) и настройки уведомлений пользователя.

Работает в процессе бота и включается, только когда в .env заданы API_PORT и API_FUNNEL_URL. Порт открыт
лишь на 127.0.0.1 сервера (docker-compose.api.yml), в интернет его публикует Tailscale Funnel (README).

Каждый запрос идёт с заголовком «Authorization: Bearer <токен телефона>». Токен привязан к одному
пользователю Telegram. Одноразовый код из /app add годится только для обмена на постоянный токен
(POST /api/v1/link). Курсы берутся из того же кэша, что и ответы бота, поэтому банки лишних запросов не видят.

Суммы и курсы передаются строками («41.6»), чтобы не терять точность; время в ISO 8601 с часовым поясом.
"""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiohttp import web
from sqlalchemy.ext.asyncio import async_sessionmaker

from . import app_link, app_settings, history
from .access import AccessControl
from .app_link import AppConfig
from .changes import day_changes
from .charts import has_enough_points
from .comparison import collect
from .constants import KYIV
from .db import app_repo, repo
from .db.models import AppMessage
from .formatting import CRYPTO_TTL, CURRENCY_NAMES, FLAGS, STALE_AFTER, best_of, stale_after
from .history import ChartData, Series
from .i18n import LANGS, _, get_lang, normalize, use_lang
from .keyboards import CCY_RE, COMPARE_CCYS, MULTI_CHARTS
from .push import GONE, OK, Pusher
from .services.models import CurrencyRate
from .services.provider import DataProvider
from .services.sources import BANKS, Source, bank_sources, bank_title, kind_sources

log = logging.getLogger(__name__)

API_VERSION = 4  # 2: настройки и уведомления, 3: push, 4: лента для ПК
SEEN_EVERY = timedelta(minutes=1)  # last_seen телефона пишем не чаще
RATE_LIMIT, RATE_WINDOW = 120, 60.0  # запросов с одного IP
FAIL_LIMIT, FAIL_WINDOW = 20, 600.0  # неверных токенов с одного IP
LINK_REPEAT = 60.0  # повтор обмена с того же IP отдаёт тот же токен: ответ мог не дойти до телефона
TRACK_MAX = 5000  # сколько IP помнить: защита памяти
PROBE_EVERY = 5.0  # секунд между проверками push с одного телефона
PROBE_DELAY_MAX = 60  # отложенная проверка: успеть заблокировать телефон
EVENTS_PAGE = 50  # сообщений ленты за один запрос
MAX_POINTS = 400  # точек в одной линии графика


@dataclass(frozen=True)
class Device:
    id: int
    user_id: int
    name: str
    linked: bool
    lang: str | None
    fav_source: str | None
    code_chat: int | None
    code_msg: int | None
    fcm_token: str | None = None


class Window:
    """Счётчик событий на ключ (IP) за последние window секунд."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, list[float]] = {}

    def _recent(self, key: str, now: float) -> list[float]:
        return [t for t in self._hits.get(key, ()) if now - t < self.window]

    def full(self, key: str, now: float) -> bool:
        return len(self._recent(key, now)) >= self.limit

    def add(self, key: str, now: float) -> None:
        if key not in self._hits and len(self._hits) >= TRACK_MAX:
            self._hits = {k: v for k, v in self._hits.items() if now - v[-1] < self.window}
            while len(self._hits) >= TRACK_MAX:  # все недавние: забываем самых давних по порядку появления
                del self._hits[next(iter(self._hits))]
        self._hits[key] = [*self._recent(key, now), now][-self.limit:]


@dataclass
class Deps:
    """Что API берёт у бота; в тестах подделки."""
    sessionmaker: async_sessionmaker
    provider: DataProvider
    access: AccessControl
    app: AppConfig
    # Телефон подключился или вышел: убрать QR из чата и написать пользователю. Ответ телефону этого не ждёт
    on_linked: Callable[[Device], Awaitable[None]] | None = None
    on_logout: Callable[[Device], Awaitable[None]] | None = None
    pusher: Pusher | None = None  # None: push на сервере не настроен
    version: Callable[[], str | None] = lambda: None
    clock: Callable[[], float] = time.monotonic
    hits: Window = field(default_factory=lambda: Window(RATE_LIMIT, RATE_WINDOW))
    fails: Window = field(default_factory=lambda: Window(FAIL_LIMIT, FAIL_WINDOW))
    relinked: dict[str, tuple[str, str, float]] = field(default_factory=dict)  # хеш кода -> (токен, IP, когда)
    probes: dict[int, float] = field(default_factory=dict)  # телефон -> когда проверяли push
    link_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    background: set[asyncio.Task] = field(default_factory=set)

    def spawn(self, hook: Callable[[Device], Awaitable[None]] | None, dev: Device) -> None:
        if hook is None:
            return

        async def run() -> None:
            try:
                await hook(dev)
            except Exception:
                log.warning("API: не удалось сообщить в Telegram о телефоне", exc_info=True)

        task = asyncio.create_task(run())
        self.background.add(task)
        task.add_done_callback(self.background.discard)


DEPS = web.AppKey("deps", Deps)
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _err(status: int, code: str) -> web.Response:
    return web.json_response({"error": code}, status=status)


class BadRequest(Exception):
    """Неверный параметр запроса; текст это код ошибки для приложения."""


class SourceUnavailable(Exception):
    """Банк или сервис сейчас не ответил."""


def client_ip(request: web.Request) -> str:
    """Все запросы приходят от tailscaled; настоящий адрес он пишет в X-Forwarded-For, стирая присланное клиентом."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded[:64] or request.remote or "?"


def _dec(v: Decimal) -> str:
    return format(v.normalize(), "f") if v else "0"


def _time(v: datetime | None) -> str | None:
    return v.astimezone(KYIV).isoformat(timespec="seconds") if v else None


# --- Доступ ---

@web.middleware
async def guard(request: web.Request, handler: Handler) -> web.StreamResponse:
    """Лимит частоты, токен, доступ пользователя, язык и единый вид ошибок."""
    deps = request.app[DEPS]
    ip, now = client_ip(request), deps.clock()
    if deps.hits.full(ip, now):
        return _err(429, "too_many_requests")
    deps.hits.add(ip, now)
    if request.match_info.http_exception is not None:
        return _err(request.match_info.http_exception.status, "not_found")
    if request.path == "/api/v1/health":
        return await handler(request)

    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    hashed = app_link.token_hash(token) if token else ""
    linking = request.path == "/api/v1/link"
    dev = await _find(deps, hashed) if token else None
    # Код уже обменян. Повтор ищем после базы: параллельный запрос мог обменять код, пока мы его искали
    if dev is None and linking and (repeated := _repeated(deps, hashed, ip, now)):
        if await _find(deps, app_link.token_hash(repeated)):
            return web.json_response({"token": repeated})
    if dev is None:
        # Верный токен проходит и с адреса, где до этого много ошибались: паузу получают только неверные
        if deps.fails.full(ip, now):
            return _err(429, "too_many_attempts")
        deps.fails.add(ip, now)
        if deps.fails.full(ip, now):
            log.warning("API: %s неверных токенов с %s, пауза", FAIL_LIMIT, ip)
        return _err(401, "unauthorized")
    if not dev.linked and not linking:
        return _err(401, "link_required")
    request["device"], request["token"] = dev, token
    lang = request.query.get("lang")
    with use_lang(lang if lang in LANGS else dev.lang):
        try:
            return await handler(request)
        except BadRequest as e:
            return _err(400, str(e))
        except SourceUnavailable:
            return _err(503, "source_unavailable")
        except web.HTTPException:
            raise
        except Exception:
            log.exception("API: ошибка в %s", request.path)
            return _err(500, "internal")


async def _find(deps: Deps, hashed: str) -> Device | None:
    """Телефон по хешу токена. None: токена нет, код истёк или у пользователя закрыт доступ."""
    now = app_link.utcnow()
    async with deps.sessionmaker() as s:
        row = await app_repo.by_hash(s, hashed)
        if row is None or not deps.app.allowed(deps.access, row.user_id):
            return None
        if not row.linked and (row.code_until is None or row.code_until <= now):
            return None
        user = await repo.get_user(s, row.user_id)
        dev = Device(row.id, row.user_id, row.name, row.linked, user.lang if user else None,
                     user.fav_source if user else None, row.code_chat, row.code_msg,
                     row.fcm_token)
        if row.last_seen is None or now - row.last_seen >= SEEN_EVERY:
            await app_repo.seen(s, row.id, now)
        return dev


def _repeated(deps: Deps, hashed: str, ip: str, now: float) -> str | None:
    for key in [k for k, v in deps.relinked.items() if now - v[2] >= LINK_REPEAT]:
        del deps.relinked[key]
    token, linked_ip, _at = deps.relinked.get(hashed, (None, None, 0.0))
    return token if linked_ip == ip else None


# --- Подключение ---

async def h_health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "api": API_VERSION})


async def h_me(request: web.Request) -> web.Response:
    deps, dev = request.app[DEPS], request["device"]
    return web.json_response({
        "api": API_VERSION, "version": deps.version(), "device": dev.name, "lang": normalize(dev.lang),
        "favourite": dev.fav_source or Source.PRIVAT_CASH.value, "push": deps.pusher is not None,
    })


async def h_link(request: web.Request) -> web.Response:
    """Одноразовый код -> постоянный токен. С уже постоянным токеном возвращает его же."""
    deps, dev, code = request.app[DEPS], request["device"], request["token"]
    if dev.linked:
        return web.json_response({"token": code})
    ip, old_hash = client_ip(request), app_link.token_hash(code)
    async with deps.link_lock:
        # Повтор мог прийти, пока первый запрос ещё менял код
        if repeated := _repeated(deps, old_hash, ip, deps.clock()):
            return web.json_response({"token": repeated})
        token = app_link.new_token()
        deps.relinked[old_hash] = (token, ip, deps.clock())
        linked = False
        try:
            async with deps.sessionmaker() as s:
                linked = await app_repo.link(s, dev.id, old_hash, app_link.token_hash(token))
        finally:
            if not linked:
                deps.relinked.pop(old_hash, None)
    if not linked:
        return _err(401, "unauthorized")
    deps.spawn(deps.on_linked, dev)
    return web.json_response({"token": token})


async def h_logout(request: web.Request) -> web.Response:
    deps, dev = request.app[DEPS], request["device"]
    async with deps.sessionmaker() as s:
        await app_repo.revoke(s, dev.user_id, dev.name)
    deps.spawn(deps.on_logout, dev)
    return web.json_response({"ok": True})


# --- Данные ---

def _ccy_info(ccy: str) -> dict:
    name = CURRENCY_NAMES.get(ccy)
    return {"ccy": ccy, "name": _(name) if name else ccy, "flag": FLAGS.get(ccy, "💱")}


def _source_info(source: Source) -> dict:
    return {"id": source.value, "title": source.title, "short": source.short, "bank": source.bank,
            "kind": source.kind, "reference": source.is_reference}


def _source(request: web.Request) -> Source:
    try:
        return Source(request.query.get("source", ""))
    except ValueError:
        raise BadRequest("bad_source") from None


def _freshness(provider: DataProvider, source: Source, now: datetime) -> dict:
    at = provider.freshness(source)
    return {"updated_at": _time(at), "stale": at is not None and now - at > stale_after(source)}


async def h_sources(request: web.Request) -> web.Response:
    """Справочник для приложения: банки, их курсы, валюты сравнения, периоды графиков."""
    return web.json_response({
        "banks": [{"id": b, "title": bank_title(b), "sources": [_source_info(s) for s in bank_sources(b)]}
                  for b, _title in BANKS],
        "compare": [_ccy_info(c) for c in COMPARE_CCYS],
        "periods": history.PERIODS,
    })


def _rate(r: CurrencyRate, change: Decimal | None) -> dict:
    return {**_ccy_info(r.ccy), "base": r.base_ccy, "buy": _dec(r.buy), "sale": _dec(r.sale),
            "change": _dec(change) if change is not None else None}


async def h_rates(request: web.Request) -> web.Response:
    """Курсы одного источника; у НБУ ещё и курс на завтра, если он уже установлен."""
    deps, source = request.app[DEPS], _source(request)
    now = datetime.now(KYIV)
    try:
        rates = await deps.provider.rates(source)
    except Exception as e:
        log.warning("API: нет курсов %s: %r", source.value, e)
        return _err(503, "source_unavailable")
    if source is Source.NBU:
        changes = await day_changes(deps.provider, None, source, rates, now)
    else:
        async with deps.sessionmaker() as s:
            changes = await day_changes(deps.provider, s, source, rates, now)
    following = None
    if source is Source.NBU and (found := await deps.provider.nbu_next(now.date())):
        today = {r.ccy: r.sale for r in rates}
        following = {"date": found[0].isoformat(),
                     "rates": [_rate(r, r.sale - today[r.ccy] if r.ccy in today else None) for r in found[1]]}
    return web.json_response({
        "source": _source_info(source), **_freshness(deps.provider, source, now),
        "rates": [_rate(r, changes.get(r.ccy)) for r in rates], "next": following,
    })


async def h_compare(request: web.Request) -> web.Response:
    """Одна валюта во всех банках и где выгоднее (по тем же правилам, что в боте)."""
    deps = request.app[DEPS]
    ccy, kind = request.query.get("ccy", "USD"), request.query.get("kind", "cash")
    if ccy not in COMPARE_CCYS:
        raise BadRequest("bad_currency")
    if kind not in ("cash", "card"):
        raise BadRequest("bad_kind")
    now = datetime.now(KYIV)
    found, nbu = await collect(deps.provider, kind, [ccy])
    rows = found[ccy]
    best = best_of(rows, now)
    return web.json_response({
        **_ccy_info(ccy), "kind": kind, "nbu": _dec(nbu[ccy]) if ccy in nbu else None,
        "rows": [{
            "source": _source_info(source), "bank_title": bank_title(source.bank),
            "buy": _dec(rate.buy) if rate else None, "sale": _dec(rate.sale) if rate else None,
            "updated_at": _time(at), "stale": at is not None and now - at > stale_after(source),
        } for source, rate, at in rows],
        "best": {
            "buy_from": [s.value for s in best[0]], "buy_rate": _dec(best[1]),  # где дешевле купить валюту
            "sell_to": [s.value for s in best[2]], "sell_rate": _dec(best[3]),  # где дороже её продать
        } if best else None,
    })


async def h_metals(request: web.Request) -> web.Response:
    provider = request.app[DEPS].provider
    try:
        metals = await provider.metals()
    except Exception as e:
        log.warning("API: нет цен на металлы: %r", e)
        return _err(503, "source_unavailable")
    return web.json_response({
        **_freshness(provider, Source.NBU, datetime.now(KYIV)),
        "metals": [{"code": m.code, "name": _(m.name), "ounce": _dec(m.uah_per_ounce),
                    "gram": _dec(m.uah_per_gram.quantize(Decimal("0.01"))), "date": m.date.isoformat()}
                   for m in metals],
    })


async def h_crypto(request: web.Request) -> web.Response:
    provider = request.app[DEPS].provider
    try:
        prices = await provider.crypto()
    except Exception as e:
        log.warning("API: нет курсов криптовалют: %r", e)
        return _err(503, "source_unavailable")
    at = provider.crypto_freshness()
    limit = timedelta(seconds=CRYPTO_TTL) + STALE_AFTER
    return web.json_response({
        "updated_at": _time(at), "stale": at is not None and datetime.now(KYIV) - at > limit,
        "coins": [{"code": p.code, "name": p.name, "usd": _dec(p.usd), "uah": _dec(p.uah) if p.uah is not None else None,
                   "change_24h": _dec(p.change_24h) if p.change_24h is not None else None} for p in prices],
    })


def thin(series: Series, limit: int = MAX_POINTS) -> list[tuple[int, float]]:
    """[время unix, курс]. Длинную историю прореживаем: в каждом отрезке времени остаётся последнее значение."""
    points = [(int(x.timestamp()), y) for x, y in zip(series.xs, series.ys, strict=True)]
    if len(points) <= limit:
        return points
    start, span = points[0][0], max(1, points[-1][0] - points[0][0])
    buckets: dict[int, tuple[int, float]] = {}
    for t, y in points[1:]:
        buckets[(t - start) * (limit - 2) // span] = (t, y)
    return [points[0], *buckets.values()]


async def h_chart(request: web.Request) -> web.Response:
    """Точки графика: линию рисует телефон. source: курс банка или all_cash / all_card (продажа во всех банках)."""
    deps = request.app[DEPS]
    src, ccy = request.query.get("source", ""), request.query.get("ccy", "USD")
    if not CCY_RE.match(ccy):
        raise BadRequest("bad_currency")
    days = request.query.get("days", "30")
    if days not in {str(p) for p in history.PERIODS}:
        raise BadRequest("bad_period")
    period, now = int(days), datetime.now(timezone.utc)
    data: ChartData
    if src in MULTI_CHARTS:
        async with deps.sessionmaker() as s:
            data = await history.multi_chart_data(s, kind_sources(MULTI_CHARTS[src]), ccy, period, now)
    else:
        source = _source(request)
        if source is Source.NBU:
            try:
                data = await history.nbu_chart_data(deps.provider, ccy, period, now.astimezone(KYIV))
            except Exception as e:
                log.warning("API: нет архива НБУ по %s: %r", ccy, e)
                return _err(503, "source_unavailable")
        else:
            async with deps.sessionmaker() as s:
                data = await history.bank_chart_data(s, source, ccy, period, now)
    enough = [s for s in data.series if has_enough_points(ChartData([s], data.start, data.end))]
    return web.json_response({
        "source": src, "ccy": ccy, "days": period, "start": int(data.start.timestamp()), "end": int(data.end.timestamp()),
        "since": _time(data.since),  # с какого момента у бота вообще есть история этого банка
        "series": [{"label": s.label, "points": thin(s)} for s in enough],
        "lang": get_lang(),
    })


# --- Настройки пользователя ---

async def _body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise BadRequest("bad_json") from None
    if not isinstance(body, dict):
        raise BadRequest("bad_json")
    return body


async def _settings(request: web.Request) -> web.Response:
    """Ответ на чтение и на любое изменение один: настройки целиком, приложению не нужен второй запрос."""
    async with request.app[DEPS].sessionmaker() as s:
        return web.json_response(await app_settings.view(s, request["device"].user_id))


async def h_settings(request: web.Request) -> web.Response:
    return await _settings(request)


async def h_settings_save(request: web.Request) -> web.Response:
    body = await _body(request)
    async with request.app[DEPS].sessionmaker() as s:
        try:
            await app_settings.save(s, request["device"].user_id, body, datetime.now(KYIV))
        except app_settings.Invalid as e:
            raise BadRequest(str(e)) from None
    return await _settings(request)


async def _alert_value(request: web.Request, target: app_settings.Target) -> Decimal:
    try:
        value = await app_settings.current(request.app[DEPS].provider, target, datetime.now(KYIV))
    except Exception as e:
        log.warning("API: нет курса для уведомления %s: %r", target, e)
        value = None
    if value is None:
        raise SourceUnavailable
    return value


def _target(params: Mapping[str, object]) -> app_settings.Target:
    try:
        return app_settings.target(params.get("kind"), params.get("ccy"), params.get("side", "sale"))
    except app_settings.Invalid as e:
        raise BadRequest(str(e)) from None


async def h_alert_value(request: web.Request) -> web.Response:
    """Текущее значение того, за чем хотят следить: показать рядом с полем порога."""
    return web.json_response({"value": _dec(await _alert_value(request, _target(request.query)))})


async def h_alert_add(request: web.Request) -> web.Response:
    """threshold как в чате: «42.5» (один раз, когда курс дойдёт) или «1.5%» (каждое изменение)."""
    body = await _body(request)
    target = _target(body)
    try:
        threshold = app_settings.threshold(target, body.get("threshold"))
        value = await _alert_value(request, target)
        async with request.app[DEPS].sessionmaker() as s:
            await app_settings.add_alert(s, request["device"].user_id, target, threshold, value)
    except app_settings.Invalid as e:
        raise BadRequest(str(e)) from None
    return await _settings(request)


async def h_alert_delete(request: web.Request) -> web.Response:
    alert_id = (await _body(request)).get("id")
    if type(alert_id) is not int or not 0 < alert_id < 2**31:
        raise BadRequest("bad_id")
    async with request.app[DEPS].sessionmaker() as s:
        await repo.delete_alert(s, request["device"].user_id, alert_id)
    return await _settings(request)


# --- Push ---

async def h_fcm(request: web.Request) -> web.Response:
    """Телефон сообщает свой адрес в Firebase; null: push выключили в приложении."""
    deps, token = request.app[DEPS], (await _body(request)).get("token")
    if token is not None and (not isinstance(token, str) or not 20 <= len(token) <= 4096):
        raise BadRequest("bad_token")
    async with deps.sessionmaker() as s:
        await app_repo.set_fcm(s, request["device"].id, token)
    return web.json_response({"push": deps.pusher is not None})


async def h_push_test(request: web.Request) -> web.Response:
    """«Проверить push»: пробное уведомление только на этот телефон, в Telegram ничего не пишем.
    id: метка, по ней телефон считает, за сколько push дошёл; delay: через сколько секунд отправить."""
    deps, dev, body = request.app[DEPS], request["device"], await _body(request)
    probe, delay = body.get("id"), body.get("delay", 0)
    if not isinstance(probe, str) or not 1 <= len(probe) <= 64 or type(delay) is not int or not 0 <= delay <= PROBE_DELAY_MAX:
        raise BadRequest("bad_probe")
    if deps.pusher is None or not dev.fcm_token:
        return _err(409, "no_push")
    now = deps.clock()
    if now - deps.probes.get(dev.id, now - PROBE_EVERY) < PROBE_EVERY:
        return _err(429, "too_many_requests")
    deps.probes[dev.id] = now
    result = await deps.pusher.probe(dev.id, dev.fcm_token, get_lang(), probe, delay)
    if result == GONE:
        return _err(409, "no_push")
    return web.json_response({"ok": True}) if result == OK else _err(502, "push_failed")


# --- Лента для приложения на ПК ---

def _event(m: AppMessage) -> dict:
    return {"id": m.id, "ts": int(m.sent_at.replace(tzinfo=timezone.utc).timestamp()), "cat": m.kind, "head": m.title,
            "text": m.body, "key": m.key, "silent": m.silent, "open": f"{m.src};{m.ccy}" if m.src else ""}


async def h_events(request: web.Request) -> web.Response:
    """Push у Windows нет: приложение на ПК само спрашивает новые сообщения раз в 30 с. Отдаёт те, что новее after,
    старые первыми; без after только номер последнего. after больше последнего (ленту завели заново): reset."""
    user_id, text = request["device"].user_id, request.query.get("after")
    if text is not None and not (text.isascii() and text.isdigit() and len(text) <= 9):
        raise BadRequest("bad_after")
    async with request.app[DEPS].sessionmaker() as s:
        last = await app_repo.last_message(s, user_id)
        if text is None or int(text) > last:
            return web.json_response({"events": [], "last": last, "more": False, "reset": text is not None})
        rows = await app_repo.messages_after(s, user_id, int(text), EVENTS_PAGE + 1)
    page = rows[:EVENTS_PAGE]
    return web.json_response({"events": [_event(m) for m in page], "last": max([last, *(m.id for m in page)]),
                              "more": len(rows) > EVENTS_PAGE, "reset": False})


def make_app(deps: Deps) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=16 * 1024)
    app[DEPS] = deps
    app.add_routes([
        web.get("/api/v1/health", h_health), web.get("/api/v1/me", h_me),
        web.post("/api/v1/link", h_link), web.post("/api/v1/logout", h_logout),
        web.get("/api/v1/sources", h_sources), web.get("/api/v1/rates", h_rates),
        web.get("/api/v1/compare", h_compare), web.get("/api/v1/metals", h_metals),
        web.get("/api/v1/crypto", h_crypto), web.get("/api/v1/chart", h_chart),
        web.get("/api/v1/settings", h_settings), web.post("/api/v1/settings", h_settings_save),
        web.get("/api/v1/alerts/value", h_alert_value), web.post("/api/v1/alerts", h_alert_add),
        web.post("/api/v1/alerts/delete", h_alert_delete),
        web.post("/api/v1/fcm", h_fcm), web.post("/api/v1/push/test", h_push_test),
        web.get("/api/v1/events", h_events),
    ])
    return app


async def start(deps: Deps, host: str = "0.0.0.0") -> web.AppRunner:
    """В контейнере слушаем все адреса: наружу порт не выходит, compose публикует его только на 127.0.0.1."""
    runner = web.AppRunner(make_app(deps), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, deps.app.port).start()
    log.info("API приложения слушает порт %s, публичный адрес %s", deps.app.port, deps.app.url)
    return runner
