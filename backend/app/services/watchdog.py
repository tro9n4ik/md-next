import asyncio
import datetime
import logging
import os
import time
from types import SimpleNamespace
from typing import Optional, Tuple

import httpx
from python_socks.async_.asyncio import Proxy
from sqlalchemy import select, delete, String
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import AsyncSessionLocal
from app.models.node import Node
from app.models.operations import NodeSample
from app.models.setting import Setting
from app.services.cluster import apply_active_node, get_failover_settings, get_selected_node, is_manual_direct_route
from app.services.xray import DEFAULT_PROBE_URL, probe_enabled, probe_port_for_node
from app.bot.bot import get_bot
from app.bot.handlers import notify_admin
from app.bot.notification_cards import node_down, node_recovered, route_changed
from app.services.events import log_event
from app.services.probe_tls import probe_tls_context
from app.services.node_transport import resolve_uplink_port, UPLINK_FROM_ENV

logger = logging.getLogger(__name__)


class WatchdogService:
    """Проверяет состояние узлов и выполняет настроенное резервирование кластера."""

    def __init__(self):
        self.interval = max(5, int(os.getenv("FAILOVER_INTERVAL_S", os.getenv("WATCHDOG_INTERVAL", "15"))))
        self.failure_threshold = max(1, int(os.getenv("FAILOVER_FAILURE_COUNT", os.getenv("WATCHDOG_FAILURE_THRESHOLD", "3"))))
        self.recovery_threshold = max(1, int(os.getenv("FAILOVER_FAILBACK_STABLE_CHECKS", os.getenv("WATCHDOG_RECOVERY_THRESHOLD", "3"))))
        self.recovery_cooldown = max(0, int(os.getenv("FAILOVER_COOLDOWN_S", os.getenv("WATCHDOG_RECOVERY_COOLDOWN", "30"))))
        self.consecutive_failures: dict[int, int] = {}
        self.consecutive_successes: dict[int, int] = {}
        self.last_switch_time = 0.0
        self.country_checked: dict[int, float] = {}
        self.is_running = False
        self._task = None
        self.probe_url = os.getenv("XRAY_PROBE_URL", DEFAULT_PROBE_URL)
        self.probe_timeout = max(2.0, float(os.getenv("NODE_PROBE_TIMEOUT", "8")))

    async def _check_node_ping(self, host: str, port: int) -> Tuple[bool, int]:
        uplink_port = resolve_uplink_port(getattr(self, "_uplink_port", UPLINK_FROM_ENV))
        start = time.monotonic()
        writer = None
        proxy_socket = None
        try:
            if uplink_port is not None:
                # Проверяем тот же путь, который использует Xray: плохой прямой
                # канал не должен отключать ноду с работающим WARP-каналом.
                proxy = Proxy.from_url(f"socks5://127.0.0.1:{uplink_port}")
                proxy_socket = await proxy.connect(dest_host=host, dest_port=port, timeout=3.0)
            else:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=3.0)
            return True, int((time.monotonic() - start) * 1000)
        except Exception:
            return False, 0
        finally:
            if proxy_socket is not None:
                proxy_socket.close()
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    async def _probe_node_egress(self, node: Node) -> Optional[Tuple[bool, int]]:
        """Проверяет реальный выход в интернет через конкретную ноду.

        Открытый порт ноды ничего не доказывает: нода может принимать соединение и при этом
        не иметь доступа в сеть или не резолвить домены. Запрос идёт через персональный
        SOCKS-инбунд, жёстко закреплённый за этой нодой, поэтому проверяется весь путь
        Trojan -> gRPC -> интернет ноды вместе с её DNS.

        Возвращает None, если диагностика выключена: тогда работает только проверка порта.
        """
        if not probe_enabled():
            return None
        proxy = f"socks5://127.0.0.1:{probe_port_for_node(node.id)}"
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(proxy=proxy, timeout=self.probe_timeout, follow_redirects=False, verify=probe_tls_context(), trust_env=False) as client:
                response = await client.get(self.probe_url)
                ok = response.status_code == 204 if self.probe_url == DEFAULT_PROBE_URL else response.is_success
                return ok, int((time.monotonic() - start) * 1000)
        except Exception as exc:
            logger.debug("cluster.probe.failed id=%s host=%s reason=%s", node.id, node.host, exc)
            return False, 0

    async def _update_country(self, node: Node):
        from app.services.node_monitor import location
        if time.monotonic() < self.country_checked.get(node.id, 0):
            return
        self.country_checked[node.id] = time.monotonic()+21600
        try:
            geo = await asyncio.to_thread(location,node.host)
            if geo.get('country'):
                node.country_code = geo['country']
        except Exception:
            logger.debug("Локальная база GeoIP недоступна",exc_info=True)

    async def _update_all_nodes_ping(self, session: AsyncSession, settings: Optional[dict] = None):
        settings = settings or await get_failover_settings(session)
        self.interval = settings["interval_s"]
        self.failure_threshold = settings["failure_count"]
        self.recovery_threshold = settings["failback_stable_checks"]
        self.recovery_cooldown = settings["cooldown_s"]
        nodes = (await session.execute(select(Node).order_by(Node.priority, Node.id))).scalars().all()
        from app.services.node_uplink import get_uplink_port
        self._uplink_port = await get_uplink_port(session)
        # Complete network I/O before adding samples or changing ORM fields:
        # an autoflush below acquires SQLite's single writer lock.
        measurements = {}
        for node in nodes:
            if not node.is_enabled:
                continue
            if getattr(node, "protocol", None) in ("hysteria", "awg-vless"):
                from app.services.node_monitor import egress
                probe = await egress(session, node)
                connected, ping_ms = probe or (False, 0)
            else:
                connected, ping_ms = await self._check_node_ping(node.host, node.port)
                probe = await self._probe_node_egress(node) if connected else None
            country = SimpleNamespace(id=node.id, host=node.host, country_code=node.country_code)
            if connected and (probe is None or probe[0]) and ping_ms <= settings["ping_threshold_ms"]:
                await self._update_country(country)
            measurements[node.id] = (connected, ping_ms, probe, country.country_code)
        # Re-read after network waits: an administrator may have disabled or
        # deleted a node meanwhile. Do not overwrite unrelated fresh fields.
        nodes = (await session.execute(select(Node).order_by(Node.priority, Node.id)
                                       .execution_options(populate_existing=True))).scalars().all()
        now = datetime.datetime.now(datetime.timezone.utc)
        for node in nodes:
            if not node.is_enabled:
                node.is_active = False
                node.status = "disabled"
                self.consecutive_failures[node.id] = 0
                self.consecutive_successes[node.id] = 0
                continue

            if node.id not in measurements:
                continue
            connected, ping_ms, probe, country_code = measurements[node.id]
            node.ping_ms = ping_ms
            egress_ok = probe[0] if probe is not None else True
            # Для UDP измеряется весь запрос через туннель, для TCP — подключение к порту.
            bad = not (connected and egress_ok) or ping_ms > settings["ping_threshold_ms"]
            session.add(NodeSample(node_id=node.id,ts=now,healthy=not bad,ping_ms=ping_ms,
                reason='egress' if not egress_ok else 'port' if not connected else 'latency' if bad else 'vpn_ok' if probe is not None else 'ok'))
            if bad:
                self.consecutive_failures[node.id] = self.consecutive_failures.get(node.id, 0) + 1
                self.consecutive_successes[node.id] = 0
                if self.consecutive_failures[node.id] >= settings["failure_count"]:
                    was_healthy = node.status == "healthy"
                    node.status = "unhealthy"
                    node.is_active = False
                    if was_healthy:
                        logger.warning("cluster.node.unhealthy id=%s ping_ms=%s connected=%s egress=%s", node.id, ping_ms, connected, egress_ok if probe is not None else "skip")
                        log_event("warning", "node", "Узел стал недоступен", {"node_id": node.id, "name": node.name, "ping_ms": ping_ms, "connected": connected, "egress_ok": egress_ok if probe is not None else None})
                        outage=await session.get(Setting,f'notify.node.{node.id}')
                        if not outage:
                            session.add(Setting(key=f'notify.node.{node.id}',value=now.isoformat()))
                            try:
                                cause = 'egress' if not egress_ok else 'port' if not connected else 'latency'
                                await notify_admin(get_bot(), node_down(node, reason=cause, ping_ms=ping_ms,
                                    threshold=settings['ping_threshold_ms'], checks=settings['failure_count'], now=now),
                                    notification_type="node_down", session=session, event_key=f"node.{node.id}")
                            except Exception:
                                logger.exception("Не удалось сообщить о недоступном узле")
            else:
                was_unhealthy = node.status != "healthy"
                node.last_seen = now
                self.consecutive_successes[node.id] = self.consecutive_successes.get(node.id, 0) + 1
                self.consecutive_failures[node.id] = 0
                node.status = "healthy"
                node.is_active = True
                node.country_code = country_code
                if was_unhealthy:
                    log_event("info", "node", "Узел снова доступен", {"node_id": node.id, "name": node.name, "ping_ms": ping_ms})
                outage=await session.get(Setting,f'notify.node.{node.id}')
                if outage and self.consecutive_successes[node.id] >= settings['failback_stable_checks']:
                    try:
                        from app.services.client_limits import utc
                        seconds=max(0,int((now-utc(datetime.datetime.fromisoformat(outage.value))).total_seconds()))
                        await notify_admin(get_bot(), node_recovered(node, seconds, settings['failback_stable_checks'], now),
                            notification_type='node_down', session=session, event_key=f"node.{node.id}")
                    except Exception:
                        logger.exception('Не удалось подготовить уведомление о восстановлении узла')
                    else:
                        await session.delete(outage)
        await session.execute(delete(NodeSample).where(NodeSample.ts<now-datetime.timedelta(days=30)))
        await session.flush()

    async def _switch(self, session: AsyncSession, node: Optional[Node], reason: str) -> bool:
        current = await get_selected_node(session)
        if (current.id if current else None) == (node.id if node else None):
            return False
        target_id = node.id if node else None
        try:
            ok, detail = await apply_active_node(session, node, source="auto")
        except Exception:
            await session.rollback()
            logger.exception("Ошибка автоматического переключения кластера: целевой узел=%s", target_id)
            return False
        if not ok:
            await session.rollback()
            logger.error("Ошибка автоматического переключения кластера: целевой узел=%s, причина=%s", target_id, detail)
            return False
        self.last_switch_time = time.monotonic()
        logger.warning("Автоматическое переключение кластера: причина=%s, прежний узел=%s, новый узел=%s", reason, getattr(current, "id", None), getattr(node, "id", None))
        log_event("warning" if reason != "failback" else "info", "cluster", "Автоматический failback выполнен" if reason == "failback" else "Автоматический failover выполнен", {"from_node_id": getattr(current, "id", None), "node_id": getattr(node, "id", None), "reason": reason})
        try:
            await notify_admin(get_bot(), route_changed(current, node, reason), notification_type="failover", session=session)
            await session.commit()
        except Exception:
            logger.exception("Не удалось сообщить об изменении маршрута кластера")
        return True

    async def _failover(self, session: AsyncSession, current_node_id: int, current_node_name: str = ""):
        settings = await get_failover_settings(session)
        current = await session.get(Node, current_node_id)
        if current and current.status != "unhealthy":
            current.status = "unhealthy"
            current.is_active = False
            await session.flush()
        healthy = (await session.execute(
            select(Node).where(Node.is_enabled.is_(True), Node.is_active.is_(True), Node.status == "healthy")
            .order_by(Node.priority, Node.id)
        )).scalars().all()
        candidates = [node.id for node in healthy if node.id != current_node_id]
        if candidates:
            for candidate_id in candidates:
                candidate = await session.get(Node,candidate_id)
                if candidate and candidate.status == 'healthy' and candidate.is_enabled and await self._switch(session,candidate,"node_unhealthy"):
                    break
        elif settings["fallback_action"] == "direct":
            await self._switch(session, None, "all_nodes_unhealthy")
        else:
            logger.error("Все узлы недоступны; сохранён текущий маршрут")

    async def _failback(self, session: AsyncSession, primary_node: Node):
        await self._switch(session, primary_node, "failback")

    async def _check_cycle(self, session: AsyncSession):
        settings = await get_failover_settings(session)
        await self._update_all_nodes_ping(session, settings)
        await session.commit()
        from app.services.node_channel import switch
        failed = (await session.execute(select(Node.id).join(
            Setting, Setting.key == "ops.channels." + Node.id.cast(String)
        ).where(Node.status == "unhealthy", Node.is_enabled.is_(True)))).scalars().all()
        for node_id in failed:
            try:
                if await switch(session, node_id, None, recovery=True):
                    self.consecutive_failures[node_id] = 0
            except Exception:
                await session.rollback()
                logger.warning("Не удалось переключить резервный канал узла %s", node_id)
        selected = await get_selected_node(session)
        manual_direct = await is_manual_direct_route(session)

        if settings["mode"] == "auto" and not manual_direct:
            from app.services.node_policy import choose
            decision = await choose(session, self, selected, settings)
            if decision:
                target, reason = decision
                if not selected or selected.id != target.id:
                    if await self._switch(session,target,reason):
                        return
                    selected = await get_selected_node(session)
                if selected and selected.is_enabled and selected.status == 'healthy':
                    return

        if settings["mode"] == "auto" and selected is None and not manual_direct:
            first_healthy = (await session.execute(
                select(Node).where(Node.is_enabled.is_(True), Node.is_active.is_(True), Node.status == "healthy")
                .order_by(Node.priority, Node.id)
            )).scalars().first()
            if first_healthy:
                await self._switch(session, first_healthy, "route_unset")
                selected = await get_selected_node(session)

        if selected and (not selected.is_enabled or selected.status != "healthy"):
            if settings["mode"] == "manual":
                logger.warning("cluster.manual_mode.selected_node_unhealthy id=%s", selected.id)
                return
            await self._failover(session, selected.id, selected.name)
            selected = await get_selected_node(session)

        if settings["mode"] != "auto" or not settings["failback"] or manual_direct:
            return
        primary = (await session.execute(
            select(Node).where(Node.is_enabled.is_(True)).order_by(Node.priority, Node.id)
        )).scalars().first()
        if primary and primary.id != (selected.id if selected else None):
            stable = self.consecutive_successes.get(primary.id, 0) >= settings["failback_stable_checks"]
            cooldown = time.monotonic() - self.last_switch_time >= settings["cooldown_s"]
            if primary.status == "healthy" and stable and cooldown:
                await self._failback(session, primary)

    async def _loop(self):
        while self.is_running:
            try:
                async with AsyncSessionLocal() as session:
                    await self._check_cycle(session)
                    settings = await get_failover_settings(session)
                    self.interval = settings["interval_s"]
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Ошибка цикла наблюдения за узлами")
            await asyncio.sleep(self.interval)

    def start(self):
        if not self.is_running:
            self.is_running = True
            self._task = asyncio.create_task(self._loop())
            logger.info("Служба наблюдения за узлами запущена")

    async def stop(self):
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            logger.info("Служба наблюдения за узлами остановлена")


watchdog = WatchdogService()
