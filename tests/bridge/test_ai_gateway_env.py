import pytest

import dev
from backend_gateway_env import AI_GATEWAY_CONFIG, GatewayEnvironmentError


@pytest.mark.parametrize("service", AI_GATEWAY_CONFIG)
def test_ai_only_loads_own_gateway_credential(tmp_path, service):
    parent = {"PATH": "keep", "BLOCKCHAIN_GATEWAY_TOKEN": "backend", "GATEWAY_USER_TOKENS": "users"}
    for index, (folder, name, actor) in enumerate(AI_GATEWAY_CONFIG.values()):
        path = tmp_path / folder / "config/gateway.env"
        path.parent.mkdir(parents=True)
        path.write_text(name + "=" + str(index + 1) * 64 + "\n", encoding="utf-8")
        parent[name] = "wrong-parent-value"
    result = dev.build_service_environment(service, parent_environment=parent,
        config_path=tmp_path / "must-not-read-backend", ai_config_root=tmp_path, require_backend_gateway=True)
    names = {"BLOCKCHAIN_GATEWAY_TOKEN", "GATEWAY_USER_TOKENS", *(row[1] for row in AI_GATEWAY_CONFIG.values())}
    own = AI_GATEWAY_CONFIG[service][1]
    assert set(result) & names == {own}
    assert result["PATH"] == "keep" and len(result[own]) == 64


def test_missing_ai_config_blocks_external_gateway_startup(tmp_path):
    with pytest.raises(GatewayEnvironmentError):
        dev.build_service_environment("org2-agents", parent_environment={},
            ai_config_root=tmp_path, require_backend_gateway=True)
