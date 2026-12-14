import asyncio
import hashlib
import json
import sqlite3
import time

import pytest
from app.services.private_access.gateway import DatabasePolicy, Destination, Gateway
from app.services.private_access.integration import apply_private_access


def test_database_policy_revocation_and_identity(tmp_path):
    db=sqlite3.connect(tmp_path/'panel.db')
    db.executescript('''CREATE TABLE clients(id INTEGER,name TEXT,is_active INTEGER,access_blocked INTEGER,
        created_at TEXT,expires_at TEXT,monthly_traffic_limit INTEGER,monthly_traffic_up INTEGER,
        monthly_traffic_down INTEGER,traffic_period_start TEXT);
        INSERT INTO clients VALUES(1,'mddev',1,0,NULL,NULL,0,0,0,NULL);
        CREATE TABLE client_profiles(id INTEGER,client_id INTEGER,kind TEXT,is_enabled INTEGER,uuid TEXT);
        INSERT INTO client_profiles VALUES(1,1,'vless_reality_tcp',1,'profile-secret');
        CREATE TABLE settings(key TEXT,value TEXT);
        INSERT INTO settings VALUES('private_networks.enabled','true');''');db.commit()
    agents=sqlite3.connect(tmp_path/'agents.db');agents.execute('CREATE TABLE agents(id TEXT,revoked INTEGER,last_seen REAL)')
    agents.execute('INSERT INTO agents VALUES(?,?,?)',('agent',0,time.time()));agents.commit()
    policy={'enabled':True,'revision':1,'database':str(tmp_path/'panel.db'),'agent_registry':str(tmp_path/'agents.db'),'agent_id':'agent',
        'principals':[{'username':'c1p1','password_hash':hashlib.sha256(b'secret').hexdigest(),'client_id':1,'profile_id':1,
            'profile_fingerprint':hashlib.sha256(b'profile-secret').hexdigest()}],
        'resources':[{'id':1,'domain':'nas.private.example','virtual_ip':'198.18.255.1','public_port':5000,'relay_port':18000,'enabled':True,'client_ids':[1]}]}
    path=tmp_path/'access.json';path.write_text(json.dumps(policy));provider=DatabasePolicy(path)
    def allowed(host='198.18.255.1',port=5000):return provider.resolve('c1p1','secret',host,port)
    try:
        assert allowed() and allowed('nas.private.example')
        first=allowed()
        policy['resources'][0]['local_address']='192.168.1.103'
        path.write_text(json.dumps(policy))
        assert allowed()!=first
        for host in ('127.0.0.1','192.168.1.102','::ffff:127.0.0.1','other.example'):
            assert allowed(host) is None
        assert allowed(port=5001) is None
        assert provider.resolve('c1p1','wrong',None,None) is None
        db.execute("UPDATE settings SET value='false' WHERE key='private_networks.enabled'");db.commit();assert allowed() is None
        db.execute("UPDATE settings SET value='true' WHERE key='private_networks.enabled'");db.commit()
        db.execute('UPDATE client_profiles SET is_enabled=0');db.commit();assert allowed() is None
        db.execute('UPDATE client_profiles SET is_enabled=1,uuid=?',('regenerated',));db.commit();assert allowed() is None
        db.execute('UPDATE client_profiles SET uuid=?',('profile-secret',));db.commit()
        agents.execute('UPDATE agents SET last_seen=0');agents.commit();assert allowed() is None
        agents.execute('UPDATE agents SET last_seen=?,revoked=1',(time.time(),));agents.commit();assert allowed() is None
    finally:db.close();agents.close()


async def socks(port,password='secret',host='198.18.255.1'):
    reader,writer=await asyncio.open_connection('127.0.0.1',port)
    writer.write(b'\x05\x01\x02');await writer.drain();assert await reader.readexactly(2)==b'\x05\x02'
    writer.write(b'\x01\x04user'+bytes([len(password)])+password.encode());await writer.drain()
    auth=await reader.readexactly(2)
    if auth!=b'\x01\x00':return reader,writer,False
    encoded=host.encode();writer.write(b'\x05\x01\x00\x03'+bytes([len(encoded)])+encoded+(5000).to_bytes(2,'big'));await writer.drain()
    reply=await reader.readexactly(10)
    return reader,writer,reply[1]==0


