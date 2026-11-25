"""Gateway agents receive the same OS policy as CLI and SDK agents."""
from unittest.mock import MagicMock, patch

import pytest

from reqflow.gateway.services.agent_service import AgentService


@pytest.mark.parametrize("mode,network", [("read-only", False), ("workspace-write", True), ("danger-full-access", False)])
def test_gateway_forwards_sandbox_settings_when_building_agent(tmp_path, monkeypatch, mode, network):
    service = AgentService(workspace_path=str(tmp_path))
    service._workspace = None
    values = {"sandbox": mode, "sandbox_network_access": network}
    monkeypatch.setattr("reqflow.gateway.services.agent_service.get_setting",
                        lambda key, default=None: values.get(key, default))
    with patch("reqflow.gateway.services.agent_service.create_model"), patch(
        "reqflow.gateway.services.agent_service.DeepAgent", return_value=MagicMock(tools=[])
    ) as factory:
        service._build_agent("sandbox-config-test")
    assert factory.call_args.kwargs["sandbox"] == mode
    assert factory.call_args.kwargs["sandbox_network_access"] is network
