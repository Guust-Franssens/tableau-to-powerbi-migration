"""Regression tests for explicit Server intent in ``capture_tableau_reference.py``.

Also covers the ``manual`` provider — the whole of the bring-your-own-screenshots route (issue #519).
Everything a user drops into ``reference/`` must be ACCOUNTED FOR: adopted, or named in the output
with the reason it was not. A rejected file that produces no artifact, no log line and no exit-code
difference is this repository's dominant defect class, and it fires on the first thing a first-time
user tries.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import capture_tableau_reference as capture  # noqa: E402  # pylint: disable=wrong-import-position
import check_reference_readiness as readiness  # noqa: E402  # pylint: disable=wrong-import-position
from test_check_reference_readiness import (  # noqa: E402  # pylint: disable=wrong-import-position
    UNIT_LUID,
    build_unit,
    write_oracle,
    write_png,
    write_reference,
    write_report,
    write_workbook,
)


def _png(path: Path, width: int = 1440, height: int = 900, payload: int = 900) -> Path:
    """A structurally valid PNG of a chosen pixel size and a chosen (small) byte size."""
    header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"\x00" * payload)
    return path


def _spec(slug_dir: Path, dashboards: tuple[str, ...] = ("Detail",), worksheets: tuple[str, ...] = ()) -> None:
    slug_dir.mkdir(parents=True, exist_ok=True)
    (slug_dir / "migration-spec.json").write_text(
        json.dumps(
            {
                "dashboards": [{"name": name} for name in dashboards],
                "worksheets": [{"name": name} for name in worksheets],
            }
        ),
        encoding="utf-8",
    )


def _write_embedded_thumbnail(slug_dir: Path) -> None:
    """Create a minimal workbook carrying an embedded thumbnail."""
    source_dir = slug_dir / "source"
    source_dir.mkdir(parents=True)
    png = base64.b64encode(b"\x89PNG\r\n\x1a\ncached-render").decode("ascii")
    (source_dir / "book.twb").write_text(
        f"<workbook><thumbnails><thumbnail name='Sheet 1'>{png}</thumbnail></thumbnails></workbook>",
        encoding="utf-8",
    )


def test_process_server_env_does_not_preempt_offline_cli_capture(tmp_path: Path, monkeypatch) -> None:
    """Inherited process credentials are inert without the CLI intent flag."""
    slug_dir = tmp_path / "workbook"
    _write_embedded_thumbnail(slug_dir)
    monkeypatch.setenv("TABLEAU_SERVER_URL", "https://unrelated.invalid")
    monkeypatch.delenv("TABLEAU_PAT_SECRET", raising=False)

    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dashboards"][0]["states"][0]["provider"] == "embedded_thumbnail"


def test_explicit_server_cli_request_does_not_reuse_existing_manifest(tmp_path: Path, monkeypatch) -> None:
    """An existing offline manifest cannot bypass an explicit Server request."""
    slug_dir = tmp_path / "workbook"
    reference_dir = slug_dir / "reference"
    reference_dir.mkdir(parents=True)
    (reference_dir / "manifest.json").write_text('{"dashboards": [{"name": "stale"}]}\n', encoding="utf-8")

    def unavailable_server(_slug_dir: Path) -> list[dict] | None:
        raise NotImplementedError("not wired")

    monkeypatch.setattr(capture, "capture_server_rest", unavailable_server)

    assert capture.main([str(slug_dir), "--server-rest"]) == 3


def test_explicit_server_capture_fails_closed_on_empty_result(tmp_path: Path, monkeypatch) -> None:
    """A provider that returns no records must not fall through to offline providers."""
    slug_dir = tmp_path / "workbook"
    _write_embedded_thumbnail(slug_dir)
    monkeypatch.setattr(capture, "capture_server_rest", lambda _slug_dir: None)

    assert capture.main([str(slug_dir), "--server-rest"]) == 3
    assert not (slug_dir / "reference" / "manifest.json").exists()


def test_explicit_server_capture_fails_closed_on_provider_error(tmp_path: Path, monkeypatch) -> None:
    """Provider failures become the documented terminal exit instead of escaping."""
    slug_dir = tmp_path / "workbook"
    slug_dir.mkdir()

    def failed_server(_slug_dir: Path) -> list[dict] | None:
        raise ConnectionError("unreachable")

    monkeypatch.setattr(capture, "capture_server_rest", failed_server)

    assert capture.main([str(slug_dir), "--server-rest"]) == 3


def test_explicit_server_capture_writes_returned_records(tmp_path: Path, monkeypatch) -> None:
    """Successful Server records are written without invoking lower-fidelity providers."""
    slug_dir = tmp_path / "workbook"
    slug_dir.mkdir()
    server_records = [
        {
            "name": "Server Dashboard",
            "states": [
                {
                    "state_slug": "default",
                    "state": {},
                    "image": "server/dashboard.png",
                    "provider": "server_rest",
                    "capabilities": [
                        capture.CAP_LAYOUT,
                        capture.CAP_TEXT,
                        capture.CAP_STATE,
                        capture.CAP_REVISION,
                        capture.CAP_VALIDATION,
                    ],
                    "dimensions": {"w": 1600, "h": 1100, "dpr": 2},
                    "sha256": "server-render-sha",
                    "numeric_oracle": None,
                }
            ],
        }
    ]
    monkeypatch.setattr(capture, "capture_server_rest", lambda _slug_dir: server_records)

    def unexpected_offline_call(*_args) -> list[dict]:
        raise AssertionError("offline providers must not run after Server success")

    monkeypatch.setattr(capture, "_run_providers", unexpected_offline_call)

    assert capture.main([str(slug_dir), "--server-rest"]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dashboards"] == server_records


def test_structural_only_is_an_explicit_escape_from_requested_server_capture(tmp_path: Path, monkeypatch) -> None:
    """Structural-only must bypass even an explicit but unavailable Server provider."""
    slug_dir = tmp_path / "workbook"
    slug_dir.mkdir()

    def unexpected_server_call(_slug_dir: Path) -> None:
        raise AssertionError("structural-only must bypass an unavailable Server provider")

    monkeypatch.setattr(capture, "capture_server_rest", unexpected_server_call)

    assert capture.main([str(slug_dir), "--server-rest", "--structural-only"]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dashboards"] == []


# ---------------------------------------------------------------------------------------------
# The manual provider: bring-your-own-screenshots (issue #519)
# ---------------------------------------------------------------------------------------------


def test_a_small_but_valid_screenshot_is_adopted_and_never_silently_dropped(tmp_path: Path) -> None:
    """The headline regression: a legible dashboard PNG under the old 20 KB byte floor."""
    slug_dir = tmp_path / "workbook"
    _spec(slug_dir)
    dropped = _png(slug_dir / "reference" / "tableau-Detail.png")
    assert dropped.stat().st_size < 20000, "fixture must sit under the OLD byte floor or it proves nothing"

    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    state = manifest["dashboards"][0]["states"][0]
    assert state["provider"] == "manual"
    assert state["image"] == "tableau-Detail.png"


def test_request_only_missing_visible_pages_and_refresh_manual_files(tmp_path: Path, caplog, monkeypatch) -> None:
    """Two of five visible pages already have evidence. Keep both providers untouched on reruns."""
    bundle = tmp_path / "bundle"
    digest = build_unit(
        bundle,
        "Book",
        dashboards={"Public": ["Placed"], "Oracle": [], " Detail": []},
        worksheets=["Placed", "Trend", "Notes", "Hidden"],
    )
    hidden = readiness.engine_page_id("page-ws-Hidden")
    page = bundle / "pbip" / "Book" / "Book.Report" / "definition" / "pages" / hidden / "page.json"
    page.write_text(json.dumps({"name": hidden, "visibility": "HiddenInViewMode"}), encoding="utf-8")
    reference = write_reference(
        tmp_path,
        [("Public", "public_playwright", ["layout_grade", "text_readable"])],
        source_sha=digest,
        workbook_luid=UNIT_LUID,
    )
    oracle = write_oracle(bundle, [{"view_name": "Oracle", "view_type": "dashboard", "workbook_luid": UNIT_LUID}])
    original = {p: p.read_bytes() for p in [reference / "shot-0.png", oracle / "oracle-manifest.json"]}
    path = reference / "manifest.json"
    prior = path.read_bytes()
    args = [str(tmp_path), "--bundle", str(bundle), "--source", str(tmp_path / "assets" / "Book.twb")]
    monkeypatch.setattr(capture, "_run_providers", lambda *_: pytest.fail("Do not regenerate existing evidence"))
    assert capture.main(args) == 0
    assert caplog.text.count("Please save") == 1
    assert '1. " Detail"\n2. "Trend"\n3. "Notes"' in caplog.text
    assert '4. "' not in caplog.text and "Server" not in caplog.text and "tableau-<page>" not in caplog.text
    assert path.read_bytes() == prior

    caplog.clear()
    write_png(reference / "Public.png")
    write_png(reference / "Oracle.png")
    write_png(reference / "powerbi-Notes.png")
    added = write_png(reference / "detail.png")
    assert capture.main(args) == 0
    assert '1. "Trend"\n2. "Notes"' in caplog.text
    recorded = json.loads(path.read_bytes())
    assert recorded["dashboards"][1]["name"] == " Detail"
    assert recorded["dashboards"][1]["states"][0]["image"] == "detail.png"
    assert recorded["dashboards"][0] == json.loads(prior)["dashboards"][0]
    assert recorded["workbook_luid"] == UNIT_LUID
    assert all(p.read_bytes() == data for p, data in original.items())

    write_png(added, width=450)
    assert capture.main(args) == 0
    recorded = json.loads(path.read_bytes())["dashboards"][1]["states"][0]
    assert recorded["sha256"] == hashlib.sha256(added.read_bytes()).hexdigest()
    assert recorded["dimensions"]["w"] == 450
    caplog.clear()
    added.unlink()
    assert capture.main(args) == 0
    assert '1. " Detail"' in caplog.text
    assert json.loads(path.read_bytes()) == json.loads(prior)


def test_bare_name_is_ready_without_renaming_and_a_competing_drop_needs_mapping(tmp_path: Path, caplog) -> None:
    """A second spelling cannot replace a valid assignment or cause another screenshot request."""
    bundle = tmp_path / "bundle"
    build_unit(bundle, "Book", worksheets=["Sales"])
    source = tmp_path / "assets" / "Book.twb"
    args = [str(tmp_path), "--bundle", str(bundle), "--source", str(source)]
    image = write_png(tmp_path / "reference" / "Sales.png")
    original = image.read_bytes()
    assert capture.main(args) == 0
    assert readiness.scan(bundle, explicit_source=source)["pages_ready"] == 1
    assert image.read_bytes() == original
    assert "Which Tableau page" not in caplog.text and "Please save" not in caplog.text
    write_png(image.parent / "tableau-Sales.png")
    assert capture.main(args) == 0
    assert "Which Tableau page" in caplog.text and "tableau-Sales.png" in caplog.text
    assert "Please save" not in caplog.text
    assert readiness.scan(bundle, explicit_source=source)["pages_ready"] == 1


def test_resolve_unmapped_screenshots_before_requesting_more(tmp_path: Path, caplog) -> None:
    """Replacing an explicitly mapped image must not silently reassign it by filename."""
    bundle = tmp_path / "bundle"
    build_unit(bundle, "Book", worksheets=["Sales", "tableau-Sales", "Trend", "Detail"])
    args = [str(tmp_path), "--bundle", str(bundle), "--source", str(tmp_path / "assets" / "Book.twb")]
    shot = write_png(tmp_path / "reference" / "Other.png")
    assert capture.main(args) == 0
    assert "Which Tableau page" in caplog.text and "Please save" not in caplog.text

    path = shot.parent / "manifest.json"
    manifest = json.loads(path.read_bytes())
    shot = shot.rename(shot.with_name("Detail.png"))
    entry = manifest["dashboards"][0]
    entry["states"][0].update(image=shot.name, view_type="worksheet")
    for name in ("Nonexistent", "tableau-Sales"):
        entry["name"] = name
        path.write_text(json.dumps(manifest), encoding="utf-8")
        caplog.clear()
        assert capture.main(args) == 0
        assert "Which Tableau page" in caplog.text and "Please save" not in caplog.text

    entry["name"] = "Trend"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    if shot == shot.with_suffix(".PNG"):
        shot = shot.rename(shot.with_suffix(".PNG"))
        entry["states"][0]["image"] = shot.name
    caplog.clear()
    assert capture.main(args) == 0
    assert '1. "Sales"' in caplog.text and "Which Tableau page" not in caplog.text
    assert json.loads(path.read_bytes()) == manifest
    caplog.clear()
    write_png(shot, width=450)
    assert capture.main(args) == 2
    assert "Which Tableau page" in caplog.text
    assert json.loads(path.read_bytes()) == manifest


def test_tooltip_request_needs_actual_visibility(tmp_path: Path, caplog) -> None:
    """A visible tooltip is still a page. Placed and un-emitted sheets are not screenshot requests."""
    source = write_workbook(tmp_path / "source" / "Book.twb", worksheets=["Owner", "Tip", "Dropped"])
    source.write_text(
        source.read_text(encoding="utf-8").replace(
            "<worksheet name='Owner' />",
            '<worksheet name="Owner"><customized-tooltip><formatted-text>'
            '<run>&lt;Sheet name="Tip" maxwidth="420" maxheight="300" filter="&lt;All Fields&gt;"&gt;</run>'
            "</formatted-text></customized-tooltip></worksheet>",
        ),
        encoding="utf-8",
    )
    assert readiness.source_objects(source)[1].is_tooltip
    assert capture.main([str(tmp_path)]) == 1
    assert "Please save" not in caplog.text
    bundle = tmp_path / "bundle"
    write_report(bundle, "Book", [readiness.engine_page_id("page-ws-Tip")])
    args = [str(tmp_path), "--bundle", str(bundle)]
    assert capture.main(args) == 1
    assert '1. "Tip"' in caplog.text and '2. "' not in caplog.text
    caplog.clear()
    write_report(bundle, "Other", [readiness.engine_page_id("page-ws-Other")])
    assert capture.main(args) == 1
    assert "Please save" not in caplog.text and "Cannot identify" in caplog.text


@pytest.mark.parametrize("image", ["tableau-Sales.png", "tableau-tableau-Sales.png"])
def test_prefix_alias_never_assigns_one_image_to_two_pages(tmp_path: Path, caplog, image: str) -> None:
    """The original stem and the new exact spelling both go through the reader's prefix rule."""
    bundle = tmp_path / "bundle"
    build_unit(bundle, "Book", worksheets=["Sales", "tableau-Sales"])
    source = tmp_path / "assets" / "Book.twb"
    write_png(tmp_path / "reference" / image)
    assert capture.main([str(tmp_path), "--bundle", str(bundle), "--source", str(source)]) == 0
    assert "Which Tableau page" in caplog.text and image in caplog.text
    assert "Please save" not in caplog.text
    report = readiness.scan(bundle, explicit_source=source)
    assert report["pages_ready"] == 0 and report["evidence_untyped"] == 1


