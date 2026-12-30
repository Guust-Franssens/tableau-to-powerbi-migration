"""
purpose: check shipping reports with Microsoft's PBIR validator, not the engine's own grade.
usage:   python scripts/check_pbir_valid.py <bundle-or-report-dir> [...]
                                            [--json <file>] [--quiet] [--warn-only]

`powerbi-report-author validate <report> --format json` owns the structural rules. Its counts
and result live under `data`, not at the top level. Diagnostics group occurrences by code.
Return codes and totals for review, never the CLI's private messages or file locations.

Scope: `pbip/` only
-------------------
A bundle carries the working copy at `<bundle>/pbip/<WB>/<WB>.Report` and the engine's pristine
baseline at `<bundle>/reports/<WB>.Report`. Only `pbip/` is scanned, because only `pbip/` ships:
`reports/` is reference-only (no semantic model beside it), so validating it reports unresolvable
references that say nothing about the deliverable. Point this script directly at a `.Report` folder
to override that.

What it will NOT tell you
-------------------------
That the report is CORRECT. A clean result means "no structural defect the first-party validator
recognises" - the same "necessary, not sufficient" limit every other gate in this repo carries. A
report can validate perfectly and still render the wrong number, bind to an empty model, or drop a
visual the source had. Exit codes: 0 OK, 1 INVALID (a real defect, even when the schema was also
unreachable), 2 validation not established (CLI absent, crash, timeout, unusable output, or
`PBIR_SCHEMA_UNREACHABLE` without a known defect). `--warn-only` is diagnostic and certifies nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import package_filesystem as filesystem
from bundle_corpus import shipping_reports

REPORT_NAME = "pbir-validity-check.json"
CLI = "powerbi-report-author"
CLI_PKG = "@microsoft/powerbi-report-authoring-cli"

# Per-report wall clock. Measured 1.0s clean / 5.9s failing (first call pays Node startup), so this
# is ~20x headroom - generous enough never to false-positive, tight enough that a hung CLI on a
# 38-workbook estate cannot park the run indefinitely.
TIMEOUT_SEC = 120

SCHEMA_UNREACHABLE = "PBIR_SCHEMA_UNREACHABLE"
SCHEMA_GAP_DETAIL = (
    "schema validation was not established (cause unknown to this check); a bare `doctor` does not test "
    f"the network, and `{CLI} doctor --check-network` is a diagnostic that does not clear this report"
)
_RANK = {"OK": 0, "ERROR": 1, "INVALID": 2}

_CODE_RE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


def find_cli(explicit: str | None = None) -> str | None:
    """Locate the validator, tolerating Windows' .cmd/.ps1 shims."""
    if explicit:
        return shutil.which(explicit) or (explicit if Path(explicit).exists() else None)
    found = shutil.which(CLI)
    if found:
        return found
    for ext in (".cmd", ".exe", ".ps1"):
        found = shutil.which(CLI + ext)
        if found:
            return found
    return None


def find_reports(root: Path) -> list[Path]:
    """Shipping reports under `root`; a bundle with only the pristine `reports/` baseline ships none."""
    if (root / "reports").is_dir() and not (root / "pbip").is_dir():
        return []
    return shipping_reports(root)


def _diagnostics(data: dict) -> tuple[dict[str, int], dict[str, int]]:
    """Read counts by code. Microsoft omits diagnostics for a clean report."""
    groups = data.get("diagnostics", {})
    if not isinstance(groups, dict):
        raise ValueError("invalid diagnostics")
    by_level: dict[str, dict[str, int]] = {"error": {}, "warning": {}}
    for code, group in groups.items():
        if not _CODE_RE.fullmatch(code) or not isinstance(group, dict):
            raise ValueError("invalid diagnostic group")
        items = group["items"]
        if not isinstance(items, list) or not items or not all(isinstance(item, dict) for item in items):
            raise ValueError("invalid diagnostic items")
        by_level[group["severity"]][code] = len(items)
    return by_level["error"], by_level["warning"]


def validate_one(report: Path, cli: str, timeout: int = TIMEOUT_SEC) -> dict:
    """Keep report defects distinct from a CLI failure or incomplete schema coverage."""

    def unestablished(reason: str, **extra) -> dict:
        # `reason` is fixed wording plus validator codes: raw validator text can carry URLs or paths.
        return {"report": str(report), "status": "error", "reason": reason, **extra}

    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [cli, "validate", str(report), "--format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError, UnicodeDecodeError) as exc:
        return unestablished(f"could not run or read validator ({type(exc).__name__})")

    try:
        envelope = filesystem.parse_manifest_text(proc.stdout)
        data = envelope["data"]
        if "error" in envelope or not isinstance(data, dict):
            raise ValueError("not a validation result")
        errors, warnings = data["errorCount"], data["warningCount"]
        if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (errors, warnings)):
            raise ValueError("invalid validator counts")
        defects, notices = _diagnostics(data)
    except (filesystem._ManifestError, KeyError, TypeError, ValueError):  # pylint: disable=protected-access
        return unestablished("validator produced no usable JSON result", exit_code=proc.returncode)

    gap = SCHEMA_UNREACHABLE in notices or SCHEMA_UNREACHABLE in defects
    entry = {
        "report": str(report),
        "exit_code": proc.returncode,
        "errors": errors,
        "warnings": warnings,
        "codes": sorted(defects),
        "warning_codes": sorted(notices),
    }
    if proc.returncode == 1 and data.get("result") == "failed" and errors:
        reason = "validator reported " + (", ".join(sorted(defects)) or f"{errors} error(s)")
        if gap:
            reason += f"; {SCHEMA_GAP_DETAIL}"
        elif warnings != sum(notices.values()):
            reason += "; warning coverage not established"
        return {**entry, "status": "invalid", "schema_unreachable": gap, "reason": reason}
    if gap:
        return unestablished(SCHEMA_GAP_DETAIL, exit_code=proc.returncode, schema_unreachable=True)
    if (
        proc.returncode
        or errors
        or defects
        or warnings != sum(notices.values())
        or data.get("result") != ("succeededWithWarnings" if warnings else "succeeded")
    ):
        return unestablished("validator exit status and diagnostics disagree", exit_code=proc.returncode)
    return {**entry, "status": "valid"}


