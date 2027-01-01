"""Transport definitions for cluster nodes; legacy routes stay until migration."""

from uuid import UUID
import os
import re

# Compatibility only for nodes registered before owned domains were persisted.
# New installers always submit their own panel domain.
REALITY_SERVER_NAME = "www.cloudflare.com"
NODE_UPLINK_TAG = "uplink-warp"
UPLINK_FROM_ENV = object()


def validate_reality_domain(value: str) -> str:
    """Only a DNS name; never accept a URL, port or injected Xray destination."""
    if not isinstance(value, str) or value != value.strip():
        raise ValueError("Некорректный домен защищённого канала")
    try:
        domain = value.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Некорректный домен защищённого канала") from None
    if len(domain) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", domain):
        raise ValueError("Для защищённого канала нужен домен с действительным TLS-сертификатом")
    return domain


def resolve_uplink_port(port=UPLINK_FROM_ENV) -> int | None:
    if port is UPLINK_FROM_ENV:
        return node_uplink_warp_port()
    if port is None or type(port) is int and port == 0:
        return None
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Некорректный локальный порт WARP")
    return port


def node_uplink_warp_port() -> int | None:
    """Необязательный локальный WARP для межсерверного канала, отдельно от выхода ноды."""
    value = os.getenv("NODE_UPLINK_WARP_PORT", "").strip()
    if value in {"", "0"}:
        return None
    if len(value) > 5 or not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError("NODE_UPLINK_WARP_PORT должен быть локальным портом от 1 до 65535 или пустым")
    return int(value)


def node_uplink_outbounds(port=UPLINK_FROM_ENV) -> list[dict]:
    port = resolve_uplink_port(port)
    if port is None:
        return []
    return [{"tag": NODE_UPLINK_TAG, "protocol": "socks", "settings": {
        "servers": [{"address": "127.0.0.1", "port": port}]}}]


def _with_node_uplink(outbound: dict, port=UPLINK_FROM_ENV) -> dict:
    if resolve_uplink_port(port) is not None:
        outbound["streamSettings"].setdefault("sockopt", {})["dialerProxy"] = NODE_UPLINK_TAG
    return outbound


def awg_peer(node_id: int) -> str:
    from ipaddress import IPv4Address
    if not 1 <= node_id <= 16383:
        raise ValueError("Номер узла вне диапазона адресов AWG")
    return str(IPv4Address("10.243.0.0") + 4 * node_id + 2)


def node_outbound(node: dict, *, uplink_port=UPLINK_FROM_ENV) -> dict:
    tag = f"node-{node['id']}"
    if node.get("protocol") == "awg-vless":
        if resolve_uplink_port(uplink_port) is not None:
            raise ValueError("Для AWG нужен прямой маршрут")
        peer = awg_peer(int(node["id"]))
        # Действующий сервер Reality принимает VLESS и на адресе туннеля.
        outbound = node_outbound(dict(node, protocol="vless", host=peer), uplink_port=None)
        outbound["streamSettings"]["sockopt"] = {"interface": f"mdlink{int(node['id'])}"}
        return outbound
    if node.get("protocol") == "hysteria":
        from ipaddress import IPv4Address
        host = str(IPv4Address(node["host"]))
        pin = node.get("public_key") or ""
        if not re.fullmatch("[0-9a-f]{64}", pin) or not node.get("secret"):
            raise ValueError("Не задан отпечаток или пароль Hysteria 2")
        if resolve_uplink_port(uplink_port) is not None:
            raise ValueError("Hysteria 2 требует прямого UDP-канала без промежуточного WARP")
        return {
            "tag": tag, "protocol": "hysteria",
            "settings": {"version": 2, "address": host, "port": int(node["port"])},
            "streamSettings": {
                "network": "hysteria", "security": "tls",
                "tlsSettings": {"serverName": host, "pinnedPeerCertSha256": pin},
                "hysteriaSettings": {"version": 2, "auth": node["secret"]},
            },
        }
    if node.get("protocol") == "vless":
        key = node.get("public_key")
        if not key:
            raise ValueError("У защищённой ноды отсутствует публичный ключ Reality")
        short_id = node.get("short_id") or ""
        if not re.fullmatch(r"(?:[0-9a-f]{2}){0,8}", short_id):
            raise ValueError("Некорректный shortId ноды Reality")
        identity = str(UUID(node["secret"]))
        return _with_node_uplink({
            "tag": tag, "protocol": "vless",
            "settings": {"vnext": [{"address": node["host"], "port": int(node["port"]),
                                    # Межсерверный канал должен передавать QUIC, а не
                                    # принудительно переводить клиентов на TCP.
                                    "users": [{"id": identity, "encryption": "none", "flow": "xtls-rprx-vision-udp443"}]}]},
            "streamSettings": {"network": "tcp", "security": "reality",
                               "realitySettings": {"serverName": validate_reality_domain(node["reality_server_name"]) if node.get("reality_server_name") is not None else REALITY_SERVER_NAME,
                                                   "fingerprint": "firefox", "password": key, "shortId": short_id}},
        }, uplink_port)
    return _with_node_uplink({
        "tag": tag, "protocol": "trojan",
        "settings": {"servers": [{"address": node["host"], "port": int(node["port"]), "password": node["secret"]}]},
        "streamSettings": {"network": "grpc", "grpcSettings": {"serviceName": "MD-Next-Node"}},
    }, uplink_port)
