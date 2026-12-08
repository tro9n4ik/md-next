import datetime as dt
from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
from fastapi import HTTPException
from sqlalchemy import select,func,delete
from app.models.traffic import TrafficSample,ClientTrafficSample
from app.models.client import Client
from app.models.setting import Setting

UTC=dt.timezone.utc
HISTORY_KEY='traffic.clients.history_since'

async def record_client_traffic(session,now,upload,download):
    if await session.get(Setting,HISTORY_KEY) is None:
        session.add(Setting(key=HISTORY_KEY,value=now.isoformat()))
    session.add(ClientTrafficSample(timestamp=now,upload_bytes=max(0,upload),download_bytes=max(0,download)))
    await session.execute(delete(ClientTrafficSample).where(ClientTrafficSample.timestamp<now-dt.timedelta(days=400)))

async def traffic_summary(db,timezone='UTC',now=None):
    try:zone=ZoneInfo(timezone)
    except (ZoneInfoNotFoundError,ValueError):raise HTTPException(422,'Неизвестный часовой пояс') from None
    now=now or dt.datetime.now(UTC)
    midnight=now.astimezone(zone).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(UTC)
    start_30=now-dt.timedelta(days=30)
    async def totals(model,up,down,since=None):
        query=select(func.coalesce(func.sum(up),0),func.coalesce(func.sum(down),0)).where(model.timestamp<=now)
        if since is not None:query=query.where(model.timestamp>=since)
        a,b=(await db.execute(query)).one()
        return int(a),int(b)
    def server_value(pair):return {'rx':pair[0],'tx':pair[1],'total':sum(pair)}
    def client_value(pair):return {'upload':pair[0],'download':pair[1],'total':sum(pair)}
    result={name:server_value(await totals(TrafficSample,TrafficSample.rx_bytes,TrafficSample.tx_bytes,since))
            for name,since in (('today',midnight),('last_30_days',start_30),('all_time',None))}
    setting=await db.get(Setting,HISTORY_KEY);since=None
    if setting:
        try:
            parsed=dt.datetime.fromisoformat(setting.value)
            since=parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
        except ValueError:pass
    recorded=int((await db.execute(select(func.coalesce(func.sum(Client.traffic_total),0)))).scalar_one())
    result['clients']={'today':client_value(await totals(ClientTrafficSample,ClientTrafficSample.upload_bytes,ClientTrafficSample.download_bytes,midnight)),
                       'last_30_days':client_value(await totals(ClientTrafficSample,ClientTrafficSample.upload_bytes,ClientTrafficSample.download_bytes,start_30)),
                       'recorded_total':recorded,'history_since':since.isoformat() if since else None,
                       'partial_today':since is None or since>midnight,'partial_30_days':since is None or since>start_30}
    result['timezone']=timezone;result['today_start']=midnight.isoformat();result['period_end']=now.isoformat()
    return result
