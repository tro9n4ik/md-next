import json
import pytest
from app.services.private_access.bootstrap import prepare

TARGETS=[{'domain':'ha.home.example','address':'192.168.1.2','port':8123,'protocol':'http'},
         {'domain':'nas.home.example','address':'192.168.1.3','port':5001,'protocol':'https'}]


def test_offline_bundle_direct_primary_only(tmp_path):
    output=prepare(tmp_path/'bundle',primary_url='https://panel.example.com',targets=TARGETS)
    agent=json.loads((output/'agent/agent.json').read_text())
    relay=json.loads((output/'server/frps.json').read_text())
    assert agent['relay_host']=='panel.example.com'
    assert agent['control_url']=='https://panel.example.com:17443/v1/config'
    assert agent['allowed']==[{'address':'192.168.1.2','port':8123},{'address':'192.168.1.3','port':5001}]
    assert relay['proxyBindAddr']=='127.0.0.1'
    assert relay['auth']['token']==agent['tunnel_token']!=agent['credential']
    assert not (output/'agent/server.key').exists()
    assert not (output/'agent/registry.db').exists()
    assert (output/'agent/ca.pem').read_bytes()==(output/'server/ca.pem').read_bytes()
    with pytest.raises(FileExistsError):prepare(output,primary_url='https://panel.example.com',targets=TARGETS)


@pytest.mark.parametrize('url',['http://panel.example.com','https://user:pass@panel.example.com',
    'https://panel.example.com/path','https://panel.example.com?key=secret'])
def test_invalid_primary_no_side_effect(tmp_path,url):
    output=tmp_path/'bundle'
    with pytest.raises(ValueError):prepare(output,primary_url=url,targets=TARGETS)
    assert not output.exists()


def test_bad_destination_and_port_conflict_no_side_effect(tmp_path):
    output=tmp_path/'bundle'
    with pytest.raises(ValueError):prepare(output,primary_url='https://panel.example.com',targets=[TARGETS[0]|{'address':'127.0.0.1'}])
    with pytest.raises(ValueError):prepare(output,primary_url='https://panel.example.com',targets=TARGETS,control_port=18000)
    assert not output.exists()
