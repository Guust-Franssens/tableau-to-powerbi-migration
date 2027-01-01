"""Read-only, non-authoritative projections of synthetic package-local review history."""

from pathlib import Path

import pytest

import test_iteration_receipt as cases
from test_iteration_receipt import (
    _finalize,
    _iterate,
    _literal_v2_pending,
    _options,
    _path,
    _review,
    _revise_report,
    _v4_finding,
    receipt,
)

offline_desktop_observation = cases.offline_desktop_observation


@pytest.fixture(name="package")
def package_fixture(tmp_path: Path) -> Path:
    """Use the synthetic producer with offline Desktop observations and real retained PNGs."""
    return cases.build_package(tmp_path)


def test_recorded_review_is_a_closed_projection_not_sign_off(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep whole-page and mixed visual judgements distinct, without exposing source fields."""
    assert receipt.recorded_review(package) is None
    pending = _iterate(package, schema_version=4, reviewer="private-reviewer")
    review = _review(pending, status="layout_match", findings=[_v4_finding(detail="private detail")])
    review["pages"][0]["visual_results"][0]["status"] = "mismatch"
    _finalize(package, pending, review=review)
    before = {path: path.read_bytes() for path in package.rglob("*") if path.is_file()}
    monkeypatch.setattr(receipt, "read_chain", lambda *_: pytest.fail("must not manufacture a producer pin"))
    monkeypatch.setattr(receipt.subprocess, "run", lambda *_a, **_k: pytest.fail("must not call Desktop"))
    assert receipt.recorded_review(package) == {
        "state": "final",
        "iteration": "001",
        "mode": "sign_off",
        "scope": "all_pages",
        "revision": "matches",
        "open_findings": 1,
        "pages": [
            {
                "ordinal": 1,
                "whole_page_status": "layout_match",
                "fidelity_score": 3,
                "visual_counts": {"mismatch": 1, "layout_match": 1},
                "numeric_status": "unestablished",
            },
            {
                "ordinal": 2,
                "whole_page_status": "layout_match",
                "fidelity_score": 3,
                "visual_counts": {"layout_match": 1},
                "numeric_status": "unestablished",
            },
        ],
    }
    assert {path: path.read_bytes() for path in package.rglob("*") if path.is_file()} == before
    _revise_report(package)
    assert receipt.recorded_review(package)["revision"] == "stale"
    monkeypatch.setattr(receipt.filesystem, "_hash_file", lambda _: None)
    assert receipt.recorded_review(package)["revision"] == "unknown"


def test_pending_head_supersedes_prior_review_and_broken_history_is_not_skipped(package: Path) -> None:
    """A subset selects by page identity, and neither a pending nor a damaged chain falls back."""
    options = _options(page_ids=frozenset({cases.SECOND}))
    first = _finalize(package, _iterate(package, options=options))
    summary = receipt.recorded_review(package)
    assert (summary["mode"], summary["scope"], summary["open_findings"]) == ("triage", "subset", 0)
    assert summary["pages"] == [
        {
            "ordinal": 1,
            "whole_page_status": "unverified",
            "fidelity_score": None,
            "visual_counts": {"unverified": 1},
            "numeric_status": "unestablished",
        }
    ]
    _iterate(package, schema_version=4, previous=first)
    assert receipt.recorded_review(package) == {
        "state": "pending",
        "iteration": "002",
        "mode": "sign_off",
        "scope": "all_pages",
        "revision": "matches",
        "open_findings": None,
        "pages": [],
    }
    path = _path(package)
    path.write_bytes(path.read_bytes() + b" ")
    assert receipt.recorded_review(package) == {"state": "unassessable"}


def test_legacy_review_does_not_invent_measurements_or_scores(package: Path) -> None:
    """V2 only recorded unverified per-visual numeric judgements."""
    _finalize(package, _literal_v2_pending(package))
    pages = receipt.recorded_review(package)["pages"]
    assert [(row["numeric_status"], row["fidelity_score"]) for row in pages] == [("unverified", None)] * 2


def test_unusable_receipt_never_reflects_input(package: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reject missing numeric slots, another unit's receipt, damaged PNG bytes and invalid JSON."""
    final = _finalize(package, _iterate(package, schema_version=4))
    path = _path(package)
    generated = final["generated"]
    for changes in ({"numeric_evidence": []}, {"artifact": {**generated["artifact"], "unit": "private-other"}}):
        cases.write_json(path, {**final, "generated": {**generated, **changes}})
        assert receipt.recorded_review(package) == {"state": "unassessable"}
    cases.write_json(path, final)
    (path.parent / generated["pages"][0]["powerbi"]["path"]).write_bytes(b"private-image")
    assert receipt.recorded_review(package) == {"state": "unassessable"}
    path.write_bytes(b"private-text\xff")
    assert receipt.recorded_review(package) == {"state": "unassessable"}
    assert capsys.readouterr() == ("", "")


def test_aliased_receipt_is_refused_before_reading(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even a canonical receipt name must not be a hardlink to an outside file."""
    external = tmp_path / "outside"
    external.write_bytes(b"private")
    path = _path(package)
    path.parent.mkdir(parents=True)
    path.hardlink_to(external)
    monkeypatch.setattr(Path, "read_bytes", lambda _: pytest.fail("unexpected alias read"))
    assert receipt.recorded_review(package) == {"state": "unassessable"}
