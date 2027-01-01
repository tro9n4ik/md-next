#!/bin/bash
# Скрипт для присоединения нового узла к кластеру MD-Next

set -e

export DEBIAN_FRONTEND=noninteractive
LOG_FILE="${MD_NEXT_NODE_LOG_FILE:-/tmp/md-next-node-install.log}"
echo "=== MD-Next Node Install Log Started: $(date) ===" > "$LOG_FILE"

# Цвета для вывода
GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m' # No Color

PANEL_URL_INJECTED="__PANEL_URL__"
TOKEN_INJECTED="__TOKEN__"
TRANSPORT_INJECTED="__TRANSPORT__"

# Old standalone invocations remain on the standard transport.
if [ "$TRANSPORT_INJECTED" = "__TRANSPORT__" ]; then
    TRANSPORT_INJECTED="xray"
fi
if [ "$TRANSPORT_INJECTED" != "xray" ] && [ "$TRANSPORT_INJECTED" != "mdnt" ] && [ "$TRANSPORT_INJECTED" != "hysteria2" ]; then
    echo 'Неизвестный управляющий канал. Установка не начата.' >&2
    exit 1
fi

if [ "$PANEL_URL_INJECTED" != "__PANEL_URL__" ] && [ -n "$PANEL_URL_INJECTED" ]; then
    PANEL_URL="$PANEL_URL_INJECTED"
else
    PANEL_URL="$1"
fi

if [ "$TOKEN_INJECTED" != "__TOKEN__" ] && [ -n "$TOKEN_INJECTED" ]; then
    TOKEN="$TOKEN_INJECTED"
else
    TOKEN="$2"
fi

if [ -z "$PANEL_URL" ] || [ -z "$TOKEN" ]; then
    echo -e "${RED}Ошибка: Не указаны URL панели или Token${NC}"
    exit 1
fi

NODE_PORT=443
NODE_PROTOCOL=vless
export NODE_PROTOCOL
TLS_DIR=""
CONTROL_PROTOCOL=null
if [ "$TRANSPORT_INJECTED" = "mdnt" ]; then CONTROL_PROTOCOL=1; fi
KEDRLINK_BUILD_DIR=""
trap 'if [ -n "$TLS_DIR" ]; then rm -f -- "$TLS_DIR/key" "$TLS_DIR/cert"; rmdir "$TLS_DIR" || true; fi; if [ -n "$KEDRLINK_BUILD_DIR" ]; then rm -rf -- "$KEDRLINK_BUILD_DIR"; fi' EXIT

echo "================================================="
echo "        Подключение ноды MD-Next                 "
echo "================================================="
echo ""

run_step() {
  local step_name="$1"
  shift
  printf "  ▸ %s...\n" "$step_name"
  if "$@" >> "$LOG_FILE" 2>&1; then
    printf "  [${GREEN}OK${NC}] %s\n" "$step_name"
  else
    printf "[${RED}FAIL${NC}]\n"
    echo ""
    echo -e "${RED}Ошибка при выполнении шага: $step_name${NC}"
    echo "Подробности см. в лог-файле: $LOG_FILE"
    echo "-------------------------------------------------"
    echo "-------------------------------------------------"
    exit 1
  fi
}

