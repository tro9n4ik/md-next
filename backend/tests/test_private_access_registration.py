from concurrent.futures import ThreadPoolExecutor
import sqlite3
import pytest
from app.services.private_access.registration import Registry


def test_registration_and_revocation(tmp_path):
    path=tmp_path/'registry.db'
    registry=Registry(path)
    token=registry.invite(now=100)
    agent,key=registry.enroll(token,'Дом',now=101)
    assert registry.heartbeat(agent,key,'0.1.0',now=102)
    assert not registry.heartbeat(agent,'wrong','0.1.0',now=102)
    registry.revoke(agent)
    assert not registry.heartbeat(agent,key,'0.1.0',now=103)
    with pytest.raises(ValueError):registry.enroll(token,'Другой',now=104)
    with sqlite3.connect(path) as db:
        assert token not in str(db.execute('SELECT * FROM invites').fetchall())
        assert key not in str(db.execute('SELECT * FROM agents').fetchall())


def test_expiry_and_atomic_single_use(tmp_path):
    registry=Registry(tmp_path/'registry.db')
    expired=registry.invite(now=0,ttl=30)
    with pytest.raises(ValueError):registry.enroll(expired,'Дом',now=30)
    token=registry.invite(now=100)
    def enroll(_):
        try:return registry.enroll(token,'Дом',now=101)
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(value is not None for value in pool.map(enroll,range(4)))==1
