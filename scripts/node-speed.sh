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
# Старые ноды MD-Next разрешали только три локальных порта WARP.
# Изменяем только известное правило, сохраняя исходные ключи и права файла.
python3 -I - <<'PY_SPEED'
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

path = Path('/usr/local/etc/xray/config.json')
if path.is_symlink() or not path.is_file():
    raise SystemExit('Не найден обычный файл конфигурации Xray. Проверьте доступ к 127.0.0.1:40003 вручную.')
raw = path.read_bytes()
config = json.loads(raw)
out = config.get('outbounds', [])
old = {'action': 'allow', 'network': 'tcp', 'ip': ['127.0.0.1/32'], 'port': '40000-40002'}
new = dict(old, port='40000-40003')
if len(out) != 1 or out[0].get('protocol') != 'freedom':
    raise SystemExit('Нестандартная конфигурация Xray. Проверьте разрешение 127.0.0.1:40003 вручную.')
rules = out[0].get('settings', {}).get('finalRules')
if rules == [new]:
    raise SystemExit(0)
if rules != [old]:
    raise SystemExit('Неизвестные правила Xray. Проверьте разрешение 127.0.0.1:40003 вручную.')
rules[0] = new
directory = Path('/var/backups/md-next')
directory.mkdir(mode=0o700, parents=True, exist_ok=True)
with tempfile.NamedTemporaryFile(dir=directory, prefix='xray-before-speed-', suffix='.json', delete=False) as backup:
    backup.write(raw)
print('Копия конфигурации Xray:', backup.name, flush=True)
metadata = path.stat()

def save(data, validate):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.json', delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        os.chown(temp, metadata.st_uid, metadata.st_gid)
        shutil.copymode(path, temp)
        if validate:
            subprocess.run(['xray', 'run', '-test', '-format', 'json', '-config', str(temp)], check=True)
            if path.read_bytes() != raw:
                raise SystemExit('Конфигурация изменилась во время проверки. Повторите запуск.')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

save(json.dumps(config).encode(), True)
try:
    subprocess.run(['systemctl', 'restart', 'xray'], check=True, timeout=45)
    subprocess.run(['systemctl', 'is-active', '--quiet', 'xray'], check=True)
except (OSError, subprocess.SubprocessError):
    save(raw, False)
    subprocess.run(['systemctl', 'restart', 'xray'], check=True, timeout=45)
    raise SystemExit('Новая конфигурация не запустилась. Восстановил исходную конфигурацию Xray.')
PY_SPEED
echo 'Готово. Для отключения выполните systemctl disable --now md-next-speed.service'