install_xray_node() {
  (
    work=$(mktemp -d) || exit 1
    trap 'rm -f -- "$work/install" "$work/archive"; rmdir "$work"' EXIT
    case "$(uname -m)" in
      x86_64) arch=64; digest=0bbcb82064445b3bac014f36769a5edb0450572648663980b37348c4ecd2b6dd ;;
      aarch64) arch=arm64-v8a; digest=4ec39fc76592cc756f213157852600e2b973721367f84cae63015ddffa8b3b03 ;;
      *) arch='' ;;
    esac
    get_file() {
      local dest="$1" url="$2" hash="$3" attempt
      if [[ -n ${MD_XRAY_DIR:-} && -f "$MD_XRAY_DIR/$dest" ]]; then
        cp "$MD_XRAY_DIR/$dest" "$work/$dest" || return 1
      else
        for attempt in 1 2 3; do
          echo "Загрузка Xray · попытка $attempt" >&3
          if curl -q -fsSL --proto '=https' --connect-timeout 8 --max-time 90 --speed-time 12 --speed-limit 1024 "$url" -o "$work/$dest"; then break; fi
          echo "Ошибка загрузки Xray" >&3
          [[ $attempt != 3 ]] || return 1
          sleep 2
        done
      fi
      printf '%s  %s\n' "$hash" "$work/$dest" | sha256sum -c - || { echo "Ошибка контрольной суммы Xray" >&3; return 1; }
    }
    get_file install https://raw.githubusercontent.com/XTLS/Xray-install/e741a4f56d368afbb9e5be3361b40c4552d3710d/install-release.sh 7f70c95f6b418da8b4f4883343d602964915e28748993870fd554383afdbe555 || exit 1
    if [[ -n "$arch" ]]; then
      get_file archive "https://github.com/XTLS/Xray-core/releases/download/v26.12.31/Xray-linux-$arch.zip" "$digest" || exit 1
      echo "Архив Xray проверен" >&3
      bash "$work/install" install --local "$work/archive"
    else
      timeout 300 bash "$work/install" install
    fi
  )
}

prepare_node_dependencies() {
  # Explicit failures: run_step invokes this function in an if condition.
  if [ "$(id -u)" -ne 0 ]; then echo 'Запустите установку от root.'; return 1; fi
  if command -v apt-get >/dev/null 2>&1; then
    apt-get -o DPkg::Lock::Timeout=120 -o Acquire::Retries=3 \
      -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30 update || return 1
    apt-get -o DPkg::Lock::Timeout=120 -o Acquire::Retries=3 \
      install -y --no-install-recommends ca-certificates curl unzip python3 openssl || return 1
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y ca-certificates curl unzip python3 openssl || return 1
  elif command -v yum >/dev/null 2>&1; then
    yum install -y ca-certificates curl unzip python3 openssl || return 1
  else
    echo 'Неизвестный пакетный менеджер. Установите ca-certificates, curl и unzip вручную.'
    return 1
  fi
  command -v unzip >/dev/null 2>&1 || return 1
}

prepare_reality_node() {
  # Each installation uses its own panel domain, never a shared third-party target.
  NODE_SERVER_NAME=$(python3 - "$PANEL_URL" <<'PY'
import re, socket, ssl, sys
from urllib.parse import urlsplit
url = urlsplit(sys.argv[1])
if url.scheme != 'https' or url.username or url.password or url.port not in (None, 443):
    raise SystemExit('Для ноды нужен HTTPS-адрес панели на порту 443.')
domain = (url.hostname or '').encode('idna').decode('ascii').lower()
if len(domain) > 253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?', domain):
    raise SystemExit('У панели должен быть собственный домен с действительным TLS-сертификатом.')
context = ssl.create_default_context()
context.minimum_version = ssl.TLSVersion.TLSv1_3
context.set_alpn_protocols(['h2'])
try:
    with socket.create_connection((domain, 443), timeout=15) as connection:
        with context.wrap_socket(connection, server_hostname=domain) as tls:
            if tls.selected_alpn_protocol() != 'h2':
                raise ValueError('HTTPS панели должен поддерживать HTTP/2.')
except (OSError, ValueError) as error:
    raise SystemExit('Не удалось проверить TLS домена панели: ' + str(error))
print(domain)
PY
  ) || return 1
  export NODE_SERVER_NAME
  # Private key stays on this node and is never sent to the panel.
  key_output=$(xray x25519) || return 1
  NODE_PRIVATE_KEY=$(printf '%s' "$key_output" | python3 -c 'import sys,re; s=sys.stdin.read(); m=re.search(r"Private\s*Key:\s*([A-Za-z0-9_-]{43})",s,re.I); print(m.group(1) if m else "")') || return 1
  NODE_PUBLIC_KEY=$(printf '%s' "$key_output" | python3 -c 'import sys,re; s=sys.stdin.read(); m=re.search(r"(?:Public\s*Key|Password(?:\s*\(PublicKey\))?):\s*([A-Za-z0-9_-]{43})",s,re.I); print(m.group(1) if m else "")') || return 1
  unset key_output
  if [ -z "$NODE_PRIVATE_KEY" ] || [ -z "$NODE_PUBLIC_KEY" ]; then
    echo 'Не удалось создать ключи Reality.'
    return 1
  fi
  NODE_IDENTITY=$(python3 -c 'import uuid; print(uuid.uuid4())') || return 1
  NODE_SHORT_ID=$(python3 -c 'import secrets; print(secrets.token_hex(8))') || return 1
  export NODE_PRIVATE_KEY NODE_PUBLIC_KEY NODE_IDENTITY NODE_SHORT_ID
}

