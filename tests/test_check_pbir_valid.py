"""PBIR validity gate: a broken checker must never read as a broken report."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_pbir_valid as cpv  # noqa: E402  # pylint: disable=wrong-import-position

CLI = "powerbi-report-author"
CLIP = "PBIR_SLICER_HEADER_MAY_CLIP"
GAP = "PBIR_SCHEMA_UNREACHABLE"
ROLE = "PBIR_ROLE_REQUIRED_MISSING"
ITEM = {"message": "private label", "file": "private path"}
CLEAN = {"result": "succeeded", "errorCount": 0, "warningCount": 0}
WARN = {"result": "succeededWithWarnings", "errorCount": 0, "warningCount": 1}
FAIL = {"result": "failed", "errorCount": 1, "warningCount": 0}
WARNING = {"severity": "warning", "items": [ITEM]}
ERROR = {"severity": "error", "items": [ITEM]}


def _fake_run(monkeypatch: pytest.MonkeyPatch, exit_code: int, response: dict | str) -> None:
    """Pass raw malformed output or a Microsoft validation result inside its data envelope."""
    stdout = response if isinstance(response, str) else json.dumps({"data": response})

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv == [CLI, "validate", argv[2], "--format", "json"]
        assert Path(argv[2]).name == "X.Report"
        return subprocess.CompletedProcess(argv, exit_code, stdout, "")

    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: CLI)
    monkeypatch.setattr(subprocess, "run", run)


@pytest.mark.parametrize(
    "response",
    [
        {**WARN, "warningCount": 38, "diagnostics": {CLIP: {**WARNING, "items": [ITEM] * 38}}},
        {**WARN, "warningCount": 2, "diagnostics": {CLIP: WARNING, "PBIR_OTHER": WARNING}},
    ],
)
def test_ordinary_warnings_continue_and_stay_visible(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], response: dict
) -> None:
    """An OK report retains safe warning codes and the total, not private locations."""
    (tmp_path / "pbip" / "X.Report").mkdir(parents=True)
    _fake_run(monkeypatch, 0, response)
    out = tmp_path / "result.json"
    assert cpv.main([str(tmp_path), "--json", str(out)]) == 0
    text = capsys.readouterr().out
    raw = out.read_text(encoding="utf-8")
    finding = json.loads(raw)["findings"][0]
    assert finding["status"] == "valid" and finding["codes"] == []
    assert finding["warnings"] == response["warningCount"]
    assert finding["warning_codes"] == sorted(response["diagnostics"])
    assert f"{response['warningCount']} non-blocking" in text and CLIP in text
    assert "private" not in raw + text


@pytest.mark.parametrize(
    "response",
    [
        "",
        "0 error(s), 0 warning(s); result=succeeded",
        json.dumps(CLEAN),
        json.dumps({"data": CLEAN, "error": {"message": "private"}}),
        '{"data":null,"data":' + json.dumps(CLEAN) + "}",
        {**CLEAN, "errorCount": False},
        {**CLEAN, "result": "failed"},
        {**CLEAN, "diagnostics": {ROLE: ERROR}},
        {**WARN, "diagnostics": {CLIP: {**WARNING, "severity": "other"}}},
        {**WARN, "diagnostics": {CLIP: {**WARNING, "items": "x"}}},
        {**WARN, "diagnostics": {"private text": WARNING}},
        {**WARN, "warningCount": 2, "diagnostics": {CLIP: WARNING}},
        WARN,
        FAIL,
    ],
)
def test_unusable_or_inconsistent_output_never_passes(monkeypatch: pytest.MonkeyPatch, response: dict | str) -> None:
    """Neither a zero exit nor an empty top-level error count proves validation."""
    _fake_run(monkeypatch, 0, response)
    entry = cpv.validate_one(Path("X.Report"), CLI)
    assert entry["status"] == "error" and "private" not in entry["reason"]


@pytest.mark.parametrize(
    "case",
    [
        (0, CLEAN, 0, "OK"),
        (1, CLEAN, 2, "TOOLING fault"),
        (1, {**FAIL, "errorCount": 0}, 2, "TOOLING fault"),
        (1, '{"error":{"code":"REPORT_PATH_NOT_FOUND"}}', 2, "TOOLING fault"),
        (0, {**WARN, "diagnostics": {GAP: WARNING}}, 2, "schema validation was not established"),
        (1, {**FAIL, "diagnostics": {ROLE: ERROR}}, 1, ROLE),
        (1, {**FAIL, "warningCount": 1, "diagnostics": {ROLE: ERROR}}, 1, "warning coverage not established"),
        (1, {**FAIL, "warningCount": 1, "diagnostics": {ROLE: ERROR, GAP: WARNING}}, 1, "schema validation"),
    ],
)
def test_cli_exits_and_render(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], case: tuple
) -> None:
    """Defects outrank coverage gaps; neither is a clean report."""
    native, response, expected, detail = case
    (tmp_path / "pbip" / "X.Report").mkdir(parents=True)
    _fake_run(monkeypatch, native, response)
    assert cpv.main([str(tmp_path)]) == expected
    text = capsys.readouterr().out
    assert detail in text and "private" not in text
    if expected == 1:
        assert ROLE in text and "Bind the stub" in text and "do NOT delete the visual" in text
    if expected:
        assert cpv.main([str(tmp_path), "--warn-only"]) == 0
        assert "does NOT certify" in capsys.readouterr().out


def test_unreadable_validator_text_is_unestablished_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    """A decoding failure cannot establish structural validity."""

    def _run(*_a: object, **_k: object) -> None:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(subprocess, "run", _run)
    assert cpv.validate_one(Path("X.Report"), CLI)["status"] == "error"


def test_missing_cli_or_report_skips_and_empty_discovery_is_waived_only_when_declared(monkeypatch, tmp_path) -> None:
    """No CLI or no report is never a pass; only an explicit report-free scope waives empty discovery."""
    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: None)
    assert cpv.scan(tmp_path)["status"] == "SKIPPED"
    assert cpv.scan(tmp_path, report_free=True)["status"] == "OK"
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    report = cpv.scan(tmp_path, report_free=True)
    assert report["status"] == "SKIPPED" and "npm i -g" in report["reason"]


def test_find_reports_scans_pbip_only_unless_pointed_at_a_report(tmp_path) -> None:
    """`pbip/` ships; `reports/` is reference-only unless a caller targets it directly."""
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    (tmp_path / "reports" / "W.Report").mkdir(parents=True)
    assert [p.parent.name for p in cpv.find_reports(tmp_path)] == ["pbip"]
    target = tmp_path / "reports" / "W.Report"
    assert cpv.find_reports(target) == [target.resolve()]
    shutil.rmtree(tmp_path / "pbip")
    assert cpv.find_reports(tmp_path) == []  # a baseline-only bundle ships nothing
