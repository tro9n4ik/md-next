"""Изолированное хранилище регистрации для стенда; токены в БД только в виде SHA-256."""
from __future__ import annotations
import hashlib
import secrets
import sqlite3
from pathlib import Path
from contextlib import contextmanager


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Registry:
    def __init__(self, path, *, create=True):
        self.path=path
        with self.connect(create=create) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS invites(
                  hash TEXT PRIMARY KEY, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS agents(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, credential_hash TEXT NOT NULL UNIQUE,
                  revoked INTEGER NOT NULL DEFAULT 0, version TEXT, last_seen REAL);
            ''')
            if 'approved_targets' not in {r[1] for r in db.execute('PRAGMA table_info(agents)')}:
                db.execute("ALTER TABLE agents ADD COLUMN approved_targets TEXT NOT NULL DEFAULT '[]'")

    def advertise_targets(self,agent_id,credential,targets):
        import json
        with self.connect() as db:
            db.execute('UPDATE agents SET approved_targets=? WHERE id=? AND credential_hash=? AND revoked=0',
                       (json.dumps(targets),agent_id,digest(credential)))

    @contextmanager
    def connect(self, *, create=False, timeout=10):
        # A stale service path must never silently create an empty registry.
        uri=Path(self.path).absolute().as_uri()+'?mode='+('rwc' if create else 'rw')
        connection=sqlite3.connect(uri,uri=True,timeout=timeout)
        try:
            with connection:yield connection
        finally:connection.close()

    def ready(self,agent_id):
        """Check real write access without changing a heartbeat or credential."""
        with self.connect(timeout=1) as db:
            db.execute('BEGIN IMMEDIATE')
            return bool(db.execute('SELECT 1 FROM agents WHERE id=? AND revoked=0',(agent_id,)).fetchone())

    def invite(self, *, now: float, ttl: int=600) -> str:
        if not 30<=ttl<=86400:raise ValueError('Недопустимый срок токена')
        token=secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('INSERT INTO invites(hash,expires) VALUES(?,?)',(digest(token),now+ttl))
        return token

    def enroll(self, token: str, name: str, *, now: float) -> tuple[str,str]:
        name=name.strip()
        if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('Недопустимое имя')
        credential=secrets.token_urlsafe(48)
        agent_id=secrets.token_hex(16)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            result=db.execute('UPDATE invites SET used=1 WHERE hash=? AND used=0 AND expires>?',(digest(token),now))
            if result.rowcount!=1:raise ValueError('Токен недействителен или уже использован')
            db.execute('INSERT INTO agents(id,name,credential_hash) VALUES(?,?,?)',(agent_id,name,digest(credential)))
        return agent_id,credential

    def heartbeat(self, agent_id: str, credential: str, version: str, *, now: float) -> bool:
        if not version or len(version)>32:return False
        with self.connect(timeout=1) as db:
            result=db.execute('UPDATE agents SET version=?,last_seen=? WHERE id=? AND credential_hash=? AND revoked=0',
                              (version,now,agent_id,digest(credential)))
            return result.rowcount==1

    def revoke(self, agent_id: str):
        with self.connect() as db:db.execute('UPDATE agents SET revoked=1 WHERE id=?',(agent_id,))
