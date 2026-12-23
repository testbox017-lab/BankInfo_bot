#!/usr/bin/env bash
# Push в приложении: из секрета GOOGLE_SERVICES_JSON (переменная GS) достаёт настройки Firebase для пакета
# ua.bankinfo.app -> FCM_ARGS для gradle. Нет секрета (или PR из форка): приложение собирается без push.
set -euo pipefail
package=ua.bankinfo.app
if [ -z "${GS:-}" ]; then
  echo "::warning::Нет секрета GOOGLE_SERVICES_JSON, приложение собирается без push."
  exit 0
fi
pick() { jq -er --arg p "$package" "$1" <<< "$GS"; }
client='.client[] | select(.client_info.android_client_info.package_name == $p)'
if ! app=$(pick "first($client) | .client_info.mobilesdk_app_id"); then
  echo "::error::Секрет GOOGLE_SERVICES_JSON: это не google-services.json или в нём нет приложения $package"
  exit 1
fi
key=$(pick "first($client) | .api_key[0].current_key")
project=$(pick .project_info.project_id)
sender=$(pick .project_info.project_number)
echo "::add-mask::$key"
echo "Push включён, приложение $package найдено"
echo "FCM_ARGS=-PfcmAppId=$app -PfcmApiKey=$key -PfcmProjectId=$project -PfcmSenderId=$sender" >> "$GITHUB_ENV"
