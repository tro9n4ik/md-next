import base64
import logging
import os
import uuid
import secrets
import time
import json
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, require_admin, require_subscription_issuer, require_subscription_deleter, require_subscription_pauser
from app.models.user import User
from app.db.database import get_db
from app.models.client import Client, ClientProfile, ClientGroup
from app.models.node import Node
from app.services.awg import AWGService
from app.services.client_service import ClientService
from app.services.crypto import decrypt_secret, encrypt_secret
from app.services.profiles import make_profile_data, get_profile_settings, create_profiles, enabled_profile_kinds, PROFILE_KINDS, PROFILE_LABELS
from app.services.cdn import make_cdn_link, cdn_access_allowed
from app.services.events import log_event
from app.models.setting import Setting
from app.services.subscription_routes import additional_links, primary_label, read_routes, setting_key, ROUTE_KINDS
from app.services.happ_routing import build_happ_routing_link
from app.services.subscription_client import detect_client, adapt_links
from app.services.adblock import enabled_for_client, ADS_DOMAIN
from app.services.routing_rules import validate_rule_value
from app.services.client_limits import access_allowed, expiry_for_period, limit_info, refresh_period, utc
from app.services.subscription_metadata import cdn_announcement
from app.services.client_activity import client_activity
from app.services.request_ip import request_ip

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/clients", tags=["Клиенты"], dependencies=[Depends(get_current_user)])
subscription_router = APIRouter(prefix="/api/v1/sub", tags=["Подписки"])
SUBSCRIPTION_REQUESTS: dict[str, list[float]] = {}
SUBSCRIPTION_LIMIT = 120
SUBSCRIPTION_WINDOW = 60


class ClientCreate(BaseModel):
    request_id: uuid.UUID | None = None
    name: str
    group_id: int | None = Field(default=None, gt=0)
    exit_node_id: int | None = Field(default=None, gt=0, le=2147483647, strict=True)
    phone: str | None = None
    email: str | None = None
    protocol: str | None = None
    subscription_period: Literal["week", "month", "year", "custom", "unlimited"] = "unlimited"
    expires_at: datetime | None = None
    monthly_traffic_limit: int = Field(default=0, ge=0, le=9007199254740991)
    cdn_monthly_traffic_limit: int = Field(default=0, ge=0, le=9007199254740991)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 64 or not value.isprintable():
            raise ValueError("Имя должно содержать от 1 до 64 символов")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str:
        value = (value or "").strip()
        if value and ("@" not in value or "." not in value.rsplit("@", 1)[-1]):
            raise ValueError("Некорректный формат email")
        return value


class ClientUpdate(BaseModel):
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    is_active: bool | None = None
    subscription_period: Literal["week", "month", "year", "custom", "unlimited"] | None = None
    expires_at: datetime | None = None
    monthly_traffic_limit: int | None = Field(default=None, ge=0, le=9007199254740991)
    cdn_monthly_traffic_limit: int | None = Field(default=None, ge=0, le=9007199254740991)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return ClientCreate.validate_name(value) if value is not None else None


class TrafficUpdate(BaseModel):
    bytes_used: int


class ClientStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)


class ClientGroupUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_id: int | None = Field(gt=0)


class ClientExitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: int | None = Field(gt=0, le=2147483647, strict=True)


class ClientSubscriptionRoutesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    node_ids: list[Annotated[int, Field(gt=0, le=2147483647, strict=True)]] = Field(max_length=50)


class ClientAccessUpdate(BaseModel):
    profiles: dict[str, bool] = Field(default_factory=dict)
    adblock_enabled: bool | None = None


async def _sync_protocols(db: AsyncSession) -> None:
    ok, message = await ClientService.sync_xray_clients(db)
    if not ok:
        raise RuntimeError(message)
    ok, message = await AWGService.sync_server_config(db)
    if not ok:
        raise RuntimeError(message)


def _client_sort_key(client: Client, sort: str, profiles: list[ClientProfile]):
    if sort == "status":
        return int(access_allowed(client))
    if sort == "protocol":
        return ",".join(sorted(p.kind for p in profiles if p.is_enabled))
    if sort == "created":
        return client.created_at.isoformat() if client.created_at else ""
    return client.name.casefold()


