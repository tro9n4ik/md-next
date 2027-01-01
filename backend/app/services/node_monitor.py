"""Статистика Xray, локальные геоданные и диагностика выхода."""
import asyncio
import re
import ipaddress
import json
import logging
import os
import time
from pathlib import Path

import httpx
from sqlalchemy import delete, select
from app.db.database import AsyncSessionLocal
from app.models.node import Node
from app.models.operations import NodeMetric
from app.models.setting import Setting
from app.services.shell import run_cmd
from app.services.warp import WarpService
from app.services.node_uplink import get_uplink_port
from app.services.probe_tls import probe_tls_context
from app.services.xray import DEFAULT_PROBE_URL, probe_enabled

logger = logging.getLogger(__name__)
probe_slots = asyncio.Semaphore(3)


async def read(db, key, default=None):
    row = await db.get(Setting, 'ops.' + key)
    return json.loads(row.value) if row else default


async def write(db, key, value):
    await db.merge(Setting(key='ops.' + key, value=json.dumps(value, ensure_ascii=False)))


def location(host):
    import maxminddb
    result = {}
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError:
        return result
    for kind in ('City', 'ASN'):
        path = Path(os.getenv('MDNEXT_GEOIP_DIR', '/usr/share/GeoIP')) / f'GeoLite2-{kind}.mmdb'
        if not path.is_file():
            path = path.with_name(f'dbip-{kind.lower()}-lite.mmdb')
        try:
            with maxminddb.open_database(str(path)) as reader:
                row = reader.get(address) or {}
            if kind == 'City':
                names = row.get('city', {}).get('names', {})
                result.update(city=names.get('ru') or names.get('en'), country=row.get('country', {}).get('iso_code'))
            else:
                result.update(asn=row.get('autonomous_system_number'), provider=row.get('autonomous_system_organization'))
        except (OSError, ValueError, maxminddb.InvalidDatabaseError):
            continue
    return result


async def needs_preflight(db):
    options = await read(db, 'policy', {})
    return bool(options.get('preflight') or options.get('smart') or options.get('schedule'))


async def egress(db, node, *, fresh=False):
    from app.services.watchdog import watchdog
    from app.services.warp_node import test_node_proxy
    async with probe_slots:
        if not fresh and probe_enabled():
            return await watchdog._probe_node_egress(node)

        async def check(port, *, timeout):
            started = time.monotonic()
            async with httpx.AsyncClient(proxy=f'socks5://127.0.0.1:{port}', timeout=8,
                                         verify=probe_tls_context(), trust_env=False) as client:
                response = await client.get(os.getenv('XRAY_PROBE_URL', DEFAULT_PROBE_URL))
                return (response.status_code == 204 if str(response.url) == DEFAULT_PROBE_URL else response.is_success), round((time.monotonic()-started)*1000)
        try:
            return await test_node_proxy(node, 0, check, control=True, uplink_port=await get_uplink_port(db))
        except Exception:
            return False, 0


async def warp_check(db, node):
    async with probe_slots:
        try:
            ipv4 = await db.get(Setting,'warp.ipv4_only')
            port = 40001 if ipv4 and ipv4.value=='false' else WarpService.DEFAULT_PORT
            trace = await WarpService.test_target(db, {'node_id':node.id, 'port':port})
            ok = trace['warp'] in ('on', 'plus')
            return {'ok': ok, 'country': trace['country'], 'ip': trace['ip'],
                    'status': 'ok' if ok else 'warp_off'}
        except (TimeoutError, httpx.TimeoutException):
            return {'ok': False, 'status': 'warp_timeout'}
        except Exception:
            return {'ok': False, 'status': 'warp_probe_failed'}


def transition(state, ok):
    # Первое успешное измерение задаёт исходное состояние без уведомления.
    count = min(3, state.get('count', 0)+1) if state.get('last') == ok else 1
    old = state.get('stable')
    stable = ok if count >= 2 else old
    return dict(last=ok, count=count, stable=stable), stable != old and (old is not None or stable is False)


async def monitor_warp(node_id):
    from app.services.telegram_delivery import enqueue
    async with AsyncSessionLocal() as db:
        node = await db.get(Node, node_id)
        if not node or not node.is_enabled:
            return
        result = await warp_check(db, node)
        await db.rollback()
        if node_id not in (await read(db,'policy',{})).get('warp_ids',[]):
            return
        node = await db.get(Node,node_id)
        if not node or not node.is_enabled:
            return
        key = f'runtime.warp.{node_id}'
        state, changed = transition(await read(db,key,{}), result['ok'])
        await write(db,key,{**state,**result,'at':int(time.time())})
        if changed:
            message = 'снова работает' if state['stable'] else 'не прошёл две проверки подряд'
            await enqueue(f'WARP на ноде «{node.name}» {message}', 'node_down',
                          session=db, event_key=f'warp.{node_id}')
        await db.commit()


def counters(raw):
    result = {}
    for stat in raw.get('stat', []):
        parts = stat.get('name','').split('>>>')
        if len(parts)!=4 or parts[0]!='outbound' or parts[2]!='traffic' or not parts[1].startswith('node-'):
            continue
        key = parts[1][5:]
        if key.isdigit() and parts[3] in ('uplink','downlink'):
            result.setdefault(int(key),[0,0])[int(parts[3]=='downlink')] = max(0,int(stat.get('value',0)))
    return result


