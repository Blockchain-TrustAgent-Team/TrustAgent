from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.app.core.wiring import get_results


@pytest.fixture
def accepted(client, headers, quoted):
    task_id, body = quoted()
    response = client.post(
        f"/api/v1/tasks/{task_id}/confirm",
        headers=headers(key="recover"),
        json=body,
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]["order_id"]


def test_restart_before_dispatch_and_after_lost_response(accepted, engine):
    engine.dispose()
    assert accepted in get_results().pending()
    assert get_results().pending(after=accepted) == []
    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = list(workers.map(lambda _: get_results().claim(accepted), range(2)))
    assert sorted(a["action"] for a in attempts) == ["DISPATCH", "LOOKUP"]
    engine.dispose()
    recovered = get_results().claim(accepted)
    assert recovered["action"] == "LOOKUP"
    assert recovered["tx_id"] is None
    assert recovered["actor_id"] == "USR-001"
    assert recovered["key"] == "recover"
    assert recovered["snapshot"]["order_id"] == accepted
    assert recovered["snapshot"] == attempts[0]["snapshot"] == attempts[1]["snapshot"]
