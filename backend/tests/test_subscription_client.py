import base64
from urllib.parse import parse_qs, urlsplit
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from app.main import app
from app.models.client import Client, ClientProfile
from app.models.setting import Setting
from app.services.subscription_client import detect_client, adapt_links
from conftest import TestingSessionLocal


@pytest.mark.parametrize('agent,family',[
    ('Karing/1.2.26.2934 platform/android;mihomo/1.19.28;HiddifyNext','karing'),
    ('Happ/Android','happ'),('happ/2.0','happ'),('HiddifyNext/3.0','hiddify'),
    ('v2rayNG/1.9','v2rayng'),('Shadowrocket/2.2','shadowrocket'),
    ('Mozilla/5.0 Chrome/120 Karing/1.0','unknown'),('','unknown'),
    ('notkaring/1.0','unknown'),('curl/8.0','unknown'),
])
def test_detection_uses_product_not_compatibility_tokens(agent,family):
    assert detect_client(agent).family==family


def test_karing_selection_never_creates_permissions_or_empty_subscription():
    reality='vless://key@vpn.example:443?security=reality&type=tcp#original'
    tls='vless://other@vpn.example:443?security=tls&type=xhttp&path=%2Fvpn#tls'
    karing=detect_client('Karing/1.2.26.2934')
    assert karing.version=='1.2.26.2934'
    assert adapt_links([reality],karing)==[reality]
    assert adapt_links([],karing)==[]
    assert adapt_links([reality,tls],karing)==[tls]
    for agent in ('Happ/Android','curl/8',''):
        assert adapt_links([reality,tls],detect_client(agent))==[reality,tls]


@pytest.mark.asyncio
async def test_user_agent_adaptation_respects_profile_and_account_permissions(auth_headers):
    async with TestingSessionLocal() as db:
        c=Client(name='Client detection',phone='',email='',sub_token='client-detection-test')
        db.add(c);await db.flush();cid=c.id
        db.add_all([ClientProfile(client_id=cid,kind='vless_reality_tcp',uuid='11111111-1111-4111-8111-111111111111',is_enabled=True),
                    ClientProfile(client_id=cid,kind='vless_xhttp_tls',uuid='22222222-2222-4222-8222-222222222222',is_enabled=True),
                    Setting(key='profiles.enabled.vless_xhttp_tls',value='true'),
                    Setting(key='profiles.path.vless_xhttp_tls',value='/vpn')]);await db.commit()
    def links(response):
        assert response.status_code==200
        assert 'User-Agent' in response.headers['vary']
        return base64.b64decode(response.content).decode().splitlines()
    url='/api/v1/sub/client-detection-test?format=raw'
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as http:
        agent={'User-Agent':'Karing/1.2.26.2934 platform/android;mihomo/1.19.28;HiddifyNext','Accept':'text/html'}
        selected=links(await http.get(url,headers=agent))
        assert len(selected)==1 and parse_qs(urlsplit(selected[0]).query)['security']==['tls']
        assert len(links(await http.get(url,headers={'User-Agent':'curl/8'})))==2
        happ=links(await http.get(url,headers={'User-Agent':'Happ/Android'}))
        assert len(happ)==3 and happ[0].startswith('happ://routing/')
        async with TestingSessionLocal() as db:
            profile=await db.scalar(select(ClientProfile).where(ClientProfile.client_id==cid,ClientProfile.kind=='vless_xhttp_tls'))
            profile.is_enabled=False;await db.commit()
        selected=links(await http.get(url,headers=agent))
        assert len(selected)==1 and 'security=reality' in selected[0]
        async with TestingSessionLocal() as db:
            owner=await db.get(Client,cid);owner.is_active=False;await db.commit()
        assert links(await http.get(url,headers=agent))==[]
