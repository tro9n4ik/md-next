"""Одноразовый SSH-сеанс. Установкой после запуска управляет systemd узла."""
import base64
import hashlib
import hmac
import json
import re
import socket
import shlex
import subprocess
import tempfile
from pathlib import Path
import time

import paramiko


class InstallError(Exception):
    pass


CHECK = """
test "$(id -u)" = 0 && test -d /run/systemd/system && command -v ss >/dev/null || exit 10
test ! -e /opt/md-next && test ! -e /usr/local/etc/xray/config.json &&
 ! command -v xray >/dev/null && ! systemctl is-active --quiet md-next-node-install || exit 11
ports=$(ss -H -lntu 'sport = :443 or sport = :40003') || exit 10
test -z "$ports" || exit 12
"""


UPDATE_CHECK = """
test "$(id -u)" = 0 && test -d /run/systemd/system && test ! -e /opt/md-next &&
 test -x /usr/local/bin/xray && test -r /usr/local/etc/xray/config.json &&
 systemctl is-active --quiet xray && ! systemctl is-active --quiet md-next-node-update || exit 13
"""


def sudo_session(conn, password, check):
    # Не смешиваем пароль и скрипт в stdin. Без запроса sudo пароль не передаётся.
    ch = conn.open_session(timeout=10)
    ch.settimeout(15)
    ch.set_combine_stderr(True)
    prompt = b'MDNEXT_SUDO_PASSWORD:'
    command = check + '\necho MDNEXT_SUDO_READY; exec /bin/bash -s'
    ch.exec_command('sudo -k -S -p MDNEXT_SUDO_PASSWORD: -- /bin/bash -c ' + shlex.quote(command))
    data = b''
    sent = False
    while len(data) < 8192:
        chunk = ch.recv(1024)
        if not chunk:
            return ch, ch.recv_exit_status() or 14
        data += chunk
        if data.endswith(b'MDNEXT_SUDO_READY\n'):
            return ch, 0
        if data.endswith(prompt):
            value = password.get_secret_value()
            if sent or '\n' in value or '\r' in value:
                break
            ch.sendall((value + '\n').encode())
            sent = True
            data = b''
    raise InstallError("Не удалось получить права sudo. Проверьте права пользователя и пароль.")


def connect(host, port, fingerprint, password, updating=False, username="root"):
    conn = paramiko.Transport(socket.create_connection((host, port), timeout=8))
    try:
        conn.banner_timeout = conn.auth_timeout = 10
        conn.start_client(timeout=10)
        digest = hashlib.sha256(conn.get_remote_server_key().asbytes()).digest()
        actual = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
        if not hmac.compare_digest(actual, fingerprint):
            raise InstallError("SSH-ключ изменился. Пароль не отправлен. Сверьте ключ заново.")
        try:
            conn.auth_password(username, password.get_secret_value(), fallback=False)
        except paramiko.AuthenticationException:
            raise InstallError("Вход по SSH отклонён. Проверьте имя пользователя и пароль.") from None
        conn.set_keepalive(15)
        check = UPDATE_CHECK if updating else CHECK
        if username != "root":
            conn.prepared_shell, code = sudo_session(conn, password, check)
            if code not in (0, 10, 11, 12, 13):
                raise InstallError("Нужны права sudo без терминала. Используйте тот же пароль, что и для SSH, или sudo без пароля.")
        else:
            with conn.open_session(timeout=8) as ch:
                ch.settimeout(12)
                ch.exec_command(check)
                ch.recv(1)
                code = ch.recv_exit_status()
        if code:
            raise InstallError({11: "На VPS уже есть панель, Xray или запущенная установка.",
                                12: "На VPS занят порт 443 или 40003.",
                                13: "Нет запущенной ноды Xray или обновление уже идёт."}.get(code, "Нужен чистый VPS с systemd и правами root."))
        return conn
    except BaseException:
        conn.close()
        raise


COMPONENTS = ('xray', 'warp', 'control', 'speed')
STATES = ('available', 'current', 'updated', 'absent', 'blocked', 'error', 'index',
          'incompatible', 'critical', 'rollback', 'download', 'checking', 'applying', 'verifying', 'restoring')


STEPS = (
    "Загрузка Xray · попытка 1", "Загрузка Xray · попытка 2", "Загрузка Xray · попытка 3",
    "Ошибка загрузки Xray", "Ошибка контрольной суммы Xray", "Архив Xray проверен",
    "Установка запущена отдельной службой", "Подготовка системных зависимостей",
    "Установка Xray-core на узле", "Создание сертификата Hysteria 2 для UDP 443",
    "Создание ключей защищённого канала", "Регистрация узла в мастер-панели",
    "Создание конфигурации Xray", "Проверка конфигурации и запуск Xray",
    "Настройка замера скорости", "Настройка бесплатного WARP", "Настройка управления WARP",
)
LABELS = dict(xray="Xray", warp="Cloudflare WARP", control="Управление WARP", speed="iperf3")
RESULTS = dict(current="актуально", available="есть обновление", updated="обновлено",
               absent="не установлен", blocked="обновление заблокировано", error="ошибка",
               index="каталог недоступен", incompatible="несовместимая конфигурация",
               critical="требуется проверка восстановления", rollback="выполнен откат",
               download="ошибка загрузки", checking="проверка версии", applying="установка",
               verifying="проверка службы", restoring="восстановление")


def record(job, message):
    entries = job.setdefault("log", [])
    if not entries or entries[-1]["text"] != message:
        entries.append({"at": int(time.time() * 1000), "text": message})
        del entries[:-80]
    job["stage"] = message


