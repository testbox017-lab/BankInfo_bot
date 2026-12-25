#!/usr/bin/env bash
# Бэкап базы: pg_dump в ~/backups/bankinfo, хранится BACKUP_KEEP_DAYS дней,
# копия уходит админу в Telegram (BACKUP_TELEGRAM=weekly|daily|off)
# и, если задан BACKUP_OFFSITE_HOST, на сервер для копий по SSH.
# Запускается cron'ом каждую ночь (cron ставит scripts/server-setup.sh), можно руками:
#   ~/BankInfo_bot/scripts/backup.sh
set -Eeuo pipefail

main() {
  cd "$(dirname "$(readlink -f "$0")")/.."

  local keep_days dir mode hc token admin stamp file tmp size offsite offsite_key offsite_note="" offsite_failed=""
  keep_days="$(env_get BACKUP_KEEP_DAYS)"; keep_days="${keep_days:-14}"
  dir="$(env_get BACKUP_DIR)"; dir="${dir:-$HOME/backups/bankinfo}"
  mode="$(env_get BACKUP_TELEGRAM)"; mode="${mode:-weekly}"
  hc="$(env_get HC_BACKUP_URL)"

  mkdir -p "$dir"
  chmod 700 "$dir"
  stamp="$(date +%Y-%m-%d_%H%M)"
  file="$dir/bankinfo-$stamp.dump"
  tmp="$file.part"

  # При сбое на любом шаге: убрать недописанный файл и сообщить healthchecks.io
  mkdir -p run
  trap 'rm -f "$tmp"; echo "!! Бэкап не удался"; echo "$(TZ=Europe/Kyiv date "+%d.%m.%Y %H:%M") НЕ УДАЛСЯ, см. /var/log/bankinfo-backup.log" > run/backup-status; [ -n "$hc" ] && curl -fsS -m 10 --retry 3 "$hc/fail" >/dev/null || true' ERR

  echo "==> $(date '+%F %T') pg_dump -> $file"
  docker compose exec -T db pg_dump -U bankinfo -Fc bankinfo > "$tmp"
  # Проверяем, что архив читается, прежде чем считать его бэкапом
  docker compose exec -T db pg_restore --list < "$tmp" > /dev/null
  mv "$tmp" "$file"
  chmod 600 "$file"
  size="$(stat -c %s "$file")"
  echo "==> Готово, $((size / 1024)) КБ"

  # Копия вне сервера: файл уходит в stdin команды ssh, имя файла передаётся как команда.
  # На сервере для копий ключ привязан к приёмнику (command="…" в authorized_keys), см. README.
  # Формат как у привычного pg_dump: SQL в gzip, имя bankinfo-ГГГГ-ММ-ДД_ЧЧММСС.sql.gz по UTC.
  # Так приёмник может сам проверить копию (gzip -t и строка «dump complete» в конце) без PostgreSQL.
  # SQL берём из только что проверенного дампа (pg_restore -f -), второй раз базу не дампим.
  offsite="$(env_get BACKUP_OFFSITE_HOST)"
  offsite_key="$(env_get BACKUP_OFFSITE_KEY)"
  if [ -n "$offsite" ]; then
    echo "==> Копия вне сервера: $offsite"
    if send_offsite "$offsite" "$offsite_key" "$file" "$dir"; then
      offsite_note=", копия вне сервера OK"
    else
      echo "!! Копия вне сервера не ушла"
      offsite_note=", копия вне сервера НЕ УДАЛАСЬ"
      offsite_failed=1
    fi
  fi
  echo "$(TZ=Europe/Kyiv date '+%d.%m.%Y %H:%M') OK, $((size / 1024)) КБ$offsite_note" > run/backup-status

  find "$dir" -name 'bankinfo-*.dump' -mtime +"$keep_days" -delete
  find "$dir" -name '*.part' -delete

  if want_telegram "$mode"; then
    token="$(env_get BOT_TOKEN)"
    admin="$(first_id "$(env_get ADMIN_IDS)")"
    [ -n "$admin" ] || admin="$(first_id "$(env_get ALLOWED_USERS)")"
    if [ -z "$token" ] || [ -z "$admin" ]; then
      echo "!! Нет BOT_TOKEN или ADMIN_IDS/ALLOWED_USERS, копию в Telegram не отправляю"
    elif [ "$size" -gt $((45 * 1024 * 1024)) ]; then
      echo "!! Бэкап больше 45 МБ, Telegram такой не примет, отправку пропускаю"
    else
      # Сам бэкап уже готов: сбой Telegram не делает его неудачным, только отмечаем это в статусе
      if curl -fsS -m 120 --retry 3 -o /dev/null \
        --form-string "chat_id=$admin" \
        --form-string "caption=🗄 Бэкап базы BankInfo_bot, $stamp. Восстановление: см. README, раздел «Бэкапы»." \
        --form-string "disable_notification=true" \
        -F "document=@$file" \
        "https://api.telegram.org/bot$token/sendDocument"; then
        echo "==> Копия отправлена админу $admin в Telegram"
      else
        echo "!! Копия в Telegram не ушла"
        echo "$(cat run/backup-status), копия в Telegram НЕ УШЛА" > run/backup-status
      fi
    fi
  fi

  if [ -n "$offsite_failed" ]; then
    # Локальная копия есть, но вне сервера её нет: пусть healthchecks.io об этом напишет
    [ -n "$hc" ] && curl -fsS -m 10 --retry 3 "$hc/fail" >/dev/null || true
    exit 1
  fi
  [ -n "$hc" ] && curl -fsS -m 10 --retry 3 "$hc" >/dev/null || true
}

# send_offsite HOST KEY DUMP DIR: SQL из дампа в gzip и по SSH на сервер для копий
send_offsite() {
  local host="$1" key="$2" dump="$3" dir="$4" name sql
  name="bankinfo-$(date -u +%Y-%m-%d_%H%M%S).sql.gz"
  sql="$dir/.offsite-$name"
  if ! docker compose exec -T db pg_restore -f - < "$dump" | gzip > "$sql" || ! gzip -t "$sql"; then
    rm -f "$sql"
    echo "!! Не удалось подготовить SQL для копии вне сервера"
    return 1
  fi
  local rc=0
  ssh ${key:+-i "$key"} -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 \
    "$host" "$name" < "$sql" || rc=$?
  rm -f "$sql"
  return "$rc"
}

# Значение из .env без source: там могут быть символы, которые bash поймёт по-своему
env_get() {
  grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\r\"'" || true
}

first_id() {
  echo "$1" | tr -d ' ' | cut -d, -f1
}

want_telegram() {
  case "$1" in
    daily) return 0 ;;
    weekly) [ "$(date +%u)" = "1" ] ;;  # по понедельникам
    *) return 1 ;;
  esac
}

main "$@"
