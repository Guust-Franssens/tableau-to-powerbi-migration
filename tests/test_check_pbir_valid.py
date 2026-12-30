"""PBIR validity gate: a broken checker must never read as a broken report."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_pbir_valid as cpv  # noqa: E402  # pylint: disable=wrong-import-position

CLI = "powerbi-report-author"
FAIL_TEXT = """Validating report...
ERROR [PBIR_ROLE_REQUIRED_MISSING] Required role "Y" missing for "clusteredColumnChart"
1 error(s), 0 warning(s); result=failed
"""
PASS_TEXT = "No diagnostics.\n0 error(s), 0 warning(s); result=succeeded\n"
OTHER_WARN_TEXT = "WARNING [PBIR_SOMETHING_ELSE]\n  cosmetic\n0 error(s), 1 warning(s); result=succeededWithWarnings\n"
GAP_TEXT = "WARNING [PBIR_SCHEMA_UNREACHABLE]\n  could not fetch schema\n" + (
    "0 error(s), 1 warning(s); result=succeededWithWarnings\n"
)
GROUP = "WARNING [PBIR_SLICER_HEADER_MAY_CLIP] ×38\n" + "  private visual label\n" * 38
GROUP_SUMMARY = "0 error(s), 38 warning(s); result=succeededWithWarnings\n"
ERR_HEADER = "ERROR [PBIR_ROLE_REQUIRED_MISSING]\n  Role [SYNTHETIC_NAME] missing\n"


def _fake_run(monkeypatch, returncode: int, stdout: str) -> list[list[str]]:
    """Capture the argv the module builds; text after a NUL goes to stderr."""
    seen: list[list[str]] = []
    out, _, err = stdout.partition("\0")

    def _run(argv, **_kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, returncode, out, err)

    monkeypatch.setattr(subprocess, "run", _run)
    return seen


@pytest.mark.parametrize(
    ("returncode", "stdout", "status", "codes"),
    [
        (0, PASS_TEXT, "valid", []),
        (0, OTHER_WARN_TEXT, "valid", []),  # an unrelated warning is not a defect
        (0, GROUP + GROUP_SUMMARY, "valid", []),
        (0, GROUP + GROUP_SUMMARY.replace("38", "39"), "error", None),
        (0, GROUP + GROUP_SUMMARY.replace("38", "1"), "error", None),
        (0, GROUP.replace("×38", "×0") + GROUP_SUMMARY.replace("38", "1"), "error", None),
        (0, GROUP.replace("×38", "×38 extra") + GROUP_SUMMARY, "error", None),
        (0, GROUP.replace("×38", "x38") + GROUP_SUMMARY, "error", None),
        (0, GROUP.replace("PBIR_SLICER_HEADER_MAY_CLIP", "PBIR_SCHEMA_UNREACHABLE") + GROUP_SUMMARY, "error", None),
        (1, FAIL_TEXT, "invalid", ["PBIR_ROLE_REQUIRED_MISSING"]),
        (1, ERR_HEADER + GAP_TEXT, "invalid", ["PBIR_ROLE_REQUIRED_MISSING"]),  # prose bracket is not a code
        (
            1,
            ERR_HEADER + "WARNING [PBIR_SCHEMA_UNREACHABLE]\n",
            "invalid",
            ["PBIR_ROLE_REQUIRED_MISSING"],
        ),  # no summary
        (
            1,
            "ERROR\n  [NOT_CODE] prose\n1 error(s), 0 warning(s); result=failed\n",
            "invalid",
            [],
        ),  # no cross-line code
        (
            0,
            "ERROR [private text] x\n" + PASS_TEXT,
            "error",
            None,
        ),  # short or odd code is still a conflicting error header
        (0, GAP_TEXT, "error", None),  # schema gap alone is not a pass
        (
            0,
            PASS_TEXT.rstrip() + "\0WARNING [PBIR_SCHEMA_UNREACHABLE]",
            "error",
            None,
        ),  # stderr after unterminated stdout
        (1, OTHER_WARN_TEXT, "error", None),  # nonzero exit with only warnings is not a defect report
        (0, PASS_TEXT * 2, "error", None),  # ambiguous summaries
        (0, GAP_TEXT.split("\n", 2)[2], "error", None),  # warning counted but not identified
        (
            0,
            "WARNING [private text]\n" + GAP_TEXT.split("\n", 2)[2],
            "error",
            None,
        ),  # unreadable code is not identified
        (
            0,
            "WARNING [private text]\nWARNING [PBIR_OTHER]\n0 error(s), 1 warning(s); result=succeededWithWarnings\n",
            "error",
            None,
        ),
        (0, "0 error(s), 0 warning(s); result=succeededWithWarnings\n", "error", None),  # word contradicts counts
        (0, "WARNING [PBIR_SCHEMA_UNREACHABLE\n" + PASS_TEXT, "error", None),  # unparsed header is unaccounted
        (0, "0 error(s), 0 warning(s); result=succeeded-not\n", "error", None),
        (0, "1 error(s), 0 warning(s); result=failed\n", "error", None),  # exit 0 contradicting its own summary
        (1, "see https://example.test/x\n", "error", None),  # malformed or empty output
    ],
)
def test_validate_one_classifies_the_cli_result(
    monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, status: str, codes: list[str] | None
) -> None:
    """`validate <path>` (positional) is the invocation; exit+diagnostics decide the status."""
    seen = _fake_run(monkeypatch, returncode, stdout)
    entry = cpv.validate_one(Path("X.Report"), CLI)
    assert seen == [[CLI, "validate", "X.Report", "--format", "text"]]
    assert entry["status"] == status
    assert all(word not in entry.get("reason", "") for word in ("http", "SYNTHETIC_NAME", "NOT_CODE", "private"))
    if codes is not None:
        assert entry["codes"] == codes
    if status == "invalid" and "PBIR_SCHEMA_UNREACHABLE" in stdout:
        assert "schema validation was not established" in entry["reason"]


def test_grouped_and_single_warnings_remain_visible_without_blocking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Count occurrences across codes and streams, not headings or private diagnostic prose."""
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: CLI)
    _fake_run(monkeypatch, 0, GROUP + GROUP_SUMMARY.replace("38", "39") + "\0WARN [PBIR_OTHER] private ×12\n")
    report = cpv.scan(tmp_path)
    assert report["status"] == "OK"
    finding = report["findings"][0]
    assert finding["warnings"] == 39 and finding["codes"] == []
    assert finding["warning_codes"] == ["PBIR_OTHER", "PBIR_SLICER_HEADER_MAY_CLIP"]
    text = cpv.render(report)
    assert "39" in text and all(code in text for code in finding["warning_codes"])
    assert "private" not in text + str(finding)


