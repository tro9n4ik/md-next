import json
import ssl
import threading
import time
import urllib.request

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