prepare_hysteria_node() {
  [[ "$PANEL_URL" == https://* ]] || { echo "Для регистрации Hysteria 2 требуется HTTPS панели."; return 1; }
  NODE_PROTOCOL=hysteria
  NODE_SERVER_NAME=""
  NODE_SHORT_ID=""
  NODE_IDENTITY=$(python3 -c 'import uuid; print(uuid.uuid4())') || return 1
  PUBLIC_IP=$(curl -4fsS --connect-timeout 10 --max-time 20 https://api.ipify.org) || return 1
  python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$PUBLIC_IP" || return 1
  TLS_DIR=$(mktemp -d) || return 1
  export TLS_DIR
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
    -subj "/CN=$PUBLIC_IP" -addext "subjectAltName=IP:$PUBLIC_IP" \
    -keyout "$TLS_DIR/key" -out "$TLS_DIR/cert" || return 1
  NODE_PUBLIC_KEY=$(python3 -c 'import hashlib,ssl,sys;print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(open(sys.argv[1]).read())).hexdigest())' "$TLS_DIR/cert") || return 1
}

register_node() {
  local node_server_name_json registration_result registration_status
  node_server_name_json=$(python3 -c 'import json,os; print(json.dumps(os.getenv("NODE_SERVER_NAME") or None))') || return 1
  if [ "$NODE_PROTOCOL" = vless ]; then
    PUBLIC_IP=$(curl -fsS --connect-timeout 10 --max-time 20 https://api.ipify.org) || return 1
  fi
  SECURE_PANEL_URL=$(echo "$PANEL_URL" | sed 's|^http://|https://|')

  registration_result=$(curl -sS --connect-timeout 15 --max-time 120 -w '\n%{http_code}' -X POST "$SECURE_PANEL_URL/api/v1/nodes/register" \
       -H "Content-Type: application/json" \
       -d "{
             \"token\": \"$TOKEN\",
             \"host\": \"$PUBLIC_IP\",
             \"port\": $NODE_PORT,
             \"protocol\": \"$NODE_PROTOCOL\",
             \"transport\": \"$TRANSPORT_INJECTED\",
             \"control_protocol\": $CONTROL_PROTOCOL,
             \"public_key\": \"$NODE_PUBLIC_KEY\",
             \"short_id\": \"$NODE_SHORT_ID\",
             \"reality_server_name\": $node_server_name_json,
             \"identity\": \"$NODE_IDENTITY\"
           }") || {
      echo "ОШИБКА: Не удалось зарегистрировать ноду на панели $SECURE_PANEL_URL."
      echo "Не удалось выполнить HTTPS-запрос. Проверьте сеть, доступность панели и сообщение curl выше."
      return 1
  }
  registration_status=${registration_result##*$'\n'}
  RESPONSE=${registration_result%$'\n'*}
  case "$registration_status" in
    2[0-9][0-9]) ;;
    502|503|504)
      echo "ОШИБКА: Панель вернула HTTP $registration_status при регистрации ноды."
      echo "Проверьте журнал панели и Xray: возможен сбой применения конфигурации или недоступность сервиса."
      return 1 ;;
    *)
      echo "ОШИБКА: Панель отклонила регистрацию (HTTP $registration_status)."
      echo "Проверьте срок действия и использование приглашения, совместимость версий и журнал панели."
      return 1 ;;
  esac

  NODE_SECRET=""
  if [ -n "${NODE_SERVER_NAME:-}" ]; then
    if ! printf '%s' "$RESPONSE" | python3 -c 'import json,os,sys; assert json.load(sys.stdin).get("reality_server_name") == os.environ["NODE_SERVER_NAME"]'; then
      echo 'Панель не подтвердила домен защищённого канала. Обновите панель перед подключением ноды.'
      return 1
    fi
  fi
  if command -v python3 > /dev/null 2>&1; then
      NODE_SECRET=$(echo "$RESPONSE" | python3 -c "import sys, json; print(json.load(sys.stdin).get('secret', ''))" 2>/dev/null || true)
  fi
  if [ -z "$NODE_SECRET" ]; then
      NODE_SECRET=$(echo "$RESPONSE" | grep -o '"secret":"[^"]*' | cut -d'"' -f4)
  fi

  if [ -z "$NODE_SECRET" ]; then
      echo "ОШИБКА: Сервер не вернул секрет ноды."
      return 1
  fi

  unset TOKEN
  export NODE_SECRET
  if [ "$TRANSPORT_INJECTED" = "mdnt" ]; then
      export RESPONSE
      NODE_CONTROL_TOKEN=$(python3 -c 'import os,json; d=json.loads(os.environ["RESPONSE"]); assert d["transport"]=="mdnt" and d["control"]["protocol"]==1; print(d["control"]["token"])') || return 1
      NODE_ID=$(python3 -c 'import os,json; print(int(json.loads(os.environ["RESPONSE"])["node_id"]))') || return 1
      unset RESPONSE
      export NODE_CONTROL_TOKEN NODE_ID SECURE_PANEL_URL
  fi
  export PUBLIC_IP
}

configure_xray_node() {
  local temporary service_user service_group
  temporary=$(mktemp --suffix=.json /usr/local/etc/xray/md-next-config.XXXXXX) || return 1
  export NODE_PORT NODE_SECRET NODE_SERVER_NAME
  if ! python3 - "$temporary" <<'PY'
import json, os, sys
if os.getenv("NODE_PROTOCOL") == "hysteria":
    from pathlib import Path
    tls = Path(os.environ["TLS_DIR"])
    inbound = {
        "port": int(os.environ["NODE_PORT"]), "protocol": "hysteria", "settings": {"version": 2},
        "streamSettings": {
            "network": "hysteria", "security": "tls",
            "hysteriaSettings": {"version": 2, "auth": os.environ["NODE_SECRET"]},
            "tlsSettings": {"certificates": [{
                "certificate": (tls / "cert").read_text().splitlines(),
                "key": (tls / "key").read_text().splitlines(),
            }]},
        },
    }
else:
    inbound = {
        "port": int(os.environ["NODE_PORT"]), "protocol": "vless",
        "settings": {"clients": [{"id": os.environ["NODE_SECRET"], "flow": "xtls-rprx-vision"}], "decryption": "none"},
        "streamSettings": {"network": "tcp", "security": "reality",
                           "realitySettings": {"target": os.environ["NODE_SERVER_NAME"] + ":443", "serverNames": [os.environ["NODE_SERVER_NAME"]],
                                               "privateKey": os.environ["NODE_PRIVATE_KEY"], "shortIds": [os.environ["NODE_SHORT_ID"]]}},
    }
config = {
    "inbounds": [inbound],
    "outbounds": [{"protocol": "freedom", "streamSettings": {"sockopt": {"domainStrategy": "UseIPv4"}}, "settings": {
        "finalRules": [{"action": "allow", "network": "tcp", "ip": ["127.0.0.1/32"], "port": "40000-40003"}]
    }}],
}
with open(sys.argv[1], "w", encoding="utf-8") as target:
    json.dump(config, target)
PY
  then
    rm -f -- "$temporary"
    return 1
  fi
  if ! xray run -test -format json -config "$temporary"; then rm -f -- "$temporary"; return 1; fi
  service_user=$(systemctl show xray -p User --value)
  service_group=$(id -gn "${service_user:-root}") || return 1
  chown root:"$service_group" "$temporary" || return 1
  chmod 640 "$temporary" || return 1
  if [ -f /usr/local/etc/xray/config.json ]; then
    install -d -m 700 /var/backups/md-next
    cp -a /usr/local/etc/xray/config.json "/var/backups/md-next/xray-node-$(date -u +%Y%m%dT%H%M%SZ).json" || return 1
  fi
  mv -f -- "$temporary" /usr/local/etc/xray/config.json || return 1
  unset NODE_PRIVATE_KEY
}

verify_and_start_xray() {
  xray run -test -format json -config /usr/local/etc/xray/config.json
  systemctl restart xray || return 1
  systemctl enable xray
}

configure_warp_node() {
  # Отдельный bash сохраняет set -e даже при вызове шага из условного блока.
  bash -s <<'WARP'
set -eu
port=40000
if command -v warp-cli >/dev/null 2>&1; then
  # Существующий туннель и регистрацию не перенастраиваем автоматически.
  warp-cli --accept-tos settings | grep -qi 'Mode: WarpProxy' || exit 1
  curl -fsS --max-time 15 --socks5-hostname "127.0.0.1:$port" https://www.cloudflare.com/cdn-cgi/trace | grep -qx 'warp=on\|warp=plus'
  exit
fi
. /etc/os-release
case "${ID:-}:${VERSION_CODENAME:-}" in
  ubuntu:noble|ubuntu:jammy|ubuntu:resolute|debian:bookworm|debian:trixie) ;;
  *) printf 'Автоматическая установка WARP не поддерживается для этой ОС.\n'; exit 1 ;;
