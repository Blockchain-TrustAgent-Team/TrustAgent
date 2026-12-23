import pytest

from ai.org2_agents.service import BINDING_DEFINITIONS
from shared import agent_bindings


@pytest.mark.parametrize("change", [
    {"org_id": "ORG-003"}, {"capabilities": ["report"]}, {"price": True},
    {"registration_tx_id": ""}, {"agent_id": "../invalid"},
])
def test_invalid_binding_is_rejected(monkeypatch, change):
    monkeypatch.setenv("ORG2_CALLER_TOKEN", "org2-secret")
    row = dict(agent_id="AGT-clean", name="CleanBot", org_id="ORG-002", price=100,
               capabilities=["data_cleaning"], service_key="org2-cleaning", registration_tx_id="valid")
    row.update(change)
    monkeypatch.setattr(agent_bindings, "json_request", lambda *a, **k: dict(code=0, data=dict(items=[row])))
    with pytest.raises(agent_bindings.BindingError):
        agent_bindings.load_bindings("ORG-002", BINDING_DEFINITIONS)
