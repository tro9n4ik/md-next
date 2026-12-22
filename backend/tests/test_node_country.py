from types import SimpleNamespace
from unittest.mock import patch
import pytest
from app.services.watchdog import WatchdogService


@pytest.mark.asyncio
async def test_country_only_uses_local_geoip_and_caches():
    service=WatchdogService()
    node=SimpleNamespace(id=7,host='192.0.2.1',country_code=None,is_active=True,status='healthy')
    with patch('app.services.node_monitor.location',return_value={'country':'DE'}) as lookup, patch('httpx.AsyncClient') as client:
        await service._update_country(node)
        await service._update_country(node)
        lookup.assert_called_once_with(node.host)
        client.assert_not_called()
    assert node.country_code=='DE' and node.is_active and node.status=='healthy'


@pytest.mark.asyncio
async def test_country_failure_keeps_existing_country_and_health():
    service=WatchdogService()
    node=SimpleNamespace(id=7,host='192.0.2.1',country_code='DE',is_active=True,status='healthy')
    with patch('app.services.node_monitor.location',side_effect=OSError):
        await service._update_country(node)
    assert node.country_code=='DE' and node.is_active and node.status=='healthy'
