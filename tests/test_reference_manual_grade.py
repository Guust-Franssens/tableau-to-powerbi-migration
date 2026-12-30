"""The `manual` reference provider must not silently claim `validation_grade`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import capture_tableau_reference as ctr  # noqa: E402  # pylint: disable=wrong-import-position
from test_check_reference_readiness import write_png, write_workbook  # noqa: E402  # pylint: disable=wrong-import-position


def test_manual_grade_assertion_applies_only_to_the_original_standalone_capture(tmp_path: Path) -> None:
    """Replacing a screenshot must not carry an earlier assertion over to different bytes."""
    write_workbook(tmp_path / "source" / "Book.twb", worksheets=["Sales"])
    shot = write_png(tmp_path / "reference" / "tableau-Sales.png")
    manifest = tmp_path / "reference" / "manifest.json"
    assert ctr.main([str(tmp_path), "--manual-validation-grade"]) == 0
    prior = manifest.read_bytes()
    assert "validation_grade" in json.loads(prior)["dashboards"][0]["states"][0]["capabilities"]
    assert ctr.main([str(tmp_path)]) == 0
    assert manifest.read_bytes() == prior

    write_png(shot, width=420)
    assert ctr.main([str(tmp_path)]) == 0
    assert json.loads(manifest.read_bytes())["dashboards"][0]["states"][0]["capabilities"] == [
        "layout_grade",
        "text_readable",
    ]


def test_bundle_capture_rejects_a_validation_grade_request(tmp_path: Path) -> None:
    """The draft route must neither upgrade an image nor silently ignore an explicit request."""
    with pytest.raises(SystemExit) as refusal:
        ctr.main([str(tmp_path), "--bundle", str(tmp_path / "bundle"), "--manual-validation-grade"])
    assert refusal.value.code == 2
    assert not (tmp_path / "reference" / "manifest.json").exists()
