import logging
import httpx
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.api.auth import require_admin
from app.db.database import get_db
from app.services.warp import WarpService
from app.services.client_service import ClientService
from app.services import warp_presets
from app.models.setting import Setting
from app.services.events import log_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/warp", tags=["Cloudflare WARP / Gemini"], dependencies=[Depends(require_admin)])


class GeminiRequest(BaseModel):
    prompt: str
    api_key: str = Field(min_length=1, max_length=512)


class WarpModeRequest(BaseModel):
    mode: Literal["proxy", "warp"]
    port: int = Field(default=40000, ge=1, le=65535)


class WarpLicenseRequest(BaseModel):
    key: str = Field(min_length=8, max_length=256)


class WarpUsageRequest(BaseModel):
    usage: Literal["off", "rules", "all"]


class WarpPresetRequest(BaseModel):
    key: str = Field(min_length=1, max_length=64)


class WarpIPv4Request(BaseModel):
    ipv4_only: bool = Field(strict=True)


class GeminiMonitorRequest(BaseModel):
    enabled: bool = Field(strict=True)


class UplinkRequest(BaseModel):
    enabled: bool = Field(strict=True)


@router.get("/uplink")
async def get_uplink(db: AsyncSession = Depends(get_db)):
    from app.services import node_uplink
    return await node_uplink.status(db)


