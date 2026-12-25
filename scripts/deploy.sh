#!/usr/bin/env bash
# Обновляет бота до свежего main и перезапускает контейнеры.
# Запускается GitHub Actions по SSH (ключ в authorized_keys привязан к этому скрипту),
# можно запускать и руками:
#   ~/BankInfo_bot/scripts/deploy.sh            обновиться до свежего main
#   ~/BankInfo_bot/scripts/deploy.sh rollback   вернуть предыдущий образ бота
#
# Образ берётся готовым из GHCR (его собирает GitHub Actions), так серверу с 1 ГБ RAM
# не нужно ставить пакеты. Если скачать не вышло, образ собирается на месте.
# Перед обновлением текущий образ сохраняется как bankinfo-bot:previous; если новый
# не стал healthy, скрипт сам возвращает предыдущий.
set -euo pipefail

IMAGE=bankinfo-bot:local
PREVIOUS=bankinfo-bot:previous
REGISTRY=ghcr.io/testbox017-lab/bankinfo_bot
HEALTH_TIMEOUT=240
PREDEPLOY_DUMP=""

# Всё тело в функциях: bash прочитает скрипт целиком до git pull,
# который может заменить этот же файл.
main() {
  cd "$(dirname "$(readlink -f "$0")")/.."

  # Два деплоя одновременно (ручной и из GitHub) ломают docker compose: второй ждёт первого
  exec 9>/tmp/bankinfo-deploy.lock
  if ! flock -n 9; then
    echo "==> Идёт другой деплой, жду его окончания"
    flock 9
  fi

  case "${1:-${SSH_ORIGINAL_COMMAND:-deploy}}" in
    rollback) rollback ;;
    *) deploy ;;
  esac
}

deploy() {
  local before
  before="$(git rev-parse HEAD)"
  echo "==> git pull"
  git pull --ff-only origin main
  local sha
  sha="$(git rev-parse HEAD)"
  echo "==> Текущая версия: $(git log -1 --format='%h %s')"
  mkdir -p run

  echo "==> Донастройка сервера (swap, права .env, cron бэкапа)"
  ./scripts/server-setup.sh || echo "!! server-setup не удался, продолжаю деплой"

  if [ "$(cat run/image-sha 2>/dev/null)" = "$sha" ] && docker image inspect "$IMAGE" >/dev/null 2>&1; then
    # Образ для этой версии уже стоит: не трогаем bankinfo-bot:previous, иначе потеряем откат
    echo "==> Образ этой версии уже установлен"
  else
    if docker image inspect "$IMAGE" >/dev/null 2>&1; then
      docker tag "$IMAGE" "$PREVIOUS"
      cp run/version run/version.previous 2>/dev/null || true
    fi
    echo "==> Скачиваю готовый образ $REGISTRY:${sha:0:7}"
    if docker pull -q "$REGISTRY:$sha" >/dev/null 2>&1; then
      docker tag "$REGISTRY:$sha" "$IMAGE"
    else
      echo "    Не вышло (образ ещё не собран или закрыт), собираю на сервере"
      docker compose build bot
    fi
  fi

  # Бот применит новые миграции при старте, а откат образа схему назад не вернёт: сначала копия базы
  if ! git diff --quiet "$before" HEAD -- bot/db/migrations/versions; then
    predeploy_backup "$before"
  fi

  start

  if ! wait_healthy; then
    if docker image inspect "$PREVIOUS" >/dev/null 2>&1; then
      echo "!! Новая версия не поднялась, возвращаю предыдущий образ"
      if [ -n "$PREDEPLOY_DUMP" ]; then
        echo "!! Новая версия могла уже поменять схему базы. Если старая версия ругается на базу,"
        echo "!! верните копию: README, раздел «Миграции базы», файл $PREDEPLOY_DUMP"
      fi
      docker tag "$PREVIOUS" "$IMAGE"
      start
      wait_healthy || true
    fi
    rm -f run/image-sha
    exit 1
  fi
  echo "$sha" > run/image-sha
  save_version
  docker compose ps

  echo "==> Удаляю старые образы"
  docker images "$REGISTRY" --format '{{.Repository}}:{{.Tag}}' | grep -v ":$sha\$" | xargs -r docker rmi >/dev/null 2>&1 || true
  docker image prune -f >/dev/null
  # Сборка на сервере (если образ не скачался) оставляет кэш BuildKit на гигабайты: на диске 19 ГБ это заметно
  docker builder prune -f >/dev/null 2>&1 || true
  echo "==> Готово"
}

