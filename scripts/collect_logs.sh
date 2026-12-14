#!/usr/bin/env bash
set -Eeuo pipefail

case "${1:-}" in
  '') follow=false ;;
  --follow) follow=true ;;
  *) printf 'Использование: %s [--follow]\n' "$0" >&2; exit 2 ;;
esac

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_dir"
umask 077
mkdir -p logs
chmod 700 logs
log_file="$project_dir/logs/application.log"

if [ "$follow" = true ]; then
  printf 'Запись логов в %s. Для остановки нажмите Ctrl+C.\n' "$log_file"
  docker compose logs --no-color --timestamps --follow db api bot web > "$log_file"
else
  docker compose logs --no-color --timestamps db api bot web > "$log_file"
  printf 'Логи сохранены в %s\n' "$log_file"
fi