@router.get("")
async def get_clients(
    q: str = "", status_filter: Literal["all", "active", "disabled"] | None = None,
    sort: Literal["name", "status", "traffic", "protocol", "created", "online", "expiry"] = "created",
    order: Literal["asc", "desc"] = "desc", status: Literal["all", "active", "disabled"] | None = None,
    group_id: int | None = None,
    exit_node_id: int | None = Query(default=None, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_admin = current_user.role == "admin"
    if exit_node_id is not None and not is_admin:
        raise HTTPException(403, detail="Фильтр по выходу доступен только администратору")
    query = select(Client)
    if not is_admin and not current_user.view_all_clients:
        query = query.where(Client.created_by_id == current_user.id)
    if group_id is not None:
        query = query.where(Client.group_id.is_(None) if group_id == 0 else Client.group_id == group_id)
    if exit_node_id is not None:
        query = query.where(Client.exit_node_id.is_(None) if exit_node_id == 0 else Client.exit_node_id == exit_node_id)
    if q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(or_(Client.name.ilike(pattern), Client.phone.ilike(pattern), Client.email.ilike(pattern)))
    filter_status = status or status_filter or "all"
    clients = list((await db.execute(query)).scalars().all())
    now = datetime.now(timezone.utc)
    if filter_status != "all":
        clients = [client for client in clients if access_allowed(client, now) == (filter_status == "active")]
    profiles_result = await db.execute(select(ClientProfile).where(ClientProfile.client_id.in_([c.id for c in clients]))) if clients else None
    profiles_by_client: dict[int, list[ClientProfile]] = {}
    globally_enabled = await enabled_profile_kinds(db)
    for profile in profiles_result.scalars().all() if profiles_result else []:
        if profile.kind in globally_enabled:
            profiles_by_client.setdefault(profile.client_id, []).append(profile)
    if sort not in {"traffic", "online", "expiry"}:
        clients.sort(key=lambda c: _client_sort_key(c, sort, profiles_by_client.get(c.id, [])), reverse=order == "desc")
    groups = {group.id: group for group in (await db.execute(select(ClientGroup))).scalars().all()}
    routes = {}
    if is_admin and clients:
        from app.services.client_exit import client_exit_summary, common_exit

        nodes = {node.id: node for node in (await db.execute(select(Node))).scalars()}
        common = await common_exit(db, nodes)
        routes = {client.id: {"exit_route": client_exit_summary(client, nodes, common)} for client in clients}
    result = [
        {
            "id": c.id, "name": c.name, "phone": c.phone, "email": c.email,
            "group_id": c.group_id,
            **routes.get(c.id, {}),
            "group": {"id": groups[c.group_id].id, "name": groups[c.group_id].name, "color": groups[c.group_id].color} if c.group_id in groups else None,
            "last_seen_at": utc(c.last_seen_at).isoformat() if c.last_seen_at else None,
            "can_change_group": current_user.role == "admin" or (current_user.can_issue_subscriptions and c.created_by_id == current_user.id),
            "protocol": c.protocol, "traffic_used": c.traffic_total or c.traffic_used or 0,
            "traffic_total": c.traffic_total or c.traffic_used or 0, "traffic_limit": c.traffic_limit or 0,
            "traffic_up": sum(p.traffic_up or 0 for p in profiles_by_client.get(c.id, [])),
            "traffic_down": sum(p.traffic_down or 0 for p in profiles_by_client.get(c.id, [])),
            "is_active": c.is_active, "created_at": c.created_at,
            "can_delete": current_user.role == "admin" or (current_user.can_delete_subscriptions and c.created_by_id == current_user.id),
            "can_pause": current_user.role == "admin" or (current_user.can_pause_subscriptions and c.created_by_id == current_user.id),
            **limit_info(c, now),
            **client_activity(c.id, [p.kind for p in profiles_by_client.get(c.id, []) if p.is_enabled], access_allowed(c, now)),
            "profiles": [{"id": p.id, "kind": p.kind, "is_enabled": p.is_enabled} for p in profiles_by_client.get(c.id, [])],
        }
        for c in clients
    ]
    if is_admin and clients:
        from app.services.client_devices import connection_summary
        summaries = await connection_summary(db, clients)
        for row in result:
            row.update(summaries[row['id']])
    if sort == "traffic":
        # Берём тот же расход за текущий период, который виден в таблице.
        result.sort(key=lambda row: (row["monthly_traffic_used"], row["id"]), reverse=order == "desc")
    elif sort == "expiry":
        dated = [row for row in result if row["expires_at"] is not None]
        dated.sort(key=lambda row: (row["expires_at"], row["id"]), reverse=order == "desc")
        result = dated + [row for row in result if row["expires_at"] is None]
    elif sort == "online":
        activity_order = {"online": 0 if order == "desc" else 1,
                          "offline": 1 if order == "desc" else 0, "unknown": 2}
        result.sort(key=lambda row: (activity_order[row["connection_status"]], row["name"].casefold(), row["id"]))
    return result


@router.get("/exit-options", dependencies=[Depends(require_admin)])
async def get_exit_options(db: AsyncSession = Depends(get_db)):
    from app.services.client_exit import exit_options
    return await exit_options(db)


@router.get("/{client_id}/exit-route", dependencies=[Depends(require_admin)])
async def get_client_exit(client_id: int, db: AsyncSession = Depends(get_db)):
    from app.services.client_exit import exit_options, client_exit_summary
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(404, detail="Клиент не найден")
    options = await exit_options(db)
    nodes = {node.id: node for node in (await db.execute(select(Node))).scalars()}
    return {**options, "route": client_exit_summary(client, nodes, options["common"])}


@router.get("/{client_id}/subscription-routes", dependencies=[Depends(require_admin)])
async def get_subscription_routes(client_id: int, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(404, detail="Клиент не найден")
    from app.services.client_exit import exit_options, client_exit_summary
    options = await exit_options(db)
    nodes = {node.id: node for node in (await db.execute(select(Node))).scalars()}
    row = await db.get(Setting, setting_key(client_id))
    choices = read_routes({row.key: row.value} if row else {}, client_id)
    return {**choices, "nodes": options["nodes"], "route": client_exit_summary(client, nodes, options["common"])}


@router.put("/{client_id}/subscription-routes", dependencies=[Depends(require_admin)])
async def set_subscription_routes(client_id: int, data: ClientSubscriptionRoutesUpdate, db: AsyncSession = Depends(get_db)):
    from app.services.cluster import _route_lock
    async with _route_lock:
        client = await db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, detail="Клиент не найден")
        if len(set(data.node_ids)) != len(data.node_ids):
            raise HTTPException(422, detail="Каждую ноду можно выбрать только один раз")
        if data.enabled:
            if not data.node_ids:
                raise HTTPException(422, detail="Выберите хотя бы один дополнительный выход")
            if not ROUTE_KINDS.intersection(await enabled_profile_kinds(db)):
                raise HTTPException(422, detail="Для выбора стран включите VLESS или Hysteria 2 в настройках протоколов")
            for node_id in data.node_ids:
                await _validate_exit_node(db, node_id)
        value = json.dumps({"enabled": data.enabled, "node_ids": data.node_ids})
        row = await db.get(Setting, setting_key(client_id))
        if row and row.value == value:
            return await get_subscription_routes(client_id, db)
        try:
            if row:
                row.value = value
            else:
                db.add(Setting(key=setting_key(client_id), value=value))
            if data.enabled:
                await create_profiles(db, client)
            await _sync_protocols(db)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            await ClientService.restore_committed_configs(db)
            raise HTTPException(502, detail="Не удалось применить страны подписки; прежние настройки восстановлены") from exc
        log_event("info", "client", "Изменён выбор стран в подписке", {"client_id": client_id, "enabled": data.enabled, "node_ids": data.node_ids})
        return await get_subscription_routes(client_id, db)


async def _validate_exit_node(db, node_id):
    from app.services.client_exit import selectable
    if node_id is None:
        return
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, detail="Нода не найдена")
    if not selectable(node):
        raise HTTPException(422, detail="Нода выключена или не настроена. Выберите другой выход.")


@router.put("/{client_id}/exit-route")
async def set_client_exit(client_id: int, data: ClientExitUpdate, db: AsyncSession = Depends(get_db),
                          user: User = Depends(require_admin)):
    from app.services.cluster import _route_lock
    from app.services.client_exit import client_exit_summary, common_exit
    async with _route_lock:
        client = await db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, detail="Клиент не найден")
        await _validate_exit_node(db, data.node_id)
        previous = client.exit_node_id
        if previous != data.node_id:
            try:
                client.exit_node_id = data.node_id
                await db.flush()
                await _sync_protocols(db)
                await db.commit()
            except Exception as exc:
                await db.rollback()
                await ClientService.restore_committed_configs(db)
                logger.exception("Не удалось применить индивидуальный выход клиента %s", client_id)
                raise HTTPException(502, detail="Не удалось применить маршрут. Сохранено прежнее назначение; проверьте диагностику панели.") from exc
            log_event("info", "client", "Выход клиента изменён", {"client_id": client_id, "previous_node_id": previous,
                      "node_id": data.node_id, "actor_id": user.id})
        nodes = {node.id: node for node in (await db.execute(select(Node))).scalars()}
        return client_exit_summary(client, nodes, await common_exit(db, nodes))


