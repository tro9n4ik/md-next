import datetime as dt
from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
from fastapi import HTTPException
from sqlalchemy import select,func,delete
from app.models.traffic import TrafficSample,ClientTrafficSample
from app.models.client import Client

UTC=dt.timezone.utc

async def record_client_traffic(session,now,upload,download):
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
    # History is not restored with logical configuration backups. Its own first
    # sample remains authoritative even after old settings are restored.
    first=(await db.execute(select(func.min(ClientTrafficSample.timestamp)).where(ClientTrafficSample.timestamp<=now))).scalar_one()
    since=first.replace(tzinfo=UTC) if first is not None and first.tzinfo is None else first
    recorded=int((await db.execute(select(func.coalesce(func.sum(Client.traffic_total),0)))).scalar_one())
    result['clients']={'today':client_value(await totals(ClientTrafficSample,ClientTrafficSample.upload_bytes,ClientTrafficSample.download_bytes,midnight)),
                       'last_30_days':client_value(await totals(ClientTrafficSample,ClientTrafficSample.upload_bytes,ClientTrafficSample.download_bytes,start_30)),
                       'recorded_total':recorded,'history_since':since.isoformat() if since else None,
                       'partial_today':since is None or since>midnight,'partial_30_days':since is None or since>start_30}
    result['timezone']=timezone;result['today_start']=midnight.isoformat();result['period_end']=now.isoformat()
    return result


async def traffic_series(db, timezone, period, now=None):
    """Границы календарных периодов считаем до перевода в UTC."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, 'Неизвестный часовой пояс') from None
    now = (now or dt.datetime.now(UTC)).astimezone(UTC)
    day = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'month':
        index = day.year * 12 + day.month - 1
        starts = [day.replace(year=i // 12, month=i % 12 + 1, day=1) for i in range(index - 11, index + 1)]
    elif period == 'week':
        monday = day - dt.timedelta(days=day.weekday())
        starts = [monday - dt.timedelta(weeks=i) for i in reversed(range(12))]
    else:
        starts = [day - dt.timedelta(days=i) for i in reversed(range(14))]
    sample = ClientTrafficSample
    points = []
    end = now + dt.timedelta(microseconds=1)
    for start in reversed(starts):
        lower = start.astimezone(UTC)
        total = await db.scalar(select(func.sum(sample.upload_bytes + sample.download_bytes))
                                .where(sample.timestamp >= lower, sample.timestamp < end))
        points.append(dict(date=start.date().isoformat(), total=total))
        end = lower
    return list(reversed(points))