esac
b="/var/backups/md-next/warp-node-$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 700 "$b"
for f in /etc/apt/sources.list.d/cloudflare-client.list /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg; do
  if [ -e "$f" ]; then cp -a "$f" "$b/$(basename "$f")"; fi
done
cat > "$b/rollback.sh" <<'ROLLBACK'
#!/bin/bash
set -eu
b="$(dirname "$(readlink -f "$0")")"
rc=0
if dpkg-query -W -f='${db:Status-Status}' cloudflare-warp 2>/dev/null | grep -Eq '^(installed|unpacked|half-installed|half-configured|triggers-awaited|triggers-pending)$'; then
  systemctl stop warp-svc || true
  systemctl disable warp-svc || true
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 remove -y cloudflare-warp || rc=$?
fi
for f in /etc/apt/sources.list.d/cloudflare-client.list /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg; do
  n="$(basename "$f")"
  if [ -f "$b/$n" ]; then cp -a "$b/$n" "$f"; else rm -f -- "$f"; fi
done
exit "$rc"
ROLLBACK
chmod 700 "$b/rollback.sh"
trap 'code=$?; if [ "$code" -ne 0 ]; then bash "$b/rollback.sh"; fi' EXIT
# Для блокировки списков apt update нужен отдельный ограниченный повтор.
warp_apt() {
  local output rc attempt=0
  echo "  ▸ WARP · apt-get $*" >&3
  while :; do
    if output=$(LC_ALL=C DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 \
        -o Acquire::Retries=2 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30 "$@" 2>&1); then
      printf '%s\n' "$output"
      return 0
    else
      rc=$?
    fi
    printf '%s\n' "$output" >&2
    if [[ "$1" != update || "$output" != *"Could not get lock /var/lib/apt/lists/lock"* || $attempt -ge 24 ]]; then
      return "$rc"
    fi
    attempt=$((attempt + 1))
    echo "Ожидаем освобождения списков пакетов ($attempt/24)..." >&3
    sleep 5
  done
}
# A stale Cloudflare entry can block APT before its signing key is refreshed.
# Its original contents were saved above and the rollback restores them.
rm -f -- /etc/apt/sources.list.d/cloudflare-client.list
warp_apt update
warp_apt install -y curl gpg
curl -fsSL --connect-timeout 10 --max-time 30 https://pkg.cloudflareclient.com/pubkey.gpg -o "$b/pubkey.gpg"
gpg --batch --yes --dearmor --output /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg "$b/pubkey.gpg"
chmod 644 /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
printf 'deb [signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ %s main\n' "$VERSION_CODENAME" > /etc/apt/sources.list.d/cloudflare-client.list
warp_apt update
warp_apt install -y cloudflare-warp
echo "  ▸ Запуск WARP и проверка подключения..." >&3
systemctl enable --now warp-svc
# Новые версии клиента требуют регистрацию до смены режима.
# Подключаемся только после настройки локального прокси.
if ! warp-cli --accept-tos registration show >/dev/null 2>&1; then
  timeout 40 warp-cli --accept-tos registration new
