from dataclasses import replace
import pytest
from app.services.private_access.policy import Resource, Principal, Grant, allowed, compile_rules


R=Resource(1,1,'ha.example.com','192.168.1.20',8123,'http',frozenset({1}))
P=Principal(7,3,'vless_reality','client7@test','vless-in')
G=(Grant(1,client_id=7),)
STATE=dict(node_id=1,revision=2,applied_revision=2,lease_deadline=110,now=100,agent_connected=True)


def test_explicit_access_only():
    assert allowed(P,R,G,**STATE)
    assert not allowed(P,R,(),**STATE)
    assert not allowed(replace(P,client_id=8),R,G,**STATE)
    assert allowed(P,R,(Grant(1,group_id=3),),**STATE)


@pytest.mark.parametrize('change',[{'node_id':2},{'revision':3},{'applied_revision':1},
    {'lease_deadline':100},{'agent_connected':False},{'revision':0,'applied_revision':0}])
def test_fail_closed(change):
    assert not allowed(P,R,G,**(STATE|change))


@pytest.mark.parametrize('kind',['awg','mtproto','hysteria2','unknown'])
def test_unverified_protocol_denied(kind):
    assert not allowed(replace(P,profile_kind=kind),R,G,**STATE)


@pytest.mark.parametrize('change',[{'email':''},{'inbound_tag':''},{'active':False}])
def test_missing_identity_denied(change):
    assert not allowed(replace(P,**change),R,G,**STATE)


@pytest.mark.parametrize('address',['127.0.0.1','::1','169.254.169.254','8.8.8.8','localhost','fe80::1','192.168.1.255','::ffff:192.168.1.20'])
def test_destination_validation(address):
    with pytest.raises(ValueError):replace(R,address=address)


def test_no_udp_or_wildcard():
    with pytest.raises(ValueError):replace(R,protocol='udp')
    with pytest.raises(ValueError):replace(R,domain='*.example.com')
    with pytest.raises(ValueError):Grant(1)


def test_rules_order_and_exact_binding():
    args=dict(node_id=1,revision=2,applied_revision=2,lease_deadline=110,now=100,connected_agents=frozenset({1}))
    rules=compile_rules((R,),(P,),G,**args)
    assert rules[0]['user']==[P.email] and rules[0]['inboundTag']==[P.inbound_tag]
    assert rules[0]['domain']==['full:ha.example.com'] and rules[0]['port']=='8123'
    assert rules[1]['outboundTag']=='block' and 'user' not in rules[1]
    assert 'fc00::/7' in rules[2]['ip']
    expired=compile_rules((R,),(P,),G,**(args|{'now':111}))
    assert all(r['outboundTag']=='block' for r in expired)
    with pytest.raises(ValueError):compile_rules((R,),(P,P),G,**args)