def test_never_rebind_existing_references_to_a_different_workbook(tmp_path: Path) -> None:
    """A new source cannot silently make an old image current."""
    source = write_workbook(tmp_path / "source" / "Book.twb", worksheets=["Sales"])
    write_png(tmp_path / "reference" / "tableau-Sales.png")
    assert capture.main([str(tmp_path)]) == 0
    path = tmp_path / "reference" / "manifest.json"
    prior = path.read_bytes()
    write_workbook(source, worksheets=["Sales", "Other"])
    assert capture.main([str(tmp_path)]) == 2
    assert path.read_bytes() == prior


def test_manual_capture_keeps_original_bytes_source_identity_and_grade_ceiling(tmp_path: Path) -> None:
    """The public manual provider associates real source/image bytes without claiming image inspection."""
    slug_dir = tmp_path / "workbook"
    _spec(slug_dir, dashboards=(), worksheets=("Sales",))
    source = write_workbook(slug_dir / "source" / "Book.twb", worksheets=["Sales"])
    image = write_png(slug_dir / "reference" / "tableau-Sales.png")
    source_bytes, image_bytes = source.read_bytes(), image.read_bytes()

    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_bytes())
    state = manifest["dashboards"][0]["states"][0]
    assert source.read_bytes() == source_bytes
    assert image.read_bytes() == image_bytes
    assert manifest["source_workbook_sha256"] == hashlib.sha256(source_bytes).hexdigest()
    assert state["sha256"] == hashlib.sha256(image_bytes).hexdigest()
    assert state["provider"] == "manual"
    assert state["view_type"] == "worksheet"
    assert state["image"] == image.name
    assert set(state["capabilities"]) == {"layout_grade", "text_readable"}
    assert state["state"] == {}
    assert state["numeric_oracle"] is None
    assert "image_inspection_note" not in state


