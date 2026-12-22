"""Сводка обновлений подписки без хранения IP, токенов и User-Agent."""
import asyncio
import hashlib
import logging
import time

from app.services.node_monitor import location, read, write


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
    if state.get('identity') != identity(client):
        return []
    return [d for d in state['items'] if d['at'] > time.time() - 30 * 86400]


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
