"""Проверка и смена канала без замены записи узла и его секрета."""
import json
import time
from types import SimpleNamespace

from app.models.node import Node
from app.services.cluster import _route_lock
from app.services.client_service import ClientService
from app.services.events import log_event
from app.services.node_monitor import read, write, egress
from app.services.node_uplink import get_uplink_port

FIELDS = ("protocol", "transport", "port", "public_key", "short_id", "reality_server_name")


async def channels(db, node):
    state = await read(db, f"channels.{node.id}", {})
    state[node.transport] = {field: getattr(node, field) for field in FIELDS}
    return state


async def switch(db, node_id, target, pin=None, automatic=False, *, recovery=False):
    async with _route_lock:
        node = await db.get(Node, node_id, populate_existing=True)
        if not node or not node.is_enabled or node.protocol not in ("vless", "hysteria", "awg-vless") or node.transport == "mdnt":
            raise ValueError("Узел не поддерживает смену канала")
        state = await channels(db, node)
        if recovery:
            if not state.get("auto") or node.status != "unhealthy" or time.time() - state.get("changed", 0) < 60:
                return False
            target = state.get("reserve")
            automatic = True
        if target == "hysteria2" and pin:
            state[target] = dict(protocol="hysteria", transport=target, port=443,
                                 public_key=pin, short_id="", reality_server_name=None)
        if target == "awg" and "xray" in state:
            state["awg"] = dict(state["xray"], protocol="awg-vless", transport="awg")
        if target not in ("awg", "xray", "hysteria2") or target not in state or (automatic and not state.get("reserve") and target == node.transport):
            raise ValueError("Сначала подключите второй канал")
        if (target in ("awg", "hysteria2") or automatic) and await get_uplink_port(db):
            raise ValueError("Отключите промежуточный WARP перед подключением UDP")
        candidate = SimpleNamespace(id=node.id, host=node.host, secret=node.secret, is_enabled=True, **state[target])
        changed = any(getattr(candidate, f) != getattr(node, f) for f in FIELDS)
        if changed:
            if target == "awg":
                from app.services.node_transport import awg_peer
                from app.services.shell import run_cmd
                code, output, _ = await run_cmd("ip", "-j", "route", "get", awg_peer(node.id), timeout=3)
                if code or not any(r.get("dev") == f"mdlink{node.id}" for r in json.loads(output)):
                    raise ValueError("Не найден выделенный маршрут AWG к узлу")
            if node.transport != target:
                state["reserve"] = node.transport
            result = await egress(db, candidate, fresh=True)
            if not result or not result[0]:
                raise ValueError("Новый канал не прошёл проверку выхода. Прежний маршрут сохранён.")
            for field in FIELDS:
                setattr(node, field, getattr(candidate, field))
            node.is_active, node.status, node.ping_ms = True, "healthy", result[1]
            state["changed"] = time.time()
        state["auto"] = automatic
        try:
            await write(db, f"channels.{node.id}", state)
            await db.flush()
            if changed:
                ok, _ = await ClientService.sync_xray_clients(db)
                if not ok:
                    raise ValueError("Не удалось применить канал узла")
            await db.commit()
        except Exception:
            await db.rollback()
            if changed:
                ok, _ = await ClientService.sync_xray_clients(db)
                if not ok:
                    raise RuntimeError("Не удалось восстановить маршрут узла")
            raise
        if changed:
            log_event("info", "cluster", "Канал узла изменён",
                      {"node_id": node_id, "transport": target, "automatic": recovery})
        return changed