fi
warp-cli --accept-tos mode proxy
warp-cli --accept-tos proxy port "$port"
warp-cli --accept-tos connect
for attempt in 1 2 3 4 5; do
  if curl -fsS --max-time 8 --socks5-hostname "127.0.0.1:$port" https://www.cloudflare.com/cdn-cgi/trace | grep -qx 'warp=on\|warp=plus'; then
    printf 'WARP ноды проверен. Резервная копия и откат: %s\n' "$b"
    exit 0
  fi
  sleep 1
done
exit 1
WARP
}

prepare_kedrlink() {
  [ "$TRANSPORT_INJECTED" = "mdnt" ] || return 0
  local architecture checksum
  case "$(uname -m)" in
    x86_64) architecture=amd64; checksum=65efbc80fdc1fa2cd2631cad5b481777a68e8725f34e89f50fc6ac714e379b40 ;;
    aarch64|arm64) architecture=arm64; checksum=a06e99309dbcbdca1a8ccd2282c3ee146e55930886e26b4f1193269587165f49 ;;
    *) echo 'KedrLink поддерживает Linux amd64 и arm64.'; return 1 ;;
  esac
  command -v systemctl >/dev/null || { echo 'Для KedrLink требуется systemd.'; return 1; }
  KEDRLINK_BUILD_DIR=$(mktemp -d /tmp/md-next-kedrlink.XXXXXXXX) || return 1
  chmod 700 "$KEDRLINK_BUILD_DIR" || return 1
  printf '%s' '__KEDRLINK_SOURCE__' | base64 -d > "$KEDRLINK_BUILD_DIR/main.go" || return 1
  curl -fsSL --connect-timeout 15 --max-time 180 --proto '=https' \
    "https://dl.google.com/go/go1.27.3.linux-$architecture.tar.gz" -o "$KEDRLINK_BUILD_DIR/go.tar.gz" || return 1
  printf '%s  %s\n' "$checksum" "$KEDRLINK_BUILD_DIR/go.tar.gz" | sha256sum -c - || return 1
  tar -xzf "$KEDRLINK_BUILD_DIR/go.tar.gz" -C "$KEDRLINK_BUILD_DIR" || return 1
  env CGO_ENABLED=0 GO111MODULE=off GOTOOLCHAIN=local GOENV=off GOCACHE="$KEDRLINK_BUILD_DIR/cache" \
    "$KEDRLINK_BUILD_DIR/go/bin/go" build -trimpath -o "$KEDRLINK_BUILD_DIR/kedrlink-agent" "$KEDRLINK_BUILD_DIR/main.go" || return 1
  "$KEDRLINK_BUILD_DIR/kedrlink-agent" -version
}

