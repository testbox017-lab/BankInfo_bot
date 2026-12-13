#!/usr/bin/env bash
# Проверка, что бэкап действительно восстанавливается: последний ночной дамп разворачивается
# во временную базу bankinfo_restore_check в том же контейнере PostgreSQL, считаются строки,
# база удаляется. Рабочая база не затрагивается. Результат: run/restore-status (виден в /status)
# и короткое сообщение первому админу в Telegram.
# Запускается cron'ом 1-го числа каждого месяца (cron ставит scripts/server-setup.sh), можно руками:
#   ~/BankInfo_bot/scripts/restore-check.sh
set -euo pipefail

CHECK_DB=bankinfo_restore_check

main() {
  cd "$(dirname "$(readlink -f "$0")")/.."
  mkdir -p run

  local dir file users alerts history version when
  dir="$(env_get BACKUP_DIR)"; dir="${dir:-$HOME/backups/bankinfo}"
  when="$(TZ=Europe/Kyiv date '+%d.%m.%Y %H:%M')"
  trap 'fail "ошибка на шаге: $BASH_COMMAND"' ERR
  trap 'psql_db postgres -c "DROP DATABASE IF EXISTS $CHECK_DB" >/dev/null 2>&1 || true' EXIT

  # Последний ночной бэкап (копии перед миграциями, *-before-*, не берём)
  file="$(find "$dir" -maxdepth 1 -name 'bankinfo-*.dump' ! -name '*-before-*' -printf '%T@ %p\n' 2>/dev/null \
    | sort -rn | head -n 1 | cut -d' ' -f2-)"
  if [ -z "$file" ]; then
    fail "в $dir нет бэкапов"
  fi

  echo "==> $(date '+%F %T') Восстанавливаю $file во временную базу $CHECK_DB"
  psql_db postgres -c "DROP DATABASE IF EXISTS $CHECK_DB" >/dev/null
  psql_db postgres -c "CREATE DATABASE $CHECK_DB" >/dev/null
  docker compose exec -T db pg_restore -U bankinfo -d "$CHECK_DB" --no-owner --exit-on-error < "$file"

  users="$(psql_db "$CHECK_DB" -tAc 'SELECT count(*) FROM users')"
  alerts="$(psql_db "$CHECK_DB" -tAc 'SELECT count(*) FROM alerts')"
  history="$(psql_db "$CHECK_DB" -tAc 'SELECT count(*) FROM rate_history')"
  version="$(psql_db "$CHECK_DB" -tAc 'SELECT version_num FROM alembic_version')"
  if [ "${users:-0}" -lt 1 ]; then
    fail "$(basename "$file") восстановился, но пользователей в нём нет"
  fi

  local text="$when OK: $(basename "$file") восстанавливается (пользователей $users, уведомлений $alerts, истории $history, схема $version)"
  echo "==> $text"
  echo "$text" > run/restore-status
  tell "✅ Проверка бэкапа: $text"
}

psql_db() {
  local db="$1"; shift
  docker compose exec -T db psql -U bankinfo -d "$db" -v ON_ERROR_STOP=1 "$@"
}

fail() {
  trap - ERR
  local text
  text="$(TZ=Europe/Kyiv date '+%d.%m.%Y %H:%M') НЕ УДАЛАСЬ: $1"
  echo "!! $text"
  echo "$text, см. /var/log/bankinfo-restore-check.log" > run/restore-status
  tell "🛑 Проверка бэкапа $text. Журнал: /var/log/bankinfo-restore-check.log"
  exit 1
}

# Короткое сообщение первому админу (как копия бэкапа в backup.sh)
tell() {
  local token admin
  token="$(env_get BOT_TOKEN)"
  admin="$(env_get ADMIN_IDS | tr -d ' ' | cut -d, -f1)"
  [ -n "$admin" ] || admin="$(env_get ALLOWED_USERS | tr -d ' ' | cut -d, -f1)"
  if [ -z "$token" ] || [ -z "$admin" ]; then
    return 0
  fi
  curl -fsS -m 30 --retry 3 -o /dev/null \
    --form-string "chat_id=$admin" \
    --form-string "text=$1" \
    --form-string "disable_notification=true" \
    "https://api.telegram.org/bot$token/sendMessage" || echo "!! Не удалось написать админу в Telegram"
}

# Значение из .env без source: там могут быть символы, которые bash поймёт по-своему
env_get() {
  grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\r\"'" || true
}

main "$@"
