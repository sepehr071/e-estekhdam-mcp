import pytest

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_live_jobs(client):
    filters = (await client.call_tool("ee_filters", {"query": "تهران"})).structured_content
    assert any(o["key"] == "تهران" for o in filters["locations"])
    result = (
        await client.call_tool("ee_search", {"query": "حسابدار", "location": "تهران", "limit": 4})
    ).structured_content
    assert result["jobs"] and len(result["jobs"]) <= 4
    first = result["jobs"][0]
    args = {"job_id": first["job_id"]}
    detail = (await client.call_tool("ee_job", args)).structured_content
    assert detail["job_id"] == first["job_id"] and detail["title"] and detail["url"]
    related = (await client.call_tool("ee_similar", args)).structured_content
    assert isinstance(related["jobs"], list)


async def test_live_contract_and_announcements(client):
    remote = (await client.call_tool("ee_search", {"contract": "دورکاری", "limit": 4})).structured_content
    assert any("دورکاری" in r.get("contracts", []) for r in remote["jobs"])
    posts = (await client.call_tool("ee_government", {})).structured_content["posts"]
    assert posts and posts[0]["title"]
