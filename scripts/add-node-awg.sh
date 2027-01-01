#!/bin/bash
set -euo pipefail
umask 077
export DEBIAN_FRONTEND=noninteractive
test "$(id -u)" = 0 || { echo 'Запустите от root'; exit 1; }
__TOOLS__
if ! command -v awg-quick >/dev/null || ! command -v awg >/dev/null; then
  install_awg_tools
fi
if ! command -v amneziawg-go >/dev/null && ! modprobe amneziawg; then
  (
    export GOMAXPROCS=1 GOFLAGS=-p=1
__GO__
  )
fi
name=mdlink__ID__
dir=/etc/md-next-links/$name
install -d -m 700 "$dir"
cd "$dir"
exec 9>lock
flock -n 9
if [[ ! -s key ]]; then
  test ! -e "$name.conf" || exit 1
  awg genkey >key.new
  mv key.new key
fi
pub=$(awg pubkey <key)
echo "Открытый ключ ($name): $pub"
peer='__KEY__'
[[ -n $peer ]] || exit 0
[[ $peer != "$pub" && $peer =~ ^[A-Za-z0-9+/]{43}=$ ]] || exit 1
unit=md-next-$name.service
file=/etc/systemd/system/$unit
trap 'rm -f -- candidate service.new' EXIT
cat >candidate <<EOF
[Interface]
Address = __LOCAL__/32
PrivateKey = $(cat key)
MTU = 1360
__LISTEN__
Jc = 4
Jmin = 15
Jmax = 80
S1 = 45
S2 = 55
H1 = 14234812
H2 = 25134782
H3 = 31575631
H4 = 45377321
[Peer]
PublicKey = $peer
AllowedIPs = __REMOTE__/32
__ENDPOINT__
EOF
cat >service.new <<EOF
[Unit]
Description=MD-Next $name
After=network-online.target
Wants=network-online.target
Before=md-next-backend.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$(command -v awg-quick) up $dir/$name.conf
ExecStop=$(command -v awg-quick) down $dir/$name.conf
[Install]
WantedBy=multi-user.target
EOF
if [[ -e $file ]] && ! cmp -s service.new "$file"; then echo 'Служба уже занята'; exit 1; fi
if [[ -e $name.conf ]] && ! cmp -s candidate "$name.conf"; then echo 'Существующие параметры отличаются. Настройки сохранены.'; exit 1; fi
if ! systemctl is-active --quiet "$unit"; then
  if ip link show "$name" >/dev/null 2>&1 || [[ -n $(ip route show exact __REMOTE__/32) ]] || ip -o -4 addr show | grep -Fq ' __LOCAL__/'; then
    echo 'Имя интерфейса или адрес занят'; exit 1
  fi
  mv candidate "$name.conf"
  install -m 644 service.new "$file"
  systemctl daemon-reload
  systemctl start "$unit"
fi
systemctl enable "$unit"
awg show "$name" peers | grep -Fxq "$peer"
ip route get __REMOTE__ | grep -Fwq "$name"
echo "Канал $name настроен. Открытый ключ: $pub"