def _creation_key(actor_id: int, request_id: uuid.UUID) -> str:
    return f"client.creation.{actor_id}.{request_id.hex}"


async def _created_client(db, key):
    record = await db.get(Setting, key)
    if record is None:
        return None
    data = json.loads(record.value)
    client = await db.get(Client, data["id"])
    # SQLite может повторно использовать номер удалённой записи.
    if not client or utc(client.created_at).isoformat() != data["created"]:
        raise HTTPException(409, "Созданный клиент уже удалён. Откройте новую форму.")
    return {"client": {"id": client.id}, "recovered": True}


@router.get("/creation/{request_id}")
async def creation_result(request_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                          current_user: User = Depends(require_subscription_issuer)):
    result = await _created_client(db, _creation_key(current_user.id, request_id))
    return result or {"client": None}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_client(client_data: ClientCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(require_subscription_issuer)):
    return await create_client_record(client_data, db, created_by_id=current_user.id, is_admin=current_user.role == "admin")


async def create_client_record(client_data: ClientCreate, db: AsyncSession, *, created_by_id: int | None = None, is_admin: bool = True, profile_access: dict[str, bool] | None = None):
    from app.services.cluster import _route_lock
    async with _route_lock:
        return await _create_client_record(client_data, db, created_by_id=created_by_id, is_admin=is_admin, profile_access=profile_access)


