"""Настройки мониторинга и диагностика только для администратора."""
import asyncio
import json
import time
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, func
from app.api.auth import require_admin
from app.db.database import get_db
from app.models.event import Event
from app.models.setting import Setting
from app.models.node import Node
from app.models.operations import NodeMetric, NodeSample
from app.services.cluster import get_failover_settings
from app.services.crypto import encrypt_secret
from app.services.node_policy import Policy
from app.services import node_speed
from app.services.node_monitor import read, write, location, warp_check, egress, packet_loss
from app.services.node_uplink import get_uplink_port
from app.services.watchdog import WatchdogService

router = APIRouter(prefix='/api/v1/node-insights',dependencies=[Depends(require_admin)])
diagnostics_lock = asyncio.Lock()


class SpeedSchedule(BaseModel):
    hour: int | None = Field(ge=0, le=23, strict=True)


@router.get('/speed')
async def speed_status(db=Depends(get_db)):
    ids = await node_speed.enabled_ids(db)
    keys = {f'ops.speed.{i}': i for i in ids}
    rows = await db.scalars(select(Setting).where(Setting.key.in_(keys)))
    history = {keys[row.key]: json.loads(row.value) for row in rows}
    return {'hour': await read(db, 'speed_hour'), 'pending': list(node_speed.pending),
            'history': history}


@router.put('/speed')
async def speed_schedule(plan: SpeedSchedule, db=Depends(get_db)):
    await write(db, 'speed_hour', plan.hour)
    await db.commit()
    return plan


@router.post('/speed', status_code=202)
async def speed_start(tasks: BackgroundTasks, node_id: int | None = Query(None, gt=0), db=Depends(get_db)):
    async with node_speed.lock:
        if node_speed.pending:
            raise HTTPException(409, 'Дождитесь окончания замера')
        ids = await node_speed.enabled_ids(db)
        if not ids or (node_id is not None and node_id not in ids):
            raise HTTPException(404, 'Нет доступных узлов для замера')
        node_speed.pending.extend(ids if node_id is None else [node_id])
        tasks.add_task(node_speed.run_batch)
        return {'pending': list(node_speed.pending)}


class BackupPlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    hour: int = Field(ge=0,le=23)
    keep: int = Field(ge=1,le=90)
    password: SecretStr | None = Field(default=None,min_length=12,max_length=256)


@router.get('')
async def overview(db=Depends(get_db)):
    policy = Policy.model_validate(await read(db,'policy',{}))
    nodes = (await db.scalars(select(Node).order_by(Node.priority,Node.id))).all()
    ids = {n.id for n in nodes}
    policy.warp_ids = [i for i in policy.warp_ids if i in ids]
    policy.capacity = {i:v for i,v in policy.capacity.items() if i in ids}
    cfg = await read(db,'backup.config',{})
    events = (await db.scalars(select(Event).where(Event.category=='cluster')
        .order_by(Event.ts.desc(),Event.id.desc()).limit(100))).all()
    changes = []
    for event in events:
        meta = event.meta or {}
        if 'previous_node_id' in meta or 'from_node_id' in meta:
            before = meta.get('previous_node_id',meta.get('from_node_id'))
            if before!=meta.get('node_id'):
                changes.append(dict(at=event.ts,previous=before,target=meta.get('node_id'),
                                    reason=meta.get('reason','manual')))
    geo = await asyncio.to_thread(lambda: {n.id:location(n.host) for n in nodes})
    return dict(policy=policy,mode=(await get_failover_settings(db))['mode'],changes=changes[:30],
                nodes=[dict(id=n.id,name=n.name,
                            probe=await db.scalar(select(NodeSample.reason).where(NodeSample.node_id == n.id)
                                                  .order_by(NodeSample.ts.desc()).limit(1)) if n.is_enabled else None,geo=geo[n.id],country=n.country_code,
                            warp=await read(db,f'runtime.warp.{n.id}') if n.id in policy.warp_ids else (await read(db,f'runtime.recovery.{n.id}') if policy.recover_warp and n.is_active else None)) for n in nodes],
                backup=dict(enabled=cfg.get('enabled',False),hour=cfg.get('hour',3),
                            keep=cfg.get('keep',7),last=await read(db,'backup.last')))


@router.put('/policy')
async def save_policy(policy:Policy,db=Depends(get_db)):
    ids = set(await db.scalars(select(Node.id)))
    if (set(policy.warp_ids)|set(policy.capacity)|{w.node_id for w in policy.schedule})-ids:
        raise HTTPException(422,'Выберите существующие узлы')
    await write(db,'policy',policy.model_dump(mode='json'))
    await db.commit()
    return policy


@router.put('/backup')
async def save_backup(plan:BackupPlan,db=Depends(get_db)):
    from app.api.operations import restore_lock
    async with restore_lock:
        value = plan.model_dump(exclude={'password'})
        if plan.enabled:
            key = (await read(db,'backup.config',{})).get('key')
            if plan.password:
                key = encrypt_secret(plan.password.get_secret_value())
            if not key:
                raise HTTPException(422,'Укажите пароль резервных копий')
            value['key'] = key
        await write(db,'backup.config',value)
        await db.commit()
    return {'ok':True}


@router.get('/{node_id}/metrics')
async def metrics(node_id:int,hours:int=Query(24),db=Depends(get_db)):
    if hours not in (24,168,720):
        raise HTTPException(422,'Выберите сутки, неделю или 30 дней')
    width = {24:15,168:60,720:360}[hours]
    end = int(time.time()//60)
    start = end-hours*60+1
    m = NodeMetric
    bucket = (m.minute-start)//width
    rows = (await db.execute(select(bucket,func.sum(m.up),func.sum(m.down),
        func.avg(m.load_pct),func.avg(m.loss_pct),func.sum(m.seconds).filter(m.up.is_not(None)),
        func.avg(m.warp)).where(m.node_id==node_id,m.minute.between(start,end))
        .group_by(bucket).order_by(bucket))).all()
    data = {i:dict(up=up,down=down,load=load,loss=loss,seconds=seconds,warp=warp)
            for i,up,down,load,loss,seconds,warp in rows}
    return [dict(at=(start+i*width)*60,**data.get(i,{})) for i in range(hours*60//width)]


@router.post('/{node_id}/check')
async def check(node_id:int,db=Depends(get_db)):
    if diagnostics_lock.locked():
        raise HTTPException(409,'Дождитесь окончания диагностики')
    async with diagnostics_lock:
        node = await db.get(Node,node_id)
        if not node or not node.is_enabled:
            raise HTTPException(409,'Узел удалён или выключен')
        service = WatchdogService()
        service._uplink_port = await get_uplink_port(db)
        if node.protocol in ("hysteria", "awg-vless"):
            result = await egress(db, node)
            connected, latency = result or (False, 0)
        else:
            connected, latency = await service._check_node_ping(node.host,node.port)
            result = await egress(db,node) if connected else None
        warp = await warp_check(db,node) if connected else None
        return dict(node_id=node.id,connected=connected,latency=latency,egress=result,warp=warp,
                    loss=await packet_loss(node.host),at=int(time.time()))
