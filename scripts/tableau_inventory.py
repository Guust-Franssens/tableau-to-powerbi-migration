"""
purpose: Read a bounded Tableau REST inventory through the caller's authenticated JSON fetch.
usage:   from tableau_inventory import Inventory
internal-reason: Shared by assessment, reference capture and provenance; no standalone entry point.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, NamedTuple

INVENTORY_PAGE_SIZE = 1000
INVENTORY_MAX_PAGES = 1000


def inventory_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """No authority-bearing REST object may silently replace a duplicate field."""
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate REST response field")
    return record


class Pagination(NamedTuple):
    """Only bounded numeric facts, distinguishing absent fields from invalid ones."""

    number: int | None
    size: int | None
    total: int | None
    invalid: int


def _pagination_count(value: object) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 1 << 63:
        return value
    return None


def pagination(metadata: object) -> Pagination:
    """Parse REST decimal strings or integers without copying response text into diagnostics."""
    if not isinstance(metadata, dict):
        return Pagination(None, None, None, 1)
    counts = {
        key: _pagination_count(metadata[key]) for key in ("pageNumber", "pageSize", "totalAvailable") if key in metadata
    }
    return Pagination(
        counts.get("pageNumber"),
        counts.get("pageSize"),
        counts.get("totalAvailable"),
        sum(value is None for value in counts.values()),
    )


class Inventory:
    """One listing, never a cross-request cache. Assessment retains the prefix on failure."""

    def __init__(self, fetch: Callable[[str], dict], path: str, collection: str, item: str) -> None:
        self._fetch = fetch
        self._prefix = f"{path}{'&' if '?' in path else '?'}pageSize={INVENTORY_PAGE_SIZE}&pageNumber="
        self._collection = collection
        self._item = item
        self._seen: set[str] = set()
        self.rows: list[dict[str, Any]] = []
        self.number = 1

    def _page(self) -> tuple[list[dict], object]:
        document = self._fetch(f"{self._prefix}{self.number}")
        if not isinstance(document, dict) or not isinstance(document.get(self._collection), dict):
            raise ValueError("invalid inventory response")
        rows = document[self._collection].get(self._item, [])
        rows = ([rows] if rows else []) if isinstance(rows, dict) else rows
        if not isinstance(rows, list):
            raise ValueError("invalid inventory rows")
        for row in rows:
            luid = row.get("id") if isinstance(row, dict) else None
            if not isinstance(luid, str) or not luid or luid != luid.strip() or luid.casefold() in self._seen:
                raise ValueError("invalid or duplicate inventory ID")
            self._seen.add(luid.casefold())
        return rows, document.get("pagination", {})

    def first(self) -> object:
        """Let provenance classify even a contradictory first page as numeric evidence."""
        batch, metadata = self._page()
        self.rows.extend(batch)
        return metadata

    def finish(self, total: int, size: int, first: Pagination | None = None) -> None:
        """Continue only a full first page, requiring exact coverage and stable page metadata.

        Later pages must repeat the first page's shape, so a total-only survey never gains a size mid-listing.
        """
        first = first or Pagination(1, size, total, 0)
        pages = (total + size - 1) // size
        if pages > INVENTORY_MAX_PAGES:
            raise ValueError("inventory exceeds page limit")
        for self.number in range(2, pages + 1):
            batch, metadata = self._page()
            expected = first._replace(number=self.number) if first.number is not None else first
            if pagination(metadata) != expected or len(batch) != min(size, total - len(self.rows)):
                raise ValueError("inconsistent inventory page")
            self.rows.extend(batch)

    def read(self, *, allow_implicit_size: bool = False) -> list[dict[str, Any]]:
        """Require coverage before selection. Assessment also surveys legacy total-only pages."""
        page = pagination(self.first())
        count = len(self.rows)
        size = INVENTORY_PAGE_SIZE if page.size is None else page.size
        if page.invalid or page.number not in (None, 1) or not 0 < size <= INVENTORY_PAGE_SIZE or count > size:
            raise ValueError("invalid inventory pagination")
        if page.number is not None and page.size is None and page.total is None:
            raise ValueError("unprovable inventory pagination")
        if page.total == count or (page.total is None and count < size):
            return self.rows
        if page.total is None or page.total < count or not count:
            raise ValueError("incomplete inventory")
        total_only = allow_implicit_size and page.size is None
        if not total_only and (page.number != 1 or page.size != count):
            raise ValueError("incomplete first inventory page")
        self.finish(page.total, count, page)
        return self.rows
