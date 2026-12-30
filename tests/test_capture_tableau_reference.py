"""Offline reference capture: account for every dropped screenshot and never substitute providers."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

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


def test_server_request_refused_before_file_access_or_fallback(tmp_path: Path, caplog) -> None:
    """Neither an inaccessible root nor usable offline evidence changes the Server refusal."""
    path = write_reference(tmp_path, [("Detail", "manual", ["layout_grade"])]) / "manifest.json"
    prior = path.read_bytes()
    assert capture.main([str(tmp_path), "--server-rest"]) == 3
    assert "--server-rest" in caplog.text and "capture_tableau_oracle.py" in caplog.text
    with patch.object(Path, "resolve", side_effect=PermissionError) as resolve:
        assert capture.main([str(tmp_path), "--server-rest", "--structural-only", "--force"]) == 3
        resolve.assert_not_called()
        assert capture.main([str(tmp_path)]) == 2
    assert path.read_bytes() == prior


def test_structural_only_without_images_records_no_evidence(tmp_path: Path) -> None:
    """A structural-only request can proceed without claiming a render."""
    assert capture.main([str(tmp_path), "--structural-only"]) == 0
    assert json.loads((tmp_path / "reference" / "manifest.json").read_bytes())["dashboards"] == []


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


def test_manual_capture_keeps_original_bytes_source_identity_and_grade_ceiling(tmp_path: Path) -> None:
    """The public manual provider associates real source/image bytes without claiming image inspection."""
    source = write_workbook(tmp_path / "source" / "Book.twb", worksheets=["Sales"])
    image = write_png(tmp_path / "reference" / "tableau-Sales.png")
    source_bytes, image_bytes = source.read_bytes(), image.read_bytes()
    assert len(image_bytes) < 20000, "fixture must sit under the old byte floor (#519)"

    assert capture.main([str(tmp_path)]) == 0
    path = image.parent / "manifest.json"
    prior = path.read_bytes()
    manifest = json.loads(prior)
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

    write_workbook(source, worksheets=["Sales", "Other"])
    assert capture.main([str(tmp_path)]) == 2
    assert path.read_bytes() == prior


def test_every_rejected_candidate_is_named_with_a_reason(tmp_path: Path) -> None:
    """Adopted or reported - there is no third outcome for a file a human put in `reference/`."""
    reference = tmp_path / "reference"
    write_png(reference / "tableau-too-small.png", width=40, height=40)
    (reference / "tableau-broken.png").write_bytes(b"not a png at all")
    (reference / "tableau-empty.png").write_bytes(b"")
    write_png(reference / "tableau-page.jpg")
    write_png(reference / "dashboard-overview.png")
    write_png(reference / "powerbi-page1.png")
    (reference / "manifest.json").write_text("{}", encoding="utf-8")
    (reference / "notes.txt").write_text("not an image", encoding="utf-8")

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


def test_the_fail_closed_error_names_the_files_it_rejected(tmp_path: Path, caplog) -> None:
    """ "Drop a screenshot in" must never be the whole answer when a screenshot is already in."""
    slug_dir = tmp_path / "workbook"
    slug_dir.mkdir()
    write_png(slug_dir / "reference" / "tableau-tiny.png", width=32, height=32)

    with caplog.at_level("ERROR"):
        assert capture.main([str(slug_dir)]) == 1

    assert "tableau-tiny.png" in caplog.text
    assert "REJECTED, not missing" in caplog.text


def test_a_manual_screenshot_is_not_preempted_by_an_embedded_thumbnail(tmp_path: Path) -> None:
    """An automatic fallback may not silently outrank an explicit operator act."""
    slug_dir = tmp_path / "workbook"
    _write_embedded_thumbnail(slug_dir)
    write_png(slug_dir / "reference" / "tableau-Detail.png")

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
        ("tableau-Ops", None),  # Both kinds claim this name.
    ],
)
def test_legacy_spec_assigns_only_unambiguous_kinds(tmp_path: Path, stem: str, expected: str | None, caplog) -> None:
    """A legacy spec without a workbook can identify kinds, not establish page visibility."""
    (tmp_path / "migration-spec.json").write_text(
        '{"dashboards":[{"name":"Detail"},{"name":"Ops"}],"worksheets":[{"name":"Trend"},{"name":"Ops"}]}',
        encoding="utf-8",
    )
    shot = write_png(tmp_path / "reference" / f"{stem}.png")
    assert capture.main([str(tmp_path)]) == 0
    state = json.loads((shot.parent / "manifest.json").read_bytes())["dashboards"][0]["states"][0]
    if expected:
        assert state["view_type"] == expected
    else:
        assert "view_type" not in state and "Which Tableau page" in caplog.text


def test_an_object_type_can_be_declared_when_the_name_does_not_match(tmp_path: Path) -> None:
    """The escape hatch for a screenshot whose filename cannot carry the exact source object name."""
    write_workbook(tmp_path / "source" / "Book.twb", worksheets=[], dashboards={"Detail": []})
    shot = write_png(tmp_path / "reference" / "tableau-whatever.png")

    args = [str(tmp_path), "--manual-object-type", "dashboard"]
    assert capture.main(args) == 0
    write_png(shot, width=1350)
    assert capture.main(args) == 0
    manifest = json.loads((shot.parent / "manifest.json").read_bytes())
    assert manifest["dashboards"][0]["states"][0]["view_type"] == "dashboard"
    assert manifest["dashboards"][0]["states"][0]["dimensions"]["w"] == 1350
