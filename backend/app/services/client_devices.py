"""Сводка обновлений подписки без хранения IP, токенов и User-Agent."""
import asyncio
import hashlib
import logging
import time
import json
import re
from ipaddress import ip_address

from sqlalchemy import select
from app.db.database import AsyncSessionLocal
from app.models.client import Client
from app.services.shell import run_cmd

from app.services.node_monitor import location, read, write


def vpn_networks(payload, now):
    latest = {}
    for user in payload.get('users', []):
        match = re.fullmatch(r'c([1-9][0-9]*)-[a-zA-Z0-9_-]+@md-next', user.get('email', ''))
        if not match:
            continue
        cid = int(match[1])
        for item in user.get('ips', []):
            try:
                address = ip_address(item['ip'])
                stamp = int(item['lastSeen'])
            except (KeyError, ValueError, TypeError):
                continue
            if address.is_global and 0 <= now - stamp <= 180 and stamp > latest.get(cid, (0,))[0]:
                latest[cid] = (stamp, str(address))
    return {cid: dict(at=stamp, **location(ip)) for cid, (stamp, ip) in latest.items()}


async def collect_networks():
    code, raw, _ = await run_cmd('xray', 'api', 'statsonlineiplist', '-s', '127.0.0.1:10085', '-all', timeout=8)
    if code:
        return
    networks = await asyncio.to_thread(vpn_networks, json.loads(raw or '{}'), int(time.time()))
    if not networks:
        return
    async with AsyncSessionLocal() as db:
        clients = await db.scalars(select(Client).where(Client.id.in_(networks)))
        for client in clients:
            data = networks[client.id]
            key = f'runtime.network.{client.id}'
            old = await read(db, key, {})
            if old.get('at', 0) < data['at']:
                await write(db, key, dict(identity=identity(client), **data))
        await db.commit()


async def connection_summary(db, clients):
    from app.models.setting import Setting
    keys = [f'ops.runtime.{kind}.{c.id}' for c in clients for kind in ('network', 'devices')]
    states = {}
    for start in range(0, len(keys), 900):
        rows = await db.scalars(select(Setting).where(Setting.key.in_(keys[start:start + 900])))
        for row in rows:
            try:
                state = json.loads(row.value)
            except (TypeError, ValueError):
                continue
            if isinstance(state, dict):
                states[row.key] = state

    result = {}
    for client in clients:
        network = public_network(states.get(f'ops.runtime.network.{client.id}', {}), client)
        devices = valid_devices(states.get(f'ops.runtime.devices.{client.id}', {}), client)
        device = {k: devices[0].get(k) for k in ('system', 'app', 'at')} if devices else None
        result[client.id] = {'network': network, 'last_device': device}
    return result


async def last_network(db, client):
    data = await read(db, f'runtime.network.{client.id}', {})
    return public_network(data, client)


def public_network(data, client):
    if data.pop('identity', None) == identity(client) and data.get('at', 0) > time.time() - 30 * 86400:
        return data


def platform(agent):
    text = agent[:4096].lower()
    for name in ('Android', 'iPhone', 'iPad', 'iOS', 'Windows', 'macOS', 'Mac OS', 'Linux'):
        if name.lower() in text:
            return name
    return ''


def identity(client):
    return hashlib.sha256((client.sub_token or '').encode()).hexdigest()


async def recent_devices(db, client):
    state = await read(db, f'runtime.devices.{client.id}', {})
    return valid_devices(state, client)


def valid_devices(state, client):
    if state.get('identity') != identity(client) or not isinstance(state.get('items'), list):
        return []
    cutoff = time.time() - 30 * 86400
    return [d for d in state['items'] if isinstance(d, dict)
            and isinstance(d.get('at'), (int, float)) and d['at'] > cutoff]


async def remember_device(db, client, family, agent, ip):
    try:
        system = platform(agent)
        now = int(time.time())
        items = await recent_devices(db, client)
        others = [d for d in items if (d['app'], d['system']) != (family, system)]
        geo = await asyncio.to_thread(location, ip)
        item = dict(app=family, system=system, at=now, **geo)
        await write(db, f'runtime.devices.{client.id}', dict(identity=identity(client), items=[item] + others[:9]))
        await db.commit()
    except Exception:
        await db.rollback()
        logging.getLogger(__name__).warning('Не удалось сохранить сведения о приложении')
