URL = "/api/v1/agents"


def test_market(client, headers):
    assert client.get(URL).status_code == 401
    auth = headers()
    first = client.get(URL, params={"limit": 2}, headers=auth).json()["data"]
    second = client.get(
        URL, params={"cursor": first["next_cursor"]}, headers=auth
    ).json()["data"]
    assert len(first["items"]) == 2
    assert second["next_cursor"] is None
    assert len({a["agent_id"] for a in first["items"] + second["items"]}) == 5
    matched = client.get(
        URL, params={"capability": "data_analysis"}, headers=auth
    ).json()["data"]
    detail = client.get(f"{URL}/AGT-002", headers=auth).json()["data"]
    assert matched["items"] == [detail]
    assert (detail["owner_msp"], detail["price"]) == ("Org2MSP", 200)
    assert client.get(f"{URL}/missing", headers=auth).status_code == 404
