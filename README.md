<div align="center">

<img src="assets/avatar.png" width="160" alt="BankInfo bot">

# BankInfo bot

**Telegram-бот с курсами валют ПриватБанка и ценами на банковские металлы НБУ**

[![Tests](https://github.com/testbox017-lab/BankInfo_bot/actions/workflows/tests.yml/badge.svg)](https://github.com/testbox017-lab/BankInfo_bot/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![aiogram](https://img.shields.io/badge/aiogram-3-2CA5E0?logo=telegram&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Возможности](#-возможности) · [Команды](#-команды) · [Быстрый старт](#-быстрый-старт) · [Настройки](#-настройки) · [Развёртывание](#-развёртывание-на-сервере-ubuntu-hetzner)

</div>

---

## ✨ Возможности

- 💱 **Курсы ПриватБанка** — наличный и безналичный курс покупки/продажи по всем валютам, которые отдаёт API.
- 🥇 **Металлы НБУ** — золото, серебро, платина, палладий: цена за тройскую унцию и за грамм.
- 📬 **Ежедневная сводка** — курсы и металлы в выбранное время по Киеву.
- 🔔 **Уведомления о скачках** — когда курс продажи сдвинулся на 0.5 / 1 / 2 / 5 % (вверх или вниз).
- 🔘 **Меню на inline-кнопках** — всё доступно без набора команд.
- 🔒 **Закрытый доступ** — белый список пользователей по Telegram ID.
- ⚡ **Кэш ответов API**, чтобы не дёргать банки на каждый запрос.
- 🐳 **Docker Compose** — бот и PostgreSQL поднимаются одной командой.

## 💬 Команды

| Команда | Что делает |
| --- | --- |
| `/start`, `/menu` | Главное меню на кнопках |
| `/rates` | Курсы ПриватБанка, переключение «Наличный / Безналичный» |
| `/metals` | Металлы НБУ, цена за унцию и за грамм |
| ⚙️ «Рассылка и уведомления» | Включить ежедневную сводку и пороги уведомлений |

После уведомления отсчёт порога идёт от нового значения курса.

## 📡 Источники данных

| Данные | Источник |
| --- | --- |
| Курсы валют | Публичное API ПриватБанка (наличный и безналичный курс) |
| Банковские металлы | Открытые данные Национального банка Украины |

## 🚀 Быстрый старт

Нужны Python 3.12+ и PostgreSQL. Базу проще всего поднять в Docker:

```bash
docker run -d --name bankinfo-db -p 5432:5432 \
  -e POSTGRES_USER=bankinfo -e POSTGRES_PASSWORD=bankinfo -e POSTGRES_DB=bankinfo \
  -v bankinfo-db:/var/lib/postgresql/data postgres:16
```

Затем сам бот:

```bash
git clone https://github.com/testbox017-lab/BankInfo_bot.git && cd BankInfo_bot
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # впишите BOT_TOKEN и свой Telegram ID в ALLOWED_USERS
set -a && . ./.env && set +a
python -m bot
```

Таблицы в базе создаются автоматически при старте. Свой Telegram ID можно узнать у [@userinfobot](https://t.me/userinfobot).

## 🔧 Настройки

Все настройки задаются в `.env` (образец в [`.env.example`](.env.example)).

| Переменная | Обязательна | По умолчанию | Описание |
| --- | :---: | --- | --- |
| `BOT_TOKEN` | ✅ | — | Токен бота от [@BotFather](https://t.me/BotFather) |
| `ALLOWED_USERS` | | пусто | Telegram ID через запятую. Пусто = бот открыт для всех |
| `POSTGRES_PASSWORD` | ✅ в Docker | — | Пароль базы для docker-compose |
| `DATABASE_URL` | без Docker | `postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo` | Строка подключения к PostgreSQL. В Docker собирается сама |
| `CACHE_TTL` | | `300` | Сколько секунд держать ответы API в кэше |
| `ALERT_CHECK_MINUTES` | | `10` | Как часто (в минутах) проверять пороги уведомлений |

## 🗂 Структура проекта

```
bot/
├── __main__.py      # точка входа: python -m bot
├── app.py           # сборка Dispatcher и роутеров
├── config.py        # чтение настроек из окружения
├── handlers/        # команды и inline-кнопки
├── keyboards.py     # клавиатуры меню
├── formatting.py    # оформление сообщений
├── notifications.py # ежедневная сводка и уведомления о скачках
├── middlewares.py   # белый список пользователей
├── services/        # клиенты API ПриватБанка и НБУ, кэш
└── db/              # модели SQLAlchemy и работа с PostgreSQL
tests/               # pytest
```

## 🧪 Тесты

```bash
pip install -r requirements-dev.txt
pytest
# те же тесты на настоящем PostgreSQL:
TEST_DATABASE_URL=postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo_test pytest
```

Тесты автоматически запускаются в GitHub Actions на каждый pull request.

## 🖥 Развёртывание на сервере (Ubuntu, Hetzner)

Всё запускается в Docker: бот и PostgreSQL в одном `docker-compose.yml`, данные базы лежат в томе `db-data` и переживают перезапуски.

**1. Установить Docker (один раз):**

```bash
apt update && apt install -y git nano
curl -fsSL https://get.docker.com | sh
```

**2. Скачать код и заполнить настройки:**

```bash
cd ~
git clone https://github.com/testbox017-lab/BankInfo_bot.git
cd BankInfo_bot
cp .env.example .env
nano .env   # BOT_TOKEN, ALLOWED_USERS, POSTGRES_PASSWORD
```

`DATABASE_URL` в Docker заполнять не нужно, он собирается из `POSTGRES_PASSWORD`.

**3. Запустить:**

```bash
docker compose up -d --build
```

Бот и база запускаются в фоне и сами перезапускаются после сбоя или перезагрузки сервера.

**Полезные команды** (из папки `~/BankInfo_bot`):

| Что | Команда |
| --- | --- |
| Статус | `docker compose ps` |
| Логи бота (выход Ctrl+C) | `docker compose logs -f bot` |
| Перезапуск после правки .env | `docker compose up -d` |
| Обновить до свежего кода | `git pull && docker compose up -d --build` |
| Остановить | `docker compose down` |
| Бэкап базы | `docker compose exec -T db pg_dump -U bankinfo bankinfo > backup.sql` |

`docker compose down -v` удалит и базу вместе с настройками пользователей, без нужды так не делайте.

## 📄 Лицензия

[MIT](LICENSE)
