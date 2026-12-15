"""Public E-Estekhdam jobs. POST endpoints here are search queries only."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Annotated
from urllib.parse import parse_qs, urlsplit

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .http import SITE, fetch
from .registry import tool

API = SITE + "/search-api"
JobId = Annotated[str, Field(pattern=r"^[a-z0-9]{5,10}$", description="Bare job_id from ee_search, e.g. 624ye.")]
Query = Annotated[str | None, Field(max_length=100, description="Persian keywords or name.")]
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _text(value):
    return " ".join(str(value or "").translate(_DIGITS).split())


async def _api(path, params=None, body=None):
    raw = await fetch(API + path, params, body=body)
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise ToolError("E-Estekhdam returned invalid JSON.") from exc
    if not isinstance(result, dict) or result.get("ok") is not True or result.get("data") is None:
        raise ToolError("No usable response from E-Estekhdam. Check the job ID or filters.")
    return result["data"]


def _rows(data, *fields):
    if not isinstance(data, list) or not all(
        isinstance(row, dict) and all(isinstance(row.get(k), str) for k in fields) for row in data
    ):
        raise ToolError("E-Estekhdam returned an incomplete list.")
    return data


async def _filters():
    data = await _api("/search/filter-options", body={"version": None, "keys": []})
    if not isinstance(data, dict):
        raise ToolError("E-Estekhdam did not return filter options.")
    return {key: _rows(data.get(key), "key", "label") for key in ("where", "contracts")}


def _key(items, value):
    for option in items:
        if _text(value) in (option["key"], option["label"]):
            return option["key"]
    raise ToolError("Unknown location or contract. Use a key from ee_filters.")


def _url(r):
    path = r.get("url") or ""
    if path.startswith(f"/k{r['uuid']}-"):
        return SITE + path
    return None


def _card(r):
    return {
        "job_id": r["uuid"],
        "title": _text(r["title"]),
        "employer": _text(r.get("brand_name")),
        "sector": _text(r.get("brand_sector")),
        "location": _text(r.get("location")),
        "provinces": r.get("provinces"),
        "contracts": r.get("contract"),
        "salary": _text(r.get("salary")),
        "expired": r.get("expired"),
        "url": _url(r),
    }


@tool("Job locations and contract types")
async def ee_filters(query: Query = None) -> dict:
    """Get supported location and contract codes for ee_search."""
    data = await _filters()
    q = _text(query)
    return {
        key: [{"key": x["key"], "label": x["label"]} for x in data[k] if q in x["key"] or q in x["label"]]
        for key, k in (("locations", "where"), ("contracts", "contracts"))
    }


@tool("Search vacancies")
async def ee_search(
    query: Query = None,
    location: Annotated[
        str | None, Field(max_length=70, description="Location key or label from ee_filters, e.g. تهران.")
    ] = None,
    contract: Annotated[
        str | None, Field(max_length=50, description="Contract key or label, e.g. دورکاری or تمام-وقت.")
    ] = None,
    page: Annotated[int, Field(ge=1, le=500)] = 1,
    limit: Annotated[int, Field(ge=1, le=20)] = 8,
) -> dict:
    """Search vacancies by title, employer, region and contract type.

    Page numbers start at one. Limit trims each 20-item page. Salary text is the site's published range.
    """
    body: dict[str, str | list[str]] = {"query_text": _text(query)} if _text(query) else {}
    if location is not None or contract is not None:
        options = await _filters()
        if location is not None:
            body["where"] = [_key(options["where"], location)]
        if contract is not None:
            body["contract"] = [_key(options["contracts"], contract)]
    records = _rows(await _api("/search", {"page": page}, body), "uuid", "title")
    return {"page": page, "jobs": [_card(r) for r in records[:limit]]}


class _VacancyTable(HTMLParser):
    """Keep visible body cells from the first vacancy table, including ordinary formatting."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = []
        self.in_table = self.in_cell = self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done or tag in {"br", "img", "input", "hr", "meta", "link", "wbr"}:
            return
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.append(tag)
            return
        a = {key: (value or "").strip().lower() for key, value in attrs}
        if (
            tag in {"script", "style", "noscript", "template", "thead", "tfoot", "form"}
            or (tag == "table" and self.in_table)
            or "hidden" in a
            or a.get("aria-hidden") == "true"
            or {"hidden", "d-none", "sr-only"}.intersection(a.get("class", "").split())
            or re.search(r"\b(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", a.get("style", ""))
            or re.match(r"(?:mailto:|tel:|sms:|(?:https?:)?//(?:t\.me|wa\.me|api\.whatsapp\.com)/)", a.get("href", ""))
        ):
            self.skip.append(tag)
        elif tag == "table":
            self.in_table = True
        elif self.in_table and tag == "tbody":
            self.parts.clear()
        elif self.in_table and tag == "td":
            self.in_cell = True

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
        elif tag in {"td", "tr"}:
            self.in_cell = False
        elif self.in_table and tag in {"table", "tbody"}:
            self.done = True

    def handle_data(self, data):
        if self.in_cell and not self.done and not self.skip:
            self.parts.append(data)


def _job_details(content):
    table = _VacancyTable()
    table.feed(content)
    table.close()
    text = _text(" ".join(table.parts))
    text = re.sub(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[\w-]+", " ", text)
    text = re.sub(r"(?<!\d)(?:\+98|0098|0)(?:[\s()-]*[0-9]){10}(?!\d)", " ", text)
    return _text(text)[:1000] or None


@tool("Read vacancy requirements")
async def ee_job(job_id: JobId) -> dict:
    """Read one vacancy's dates, requirements, benefits and published salary."""
    r = await _api(f"/jobs/k{job_id}")
    if not isinstance(r, dict) or r.get("uuid") != job_id or not isinstance(r.get("title"), str):
        raise ToolError("E-Estekhdam did not return this vacancy.")
    employer = r.get("employer") or {}
    result = {
        "job_id": job_id,
        "title": _text(r["title"]),
        "posted": r.get("date"),
        "deadline": r.get("validThrough"),
        "location": _text((r.get("location") or {}).get("text")),
        "employer": _text(employer.get("name")),
        "contract_codes": r.get("contract"),
        "url": _url(r),
    }
    if r.get("type") == "html":
        result["details"] = _job_details(r.get("content") or "")
    else:
        result["requirements"] = [_text(x)[:200] for x in (r.get("otherqualifications") or [])[:12] if _text(x)]
        result["benefits"] = [_text(x)[:100] for x in (r.get("benefits") or [])[:15] if _text(x)]
        if r.get("show_salary"):
            result["salary"] = _text(r.get("salary"))
    return result


@tool("Related vacancies")
async def ee_similar(job_id: JobId, limit: Annotated[int, Field(ge=1, le=5)] = 5) -> dict:
    """Find up to five related job ads shown on a vacancy page."""
    rows = _rows(await _api(f"/related-jobs/jobs/{job_id}", body={}), "uuid", "title")
    return {"jobs": [_card(x) for x in rows[:limit]]}


@tool("Featured government hiring")
async def ee_government() -> dict:
    """List featured public hiring announcements with the site's status tags."""
    data = await _api("/home/government-jobs")
    if not isinstance(data, dict):
        raise ToolError("E-Estekhdam did not return government announcements.")
    rows = []
    for item in _rows(data.get("items"), "title")[:20]:
        numbers = parse_qs(urlsplit(item.get("url") or "").query).get("p", [])
        url = f"{SITE}/?p={numbers[0]}" if numbers and numbers[0].isdigit() else None
        rows.append({"title": _text(item["title"]), "tags": item.get("tags"), "url": url})
    return {"posts": rows}
