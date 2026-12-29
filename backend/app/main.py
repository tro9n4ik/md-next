import asyncio
import os
import logging
import psutil
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.sql import text

from app.db.database import engine, AsyncSessionLocal
from app.api.clients import router as clients_router, subscription_router
from app.api.client_groups import router as client_groups_router
from app.api.nodes import router as nodes_router
from app.api.node_control import router as node_control_router
from app.api.node_insights import router as insights_router
from app.api.cluster import router as cluster_router
from app.api.warp import router as warp_router
from app.api.auth import router as auth_router
from app.api.routing import router as routing_router
from app.api.system import router as system_router
from app.api.settings import router as settings_router
from app.api.protocols import router as protocols_router
from app.api.dns import router as dns_router
from app.api.events import router as events_router
from app.api.cdn import router as cdn_router
from app.api.operations import router as operations_router
from app.services.watchdog import watchdog
from app.services.gemini_monitor import gemini_monitor_loop
from app.services.youtube_monitor import youtube_loop
from app.services.traffic_collector import start_traffic_collector
from app.services.telegram_settings import get_telegram_settings_from_db, resolve_telegram_proxy
from app.bot import bot_manager
from app.services.client_service import ClientService
from app.services.reality_keys import ensure_reality_key_pair
from app.services.awg import AWGService
from app.services.events import event_cleanup_loop, flush_pending_events, log_event
from app.services.shell import find_command

logger = logging.getLogger(__name__)

