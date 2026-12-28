"""Synthetic REST pages exercised through the capture and assessment entry points."""

import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import assess_estate  # noqa: E402  # pylint: disable=wrong-import-position
import capture_tableau_oracle as oracle  # noqa: E402  # pylint: disable=wrong-import-position


def _page(kind: str, number: int, size: int, total: int, rows: list[dict]) -> dict:
    return {
        "pagination": {"pageNumber": str(number), "pageSize": str(size), "totalAvailable": str(total)},
        kind: {kind[:-1]: rows},
    }


def _large_site() -> Mock:
    books = [{"id": f"w{i}", "name": f"Book {i}"} for i in range(1001)]
    views = [{"id": f"v{i}", "workbook": {"id": "w0" if i < 999 else "w1000"}} for i in range(1002)]
    site = Mock(site_id="site")
    site.get_json.side_effect = [
        _page("views", 1, 1000, 1002, views[:1000]),
        _page("views", 2, 1000, 1002, views[1000:]),
        _page("workbooks", 1, 1000, 1001, books[:1000]),
        _page("workbooks", 2, 1000, 1001, books[1000:]),
    ]
    return site


def test_capture_joins_late_workbook_and_split_views_before_limiting() -> None:
    """The exact ID and caption both require page two, but the first match is on page one."""
    site = _large_site()
    selected, names = oracle.select_views(site, None, 0, ["w1000"])
    assert [v["id"] for v in selected] == ["v999", "v1000", "v1001"]
    assert names["w1000"] == "Book 1000"
    assert site.get_json.call_args_list == [
        call(f"/sites/site/{kind}?pageSize=1000&pageNumber={number}")
        for kind in ("views", "workbooks")
        for number in (1, 2)
    ]
    limited, _ = oracle.select_views(_large_site(), ["book 1000"], 2)
    assert [v["id"] for v in limited] == ["v999", "v1000"]


def test_empty_and_singleton_inventories() -> None:
    """No continuation for short, uncontradicted single pages."""
    site = Mock(site_id="site")
    site.get_json.side_effect = [{"views": {}}, {"workbooks": {"workbook": {"id": "w", "name": "One"}}}]
    assert oracle.select_views(site, None, 0, ["w"]) == ([], {"w": "One"})


def test_recovery_finds_a_late_view_and_workbook_on_capped_pages() -> None:
    """Recovery rechecks a specific published view, not the first result on the site."""
    site = Mock(site_id="site")
    target = {"id": "late", "workbook": {"id": "w"}, "updatedAt": "revision"}
    site.get_json.side_effect = [
        _page("views", 1, 1, 2, [{"id": "other", "workbook": {"id": "x"}}]),
        _page("views", 2, 1, 2, [target]),
        _page("workbooks", 1, 1, 2, [{"id": "x", "name": "Other"}]),
        _page("workbooks", 2, 1, 2, [{"id": "w", "name": "Wanted"}]),
    ]
    manifest = {"views": [{"view_luid": "late", "workbook_luid": "w", "updated_at": "revision"}]}
    source = oracle.RecoverySource(Path("group.json"), Path("."), manifest, "digest")
    targets = ({"late": frozenset({"data"})}, set(), 1)
    plan = oracle._build_recovery_plan(site, [source], targets, {})  # pylint: disable=protected-access
    assert plan.views == [target] and plan.metadata["workbook_names"] == {"w": "Wanted"}


@pytest.mark.parametrize("kind", ["views", "workbooks"])
@pytest.mark.parametrize("defect", ["failed", "duplicate", "empty", "changed-total", "wrong-number", "missing-total"])
def test_early_match_does_not_excuse_bad_later_page(kind: str, defect: str) -> None:
    """A successful first match must not mask an incomplete inventory, even at limit one."""
    site = _large_site()
    pages = list(site.get_json.side_effect)
    index = 1 if kind == "views" else 3
    last = pages[index]
    rows = last[kind][kind[:-1]]
    if defect == "failed":
        pages[index] = RuntimeError("HTTP 503")
    elif defect == "duplicate":
        rows[0]["id"] = "V0" if kind == "views" else "W0"
    elif defect == "empty":
        rows.clear()
    elif defect == "changed-total":
        last["pagination"]["totalAvailable"] = 1004
    elif defect == "wrong-number":
        last["pagination"]["pageNumber"] = 1
    else:
        del last["pagination"]["totalAvailable"]
    site.get_json.side_effect = pages
    with pytest.raises((ValueError, RuntimeError), match="inventory|HTTP 503"):
        oracle.select_views(site, None, 1, ["w0"])


@pytest.mark.parametrize("total", [None, True, 1_000_001])
def test_capture_refuses_unprovable_or_unbounded_first_page(total: int | None) -> None:
    """A full first page without a usable total is not evidence of completeness."""
    site = _large_site()
    first = next(site.get_json.side_effect)
    if total is None:
        del first["pagination"]["totalAvailable"]
    else:
        first["pagination"]["totalAvailable"] = total
    site.get_json.side_effect = [first]
    with pytest.raises(ValueError, match="inventory"):
        oracle.list_views(site)


@pytest.mark.parametrize("total", [2, 1001])
def test_assessment_reports_short_or_over_bound_listing(total: int) -> None:
    """Preserve the usage query, accepted prefix and actual failure page under a server cap."""
    site = Mock(spec=assess_estate.Site)
    path = "/sites/site/views?includeUsageStatistics=true"
    site.scrub_text.return_value = path
    site.get_checked.side_effect = [
        (_page("views", 1, 1, total, [{"id": "v"}]), None),
        (_page("views", 2, 1, total, []), None),
    ]
    rows, error = assess_estate.Site.paged(site, path, "views", "view")
    assert rows == [{"id": "v"}]
    failed = 2 if total == 2 else 1
    assert error["page"] == failed and "incomplete" in error["error"]
    assert site.get_checked.call_args_list == [
        call(f"{path}&pageSize=1000&pageNumber={i}") for i in range(1, failed + 1)
    ]


def test_assessment_follows_total_only_pages() -> None:
    """A legacy survey response can omit both page number and page size."""
    site = Mock(spec=assess_estate.Site)
    site.get_checked.side_effect = [
        ({"pagination": {"totalAvailable": 2}, "users": {"user": {"id": user}}}, None) for user in ("a", "b")
    ]
    assert assess_estate.Site.paged(site, "/groups/g/users", "users", "user") == ([{"id": "a"}, {"id": "b"}], None)
