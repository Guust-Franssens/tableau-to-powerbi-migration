"""Synthetic REST pages exercised through the capture and assessment entry points."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import assess_estate  # noqa: E402  # pylint: disable=wrong-import-position
import capture_tableau_oracle as oracle  # noqa: E402  # pylint: disable=wrong-import-position


def _page(kind: str, number: int, size: int, total: int, rows: list[dict]) -> dict:
    return {
        "pagination": {"pageNumber": str(number), "pageSize": str(size), "totalAvailable": str(total)},
        kind: {kind[:-1]: rows},
    }


def _large_pages() -> dict[str, dict]:
    books = [{"id": f"w{i}", "name": f"Book {i}"} for i in range(1001)]
    views = [{"id": f"v{i}", "workbook": {"id": "w0" if i < 999 else "w1000"}} for i in range(1002)]
    return {
        "/sites/site/views?pageSize=1000&pageNumber=1": _page("views", 1, 1000, 1002, views[:1000]),
        "/sites/site/views?pageSize=1000&pageNumber=2": _page("views", 2, 1000, 1002, views[1000:]),
        "/sites/site/workbooks?pageSize=1000&pageNumber=1": _page("workbooks", 1, 1000, 1001, books[:1000]),
        "/sites/site/workbooks?pageSize=1000&pageNumber=2": _page("workbooks", 2, 1000, 1001, books[1000:]),
    }


def test_capture_joins_late_workbook_and_split_views_before_limiting() -> None:
    """The exact ID and caption both require page two, but the first match is on page one."""
    pages = _large_pages()
    site = Mock(site_id="site", get_json=Mock(side_effect=pages.__getitem__))
    selected, names = oracle.select_views(site, None, 0, ["w1000"])
    assert [v["id"] for v in selected] == ["v999", "v1000", "v1001"]
    assert names["w1000"] == "Book 1000"
    assert site.get_json.call_args_list == [call(url) for url in pages]
    limited, _ = oracle.select_views(site, ["book 1000"], 2)
    assert [v["id"] for v in limited] == ["v999", "v1000"]


def test_empty_and_singleton_inventories() -> None:
    """No continuation for single pages whose reported total they already cover."""
    site = Mock(site_id="site")
    site.get_json.side_effect = [
        {"pagination": {"totalAvailable": 0}, "views": {}},
        {"pagination": {"totalAvailable": "1"}, "workbooks": {"workbook": {"id": "w", "name": "One"}}},
    ]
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


@pytest.mark.parametrize(
    ("bad", "error", "message"),
    [
        (RuntimeError("HTTP 503"), RuntimeError, "HTTP 503"),
        (_page("views", 2, 1, 2, [{"id": "V0"}]), ValueError, "duplicate inventory ID"),
        (_page("views", 2, 1, 2, []), ValueError, "inconsistent inventory page"),
        (_page("views", 2, 1, 3, [{"id": "v1"}]), ValueError, "inconsistent inventory page"),
        (_page("views", 1, 1, 2, [{"id": "v1"}]), ValueError, "inconsistent inventory page"),
        (
            {"pagination": {"pageNumber": "2", "pageSize": "1"}, "views": {"view": [{"id": "v1"}]}},
            ValueError,
            "inconsistent inventory page",
        ),
    ],
    ids=["http-error", "duplicate", "empty", "wrong-total", "wrong-number", "missing-total"],
)
def test_early_match_does_not_excuse_bad_later_views_page(bad: object, error: type[Exception], message: str) -> None:
    """A successful first match must not mask an incomplete view inventory, even at limit one."""
    first = _page("views", 1, 1, 2, [{"id": "v0", "workbook": {"id": "w0"}}])
    site = Mock(site_id="site", get_json=Mock(side_effect=[first, bad]))
    with pytest.raises(error, match=message):
        oracle.select_views(site, None, 1, ["w0"])


def test_early_match_does_not_excuse_bad_later_workbook_page() -> None:
    """The one view joins an early workbook, so only the unread late workbook page can fail the call."""
    site = Mock(site_id="site")
    site.get_json.side_effect = [
        _page("views", 1, 1, 1, [{"id": "v0", "workbook": {"id": "w0"}}]),
        _page("workbooks", 1, 1, 2, [{"id": "w0", "name": "Book 0"}]),
        _page("workbooks", 2, 1, 2, [{"id": "W0", "name": "Book 1"}]),
    ]
    with pytest.raises(ValueError, match="duplicate inventory ID"):
        oracle.select_views(site, None, 1, ["w0"])


@pytest.mark.parametrize("total", [True, 1_000_001])
def test_capture_refuses_unbounded_first_page(total: int | bool) -> None:
    """A full first page with a boolean or over-limit total is not evidence of completeness."""
    site = Mock(site_id="site")
    first = next(iter(_large_pages().values()))
    first["pagination"]["totalAvailable"] = total
    site.get_json.side_effect = [first]
    with pytest.raises(ValueError, match="inventory"):
        oracle.list_views(site)


@pytest.fixture(name="survey")
def _survey() -> assess_estate.Site:
    return assess_estate.Site(
        {
            "TABLEAU_SERVER_URL": "https://invalid.example",
            "TABLEAU_SITE": "site",
            "TABLEAU_PAT_NAME": "synthetic",
            "TABLEAU_PAT_SECRET": "synthetic",
        }
    )


@pytest.mark.parametrize("total", [2, 1001])
def test_assessment_reports_short_or_over_bound_listing(survey: assess_estate.Site, total: int) -> None:
    """Preserve the usage query, accepted prefix and actual failure page under a server cap."""
    path = "/sites/site/views?includeUsageStatistics=true"
    pages = [_page("views", 1, 1, total, [{"id": "v"}]), _page("views", 2, 1, total, [])]
    with patch.object(survey, "_raw", side_effect=[(200, json.dumps(page).encode()) for page in pages]) as fetch:
        rows, error = survey.paged(path, "views", "view")
    assert rows == [{"id": "v"}]
    failed = 2 if total == 2 else 1
    assert error["page"] == failed and "incomplete" in error["error"]
    assert [c.args[1] for c in fetch.call_args_list] == [
        f"{path}&pageSize=1000&pageNumber={i}" for i in range(1, failed + 1)
    ]


@pytest.mark.parametrize(
    ("first", "second", "complete"),
    [
        ({"totalAvailable": 2}, {"totalAvailable": 2}, True),
        ({"pageNumber": 1, "totalAvailable": 2}, {"pageNumber": "2", "totalAvailable": 2}, True),
        ({"pageNumber": 1, "totalAvailable": 2}, {"pageNumber": 3, "totalAvailable": 2}, False),
        ({"pageNumber": 1, "totalAvailable": 2}, {"totalAvailable": 2}, False),
        ({"totalAvailable": 2}, {"pageNumber": 2, "totalAvailable": 2}, False),
        ({"totalAvailable": 2}, {"pageNumber": 2, "pageSize": 1, "totalAvailable": 2}, False),
    ],
    ids=["total-only", "numbered", "wrong-number", "number-dropped", "number-appears", "size-appears"],
)
def test_assessment_pages_repeat_the_first_page_shape(
    survey: assess_estate.Site, first: dict, second: dict, complete: bool
) -> None:
    """A survey may omit page size, but later pages must keep the shape the first page established."""
    pages = [{"pagination": p, "users": {"user": {"id": u}}} for p, u in ((first, "a"), (second, "b"))]
    with patch.object(survey, "_raw", side_effect=[(200, json.dumps(page).encode()) for page in pages]):
        rows, error = survey.paged("/groups/g/users", "users", "user")
    if complete:
        assert (rows, error) == ([{"id": "a"}, {"id": "b"}], None)
    else:
        assert rows == [{"id": "a"}] and error["page"] == 2


@pytest.mark.parametrize("pagination", [{"totalAvailable": 2}, {"pageNumber": 1, "totalAvailable": 2}])
def test_capture_refuses_larger_total_without_page_size(pagination: dict) -> None:
    """Only assessment may infer the size of a total-only first page; capture stays strict."""
    page = {"pagination": pagination, "views": {"view": [{"id": "a"}]}}
    site = Mock(site_id="site", get_json=Mock(side_effect=[page]))
    with pytest.raises(ValueError, match="incomplete first inventory page"):
        oracle.list_views(site)


@pytest.mark.parametrize(
    "pagination",
    [None, {}, {"pageNumber": "1"}, {"pageSize": 2}, {"pageNumber": 1, "pageSize": 2}],
    ids=["absent", "empty", "number-only", "size-only", "short-numbered-and-sized"],
)
def test_first_page_without_total_is_unprovable_even_when_short(survey: assess_estate.Site, pagination: dict) -> None:
    """Both readers require a valid total; a short or empty page is not evidence of completeness."""
    page = {"views": {"view": [{"id": "v"}]}}
    if pagination is not None:
        page["pagination"] = pagination
    site = Mock(site_id="site", get_json=Mock(side_effect=[page]))
    with pytest.raises(ValueError, match="unprovable inventory pagination"):
        oracle.list_views(site)
    with patch.object(survey, "_raw", side_effect=[(200, json.dumps(page).encode())]):
        rows, error = survey.paged("/views", "views", "view")
    assert rows == [{"id": "v"}] and error["page"] == 1


def test_duplicate_total_is_rejected_at_decode_not_overwritten(survey: assess_estate.Site) -> None:
    """Both readers must see the conflicting fields before JSON turns them into one."""
    first = b'{"views":{"view":[{"id":"a"}]},"pagination":{"pageNumber":1,"pageSize":1,"totalAvailable":2}}'
    last = (
        b'{"views":{"view":[{"id":"b"}]},"pagination":{"pageNumber":2,"pageSize":1,'
        b'"totalAvailable":3,"totalAvailable":2}}'
    )
    capture = Mock()
    capture.retry.max_attempts = 1
    capture._request.return_value = (200, last, {})  # pylint: disable=protected-access
    with pytest.raises(ValueError, match="duplicate REST response field"):
        oracle.TableauSession.get_json(capture, "/views")
    with patch.object(survey, "_raw", side_effect=[(200, first), (200, last)]):
        rows, error = survey.paged("/views", "views", "view")
    assert rows == [{"id": "a"}] and error["page"] == 2 and error["error"] == "invalid inventory JSON"


def test_unbound_view_is_not_a_confirmed_nonmatch() -> None:
    """A later orphan must not disappear behind a filter or limit."""
    pages = _large_pages()
    del pages["/sites/site/views?pageSize=1000&pageNumber=2"]["views"]["view"][0]["workbook"]
    site = Mock(site_id="site", get_json=Mock(side_effect=pages.__getitem__))
    with pytest.raises(ValueError, match="cannot be matched"):
        oracle.select_views(site, None, 1, ["w0"])
