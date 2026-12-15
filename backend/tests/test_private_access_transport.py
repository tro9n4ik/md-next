import json
import ssl
import threading
import time
import urllib.request
import hashlib
from pathlib import Path
import sqlite3

import pytest
from app.services.private_access.control import Configuration, make_server
from app.services.private_access.pki import issue_pair
from app.services.private_access.registration import Registry
from app.services.private_access.policy import Resource
from app.services.private_access.transport import Binding, fixed_outbounds, server_config


def test_relay_is_private_and_agent_scoped():
    binding=Binding(Resource(1,1,'ha.example.com','192.168.1.2',8123,'http'),18000)
    kwargs=dict(control_port=17000,bindings=(binding,),token='a'*43,certificate='server.pem',private_key='server.key',agent_ca='ca.pem')
    config=server_config(**kwargs)
    assert config['proxyBindAddr']=='127.0.0.1'
    assert config['transport']['tls']['force']
    assert config['allowPorts']==[{'single':18000}]
    assert not any(key in config for key in ('vhostHTTPPort','vhostHTTPSPort','webServer','kcpBindPort','quicBindPort'))
    assert fixed_outbounds((binding,))[0]['settings']=={'redirect':'127.0.0.1:18000'}
    with pytest.raises(ValueError):server_config(**(kwargs|{'token':'short'}))
    with pytest.raises(ValueError):server_config(**(kwargs|{'bindings':(binding,binding)}))


def test_dynamic_resources_fail_closed_and_reload(tmp_path):
    path=tmp_path/'policy.json'
    resource={'id':1,'local_address':'192.168.1.20','local_port':8123,'relay_port':18000,'enabled':True}
    policy={'revision':3,'agent_id':'agent','enabled':True,'resources':[resource]}
    path.write_text(json.dumps(policy));config=Configuration(path)
    assert config.snapshot('other') is None
    assert config.snapshot('agent')['resources'][0]['address']=='192.168.1.20'
    resource['enabled']=False;policy['revision']=4;path.write_text(json.dumps(policy))
    assert config.snapshot('agent')['resources']==[]
    path.write_text('{');assert config.snapshot('agent') is None


def test_missing_registry_is_not_recreated_by_a_running_service(tmp_path):
    path=tmp_path/'agents.db';registry=Registry(path)
    path.rename(tmp_path/'preserved.db')
    with pytest.raises(sqlite3.OperationalError):registry.heartbeat('a'*32,'b'*64,'0.4.0',now=time.time())
    assert not path.exists()
    with pytest.raises(sqlite3.OperationalError):Registry(path,create=False)
    assert not path.exists()


def test_config_watcher_detects_atomic_changes_even_with_preserved_mtime(tmp_path):
    from app.services.private_access.control import watch_configuration
    from types import SimpleNamespace
    path=tmp_path/'control.json';path.write_bytes(b'old')
    stamp=path.stat().st_mtime_ns;stopped=threading.Event();changed=threading.Event();closed=threading.Event()
    thread=threading.Thread(target=watch_configuration,args=(path,hashlib.sha256(b'old').digest(),SimpleNamespace(shutdown=closed.set),stopped,changed),kwargs={'interval':.01})
    thread.start()
    try:
        path.write_bytes(b'old');assert not closed.wait(.05)
        replacement=tmp_path/'next';replacement.write_bytes(b'new')
        import os
        os.utime(replacement,ns=(stamp,stamp));replacement.replace(path)
        assert closed.wait(1) and changed.is_set()
    finally:stopped.set();thread.join(timeout=2)


