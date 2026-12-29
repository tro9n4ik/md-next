"""Выбираем выход для ленты YouTube. Видеопоток остаётся на активном узле."""
import asyncio
import json
import logging
import re

import httpx
from sqlalchemy import select

from app.db.database import AsyncSessionLocal
from app.models.node import Node
from app.models.setting import Setting
from app.services.cluster import _route_lock
from app.services.client_service import ClientService
from app.services.probe_tls import probe_tls_context
from app.services.service_routes import YOUTUBE_KEY
from app.services.warp import WarpService

logger = logging.getLogger(__name__)


async def probe_youtube(port, *, timeout):
    trace = await WarpService.test_proxy(port, timeout=timeout)
    if trace.get("warp") not in {"on", "plus"}:
        return False
    async with httpx.AsyncClient(proxy=f"socks5://127.0.0.1:{port}", timeout=timeout,
                                 trust_env=False, verify=probe_tls_context()) as client:
        async with client.stream("GET", "https://www.youtube.com/",
                                 headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}) as response:
            if response.status_code != 200:
                return False
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) >= 512 * 1024:
                    break
            match = re.search(rb'"GL"\s*:\s*"([A-Z]{2})"', body)
            if not match or match[1] != b"RU":
                return False
        async with client.stream("GET", "https://m.youtube.com/") as mobile:
            return mobile.status_code == 200 or (
                mobile.is_redirect and mobile.next_request is not None
                and mobile.next_request.url.scheme == "https"
                and mobile.next_request.url.host in {"www.youtube.com", "youtube.com", "m.youtube.com"}
            )


async def candidates(db):
    usage = await db.get(Setting, "warp.usage")
    target = await WarpService.target(db)
    if not usage or usage.value == "off" or not target["node_id"]:
        return []
    nodes = (await db.scalars(select(Node).where(
        Node.is_enabled.is_(True), Node.status == "healthy"
    ).order_by(Node.priority, Node.id))).all()
    ports = (40000, 40001) if target["port"] == 40001 else (40000,)
    return [{"node_id": node.id, "port": port} for node in nodes if node.secret for port in ports]


async def available(choice):
    try:
        async with AsyncSessionLocal() as db:
            return await asyncio.wait_for(WarpService.test_target(db, choice, probe=probe_youtube), 14)
    except (OSError, ValueError, RuntimeError, httpx.HTTPError, asyncio.TimeoutError):
        return False


async def choose(options, current):
    if current in options:
        if await available(current) or await available(current):
            return current
        options = [opt for opt in options if opt != current]
    for start in range(0, len(options), 2):
        pair = options[start:start + 2]
        results = await asyncio.gather(*(available(opt) for opt in pair))
        for opt, ok in zip(pair, results):
            if ok and await available(opt):
                return opt
    return {}


async def configure(enabled, *, automatic=False):
    # Сетевые пробы не держат блокировку переключения узлов или транзакцию базы.
    async with AsyncSessionLocal() as db:
        row = await db.get(Setting, YOUTUBE_KEY)
        before = row.value if row else None
        if automatic and not row:
            return
        if not automatic and enabled == bool(row):
            return
        options = await candidates(db) if enabled else []
    choice = await choose(options, json.loads(before or "{}")) if enabled else {}
    async with _route_lock, AsyncSessionLocal() as db:
        row = await db.get(Setting, YOUTUBE_KEY)
        if (row.value if row else None) != before:
            raise ValueError("Настройка изменилась. Обновите страницу.")
        if choice and choice not in await candidates(db):
            choice = {}
        if enabled:
            if row and json.loads(row.value) == choice:
                return
            await db.merge(Setting(key=YOUTUBE_KEY, value=json.dumps(choice)))
        elif row:
            await db.delete(row)
        try:
            await db.flush()
            ok, _ = await ClientService.sync_xray_clients(db)
            if not ok:
                raise RuntimeError("Не удалось применить выход YouTube")
            await db.commit()
        except Exception:
            await db.rollback()
            await ClientService.sync_xray_clients(db)
            raise


async def youtube_loop():
    while True:
        try:
            await configure(True, automatic=True)
        except Exception:
            logger.exception("Не удалось обновить выход YouTube")
        await asyncio.sleep(60)
