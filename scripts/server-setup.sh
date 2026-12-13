#!/usr/bin/env bash
# Разовая донастройка сервера. Безопасно запускать повторно: каждый шаг сначала
# проверяет, сделан ли он. Вызывается из deploy.sh, можно и руками.
#   - swap 1 ГБ, если swap нет (на 1 ГБ RAM спасает от OOM при сборке образа);
#   - права 600 на .env (там токен бота и пароль базы);
#   - ночной бэкап базы в cron (03:30 по времени сервера);
#   - проверка восстановления бэкапа в cron (1-го числа, 04:00 по времени сервера).
set -euo pipefail

main() {
  cd "$(dirname "$(readlink -f "$0")")/.."
  local root
  root="$(pwd)"

  if [ "$(id -u)" != "0" ]; then
    echo "server-setup: не root, пропускаю"
    return 0
  fi

  if [ -z "$(swapon --show --noheadings 2>/dev/null)" ] && [ ! -e /swapfile ]; then
    local free_kb
    free_kb="$(df --output=avail -k / | tail -n 1 | tr -d ' ')"
    if [ "$free_kb" -gt $((3 * 1024 * 1024)) ]; then
      echo "==> Создаю swap 1 ГБ (/swapfile)"
      fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024 status=none
      chmod 600 /swapfile
      mkswap /swapfile >/dev/null
      swapon /swapfile
      grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
      sysctl -q vm.swappiness=10
      echo 'vm.swappiness=10' > /etc/sysctl.d/99-bankinfo-swap.conf
    else
      echo "!! Меньше 3 ГБ свободного места, swap не создаю"
    fi
  fi

  [ -f .env ] && chmod 600 .env

  local cron=/etc/cron.d/bankinfo-backup
  local line="30 3 * * * root $root/scripts/backup.sh >> /var/log/bankinfo-backup.log 2>&1"
  if [ -d /etc/cron.d ] && ! grep -qF "$line" "$cron" 2>/dev/null; then
    echo "==> Ставлю ночной бэкап базы в cron ($cron)"
    printf '%s\n%s\n' "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" "$line" > "$cron"
    chmod 644 "$cron"
  fi
  # Раз в месяц проверка, что последний бэкап восстанавливается (1-го числа, после ночного бэкапа)
  local check=/etc/cron.d/bankinfo-restore-check
  local check_line="0 4 1 * * root $root/scripts/restore-check.sh >> /var/log/bankinfo-restore-check.log 2>&1"
  if [ -d /etc/cron.d ] && ! grep -qF "$check_line" "$check" 2>/dev/null; then
    echo "==> Ставлю ежемесячную проверку восстановления бэкапа в cron ($check)"
    printf '%s\n%s\n' "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" "$check_line" > "$check"
    chmod 644 "$check"
  fi
  chmod +x scripts/backup.sh scripts/restore-check.sh
}

main "$@"
exit
