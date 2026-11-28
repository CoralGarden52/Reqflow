"""Explicit IM selection must not connect unrelated configured applications."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from reqflow.gateway import deps
from reqflow.gateway.channels.base import ChannelType
from reqflow.gateway.config import settings
from reqflow.gateway.main import _parse_args, _setup_channels


def test_gateway_accepts_explicit_feishu_selection_and_preserves_default():
    assert _parse_args(["--channels", "feishu"]).channels == ["feishu"]
    assert _parse_args([]).channels is None
    with pytest.raises(SystemExit):
        _parse_args(["--channels", "unknown"])


@pytest.mark.asyncio
@pytest.mark.parametrize("selected", [["feishu"], None])
async def test_only_selected_channels_are_constructed_even_with_existing_credentials(monkeypatch, selected):
    import importlib

    manager = MagicMock(connect_all=AsyncMock())
    monkeypatch.setattr(deps, "channel_manager", manager)
    monkeypatch.setattr(settings, "enabled_channels", selected)
    for name in ("feishu_app_id", "feishu_app_secret", "telegram_bot_token", "discord_bot_token", "qq_app_id",
                 "qq_app_secret", "wecom_bot_id", "wecom_secret", "dingtalk_client_id", "dingtalk_client_secret",
                 "slack_bot_token", "slack_app_token"):
        monkeypatch.setattr(settings, name, "configured-test-value")
    classes = {"feishu": "FeishuChannel", "telegram": "TelegramChannel", "discord": "DiscordChannel",
               "qq": "QQChannel", "wecom": "WeComChannel", "dingtalk": "DingTalkChannel",
               "wechat": "WeChatChannel", "slack": "SlackChannel"}
    factories = {}
    for name, class_name in classes.items():
        factory = MagicMock(return_value=MagicMock(channel_type=ChannelType(name)))
        monkeypatch.setattr(importlib.import_module(f"reqflow.gateway.channels.{name}"), class_name, factory)
        factories[name] = factory
    await _setup_channels()
    assert {call.args[0].channel_type.value for call in manager.register.call_args_list} == set(selected or classes)
    for name, factory in factories.items():
        assert factory.call_count == (1 if selected is None or name in selected else 0)
    manager.connect_all.assert_awaited_once()
