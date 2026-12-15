import json
import sqlite3
import time
from unittest.mock import AsyncMock,patch
import pytest
import pytest_asyncio
from httpx import ASGITransport,AsyncClient
from app.main import app
from app.api import private_networks as api
from app.api.auth import create_access_token
from app.db.database import AsyncSessionLocal
from app.models.client import Client,ClientProfile
from app.models.user import User
from app.models.setting import Setting
from app.services.crypto import encrypt_secret


@pytest_asyncio.fixture
async def private_state(tmp_path,monkeypatch):
    async with AsyncSessionLocal() as session:
        session.add(Setting(key=api.FEATURE_KEY,value='true'));await session.commit()
    monkeypatch.setattr(api,'STATE',tmp_path)
    registry=tmp_path/'agents.db'
    db=sqlite3.connect(registry);db.execute('CREATE TABLE agents(id TEXT,name TEXT,revoked INTEGER,version TEXT,last_seen REAL)')
    db.execute('INSERT INTO agents VALUES(?,?,?,?,?)',('agent','NAS',0,'0.2.0-dev',time.time()));db.commit();db.close()
    policy={'revision':1,'enabled':True,'agent_registry':str(registry),'agent_id':'agent',
        'principals':[{'client_id':1,'profile_id':1,'email':'c1-vless_reality_tcp@md-next','username':'old','outbound_password':'SECRET-ROUTER','password_hash':'hash','profile_fingerprint':'old'}],
        'resources':[{'id':1,'name':'DSM','domain':'nas.private.example','virtual_ip':'198.18.255.1','public_port':5000,'enabled':True,'client_ids':[1]}]}
    (tmp_path/'access.json').write_text(json.dumps(policy))
    (tmp_path/'management.json').write_text(json.dumps({'ui_url':'http://192.168.1.102:18080','expires_at':'2026-12-15T00:00:00Z',
        'bundle_encrypted':encrypt_secret(json.dumps({'format':1,'secret':'PRIVATE-KEY'})),'ui_password_encrypted':encrypt_secret('UI-PASSWORD')}))
    return tmp_path


@pytest.mark.asyncio
async def test_private_api_owner_only_and_secret_separation(private_state,auth_headers):
    async with AsyncSessionLocal() as db:
        db.add(User(username='sub',hashed_password='unused',role='subadmin',is_active=True,token_version=1));await db.commit()
    sub={'Authorization':'Bearer '+create_access_token({'sub':'sub','token_version':1})}
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        for path in ('','/agent/recovery','/agent/ui-login','/setup'):
            assert (await client.get('/api/v1/private-networks'+path)).status_code in (401,403)
            assert (await client.get('/api/v1/private-networks'+path,headers=sub)).status_code==403
        response=await client.get('/api/v1/private-networks',headers=auth_headers)
        assert response.status_code==200 and response.json()['agent']['online']
        assert all(secret not in response.text for secret in ('SECRET-ROUTER','PRIVATE-KEY','UI-PASSWORD','password_hash'))
        response=await client.get('/api/v1/private-networks/agent/recovery',headers=auth_headers)
        assert response.json()['secret']=='PRIVATE-KEY' and response.headers['cache-control']=='no-store'
        assert (await client.get('/api/v1/private-networks/agent/ui-login',headers=auth_headers)).json()['password']=='UI-PASSWORD'


@pytest.mark.asyncio
async def test_revoke_without_restart_and_revision_conflict(private_state,auth_headers):
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock) as sync:
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':[]})
            assert response.status_code==200 and not sync.called
        assert json.loads((private_state/'access.json').read_text())['resources'][0]['client_ids']==[]
        response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':[]})
        assert response.status_code==409


@pytest.mark.asyncio
async def test_grant_applies_xray_and_failure_restores_rights(private_state,auth_headers):
    async with AsyncSessionLocal() as db:
        c=Client(id=2,name='Other',phone='',email='',is_active=True)
        db.add(c);await db.flush();db.add(ClientProfile(client_id=2,kind='vless_reality_tcp',uuid='key2',is_enabled=True));await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(False,'bad')),patch.object(api.ClientService,'restore_committed_configs',new_callable=AsyncMock):
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':[1,2]})
            assert response.status_code==503
        restored=json.loads((private_state/'access.json').read_text());assert restored['resources'][0]['client_ids']==[1]
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(True,'ok')):
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':restored['revision'],'enabled':True,'client_ids':[1,2]})
            assert response.status_code==200
        after=json.loads((private_state/'access.json').read_text());assert any(p['client_id']==2 for p in after['principals'])


