import datetime as dt
import time
from unittest.mock import patch, AsyncMock

import pytest
from app.models.client import Client
from app.models.node import Node
from app.models.setting import Setting
from app.services import node_monitor as monitor
from app.services.client_devices import remember_device, recent_devices
from app.services.traffic_history import record_client_traffic, traffic_series
from conftest import TestingSessionLocal


@pytest.mark.asyncio
async def test_calendar_boundaries():
    now = dt.datetime(2026, 5, 31, 18, tzinfo=dt.timezone.utc)
    async with TestingSessionLocal() as db:
        await record_client_traffic(db, now - dt.timedelta(hours=2), 1, 2)
        await record_client_traffic(db, now - dt.timedelta(hours=1), 3, 4)
        await record_client_traffic(db, now + dt.timedelta(seconds=1), 100, 100)
        await db.commit()
        for period in ('day', 'week', 'month'):
            points = await traffic_series(db, 'Asia/Krasnoyarsk', period, now)
            assert points[-1] == {'date': '2026-06-01', 'total': 7}
            assert points[-2]['total'] == 3 and points[-3]['total'] is None


@pytest.mark.asyncio
async def test_devices():
    async with TestingSessionLocal() as db:
        c = Client(name='Test', phone='', email='', sub_token='test-token')
        db.add(c)
        await db.commit()
        with patch('app.services.client_devices.location', return_value={'city':'Тест'}):
            for system in ['Android', 'Android', 'iOS']:
                await remember_device(db, c, 'happ', 'Happ/1 '+system, '192.0.2.1')
        devices = await recent_devices(db, c)
        assert len(devices) == 2 and devices[0]['city'] == 'Тест'
        assert '192.0.2.1' not in str(devices)
        c.sub_token = 'new'
        assert not await recent_devices(db, c)


@pytest.mark.asyncio
async def test_recover_only_with_working_exit_and_cooldown():
    async with TestingSessionLocal() as db:
        n = Node(name='Тест', host='192.0.2.1', port=443, protocol='vless', secret='test',
                 status='healthy', is_enabled=True, is_active=True)
        db.add(n)
        await db.flush()
        db.add_all([Setting(key='active_node_id', value=str(n.id)), Setting(key='warp.usage', value='rules')])
        await monitor.write(db, 'policy', {'recover_warp':True})
        await db.commit()
    with (patch.object(monitor, 'AsyncSessionLocal', TestingSessionLocal),
          patch.object(monitor, 'warp_check', AsyncMock(return_value={'ok':False})),
          patch.object(monitor, 'egress', AsyncMock(return_value=(False, 0))) as probe,
          patch.object(monitor.WarpService, 'control_node', AsyncMock()) as rotate,
          patch('app.services.events.log_event')):
        start = time.time()
        for i in range(8):
            if i == 3:
                probe.return_value = (True, 20)
            with patch('app.services.node_monitor.time.time', return_value=start+180*i):
                await monitor.recover_active_warp()
            assert rotate.await_count == int(i >= 3)


def test_networks_use_latest_public_address_without_storing_it():
    from app.services.client_devices import vpn_networks
    data = {'users': [{'email': 'c7-a@md-next', 'ips': [
        {'ip': '127.0.0.1', 'lastSeen': 999}, {'ip': '1.1.1.1', 'lastSeen': '991'}]},
        {'email': 'c7-b-node9@md-next', 'ips': [{'ip': '8.8.8.8', 'lastSeen': 995}]},
        {'email': 'c8-b@md-next', 'ips': [{'ip': '1.1.1.1', 'lastSeen': 1}]}]}
    with patch('app.services.client_devices.location', return_value={'city':'Тест'}) as geo:
        assert vpn_networks(data, 1000) == {7: {'at': 995, 'city': 'Тест'}}
        geo.assert_called_once_with('8.8.8.8')
