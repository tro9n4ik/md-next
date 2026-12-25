#!/bin/bash
# Настройка iperf3 без изменения Xray и сетевых правил.
set -euo pipefail
case "${1:-}" in panel|node) ;; *) echo 'Укажите роль: panel или node' >&2; exit 2 ;; esac
if (( EUID != 0 )); then echo 'Запустите от root.' >&2; exit 1; fi
if ! test -x /usr/bin/iperf3; then
    export DEBIAN_FRONTEND=noninteractive
    if command -v apt-get >/dev/null; then
        # Используем только собственную службу на localhost.
        echo 'iperf3 iperf3/start_daemon boolean false' | debconf-set-selections
        apt=(apt-get -o DPkg::Lock::Timeout=60 -o Acquire::Retries=1 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20)
        if [[ ${MD_NEXT_PACKAGES_READY:-0} != 1 ]]; then "${apt[@]}" update; fi
        "${apt[@]}" install -y --no-install-recommends iperf3 iproute2
    elif command -v dnf >/dev/null; then
        dnf install -y iperf3 iproute
    elif command -v yum >/dev/null; then
        yum install -y iperf3 iproute
    else
        echo 'Установите пакеты iperf3 и iproute2 вручную.' >&2
        exit 1
    fi
fi
/usr/bin/iperf3 --version
if [[ $1 == panel ]]; then exit 0; fi

unit=md-next-speed.service
path=/etc/systemd/system/$unit
temp=$(mktemp)
trap 'rm -f -- "$temp"' EXIT
cat > "$temp" <<'UNIT'
[Unit]
Description=MD-Next — замер скорости через локальный туннель Xray
After=network.target

[Service]
DynamicUser=yes
ExecStart=/usr/bin/iperf3 -s -B 127.0.0.1 -p 40003
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_INET AF_UNIX
IPAddressDeny=any
IPAddressAllow=localhost
MemoryMax=128M

[Install]
WantedBy=multi-user.target
UNIT
if [[ -e $path || -L $path ]]; then
    cmp -s "$temp" "$path" || { echo "Существующий файл $path отличается. Не меняю его." >&2; exit 1; }
else
    listeners=$(ss -H -ltn 'sport = :40003')
    if [[ -n $listeners ]]; then echo 'Порт 40003 занят.' >&2; exit 1; fi
    install -m 0644 "$temp" "$path"
    systemctl daemon-reload
fi
systemctl enable --now "$unit"
sleep 1
systemctl is-active --quiet "$unit"
ss -H -ltn 'sport = :40003' | grep -F '127.0.0.1:40003'
echo 'Готово. Для отключения выполните systemctl disable --now md-next-speed.service'
