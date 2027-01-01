#!/bin/bash
# Полностью получаю установщик до запуска; SSH не является владельцем задания.
set -eu
umask 077
if [ "$(id -u)" -ne 0 ]; then echo 'Запустите команду от root.' >&2; exit 1; fi
for tool in systemd-run systemctl flock base64 sha256sum; do
    command -v "$tool" >/dev/null || { echo "Для автономной установки требуется $tool." >&2; exit 1; }
done
if [ ! -d /run/systemd/system ]; then echo 'Требуется запущенный systemd.' >&2; exit 1; fi
root=/run/md-next-node-installer
if [ -L "$root" ]; then echo 'Небезопасный каталог установщика.' >&2; exit 1; fi
mkdir -p "$root"
if [ "$(stat -c %u "$root")" != 0 ]; then echo 'Каталог установщика принадлежит другому пользователю.' >&2; exit 1; fi
chmod 700 "$root"
exec 9>"$root/lock"
flock -n 9 || { echo 'Другая команда установки уже запускается.' >&2; exit 1; }
unit=md-next-node-install.service
state=$(systemctl show "$unit" --property=SubState --value 2>/dev/null || true)
case "$state" in running|start*|stop*) echo 'Установка уже выполняется. Журнал: journalctl -u md-next-node-install -f' >&2; exit 1;; esac
job=$(mktemp -d "$root/job.XXXXXXXX")
trap 'rm -f -- "$job/install.sh" "$job/install" "$job/archive"; rmdir -- "$job" 2>/dev/null || true' EXIT
base64 -d >"$job/install.sh" <<'MDNEXT_PAYLOAD'
__INSTALLER_BASE64__
MDNEXT_PAYLOAD
printf '%s  %s\n' '__INSTALLER_SHA256__' "$job/install.sh" | sha256sum -c - >/dev/null || {
    echo 'Файл установщика повреждён. Повторите загрузку.' >&2
    exit 1
}
if [[ -n ${MD_XRAY_STAGE:-} ]]; then
    [[ "$MD_XRAY_STAGE" =~ ^/var/tmp/mdnext-xray\.[a-zA-Z0-9]{8}$ && ! -L "$MD_XRAY_STAGE" ]] || exit 1
    [[ "$(stat -c %u "$MD_XRAY_STAGE")" = 0 ]] || exit 1
    mv "$MD_XRAY_STAGE/install" "$job/install"
    mv "$MD_XRAY_STAGE/archive" "$job/archive"
    rmdir "$MD_XRAY_STAGE"
fi
# Токен находится только в закрытом файле, а не в аргументах процессов/unit.
systemctl stop "$unit" 2>/dev/null || true
systemctl reset-failed "$unit" 2>/dev/null || true
trap '' HUP INT
systemd-run --unit=md-next-node-install --description='Установка ноды MD-Next' \
    --property=Type=exec --property=RemainAfterExit=yes --property=RuntimeMaxSec=1800 \
    --property=TimeoutStopSec=15 --property=KillMode=control-group --property=UMask=0077 \
    --property="ExecStopPost=/bin/rm -f $job/install.sh $job/install $job/archive" \
    --setenv="MD_XRAY_DIR=$job" \
    --setenv="MD_NEXT_NODE_LOG_FILE=$root/details.log" \
    --setenv="MD_NEXT_NODE_WARP=${MD_NEXT_NODE_WARP:-1}" \
    /bin/bash -c '/bin/bash "$1"; code=$?; /bin/rm -f -- "$1" "$MD_XRAY_DIR/archive" "$MD_XRAY_DIR/install"; exit "$code"' md-next-node-install "$job/install.sh" </dev/null
trap - EXIT HUP INT
exec 9>&-
echo 'Установка запущена отдельной службой. Можно закрыть SSH.'
echo 'Ход установки: journalctl -u md-next-node-install -f'
echo 'Результат: systemctl status md-next-node-install --no-pager'
echo "Подробный журнал: $root/details.log"
echo 'Обрыв SSH не останавливает задание; перезагрузка сервера остановит его.'

# Читаем только текущий запуск. Закрытие консоли не управляет службой.
invocation=$(systemctl show "$unit" -p InvocationID --value) || exit 1
[[ "$invocation" =~ ^[0-9a-f]{32}$ ]] || exit 0
cursor="$job/cursor"
trap 'rm -f -- "$cursor"' EXIT
trap 'exit 130' INT
echo 'Журнал установки · Ctrl+C завершает только просмотр.'
while :; do
    state=$(systemctl show "$unit" -p SubState --value)
    journalctl --no-pager -q -o cat --cursor-file="$cursor" "_SYSTEMD_INVOCATION_ID=$invocation" || {
        echo 'Не удалось прочитать журнал. Проверьте состояние службы.' >&2
        exit 1
    }
    case "$state" in
        exited) echo 'Установка завершена.'; exit 0 ;;
        running|start*|stop*) sleep 1 ;;
        *) echo "Установка прервана ($state). Проверьте журнал." >&2; exit 1 ;;
    esac
    [ "$(systemctl show "$unit" -p InvocationID --value)" = "$invocation" ] || {
        echo 'Запуск сменился. Проверьте состояние службы.' >&2
        exit 1
    }
done