def _get_version() -> str:
    version_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "VERSION"))
    if os.path.exists(version_file):
        try:
            with open(version_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return "2.2.0"

async def check_local_warp():
    if not find_command("warp-cli"):
        from app.services.node_uplink import get_uplink_port
        try:
            async with AsyncSessionLocal() as session:
                if await get_uplink_port(session):
                    log_event("warning", "service", "Локальный WARP включён, но warp-cli не найден.", {"command": "warp-cli"})
        except Exception:
            logger.exception("Не удалось проверить настройки локального WARP")


@asynccontextmanager
async def lifespan(app: FastAPI):
    jwt_secret = os.getenv("JWT_SECRET_KEY")
    if not jwt_secret:
        raise RuntimeError("КРИТИЧЕСКАЯ ОШИБКА: Переменная окружения JWT_SECRET_KEY обязательна и не задана!")
    if os.getenv('MDNEXT_MIGRATION_STAGING') == '1':
        # A restored target must not poll Telegram, mutate quotas or rebuild VPN yet.
        yield
        await engine.dispose()
        return

    # Прогрев первичного вызова cpu_percent
    psutil.cpu_percent(interval=None)

    required_commands = {
        "xray": "Xray",
        "systemctl": "systemctl",
        "nginx": "Nginx",
        "awg": "AmneziaWG (awg)",
        "awg-quick": "AmneziaWG (awg-quick)",
    }
    for command, name in required_commands.items():
        if find_command(command) is None:
            warning = f"Не найдена команда {name} в PATH; связанные функции панели будут недоступны."
            logger.warning(warning)
            log_event("warning", "service", warning, {"command": command})

    event_cleanup_task = asyncio.create_task(event_cleanup_loop())
    log_event("info", "service", "Сервис панели запущен")
    try:
        async with AsyncSessionLocal() as session:
            # Пара ключей Reality может остаться рассинхронизированной в базе:
            # тогда все Reality-ссылки не проходят handshake, а панель не
            # показывает ошибок. Приводим пару к верной до применения конфига.
            await ensure_reality_key_pair(session)
            xray_ok, xray_message = await ClientService.sync_xray_clients(session)
            if not xray_ok:
                logger.error("Не удалось применить профили клиентов Xray при запуске: %s", xray_message)
            awg_ok, awg_message = await AWGService.sync_server_config(session)
            if not awg_ok:
                logger.error("Не удалось применить профили AmneziaWG при запуске: %s", awg_message)
    except Exception:
        logger.exception("Не удалось синхронизировать профили клиентов при запуске")
    await check_local_warp()
    # Проверкам узлов нужны отдельные входы, созданные при первичной синхронизации.
    from app.services.node_monitor import monitoring_loop
    app.state.monitor_task = asyncio.create_task(monitoring_loop())
    watchdog.start()
    gemini_task = asyncio.create_task(gemini_monitor_loop())
    youtube_task = asyncio.create_task(youtube_loop())
    traffic_task = asyncio.create_task(start_traffic_collector())
    from app.services.notifications import notification_loop
    notification_task = asyncio.create_task(notification_loop())
    app.state.traffic_task = traffic_task
    app.state.notification_task = notification_task

    try:
        tg_settings = await get_telegram_settings_from_db()
        if tg_settings.get("token"):
            async with AsyncSessionLocal() as session:
                proxy = await resolve_telegram_proxy(session, tg_settings)
            await bot_manager.start(tg_settings["token"], proxy)
    except Exception:
        bot_manager.status = "error"
        bot_manager.last_error = "Не удалось запустить бота. Проверьте выбранную ноду и настройки Telegram."

    from app.services.telegram_settings import telegram_node_loop
    telegram_node_task = asyncio.create_task(telegram_node_loop())
    yield
    youtube_task.cancel()
    await asyncio.gather(youtube_task, return_exceptions=True)
    gemini_task.cancel()
    try:
        await gemini_task
    except asyncio.CancelledError:
        pass
    telegram_node_task.cancel()
    try:
        await telegram_node_task
    except asyncio.CancelledError:
        pass

    log_event("info", "service", "Сервис панели остановлен")
    app.state.monitor_task.cancel()
    await asyncio.gather(app.state.monitor_task,return_exceptions=True)
    traffic_task = app.state.traffic_task
    notification_task = app.state.notification_task
    traffic_task.cancel()
    notification_task.cancel()
    try:
        await notification_task
    except asyncio.CancelledError:
        pass
    event_cleanup_task.cancel()
    try:
        await event_cleanup_task
    except asyncio.CancelledError:
        pass
    await flush_pending_events()
    await watchdog.stop()
    await bot_manager.stop()
    await engine.dispose()

app = FastAPI(
    title="MD-Next API",
    description="API для панели управления MD-Next (Xray Reality + AmneziaWG)",
    version=_get_version(),
    lifespan=lifespan
)


@app.middleware('http')
async def settings_audit(request, call_next):
    if os.getenv('MDNEXT_MIGRATION_STAGING') == '1' and request.method not in ('GET', 'HEAD', 'OPTIONS') and request.url.path not in ('/api/v1/auth/login', '/api/v1/migration/jobs'):
        return JSONResponse(status_code=503, content={'detail': 'Целевая панель в режиме проверки переезда. Изменения заблокированы до активации.'})
    response = await call_next(request)
    groups = {'dns':'DNS','protocols':'Протоколы','routing':'Маршрутизация','cluster':'Кластер','warp':'WARP'}
    parts = request.url.path.strip('/').split('/')
    group = parts[2] if len(parts)>2 and parts[:2]==['api','v1'] else ''
    if request.method in ('PUT','POST','DELETE') and response.status_code<400 and group in groups:
        # Read-only probes do not count as settings changes. Never record request bodies.
        if not request.url.path.endswith(('/check','/test')):
            log_event('info','settings','Изменены настройки: '+groups[group],{'method':request.method,'path':request.url.path})
    return response

allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()] or [
    "http://127.0.0.1:8443",
    "https://127.0.0.1:8443"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(auth_router)
from app.api.users import router as users_router
app.include_router(users_router)
app.include_router(system_router)
from app.api.updates import router as updates_router
app.include_router(updates_router)
from app.api.migration import router as migration_router
app.include_router(migration_router)
app.include_router(settings_router)
app.include_router(operations_router)
app.include_router(protocols_router)
app.include_router(dns_router)
app.include_router(clients_router)
app.include_router(client_groups_router)
app.include_router(subscription_router)
app.include_router(nodes_router)
app.include_router(node_control_router)
app.include_router(cluster_router)
app.include_router(insights_router)
app.include_router(warp_router)
app.include_router(routing_router)
app.include_router(events_router)
app.include_router(cdn_router)
from app.api.private_networks import router as private_networks_router
app.include_router(private_networks_router)
from app.api.private_agent import router as private_agent_router
app.include_router(private_agent_router)

@app.get("/")
async def root():
    return {"status": "ok", "message": "MD-Next API работает"}

@app.get("/api/v1/health")
@app.get("/health")
async def health_check():
    try:
        async with AsyncSessionLocal() as session:
            await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=3.0)
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error"})
    return {"status": "ok"}
