"""Collect source metadata returned by native and public web tools for reply display."""
from __future__ import annotations

from urllib.parse import urlsplit



def _text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _site(site_name: object, url: str, icon: object = "") -> str:
    return _text(site_name, 100) or _host(url) or "网页"


def _entry(
    url: object,
    title: object = "",
    *,
    published_at: object = "",
    site_name: object = "",
    site_icon: object = "",
    source: str = "web",
) -> dict[str, str] | None:
    if not isinstance(url, str):
        return None
    url = url.strip()
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    result = {
        "url": url,
        "title": _text(title, 300) or _host(url),
        "site_name": _site(site_name, url),
        "published_at": _text(published_at, 60),
        "source": source,
    }
    icon = _text(site_icon, 1000)
    if icon.startswith(("http://", "https://")):
        result["site_icon"] = icon
    return result


def normalize_sources(items: object, limit: int = 12) -> list[dict[str, str]]:
    """Keep real HTTP(S) sources only, one entry per URL, preserving first-seen order."""
    if not isinstance(items, (list, tuple)):
        return []
    result: list[dict[str, str]] = []
    positions: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        key = url.split("#", 1)[0].rstrip("/")
        entry = _entry(
            url, item.get("title", item.get("name")),
        published_at=item.get("published_at", item.get("published_date", item.get("page_age", ""))),
            site_name=item.get("site_name", item.get("site")), site_icon=item.get("site_icon", item.get("icon")),
            source=str(item.get("source") or "web"),
        )
        if not entry:
            continue
        if key in positions:
            previous = result[positions[key]]
            if entry.get("published_at") and not previous.get("published_at"):
                previous["published_at"] = entry["published_at"]
            if entry.get("site_icon") and not previous.get("site_icon"):
                previous["site_icon"] = entry["site_icon"]
            if entry.get("source") == "web.fetch":
                previous["source"] = "web.fetch"
            continue
        if len(result) >= limit:
            continue
        positions[key] = len(result)
        result.append(entry)
    return result


def merge_sources(*groups: object) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    for group in groups:
        merged.extend(normalize_sources(group))
    return normalize_sources(merged)


def sources_from_public_result(operation: str, result: object) -> list[dict[str, str]]:
    if not isinstance(result, dict):
        return []
    if operation == "web.search":
        return normalize_sources(result.get("results"), limit=8)
    if operation == "web.fetch":
        source = result.get("source")
        return normalize_sources([{
            "url": source, "title": result.get("title"), "published_at": result.get("published_at"),
            "site_name": result.get("site_name"), "site_icon": result.get("site_icon"), "source": "web.fetch",
        }], limit=1)
    return []


def sources_from_native_call(call: object) -> list[dict[str, str]]:
    if not isinstance(call, dict) or call.get("status") not in {None, "completed"}:
        return []
    if call.get("kind") in {"image_search", "deep_image_search"}:
        return []
    found: list[dict[str, str]] = []
    action = call.get("action") if isinstance(call.get("action"), dict) else {}
    for item in call.get("sources") or action.get("sources") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") not in {None, "url"}:
            continue
        found.extend(normalize_sources([{
            "url": item.get("url"), "title": item.get("title", item.get("name")),
            "published_at": item.get("published_at", item.get("published_date", item.get("page_age", ""))),
            "site_name": item.get("site_name"), "site_icon": item.get("site_icon"), "source": "native",
        }], limit=8))
    page = call.get("page") if isinstance(call.get("page"), dict) else action.get("page")
    if not isinstance(page, dict) and action.get("type") in {"open_page", "openPage", "read_link", "find_in_page", "findInPage"}:
        page = {"url": action.get("url"), "title": call.get("title", action.get("title", "")), "published_at": call.get("published_at", "")}
    if isinstance(page, dict) and page.get("url"):
        found.extend(normalize_sources([{
            "url": page.get("url"), "title": page.get("title", call.get("title")),
            "published_at": page.get("published_at", page.get("published_date", "")),
            "site_name": page.get("site_name"), "site_icon": page.get("site_icon"), "source": "native",
        }], limit=1))
    return found


