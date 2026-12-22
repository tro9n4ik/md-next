"""Опциональная политика выбора общего выхода. Время в UTC."""
import datetime as dt
import time

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, func
from app.models.node import Node
from app.models.operations import NodeMetric
from app.services.node_monitor import read


class Window(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    end: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    node_id: int = Field(gt=0)

    def contains(self, clock):
        if self.start < self.end:
            return self.start <= clock < self.end
        return clock >= self.start or clock < self.end


class Policy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    recover_warp: bool = False
    preflight: bool = False
    smart: bool = False
    warp_ids: list[int] = Field(default_factory=list,max_length=100)
    capacity: dict[int,int] = Field(default_factory=dict,max_length=100)
    schedule: list[Window] = Field(default_factory=list,max_length=24)

    @model_validator(mode='after')
    def validate_policy(self):
        if len(set(self.warp_ids))!=len(self.warp_ids) or any(x<1 or x>1000000 for x in self.capacity.values()):
            raise ValueError('Проверьте список нод и скорость каналов')
        for index,w in enumerate(self.schedule):
            if w.start==w.end or any(r.contains(w.start) or w.contains(r.start) for r in self.schedule[:index]):
                raise ValueError('Интервалы должны иметь разное начало и конец и не пересекаться')
        return self


def score(node, metrics):
    # Один процент потерь равен 10 мс, загрузка 100% добавляет 100 мс.
    loss,load = metrics.get(node.id,(None,None))
    return max(node.ping_ms or 0,1) + 10*(loss or 0) + (load or 0)


async def choose(db,watchdog,selected,settings):
    cfg = await read(db,'policy',{})
    if not (cfg.get('smart') or cfg.get('schedule')):
        return None
    policy = Policy.model_validate(cfg)
    nodes = (await db.scalars(select(Node).where(Node.is_enabled.is_(True),
        Node.is_active.is_(True),Node.status=='healthy').order_by(Node.priority,Node.id))).all()
    current = next((n for n in nodes if selected and selected.id==n.id),None)
    stable = [n for n in nodes if watchdog.consecutive_successes.get(n.id,0)>=settings['failback_stable_checks']]
    clock = dt.datetime.now(dt.timezone.utc).strftime('%H:%M')
    window = next((w for w in policy.schedule if w.contains(clock)),None)
    if window:
        target = next((n for n in stable if n.id==window.node_id),None)
        if target:
            return target,'schedule'
        if current:
            return current,'schedule'
    if not policy.smart:
        # После окончания окна возвращаемся к первому доступному приоритету.
        if current and nodes and nodes[0] in stable and time.monotonic()-watchdog.last_switch_time>=settings['cooldown_s']:
            return nodes[0],'failback'
        return (current,'schedule') if current else None
    if not stable:
        return (current,'quality') if current else None
    rows = (await db.execute(select(NodeMetric.node_id,func.avg(NodeMetric.loss_pct),func.avg(NodeMetric.load_pct))
        .where(NodeMetric.minute>=int(time.time()//60)-10).group_by(NodeMetric.node_id))).all()
    metrics = {k:(loss,load) for k,loss,load in rows}
    # Отсутствие измерения не даёт преимуществ при сравнении каналов.
    compared = stable + ([current] if current else [])
    loss_known = all(metrics.get(n.id,(None,None))[0] is not None for n in compared)
    load_known = all(metrics.get(n.id,(None,None))[1] is not None for n in compared)
    metrics = {k:(loss if loss_known else None, load if load_known else None)
               for k,(loss,load) in metrics.items()}
    best = min(stable,key=lambda n:score(n,metrics))
    if current and (time.monotonic()-watchdog.last_switch_time < max(60,settings['cooldown_s'])
                    or score(best,metrics) >= score(current,metrics)*0.8):
        return current,'quality'
    return best,'quality'
