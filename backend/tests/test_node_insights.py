import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.main import app
from app.models.node import Node
from app.models.operations import NodeMetric
from app.services import backups, node_monitor as monitor
from app.services.node_policy import Policy, Window, score, choose
from app.services.scheduled_backup import verified_backup
from app.services.cluster import apply_active_node
from conftest import TestingSessionLocal

BASE = '/api/v1/node-insights'


def make_node(name='Тест'):
    return Node(name=name,host='192.0.2.1',port=443,protocol='vless',secret='test',ping_ms=30)


def test_midnight_and_overlaps():
    w=Window(node_id=1,start='22:00',end='05:00')
    assert w.contains('22:00') and w.contains('00:01') and not w.contains('05:00')
    Policy(schedule=[w,Window(node_id=2,start='05:00',end='22:00')])
    with pytest.raises(ValidationError):
        Policy(schedule=[w,Window(node_id=2,start='04:59',end='19:00')])
    with pytest.raises(ValidationError):
        Policy(capacity={1:-10})


def test_quality_and_counters():
    a,b=make_node(),make_node()
    a.id,b.id=1,2
    b.ping_ms=60
    assert score(a,{1:(4,70)}) > score(b,{2:(0,10)})
    assert monitor.counters({'stat':[
        dict(name='outbound>>>node-1>>>traffic>>>uplink',value='12'),
        dict(name='outbound>>>node-1>>>traffic>>>downlink',value=45),
        dict(name='user>>>node-1>>>traffic>>>uplink',value=1000)]})=={1:[12,45]}


def test_notifications_only_on_confirmed_transition():
    state={}
    sent=[]
    for ok in (True,True,False,True,False,False,False,True,True):
        state,changed=monitor.transition(state,ok)
        if changed:
            sent.append(ok)
    assert sent==[False,True]


@pytest.mark.asyncio
async def test_dashboard_and_encrypted_schedule(auth_headers):
    async with TestingSessionLocal() as db:
        node=make_node()
        db.add(node)
        await db.flush()
        db.add(NodeMetric(node_id=node.id,minute=int(time.time()//60),up=100,down=500,
                          seconds=60,warp=True,load_pct=25,loss_pct=0))
        await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.get(BASE)).status_code in (401,403)
        client.headers.update(auth_headers)
        assert (await client.put(BASE+'/policy',json={'warp_ids':[9999]})).status_code==422
        assert (await client.put(BASE+'/policy',json={'capacity':{str(node.id):100},'warp_ids':[node.id]})).status_code==200
        plan={'enabled':True,'hour':4,'keep':7}
        assert (await client.put(BASE+'/backup',json=plan)).status_code==422
        password='local-test-password'
        assert (await client.put(BASE+'/backup',json={**plan,'password':password})).status_code==200
        response=await client.get(BASE)
        assert response.json()['backup']['enabled'] and password not in response.text and '"key"' not in response.text
        for hours,length in ((24,96),(168,168),(720,120)):
            points=(await client.get(f'{BASE}/{node.id}/metrics?hours={hours}')).json()
            assert len(points)==length and points[-1]['up']==100 and points[-1]['warp']==1
        async with TestingSessionLocal() as db:
            assert password not in json.dumps(await monitor.read(db,'backup.config'))


@pytest.mark.asyncio
async def test_smart_selection_and_failed_preflight():
    async with TestingSessionLocal() as db:
        a,b=make_node('A'),make_node('Б')
        a.ping_ms=150
        db.add_all([a,b])
        await monitor.write(db,'policy',{'smart':True})
        await db.commit()
        state=SimpleNamespace(consecutive_successes={a.id:5,b.id:5},last_switch_time=-10000)
        assert await choose(db,state,a,{'cooldown_s':60,'failback_stable_checks':3})==(b,'quality')
        with patch.object(monitor,'egress',AsyncMock(return_value=(False,0))), patch('app.services.cluster.ClientService.sync_xray_clients') as sync:
            ok,_=await apply_active_node(db,b)
            assert not ok
            sync.assert_not_called()


def test_restore_in_memory_and_rotation(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(backups,'BACKUP_DIR',tmp_path/'copies')
    db=sqlite3.connect('md_next.db')
    db.executescript("""
        CREATE TABLE alembic_version(version_num TEXT);
        INSERT INTO alembic_version VALUES ('0027_node_metrics');
        CREATE TABLE nodes(id INTEGER PRIMARY KEY, secret TEXT);
        CREATE TABLE clients(id INTEGER PRIMARY KEY);
        INSERT INTO clients VALUES(19);
        CREATE TABLE client_profiles(id INTEGER PRIMARY KEY);
        CREATE TABLE routing_rules(id INTEGER PRIMARY KEY);
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO settings VALUES('ops.backup.config','should-not-be-exported');
        CREATE TABLE telegram_links(client_id INTEGER);
        CREATE TABLE node_invites(node_id INTEGER);
    """)
    password='long example password'
    manual=backups.create_backup(password)
    first=verified_backup(password,1)
    second=verified_backup(password,1)
    assert not (backups.BACKUP_DIR/first).exists()
    assert (backups.BACKUP_DIR/manual['name']).exists()
    blob=(backups.BACKUP_DIR/second).read_bytes()
    assert not backups.read_backup(blob,password)['tables']['settings']
    assert db.execute('select * from clients').fetchall()==[(19,)]
    db.close()



@pytest.mark.asyncio
async def test_warp_poll_uses_real_port_and_notifies_once_per_transition():
    from app.models.setting import Setting
    async with TestingSessionLocal() as db:
        node=make_node()
        db.add(node)
        db.add(Setting(key='warp.ipv4_only',value='false'))
        await db.flush()
        await monitor.write(db,'policy',{'warp_ids':[node.id]})
        await db.commit()
    trace={'country':'FI','ip':'192.0.2.1','warp':'on'}
    probe=AsyncMock(side_effect=[OSError(), OSError(), OSError(), trace, trace])
    with patch.object(monitor.WarpService,'test_target',probe),patch('app.services.telegram_delivery.enqueue',new_callable=AsyncMock) as send:
        for _ in range(5):
            await monitor.monitor_warp(node.id)
        assert probe.call_args.args[1]=={'node_id':node.id,'port':40001}
        assert send.await_count==2
        assert 'снова работает' in send.call_args.args[0]


@pytest.mark.asyncio
async def test_counter_reset_and_capacity():
    async with TestingSessionLocal() as db:
        node=make_node()
        db.add(node)
        await db.flush()
        await monitor.write(db,'policy',{'capacity':{str(node.id):100}})
        await monitor.write(db,'runtime.counters',{'at':int(time.time())-60,'values':{str(node.id):[600000000,1000]}})
        await db.commit()
    stats={'stat':[{'name':f'outbound>>>node-{node.id}>>>traffic>>>uplink','value':375000000}]}
    with patch.object(monitor,'run_cmd',AsyncMock(return_value=(0,json.dumps(stats),''))) as cmd:
        await monitor.collect()
        assert '-reset' not in cmd.call_args.args
    async with TestingSessionLocal() as db:
        from sqlalchemy import select
        sample=await db.scalar(select(NodeMetric))
        assert sample.up==375000000 and sample.down==0 and 48<=sample.load_pct<=50