async def _create_client_record(client_data: ClientCreate, db: AsyncSession, *, created_by_id: int | None, is_admin: bool, profile_access: dict[str, bool] | None = None):
    """Shared transaction for the authenticated panel and administrator Telegram bot."""
    key = None
    if client_data.request_id and created_by_id is not None:
        key = _creation_key(created_by_id, client_data.request_id)
        existing = await _created_client(db, key)
        if existing:
            return existing
    if client_data.group_id is not None and await db.get(ClientGroup, client_data.group_id) is None:
        raise HTTPException(status_code=404, detail="Группа не найдена")
    if client_data.exit_node_id is not None and not is_admin:
        raise HTTPException(403, detail="Индивидуальный выход назначает администратор")
    await _validate_exit_node(db, client_data.exit_node_id)
    enabled = await enabled_profile_kinds(db)
    protocol_settings = await get_profile_settings(db)
    if profile_access is not None:
        if not is_admin:
            raise HTTPException(403, detail="Доступ к профилям назначает администратор")
        if set(profile_access) - {*PROFILE_KINDS, "cdn"} or any(type(value) is not bool for value in profile_access.values()):
            raise HTTPException(422, detail="Неизвестный профиль доступа")
        for kind, allowed in profile_access.items():
            available = kind in enabled if kind != "cdn" else "vless_xhttp_tls" in enabled and protocol_settings.get("cdn.enabled") == "true"
            if allowed and not available:
                raise HTTPException(409, detail="Выбранный профиль выключен в настройках панели")
    if client_data.protocol == "vless" and any(kind.startswith("vless_") for kind in enabled) and not all(protocol_settings.get(key) for key in ("protocol.reality.server_address", "protocol.reality.public_key", "protocol.reality.server_name")):
        raise HTTPException(status_code=503, detail="Сервер не настроен для создания VLESS-профилей")
    now = datetime.now(timezone.utc)
    try:
        expires = expiry_for_period(client_data.subscription_period, client_data.expires_at, now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    client = Client(name=client_data.name.strip(), phone=client_data.phone or "", email=client_data.email or "", protocol=None,
                    created_at=now, expires_at=expires, group_id=client_data.group_id, exit_node_id=client_data.exit_node_id, monthly_traffic_limit=client_data.monthly_traffic_limit,
                    cdn_monthly_traffic_limit=client_data.cdn_monthly_traffic_limit, traffic_period_start=now, created_by_id=created_by_id)
    db.add(client)
    try:
        await db.flush()
        if key:
            # Результат и клиент фиксируются одной транзакцией до ответа браузеру.
            db.add(Setting(key=key, value=json.dumps({"id": client.id, "created": utc(client.created_at).isoformat()})))
            await db.flush()
        profiles = await create_profiles(db, client)
        if profile_access is not None:
            for profile in profiles:
                if profile.kind in profile_access:
                    profile.is_enabled = profile_access[profile.kind]
            if "cdn" in profile_access:
                db.add(Setting(key=f"client.cdn.{client.id}", value="true" if profile_access["cdn"] else "false"))
        await _sync_protocols(db)
        settings = await get_profile_settings(db)
        legacy_link = next((make_profile_data(client, p, settings) for p in profiles if p.kind == "vless_reality_tcp" and p.is_enabled), None)
        legacy_conf = next((make_profile_data(client, p, settings) for p in profiles if p.kind == "awg" and p.is_enabled), None)
        legacy_protocol = client_data.protocol or ("vless" if legacy_link else "awg" if legacy_conf else None)
        await db.commit()
        log_event("info", "client", "Клиент создан", {"client_id": client.id, "name": client.name, "actor_id": created_by_id})
        return {
            "client": {"id": client.id, "name": client.name, "phone": client.phone, "email": client.email, "protocol": legacy_protocol, "group_id": client.group_id,
                       **limit_info(client),
                       "uuid": next((p.uuid for p in profiles if p.kind == "vless_reality_tcp"), None)},
            "profiles": [{"id": p.id, "kind": p.kind} for p in profiles],
            "link": legacy_link, "conf": legacy_conf,
        }
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        logger.exception("Не удалось создать клиента")
        detail = (str(exc) or exc.__class__.__name__) if is_admin else "Ошибка применения профилей; обратитесь к администратору"
        raise HTTPException(status_code=502, detail=f"Не удалось создать и применить профили клиента: {detail}") from exc


@router.put("/{client_id}/group")
async def assign_client_group(client_id: int, data: ClientGroupUpdate, db: AsyncSession = Depends(get_db), user: User = Depends(require_subscription_issuer)):
    client = await db.get(Client, client_id)
    if client is None or (user.role != "admin" and client.created_by_id != user.id):
        raise HTTPException(status_code=404, detail="Клиент не найден")
    if data.group_id is not None and await db.get(ClientGroup, data.group_id) is None:
        raise HTTPException(status_code=404, detail="Группа не найдена")
    client.group_id = data.group_id
    await db.commit()
    log_event("info", "client", "Группа клиента изменена", {"client_id": client_id, "group_id": data.group_id, "actor_id": user.id})
    return {"id": client_id, "group_id": client.group_id}


@router.get("/{client_id}/profiles")
async def read_client_profiles(client_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(require_subscription_issuer)):
    client = await db.get(Client, client_id)
    if client is None or (current_user.role != "admin" and not current_user.view_all_clients and client.created_by_id != current_user.id):
        raise HTTPException(status_code=404, detail="Клиент не найден")
    data = await get_client_profiles(client_id, db)
    if current_user.role == 'admin':
        from app.services.client_devices import recent_devices, last_network
        data["network"] = await last_network(db, client)
        data['devices'] = await recent_devices(db, client)
        data['last_seen_at'] = utc(client.last_seen_at).isoformat() if client.last_seen_at else None
    return data


async def get_client_profiles(client_id: int, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    result = await db.execute(select(ClientProfile).where(ClientProfile.client_id == client_id).order_by(ClientProfile.id))
    globally_enabled = await enabled_profile_kinds(db)
    settings = await get_profile_settings(db)
    profiles = result.scalars().all()
    tls = next((p for p in profiles if p.kind == "vless_xhttp_tls"), None)
    access = [{"kind": kind, "label": PROFILE_LABELS[kind],
               "is_enabled": any(p.kind == kind and p.is_enabled for p in profiles),
               "available": kind in globally_enabled} for kind in PROFILE_KINDS]
    cdn_available = "vless_xhttp_tls" in globally_enabled and settings.get("cdn.enabled") == "true"
    access.append({"kind": "cdn", "label": "Обход БС", "is_enabled": bool(tls and cdn_access_allowed(client, tls, settings)), "available": cdn_available})
    return {
        "client": {"id": client.id, "name": client.name, "is_active": client.is_active, **limit_info(client)},
        "profiles": [
            {"id": p.id, "kind": p.kind, "label": PROFILE_LABELS.get(p.kind, p.kind.replace("_", " ").upper()), "is_enabled": p.is_enabled,
             "data": make_profile_data(client, p, settings), "key_available": bool(decrypt_secret(p.private_key_enc or "")) if p.kind in {"awg", "mtproto"} else True}
            for p in profiles if p.kind in globally_enabled
        ] + ([{"id": tls.id, "kind": "cdn", "label": "Обход БС", "is_enabled": cdn_access_allowed(client, tls, settings),
                "data": make_cdn_link(client, tls, settings, preview=True), "key_available": True}] if tls and cdn_available else []),
        "access": access,
        "adblock_enabled": await enabled_for_client(db, client_id),
        "subscription_url": f"{os.getenv('PANEL_PUBLIC_URL', '').rstrip('/')}/sub/{client.sub_token}",
    }


@router.put("/{client_id}/access", dependencies=[Depends(require_admin)])
async def update_client_access(client_id: int, request: ClientAccessUpdate, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    if set(request.profiles) - {*PROFILE_KINDS, "cdn"}:
        raise HTTPException(status_code=422, detail="Неизвестный профиль доступа")
    if request.adblock_enabled:
        try:
            validate_rule_value(ADS_DOMAIN)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    kinds = await enabled_profile_kinds(db)
    settings = await get_profile_settings(db)
    for kind, enabled in request.profiles.items():
        if enabled and ((kind != "cdn" and kind not in kinds) or (kind == "cdn" and ("vless_xhttp_tls" not in kinds or settings.get("cdn.enabled") != "true"))):
            raise HTTPException(status_code=409, detail="Сначала включите выбранный профиль в настройках панели")
    try:
        if request.adblock_enabled is not None:
            key = f"client.adblock.{client_id}"
            row = await db.get(Setting, key)
            value = "true" if request.adblock_enabled else "false"
            if row: row.value = value
            else: db.add(Setting(key=key, value=value))
        await create_profiles(db, client)
        profiles = (await db.execute(select(ClientProfile).where(ClientProfile.client_id == client_id))).scalars().all()
        for profile in profiles:
            if profile.kind in request.profiles:
                profile.is_enabled = request.profiles[profile.kind]
        if "cdn" in request.profiles:
            key = f"client.cdn.{client_id}"
            row = await db.get(Setting, key)
            value = "true" if request.profiles["cdn"] else "false"
            if row: row.value = value
            else: db.add(Setting(key=key, value=value))
        await _sync_protocols(db)
        await db.commit()
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail="Не удалось применить доступ клиента; прежние настройки восстановлены") from exc
    log_event("info", "client", "Изменён доступ клиента к профилям подписки", {"client_id": client_id, "profiles": request.profiles, "adblock_enabled": request.adblock_enabled})
    return await get_client_profiles(client_id, db)


@router.put("/{client_id}/profiles/{profile_id}", dependencies=[Depends(require_admin)])
async def update_client_profile(client_id: int, profile_id: int, data: dict, db: AsyncSession = Depends(get_db)):
    profile = await db.get(ClientProfile, profile_id)
    if profile is None or profile.client_id != client_id:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    previous = profile.is_enabled
    profile.is_enabled = bool(data.get("is_enabled", previous))
    try:
        await _sync_protocols(db)
        await db.commit()
        log_event("info", "profile", "Профиль клиента включён" if profile.is_enabled else "Профиль клиента отключён", {"client_id": client_id, "profile_id": profile_id, "kind": profile.kind})
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail=f"Не удалось применить профиль: {exc}") from exc
    return {"id": profile.id, "is_enabled": profile.is_enabled}


@router.post("/{client_id}/profiles/{profile_id}/regenerate", dependencies=[Depends(require_admin)])
async def regenerate_profile(client_id: int, profile_id: int, db: AsyncSession = Depends(get_db)):
    profile = await db.get(ClientProfile, profile_id)
    if profile is None or profile.client_id != client_id:
        raise HTTPException(status_code=404, detail="Профиль не найден")
    if profile.kind.startswith("vless_"):
        profile.uuid = str(uuid.uuid4())
    elif profile.kind == "hysteria2":
        profile.auth = secrets.token_urlsafe(24)
    elif profile.kind == "mtproto":
        from app.services.mtproto import new_secret
        profile.private_key_enc = encrypt_secret(new_secret())
    elif profile.kind == "awg":
        private_key, profile.public_key = AWGService.generate_keypair()
        profile.private_key_enc = encrypt_secret(private_key)
    try:
        await _sync_protocols(db)
        await db.commit()
        log_event("info", "profile", "Профиль клиента перевыпущен", {"client_id": client_id, "profile_id": profile_id, "kind": profile.kind})
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail=f"Не удалось перевыпустить профиль: {exc}") from exc
    return {"status": "ok"}


