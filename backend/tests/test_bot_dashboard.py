from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.bot import admin_console, dashboard, handlers, subscriptions
from app.bot.admin_catalog import SECTIONS, needs_confirmation
from app.models.client import Client
from app.models.node import Node
from app.models.setting import Setting
from app.services.traffic_history import record_client_traffic
from app.services.node_monitor import write
from app.services.client_devices import identity
from conftest import TestingSessionLocal


def message():
    return SimpleNamespace(chat=SimpleNamespace(id=42), message_id=1)


@pytest.mark.asyncio
async def test_live_summary_and_client_card_escape():
    now = datetime.now(timezone.utc)
    async with TestingSessionLocal() as db:
        client = Client(name='<Name>', phone='', email='', last_seen_at=now,
                        expires_at=now+timedelta(days=2))
        node = Node(name='FI & <test>', host='192.0.2.1', port=443, protocol='vless', secret='test')
        db.add_all([client,node])
        await db.flush()
        cid = client.id
        db.add(Setting(key='active_node_id', value=str(node.id)))
        await record_client_traffic(db,now,1024,1024)
        await write(db, f'runtime.network.{cid}', dict(at=int(now.timestamp()), identity=identity(client), city='A&B'))
        await db.commit()
    with patch.object(dashboard,'AsyncSessionLocal',TestingSessionLocal):
        body = await dashboard.overview()
        assert 'FI &amp; &lt;test&gt;' in body and 'Активны за 3 мин · 1' in body
        assert 'КБ' in body and 'Срок до 7 дней · 1' in body
    with patch.object(handlers,'show_screen',AsyncMock()) as screen:
        await subscriptions.detail(message(),cid)
        assert 'A&amp;B' in screen.call_args.args[1] and '&lt;Name&gt;' in screen.call_args.args[1]
        assert 'ops:exit:' in str(screen.call_args.args[2])


@pytest.mark.asyncio
async def test_sections_and_search():
    with patch.object(admin_console,'draw',AsyncMock()) as draw:
        await admin_console.home(message(),42)
        assert {v[0] for row in draw.call_args.args[-1] for _,k,v in row if k=='section'} == set(SECTIONS)
        await dashboard.find(message(),42,'DNS')
        assert 'dns_edit' in str(draw.call_args.args[-1])
        await dashboard.find(message(),42,'агенту')
        assert 'node_command' not in str(draw.call_args.args[-1])
    assert needs_confirmation('warp_rotate') and needs_confirmation('rules_apply')


@pytest.mark.asyncio
async def test_timezone_and_shortcuts():
    with patch.object(handlers,'show_screen',AsyncMock()) as screen:
        await dashboard.shortcut(message(),42,'zone','6')
        assert 'UTC+07' in screen.call_args.args[1]
        await dashboard.shortcut(message(),42,'traffic','month')
        assert 'Месяцы' in screen.call_args.args[1]
        await dashboard.shortcut(message(),42,'../../settings')
        assert 'устарела' in screen.call_args.args[1]


@pytest.mark.asyncio
async def test_monitoring_card():
    from app.bot import admin_api
    with patch.object(admin_api,'call',AsyncMock(return_value={'name':'test'})), \
         patch.object(admin_api,'request',AsyncMock(side_effect=[
             [{'up':123,'down':300}],dict(connected=True, latency=31, egress=[True,33], warp={'ok':False})
         ])), patch.object(admin_console,'draw',AsyncMock()) as draw:
        await dashboard.node_card(message(),42,1,0,True)
        text = draw.call_args.args[3]
        assert '423 Б' in text and '31 мс' in text and 'WARP · ошибка' in text


@pytest.mark.asyncio
async def test_panel_links_are_fixed(monkeypatch):
    with patch.object(handlers,'show_screen',AsyncMock()) as screen:
        monkeypatch.setenv('PANEL_PUBLIC_URL','https://example.org')
        await dashboard.panel(message())
        assert 'https://example.org/#/settings/events' in str(screen.call_args.args[2])
        monkeypatch.setenv('PANEL_PUBLIC_URL','https://example.org/?token=hidden')
        await dashboard.panel(message())
        assert 'hidden' not in str(screen.call_args)
