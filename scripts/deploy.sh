#!/usr/bin/env bash
# Обновляет бота до свежего main и перезапускает контейнеры.
# Запускается GitHub Actions по SSH (ключ в authorized_keys привязан к этому скрипту),
# можно запускать и руками: ~/BankInfo_bot/scripts/deploy.sh
set -euo pipefail

# Всё тело в функции: bash прочитает скрипт целиком до git pull,
# который может заменить этот же файл.
main() {
  cd "$(dirname "$(readlink -f "$0")")/.."

  echo "==> git pull"
  git pull --ff-only origin main
  echo "==> Текущая версия: $(git log -1 --format='%h %s')"
  mkdir -p run
  git log -1 --format='%h от %cd: %s' --date=format:'%d.%m.%Y %H:%M' > run/version

  echo "==> Донастройка сервера (swap, права .env, cron бэкапа)"
  ./scripts/server-setup.sh || echo "!! server-setup не удался, продолжаю деплой"

  echo "==> docker compose up -d --build"
  docker compose up -d --build --remove-orphans

  echo "==> Проверяю, что бот запустился"
  sleep 15
  if [ -z "$(docker compose ps --status running -q bot)" ]; then
    echo "!! Контейнер бота не запущен. Последние логи:"
    docker compose logs --tail 50 bot
    exit 1
  fi
  docker compose ps

  echo "==> Удаляю старые образы"
  docker image prune -f >/dev/null
  echo "==> Готово"
}

main "$@"
exit
