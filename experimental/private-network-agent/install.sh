#!/usr/bin/env bash
# Offline Linux installation. No network downloads and no changes to VPN routing.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Использование: install.sh /путь/private-agent /путь/frpc /путь/каталог-конфигурации' >&2
  exit 2
fi
[[ $(id -u) == 0 ]] || { echo 'Для установки службы нужен root' >&2; exit 1; }
command -v systemctl >/dev/null || { echo 'Нужен Linux с systemd; для Synology используйте Docker' >&2; exit 1; }
agent=$(realpath -- "$1"); frpc=$(realpath -- "$2"); bundle=$(realpath -- "$3")
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
for name in agent.json agent.pem agent.key ca.pem; do
  [[ -f "$bundle/$name" && ! -L "$bundle/$name" ]] || { echo "Отсутствует обычный файл $name" >&2; exit 1; }
done
[[ -x "$agent" && -x "$frpc" ]] || { echo 'Нужны исполняемые Linux-бинарники' >&2; exit 1; }
[[ $("$agent" -version) == '0.3.0-dev' ]] || { echo 'Неподдерживаемая версия агента' >&2; exit 1; }
[[ $("$frpc" -v) == '0.72.0' ]] || { echo 'Нужен frpc 0.72.0' >&2; exit 1; }
# Refuse replacement of an existing installation. Upgrades require a separate transaction.
for target in /etc/md-next-private /usr/local/lib/md-next-private /etc/systemd/system/md-next-private-agent.service; do
  [[ ! -e "$target" && ! -L "$target" ]] || { echo "Установка уже существует: $target" >&2; exit 1; }
done
created=0
rollback() {
  if [[ $created == 1 ]]; then
    systemctl disable --now md-next-private-agent.service >/dev/null 2>&1 || true
    rm -f -- /etc/systemd/system/md-next-private-agent.service
    # Literal, dedicated directories created by this invocation only.
    rm -rf -- /etc/md-next-private /usr/local/lib/md-next-private
    systemctl daemon-reload || true
  fi
}
trap rollback ERR
if ! id md-private-agent >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /usr/sbin/nologin md-private-agent
fi
created=1
install -d -m 0700 -o md-private-agent -g md-private-agent /etc/md-next-private
install -d -m 0755 /usr/local/lib/md-next-private
install -m 0755 "$agent" /usr/local/lib/md-next-private/private-agent
install -m 0755 "$frpc" /usr/local/lib/md-next-private/frpc
for name in agent.json agent.pem agent.key ca.pem; do
  install -m 0600 -o md-private-agent -g md-private-agent "$bundle/$name" "/etc/md-next-private/$name"
done
# The generated configuration already contains fixed final paths; never rewrite secrets via shell.
runuser -u md-private-agent -- /usr/local/lib/md-next-private/private-agent -config /etc/md-next-private/agent.json -check
install -m 0644 "$script_dir/md-next-private-agent.service" /etc/systemd/system/md-next-private-agent.service
systemctl daemon-reload
systemctl enable --now md-next-private-agent.service
systemctl is-active --quiet md-next-private-agent.service
trap - ERR
echo 'Агент установлен. Статус: systemctl status md-next-private-agent'