def install_line(job, line):
    for step in STEPS:
        if step.encode() in line:
            record(job, step)
            return
    if "WARP не настроен".encode() in line or "управление не настроено".encode() in line:
        job["warning"] = "Проверьте настройку WARP."
        record(job, job["warning"])


def progress(job, line):
    if not line.startswith(b'MDNODE '):
        return
    try:
        component, state, old, new = json.loads(line[7:])
        if component not in COMPONENTS or state not in STATES:
            return
        if not all(re.fullmatch(r'[0-9][0-9a-zA-Z.+:~_-]{0,60}|', v) for v in (old, new)):
            return
        item = job['components'][component]
        item['state'] = state
        record(job, LABELS[component] + ' — ' + RESULTS[state])
        if old:
            item.update(old=old, new=new)
    except (ValueError, KeyError, TypeError):
        return


def send_xray(conn, ch, job):
    with conn.open_session(timeout=8) as probe:
        probe.settimeout(8)
        probe.exec_command("uname -m")
        arch = {b'x86_64': '64', b'aarch64': 'arm64-v8a'}.get(probe.recv(64).strip())
    if not arch:
        return
    urls = {
        'install': 'https://raw.githubusercontent.com/XTLS/Xray-install/e741a4f56d368afbb9e5be3361b40c4552d3710d/install-release.sh',
        'archive': f'https://github.com/XTLS/Xray-core/releases/download/v26.12.31/Xray-linux-{arch}.zip',
    }
    source = (Path(__file__).resolve().parents[3] / 'scripts/join-node.sh').read_text(encoding='utf-8')
    digests = {key: re.search(pattern, source)[1] for key, pattern in (
        ('install', r'install-release.sh ([a-f0-9]{64})'),
        ('archive', rf'arch={arch}; digest=([a-f0-9]{{64}})'))}
    record(job, 'Загружаем Xray через панель')
    with tempfile.TemporaryDirectory() as folder:
        for name, url in urls.items():
            dest = Path(folder) / name
            result = subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--connect-timeout', '8',
                                     '--max-time', '90', '--speed-time', '12', '--speed-limit', '1024',
                                     '--retry', '2', '--retry-all-errors', '--retry-delay', '2',
                                     '--max-filesize', '100000000', '-o', str(dest), url], capture_output=True)
            if result.returncode:
                record(job, 'Панель не смогла скачать Xray. Пробуем с узла')
                return
            if hashlib.sha256(dest.read_bytes()).hexdigest() != digests[name]:
                record(job, 'Ошибка контрольной суммы Xray')
                raise InstallError('Ошибка контрольной суммы Xray')
        ch.sendall(b"""set -eu
umask 077
MD_XRAY_STAGE=$(mktemp -d /var/tmp/mdnext-xray.XXXXXXXX)
trap 'rm -f -- "$MD_XRAY_STAGE/install" "$MD_XRAY_STAGE/archive"; rmdir "$MD_XRAY_STAGE" 2>/dev/null || true' EXIT
""")
        for name in urls:
            ch.sendall(b'base64 -d > "$MD_XRAY_STAGE/' + name.encode() + b'" <<\'XRAY_DATA\'\n')
            size = (Path(folder) / name).stat().st_size
            with (Path(folder) / name).open('rb') as stream:
                last = -1
                while chunk := stream.read(49152):
                    ch.sendall(base64.b64encode(chunk) + b'\n')
                    percent = stream.tell() * 10 // size
                    if name == 'archive' and percent != last:
                        record(job, f'Передаём Xray по SSH · {percent * 10}%')
                        last = percent
            ch.sendall(b'XRAY_DATA\n')


def install(conn, script, job):
    prepared = getattr(conn, "prepared_shell", None)
    with conn, (prepared or conn.open_session(timeout=10)) as ch:
        ch.settimeout(35)
        if not prepared:
            ch.set_combine_stderr(True)
            ch.exec_command("bash -s")
        if b"MD_XRAY_STAGE" in script and "components" not in job:
            send_xray(conn, ch, job)
        ch.sendall(script)
        ch.shutdown_write()
        end = time.monotonic() + 1860
        parse = progress if "components" in job else install_line
        pending = b""
        while time.monotonic() < end:
            if ch.recv_ready():
                *lines, pending = (pending + ch.recv(8192)).split(b"\n")
                pending = pending[-512:]
                for line in lines:
                    parse(job, line.rstrip(b"\r"))
                continue
            if ch.exit_status_ready():
                if pending:
                    parse(job, pending)
                return ch.recv_exit_status()
            time.sleep(.25)
        return -1

def update_script(secret, components=("xray",), check=False):
    from pathlib import Path
    script = Path(__file__).resolve().parents[3] / "scripts/update-node.py"
    if not components or not set(components).issubset(COMPONENTS):
        raise ValueError()
    control = base64.b64encode(script.with_name("warp-node-control.py").read_bytes())
    payload = base64.b64encode(script.read_bytes().replace(b"__MD_CONTROL__", control)).decode()
    expected = hashlib.sha256(secret.encode()).hexdigest()
    return f"""set -eu
umask 077
file=$(mktemp /run/md-next-update.XXXXXXXX)
trap 'rm -f -- "$file"' EXIT
base64 -d > "$file" <<'PYTHON'
{payload}
PYTHON
systemd-run --wait --pipe --collect --unit=md-next-node-update --property=UMask=0077 --property="LoadCredential=update.py:$file" /usr/bin/python3 /run/credentials/md-next-node-update.service/update.py {expected} {','.join(components)} {'check' if check else 'apply'}
""".encode()
