"""
purpose: Assemble a fresh owned workbook package and check its eligibility for agent work.
usage:   Called by atlas_plan.prepare under the checkout lock, never from a panel read.
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import atlas_artifacts
import atlas_batch
import atlas_retry
import check_reference_readiness as readiness
import migration_bundle
import package_data_access
import package_unit
import run_estate
import run_status
import start_migration
import unit_ids
from engine_input_staging import bound_model

SCRIPTS = start_migration.REPO_ROOT / "scripts"


def staging_path(root: Path, unit: str) -> Path:
    """The packager reserves a pair of scratch names derived from this one path."""
    return package_unit.staging_dir(root / "packages", unit)


@dataclass(frozen=True)
class RunInputs:
    """Run-wide evidence captured before any worker creates a staging directory."""

    root: Path
    site: str
    books: dict[str, dict]


def admit_run(root: Path, site: str, stack: ExitStack, *, retry: bool = False) -> RunInputs:
    """Pin the source transaction until every worker sharing this bundle has finished."""
    try:
        if retry:
            atlas_retry.admitted_run(str(root), site)
        snapshot, code = run_status.build_status(root, workspace=True)
        if code or snapshot["site_context"]["site_key"] != site or snapshot.get("recorded_failures"):
            return RunInputs(root, site, {})
        entries = [entry for entry in unit_ids.read_unit_index(root) or [] if entry["source"]["kind"] == "workbook"]
        books = [book for book in snapshot["units"] if book["kind"] == "workbook" and book.get("id")]
        by_unit = {book["id"]: book for book in books}
        by_source = {entry["source"]["luid"]: by_unit[entry["id"]] for entry in entries if entry["id"] in by_unit}
        if len(by_unit) != len(books) or len({entry["source"]["luid"] for entry in entries}) != len(entries):
            return RunInputs(root, site, {})
        stack.enter_context(package_data_access.gate_transaction(root / "bundle"))
        return RunInputs(root, site, by_source)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, IndexError):
        return RunInputs(root, site, {})


def _admitted_book(row: dict, inputs: RunInputs) -> dict:
    book = inputs.books[row["id"]]
    if inputs.root != Path(row["run"]) or row.get("unit", book["id"]) != book["id"]:
        raise ValueError("Package identity changed")
    return book


def _read(path: Path) -> dict:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected a package input document")
    return value


def _owned(root: Path, unit: str, luid: str) -> bool:
    """An owned delivery must agree across the survey, binding and exact source bytes."""
    survey = _read(root / "assessment" / "estate_survey.json")
    books = [book for book in survey["workbooks"] if book["luid"] == luid]
    if (
        len(books) != 1
        or books[0].get("dependencies_unknown") is not False
        or books[0].get("published_dependencies") != []
    ):
        return False
    bundle = root / "bundle"
    report = _read(bundle / "report.json")
    reports = [book for book in report["workbooks"] if book["name"] == unit]
    if len(reports) != 1 or reports[0].get("pbip_status") != "built":
        return False
    signal = reports[0]["binding_signal"]
    if (
        signal.get("kind") != "embedded"
        or signal.get("secondary_published_datasources") != []
        or signal.get("published_ds_name")
    ):
        return False
    model = bound_model(bundle, unit)
    if not model or model.parent != bundle / "pbip" / unit or not model.is_dir():
        return False
    return _source_matches(root, unit, luid)


def _source_matches(root: Path, unit: str, luid: str) -> bool:
    bundle = root / "bundle"
    handover = _read(bundle / "handover" / f"{unit}.json")
    asset = package_unit.resolve_asset(bundle, unit, handover, root / "assets")[0]
    if not asset or asset.resolve().parent not in (root / "assets", root / "engine-input"):
        return False
    digest = package_unit.sha256_of(asset)
    bridge = _read(bundle / "input_manifest.json")["scope_bridge"]
    matches = [item for item in bridge["occurrences"] if item["kind"] == "workbook" and item["luid"] == luid]
    if bridge["status"] != "established" or len(matches) != 1 or matches[0]["status"] != "established":
        return False
    match = matches[0]["match"]
    if (
        match["sha256"] != digest
        or match["report_collection"] != "workbooks"
        or _read(bundle / "report.json")["workbooks"][match["report_index"]]["name"] != unit
    ):
        return False
    provenance, entries = package_unit.scope_provenance(_read(bundle / "source-provenance.json"), digest)
    if len(entries) != 1 or not isinstance(entries[0].get("origin"), dict):
        return False
    identity = package_unit.workbook_identity(entries, asset, provenance.get("phase"))
    origin = entries[0]["origin"]
    scope = _read(root / "run.json")["scope"]
    return (
        identity["luid"] == luid
        and origin["server"].rstrip("/").lower() == scope["server"].rstrip("/").lower()
        and origin["site"] == scope["site"]
        and not origin.get("published_dependencies")
    )


def _invoke(script: str, *args: str | Path, expected: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / script), *map(str, args)],
        cwd=start_migration.REPO_ROOT,
        stdin=subprocess.DEVNULL if expected is None else None,
        input=expected,
        capture_output=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _assemble(root: Path, oracle: Path | None, unit: str, outcome: dict) -> bool | None:
    """Return whether binding is needed, or None when assembly cannot be established."""
    output = root / "packages"
    with package_data_access.gate_transaction(output / unit):
        if any(os.path.lexists(path) for path in package_unit.package_roots(output, unit)):
            outcome["state"] = "existing"
            return None
        # Use the same CLI verdict in process so nested gate calls can join the
        # held bundle lock. No side report: its admission walks all sibling outputs.
        code = package_unit.main(
            [
                "--bundle",
                str(root / "bundle"),
                "--out",
                str(output),
                "--unit",
                unit,
                "--assets",
                str(root / "assets"),
                *(["--oracle", str(oracle)] if oracle is not None else []),
                "--assemble-only",
                "--quiet",
            ]
        )
        outcome["assemblyExit"] = code
        if code != package_unit.EXIT_OK:
            outcome["state"] = "existing" if code == package_unit.EXIT_EDITS_REFUSED else "assembly"
            return None
        record = _read(output / unit / package_unit.MANIFEST_NAME)
        if (
            record["unit"] != unit
            or record["construction_status"] != package_unit.STATUS_ASSEMBLED
            or record["has_engine_working_copy"] is not True
            or not (output / unit / "migration-brief.md").is_file()
        ):
            raise ValueError("Construction did not establish the requested unit")
        if oracle is None and (record["kind"] != "datasource" or not record["artifacts"]["model"]):
            raise ValueError("Expected a standalone model package")
        outcome.update(assembled=True, selfContained=record["self_contained"] is True)
        outcome["hasSpec"] = record["artifacts"]["migration_spec"] == "migration-spec.json"
        return record["data_sources"]["binding"] is not None


def _check(
    package: Path, bind: bool, outcome: dict, *, expected: bytes | None = None, digest: str | None = None
) -> None:
    if bind and outcome["hasSpec"]:
        outcome["bindingExit"] = package_unit.bind_package(str(package)).exit_code
    if expected is None:
        ready = _invoke("check_reference_readiness.py", package, "--json", "-")
    else:
        ready = _invoke(
            "check_reference_readiness.py", package, "--json", "-", "--commissioned-model", expected=expected
        )
    outcome["readinessExit"] = ready.returncode
    outcome["checkedAt"] = time.time_ns() // 1_000_000
    report = json.loads(ready.stdout)
    (verdict,) = report["package_readiness"]
    if report["status"] != verdict["status"] or report["packages_scanned"] != 1:
        raise ValueError("Readiness result does not identify one package")
    if expected is not None and ready.returncode == 0:
        (role,) = report["role_identity"]
        if (
            role["kind"] != "datasource"
            or role["topology"] != "standalone_datasource"
            or role["verdict"] != "START_READY"
            or not digest
            or role["source_identity"] != {"kind": "datasource", "sha256": digest}
        ):
            raise ValueError("Readiness did not establish standalone model scope")
    if report["status"] in {"START_READY", "CANNOT_ESTABLISH", "FINDINGS"}:
        outcome["readiness"] = report["status"]
    if not outcome.get("hasSpec"):
        outcome["state"] = "spec"
    elif outcome.get("bindingExit", 0) != 0:
        outcome["state"] = "binding"
    elif (
        ready.returncode == 0
        and report["status"] == "START_READY"
        and report["packages_start_ready"] == 1
        and outcome["selfContained"]
    ):
        outcome["state"] = "ready"
    else:
        outcome["state"] = "check"


def package_model(row: dict, site: str, progress: Callable[[str], None]) -> None:
    """Reconcile the commissioned source against the native model before any package writes."""
    outcome = row["package"] = {"state": "evidence", "assembled": False}
    root = atlas_retry.admitted_run(row["run"], site)
    with package_data_access.gate_transaction(root / "bundle"):
        provider, receipt = start_migration.verified_commission(root, row["id"])
        unit = provider.record["legacy_folder"]
        row["unit"] = unit
        dest = root / "packages" / unit
        if any(folder.resolve(strict=True) != folder for folder in (root / "packages", root / "scratch")):
            return
        if start_migration.harvest.refuse_unignored_output(
            dest,
            None,
            artifacts=("migration-brief.md", "package-manifest.json", "fabric/model.pbip", "assets/source.tds"),
        ):
            return
        with package_data_access.gate_transaction(dest):
            bind = _assemble(root, None, unit, outcome)
            if bind is None:
                return
            if bind and outcome["hasSpec"]:
                outcome["bindingExit"] = package_unit.bind_package(str(dest)).exit_code
                if outcome["bindingExit"]:
                    outcome["state"] = "binding"
                    return
            identity = (dest, unit, provider.luid, provider.physical.sha256)
            expected = readiness.model_expectation(*identity)
        progress("readiness")
        # The checker process must acquire its own package lock and read authority.
        checked = outcome.copy()
        _check(dest, False, checked, expected=expected, digest=provider.physical.sha256)
        with package_data_access.gate_transaction(dest):
            if checked["state"] == "ready" and (
                start_migration.verified_commission(root, row["id"]) != (provider, receipt)
                or readiness.model_expectation(*identity) != expected
            ):
                raise ValueError("Commission changed during model preparation")
            outcome.update(checked)


def package_workbook(row: dict, inputs: RunInputs, progress: Callable[[str], None]) -> None:
    """Keep diagnostic packages and conversion failures distinct from handoff clearance."""
    if not eligible(row):
        return
    outcome = {"state": "evidence", "assembled": False}
    row["package"] = outcome
    root = Path(row["run"])
    oracle = Path(row.get("collectionRun", root)) / "oracle"
    try:
        book = _admitted_book(row, inputs)
        unit = book["id"]
        row["unit"] = unit
        if book["package"] is not None or book["stage"] != "converted" or book["handover"] != "present":
            if book["package"] is not None:
                outcome["state"] = "existing"
            return
        if not _owned(root, unit, row["id"]):
            outcome["state"] = "delivery"
            return
        if any(
            path.resolve(strict=True) != path for path in (oracle, root / "packages", root / "scratch")
        ) or start_migration.harvest.refuse_unignored_output(
            root / "packages" / unit,
            None,
            artifacts=(
                "migration-brief.md",
                "package-manifest.json",
                "fabric/report.pbip",
                "assets/source.twbx",
                "oracle/images/view.png",
            ),
        ):
            return
        bind = _assemble(root, oracle, unit, outcome)
        if bind is not None:
            progress("readiness")
            _check(root / "packages" / unit, bind, outcome)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        AttributeError,
        IndexError,
        SystemExit,
    ):
        outcome["state"] = "check" if outcome["assembled"] else "evidence"


def retry_stage(row: dict) -> str | None:
    """Retry delivery failures, not a source/ownership refusal or a saved repair verdict."""
    package = row.get("package") or {}
    if not row.get("unit") or not eligible({**row, "package": None}):
        return None
    if package.get("assembled") and package.get("state") in {"check", "interrupted"}:
        return "readiness"
    if not package.get("assembled") and package.get("state") in {"assembly", "interrupted", "evidence"}:
        return "package"
    return None


def _unchanged_project(root: Path) -> bool:
    bundle = root / "bundle"
    receipt, gap = run_estate.read_engine_receipt(bundle)
    if not receipt or not migration_bundle._receipt_matches_bundle(bundle, receipt):  # pylint: disable=protected-access
        return False
    coverage = run_estate.assess_coverage(bundle, receipt, gap)
    if not coverage.complete or coverage.gaps:
        return False
    drift = run_estate.detect_downstream_work(bundle, coverage)
    return not run_estate._without_declared_display_restores(bundle, coverage, drift).total  # pylint: disable=protected-access


def retry_delivery(row: dict, inputs: RunInputs, progress: Callable[[str], None], phase: str) -> None:
    """Never overwrite a prior package or rebind it during a read-only handoff check."""
    previous = row["package"]
    row.setdefault("previousPackages", []).append(previous)
    row["package"] = {"state": "changed", "assembled": False}
    try:
        book = _admitted_book(row, inputs)
        root = atlas_retry.admitted_run(row["run"], inputs.site)
        if phase == "package":
            collection = atlas_artifacts._collection(root, inputs.site)  # pylint: disable=protected-access
            if collection != Path(row.get("collectionRun", root)) or not _unchanged_project(root):
                return
            row["package"] = None
            package_workbook(row, inputs, progress)
            if not row["package"]:
                row["package"] = {"state": "changed", "assembled": False}
            return
        package = atlas_artifacts._package_root(root, book)  # pylint: disable=protected-access
        if not package or not _owned(root, row["unit"], row["id"]):
            return
        outcome = {
            k: previous[k]
            for k in ("assembled", "assemblyExit", "hasSpec", "selfContained", "bindingExit")
            if k in previous
        }
        row["package"] = outcome
        outcome["state"] = "check"
        _check(package, False, outcome)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, IndexError):
        if not row.get("package") or not row["package"].get("assembled"):
            row["package"] = {"state": "changed", "assembled": False}
        else:
            row["package"]["state"] = "check"


def delivery_summary(result: dict, rows: list[dict]) -> None:
    """A delivery-only attempt has no newly allocated collection run."""
    roots = {row["run"] for row in rows}
    if len(roots) == 1:
        result["run"] = roots.pop()
    verified = [row for row in rows if row["package"]["state"] != "changed"]
    for stage in ("preflight", "survey", "assessment", "harvest", "reference", "bundle"):
        passed = sum(row["stages"].get(stage) == "ok" for row in verified)
        if passed:
            result["stages"][stage] = "ok" if passed == len(rows) else "partial"
            result.setdefault("reused", {})[stage] = {"count": passed, "total": len(rows)}


def eligible(row: dict) -> bool:
    """A quality finding may need a repair package; an engine crash has no such output."""
    return bool(
        row.get("run")
        and not row.get("package")
        and not row.get("problem")
        and row.get("batchExit", row.get("bundleExit")) in atlas_batch.REVIEWABLE
        and row.get("bundleExit") in atlas_batch.REVIEWABLE
        and row.get("state") in {"prepared", "failed"}
        and row.get("projectGenerated", True)
        and all(
            row["stages"].get(stage) == "ok" for stage in ("preflight", "survey", "assessment", "harvest", "reference")
        )
        and row["stages"].get("bundle") in {"ok", "failed"}
    )