rollback() {
  if ! docker image inspect "$PREVIOUS" >/dev/null 2>&1; then
    echo "!! Предыдущего образа нет, откатываться не на что"
    exit 1
  fi
  echo "==> Возвращаю предыдущий образ бота"
  docker tag "$IMAGE" bankinfo-bot:rolled-back 2>/dev/null || true
  docker tag "$PREVIOUS" "$IMAGE"
  start
  wait_healthy
  rm -f run/image-sha
  if [ -f run/version.previous ]; then
    echo "$(cat run/version.previous) (откат)" > run/version
  fi
  echo "==> Готово. Код в ~/BankInfo_bot остался новым; следующий деплой снова поставит свежую версию."
}

# Версия для /status. Пишем, только когда новый образ поднялся: иначе после автоматического отката
# /status показывал бы версию, которая не работает. run/version.previous (для rollback) меняется
# вместе с образом bankinfo-bot:previous
save_version() {
  git log -1 --format='%h от %cd: %s' --date=format:'%d.%m.%Y %H:%M' > run/version
}

# Копия базы перед деплоем с новыми миграциями; лежит рядом с ежедневными бэкапами
predeploy_backup() {
  local dir file
  dir="$(grep -E '^BACKUP_DIR=' .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\r\"'" || true)"
  dir="${dir:-$HOME/backups/bankinfo}"
  if [ -z "$(docker compose ps -q db 2>/dev/null)" ]; then
    echo "==> Новые миграции базы, но база ещё не запущена: копировать нечего"
    return 0
  fi
  mkdir -p "$dir"
  chmod 700 "$dir"
  file="$dir/bankinfo-$(date +%Y-%m-%d_%H%M)-before-${1:0:7}.dump"
  echo "==> В этой версии новые миграции базы, сохраняю копию: $file"
  if docker compose exec -T db pg_dump -U bankinfo -Fc bankinfo > "$file.part"; then
    mv "$file.part" "$file"
    chmod 600 "$file"
    PREDEPLOY_DUMP="$file"
  else
    rm -f "$file.part"
    echo "!! Копию базы сделать не удалось, деплой остановлен (бот работает на прежней версии)"
    exit 1
  fi
}

# Запускает контейнеры из образа bankinfo-bot:local; пересоздаёт бота, если он на другом образе
start() {
  echo "==> docker compose up -d"
  docker compose up -d --no-build --remove-orphans
  local running wanted
  running="$(docker inspect -f '{{.Image}}' "$(docker compose ps -q bot)" 2>/dev/null || true)"
  wanted="$(docker image inspect -f '{{.Id}}' "$IMAGE")"
  if [ "$running" != "$wanted" ]; then
    docker compose up -d --no-build --force-recreate bot
  fi
}

# Ждёт, пока healthcheck контейнера бота станет healthy (пульс планировщика свежий)
wait_healthy() {
  echo "==> Жду, пока бот станет healthy (до ${HEALTH_TIMEOUT} с)"
  local id status waited=0
  id="$(docker compose ps -q bot)"
  while [ "$waited" -lt "$HEALTH_TIMEOUT" ]; do
    status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo missing)"
    case "$status" in
      healthy) echo "    healthy за ${waited} с"; return 0 ;;
      unhealthy|exited|dead|missing) break ;;
    esac
    sleep 5
    waited=$((waited + 5))
  done
  echo "!! Бот не стал healthy (статус: $status). Последние логи:"
  docker compose logs --tail 50 bot
  return 1
}

main "$@"
exit
