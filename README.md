# BankInfo bot

Telegram-бот на aiogram 3: курсы валют ПриватБанка (наличный и безналичный) и цены на банковские металлы по курсу НБУ (золото, серебро, платина, палладий).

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

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

## Дальше по плану

2. PostgreSQL, ежедневная рассылка, уведомления о смене курса.
3. Docker и развёртывание на Hetzner.
