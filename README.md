# BankInfo bot

Telegram-бот на aiogram 3: курсы валют ПриватБанка (наличный и безналичный) и цены на банковские металлы по курсу НБУ (золото, серебро, платина, палладий).

## База данных

Боту нужен PostgreSQL. Таблицы создаются автоматически при старте. Быстрее всего поднять базу в Docker:

```bash
docker run -d --name bankinfo-db -p 5432:5432 \
  -e POSTGRES_USER=bankinfo -e POSTGRES_PASSWORD=bankinfo -e POSTGRES_DB=bankinfo \
  -v bankinfo-db:/var/lib/postgresql/data postgres:16
```

Строка подключения по умолчанию в `.env.example` подходит к этой команде. В шаге 3 база и бот поедут в один docker-compose.

## Запуск локально

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # впишите BOT_TOKEN и свой Telegram ID в ALLOWED_USERS
set -a && . ./.env && set +a
python -m bot
```

Свой Telegram ID можно узнать у @userinfobot.

## Команды

- `/menu` — главное меню на кнопках
- `/rates` — курсы ПриватБанка, переключение «Наличный / Безналичный»
- `/metals` — металлы НБУ, цена за унцию и за грамм
- Кнопка «⚙️ Рассылка и уведомления»:
  - ежедневная сводка (наличный и безналичный курс + металлы) в выбранное время по Киеву;
  - уведомления, когда курс продажи валюты сдвинулся на 0.5 / 1 / 2 / 5 % от последнего значения (и вверх, и вниз). После уведомления отсчёт идёт от нового значения.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
# те же тесты на настоящем PostgreSQL:
TEST_DATABASE_URL=postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo_test pytest
```

## Развёртывание на сервере (Ubuntu, Hetzner)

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