install_kedrlink() {
  if [ "$TRANSPORT_INJECTED" != "mdnt" ]; then
    # Only an explicit standard invitation switches this particular node back.
    if systemctl cat kedrlink-agent.service >/dev/null 2>&1; then
      systemctl disable --now kedrlink-agent.service || return 1
    fi
    return 0
  fi
  install -d -m 700 /etc/md-next || return 1
  python3 - <<'CONFIG' || return 1
import json, os, re, tempfile
from urllib.parse import urlsplit
token=os.environ['NODE_CONTROL_TOKEN']
node_id=int(os.environ['NODE_ID'])
panel=os.environ['SECURE_PANEL_URL'].rstrip('/')
assert re.fullmatch('[0-9a-f]{64}',token) and node_id>0
assert urlsplit(panel).scheme=='https'
fd,path=tempfile.mkstemp(prefix='.kedrlink-',dir='/etc/md-next')
try:
    with os.fdopen(fd,'w') as config:
        json.dump({'poll_url':panel+'/api/v1/nodes/'+str(node_id)+'/control/poll','token':token},config)
        config.flush(); os.fsync(config.fileno())
    os.replace(path,'/etc/md-next/kedrlink-agent.json')
finally:
    if os.path.exists(path): os.unlink(path)
CONFIG
  install -m 755 "$KEDRLINK_BUILD_DIR/kedrlink-agent" /usr/local/bin/.kedrlink-agent.next || return 1
  mv -f -- /usr/local/bin/.kedrlink-agent.next /usr/local/bin/kedrlink-agent || return 1
  /usr/local/bin/kedrlink-agent -config /etc/md-next/kedrlink-agent.json -once || return 1
  cat > /etc/systemd/system/kedrlink-agent.service <<'SERVICE' || return 1
[Unit]
Description=KedrLink node management agent
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
ExecStart=/usr/local/bin/kedrlink-agent -config /etc/md-next/kedrlink-agent.json
Restart=on-failure
RestartSec=30
TimeoutStopSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
[Install]
WantedBy=multi-user.target
SERVICE
  systemctl daemon-reload || return 1
  systemctl enable kedrlink-agent.service || return 1
  systemctl restart kedrlink-agent.service || return 1
  sleep 1
  systemctl is-active --quiet kedrlink-agent.service || return 1
  unset NODE_CONTROL_TOKEN
}

