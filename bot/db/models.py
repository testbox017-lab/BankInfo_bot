from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Telegram user id
    chat_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str | None] = mapped_column(String(64))
    # Имя и фамилия из Telegram (для /users); None у записей, созданных до миграции 0007
    name: Mapped[str | None] = mapped_column(String(128))
    # Время ежедневной рассылки по Киеву; None = рассылка выключена
    daily_time: Mapped[time | None] = mapped_column(Time)
    # Дата (по Киеву) последней отправленной сводки: по ней досылаем пропущенную после перезапуска
    last_daily_sent: Mapped[date | None] = mapped_column(Date)
    # Что класть в сводку: значения Source и «metals» через запятую; None = всё
    digest_sources: Mapped[str | None] = mapped_column(Text)
    # Валюты сводки через запятую; None = DIGEST_CCYS по умолчанию
    digest_ccys: Mapped[str | None] = mapped_column(Text)
    # Слать только по будням
    digest_weekdays: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Язык интерфейса: ru | uk. Ставится по настройке Telegram при первом сообщении, меняется в настройках
    lang: Mapped[str | None] = mapped_column(String(8))
    # Любимый банк: последний открытый источник курсов (значение Source); None = ПриватБанк, наличный
    fav_source: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Последняя активность (UTC без часового пояса, как created_at); обновляется не чаще раза в час
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)
    # Тихие часы по Киеву: с quiet_from до quiet_to уведомления о курсе не шлём; None = выключены
    quiet_from: Mapped[int | None] = mapped_column(SmallInteger)
    quiet_to: Mapped[int | None] = mapped_column(SmallInteger)

    alerts: Mapped[list["Alert"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Alert(Base):
    """Уведомление о курсе.

    mode=pct: сообщить, когда курс сдвинулся на threshold_pct % от baseline (baseline затем сдвигается).
    mode=above / below: один раз сообщить, когда курс поднимется до target или опустится до него.
    side: какой курс банка следим, продажи (sale) или покупки (buy); у НБУ один курс, там sale.
    """

    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("user_id", "kind", "ccy", "side", "mode", name="uq_alerts_target"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))  # значение Source (cash, mono, pumb_card…), не длиннее 16
    ccy: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(4), default="sale", server_default="sale")
    mode: Mapped[str] = mapped_column(String(5), default="pct", server_default="pct")
    threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    target: Mapped[Decimal | None] = mapped_column(Numeric(14, 5))
    baseline: Mapped[Decimal] = mapped_column(Numeric(14, 5))
    # Разовое уведомление сработало в тихие часы (UTC без пояса): пришлём, когда они закончатся
    night_at: Mapped[datetime | None] = mapped_column(DateTime)

    user: Mapped[User] = relationship(back_populates="alerts")


class RateSnapshot(Base):
    """История курсов банков для графиков. Пишется планировщиком, только когда курс изменился."""

    __tablename__ = "rate_history"
    __table_args__ = (Index("ix_rate_history_lookup", "source", "ccy", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    source: Mapped[str] = mapped_column(String(16))  # значение Source
    ccy: Mapped[str] = mapped_column(String(8))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    buy: Mapped[Decimal] = mapped_column(Numeric(14, 5))
    sale: Mapped[Decimal] = mapped_column(Numeric(14, 5))


class AccessRequest(Base):
    """Доступ к боту, выданный через запрос (дополнительно к ALLOWED_USERS из .env)."""

    __tablename__ = "access_requests"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Telegram user id
    chat_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(128))
    username: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))  # pending | approved | denied
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AppDevice(Base):
    """Телефон с Android-приложением. token_hash: sha256 токена; до подключения это одноразовый код из /app add."""

    __tablename__ = "app_devices"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_app_devices_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    linked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)
    # Сообщение с QR в чате: удаляем после подключения или в code_until (UTC). None = удалять нечего
    code_until: Mapped[datetime | None] = mapped_column(DateTime)
    code_chat: Mapped[int | None] = mapped_column(BigInteger)
    code_msg: Mapped[int | None] = mapped_column(BigInteger)
    # Адрес телефона в Firebase; None = push на него не слать
    fcm_token: Mapped[str | None] = mapped_column(Text)


class AppMessage(Base):
    """Сообщение бота для приложений (лента): приложение на ПК забирает новые по номеру, push у Windows нет."""

    __tablename__ = "app_messages"
    # AUTOINCREMENT: номер удалённого сообщения не достанется новому, иначе ПК счёл бы новое уже показанным
    __table_args__ = (Index("ix_app_messages_user", "user_id", "id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    sent_at: Mapped[datetime] = mapped_column(DateTime)  # UTC
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    # Одинаковый key у повторов одного сигнала; src и ccy: какой курс открыть по нажатию
    key: Mapped[str] = mapped_column(String(32))
    src: Mapped[str] = mapped_column(String(16))
    ccy: Mapped[str] = mapped_column(String(16))
    silent: Mapped[bool] = mapped_column(Boolean)