@pytest.mark.asyncio
async def test_unavailable_module_is_clear_and_extra_fields_rejected(tmp_path,monkeypatch,auth_headers):
    async with AsyncSessionLocal() as db:
        db.add(Setting(key=api.FEATURE_KEY,value='true'));await db.commit()
    monkeypatch.setattr(api,'STATE',tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.get('/api/v1/private-networks',headers=auth_headers)).json()['available'] is False
        response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':[],'relay_port':22})
        assert response.status_code==422


@pytest.mark.asyncio
async def test_feature_is_off_by_default_and_owner_can_switch(auth_headers):
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert not (await client.get('/api/v1/private-networks/feature',headers=auth_headers)).json()['enabled']
        assert not (await client.get('/api/v1/private-networks',headers=auth_headers)).json()['available']
        assert (await client.get('/api/v1/private-networks/agent/recovery',headers=auth_headers)).status_code==409
        response=await client.put('/api/v1/private-networks/feature',headers=auth_headers,json={'enabled':True})
        assert response.status_code==200 and response.json()['enabled']
        response=await client.put('/api/v1/private-networks/feature',headers=auth_headers,json={'enabled':False})
        assert response.status_code==200 and not response.json()['enabled']


@pytest.mark.asyncio
async def test_device_creation_validation_duplicate_and_rollback(private_state,auth_headers):
    metadata=json.loads((private_state/'management.json').read_text());metadata['device_management']=1
    (private_state/'management.json').write_text(json.dumps(metadata))
    body={'revision':1,'name':'Printer','local_address':'192.168.1.55','local_port':443,'scheme':'https','client_ids':[]}
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.post('/api/v1/private-networks/resources',json=body)).status_code in (401,403)
        for bad in ('127.0.0.1','169.254.169.254','8.8.8.8','192.168.1.255','http://192.168.1.55','localhost'):
            assert (await client.post('/api/v1/private-networks/resources',headers=auth_headers,json=body|{'local_address':bad})).status_code==422
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(False,'bad')),patch.object(api.ClientService,'restore_committed_configs',new_callable=AsyncMock):
            assert (await client.post('/api/v1/private-networks/resources',headers=auth_headers,json=body)).status_code==503
        before=json.loads((private_state/'access.json').read_text());assert len(before['resources'])==1
        body['revision']=before['revision']
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(True,'ok')):
            response=await client.post('/api/v1/private-networks/resources',headers=auth_headers,json=body)
        assert response.status_code==200 and response.json()['pending_approval']
        policy=json.loads((private_state/'access.json').read_text());r=policy['resources'][-1]
        assert r['client_ids']==[] and r['scheme']=='https' and r['relay_port']==18001 and r['virtual_ip']=='198.18.255.2'
        body['revision']=policy['revision']
        assert (await client.post('/api/v1/private-networks/resources',headers=auth_headers,json=body)).status_code==409


@pytest.mark.asyncio
async def test_access_supports_one_thousand_clients(private_state,auth_headers):
    ids=list(range(5000,6000))
    async with AsyncSessionLocal() as db:
        db.add_all([Client(id=i,name=f'Client {i}',phone='',email='',is_active=True) for i in ids]);await db.flush()
        db.add_all([ClientProfile(client_id=i,kind='vless_reality_tcp',uuid=f'profile-{i}',is_enabled=True) for i in ids]);await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(True,'ok')):
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':ids})
        assert response.status_code==200
    stored=json.loads((private_state/'access.json').read_text())
    assert stored['resources'][0]['client_ids']==ids and len(stored['principals'])==1000


