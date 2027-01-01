#!/bin/bash
# Дополнительный вход для уже установленной ноды MD-Next.
set -euo pipefail
umask 077
test "$(id -u)" = 0 || { echo 'Запустите от root'; exit 1; }
root=/etc/md-next-hy2
unit=md-next-hy2
ip=__NODE_IP__
binary=$(command -v xray)
install -d -m 700 "$root"
cd "$root"
exec 9>lock
flock -n 9
tmp=$(mktemp -d)
trap 'rm -f -- "$tmp/key" "$tmp/cert" "$tmp/config.json"; rmdir "$tmp"' EXIT
if [ ! -f config.json ]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
    -subj "/CN=$ip" -addext "subjectAltName=IP:$ip" -keyout "$tmp/key" -out "$tmp/cert"
  python3 - "$tmp" <<'PY'
import json,sys
from pathlib import Path
folder=Path(sys.argv[1])
config=json.loads(Path('/usr/local/etc/xray/config.json').read_text())
clients=[user['id'] for i in config['inbounds'] if i['protocol']=='vless' for user in i['settings']['clients']]
if len(clients)!=1:
    raise SystemExit('Ожидалась отдельная нода MD-Next с одним входом VLESS')
config={'inbounds':[{'port':443,'protocol':'hysteria','settings':{'version':2},
    'streamSettings':{'network':'hysteria','security':'tls',
    'hysteriaSettings':{'version':2,'auth':clients[0]},
    'tlsSettings':{'certificates':[{'certificate':(folder/'cert').read_text().splitlines(),
                                    'key':(folder/'key').read_text().splitlines()}]}}}],
    'outbounds':[{'protocol':'freedom','streamSettings':{'sockopt':{'domainStrategy':'UseIPv4'}},
                  'settings':{'finalRules':[{'action':'allow','network':'tcp','ip':['127.0.0.1/32'],'port':'40000-40003'}]}}]}
(folder/'config.json').write_text(json.dumps(config))
PY
  "$binary" run -test -config "$tmp/config.json"
  mv "$tmp/config.json" config.json
fi
cat > "/etc/systemd/system/$unit.service" <<UNIT
[Unit]
After=network-online.target
Wants=network-online.target
[Service]
DynamicUser=yes
LoadCredential=config.json:$root/config.json
ExecStart=$binary run -format json -config %d/config.json
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now "$unit"
sleep 2
systemctl is-active --quiet "$unit"
python3 - <<'PY'
import json,ssl,hashlib
cert=json.load(open('config.json'))['inbounds'][0]['streamSettings']['tlsSettings']['certificates'][0]['certificate']
print('Отпечаток SHA-256 для панели')
print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(chr(10).join(cert))).hexdigest())
PY