def test_every_rejected_candidate_is_named_with_a_reason(tmp_path: Path) -> None:
    """Adopted or reported - there is no third outcome for a file a human put in `reference/`."""
    reference = tmp_path / "reference"
    _png(reference / "tableau-too-small.png", width=40, height=40)
    (reference / "tableau-broken.png").write_bytes(b"not a png at all")
    (reference / "tableau-empty.png").write_bytes(b"")
    _png(reference / "tableau-page.jpg")
    _png(reference / "dashboard-overview.png")

    scan = capture.collect_manual(reference)

    assert not scan.adopted
    reasons = {path.name: reason for path, reason in scan.rejected}
    assert set(reasons) == {
        "tableau-too-small.png",
        "tableau-broken.png",
        "tableau-empty.png",
        "tableau-page.jpg",
        "dashboard-overview.png",
    }
    assert "40x40" in reasons["tableau-too-small.png"]
    assert "PNG" in reasons["tableau-broken.png"]
    assert "0 bytes" in reasons["tableau-empty.png"]
    assert ".jpg" in reasons["tableau-page.jpg"]
    assert capture.MANUAL_PREFIX in reasons["dashboard-overview.png"]


def test_our_own_outputs_are_not_reported_as_failed_candidates(tmp_path: Path) -> None:
    """`powerbi-*.png` and `manifest.json` are this toolkit's own files, not a user's rejected input."""
    reference = tmp_path / "reference"
    _png(reference / "powerbi-page1.png")
    (reference / "manifest.json").write_text("{}", encoding="utf-8")
    (reference / "notes.txt").write_text("not an image", encoding="utf-8")

    scan = capture.collect_manual(reference)

    assert not scan.adopted
    assert not scan.rejected


