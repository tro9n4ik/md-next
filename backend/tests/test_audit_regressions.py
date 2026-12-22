import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.api import operations as ops, warp
from app.services import backups, node_uplink, warp_node


def test_backup_size_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(backups, "BACKUP_DIR", tmp_path)
    monkeypatch.setattr(backups, "export_data", lambda: {"created_at": "today", "tables": {}})
    first = backups.create_backup("example-password")
    monkeypatch.setattr(backups, "MAX_BYTES", first["size"])
    backups.create_backup("example-password")
    monkeypatch.setattr(backups, "MAX_BYTES", first["size"] - 1)
    with pytest.raises(backups.BackupTooLarge):
        backups.create_backup("example-password")
    assert len(list(tmp_path.iterdir())) == 4


@pytest.mark.asyncio
async def test_parallel_preview_limit_and_cleanup(monkeypatch):
    monkeypatch.setattr(ops, "previews", {})
    monkeypatch.setattr(ops, "PREVIEW_TTL", 0.02)
    monkeypatch.setattr(backups, "read_backup", lambda *_: {"tables": {"nodes": []}, "created_at": "today"})
    monkeypatch.setattr(backups, "export_data", lambda: {"tables": {"nodes": []}})
    db = SimpleNamespace(execute=AsyncMock(return_value=MagicMock()))
    req = SimpleNamespace(data="YQ==", password="example-password")
    results = await asyncio.gather(*(ops.restore_preview(req, db, SimpleNamespace(id=1))
                                     for _ in range(6)), return_exceptions=True)
    assert sum(isinstance(x, dict) for x in results) == 5
    assert sum(isinstance(x, HTTPException) and x.status_code == 429 for x in results) == 1
    await asyncio.sleep(.06)
    assert not ops.previews and ops.preparing == 0


@pytest.mark.asyncio
async def test_expiry_while_waiting(monkeypatch):
    lock = asyncio.Lock()
    monkeypatch.setattr(ops, "restore_lock", lock)
    monkeypatch.setattr(ops, "previews", {"t": {"owner": 1, "expires": ops.time.monotonic()+300}})
    apply = AsyncMock()
    monkeypatch.setattr(ops, "_apply_restore", apply)
    async with lock:
        task = asyncio.create_task(ops.restore(SimpleNamespace(token="t", confirm=True), None, SimpleNamespace(id=1)))
        await asyncio.sleep(0)
        ops.previews["t"]["expires"] = 0
    with pytest.raises(HTTPException) as error:
        await task
    assert error.value.status_code == 409 and not ops.previews
    apply.assert_not_awaited()


@pytest.mark.asyncio
async def test_gemini_uses_node_and_keeps_key_out_of_url(monkeypatch):
    req = warp.GeminiRequest(prompt="test", api_key="example")
    db = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(is_enabled=True)))
    target = AsyncMock(return_value={"node_id": None})
    monkeypatch.setattr(warp.WarpService, "target", target)
    with pytest.raises(HTTPException) as error:
        await warp.proxy_gemini_request(req, db)
    assert error.value.status_code == 409
    target.return_value = {"node_id": 8, "port": 40001}
    monkeypatch.setattr(node_uplink, "get_uplink_port", AsyncMock(return_value=None))
    async def proxy(node, port, probe, **kwargs):
        assert port == 40001
        return await probe(12345, timeout=8)
    monkeypatch.setattr(warp_node, "test_node_proxy", proxy)
    async def send(client, request, **kwargs):
        assert request.headers["x-goog-api-key"] == "example" and not request.url.query
        return httpx.Response(200, json={"candidates": []}, request=request)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert await warp.proxy_gemini_request(req, db) == {"candidates": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("port", [None, 40000])
async def test_local_warp_warning_only_for_uplink(monkeypatch, port):
    from app import main
    event = MagicMock()
    monkeypatch.setattr(main, "find_command", lambda _: None)
    monkeypatch.setattr(main, "log_event", event)
    monkeypatch.setattr(node_uplink, "get_uplink_port", AsyncMock(return_value=port))
    await main.check_local_warp()
    assert event.called == (port is not None)
