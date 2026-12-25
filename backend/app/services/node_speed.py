"""Замер скорости через временный туннель Xray к iperf3 на ноде."""
import asyncio
import ipaddress
import json
import logging
import math
import re
import time

from sqlalchemy import select
from app.db.database import AsyncSessionLocal
from app.models.node import Node
from app.services.node_monitor import read, write
from app.services.node_uplink import get_uplink_port
from app.services.shell import find_command, run_cmd
from app.services.warp_node import test_node_proxy

logger = logging.getLogger(__name__)
pending: list[int] = []
lock = asyncio.Lock()


class MeasurementError(Exception):
    pass


def received(raw):
    try:
        rate = float(json.loads(raw)['end']['sum_received']['bits_per_second'])
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError
        return rate / 1_000_000
    except (KeyError, ValueError, TypeError, OverflowError):
        raise MeasurementError('Нет результата iperf3. Проверьте службу на ноде.') from None


async def transfer(port, *, timeout):
    result = {}
    for key, flags in [('to_node', []), ('to_panel', ['-R'])]:
        code, out, _ = await run_cmd('iperf3', '-c', '127.0.0.1', '-p', str(port),
                                     '-J', '-t', '3', *flags, timeout=min(timeout, 15))
        if code:
            raise MeasurementError('Проверьте iperf3 на ноде и доступность туннеля Xray.')
        result[key] = received(out)
    return result


async def ping(host):
    try:
        host = str(ipaddress.ip_address(host))
        code, out, _ = await run_cmd('ping', '-n', '-c', '5', '-i', '0.3', '-w', '4',
                                      host, timeout=6, env={'LC_ALL': 'C'})
        loss = re.search(r'([\d.]+)% packet loss', out)
        times = re.search(r'= [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms', out)
        if code in (0, 1) and loss:
            stats = {'loss': float(loss[1])}
            if times:
                stats.update(rtt=float(times[1]), jitter=float(times[2]))
            return stats
    except (ValueError, RuntimeError, OSError):
        pass
    return {}


def degraded(current, history):
    last = next((h for h in reversed(history) if 'to_node' in h), None)
    return bool(last and any(current[k] < last[k] * 0.7 for k in ('to_node', 'to_panel')))


async def measure(node_id):
    async with AsyncSessionLocal() as db:
        node = await db.get(Node, node_id)
        if not node or not node.is_enabled:
            return
        uplink = await get_uplink_port(db)
        history = await read(db, f'speed.{node_id}', [])
    try:
        if not find_command('iperf3'):
            raise MeasurementError('Клиент iperf3 на панели пока недоступен. После обновления дождитесь установки. Журнал на сервере панели — journalctl -u md-next-speed-client.')
        result = await ping(node.host)
        result.update(await test_node_proxy(node, 0, transfer, control=True,
                                            speed_test=True, uplink_port=uplink))
        result['warning'] = degraded(result, history)
    except MeasurementError as exc:
        result = {'error': str(exc)}
    except Exception:
        logger.exception('Ошибка теста скорости узла %s', node_id)
        result = {'error': 'Не удалось завершить замер. Проверьте Xray и iperf3.'}
    result['at'] = int(time.time())
    async with AsyncSessionLocal() as db:
        if await db.get(Node, node_id):
            await write(db, f'speed.{node_id}', history[-29:] + [result])
            await db.commit()


async def run_batch():
    try:
        while pending:
            try:
                await measure(pending[0])
            except Exception:
                logger.exception('Не удалось сохранить замер ноды %s', pending[0])
            pending.pop(0)
            if pending:
                await asyncio.sleep(2)
    finally:
        pending.clear()


async def enabled_ids(db):
    return list(await db.scalars(select(Node.id).where(Node.is_enabled.is_(True)).order_by(Node.id)))


async def scheduled():
    async with lock, AsyncSessionLocal() as db:
        hour = await read(db, 'speed_hour')
        now = int(time.time())
        if pending or hour != now // 3600 % 24 or await read(db, 'speed_day') == now // 86400:
            return
        ids = await enabled_ids(db)
        await write(db, 'speed_day', now // 86400)
        await db.commit()
        pending.extend(ids)
    if ids:
        await run_batch()
