"""The private review is a portable visual aid, not a completion authority."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

# ruff: noqa: E402
# pylint: disable=wrong-import-position
import make_visual_review as review
import work_dirs
from png_fixtures import valid_png
from test_iteration_receipt import PAGE, SECOND, _finalize, _iterate, build_package, receipt, write_json


@pytest.fixture(name="draft")
def _draft(tmp_path: Path) -> tuple[Path, Path, Path]:
    run = work_dirs.allocate_run("Unit", repo_root=tmp_path)
    package = build_package(run.root)
    preview = tmp_path / "private captures" / "preview.json"
    preview.parent.mkdir()
    captures = []
    for key, title, height in [(SECOND, "trend", 90), (PAGE, "main", 80)]:
        path = preview.parent / f"{key}.png"
        path.write_bytes(valid_png(100, height))
        captures.append({"page": key, "pageDisplayName": title, "path": str(path)})
    report = {"folder": str(package / "fabric" / "Unit.Report")}
    write_json(
        preview, {"data": {"host": "desktop", "report": report, "ok": True, "status": "ok", "screenshots": captures}}
    )
    return package, preview, run.root / "deliverables" / package.name / "comparison.html"


def _snapshot(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8").split('id="snapshot">')[1].split("</script>")[0])


def test_only_current_pinned_completion_can_replace_a_draft(draft: tuple[Path, Path, Path]) -> None:
    """A final review alone, an old check or a changed package cannot confer COMPLETE."""
    package, _, output = draft
    result = _finalize(package, _iterate(package, mode="sign_off", schema_version=4))
    token = receipt.receipt_sha256(result)
    args = [str(package), "--receipt-sha256", token]
    assert review.main(args) == 0 and not _snapshot(output)["validated"]
    check = output.parent / "check.json"
    row = {"id": "finalized", "status": "PASS", "package_revision": result["generated"]["artifact"]["package_revision"]}
    for pin in ("0" * 64, token):
        write_json(
            check,
            {
                "scope": "all",
                "status": "COMPLETE",
                "exit_code": 0,
                "target": str(package),
                "checks": [{**row, "receipt_sha256": pin}],
            },
        )
        assert review.main([*args, "--check", str(check)]) == 0
        assert _snapshot(output)["validated"] is (pin == token)
    extra = package / "fabric" / "Unit.Report" / "extra"
    extra.write_text("changed", encoding="utf-8")
    assert review.main([*args, "--check", str(check)]) == 1
    assert not output.exists()
    extra.unlink()
    assert review.main([*args, "--check", str(check)]) == 0 and _snapshot(output)["validated"]
    write_json(package / "package-manifest.json", {})
    assert review.main([*args, "--check", str(check)]) == 1 and not output.exists()


def test_refuse_unrelated_ambiguous_or_public_output(draft: tuple[Path, Path, Path]) -> None:
    """No guesses based on screenshot filenames, no publishable private HTML."""
    package, preview, output = draft
    args = [str(package), "--preview", str(preview)]
    data = json.loads(preview.read_text(encoding="utf-8"))["data"]
    first, second = data["screenshots"]
    for change in ({"report": {"folder": str(package)}}, {"failures": [{"page": PAGE}]}):
        write_json(preview, {"data": {**data, **change}})
        assert review.main(args) == 1 and not output.exists()
    for change in ({"page": PAGE}, {"path": second["path"]}, {"pageDisplayName": "wrong"}):
        write_json(preview, {"data": {**data, "screenshots": [{**first, **change}, second]}})
        assert review.main(args) == 1 and not output.exists()
    write_json(preview, {"data": data})
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('<!doctype html>\n<html lang="en">unrelated', encoding="utf-8")
    assert review.main(args) == 1 and output.read_text(encoding="utf-8").endswith("unrelated")
    output.unlink()
    subprocess.run(["git", "init", "-q", str(package.parent.parent)], check=True)
    assert review.main(args) == 1 and not output.exists()


def test_draft_findings_need_a_known_page_or_null(draft: tuple[Path, Path, Path]) -> None:
    """A global note belongs to every page; a mistyped page must not disappear silently."""
    package, preview, output = draft
    notes = preview.parent / "review.json"
    args = [str(package), "--preview", str(preview), "--judgement", str(notes)]
    finding = {"page_id": None, "status": "still_open", "detail": "Check fonts"}
    write_json(notes, {"findings": [finding]})
    assert review.main(args) == 0
    assert all(page["notes"] == ["Check fonts"] for page in _snapshot(output)["pages"])
    write_json(notes, {"findings": [{**finding, "page_id": "unknown"}]})
    assert review.main(args) == 1 and not output.exists()


def test_unpaired_page_is_not_scored(draft: tuple[Path, Path, Path]) -> None:
    """An absent reference is explicit and cannot shift the other page into its slot."""
    package, preview, output = draft
    manifest = package / "oracle" / "oracle-manifest.json"
    views = receipt.read_strict_json(manifest)["views"]
    write_json(manifest, {"views": [views[1]]})
    notes = preview.parent / "review.json"
    write_json(notes, {"pages": [{"page_id": PAGE, "fidelity_score": 4}]})
    assert review.main([str(package), "--preview", str(preview), "--judgement", str(notes)]) == 0
    result = _snapshot(output)
    first, second = result["pages"]
    assert result["paired"] == 1 and first["tableau"] is None and first["score"] is None
    assert second["name"] == "trend" and second["tableau"]


def test_offline_review_survives_cleanup(draft: tuple[Path, Path, Path]) -> None:
    """Pair by ID in report order and exercise the controls without network or loose images."""
    package, preview, output = draft
    notes = preview.parent / "review.json"
    message = "</script><script>window.injected=1</script>"
    write_json(
        notes,
        {
            "pages": [{"page_id": PAGE, "fidelity_score": 4}],
            "findings": [{"page_id": PAGE, "status": "still_open", "detail": message}],
        },
    )
    assert review.main([str(package), "--preview", str(preview), "--judgement", str(notes)]) == 0
    shutil.rmtree(preview.parent)
    assert str(package) not in output.read_text(encoding="utf-8")
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except api.Error:
            if os.environ.get("T2P_REQUIRE_BROWSER_TESTS") == "1":
                raise
            pytest.skip("Chromium unavailable")
        page = browser.new_page(viewport={"width": 950, "height": 720}, offline=True)
        requests = []
        page.on("request", lambda req: requests.append(req.url))
        page.goto(output.as_uri())
        assert page.locator("h1").inner_text() == "main"
        assert page.locator(".brand:visible").evaluate_all(
            """els => els.map(el => getComputedStyle(el).backgroundImage.includes('data:image/png;base64,')
                && el.getAttribute('aria-label'))"""
        ) == ["Tableau", "Power BI"]
        assert page.locator("img").evaluate_all("imgs => imgs.map(i => i.naturalHeight)") == [240, 80]
        assert page.locator("#score").inner_text() == "Fidelity 4/5"
        page.locator("summary").click()
        assert page.locator("li").inner_text() == message and not page.evaluate("window.injected")
        page.locator("#more").click()
        assert page.locator("img").evaluate_all("imgs => imgs.every(i => i.style.transform.includes('scale(1.5)'))")
        page.get_by_text("Overlay", exact=True).click()
        assert page.locator(".brand:visible").count() == 2
        page.locator("#wipe").press("ArrowLeft")
        assert "49%" in page.locator("#right").evaluate("el => getComputedStyle(el).clipPath")
        page.locator("#next").click()
        assert page.locator("h1").inner_text() == "trend"
        assert page.locator("#level").inner_text() == "100%"
        assert page.locator("#score").inner_text() == "Not scored"
        assert requests == [output.as_uri()]
        browser.close()
