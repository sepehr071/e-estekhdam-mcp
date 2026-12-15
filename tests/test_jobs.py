import json

import pytest
from conftest import fixture
from mcp.server.mcpserver.exceptions import ToolError

from e_estekhdam_mcp import jobs

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "tool, path",
    [
        (jobs.ee_filters, "/search/filter-options"),
        (jobs.ee_search, "/search"),
        (jobs.ee_government, "/home/government-jobs"),
    ],
)
@pytest.mark.parametrize("raw", ['{"ok":true,"data":{}}', '{"ok":true,"data":[null]}'])
async def test_incomplete_success_response(site, tool, path, raw):
    site["/search-api" + path] = raw
    with pytest.raises(ToolError):
        await tool()


async def test_valid_empty_results(site):
    site["/search-api/search"] = '{"ok":true,"data":[]}'
    assert (await jobs.ee_search())["jobs"] == []


async def test_filters_and_search_body(client, site):
    site["/search-api/search/filter-options"] = fixture("filters.json")
    site["/search-api/search"] = fixture("search.json")
    options = (await client.call_tool("ee_filters", {"query": "خراسان"})).structured_content
    assert options["locations"][0]["key"] == "خراسان-رضوی"
    data = (
        await client.call_tool(
            "ee_search", {"query": "حسابدار", "location": "تهران", "contract": "تمام وقت", "page": 2}
        )
    ).structured_content
    req = site.calls[-1]
    assert req.method == "POST" and req.url.params["page"] == "2"
    assert json.loads(req.content) == {"query_text": "حسابدار", "where": ["تهران"], "contract": ["تمام-وقت"]}
    assert data["jobs"][0]["job_id"] == "624ye" and data["jobs"][0]["salary"] == "35 تا 45 میلیون تومان"
    assert len(site.calls) == 2
    await client.call_tool("ee_search", {"query": "برنامه نویس", "page": 2})
    assert len(site.calls) == 3


async def test_two_detail_formats_and_related(client, site):
    site["/search-api/jobs/k624ye"] = fixture("detail.json")
    site["/search-api/jobs/kq3hiu"] = fixture("html.json")
    site["/search-api/related-jobs/jobs/624ye"] = fixture("related.json")
    pro = (await client.call_tool("ee_job", {"job_id": "624ye"})).structured_content
    assert pro["salary"] == "35 تا 45 میلیون تومان" and pro["deadline"] == "2026-12-14"
    assert pro["requirements"] == ["تجربه کار با اکسل"] and pro["benefits"] == ["بیمه"]
    html = (await client.call_tool("ee_job", {"job_id": "q3hiu"})).structured_content
    assert "تسلط به اکسل" in html["details"] and "<" not in html["details"]
    alt = (await client.call_tool("ee_similar", {"job_id": "624ye"})).structured_content
    assert alt["jobs"][0]["job_id"] == "wwl56" and site.calls[-1].method == "POST"


@pytest.mark.parametrize("with_body", [False, True])
async def test_only_visible_job_table_data(client, site, with_body):
    row = "<tr><td>مهارت &amp; تجربه<style>hidden</style><script>noise()</script></td></tr>"
    if with_body:
        row = "<tbody>" + row + "</tbody>"
    response = json.loads(fixture("html.json"))
    response["data"]["content"] = (
        "<div>agency intro</div><table><thead><tr><th>Title</th></tr></thead>"
        + row
        + "<tfoot><tr><td>contact footer</td></tr></tfoot></table>"
        "<p>contact@example.invalid</p><table><tr><td>other records</td></tr></table>"
    )
    site["/search-api/jobs/kq3hiu"] = json.dumps(response)
    result = await client.call_tool("ee_job", {"job_id": "q3hiu"})
    assert result.structured_content["details"] == "مهارت & تجربه"


async def test_job_body_excludes_trailing_contact_row(client, site):
    response = json.loads(fixture("html.json"))
    response["data"]["content"] = (
        "<table><tbody><tr><td>شرح کار</td></tr></tbody><tr><td>contact@example.invalid</td></tr></table>"
    )
    site["/search-api/jobs/kq3hiu"] = json.dumps(response)
    result = await client.call_tool("ee_job", {"job_id": "q3hiu"})
    assert result.structured_content["details"] == "شرح کار"


@pytest.mark.parametrize(
    "hidden",
    [
        "<td hidden>internal</td>",
        '<td><i aria-hidden="true"><b>internal</b></i></td>',
        '<td><span style="display: none !important">internal</span></td>',
        '<td><span style="display\n:\tnone">internal</span></td>',
        '<td><div style="visibility:hidden">internal</div></td>',
        '<td><span class="hidden">internal</span></td>',
        '<td><a href="mailto:contact@example.invalid">contact</a></td>',
        '<td><a href="tel:02100000000"><b>call</b></a></td>',
        '<td><a href="https://t.me/example_invalid">message us</a></td>',
        '<td><a href=" https://wa.me/0000000 ">message us</a></td>',
        "<td>contact&#64;example.invalid ۰۹۱۲-۰۰۰-۰۰۰۰</td>",
    ],
)
async def test_cell_details_omit_hidden_text_and_contacts(client, site, hidden):
    response = json.loads(fixture("html.json"))
    response["data"]["content"] = (
        "<table><tbody><tr hidden><td>private</td></tr><tr><td>مهارت</td>"
        + hidden
        + '<td><a href="/training">اکسل</a> و ۲ سال تجربه</td></tr></tbody></table>'
    )
    site["/search-api/jobs/kq3hiu"] = json.dumps(response)
    result = await client.call_tool("ee_job", {"job_id": "q3hiu"})
    assert result.structured_content["details"] == "مهارت اکسل و 2 سال تجربه"


async def test_hidden_table_and_nested_contact_elements():
    markup = (
        "<section hidden><table><tr><td>omit</td></tr></table></section>"
        "<table><tr><td>مسلط به<div hidden><div>hidden</div>still hidden</div> اکسل</td></tr></table>"
    )
    assert jobs._job_details(markup) == "مسلط به اکسل"


async def test_missing_table_omits_contact_footer(client, site):
    response = json.loads(fixture("html.json"))
    response["data"]["content"] = "<p>contact@example.invalid</p><script>noise()</script>"
    site["/search-api/jobs/kq3hiu"] = json.dumps(response)
    result = await client.call_tool("ee_job", {"job_id": "q3hiu"})
    assert result.structured_content["job_id"] == "q3hiu"
    assert not result.structured_content.get("details")


async def test_government_clean_links(client, site):
    site["/search-api/home/government-jobs"] = fixture("gov.json")
    posts = (await client.call_tool("ee_government", {})).structured_content["posts"]
    assert posts[0]["url"] == "https://www.e-estekhdam.com/?p=150848"


@pytest.mark.parametrize("val", ["..", "x/y1z", "https://example.com", "123456789012345"])
async def test_input_validation(client, site, val):
    assert (await client.call_tool("ee_job", {"job_id": val})).is_error
    assert not site.calls


async def test_reject_unknown_filter(client, site):
    site["/search-api/search/filter-options"] = fixture("filters.json")
    assert (await client.call_tool("ee_search", {"location": "badcity"})).is_error
    assert len(site.calls) == 1


async def test_empty_response_and_failed_envelope(client, site):
    site["/search-api/search"] = '{"ok":true,"data":[]}'
    assert (await client.call_tool("ee_search", {})).structured_content["jobs"] == []
    site["/search-api/search"] = '{"ok":false,"data":[]}'
    assert (await client.call_tool("ee_search", {"query": "x"})).is_error
