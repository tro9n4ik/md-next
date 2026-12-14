import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport,AsyncClient
from app.main import app
from app.api import private_networks as api
from app.db.database import AsyncSessionLocal
from app.models.setting import Setting
from app.services.private_access import setup

PARAMETERS={'name':'Мой дом','agent_address':'192.168.1.102','resource_name':'DSM','local_address':'192.168.1.102','local_port':5000,'scheme':'http'}


def helper():
    path=Path(__file__).resolve().parents[2]/'scripts/private-network-setup.py'
    spec=importlib.util.spec_from_file_location('setup_under_test',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.fixture
def linux_locks(tmp_path,monkeypatch):
    if os.name!='posix':pytest.skip('real Linux flock and file modes')
    module=helper();monkeypatch.setattr(module,'STATE',tmp_path/'private-setup')
    # The normal CI tests run without root; emulate only the owner's metadata.
    monkeypatch.setattr(module,'os',SimpleNamespace(**vars(os)))
    actual=os.fstat
    monkeypatch.setattr(module.os,'fstat',lambda fd:SimpleNamespace(st_uid=0,st_mode=actual(fd).st_mode))
    return module


def test_shared_legacy_lock_keeps_inode_and_remains_exclusive(tmp_path,linux_locks):
    module=linux_locks;path=tmp_path/'maintenance.lock';path.write_text('');path.chmod(0o644)
    inode=path.stat().st_ino
    with module.locked(path):
        assert path.stat().st_ino==inode and path.stat().st_mode&0o777==0o600
        with pytest.raises(module.Error) as error:
            with module.locked(path):pytest.fail('concurrent maintenance entered')
        assert error.value.code=='PNA_BUSY'
    with module.locked(path):pass


@pytest.mark.parametrize('name,mode',[('control.lock',0o644),('maintenance.lock',0o666),('maintenance.lock',0o664)])
def test_unsafe_or_nonprivate_locks_are_not_normalized(tmp_path,linux_locks,name,mode):
    module=linux_locks;path=tmp_path/name;path.touch();path.chmod(mode)
    with pytest.raises(module.Error) as error:
        with module.locked(path):pytest.fail('unsafe lock accepted')
    assert error.value.code=='PNA_OCCUPIED' and path.stat().st_mode&0o777==mode


def test_busy_shared_lock_is_not_changed(tmp_path,linux_locks):
    import fcntl
    module=linux_locks;path=tmp_path/'maintenance.lock';path.touch();path.chmod(0o644)
    with path.open('rb') as current:
        fcntl.flock(current,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(module.Error) as error:
            with module.locked(path):pytest.fail('busy lock accepted')
        assert error.value.code=='PNA_BUSY' and path.stat().st_mode&0o777==0o644


def test_shared_lock_refuses_foreign_owner_and_symlink(tmp_path,linux_locks,monkeypatch):
    module=linux_locks;path=tmp_path/'maintenance.lock';path.touch();path.chmod(0o644)
    actual=os.fstat
    monkeypatch.setattr(module.os,'fstat',lambda fd:SimpleNamespace(st_uid=12345,st_mode=actual(fd).st_mode))
    with pytest.raises(module.Error):
        with module.locked(path):pytest.fail('foreign lock accepted')
    path.unlink();target=tmp_path/'target';target.touch();path.symlink_to(target)
    with pytest.raises(OSError):
        with module.locked(path):pytest.fail('symlink followed')


@pytest.mark.parametrize('change',[{'agent_address':'8.8.8.8'},{'local_address':'127.0.0.1'},{'local_port':True},
    {'local_port':0},{'scheme':'file'},{'name':'\n'},{'command':'reboot'},{'local_address':'169.254.169.254'}])
def test_setup_rejects_non_lan_and_extra_fields(change):
    with pytest.raises(setup.SetupError):setup.validate(PARAMETERS|change)


@pytest.mark.parametrize('url',['http://panel.example.com','https://127.0.0.1','https://user:pass@panel.example.com',
    'https://panel.example.com:8443','https://panel.example.com/path','https://panel.example.com?key=secret'])
def test_setup_domain_constraints(url):
    with pytest.raises(setup.SetupError):setup.primary_url(url)


def test_initial_policy_is_closed_and_fixed():
    policy=setup.policies(PARAMETERS,{'config':{'agent_id':'id'}},database='/db',registry='/registry')
    assert policy['principals']==[] and policy['resources'][0]['client_ids']==[]
    assert policy['resources'][0]['relay_port']==18000 and len(setup.RESOURCE_PORTS)==64


def test_new_units_do_not_restart_vpn_and_do_not_give_frp_access_to_policy():
    units=helper().unit_files()
    assert len(units)==4
    assert all('User=root' not in unit and 'EnvironmentFile' not in unit for unit in units.values())
    assert 'SupplementaryGroups=md-private-data' not in units['md-next-private-relay']
    assert 'SupplementaryGroups=md-private-data' in units['md-next-private-control']
    assert 'Requires=md-next-private-network.service' in units['md-next-private-gateway']
    assert not any('systemctl' in value for value in units.values())


def test_debian_nft_missing_chain_requires_native_confirmation(monkeypatch):
    module=helper();calls=[]
    def run(*args,**kwargs):
        calls.append(args)
        if args[0].endswith('iptables'):
            return SimpleNamespace(returncode=1,stdout='',stderr="chain `MDNEXT_PNET_IN' in table `filter' is incompatible, use 'nft' tool.")
        return SimpleNamespace(returncode=0,stdout=json.dumps({'nftables':[
            {'metainfo':{'json_schema_version':1}},
            {'table':{'family':'ip','name':'filter','handle':1}},
            {'chain':{'family':'ip','table':'filter','name':'MDNEXT_AWG_OUT','handle':2}}]}),stderr='')
    monkeypatch.setattr(module,'run',run)
    assert module.chain_rules('MDNEXT_PNET_IN') is None
    assert len(calls)==2 and calls[-1]==('/usr/sbin/nft','-j','list','ruleset')


def test_completely_empty_native_ruleset_confirms_absence(monkeypatch):
    module=helper()
    def run(*args,**kwargs):
        if args[0].endswith('iptables'):return SimpleNamespace(returncode=1,stdout='',stderr='is incompatible')
        return SimpleNamespace(returncode=0,stdout='{"nftables":[]}',stderr='')
    monkeypatch.setattr(module,'run',run)
    assert module.chain_rules('MDNEXT_PNET_IN') is None


@pytest.mark.parametrize('native',[
    {'nftables':[{'table':{'family':'ip','name':'filter'}},{'chain':{'family':'ip','table':'filter','name':'MDNEXT_PNET_IN'}}]},
    {'nftables':[{'table':{'family':'ip','name':'filter'}},{'chain':{}}]},
    {'nftables':[None]}, {'nftables':{}}, {}, None,
])
def test_incompatible_or_unconfirmed_chains_still_fail_closed(monkeypatch,native):
    module=helper()
    def run(*args,**kwargs):
        if args[0].endswith('iptables'):return SimpleNamespace(returncode=1,stdout='',stderr='is incompatible')
        return SimpleNamespace(returncode=0,stdout=json.dumps(native),stderr='')
    monkeypatch.setattr(module,'run',run)
    with pytest.raises(module.Error) as error:module.chain_rules('MDNEXT_PNET_IN')
    assert error.value.code=='PNA_FIREWALL'


def test_nft_failure_is_not_treated_as_an_empty_ruleset(monkeypatch):
    module=helper()
    monkeypatch.setattr(module,'run',lambda *a,**k:SimpleNamespace(returncode=1,stdout='',stderr='is incompatible'))
    with pytest.raises(module.Error) as error:module.chain_rules('MDNEXT_PNET_IN')
    assert error.value.code=='PNA_FIREWALL'


@pytest.mark.skipif(os.name!='posix',reason='root-owned Linux files')
def test_material_resumes_without_rotating_completed_keys(tmp_path,monkeypatch):
    module=helper();monkeypatch.setattr(module,'STATE',tmp_path)
    monkeypatch.setattr(module,'write',lambda p,v,*args,**kwargs:p.write_text(json.dumps(v)))
    manifest={'parameters':PARAMETERS}
    pending=tmp_path/'bundle-pending';pending.mkdir();(pending/'partial').write_text('interrupted')
    folder=module.material(manifest,'https://panel.example.com')
    before=hashlib.sha256((folder/'agent/agent.key').read_bytes()).hexdigest()
    assert module.material(manifest,'https://panel.example.com')==folder
    assert hashlib.sha256((folder/'agent/agent.key').read_bytes()).hexdigest()==before
    assert not pending.exists()


def test_foreign_firewall_is_never_adopted(tmp_path,monkeypatch):
    if os.name!='posix':pytest.skip('pwd/fcntl only on Linux')
    from contextlib import nullcontext
    import pwd
    module=helper();monkeypatch.setattr(module,'STATE',tmp_path)
    monkeypatch.setattr(module,'private_state',lambda:None)
    monkeypatch.setattr(module,'locked',lambda *a,**k:nullcontext())
    monkeypatch.setattr(pwd,'getpwnam',lambda _:SimpleNamespace(pw_uid=999))
    (tmp_path/'manifest.json').write_text('{"id":"owned"}')
    monkeypatch.setattr(module,'chain_rules',lambda _:[])
    calls=[];monkeypatch.setattr(module,'run',lambda *a,**k:calls.append(a))
    with pytest.raises(module.Error) as error:module.firewall()
    assert error.value.code=='PNA_FIREWALL' and not calls


@pytest.mark.asyncio
async def test_setup_owner_feature_validation_and_catalog_errors(tmp_path,auth_headers,monkeypatch):
    monkeypatch.setattr(api,'STATE',tmp_path)
    call=AsyncMock(return_value=(0,json.dumps({'phase':'working','stage':'preflight','message':'Проверяем'}),''))
    monkeypatch.setattr(api.privileges,'call',call);monkeypatch.setattr(api.privileges,'enabled',lambda:True)
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.post('/api/v1/private-networks/setup',json=PARAMETERS)).status_code in (401,403)
        assert (await client.post('/api/v1/private-networks/setup',headers=auth_headers,json=PARAMETERS)).status_code==409
        assert not call.called
        async with AsyncSessionLocal() as db:
            db.add(Setting(key=api.FEATURE_KEY,value='true'));await db.commit()
        assert (await client.post('/api/v1/private-networks/setup',headers=auth_headers,json=PARAMETERS|{'local_address':'8.8.8.8'})).status_code==422
        assert not call.called
        response=await client.post('/api/v1/private-networks/setup',headers=auth_headers,json=PARAMETERS)
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        call.assert_awaited_once_with('private-setup-start',timeout=25,parameters=PARAMETERS)
        call.return_value=(1,json.dumps({'code':'PNA_PORTS','message':'SECRET STACK TRACE'}),'SECRET STDERR')
        response=await client.get('/api/v1/private-networks/setup',headers=auth_headers)
        assert response.status_code==409 and 'PNA_PORTS' in response.text and 'SECRET' not in response.text


@pytest.mark.asyncio
async def test_partial_setup_does_not_expose_unready_policy(tmp_path,auth_headers,monkeypatch):
    monkeypatch.setattr(api,'STATE',tmp_path)
    (tmp_path/'access.json').write_text(json.dumps({'managed_setup':1}))
    async with AsyncSessionLocal() as db:
        db.add(Setting(key=api.FEATURE_KEY,value='true'));await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.get('/api/v1/private-networks',headers=auth_headers)).json()['available'] is False
        # A crash between publishing recovery data and committing readiness must
        # still show the retry wizard, not allow premature client grants.
        (tmp_path/'management.json').write_text(json.dumps({'bundle_encrypted':'opaque'}))
        probe=AsyncMock(return_value={'configured':False})
        monkeypatch.setattr(api,'setup_call',probe)
        assert (await client.get('/api/v1/private-networks',headers=auth_headers)).json()['available'] is False
        probe.assert_awaited_once_with('private-setup-status')