def test_the_fail_closed_error_names_the_files_it_rejected(tmp_path: Path, caplog) -> None:
    """ "Drop a screenshot in" must never be the whole answer when a screenshot is already in."""
    slug_dir = tmp_path / "workbook"
    slug_dir.mkdir()
    _png(slug_dir / "reference" / "tableau-tiny.png", width=32, height=32)

    with caplog.at_level("ERROR"):
        assert capture.main([str(slug_dir)]) == 1

    assert "tableau-tiny.png" in caplog.text
    assert "REJECTED, not missing" in caplog.text


def test_a_manual_screenshot_is_not_preempted_by_an_embedded_thumbnail(tmp_path: Path) -> None:
    """An automatic fallback may not silently outrank an explicit operator act."""
    slug_dir = tmp_path / "workbook"
    _write_embedded_thumbnail(slug_dir)
    _png(slug_dir / "reference" / "tableau-Detail.png")

    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    providers = [dashboard["states"][0]["provider"] for dashboard in manifest["dashboards"]]
    assert "manual" in providers, "the operator's own screenshot must be recorded"
    assert "embedded_thumbnail" in providers, "thumbnails are per-worksheet evidence, still worth keeping"


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("tableau-Detail", "dashboard"),
        ("tableau-detail", "dashboard"),  # case-insensitive, like the gate's own name join
        ("tableau-Trend", "worksheet"),
        ("tableau-not-in-the-workbook", None),
    ],
)
def test_the_object_type_is_derived_from_the_parsed_workbook(tmp_path: Path, stem: str, expected: str | None) -> None:
    """Without a `view_type` the ENTRY gate reports `scope unknown cannot satisfy a dashboard page`."""
    slug_dir = tmp_path / "workbook"
    _spec(slug_dir, dashboards=("Detail",), worksheets=("Trend",))
    _png(slug_dir / "reference" / f"{stem}.png")

    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dashboards"][0]["states"][0].get("view_type") == expected