@pytest.mark.asyncio
async def test_edit_device_multiple_ports_shared_grants_and_rollback(private_state,auth_headers):
    metadata=json.loads((private_state/'management.json').read_text());metadata['device_management']=1
    (private_state/'management.json').write_text(json.dumps(metadata))
    body={'revision':1,'name':'DS-N208','local_address':'192.168.1.50','ports':[{'local_port':80,'scheme':'http'},{'local_port':554,'scheme':'rtsp'},{'local_port':8000}],'client_ids':[]}
    path='/api/v1/private-networks/resources'
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        with patch.object(api.ClientService,'sync_xray_clients',AsyncMock(return_value=(True,''))):
            response=await client.post(path,headers=auth_headers,json=body)
        assert response.status_code==200,response.text
        gid=response.json()['id'];revision=response.json()['revision']
        overview=(await client.get('/api/v1/private-networks',headers=auth_headers)).json()
        recorder=next(r for r in overview['resources'] if r['id']==gid)
        assert len(overview['resources'])==2 and len(recorder['ports'])==3
        assert {p['port'] for p in recorder['ports']}=={80,554,8000}
        bad=body|{'revision':revision,'ports':[{'local_port':80},{'local_port':80}]}
        assert (await client.put(path+f'/{gid}',headers=auth_headers,json=bad)).status_code==422
        edited=body|{'revision':revision,'name':'Регистратор','ports':[{'local_port':8080,'public_port':80,'scheme':'http'},{'local_port':8000}]}
        with patch.object(api.ClientService,'sync_xray_clients',AsyncMock(return_value=(True,''))):
            result=await client.put(path+f'/{gid}',headers=auth_headers,json=edited)
        assert result.status_code==200,result.text
        stored=json.loads((private_state/'access.json').read_text())
        group=api.devices.members(stored,gid)
        assert len(group)==2 and all(r['name']=='Регистратор' for r in group)
        before=json.loads(json.dumps(stored))
        with patch.object(api.ClientService,'sync_xray_clients',AsyncMock(return_value=(False,''))),patch.object(api.ClientService,'restore_committed_configs',AsyncMock()):
            assert (await client.put(path+f'/{gid}',headers=auth_headers,json=edited|{'revision':stored['revision'],'name':'bad'})).status_code==503
        stored=json.loads((private_state/'access.json').read_text())
        assert stored['resources']==before['resources']
        # A grant change applies to every port in the visible device.
        for r in api.devices.members(stored,gid):r['client_ids']=[1]
        (private_state/'access.json').write_text(json.dumps(stored))
        result=await client.put(path+f'/{gid}/access',headers=auth_headers,json={'revision':stored['revision'],'enabled':False,'client_ids':[]})
        assert result.status_code==200
        stored=json.loads((private_state/'access.json').read_text())
        assert all(not r['enabled'] and r['client_ids']==[] for r in api.devices.members(stored,gid))


@pytest.mark.asyncio
async def test_awg_only_client_gets_private_access(private_state,auth_headers):
    async with AsyncSessionLocal() as db:
        db.add(Client(id=2,name='AWG only',phone='',email='',is_active=True));await db.flush()
        db.add(ClientProfile(client_id=2,kind='awg',public_key='peer-key',ip_address='10.8.0.2/32',is_enabled=True));await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        response=await client.get('/api/v1/private-networks',headers=auth_headers)
        assert next(c for c in response.json()['clients'] if c['id']==2)['eligible']
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(True,'')):
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':1,'enabled':True,'client_ids':[1,2]})
        assert response.status_code==200,response.text
        entry=next(p for p in json.loads((private_state/'access.json').read_text())['principals'] if p['client_id']==2)
        assert entry['kind']=='awg' and entry['source_ip']=='10.8.0.2'
        assert 'peer-key' not in json.dumps(entry)
        # Existing grants created before AWG support acquire the missing identity on save.
        path=private_state/'access.json';policy=json.loads(path.read_text())
        policy['principals']=[p for p in policy['principals'] if p.get('kind')!='awg'];path.write_text(json.dumps(policy))
        with patch.object(api.ClientService,'sync_xray_clients',new_callable=AsyncMock,return_value=(True,'')) as sync:
            response=await client.put('/api/v1/private-networks/resources/1/access',headers=auth_headers,json={'revision':policy['revision'],'enabled':True,'client_ids':[1,2]})
            assert response.status_code==200,response.text
            assert sync.called
        assert any(p.get('kind')=='awg' for p in json.loads(path.read_text())['principals'])