def test_unreadable_validator_text_is_unestablished_not_a_crash(monkeypatch, tmp_path) -> None:
    """A decoding failure cannot establish structural validity."""

    def _run(*_a, **_k):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(subprocess, "run", _run)
    assert cpv.validate_one(tmp_path / "X.Report", CLI)["status"] == "error"


def test_missing_cli_or_report_skips_and_empty_discovery_is_waived_only_when_declared(monkeypatch, tmp_path) -> None:
    """No CLI or no report is never a pass; only an explicit report-free scope waives empty discovery."""
    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: None)
    assert cpv.scan(tmp_path)["status"] == "SKIPPED"
    assert cpv.scan(tmp_path, report_free=True)["status"] == "OK"
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    report = cpv.scan(tmp_path, report_free=True)
    assert report["status"] == "SKIPPED" and "npm i -g" in report["reason"]


@pytest.mark.parametrize(
    "case",
    [
        (1, "", "ERROR", ["TOOLING fault"]),
        (0, GAP_TEXT, "ERROR", ["schema validation was not established"]),
        (1, FAIL_TEXT, "INVALID", ["PBIR_ROLE_REQUIRED_MISSING", "Bind the stub", "do NOT delete the visual"]),
        (1, FAIL_TEXT + GAP_TEXT, "INVALID", ["PBIR_ROLE_REQUIRED_MISSING", "schema validation was not established"]),
        (
            1,
            FAIL_TEXT.replace("0 warning(s)", "1 warning(s)"),
            "INVALID",
            ["PBIR_ROLE_REQUIRED_MISSING", "warning coverage not established"],
        ),  # unidentified warning: defect kept, coverage unknown, no schema claim
    ],
)
def test_scan_status_and_render(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: tuple[int, str, str, list[str]]
) -> None:
    """Keep unavailable validation distinct from a genuine report defect."""
    returncode, stdout, status, needles = case
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: CLI)
    _fake_run(monkeypatch, returncode, stdout)
    report = cpv.scan(tmp_path)
    assert report["status"] == status
    assert report["reports_invalid"] == (1 if status == "INVALID" else 0)
    assert all(bool(f.get("schema_unreachable")) == ("PBIR_SCHEMA_UNREACHABLE" in stdout) for f in report["findings"])
    text = cpv.render(report)
    assert all(needle in text for needle in needles)


def test_main_exit_codes_and_warn_only_certify_nothing(monkeypatch, tmp_path, capsys) -> None:
    """0 clean, 1 defect (even beside a schema gap), 2 not established; --warn-only exits 0 but says so."""
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    monkeypatch.setattr(cpv, "find_cli", lambda _explicit=None: CLI)
    for returncode, stdout, code in [
        (0, PASS_TEXT, 0),
        (0, GROUP + GROUP_SUMMARY, 0),
        (1, FAIL_TEXT + GAP_TEXT, 1),
        (0, GAP_TEXT, 2),
    ]:
        _fake_run(monkeypatch, returncode, stdout)
        assert cpv.main([str(tmp_path), "--quiet"]) == code
    assert cpv.main([str(tmp_path), "--warn-only"]) == 0
    assert "not" in capsys.readouterr().out.lower()


def test_find_reports_scans_pbip_only_unless_pointed_at_a_report(tmp_path) -> None:
    """`pbip/` ships; `reports/` is reference-only unless a caller targets it directly."""
    (tmp_path / "pbip" / "W.Report").mkdir(parents=True)
    (tmp_path / "reports" / "W.Report").mkdir(parents=True)
    assert [p.parent.name for p in cpv.find_reports(tmp_path)] == ["pbip"]
    target = tmp_path / "reports" / "W.Report"
    assert cpv.find_reports(target) == [target.resolve()]
    shutil.rmtree(tmp_path / "pbip")
    assert cpv.find_reports(tmp_path) == []  # a baseline-only bundle ships nothing