def test_control_readiness_and_database_failure_are_safe_http_responses(tmp_path):
    path=tmp_path/'registry.db';registry=Registry(path)
    agent,key=registry.enroll(registry.invite(now=time.time()),'Lab',now=time.time())
    certs=issue_pair(agent,('localhost',))
    for name,value in certs.items():(tmp_path/name).write_bytes(value)
    configuration=Configuration();configuration.publish(agent,1,[])
    server=make_server(('127.0.0.1',0),registry,configuration,certificate=tmp_path/'server.pem',private_key=tmp_path/'server.key',agent_ca=tmp_path/'ca.pem')
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    context=ssl.create_default_context(cafile=str(tmp_path/'ca.pem'));context.load_cert_chain(tmp_path/'agent.pem',tmp_path/'agent.key')
    def request(endpoint):
        req=urllib.request.Request(f'https://localhost:{server.server_port}'+endpoint,headers={'Authorization':'Bearer '+key,'X-MD-Agent':agent,'X-MD-Version':'0.4.0'})
        try:
            with urllib.request.urlopen(req,context=context,timeout=4) as response:return response.status,json.load(response)
        except urllib.error.HTTPError as error:return error.code,json.load(error)
    try:
        assert request('/health')==(200,{'status':'ready'})
        with registry.connect() as db:assert db.execute('SELECT last_seen FROM agents').fetchone()[0] is None
        preserved=tmp_path/'preserved.db';path.rename(preserved)
        for endpoint in ('/health','/v1/config'):
            status,body=request(endpoint)
            assert status==503 and body=={'error':'PNA_CONTROL_REGISTRY'}
            assert key not in json.dumps(body) and str(tmp_path) not in json.dumps(body)
        assert not path.exists()
        preserved.rename(path)
        assert request('/v1/config')[0]==200
    finally:server.shutdown();server.server_close();thread.join()


def test_mtls_identity_credential_and_revocation(tmp_path):
    registry=Registry(tmp_path/'registry.db')
    agent,key=registry.enroll(registry.invite(now=time.time()),'Дом',now=time.time())
    certs=issue_pair(agent,('localhost',))
    for name,value in certs.items():(tmp_path/name).write_bytes(value)
    config=Configuration();config.publish(agent,1,[])
    with pytest.raises(ValueError):config.publish(agent,1,[])
    server=make_server(('127.0.0.1',0),registry,config,certificate=tmp_path/'server.pem',private_key=tmp_path/'server.key',agent_ca=tmp_path/'ca.pem')
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    context=ssl.create_default_context(cafile=str(tmp_path/'ca.pem'))
    context.verify_flags |= ssl.VERIFY_X509_STRICT
    context.load_cert_chain(tmp_path/'agent.pem',tmp_path/'agent.key')
    def request(credential=key,identity=agent,tls=context):
        req=urllib.request.Request(f'https://localhost:{server.server_port}/v1/config',headers={
            'Authorization':'Bearer '+credential,'X-MD-Agent':identity,'X-MD-Version':'0.1.0'})
        with urllib.request.urlopen(req,context=tls,timeout=4) as response:return json.load(response)
    try:
        assert request()['revision']==1
        for kwargs in ({'credential':'z'*64},{'identity':'f'*32}):
            with pytest.raises(urllib.error.HTTPError) as error:request(**kwargs)
            assert error.value.code==403
        with pytest.raises((ssl.SSLError,urllib.error.URLError,OSError)):
            request(tls=ssl.create_default_context(cafile=str(tmp_path/'ca.pem')))
        registry.revoke(agent)
        with pytest.raises(urllib.error.HTTPError) as error:request()
        assert error.value.code==403
    finally:server.shutdown();server.server_close();thread.join()


@pytest.mark.parametrize('reader',['control','integration'])
@pytest.mark.parametrize('broken_schema',[False,True])
def test_policy_readers_close_panel_connections_even_on_failure(tmp_path,monkeypatch,reader,broken_schema):
    from app.services.private_access import control,integration
    database=tmp_path/'panel.db'
    with sqlite3.connect(database) as db:
        db.execute('PRAGMA journal_mode=WAL')
        if not broken_schema:
            db.execute('CREATE TABLE settings(key TEXT,value TEXT)')
            db.execute("INSERT INTO settings VALUES('private_networks.enabled','true')")
    db.close()
    policy=tmp_path/'policy.json'
    policy.write_text(json.dumps({'agent_id':'agent','revision':1,'enabled':True,'database':str(database),'resources':[],'principals':[]}))
    original=sqlite3.connect;connections=[]
    def connect(*args,**kwargs):
        connection=original(*args,**kwargs);connections.append(connection);return connection
    monkeypatch.setattr(sqlite3,'connect',connect)
    try:
        for _ in range(64):
            if reader=='control':
                result=control.Configuration(policy).snapshot('agent')
                assert (result is None)==broken_schema
            else:
                integration.apply_private_access({'inbounds':[],'outbounds':[],'routing':{'rules':[]}},policy)
        assert len(connections)==64
        # Retain references so garbage collection cannot hide an unclosed handle.
        for connection in connections:
            with pytest.raises(sqlite3.ProgrammingError):connection.execute('SELECT 1')
    finally:
        for connection in connections:connection.close()