@pytest.mark.asyncio
async def test_remove_agent_owner_confirmation_and_finite_helper(auth_headers,monkeypatch):
    call=AsyncMock(return_value=(0,json.dumps({'ok':True}),''))
    sync=AsyncMock(return_value=(True,''))
    monkeypatch.setattr(api.privileges,'call',call)
    monkeypatch.setattr(api.privileges,'enabled',lambda:True)
    monkeypatch.setattr(api.ClientService,'sync_xray_clients',sync)
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        path='/api/v1/private-networks/agent'
        assert (await client.request('DELETE',path,json={'confirm':'delete-agent'})).status_code in (401,403)
        assert (await client.request('DELETE',path,headers=auth_headers,json={})).status_code==422
        assert (await client.request('DELETE',path,headers=auth_headers,json={'confirm':'delete-agent','path':'/'})).status_code==422
        assert not call.called
        result=await client.request('DELETE',path,headers=auth_headers,json={'confirm':'delete-agent'})
        assert result.status_code==200
        assert result.headers['cache-control']=='no-store'
        call.assert_awaited_once_with('private-setup-remove',timeout=90)
        assert sync.called


@pytest.mark.skipif(os.name!='posix',reason='POSIX account and service reset')
@pytest.mark.parametrize('modified',[False,True])
def test_remove_only_owned_private_runtime_and_preserve_panel(tmp_path,monkeypatch,modified):
    import pwd,grp,hashlib
    from contextlib import contextmanager
    module=helper()
    state=tmp_path/'private-setup';access=tmp_path/'access';relay=tmp_path/'relay';binary=tmp_path/'binary';units=tmp_path/'units'
    for path in (state,access,relay,binary,units):path.mkdir()
    name='md-next-private-control';unit=units/(name+'.service');unit.write_text('owned service')
    digest=hashlib.sha256(unit.read_bytes()).hexdigest()
    (state/'manifest.json').write_text(json.dumps({'id':'a'*32,'units':{name:digest}}))
    (access/'access.json').write_text('private access')
    sentinel=tmp_path/'panel-database';sentinel.write_text('keep')
    for key,value in {'STATE':state,'ACCESS':access,'RELAY':relay,'BINARY':binary/'frps','UNITS':units}.items():monkeypatch.setattr(module,key,value)
    monkeypatch.setattr(module,'owns',lambda *args:True)
    monkeypatch.setattr(module,'private_state',lambda:None)
    @contextmanager
    def unlocked(*args):yield
    monkeypatch.setattr(module,'locked',unlocked)
    original=Path.stat
    def root_stat(path,*args,**kw):
        value=original(path,*args,**kw)
        return os.stat_result((value.st_mode,value.st_ino,value.st_dev,value.st_nlink,0,value.st_gid,value.st_size,value.st_atime,value.st_mtime,value.st_ctime))
    monkeypatch.setattr(Path,'stat',root_stat)
    def missing(name):raise KeyError(name)
    monkeypatch.setattr(pwd,'getpwnam',missing);monkeypatch.setattr(grp,'getgrnam',missing)
    calls=[]
    def run(*args,**kw):calls.append(args);return SimpleNamespace(returncode=1 if args[:2]==('systemctl','is-active') else 0)
    monkeypatch.setattr(module,'run',run)
    if modified:
        unit.write_text('foreign replacement')
        with pytest.raises(module.Error):module.remove_agent()
        assert access.exists() and unit.exists() and not any('disable' in call for call in calls)
    else:
        assert module.remove_agent()=={'ok':True}
        assert not access.exists() and not relay.exists() and not unit.exists()
        assert len(list(tmp_path.glob('private-removed-*')))==1
        assert any(call[:2]==('systemctl','disable') for call in calls)
    assert sentinel.read_text()=='keep'