async def packet_loss(host):
    # Не принимаем имя узла как параметр командной строки ping.
    try:
        address = str(ipaddress.ip_address(host))
        code,out,_ = await run_cmd('ping','-n','-c','5','-i','0.3','-w','4',address,
                                    env={'LC_ALL':'C'}, timeout=6)
        match = re.search(r'([0-9]+)% packet loss',out)
        if code in (0,1) and match:
            return min(100,int(match[1]))
    except (ValueError,OSError,RuntimeError):
        pass
    return None


async def collect():
    async with AsyncSessionLocal() as db:
        cfg = await read(db,'policy',{})
        nodes = (await db.scalars(select(Node).where(Node.is_enabled.is_(True)))).all()
    loss = {}
    if cfg.get('smart'):
        for i in range(0,len(nodes),8):
            group = nodes[i:i+8]
            values = await asyncio.gather(*(packet_loss(n.host) for n in group))
            loss.update(zip([n.id for n in group],values))
    code,out,_ = await run_cmd('xray','api','statsquery','-s','127.0.0.1:10085','-pattern','outbound>>>')
    if code:
        raise RuntimeError('Статистика Xray недоступна')
    totals = counters(json.loads(out or '{}'))
    now = int(time.time())
    async with AsyncSessionLocal() as db:
        previous = await read(db,'runtime.counters',{})
        if previous.get('at',0)//60 >= now//60:
            return
        seconds = now-previous.get('at',now)
        for node in nodes:
            before = previous.get('values',{}).get(str(node.id))
            current = totals.get(node.id)
            up = down = None
            if before and current and 0 < seconds <= 180:
                up,down = [v-b if v>=b else v for b,v in zip(before,current)]
            warp = await read(db,f'runtime.warp.{node.id}',{})
            capacity = cfg.get('capacity',{}).get(str(node.id))
            load = None
            if capacity and up is not None:
                load = min(100,round(max(up,down)*8/seconds/10000/capacity))
            db.add(NodeMetric(node_id=node.id, minute=now//60, up=up, down=down,
                              seconds=seconds, load_pct=load, loss_pct=loss.get(node.id),
                              warp=warp.get('ok') if now-warp.get('at',0)<360 else None))
        await write(db,'runtime.counters',dict(at=now,values=totals))
        await db.execute(delete(NodeMetric).where(NodeMetric.minute < now//60-43200))
        await db.commit()


async def repeat(fn, interval):
    while True:
        try:
            await fn()
        except Exception:
            logger.exception('Ошибка фоновой проверки %s',fn.__name__)
        await asyncio.sleep(interval)


async def recover_active_warp():
    from app.services.warp import _setup_lock
    from app.services.events import log_event
    from app.services.gemini_monitor import (
        _load_state, _save_state, MAX_ROTATIONS, ROTATE_WINDOW, ROTATE_COOLDOWN,
    )
    async with AsyncSessionLocal() as db:
        if not (await read(db, 'policy', {})).get('recover_warp'):
            return
        usage = await db.get(Setting, 'warp.usage')
        if not usage or usage.value == 'off':
            return
        target = await WarpService.target(db)
        node_id = target['node_id']
        node = await db.get(Node, node_id) if node_id else None
        if not node or not node.is_enabled or node.status != 'healthy':
            return
        key = f'runtime.recovery.{node_id}'
        previous = await read(db, key, {})
        result = await warp_check(db, node)
        now = int(time.time())
        recent = 0 < now - previous.get('at', 0) < 480 and previous.get('port') == target['port']
        failures = 0 if result['ok'] else min(3, 1 + (previous.get('failures', 0) if recent else 0))
        await write(db, key, dict(at=now, port=target['port'], failures=failures, **result))
        await db.commit()
        if failures < 3 or _setup_lock.locked():
            return
        async with _setup_lock:
            db.expire_all()
            node = await db.get(Node, node_id)
            if not node or not node.is_enabled or not (await egress(db, node))[0]:
                return
            if (await warp_check(db, node))['ok']:
                return
            await db.rollback()
            usage = await db.get(Setting, 'warp.usage')
            node = await db.get(Node, node_id)
            if (not node or not node.is_enabled or node.status != 'healthy'
                    or not usage or usage.value == 'off' or target != await WarpService.target(db)
                    or not (await read(db, 'policy', {})).get('recover_warp')):
                return
            state = await _load_state(db, node_id)
            now = time.time()
            attempts = [t for t in state.get('rotation_attempts', []) if t > now - ROTATE_WINDOW]
            if len(attempts) >= MAX_ROTATIONS or (attempts and now - max(attempts) < ROTATE_COOLDOWN):
                return
            state['rotation_attempts'] = attempts + [now]
            await _save_state(db, node_id, state)
            try:
                await WarpService.control_node(node, 'rotate', target['port'] == 40000, db=db)
            except Exception:
                result = {'ok': False, 'status': 'warp_rotate_failed'}
            else:
                result = await warp_check(db, node)
            await write(db, key, dict(at=int(time.time()), port=target['port'], failures=0, **result))
            await db.commit()
            log_event('info' if result['ok'] else 'warning', 'warp',
                      'WARP восстановлен' if result['ok'] else 'Не удалось подтвердить восстановление WARP',
                      {'node_id': node_id, 'automatic': True, 'status': result.get('status')})


async def warp_cycle():
    async with AsyncSessionLocal() as db:
        ids = (await read(db,'policy',{})).get('warp_ids',[])
    for node_id in ids:
        await monitor_warp(node_id)


async def monitoring_loop():
    from app.services.node_speed import scheduled
    from app.services.scheduled_backup import backup_cycle
    from app.services.client_devices import collect_networks
    await asyncio.gather(repeat(collect_networks,60),repeat(collect,60),repeat(warp_cycle,180),repeat(recover_active_warp,180),repeat(backup_cycle,60),repeat(scheduled,60))
