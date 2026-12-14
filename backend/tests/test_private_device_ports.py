import copy
import pytest
from app.services.private_access import devices

def binding(port,scheme='tcp'):return {'local_port':port,'public_port':port,'scheme':scheme}

def test_recorder_is_one_device_one_ip_with_separate_relay_ports():
    original={'revision':1,'principals':[],'resources':[]}
    policy,gid=devices.replace(original,name='DS-N208',address='192.168.1.50',ports=[binding(80,'http'),binding(554,'rtsp'),binding(8000)],client_ids=[1])
    assert original['resources']==[]
    assert len({r['relay_port'] for r in policy['resources']})==3
    assert {r['virtual_ip'] for r in policy['resources']}=={'198.18.255.1'}
    summaries=devices.summaries(policy,{('192.168.1.50',80)})
    assert len(summaries)==1 and len(summaries[0]['ports'])==3
    assert summaries[0]['ports'][0]['pending_approval'] is False
    assert summaries[0]['ports'][1]['pending_approval'] is True
    changed,_=devices.replace(policy,name='Видеорегистратор',address='192.168.1.60',ports=[binding(8080,'http'),binding(8000)],client_ids=[1],device_id=gid)
    assert changed['revision']==3
    assert all(r['name']=='Видеорегистратор' and r['client_ids']==[1] for r in changed['resources'])
    assert {r['public_port'] for r in changed['resources']}=={8080,8000}
    assert {r['virtual_ip'] for r in changed['resources']}=={'198.18.255.1'}
    assert len(devices.members(changed,gid))==2

def test_device_edit_rejects_duplicate_bindings_without_mutating_policy():
    policy,gid=devices.replace({'revision':1,'resources':[]},name='NAS',address='192.168.1.50',ports=[binding(80)],client_ids=[])
    saved=copy.deepcopy(policy)
    with pytest.raises(devices.DeviceConflict):devices.replace(policy,name='Other',address='192.168.1.50',ports=[binding(80)],client_ids=[])
    with pytest.raises(ValueError):devices.replace(policy,name='NAS',address='192.168.1.50',ports=[binding(80),binding(80)],client_ids=[],device_id=gid)
    assert policy==saved
