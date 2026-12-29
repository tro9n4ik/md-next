import json
import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from pydantic import BaseModel

from app.api.auth import require_admin
from app.db.database import get_db
from app.models.node import Node
from app.models.setting import Setting
from app.services.service_routes import KEY, SERVICES, decode_routes, service_rules
from app.models.routing import RoutingRule
from app.schemas.routing import RoutingRuleCreate, RoutingRuleResponse
from app.services.client_service import ClientService
from app.services.routing_rules import validate_rule_value

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/routing", tags=["Правила маршрутизации"], dependencies=[Depends(require_admin)])


@router.get("/rules", response_model=List[RoutingRuleResponse])
async def get_routing_rules(db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(RoutingRule).order_by(RoutingRule.id))).scalars().all()


@router.post("/rules", response_model=RoutingRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_routing_rule(rule_data: RoutingRuleCreate, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    async with _route_lock:
        await _validate_rule(rule_data, db)
        rule = RoutingRule(**rule_data.model_dump())
        db.add(rule)
        await db.commit()
        await db.refresh(rule)
        return rule


async def _validate_rule(rule_data: RoutingRuleCreate, db: AsyncSession):
    try:
        validate_rule_value(rule_data.domain_or_ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if rule_data.action not in ("proxy", "direct", "block", "warp"):
        raise HTTPException(status_code=400, detail="Допустимые действия: через ноду, напрямую, блокировать или через WARP")
    if rule_data.action == "proxy":
        if not rule_data.target_node_id:
            raise HTTPException(status_code=400, detail="Для действия «через ноду» выберите целевую ноду")
        node = (await db.execute(select(Node).where(Node.id == rule_data.target_node_id))).scalar_one_or_none()
        if not node:
            raise HTTPException(status_code=404, detail=f"Нода с ID {rule_data.target_node_id} не найдена")
        if not getattr(node, "is_enabled", True):
            raise HTTPException(status_code=400, detail=f"Нода «{node.name}» отключена")
    else:
        rule_data.target_node_id = None


async def _get_rule(db: AsyncSession, rule_id: int) -> RoutingRule:
    rule = await db.get(RoutingRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    return rule


class RuleState(BaseModel):
    is_active: bool


@router.put("/rules/{rule_id}", response_model=RoutingRuleResponse)
async def update_routing_rule(rule_id: int, data: RoutingRuleCreate, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    async with _route_lock:
        rule = await _get_rule(db, rule_id)
        await _validate_rule(data, db)
        for key, value in data.model_dump(exclude={"is_active"}).items():
            setattr(rule, key, value)
        await db.commit()
        await db.refresh(rule)
        return rule


@router.patch("/rules/{rule_id}", response_model=RoutingRuleResponse)
async def set_rule_state(rule_id: int, data: RuleState, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    async with _route_lock:
        rule = await _get_rule(db, rule_id)
        if data.is_active:
            await _validate_rule(RoutingRuleCreate.model_validate(rule, from_attributes=True), db)
        rule.is_active = data.is_active
        await db.commit()
        await db.refresh(rule)
        return rule


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_routing_rule(rule_id: int, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    async with _route_lock:
        await db.delete(await _get_rule(db, rule_id))
        await db.commit()


@router.post("/apply")
async def apply_routing_rules(db: AsyncSession = Depends(get_db)):
    success, message = await ClientService.sync_xray_clients(db)
    if not success:
        code = 400 if any(token in message.lower() for token in ("geosite.dat", "geoip.dat", "warp")) else 502
        logger.error("Не удалось применить маршрутизацию Xray основного сервера: %s", message)
        raise HTTPException(status_code=code, detail=f"Не удалось применить правила маршрутизации: {message}")
    return {"success": True, "message": "Правила маршрутизации применены к Xray основного сервера"}


async def _services(db):
    from app.services.service_routes import YOUTUBE_KEY
    preference = await db.get(Setting, YOUTUBE_KEY)
    row = await db.get(Setting, KEY)
    usage = await db.get(Setting, "warp.usage")
    from app.services.warp import WarpService
    target = await WarpService.target(db)
    return {
        "youtube_ru": json.loads(preference.value) if preference else None,
        "routes": decode_routes(row.value) if row else {},
        "warp": bool(usage and usage.value != "off" and target["node_id"]),
        "services": [{"key": key, "title": title, "domains": domains}
                     for key, (title, domains) in SERVICES.items()],
    }


@router.get("/services")
async def get_service_routes(db: AsyncSession = Depends(get_db)):
    return await _services(db)


class ServiceChange(BaseModel):
    # Передаю только изменённые назначения. auto снимает закрепление.
    changes: dict[str, str]
    previous: dict[str, str]


@router.put("/services")
async def update_service_routes(data: ServiceChange, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    if not data.changes or not data.changes.keys() <= SERVICES.keys():
        raise HTTPException(422, "Неизвестный сервис")
    async with _route_lock:
        state = await _services(db)
        if "youtube" in data.changes and state["youtube_ru"] is not None:
            raise HTTPException(409, "Сначала выключите предпочтение РФ в WARP.")
        routes = state["routes"]
        if routes != data.previous:
            raise HTTPException(409, "Назначения уже изменились. Обновите страницу.")
        nodes = {n.id: n for n in (await db.scalars(select(Node))).all()}
        for key, target in data.changes.items():
            if target == "auto":
                routes.pop(key, None)
                continue
            valid = {"direct", "warp"} | {f"node-{i}" for i in nodes}
            if target not in valid or service_rules({key: target}, nodes, state["warp"])[0]["outboundTag"] == "block":
                raise HTTPException(422, "Выбранный узел или WARP недоступен")
            routes[key] = target
        await db.merge(Setting(key=KEY, value=json.dumps(routes)))
        await db.flush()
        success, _ = await ClientService.sync_xray_clients(db)
        if not success:
            await db.rollback()
            raise HTTPException(502, "Не удалось применить маршруты сервисов")
        await db.commit()
        return state
