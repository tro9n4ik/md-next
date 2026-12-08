import datetime as dt
import pytest
from fastapi import HTTPException
from app.db.database import AsyncSessionLocal
from app.models.traffic import TrafficSample
from app.models.client import Client
from app.services.traffic_history import record_client_traffic,traffic_summary

UTC=dt.timezone.utc

@pytest.mark.asyncio
async def test_client_server_separation_and_local_midnight():
    now=dt.datetime(2026,12,8,2,tzinfo=UTC)
    async with AsyncSessionLocal() as db:
        db.add(Client(name='Owner',phone='',email='',traffic_total=123456))
        db.add_all([TrafficSample(timestamp=now-dt.timedelta(hours=8),rx_bytes=100,tx_bytes=100),TrafficSample(timestamp=now-dt.timedelta(hours=1),rx_bytes=50,tx_bytes=50),TrafficSample(timestamp=now+dt.timedelta(days=1),rx_bytes=999,tx_bytes=999)])
        await record_client_traffic(db,now-dt.timedelta(hours=8),10,20)
        await record_client_traffic(db,now-dt.timedelta(hours=1),1,2)
        await db.commit()
        local=await traffic_summary(db,'Asia/Krasnoyarsk',now)
        utc=await traffic_summary(db,'UTC',now)
        assert local['today']['total']==300 and utc['today']['total']==100
        assert local['clients']['today']['total']==33 and utc['clients']['today']['total']==3
        assert local['clients']['recorded_total']==123456
        assert local['clients']['partial_30_days'] and local['clients']['partial_today']
        assert local['clients']['history_since']==(now-dt.timedelta(hours=8)).isoformat()
        with pytest.raises(HTTPException):await traffic_summary(db,'Invalid/Zone',now)

@pytest.mark.asyncio
async def test_no_fake_history_and_thirty_day_window():
    now=dt.datetime(2026,12,8,2,tzinfo=UTC)
    async with AsyncSessionLocal() as db:
        summary=await traffic_summary(db,'UTC',now)
        assert summary['clients']['history_since'] is None and summary['clients']['partial_30_days']
        await record_client_traffic(db,now-dt.timedelta(days=31),500,600)
        await record_client_traffic(db,now-dt.timedelta(days=1),4,5)
        await db.commit()
        summary=await traffic_summary(db,'UTC',now)
        assert summary['clients']['last_30_days']['total']==9 and not summary['clients']['partial_30_days']
