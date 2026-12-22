"""Проверка восстановления на отдельной базе в памяти."""
import asyncio
import datetime as dt
import json
import logging
import re
import sqlite3
from contextlib import closing

from app.db.database import AsyncSessionLocal
from app.services import backups
from app.services.crypto import decrypt_secret
from app.services.events import log_event
from app.services.node_monitor import read, write

logger = logging.getLogger(__name__)


def rehearse(blob, password):
    data = backups.read_backup(blob,password)
    with closing(sqlite3.connect('file:md_next.db?mode=ro', uri=True)) as source, closing(sqlite3.connect(':memory:')) as trial:
        source.backup(trial)
        trial.execute('PRAGMA foreign_keys=ON')
        trial.execute('BEGIN')
        trial.execute('PRAGMA defer_foreign_keys=ON')
        trial.execute('DELETE FROM telegram_links')
        for table in reversed(backups.TABLES):
            trial.execute(f'DELETE FROM {table}')
        for table in backups.TABLES:
            rows = data['tables'][table]
            if rows:
                columns = list(rows[0])
                slots = ','.join('?' for _ in columns)
                trial.executemany(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({slots})",
                                  ([row[k] for k in columns] for row in rows))
        trial.execute('UPDATE node_invites SET node_id=NULL WHERE node_id NOT IN (SELECT id FROM nodes)')
        trial.commit()
        if trial.execute('PRAGMA foreign_key_check').fetchone() or trial.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:
            raise ValueError('Копия не прошла проверку целостности')


def verified_backup(password, keep):
    meta = backups.create_backup(password)
    path = backups.BACKUP_DIR/meta['name']
    rehearse(path.read_bytes(),password)
    meta.update(automatic=True,verified=True)
    path.with_suffix('.json').write_text(json.dumps(meta),encoding='utf8')
    # Удаляем только проверенные автоматические копии после успешной проверки новой.
    auto = [x for x in backups.list_backups() if x.get('automatic') and x.get('verified')]
    for old in auto[keep:]:
        if not re.fullmatch(r'[0-9]{8}T[0-9]{6}-[a-f0-9]{8}\.mdbackup',old['name']):
            continue
        file = backups.BACKUP_DIR/old['name']
        if file!=path:
            file.unlink(missing_ok=True)
            file.with_suffix('.json').unlink(missing_ok=True)
    return meta['name']


async def backup_cycle():
    from app.api.operations import restore_lock
    if restore_lock.locked():
        return
    async with restore_lock, AsyncSessionLocal() as db:
        cfg = await read(db,'backup.config',{})
        now = dt.datetime.now(dt.timezone.utc)
        day = now.date().isoformat()
        last = await read(db,'backup.last',{})
        if not cfg.get('enabled') or now.hour < cfg['hour'] or last.get('day')==day:
            return
        result = dict(day=day,at=int(now.timestamp()),ok=False)
        try:
            task = asyncio.create_task(asyncio.to_thread(verified_backup,decrypt_secret(cfg['key']),cfg['keep']))
            try:
                result['name'] = await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
            result['ok'] = True
            log_event('info','backup','Проверил восстановление автоматической копии',{'name':result['name']})
        except Exception:
            logger.exception('Не удалось создать или проверить автоматическую копию')
            log_event('error','backup','Автоматическая копия не прошла проверку')
        await write(db,'backup.last',result)
        await db.commit()
