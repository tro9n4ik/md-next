import asyncio
import hashlib
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from app.main import app
from app.api import private_agent as api
from app.db.database import AsyncSessionLocal
from app.models.setting import Setting


@pytest_asyncio.fixture
async def renewal_api(tmp_path,monkeypatch):
    api._requests.clear()
    monkeypatch.setattr(api,'_slots',asyncio.Semaphore(2))
    monkeypatch.setattr(api,'STATE',tmp_path)
    monkeypatch.setattr(api.privileges,'enabled',lambda:True)
    async with AsyncSessionLocal() as db:
        db.add(Setting(key='private_networks.enabled',value='true'));await db.commit()
    agent='a'*32;credential='c'*43
    registry=tmp_path/'registry.db'
    with sqlite3.connect(registry) as db:
        db.execute('CREATE TABLE agents(id TEXT,credential_hash TEXT,revoked INTEGER)')
        db.execute('INSERT INTO agents VALUES(?,?,0)',(agent,hashlib.sha256(credential.encode()).hexdigest()))
    (tmp_path/'access.json').write_text(json.dumps({'managed_setup':1,'agent_id':agent,'agent_registry':str(registry)}))
    body={'agent_id':agent,'timestamp':1,'nonce':'b'*48,'certificate':'public cert','signature':'d'*96}
    headers={'Authorization':'Bearer '+credential}
    call=AsyncMock(return_value=(0,json.dumps({'ca_pem':'public ca','certificate_pem':'public cert','expires_at':'later','check_after_seconds':86400}),''))
    monkeypatch.setattr(api.privileges,'call',call)
    return body,headers,call,registry


@pytest.mark.asyncio
async def test_renewal_requires_agent_credential_without_admin_session(renewal_api):
    body,headers,call,registry=renewal_api
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        path='/api/v1/private-networks/agent/renew'
        for invalid in ({},{'Authorization':'Bearer '+'z'*43}):
            assert (await client.post(path,json=body,headers=invalid)).status_code==403
        assert not call.called
        response=await client.post(path,json=body,headers=headers)
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        assert call.call_args.kwargs['request']['credential']=='c'*43
        assert 'credential' not in response.json()
        call.reset_mock()
        with sqlite3.connect(registry) as db:db.execute('UPDATE agents SET revoked=1')
        assert (await client.post(path,json=body,headers=headers)).status_code==403
        assert not call.called


@pytest.mark.asyncio
async def test_renewal_errors_are_bounded_and_do_not_leak_helper_output(renewal_api):
    body,headers,call,_=renewal_api
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        path='/api/v1/private-networks/agent/renew'
        call.return_value=(1,json.dumps({'code':'PNA_RENEW_SERVICES','diagnostic':'SECRET'}),'SECRET')
        response=await client.post(path,json=body,headers=headers)
        assert response.status_code==503 and 'SECRET' not in response.text
        assert response.json()['detail']['code']=='PNA_RENEW_SERVICES'
        call.reset_mock()
        assert (await client.post(path,json=body|{'arbitrary_path':'/etc/shadow'},headers=headers)).status_code==422
        assert (await client.post(path,json=body|{'certificate':'x'*8193},headers=headers)).status_code==422
        assert not call.called
        for _ in range(31):response=await client.post(path,json=body,headers={'Authorization':'Bearer '+'z'*43})
        assert response.status_code==429 and not call.called


@pytest.mark.asyncio
async def test_administrator_session_is_not_an_agent_credential(renewal_api,auth_headers):
    body,_,call,_=renewal_api
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        for payload in ({},body):
            response=await client.post('/api/v1/private-networks/agent/renew',json=payload,headers=auth_headers)
            assert response.status_code==403
        assert not call.called


@pytest.mark.asyncio
async def test_legacy_registration_still_requires_root_enrollment(renewal_api,monkeypatch):
    body,headers,call,_=renewal_api
    policy_path=api.STATE/'access.json'
    policy=json.loads(policy_path.read_text());policy.pop('managed_setup')
    policy_path.write_text(json.dumps(policy))
    call.return_value=(1,json.dumps({'code':'PNA_RENEW_STATE'}),'')
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        response=await client.post('/api/v1/private-networks/agent/renew',json=body,headers=headers)
        assert response.status_code==503
        assert response.json()['detail']['code']=='PNA_RENEW_STATE'
        assert call.called