def scan(root: Path, cli_path: str | None = None, report_free: bool = False) -> dict:
    """Validate every shipping report under `root`.

    `SKIPPED` (never `INVALID`) when the CLI is absent or no report was found: validation was not
    established. Empty discovery is waived only when the caller established report-free scope.
    """
    cli = find_cli(cli_path)
    reports = find_reports(root)
    if not reports and report_free:
        return {"status": "OK", "reports_scanned": 0, "reports_invalid": 0, "findings": [], "report_free": True}
    reason = None
    if not reports:
        reason = "no shipping report found to validate"
    elif cli is None:
        reason = f"{CLI} not found on PATH (npm i -g {CLI_PKG})"
    if reason:
        return {"status": "SKIPPED", "reason": reason, "reports_scanned": 0, "reports_invalid": 0, "findings": []}
    findings = [validate_one(r, cli) for r in reports]
    invalid = [f for f in findings if f["status"] == "invalid"]
    errored = [f for f in findings if f["status"] == "error"]
    # Only a real refusal is INVALID, and it outranks a coverage gap. A checker that could not form an
    # opinion is ERROR/SKIPPED: not cleared, and never reported as a pass.
    status = "INVALID" if invalid else ("ERROR" if errored else "OK")
    return {
        "status": status,
        "cli": cli,
        "reports_scanned": len(findings),
        "reports_invalid": len(invalid),
        "reports_errored": len(errored),
        "findings": findings,
    }


def warning_note(report: dict) -> str:
    """Keep passing warnings visible in both the estate and the per-unit check."""
    findings = report.get("findings", [])
    warnings = sum(f.get("warnings", 0) for f in findings)
    if not warnings:
        return ""
    codes = sorted({code for f in findings for code in f.get("warning_codes", [])})
    return f" {warnings} non-blocking warning(s): {', '.join(codes)}."


def render(report: dict) -> str:
    """Human-readable verdict, in the shape `render_empty_model` uses."""
    status = report.get("status")
    if status == "SKIPPED":
        return f"PBIR VALIDITY CHECK: SKIPPED - {report.get('reason', 'validator unavailable')}"
    scanned = report.get("reports_scanned", 0)
    if status == "OK":
        result = f"PBIR VALIDITY CHECK: OK - {scanned} report(s) pass first-party structural validation."
        return result + warning_note(report)
    if status == "ERROR":
        lines = [
            f"PBIR VALIDITY CHECK: ERROR - the validator could not form an opinion on "
            f"{report.get('reports_errored', 0)} of {scanned} report(s)",
            "  This is a TOOLING fault, not a finding: the bundle is neither cleared nor refused.",
        ]
        lines += [
            f"  - {Path(f['report']).name}: {f.get('reason', '')}"
            for f in report.get("findings", [])
            if f.get("status") == "error"
        ]
        return "\n".join(lines)
    lines = [
        f"PBIR VALIDITY CHECK: INVALID - {report.get('reports_invalid', 0)} of {scanned} "
        "report(s) FAIL first-party structural validation",
    ]
    for finding in report.get("findings", []):
        if finding.get("status") == "valid":
            continue
        lines.append(f"  - {Path(finding['report']).name}: {finding.get('reason') or 'see JSON'}")
    lines.append(
        "  A required role left unbound usually means a STUBBED measure whose projection was "
        "dropped.\n"
        "  Bind the stub (it exists in the model as BLANK()); do NOT delete the visual - that "
        "destroys\n"
        "  the only in-report evidence the source had a chart there."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path, help="bundle folder(s) or .Report folder(s)")
    parser.add_argument("--json", type=Path, help="write the machine-readable verdict here")
    parser.add_argument("--quiet", action="store_true", help="suppress the rendered verdict")
    parser.add_argument("--warn-only", action="store_true", help="always exit 0")
    parser.add_argument("--cli", help=f"explicit path to {CLI}")
    args = parser.parse_args(argv)

    merged: dict = {
        "status": "OK",
        "reports_scanned": 0,
        "reports_invalid": 0,
        "reports_errored": 0,
        "findings": [],
    }
    skipped = None
    for path in args.paths:
        one = scan(path, args.cli)
        if one["status"] == "SKIPPED":
            skipped = skipped or one
            continue
        merged["reports_scanned"] += one["reports_scanned"]
        merged["reports_invalid"] += one["reports_invalid"]
        merged["reports_errored"] += one.get("reports_errored", 0)
        merged["findings"].extend(one["findings"])
        merged["status"] = max(merged["status"], one["status"], key=_RANK.__getitem__)
    if skipped and merged["status"] != "INVALID":
        merged = skipped
    elif skipped:
        merged["skipped_reason"] = skipped["reason"]

    if args.warn_only:
        merged["warn_only"] = True
    if args.json:
        args.json.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    if not args.quiet:
        print(render(merged))
        if args.warn_only:
            print("  --warn-only: exit 0 is diagnostic only and does NOT certify this report.")
    if args.warn_only or merged["status"] == "OK":
        return 0
    return 1 if merged["status"] == "INVALID" else 2


if __name__ == "__main__":
    sys.exit(main())
