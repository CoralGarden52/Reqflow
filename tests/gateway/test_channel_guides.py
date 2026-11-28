"""Channel setup describes the running gateway without enabling other adapters."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.channels.catalog import CATALOG, channel_overview
from reqflow.gateway.channels.wechat import WeChatChannel
from reqflow.gateway.config import settings
from reqflow.gateway.routes.channels import router
from reqflow.gateway.services.channel_manager import ChannelManager


@pytest.fixture
def channel_client(monkeypatch):
    manager = ChannelManager()
    app = FastAPI()

    @app.middleware("http")
    async def authenticated_request(request: Request, call_next):
        request.state.principal = SimpleNamespace(user_id="setup-owner")
        return await call_next(request)

    app.include_router(router)
    app.dependency_overrides[deps.get_channel_manager] = lambda: manager
    monkeypatch.setattr(settings, "enabled_channels", ["feishu"])
    with TestClient(app) as client:
        yield client, manager


def test_catalog_links_to_local_guides_and_preserves_explicit_selection(channel_client):
    client, manager = channel_client
    response = client.get("/api/channels")
    assert response.status_code == 200
    catalog = {channel["id"]: channel for channel in response.json()["catalog"]}
    assert set(catalog) == {spec.id for spec in CATALOG}
    for channel_id, channel in catalog.items():
        assert channel["guide_url"] == f"/assistant/guide/{channel_id}"
    assert catalog["web"]["enabled"] is True
    assert catalog["feishu"]["enabled"] is True
    assert catalog["feishu"]["enable_command"] is None
    assert catalog["wechat"]["enabled"] is False
    command = catalog["wechat"]["enable_command"]
    assert command.split("--channels ", 1)[1].split() == ["feishu", "wechat"]
    assert manager.list_channels() == []


@pytest.mark.parametrize("selected", [None, []])
def test_unspecified_and_empty_channel_selections_remain_distinct(selected):
    result = channel_overview(
        None, host="127.0.0.1", port=8881,
        web_url="http://127.0.0.1:8881/chat", enabled_channels=selected,
    )
    for channel in result["catalog"]:
        assert channel["enabled"] is (selected is None or channel["id"] == "web")
        assert channel["configured"] is (channel["id"] == "web")


def test_disabled_wechat_qr_reports_actionable_error(channel_client):
    client, _ = channel_client
    response = client.post("/api/channels/wechat/qr")
    assert response.status_code == 503
    assert "--channels" in response.json()["detail"]
    assert "wechat" in response.json()["detail"]


def test_registered_wechat_qr_uses_authenticated_owner(channel_client, tmp_path):
    client, manager = channel_client
    channel = WeChatChannel(token_file=str(tmp_path / "wechat.json"))
    channel.start_web_qr = AsyncMock(return_value={
        "status": "pending", "qrcode": "qr-test", "png": "test-png", "expires_in": 120,
    })
    channel.poll_web_qr = AsyncMock(return_value={"status": "wait"})
    manager.register(channel)
    response = client.post("/api/channels/wechat/qr")
    assert response.status_code == 200
    assert response.json()["png"] == "test-png"
    channel.start_web_qr.assert_awaited_once_with(owner="setup-owner")
    response = client.get("/api/channels/wechat/qr", params={"id": "qr-test"})
    assert response.status_code == 200
    assert response.json()["status"] == "wait"
    channel.poll_web_qr.assert_awaited_once_with("qr-test", owner="setup-owner")