def sources_from_native_payload(payload: object) -> list[dict[str, str]]:
    """Extract display metadata from native search responses without inventing fields."""
    found: list[dict[str, str]] = []

    def walk(value: object) -> None:
        if isinstance(value, list):
            for item in value:
                walk(item)
            return
        if not isinstance(value, dict):
            return
        kind = value.get("type")
        if kind == "webSearch":
            found.extend(sources_from_web_item(value))
        if kind in {"web_search_call", "web_search_result", "web_fetch_result"}:
            if kind == "web_search_call":
                call_sources = sources_from_native_call(value)
                if call_sources:
                    found.extend(call_sources)
                action = value.get("action") if isinstance(value.get("action"), dict) else {}
                if isinstance(action.get("sources"), list):
                    found.extend(normalize_sources([
                        item for item in action["sources"] if isinstance(item, dict) and item.get("type") in {None, "url"}
                    ], limit=12))
            elif kind == "web_search_result":
                found.extend(normalize_sources([{**value, "source": "native"}], limit=1))
            else:
                page = value.get("content") if isinstance(value.get("content"), dict) else {}
                found.extend(normalize_sources([{
                    "url": value.get("url"), "title": page.get("title"), "published_at": value.get("published_at"),
                    "source": "native",
                }], limit=1))
        for key in ("server_tool_calls",):
            calls = value.get(key)
            if isinstance(calls, list):
                for step in calls:
                    if isinstance(step, dict):
                        for call in step.get("calls") or []:
                            if isinstance(call, dict):
                                found.extend(sources_from_native_call(call))
        if isinstance(value.get("sources"), list) and value.get("type") in {None, "url"}:
            found.extend(normalize_sources([value], limit=1))
        annotations = value.get("annotations")
        if isinstance(annotations, list):
            for annotation in annotations:
                if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                    continue
                citation = annotation.get("url_citation") if isinstance(annotation.get("url_citation"), dict) else annotation
                found.extend(normalize_sources([{
                    "url": citation.get("url"), "title": citation.get("title"),
                    "published_at": citation.get("published_at", citation.get("published_date", "")), "source": "native",
                }], limit=1))
        if kind in {"web_search_tool_result", "web_fetch_tool_result"}:
            content = value.get("content")
            for item in content if isinstance(content, list) else ([content] if isinstance(content, dict) else []):
                if not isinstance(item, dict) or item.get("type") in {"web_search_tool_result_error", "web_fetch_tool_result_error"}:
                    continue
                if item.get("type") == "web_search_result":
                    found.extend(normalize_sources([{**item, "source": "native"}], limit=8))
                elif item.get("type") == "web_fetch_result":
                    page = item.get("content") if isinstance(item.get("content"), dict) else {}
                    found.extend(normalize_sources([{
                        "url": item.get("url"), "title": page.get("title"), "published_at": item.get("published_at"),
                        "source": "native",
                    }], limit=1))
        for key, item in value.items():
            if key not in {"annotations"}:
                walk(item)

    walk(payload)
    return normalize_sources(found, limit=12)

def sources_from_web_item(item: object) -> list[dict[str, str]]:
    """Read Codex app-server webSearch items (action, sources/results, citations)."""
    if not isinstance(item, dict):
        return []
    if item.get("type") not in {"webSearch", "web_search_call"}:
        return []
    found: list[dict[str, str]] = []
    for key in ("results", "sources"):
        values = item.get(key)
        if isinstance(values, list):
            found.extend(normalize_sources([
                value for value in values if isinstance(value, dict) and value.get("type") in {None, "url"}
            ], limit=12))
    action = item.get("action") if isinstance(item.get("action"), dict) else {}
    if isinstance(action.get("sources"), list):
        found.extend(normalize_sources(action["sources"], limit=12))
    if isinstance(action.get("results"), list):
        found.extend(normalize_sources(action["results"], limit=12))
    if action.get("type") in {"open_page", "openPage", "open_page"} and action.get("url"):
        found.extend(normalize_sources([{"url": action["url"], "title": item.get("title", action.get("title")), "published_at": action.get("published_at", "")}], limit=1))
    return found