run_step "Подготовка системных зависимостей" prepare_node_dependencies
if [ "$TRANSPORT_INJECTED" = "mdnt" ]; then
  run_step "Сборка KedrLink из кода этой панели" prepare_kedrlink
fi
run_step "Установка Xray-core на узле" install_xray_node 3>&1
if [ "$TRANSPORT_INJECTED" = "hysteria2" ]; then
  run_step "Создание сертификата Hysteria 2 для UDP 443" prepare_hysteria_node
else
  run_step "Создание ключей защищённого канала" prepare_reality_node
fi
run_step "Регистрация узла в мастер-панели" register_node
run_step "Создание конфигурации Xray" configure_xray_node
run_step "Проверка конфигурации и запуск Xray" verify_and_start_xray
run_step "Настройка выбранного управляющего канала" install_kedrlink

# Отдельный процесс сохраняет строгую проверку ошибок внутри node-speed.sh.
install_node_speed() (
  set -o pipefail
  local source='__NODE_SPEED_SOURCE__'
  export MD_NEXT_PACKAGES_READY=1
  if [[ "$source" == __NODE_SPEED_* ]]; then
    [[ -n "${BASH_SOURCE[0]:-}" ]] || return 1
    bash "$(dirname "${BASH_SOURCE[0]}")/node-speed.sh" node
  else
    printf '%s' "$source" | base64 -d | bash -s -- node
  fi
)

echo "  ▸ Настройка замера скорости..."
if install_node_speed >> "$LOG_FILE" 2>&1; then
  echo 'Замер скорости: служба iperf3 запущена на 127.0.0.1:40003.'
else
  echo "Замер скорости: не удалось запустить iperf3. Нода подключена. Подробности: $LOG_FILE." >&2
fi

install_warp_control() {
  local temporary
  temporary=$(mktemp) || return 1
  printf '%s' '__WARP_CONTROL_SOURCE__' | base64 -d > "$temporary" || return 1
  export NODE_SECRET
  local result=0
  python3 -I "$temporary" --install || result=$?
  rm -f -- "$temporary"
  return "$result"
}

# Ошибка необязательного WARP не отменяет подключение рабочей ноды.
if [ "${MD_NEXT_NODE_WARP:-1}" = "1" ]; then
  printf "  ▸ Настройка бесплатного WARP на ноде...\n"
  if configure_warp_node 3>&1 >> "$LOG_FILE" 2>&1; then
    echo "  ▸ Настройка управления WARP..."
    if install_warp_control >> "$LOG_FILE" 2>&1; then
      printf "[${GREEN}Готово${NC}]\n"
      echo "WARP работает через локальный SOCKS5: 127.0.0.1:40000. Выберите эту ноду во вкладке WARP панели."
    else
      echo "Прокси WARP подключён, но управление не настроено. Подробности: $LOG_FILE."
    fi
  else
    printf "[${RED}Не настроен${NC}]\n"
    echo "Нода подключена и работает. WARP не настроен; подробности: $LOG_FILE."
  fi
fi

echo ""
echo "================================================="
echo "   Узел $PUBLIC_IP успешно подключен к кластеру! "
echo "   Статус в панели: connected                    "
echo "================================================="
