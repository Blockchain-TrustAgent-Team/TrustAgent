def test_describe(client, headers):
    url = "/api/v1/agents/AGT-002"
    body = {"description": "按月汇总销售额"}
    for role in ("provider3", "buyer1"):
        assert client.patch(url, json=body, headers=headers(role)).status_code == 403
    auth = headers("provider2")
    assert client.patch(url, json={**body, "price": 1}, headers=auth).status_code == 422
    result = client.patch(url, json=body, headers=auth)
    assert result.json()["data"]["description"] == body["description"]
    assert (
        client.patch(url, json=body, headers=auth).json()["data"]
        == result.json()["data"]
    )
    assert (
        client.patch(url, json={"description": "改写"}, headers=auth).status_code == 409
    )
