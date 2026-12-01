# BankInfo bot

Telegram-бот на aiogram 3: курсы валют ПриватБанка (наличный и безналичный), Монобанка и официальный курс НБУ, цены на банковские металлы по курсу НБУ (золото, серебро, платина, палладий).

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
- `/rates` — курсы валют, кнопки «ПриватБанк / Монобанк / НБУ», для Привата ещё «Наличный / Безналичный». У Монобанка и НБУ показываются основные валюты (USD, EUR, PLN, GBP, CHF, CZK, CAD, JPY, CNY, TRY). Монобанк отдаёт курсы не чаще раза в 5 минут, поэтому его курсы кэшируются минимум на 5 минут. Если банк временно не отвечает, бот показывает последний полученный курс.
- `/metals` — металлы НБУ, цена за унцию и за грамм
- `/chart` или кнопка «📈 График» на экране курсов — картинка с графиком курса за неделю, месяц, 3 месяца или год; период и валюта переключаются кнопками под картинкой. По НБУ графики есть сразу за любой период (берутся из архива НБУ). Для Привата и Монобанка бот сам сохраняет курсы каждые 10 минут (только когда курс изменился), поэтому их графики наполняются со дня установки этой версии.
- `/convert` или кнопка «💱 Конвертер» — пересчёт гривен в валюту и обратно по курсу выбранного банка. Банк, валюта и направление выбираются кнопками, сумма кнопкой (100 / 500 / 1000 / 5000) или сообщением (`2500`, `99,90`). Гривны в валюту считаются по курсу продажи банка, валюта в гривны по курсу покупки.
- Кнопка «⚙️ Рассылка и уведомления»:
  - ежедневная сводка (USD, EUR, PLN, GBP по всем банкам + металлы) в выбранное время по Киеву;
  - уведомления по любому банку, когда курс продажи (у НБУ официальный курс) сдвинулся на 0.5 / 1 / 2 / 5 % от последнего значения (и вверх, и вниз). После уведомления отсчёт идёт от нового значения.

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
| Обновить до свежего кода вручную | `./scripts/deploy.sh` |
| Остановить | `docker compose down` |
| Бэкап базы | `docker compose exec -T db pg_dump -U bankinfo bankinfo > backup.sql` |

`docker compose down -v` удалит и базу вместе с настройками пользователей, без нужды так не делайте.

## Автодеплой из GitHub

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
