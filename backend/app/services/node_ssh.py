"""Одноразовый SSH-сеанс. Установкой после запуска управляет systemd узла."""
import base64
import hashlib
import hmac
import socket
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


def connect(host, port, fingerprint, password):
    conn = paramiko.Transport(socket.create_connection((host, port), timeout=8))
    try:
        conn.banner_timeout = conn.auth_timeout = 10
        conn.start_client(timeout=10)
        digest = hashlib.sha256(conn.get_remote_server_key().asbytes()).digest()
        actual = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
        if not hmac.compare_digest(actual, fingerprint):
            raise InstallError("SSH-ключ изменился. Пароль не отправлен. Сверьте ключ заново.")
        try:
            conn.auth_password("root", password.get_secret_value(), fallback=False)
        except paramiko.AuthenticationException:
            raise InstallError("Вход root отклонён. Проверьте пароль и разрешение входа по SSH.") from None
        conn.set_keepalive(15)
        with conn.open_session(timeout=8) as ch:
            ch.settimeout(12)
            ch.exec_command(CHECK)
            ch.recv(1)
            code = ch.recv_exit_status()
        if code:
            raise InstallError({11: "На VPS уже есть панель, Xray или запущенная установка.",
                                12: "На VPS занят порт 443 или 40003."}.get(code, "Нужен чистый VPS с systemd и правами root."))
        return conn
    except BaseException:
        conn.close()
        raise


def install(conn, script, job):
    with conn, conn.open_session(timeout=10) as ch:
        ch.settimeout(35)
        ch.set_combine_stderr(True)
        ch.exec_command("bash -s")
        ch.sendall(script)
        ch.shutdown_write()
        end = time.monotonic() + 1860
        tail = b""
        while time.monotonic() < end:
            if ch.recv_ready():
                tail = (tail + ch.recv(8192))[-4096:]
                if "Установка запущена отдельной службой".encode() in tail:
                    job["stage"] = "Установка на сервере"
                if "Регистрация узла".encode() in tail:
                    job["stage"] = "Регистрация в панели"
                if "запуск Xray".encode() in tail:
                    job["stage"] = "Запуск Xray и проверка служб"
                if "Настройка бесплатного WARP".encode() in tail:
                    job["stage"] = "Настройка WARP"
                if "WARP не настроен".encode() in tail or "управление не настроено".encode() in tail:
                    job["warning"] = "Проверьте настройку WARP."
                continue
            if ch.exit_status_ready():
                return ch.recv_exit_status()
            time.sleep(.25)
        return -1