@pytest.mark.skipif(os.name!='posix',reason='Linux TCP listener and TIME_WAIT semantics')
def test_reinstall_ports_ignore_time_wait_but_reject_active_listener(monkeypatch):
    import socket
    module=helper()
    listener=socket.socket();listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(('127.0.0.1',0));listener.listen()
    port=listener.getsockname()[1]
    monkeypatch.setattr(module,'contract',SimpleNamespace(CONTROL_PORT=port,RELAY_PORT=port,GATEWAY_PORT=port,RESOURCE_PORTS=()))
    with pytest.raises(module.Error) as error:module.available_ports()
    assert error.value.code=='PNA_PORTS'
    peer=socket.create_connection(('127.0.0.1',port));accepted,_=listener.accept()
    accepted.close();peer.recv(1);peer.close();listener.close()
    module.available_ports()


def test_official_frp_download_retries_transient_error_without_weakening_tls(monkeypatch):
    import io,urllib.error
    module=helper();calls=[]
    def open_url(request,timeout):
        calls.append((request.full_url,timeout))
        if len(calls)<3:raise urllib.error.HTTPError(request.full_url,503,'unavailable',{},None)
        return io.BytesIO(b'verified later')
    monkeypatch.setattr(module.urllib.request,'urlopen',open_url)
    monkeypatch.setattr(module.time,'sleep',lambda delay:None)
    url='https://github.com/fatedier/frp/releases/download/v0.72.0/frp_0.72.0_linux_amd64.tar.gz'
    assert module.get(url)==b'verified later' and len(calls)==3
    with pytest.raises(module.Error):module.get(url,limit=1)


def test_frp_download_pins_match_offline_builder():
    import ast
    source=(Path(__file__).resolve().parents[2]/'scripts/build-private-agent.py').read_text('utf-8')
    tree=ast.parse(source)
    expected=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='FRP_SHA256' for target in node.targets))
    assert helper().FRP_SHA256==expected
