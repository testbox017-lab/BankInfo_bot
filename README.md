<div align="center">

<img src="assets/avatar.png" width="160" alt="BankInfo bot">

# BankInfo bot

**Telegram-бот: курсы валют ПриватБанка, Монобанка и НБУ, цены на банковские металлы, графики и конвертер**

[![Tests](https://github.com/testbox017-lab/BankInfo_bot/actions/workflows/tests.yml/badge.svg)](https://github.com/testbox017-lab/BankInfo_bot/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![aiogram](https://img.shields.io/badge/aiogram-3-2CA5E0?logo=telegram&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![matplotlib](https://img.shields.io/badge/charts-matplotlib-11557c)
![Docker](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Возможности](#-возможности) · [Команды](#-команды) · [Быстрый старт](#-быстрый-старт) · [Настройки](#-настройки) · [Развёртывание](#-развёртывание-на-сервере-ubuntu-hetzner) · [Автодеплой](#-автодеплой-из-github)

</div>

---

## ✨ Возможности

- 💱 **Курсы трёх источников** — ПриватБанк (наличный и безналичный), Монобанк и официальный курс НБУ, переключение кнопками.
- 🥇 **Металлы НБУ** — золото, серебро, платина, палладий: цена за тройскую унцию и за грамм.
- 📈 **Графики курса** — за неделю, месяц, 3 месяца или год, картинкой прямо в чате.
- 🧮 **Конвертер валют** — гривны в валюту и обратно по курсу выбранного банка.
- 📬 **Ежедневная сводка** — USD, EUR, PLN, GBP по всем банкам и металлы в выбранное время по Киеву.
- 🔔 **Уведомления о скачках** — по любому банку, когда курс сдвинулся на 0.5 / 1 / 2 / 5 %.
- 🔘 **Меню на inline-кнопках** — всё доступно без набора команд.
- 🔒 **Закрытый доступ** — белый список пользователей по Telegram ID.
- 🛟 **Устойчивость** — кэш ответов API; если банк не отвечает, бот показывает последний полученный курс.
- 🐳 **Docker Compose и автодеплой** — бот и PostgreSQL поднимаются одной командой, обновление на сервере после каждого merge в `main`.

## 💬 Команды

| Команда | Что делает |
| --- | --- |
| `/start`, `/menu` | Главное меню на кнопках |
| `/rates` | Курсы валют: кнопки «ПриватБанк / Монобанк / НБУ», для Привата ещё «Наличный / Безналичный» |
| `/metals` | Металлы НБУ, цена за унцию и за грамм |
| `/chart` | График курса; период и валюта переключаются кнопками под картинкой |
| `/convert` | Конвертер: банк, валюта, направление и сумма выбираются кнопками или вводом (`2500`, `99,90`) |
| ⚙️ «Рассылка и уведомления» | Ежедневная сводка и пороги уведомлений |

<details>
<summary>Подробнее о командах</summary>

- `/menu` — главное меню на кнопках
- `/rates` — курсы валют, кнопки «ПриватБанк / Монобанк / НБУ», для Привата ещё «Наличный / Безналичный». У Монобанка и НБУ показываются основные валюты (USD, EUR, PLN, GBP, CHF, CZK, CAD, JPY, CNY, TRY). Монобанк отдаёт курсы не чаще раза в 5 минут, поэтому его курсы кэшируются минимум на 5 минут. Если банк временно не отвечает, бот показывает последний полученный курс.
- `/metals` — металлы НБУ, цена за унцию и за грамм
- `/chart` или кнопка «📈 График» на экране курсов — картинка с графиком курса за неделю, месяц, 3 месяца или год; период и валюта переключаются кнопками под картинкой. По НБУ графики есть сразу за любой период (берутся из архива НБУ). Для Привата и Монобанка бот сам сохраняет курсы каждые 10 минут (только когда курс изменился), поэтому их графики наполняются со дня установки этой версии.
- `/convert` или кнопка «💱 Конвертер» — пересчёт гривен в валюту и обратно по курсу выбранного банка. Банк, валюта и направление выбираются кнопками, сумма кнопкой (100 / 500 / 1000 / 5000) или сообщением (`2500`, `99,90`). Гривны в валюту считаются по курсу продажи банка, валюта в гривны по курсу покупки.
- Кнопка «⚙️ Рассылка и уведомления»:
  - ежедневная сводка (USD, EUR, PLN, GBP по всем банкам + металлы) в выбранное время по Киеву;
  - уведомления по любому банку, когда курс продажи (у НБУ официальный курс) сдвинулся на 0.5 / 1 / 2 / 5 % от последнего значения (и вверх, и вниз). После уведомления отсчёт идёт от нового значения.

</details>

## 📡 Источники данных

| Данные | Источник |
| --- | --- |
| Курсы ПриватБанка | Публичное API ПриватБанка (наличный и безналичный курс) |
| Курсы Монобанка | Публичное API Монобанка (обновляется не чаще раза в 5 минут) |
| Официальный курс и архив для графиков | Открытые данные Национального банка Украины |
| Банковские металлы | Открытые данные НБУ |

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
| `ADMIN_IDS` | | пусто | Кто одобряет запросы доступа. Пусто = все из `ALLOWED_USERS` |
| `POSTGRES_PASSWORD` | ✅ в Docker | — | Пароль базы для docker-compose |
| `DATABASE_URL` | без Docker | `postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo` | Строка подключения к PostgreSQL. В Docker собирается сама |
| `CACHE_TTL` | | `300` | Сколько секунд держать ответы API в кэше |
| `ALERT_CHECK_MINUTES` | | `10` | Как часто (в минутах) проверять пороги уведомлений |

## 🔑 Запросы доступа

Если `ALLOWED_USERS` заполнен, бот закрытый. Незнакомый человек на любое сообщение получает кнопку «🔑 Запросить доступ». Администраторам (`ADMIN_IDS`, а если пусто, все из `ALLOWED_USERS`) приходит сообщение с именем, @username и Telegram ID и кнопками «Одобрить / Отклонить». Одобренные хранятся в базе, править `.env` не нужно.

Список одобренных и кнопки «закрыть доступ»: команда `/users` или «⚙️ Рассылка и уведомления → 👥 Пользователи бота» (видно только администраторам). Когда доступ закрыт, рассылка и уведомления этому человеку удаляются. Люди из `ALLOWED_USERS` всегда имеют доступ.

## 🗂 Структура проекта

```
bot/
├── __main__.py      # точка входа: python -m bot
├── app.py           # сборка Dispatcher и роутеров
├── config.py        # чтение настроек из окружения
├── handlers/        # команды и inline-кнопки: курсы, графики, конвертер, настройки
├── keyboards.py     # клавиатуры меню
├── formatting.py    # оформление сообщений
├── charts.py        # рисование графиков (matplotlib)
├── history.py       # история курсов для графиков
├── converter.py     # расчёт конвертации
├── notifications.py # ежедневная сводка и уведомления о скачках
├── middlewares.py   # белый список пользователей
├── services/        # клиенты API ПриватБанка, Монобанка и НБУ, кэш
└── db/              # модели SQLAlchemy и работа с PostgreSQL
scripts/deploy.sh    # обновление на сервере (вызывается автодеплоем)
tests/               # pytest
```

## 🧪 Тесты

```bash
pip install -r requirements-dev.txt
pytest
# те же тесты на настоящем PostgreSQL:
TEST_DATABASE_URL=postgresql+asyncpg://bankinfo:bankinfo@localhost:5432/bankinfo_test pytest
```

Тесты автоматически запускаются в GitHub Actions на каждый pull request и push в `main`.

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
| Обновить до свежего кода вручную | `./scripts/deploy.sh` |
| Остановить | `docker compose down` |
| Бэкап базы прямо сейчас | `./scripts/backup.sh` |

`docker compose down -v` удалит и базу вместе с настройками пользователей, без нужды так не делайте.

## 🩺 Мониторинг

- **Ошибки.** Если в боте случилась необработанная ошибка, пользователь получает «попробуйте чуть позже», а админы сообщение с текстом ошибки (одна и та же ошибка не чаще раза в 30 минут).
- **Банки.** Если ПриватБанк, Монобанк или НБУ не отвечают дольше часа, админам приходит предупреждение, а когда источник снова заработал, второе сообщение.
- **Планировщик** (рассылка, уведомления, история) перезапускается сам, если упал, и пишет об этом админу.
- **`/status`** (только для админов): версия, время запуска, когда каждый источник последний раз ответил, число пользователей и уведомлений, результат последнего бэкапа.
- **Healthcheck.** Планировщик раз в минуту обновляет файл пульса, `docker compose ps` показывает `healthy` или `unhealthy`.
- **Внешний сторож (по желанию).** Бот не может сообщить, что сервер выключился. Для этого заведите бесплатную проверку на [healthchecks.io](https://healthchecks.io) (Period 5 минут, Grace 15 минут, уведомления в Telegram или на почту) и впишите её ссылку в `.env` как `HC_URL=`. Бот пингует её каждые 5 минут; если пинги пропали, сервис напишет вам. Вторая проверка (Period 1 день) для бэкапов задаётся в `HC_BACKUP_URL=`.

## 🗄 Бэкапы

Каждую ночь в 03:30 (по времени сервера) cron запускает `scripts/backup.sh`:

- `pg_dump` базы в `~/backups/bankinfo/bankinfo-ДАТА.dump`, архив сразу проверяется на читаемость;
- хранятся копии за последние 14 дней (`BACKUP_KEEP_DAYS` в `.env`);
- по понедельникам копия приходит первому админу в Telegram файлом, без звука (`BACKUP_TELEGRAM=weekly`, можно `daily` или `off`). Так копия есть и вне сервера;
- если задан `HC_BACKUP_URL` (бесплатный [healthchecks.io](https://healthchecks.io)), сервис напишет вам, когда бэкап не прошёл или не запускался.

Ставить ничего не нужно: cron, swap 1 ГБ и права на `.env` настраивает `scripts/server-setup.sh`, его запускает каждый деплой. Журнал бэкапов: `/var/log/bankinfo-backup.log`.

**Восстановление** (из папки `~/BankInfo_bot`; текущие данные в базе заменятся данными из бэкапа):

```bash
docker compose stop bot
docker compose exec -T db pg_restore -U bankinfo -d bankinfo --clean --if-exists < ~/backups/bankinfo/bankinfo-ДАТА.dump
docker compose start bot
```

Файл из Telegram сначала скопируйте на сервер, например `scp bankinfo-ДАТА.dump root@IP:~/`.

## 🔄 Автодеплой из GitHub

После каждого push (или merge PR) в `main` GitHub Actions прогоняет тесты и, если они зелёные, заходит на сервер по SSH и запускает `scripts/deploy.sh`: `git pull`, `docker compose up -d --build`, проверка, что бот поднялся. Ход выкладки виден во вкладке **Actions** репозитория, шаг `deploy`.

Ключ для GitHub отдельный и умеет только запускать `scripts/deploy.sh`: войти с ним в консоль сервера нельзя.

**Настройка (один раз), на сервере под root:**

```bash
cd ~/BankInfo_bot && git pull
ssh-keygen -t ed25519 -N "" -C github-deploy -f ~/.ssh/github_deploy
echo "command=\"$HOME/BankInfo_bot/scripts/deploy.sh\",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty $(cat ~/.ssh/github_deploy.pub)" >> ~/.ssh/authorized_keys
```

Затем в репозитории **Settings → Secrets and variables → Actions → New repository secret** добавить три секрета:

| Имя | Значение |
| --- | --- |
| `DEPLOY_HOST` | IP-адрес сервера |
| `DEPLOY_SSH_KEY` | весь вывод `cat ~/.ssh/github_deploy`, включая строки `-----BEGIN…` и `-----END…` |
| `DEPLOY_HOST_KEY` | вывод `cat /etc/ssh/ssh_host_ed25519_key.pub` |

Пока секретов нет, шаг `deploy` просто пропускается с предупреждением.

Отключить автодеплой: удалить строку с `github-deploy` из `~/.ssh/authorized_keys` на сервере.

## 📄 Лицензия

[MIT](LICENSE)
