"""Transient identity lookups must not permanently disable the Feishu channel."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from requests.exceptions import ConnectionError, Timeout

from reqflow.gateway.channels import feishu


@pytest.mark.asyncio
async def test_connect_recovers_before_starting_websocket(monkeypatch):
    builder = MagicMock()
    builder.app_id.return_value = builder
    builder.app_secret.return_value = builder
    builder.timeout.return_value = builder
    sdk = SimpleNamespace(
        Client=SimpleNamespace(builder=lambda: builder),
        EventDispatcherHandler=MagicMock(), ws=SimpleNamespace(Client=MagicMock()),
        LogLevel=SimpleNamespace(WARNING=30),
    )
    thread = MagicMock()
    monkeypatch.setattr(feishu, "lark", sdk)
    monkeypatch.setattr(feishu, "_ensure_lark_sdk", lambda: None)
    monkeypatch.setattr(feishu, "threading", SimpleNamespace(Thread=Mock(return_value=thread)))
    monkeypatch.setattr(feishu.asyncio, "sleep", AsyncMock())
    channel = feishu.FeishuChannel(app_id="cli_test", app_secret="test-secret")
    lookup = Mock(side_effect=[Timeout("temporary"), "ou_bot"])
    monkeypatch.setattr(channel, "_get_bot_open_id", lookup)

    assert await channel.connect()
    assert channel.bot_open_id == "ou_bot"
    assert channel.is_connected
    assert lookup.call_count == 2
    builder.timeout.assert_called_once_with(10)
    thread.start.assert_called_once_with()


@pytest.mark.asyncio
async def test_identity_lookup_recovers_from_transient_transport_failures(monkeypatch):
    channel = feishu.FeishuChannel(app_id="cli_test", app_secret="test-secret")
    lookup = Mock(side_effect=[Timeout("temporary"), ConnectionError("temporary"), "ou_bot"])
    sleep = AsyncMock()
    monkeypatch.setattr(channel, "_get_bot_open_id", lookup)
    monkeypatch.setattr(feishu.asyncio, "sleep", sleep)

    assert await channel._resolve_bot_identity() == "ou_bot"
    assert lookup.call_count == 3
    assert sleep.await_args_list == [call(1), call(2)]


@pytest.mark.asyncio
async def test_identity_lookup_stops_after_three_transport_failures(monkeypatch):
    channel = feishu.FeishuChannel(app_id="cli_test", app_secret="test-secret")
    lookup = Mock(side_effect=Timeout("temporary"))
    sleep = AsyncMock()
    monkeypatch.setattr(channel, "_get_bot_open_id", lookup)
    monkeypatch.setattr(feishu.asyncio, "sleep", sleep)

    with pytest.raises(Timeout):
        await channel._resolve_bot_identity()
    assert lookup.call_count == 3
    assert sleep.await_count == 2
    assert not channel.is_connected


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["", ValueError("invalid response")])
async def test_identity_lookup_does_not_retry_api_rejections_or_invalid_responses(monkeypatch, outcome):
    channel = feishu.FeishuChannel(app_id="cli_test", app_secret="test-secret")
    lookup = Mock(side_effect=outcome) if isinstance(outcome, Exception) else Mock(return_value=outcome)
    sleep = AsyncMock()
    monkeypatch.setattr(channel, "_get_bot_open_id", lookup)
    monkeypatch.setattr(feishu.asyncio, "sleep", sleep)

    if isinstance(outcome, Exception):
        with pytest.raises(ValueError):
            await channel._resolve_bot_identity()
    else:
        assert await channel._resolve_bot_identity() == ""
    lookup.assert_called_once_with()
    sleep.assert_not_awaited()
