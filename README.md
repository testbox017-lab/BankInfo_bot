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

## Дальше по плану

3. Docker и развёртывание на Hetzner.