def test_an_object_type_can_be_declared_when_the_name_does_not_match(tmp_path: Path) -> None:
    """The escape hatch for a screenshot whose filename cannot carry the exact source object name."""
    slug_dir = tmp_path / "workbook"
    _spec(slug_dir, dashboards=("Detail",))
    shot = _png(slug_dir / "reference" / "tableau-whatever.png")

    args = [str(slug_dir), "--manual-object-type", "dashboard"]
    assert capture.main(args) == 0
    _png(shot, width=1350)
    assert capture.main(args) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dashboards"][0]["states"][0]["view_type"] == "dashboard"
    assert manifest["dashboards"][0]["states"][0]["dimensions"]["w"] == 1350


def test_an_ambiguous_name_is_refused_rather_than_guessed(tmp_path: Path, caplog) -> None:
    """A name claimed by two kinds must not silently pick a winner."""
    slug_dir = tmp_path / "workbook"
    _spec(slug_dir, dashboards=("Ops",), worksheets=("Ops",))

    write_png(slug_dir / "reference" / "tableau-Ops.png")
    assert capture.main([str(slug_dir)]) == 0
    manifest = json.loads((slug_dir / "reference" / "manifest.json").read_bytes())
    assert "view_type" not in manifest["dashboards"][0]["states"][0]
    assert "Which Tableau page" in caplog.text
