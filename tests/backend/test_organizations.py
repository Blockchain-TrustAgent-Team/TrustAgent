from sqlalchemy import update

from backend.app.models import Organization

URL = "/api/v1/organizations"


def test_organization_pages_and_detail(client, headers):
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/ORG-002").status_code == 401
    auth = headers()
    page = client.get(URL, params={"limit": 2}, headers=auth).json()["data"]
    assert [org["org_id"] for org in page["items"]] == ["ORG-001", "ORG-002"]
    detail = client.get(f"{URL}/ORG-002", headers=headers("supervisor"))
    assert (
        detail.json()["data"]
        == page["items"][1]
        == {
            "org_id": "ORG-002",
            "name": "智数科技",
            "org_type": "PROVIDER",
            "msp_id": "Org2MSP",
            "description": None,
            "status": "ACTIVE",
        }
    )
    params = {"limit": 2, "cursor": page["next_cursor"]}
    last = client.get(URL, params=params, headers=auth).json()["data"]
    assert [org["org_id"] for org in last["items"]] == ["ORG-003", "ORG-004"]
    assert last["next_cursor"] is None


def test_inactive_organization_is_hidden(client, engine, headers):
    with engine.begin() as db:
        db.execute(
            update(Organization)
            .where(Organization.org_id == "ORG-003")
            .values(status="DISABLED")
        )
    auth = headers("provider2")
    assert client.get(f"{URL}/ORG-003", headers=auth).status_code == 404
    rows = client.get(URL, headers=auth).json()["data"]["items"]
    assert "ORG-003" not in {org["org_id"] for org in rows}
