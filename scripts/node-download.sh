#!/bin/bash
set -eu
umask 077
url=__URL__
dir=$(mktemp -d)
trap 'rm -f -- "$dir/part" "$dir/start"; rmdir -- "$dir"' EXIT
for ((i=1; i<=__COUNT__; i++)); do
    echo "Загрузка установщика — часть $i из __COUNT__"
    if ! status=$(curl -q -fsS --connect-timeout 8 --max-time 20 --retry 2 --retry-all-errors --retry-delay 1 -o "$dir/part" -w '%{http_code}' "$url&part=$i"); then
        case "$status" in
            401|403) echo "Приглашение недействительно. Создайте новое в панели." >&2 ;;
            429) echo "Слишком много запросов. Повторите через минуту." >&2 ;;
            *) echo "Не удалось получить часть $i (HTTP $status). Проверьте соединение с панелью." >&2 ;;
        esac
        exit 1
    fi
    cat "$dir/part" >> "$dir/start"
done
if ! printf '%s  %s\n' '__SHA256__' "$dir/start" | sha256sum -c - >/dev/null; then
    echo 'Контрольная сумма не совпала. Установка отменена. Скачайте установщик заново.' >&2
    exit 1
fi
echo 'Файл проверен. Запускаю установку.'
started=$(date +%s)
if ! bash "$dir/start"; then
    echo 'Не удалось запустить установку. Причина указана выше.' >&2
    exit 1
fi

unit=md-next-node-install.service
while true; do
    state=$(systemctl show "$unit" -p SubState --value) || { echo 'Не удалось проверить состояние службы установки.' >&2; exit 1; }
    case "$state" in
        running|start*|stop*) sleep 2 ;;
        exited)
            journalctl -u "$unit" --since "@$started" -n 60 --no-pager -o cat | grep '^Замер скорости:' | tail -n 1 || true
            echo 'Установка ноды завершена.'
            break ;;
        *)
            echo "Установка прервалась (состояние службы — $state)." >&2
            journalctl -u "$unit" --since "@$started" -n 60 --no-pager -o cat | grep -E 'Ошибка при выполнении шага|Failed with result|Main process exited' | tail -n 3 >&2 || true
            echo 'Подробности — journalctl -u md-next-node-install -n 60 --no-pager' >&2
            exit 1 ;;
    esac
done