@router.put("/uplink")
async def set_uplink(request: UplinkRequest, db: AsyncSession = Depends(get_db)):
    from app.services import node_uplink
    try:
        result = await node_uplink.set_enabled(db, request.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    log_event("info", "warp", "Изменён канал к нодам через WARP", {"enabled": request.enabled})
    return result


@router.post("/uplink/prepare")
async def prepare_uplink(db: AsyncSession = Depends(get_db)):
    from app.services import node_uplink
    from app.services.xray import XrayService
    node = await XrayService.get_active_node(db)
    if not node or not node.secret:
        raise HTTPException(status_code=409, detail="Для подготовки WARP выберите активную ноду в разделе «Узлы»")
    value = await node_uplink.settings(db)
    try:
        job = await node_uplink.runtime_request("prepare", node_id=node.id, port=value["port"])
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Не удалось запустить подготовку локального WARP") from exc
    log_event("info", "warp", "Запущена подготовка канала к нодам через WARP")
    return job


@router.post("/uplink/check")
async def check_uplink(db: AsyncSession = Depends(get_db)):
    import json
    import time
    from app.services import node_uplink
    from app.services.warp import _setup_lock
    async with _setup_lock:
        value = await node_uplink.settings(db)
        try:
            result = await node_uplink.verify(db, value["port"])
        except ValueError as exc:
            result = {"ok": False, "message": str(exc), "port": value["port"], "checked_at": time.time()}
            from app.services.xray import XrayService
            node = await XrayService.get_active_node(db)
            result["node_id"] = node.id if node else None
        await node_uplink.save_value(db, node_uplink.CHECK_KEY, json.dumps(result))
        await db.commit()
    return result


class YoutubePreference(BaseModel):
    enabled: bool


@router.put("/youtube/preference")
async def youtube_preference(request: YoutubePreference):
    from app.services.youtube_monitor import configure
    try:
        await configure(request.enabled)
    except ValueError as exc:
        raise HTTPException(409, "Настройка изменилась. Обновите страницу.") from exc
    except RuntimeError as exc:
        raise HTTPException(502, "Не удалось применить выход YouTube.") from exc
    return {"enabled": request.enabled}


@router.post("/youtube/region")
async def youtube_region(db: AsyncSession = Depends(get_db)):
    """Проверка выхода WARP без смены IP и без запуска восстановления Gemini."""
    from app.services.google_region import probe_google_region

    async def probe(port, *, timeout):
        trace = await WarpService.test_proxy(port, timeout=timeout)
        if trace.get("warp") not in {"on", "plus"}:
            raise HTTPException(502, "Не удалось подтвердить выход через WARP.")
        return await probe_google_region(port, timeout=timeout)

    target = await WarpService.target(db)
    if not target["node_id"]:
        raise HTTPException(409, "Сначала выберите активный узел.")
    try:
        result = await WarpService.test_target(db, target, probe=probe)
    except (ValueError, RuntimeError, OSError, httpx.HTTPError, TimeoutError) as exc:
        raise HTTPException(502, "Не удалось проверить регион Google через WARP.") from exc
    return {"node_id": target["node_id"], "google_country": result.get("google_country") or None}


@router.get("/gemini/monitor")
async def get_gemini_monitor(db: AsyncSession = Depends(get_db)):
    from app.services.gemini_monitor import monitor_status
    return await monitor_status(db)


@router.put("/gemini/monitor")
async def set_gemini_monitor(request: GeminiMonitorRequest, db: AsyncSession = Depends(get_db)):
    from app.services.gemini_monitor import ENABLED_KEY, monitor_status
    await WarpService._save_setting(db, ENABLED_KEY, str(request.enabled).lower())
    log_event("info", "warp", "Изменена автопроверка Gemini", {"enabled": request.enabled})
    return await monitor_status(db)


@router.post("/gemini/check")
async def check_gemini(db: AsyncSession = Depends(get_db)):
    from app.services.gemini_monitor import gemini_monitor
    if gemini_monitor._lock.locked():
        raise HTTPException(status_code=409, detail="Проверка Gemini уже выполняется. Дождитесь результата.")
    return await gemini_monitor.check(db)


@router.put("/ipv4")
async def set_warp_ipv4(request: WarpIPv4Request, db: AsyncSession = Depends(get_db)):
    from app.models.node import Node
    from app.services.warp import _setup_lock
    async with _setup_lock:
        nodes = (await db.execute(select(Node).where(Node.is_enabled.is_(True)))).scalars().all()
        if not nodes:
            raise HTTPException(status_code=409, detail="Нет подключённых нод")
        try:
            for node in nodes:
                await WarpService.control_node(node, "status", request.ipv4_only, db=db)
        except Exception as exc:
            raise HTTPException(status_code=409, detail="Обновите служебный обработчик WARP на всех включённых нодах. Настройка не изменена.") from exc
        await WarpService._save_setting(db, "warp.ipv4_only", str(request.ipv4_only).lower())
        await db.flush()
        ok, reason = await ClientService.sync_xray_clients(db)
        if not ok:
            await db.rollback()
            await ClientService.sync_xray_clients(db)
            raise HTTPException(status_code=502, detail=reason)
        await db.commit()
        log_event("info", "warp", "Изменён режим IPv4 WARP", {"ipv4_only": request.ipv4_only})
        return {"ipv4_only": request.ipv4_only}


@router.post("/rotate-ip")
async def rotate_warp_ip(db: AsyncSession = Depends(get_db)):
    from app.models.node import Node
    from app.services.warp import _setup_lock
    async with _setup_lock:
        target = await WarpService.target(db)
        node = await db.get(Node, target["node_id"]) if target["node_id"] else None
        if not node:
            raise HTTPException(status_code=409, detail="Активная нода не выбрана")
        try:
            result = await WarpService.control_node(node, "rotate", target["port"] == 40000, db=db)
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Не удалось переподключить WARP. Проверьте его состояние и служебный обработчик на ноде.") from exc
        log_event("info", "warp", "WARP переподключён", {"node_id": node.id, "changed": result["changed"]})
        return result


class WarpTargetRequest(BaseModel):
    node_id: int | None = Field(default=None, ge=1)
    port: int = Field(default=40000, ge=1, le=65535)
    expected_country: str = Field(default="", pattern=r"^(?:[A-Z]{2})?$")


async def _require_local(db: AsyncSession) -> None:
    raise HTTPException(status_code=409, detail="WARP работает только через активную ноду. Локальное управление отключено.")


@router.get("/target")
async def get_warp_target(db: AsyncSession = Depends(get_db)):
    return await WarpService.target(db)


@router.put("/target")
async def set_warp_target(request: WarpTargetRequest, db: AsyncSession = Depends(get_db)):
    raise HTTPException(status_code=409, detail="WARP автоматически использует активную ноду. Отдельный выбор выхода больше не поддерживается.")


def _require_cli() -> None:
    if not WarpService.cli_path():
        raise HTTPException(status_code=503, detail="warp-cli не установлен. Установите пакет cloudflare-warp.")


def _command_error(message: str):
    log_event("error", "warp", "Команда WARP завершилась ошибкой", {"reason": message[:400]})
    raise HTTPException(status_code=502, detail=f"Не удалось выполнить команду WARP: {message}")


@router.get("/status")
async def warp_status(db: AsyncSession = Depends(get_db)):
    return await WarpService.status(db)


@router.post("/register")
async def register_warp(db: AsyncSession = Depends(get_db)):
    await _require_local(db)
    # Тот же замок, что у автоматического включения: нельзя менять регистрацию
    # параллельно с настройкой режима и временными правилами регистрации.
    from app.services.warp import _setup_lock
    async with _setup_lock:
        success, message = await WarpService.register(db)
    if not success:
        _command_error(message)
    log_event("info", "warp", "Устройство WARP зарегистрировано")
    return {"status": "ok", "message": message}


@router.post("/connect")
async def connect_warp(db: AsyncSession = Depends(get_db)):
    await _require_local(db)
    success, message = await WarpService.connect()
    if not success:
        _command_error(message)
    log_event("info", "warp", "WARP подключён")
    return {"status": "ok", "message": message}


@router.post("/disconnect")
async def disconnect_warp(db: AsyncSession = Depends(get_db)):
    await _require_local(db)
    success, message = await WarpService.disconnect()
    if not success:
        _command_error(message)
    log_event("info", "warp", "WARP отключён")
    return {"status": "ok", "message": message}


@router.post("/mode")
async def set_warp_mode(request: WarpModeRequest, db: AsyncSession = Depends(get_db)):
    await _require_local(db)
    previous_port = await WarpService.get_port(db)
    previous_mode_setting = (await db.execute(select(Setting).where(Setting.key == "warp.mode"))).scalar_one_or_none()
    previous_mode = previous_mode_setting.value if previous_mode_setting and previous_mode_setting.value in ("proxy", "warp") else "proxy"
    success, message = await WarpService.set_mode(db, request.mode, request.port)
    if not success:
        _command_error(message)
    applied, reason = await ClientService.sync_xray_clients(db)
    if not applied:
        reverted, revert_reason = await WarpService.set_mode(db, previous_mode, previous_port)
        if reverted:
            await ClientService.sync_xray_clients(db)
        else:
            logger.error("Не удалось восстановить прежние настройки прокси WARP: %s", revert_reason)
        raise HTTPException(status_code=502, detail=f"Не удалось применить режим WARP в конфигурации Xray: {reason}")
    log_event("info", "warp", "Изменены режим WARP и порт SOCKS5", {"mode": request.mode, "port": request.port})
    return {"status": "ok", "mode": request.mode, "port": request.port, "message": message}


@router.get("/usage")
async def get_warp_usage(db: AsyncSession = Depends(get_db)):
    setting = (await db.execute(select(Setting).where(Setting.key == "warp.usage"))).scalar_one_or_none()
    return {"usage": setting.value if setting else "off"}


@router.put("/usage")
async def set_warp_usage(request: WarpUsageRequest, db: AsyncSession = Depends(get_db)):
    if request.usage == "all":
        raise HTTPException(status_code=422, detail="WARP применяется только по правилам и пресетам")
    if request.usage == "rules":
        try:
            trace = await WarpService.test_target(db)
            if trace["warp"] not in {"on", "plus"}:
                raise ValueError("WARP не подключён на активной ноде")
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Не удалось включить WARP: проверьте WARP на активной ноде") from exc
    setting = (await db.execute(select(Setting).where(Setting.key == "warp.usage"))).scalar_one_or_none()
    if setting is None:
        setting = Setting(key="warp.usage", value=request.usage)
        db.add(setting)
    else:
        setting.value = request.usage
    await db.flush()
    success, message = await ClientService.sync_xray_clients(db)
    if not success:
        await db.rollback()
        code = 400 if any(asset in message.lower() for asset in ("geosite.dat", "geoip.dat")) else 502
        raise HTTPException(status_code=code, detail=message)
    await db.commit()
    log_event("info", "warp", "Изменён режим использования WARP в Xray", {"usage": request.usage})
    return {"usage": request.usage, "message": "Режим использования WARP обновлён, конфигурация Xray применена"}


@router.post("/license")
async def set_warp_license(request: WarpLicenseRequest, db: AsyncSession = Depends(get_db)):
    await _require_local(db)
    success, message = await WarpService.set_license(request.key)
    if not success:
        _command_error(message)
    logger.info("Лицензия WARP+ отправлена")
    log_event("info", "warp", "Лицензия WARP+ применена")
    return {"status": "ok", "message": message}


@router.post("/test")
async def test_warp(db: AsyncSession = Depends(get_db)):
    port = (await WarpService.target(db))["port"]
    try:
        result = await WarpService.test_target(db)
    except Exception as exc:
        logger.warning("Ошибка проверки прокси WARP на порту %s: %s", port, exc)
        raise HTTPException(status_code=502, detail="Не удалось проверить WARP через SOCKS5. Убедитесь, что WARP подключён и работает в режиме proxy.") from exc
    return result


@router.post("/setup", status_code=status.HTTP_200_OK)
async def setup_warp(db: AsyncSession = Depends(get_db)):
    success, message = await WarpService.setup_warp_proxy(db)
    if not success:
        _command_error(message)
    applied, reason = await ClientService.sync_xray_clients(db)
    if not applied:
        raise HTTPException(status_code=502, detail=f"WARP подключён, но не удалось применить конфигурацию Xray: {reason}")
    log_event("info", "warp", "Бесплатный WARP включён и проверен через SOCKS5")
    return {"status": "ok", "message": message}


@router.get("/presets")
async def list_warp_presets(db: AsyncSession = Depends(get_db)):
    """Каталог пресетов и состояние каждого: что уже создано, чего не хватает."""
    state = await warp_presets.preset_state(db)
    return {
        "presets": [
            {
                "key": preset.key,
                "title": preset.title,
                "description": preset.description,
                "domains": preset.domains,
                "state": state[preset.key],
            }
            for preset in warp_presets.list_presets()
        ],
    }


@router.post("/presets/apply")
async def apply_warp_preset(request: WarpPresetRequest, db: AsyncSession = Depends(get_db)):
    """Создаёт правила пресета, включает WARP по правилам и применяет конфигурацию Xray.

    Повторное применение не дублирует правила и не трогает созданные вручную.
    """
    try:
        preset = warp_presets.get_preset(request.key)
    except KeyError:
        raise HTTPException(status_code=404, detail="Такого пресета нет. Доступные: " + ", ".join(warp_presets.PRESET_ORDER))

    enabled_automatically = False
    result = await warp_presets.apply_preset(db, preset.key)

    applied, reason = await ClientService.sync_xray_clients(db)
    if not applied:
        await db.rollback()
        code = 400 if any(token in reason.lower() for token in ("geosite.dat", "geoip.dat", "warp")) else 502
        logger.error("Не удалось применить набор правил WARP %s: %s", preset.key, reason)
        raise HTTPException(status_code=code, detail=f"Не удалось применить пресет «{preset.title}»: {reason}")

    await db.commit()
    log_event("info", "warp", "Применён пресет маршрутизации через WARP", {
        "preset": preset.key,
        "created": len(result["created"]),
        "removed": len(result["removed"]),
        "warp_enabled_automatically": enabled_automatically,
    })
    return {
        "status": "ok",
        **result,
        "warp_usage": "rules" if enabled_automatically else None,
    }


@router.post("/presets/remove")
async def remove_warp_preset(request: WarpPresetRequest, db: AsyncSession = Depends(get_db)):
    """Удаляет правила пресета и применяет конфигурацию Xray."""
    try:
        preset = warp_presets.get_preset(request.key)
    except KeyError:
        raise HTTPException(status_code=404, detail="Такого пресета нет. Доступные: " + ", ".join(warp_presets.PRESET_ORDER))

    result = await warp_presets.remove_preset(db, preset.key)
    if result["removed"]:
        applied, reason = await ClientService.sync_xray_clients(db)
        if not applied:
            await db.rollback()
            logger.error("Не удалось удалить набор правил WARP %s: %s", preset.key, reason)
            raise HTTPException(status_code=502, detail=f"Не удалось применить удаление пресета «{preset.title}»: {reason}")
    await db.commit()
    log_event("info", "warp", "Удалён пресет маршрутизации через WARP", {"preset": preset.key, "removed": len(result["removed"])})
    return {"status": "ok", **result}


@router.post("/gemini/generate", status_code=status.HTTP_200_OK)
async def proxy_gemini_request(req: GeminiRequest, db: AsyncSession = Depends(get_db)):
    from app.models.node import Node
    from app.services.node_uplink import get_uplink_port
    from app.services.warp_node import test_node_proxy

    if not req.api_key or not req.api_key.strip():
        raise HTTPException(422, "Укажите ключ API Gemini")
    target = await WarpService.target(db)
    if not target["node_id"]:
        raise HTTPException(409, "Выберите активную ноду для Gemini")
    node = await db.get(Node, target["node_id"])
    if not node or not node.is_enabled:
        raise HTTPException(409, "Нода Gemini отключена")

    async def generate(port, *, timeout):
        async with httpx.AsyncClient(proxy=f"socks5://127.0.0.1:{port}", trust_env=False,
                                     timeout=httpx.Timeout(60, connect=timeout)) as client:
            response = await client.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                headers={"x-goog-api-key": req.api_key.strip()},
                json={"contents": [{"parts": [{"text": req.prompt}]}]},
            )
            if response.status_code in (400, 401, 403, 429):
                raise HTTPException(response.status_code, "Gemini отклонил запрос. Проверьте ключ, доступ и квоту.")
            response.raise_for_status()
            return response.json()

    try:
        return await test_node_proxy(node, target["port"], generate, uplink_port=await get_uplink_port(db))
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Ошибка запроса Gemini через WARP (%s)", type(exc).__name__)
        raise HTTPException(502, "Ошибка обращения к Gemini через WARP") from None