@router.post("/{client_id}/sub/regenerate", dependencies=[Depends(require_admin)])
async def regenerate_subscription(client_id: int, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    client.sub_token = secrets.token_urlsafe(32)
    await db.commit()
    log_event("info", "client", "Ссылка подписки клиента перевыпущена", {"client_id": client_id})
    return {"subscription_url": f"{os.getenv('PANEL_PUBLIC_URL', '').rstrip('/')}/sub/{client.sub_token}"}


def wants_subscription_page(request: Request) -> bool:
    accepted = request.headers.get('accept', '').lower().split(',')
    html = False
    for item in accepted:
        parts = [p.strip() for p in item.split(';')]
        if parts[0] != 'text/html':
            continue
        try:
            html = float(next((p[2:] for p in parts[1:] if p.startswith('q=')), '1')) > 0
        except ValueError:
            continue
        if html:
            break
    if not html:
        return False
    agent = request.headers.get('user-agent', '').lower()
    if detect_client(agent).family != 'unknown':
        return False
    mode = request.headers.get('sec-fetch-mode', '').lower()
    if mode:
        return mode == 'navigate'
    # Older browsers may omit Fetch Metadata. Ambiguous HTTP clients receive raw.
    return agent.startswith('mozilla/') and any(browser in agent for browser in ('chrome/', 'firefox/', 'safari/', 'edg/'))


@subscription_router.api_route("/{token}/dns-query", methods=["GET", "POST"])
async def subscription_dns(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    from app.services.adguard_dns import read_query, resolve_query
    service = await db.get(Setting, "adguard.enabled")
    if not service or service.value != "true":
        raise HTTPException(503, detail="DNS-фильтр не подключён")
    client = (await db.execute(select(Client).where(Client.sub_token == token))).scalar_one_or_none()
    if client is None:
        raise HTTPException(404, detail="Подписка не найдена")
    if not access_allowed(client):
        raise HTTPException(403, detail="Подписка недоступна")
    wire = await read_query(request)
    result = await resolve_query(client.id, await enabled_for_client(db, client.id), wire)
    return Response(result, media_type="application/dns-message",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@subscription_router.get("/{token}", response_class=Response)
async def get_subscription(token: str, request: Request, format: Literal["raw", "page"] | None = None, db: AsyncSession = Depends(get_db)):
    now = time.time()
    ip = request_ip(request)
    attempts = [stamp for stamp in SUBSCRIPTION_REQUESTS.get(ip, []) if now - stamp < SUBSCRIPTION_WINDOW]
    if len(attempts) >= SUBSCRIPTION_LIMIT:
        raise HTTPException(status_code=429, detail="Слишком много запросов")
    attempts.append(now)
    SUBSCRIPTION_REQUESTS[ip] = attempts
    client = (await db.execute(select(Client).where(Client.sub_token == token))).scalar_one_or_none()
    if client is None:
        raise HTTPException(status_code=404, detail="Подписка не найдена")
    result = await db.execute(select(ClientProfile).where(ClientProfile.client_id == client.id))
    profiles = result.scalars().all()
    globally_enabled = await enabled_profile_kinds(db)
    settings = await get_profile_settings(db)
    links = []
    if access_allowed(client):
        main_label = await primary_label(db, client)
        for profile in profiles:
            if profile.kind not in globally_enabled:
                continue
            if profile.kind in {"awg", "mtproto"}:
                continue
            label = f"{main_label} {PROFILE_LABELS.get(profile.kind, profile.kind)}"
            link = make_profile_data(client, profile, settings, label=label) if profile.is_enabled else ""
            if link:
                links.append(link)
            cdn_link = make_cdn_link(client, profile, settings, label=f"{main_label} Обход БС")
            if cdn_link:
                links.append(cdn_link)
        links.extend(await additional_links(db, client, profiles, settings, globally_enabled))
    subscription_client = detect_client(request.headers.get("user-agent", ""))
    links = adapt_links(links, subscription_client)
    content = base64.b64encode("\n".join(links).encode("utf-8")).decode("ascii")
    dns_rows = (await db.execute(select(Setting).where(Setting.key.like("dns.%")))).scalars().all()
    happ_settings = {row.key: row.value for row in dns_rows}
    filtered = await enabled_for_client(db, client.id)
    adguard = await db.get(Setting, "adguard.enabled")
    public_dns_base = os.getenv("PANEL_PUBLIC_URL", "").rstrip("/")
    bootstrap = await db.get(Setting, "adguard.bootstrap_ip")
    dns_hosts = {}
    if filtered and adguard and adguard.value == "true" and public_dns_base.startswith("https://") and bootstrap:
        import ipaddress
        try:
            address = str(ipaddress.ip_address(bootstrap.value))
        except ValueError:
            address = ""
        if address:
            from urllib.parse import urlsplit
            dns_hosts[urlsplit(public_dns_base).hostname] = address
            for kind in ("remote", "domestic"):
                happ_settings[f"dns.{kind}_type"] = "DoH"
                happ_settings[f"dns.{kind}_domain"] = f"{public_dns_base}/api/v1/sub/{client.sub_token}/dns-query"
                # Android использует этот IP как DNS туннеля на порту 53.
                # Панель обслуживает DoH, её bootstrap хранится отдельно.
                happ_settings[f"dns.{kind}_ip"] = "1.1.1.1" if kind == "remote" else "8.8.8.8"
    happ_dns = build_happ_routing_link(happ_settings, adblock_enabled=filtered, dns_hosts=dns_hosts)
    # Happ also accepts the routing link in the decoded subscription body.
    # Keep other clients and empty/disabled subscriptions unchanged.
    if links and subscription_client.family == "happ":
        content = base64.b64encode("\n".join([happ_dns, *links]).encode("utf-8")).decode("ascii")
    totals = await db.execute(select(ClientProfile.traffic_up, ClientProfile.traffic_down).where(ClientProfile.client_id == client.id))
    usage = list(totals.all())
    upload = sum(up or 0 for up, _ in usage)
    download = sum(down or 0 for _, down in usage)
    limits = limit_info(client)
    # Старый суммарный лимит сохраняет прежнее поведение для существующих клиентов.
    total = client.traffic_limit or 0
    if client.monthly_traffic_limit:
        upload, download = limits["monthly_traffic_up"], limits["monthly_traffic_down"]
        total = limits["monthly_traffic_limit"]
    cdn_available = any(p.kind == "vless_xhttp_tls" and p.kind in globally_enabled
                        and settings.get("cdn.enabled") == "true" and cdn_access_allowed(client, p, settings)
                        for p in profiles)
    normal_available = any(p.kind not in {"awg", "mtproto"} and p.kind in globally_enabled and p.is_enabled for p in profiles)
    if cdn_available and not normal_available and not total:
        upload, download = limits["cdn_monthly_traffic_up"], limits["cdn_monthly_traffic_down"]
        total = limits["cdn_monthly_traffic_limit"]
    userinfo = f"upload={upload}; download={download}; total={total}"
    if client.expires_at:
        userinfo += f"; expire={int(utc(client.expires_at).timestamp())}"
    public_url = os.getenv("PANEL_PUBLIC_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    page_url = f"{public_url}/sub/{client.sub_token}?format=page"
    if format == "page" or (format != "raw" and wants_subscription_page(request)):
        from app.services.subscription_page import render_subscription_page, SUBSCRIPTION_CSP
        public_url = os.getenv("PANEL_PUBLIC_URL", "").rstrip("/")
        if not public_url:
            public_url = str(request.base_url).rstrip("/")
        return Response(render_subscription_page(client, profiles, settings, globally_enabled,
                        f"{public_url}/sub/{client.sub_token}?format=raw", upload + download, total),
                        media_type="text/html", headers={"Cache-Control": "no-store", "Vary": "Accept, User-Agent, Sec-Fetch-Mode",
                        "Content-Security-Policy": SUBSCRIPTION_CSP,
                        "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
                        "X-Content-Type-Options": "nosniff"})
    if links and subscription_client.family != 'unknown':
        from app.services.client_devices import remember_device
        await remember_device(db, client, subscription_client.family, request.headers.get('user-agent', ''), ip)
    return Response(content=content, media_type="text/plain", headers={
        "Cache-Control": "no-store", "Vary": "Accept, User-Agent, Sec-Fetch-Mode",
        "profile-title": "base64:" + base64.b64encode(settings.get("subscription.name", "MD-NEXT").encode("utf-8")).decode("ascii"),
        "Subscription-Userinfo": userinfo,
        "announce": cdn_announcement(limits, cdn_available),
        "profile-web-page-url": page_url,
        "profile-update-interval": "12",
        "routing": happ_dns,
        "routing-enable": "true",
    })


@router.put("/{client_id}/status")
async def set_client_status(client_id: int, data: ClientStatusUpdate, db: AsyncSession = Depends(get_db),
                            current_user: User = Depends(require_subscription_pauser)):
    client = await db.get(Client, client_id)
    if client is None or (current_user.role != "admin" and client.created_by_id != current_user.id):
        raise HTTPException(status_code=404, detail="Клиент не найден")
    if client.is_active == data.is_active:
        return {"id": client.id, "is_active": client.is_active}
    client.is_active = data.is_active
    try:
        await _sync_protocols(db)
        await db.commit()
    except Exception:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail="Не удалось изменить доступ клиента; обратитесь к администратору") from None
    log_event("info", "client", "Клиент включён" if client.is_active else "Клиент приостановлен", {
        "client_id": client.id, "name": client.name, "actor_id": current_user.id})
    return {"id": client.id, "is_active": client.is_active}


@router.put("/{client_id}", dependencies=[Depends(require_admin)])
async def update_client(client_id: int, data: ClientUpdate, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    if data.model_fields_set == {"name"}:
        if data.name is not None and data.name != client.name:
            client.name = data.name
            await db.commit()
            log_event("info", "client", "Имя клиента изменено", {"client_id": client.id})
        return {"id": client.id, "name": client.name, "is_active": client.is_active, **limit_info(client)}
    was_active = client.is_active
    now = datetime.now(timezone.utc)
    try:
        if data.subscription_period is not None:
            client.expires_at = expiry_for_period(data.subscription_period, data.expires_at, now, client.expires_at)
        elif "expires_at" in data.model_fields_set:
            client.expires_at = expiry_for_period("custom" if data.expires_at else "unlimited", data.expires_at, now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if data.monthly_traffic_limit is not None:
        client.monthly_traffic_limit = data.monthly_traffic_limit
    if data.cdn_monthly_traffic_limit is not None:
        client.cdn_monthly_traffic_limit = data.cdn_monthly_traffic_limit
    refresh_period(client, now)
    for field in ("name", "phone", "email", "is_active"):
        value = getattr(data, field)
        if value is not None:
            setattr(client, field, value)
    try:
        await _sync_protocols(db)
        await db.commit()
        log_event("info", "client", "Условия клиента обновлены", {"client_id": client.id, "fields": sorted(data.model_fields_set)})
        if was_active != client.is_active:
            log_event("info", "client", "Клиент включён" if client.is_active else "Клиент отключён", {"client_id": client.id, "name": client.name})
        return {"id": client.id, "name": client.name, "is_active": client.is_active, **limit_info(client)}
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail=f"Не удалось обновить клиента: {exc}") from exc


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(client_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(require_subscription_deleter)):
    is_admin = current_user.role == "admin"
    client = await db.get(Client, client_id)
    if client is None or (current_user.role != "admin" and client.created_by_id != current_user.id):
        raise HTTPException(status_code=404, detail="Клиент не найден")
    deleted_name = client.name
    await db.execute(delete(Setting).where(Setting.key.in_([f"client.cdn.{client_id}", f"client.adblock.{client_id}", setting_key(client_id)])))
    from app.models.operations import TelegramLink
    await db.execute(delete(TelegramLink).where(TelegramLink.client_id == client_id))
    network = await db.get(Setting, f'ops.runtime.network.{client.id}')
    if network:
        await db.delete(network)
    devices = await db.get(Setting, f'ops.runtime.devices.{client.id}')
    if devices:
        await db.delete(devices)
    await db.delete(client)
    await db.flush()
    try:
        await _sync_protocols(db)
        await db.commit()
        log_event("info", "client", "Клиент удалён", {"client_id": client_id, "name": deleted_name, "actor_id": current_user.id})
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        detail = str(exc) if is_admin else "Ошибка применения профилей; обратитесь к администратору"
        raise HTTPException(status_code=502, detail=f"Не удалось удалить клиента из протоколов: {detail}") from exc


@router.post("/{client_id}/traffic", deprecated=True, dependencies=[Depends(require_admin)])
async def record_client_traffic(client_id: int, data: TrafficUpdate, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    client.traffic_total = max(client.traffic_total or 0, client.traffic_used or 0) + max(0, data.bytes_used)
    client.traffic_used = client.traffic_total
    refresh_period(client)
    client.monthly_traffic_down = (client.monthly_traffic_down or 0) + max(0, data.bytes_used)
    if client.traffic_limit and client.traffic_total >= client.traffic_limit:
        client.is_active = False
    if not access_allowed(client):
        try:
            await _sync_protocols(db)
            log_event("warning", "traffic", "Клиент отключён из-за превышения лимита трафика", {"client_id": client.id, "name": client.name})
        except Exception as exc:
            await db.rollback()
            await ClientService.restore_committed_configs(db)
            raise HTTPException(status_code=502, detail=f"Не удалось отключить клиента после превышения лимита: {exc}") from exc
    await db.commit()
    return {"id": client.id, "traffic_used": client.traffic_total, "is_active": client.is_active}


@router.post("/{client_id}/reset-traffic", dependencies=[Depends(require_admin)])
async def reset_client_traffic(client_id: int, db: AsyncSession = Depends(get_db)):
    client = await db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    client.traffic_total = client.traffic_used = 0
    refresh_period(client)
    client.monthly_traffic_up = client.monthly_traffic_down = 0
    result = await db.execute(select(ClientProfile).where(ClientProfile.client_id == client.id))
    for profile in result.scalars().all():
        profile.traffic_up = profile.traffic_down = 0
    try:
        await _sync_protocols(db)
        await db.commit()
    except Exception as exc:
        await db.rollback()
        await ClientService.restore_committed_configs(db)
        raise HTTPException(status_code=502, detail=f"Не удалось сбросить трафик и применить доступ: {exc}") from exc
    return {"id": client.id, "traffic_used": 0}
