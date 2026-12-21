"""Synchronous TP-LINK resource centre helpers (urllib; no aiohttp)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import quote

from .firmware import (
    REQUEST_HEADERS,
    SEARCH_PAGE_SIZE,
    SEARCH_PAGES,
    SEARCH_URL,
    Package,
    parse_title,
    search_keyword,
)


def find_latest(model: str, hardware: str) -> Package | None:
    latest = None
    for page in range(1, SEARCH_PAGES + 1):
        body = {
            "crossFilter": [],
            "formats": ["zip", "rar"],
            "productClassIds": None,
            "pageIndex": page,
            "pageSize": SEARCH_PAGE_SIZE,
            "sortOrder": "DEFAULT",
            "orderDirection": "DESC",
            "isMaterial": True,
            "keyword": search_keyword(model),
            "tagIds": None,
        }
        request = urllib.request.Request(
            SEARCH_URL,
            data=json.dumps(body).encode(),
            headers={**REQUEST_HEADERS, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode())
        if data.get("errorCode") != 0:
            raise RuntimeError(f"search failed: {data.get('message')}")
        items = data["result"]["collection"]
        for item in items:
            if item.get("softwareType") != "UPGRADE_SOFT":
                continue
            package = parse_title(item["title"], item["url"])
            if package is None or package.model != model or package.hardware != hardware:
                continue
            if latest is None or package.version > latest.version:
                latest = package
        if len(items) < SEARCH_PAGE_SIZE:
            break
    return latest


def download_package(url: str) -> bytes:
    request = urllib.request.Request(
        quote(url, safe=":/"),
        headers=REQUEST_HEADERS,
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return response.read()