@pytest.mark.asyncio
async def test_gateway_fixed_target_and_active_revocation():
    state={'enabled':True};writers=[]
    async def echo(r,w):
        try:
            while data:=await r.read(4096):w.write(data);await w.drain()
        finally:w.close()
    target=await asyncio.start_server(echo,'127.0.0.1',0);target_port=target.sockets[0].getsockname()[1]
    async def authorize(user,password,host=None,port=None):
        if not state['enabled'] or user!='user' or password!='secret':return None
        if host is not None and (host!='198.18.255.1' or port!=5000):return None
        return Destination(target_port,(1,1))
    gateway=Gateway(authorize,per_user=1)
    listener=await asyncio.start_server(gateway.handle,'127.0.0.1',0);port=listener.sockets[0].getsockname()[1]
    try:
        r,w,ok=await socks(port,password='wrong');writers.append(w);assert not ok
        r,w,ok=await socks(port,host='127.0.0.1');writers.append(w);assert not ok
        r,w,ok=await socks(port);writers.append(w);assert ok
        w.write(b'roundtrip');await w.drain();assert await r.readexactly(9)==b'roundtrip'
        _,extra,ok=await socks(port);writers.append(extra);assert not ok
        state['enabled']=False
        assert await asyncio.wait_for(r.read(1),2)==b''
    finally:
        for w in writers:w.close();await w.wait_closed()
        listener.close();target.close();await listener.wait_closed();await target.wait_closed()


def test_integration_precedes_pinned_routes_and_denies_anonymous(tmp_path):
    path=tmp_path/'access.json'
    policy={'enabled':True,'gateway_port':18100,'principals':[{'username':'c1p1','client_id':1,'email':'owner@vpn','outbound_password':'opaque'}],
        'resources':[{'domain':'nas.private.example','virtual_ip':'198.18.255.1','public_port':5000,'client_ids':[1],'enabled':True}]}
    path.write_text(json.dumps(policy))
    original={'type':'field','user':['owner@vpn'],'outboundTag':'node-3'}
    config={'inbounds':[{'port':8444,'protocol':'vless','settings':{'clients':[{'email':'owner@vpn'}]}},
        {'port':10808,'protocol':'socks','settings':{}}],'outbounds':[{'tag':'direct'},{'tag':'block'}],
        'routing':{'rules':[original]}}
    result=apply_private_access(config,path)
    assert result['routing']['rules'][-1]==original
    permits=[r for r in result['routing']['rules'] if r['outboundTag'].startswith('private-access-')]
    assert len(permits)==2 and all(r['user']==['owner@vpn'] and r['inboundTag']==['private-in-8444'] for r in permits)
    assert result['outbounds'][-1]['settings']['servers'][0]['address']=='127.0.0.1'


@pytest.mark.asyncio
async def test_browser_parallel_streams_and_disconnected_slot_cleanup():
    release=asyncio.Event();writers=[]
    async def keep_open(r,w):
        try:
            while await r.read(4096):pass
            await release.wait()
        finally:w.close();await w.wait_closed()
    target=await asyncio.start_server(keep_open,'127.0.0.1',0)
    target_port=target.sockets[0].getsockname()[1]
    async def authorize(user,password,host=None,port=None):
        return Destination(target_port,(0,1,1)) if user=='user' and password=='secret' else None
    gateway=Gateway(authorize,half_close_timeout=.1)
    listener=await asyncio.start_server(gateway.handle,'127.0.0.1',0);port=listener.sockets[0].getsockname()[1]
    try:
        for _ in range(12):
            _,w,ok=await socks(port);writers.append(w);assert ok
        await asyncio.sleep(.2)
        assert gateway.users[1]==12  # Active idle sockets remain connected.
        for w in writers:w.close();await w.wait_closed()
        for _ in range(50):
            if not gateway.users:break
            await asyncio.sleep(.02)
        assert not gateway.users and gateway.connections==0
    finally:
        release.set()
        for w in writers:w.close()
        listener.close();target.close();await listener.wait_closed();await target.wait_closed()
