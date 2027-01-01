"""
purpose: print read-only, non-certifying observations for one explicitly selected local run.
usage:   python -B scripts/run_status.py --run <absolute-local-run-directory> [--json [--workspace]]

Exit 0 means the diagnostic inputs were assessable, NOT START_READY, COMPLETE, or process
liveness. Use Python's -B startup flag: even imports must not write bytecode. This command never
allocates, repairs, searches other runs, launches processes, or performs network operations.
"""

from __future__ import annotations

# pylint: disable=missing-class-docstring,missing-function-docstring,too-many-instance-attributes
# pylint: disable=too-many-return-statements,too-many-locals,too-many-branches

import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any

import check_path_ceiling as ceiling
import package_data_access as data_access
import package_filesystem as pfs
import stamp_tableau_provenance as prov
import unit_ids
from bundle_corpus import PACKAGE_MARKER, classify_target, is_reparse_entry
from migration_bundle import ENGINE_RECEIPT
from tableau_env import _CREDENTIAL_SHAPE_RE
from work_dirs import CANONICAL_SUBDIRS, REPO_ROOT, RUN_LOCATION_INTACT, check_run_location

PACKAGE_SEARCH_DEPTH = 3  # Flat packages and the retained batch layouts; never an estate crawler.
CERTIFICATION_NOT_CHECKED = "NOT_CHECKED"
# The toolkit checkout comes from this file's own location, never the caller's CWD and never a
# path recorded inside the selected run's metadata.
TOOLKIT_ROOT = REPO_ROOT
LOCATION_UNOBSERVED = "cannot_establish"
PATH_WITHHELD = "(not shown: unprintable path)"
PACKAGE_EDIT_SUBDIR = "fabric"  # The one fixed working-copy directory package_unit writes.
KNOWN_KINDS = {"workbook", "datasource"}
# Recorded vocabularies only, from package_unit and run_estate/stamp_tableau_provenance.
READINESS_STATUSES = {
    "NOT_EVALUATED",
    "NOT_CHECKED",
    "START_READY",
    "COMPLETE",
    "READY",
    "BLOCKED",
    "CANNOT_ESTABLISH",
    "NOT_APPLICABLE",
}
PHASE_STATUSES = {
    "success",
    "local_only",
    "partial",
    "failed",
    "empty",
    "publication_failed",
    "unknown",
    "ok",
    "over_ceiling",
    "unknown_paths",
    "no_paths",
    "cannot_establish",
}
FAILED_PHASE_STATUSES = PHASE_STATUSES - {"success", "local_only", "ok"}
PHASE_NAMES = {
    "engine_run",
    "engine_receipt",
    "provenance",
    "path_ceiling",
    "adjudicate",
    "slice_handovers",
    "slice_only_baseline_backfill",
}
OPERATIONS = set(prov.WORKER_OPERATIONS) | {
    "lookup-origin",
    "download-workbook",
    "build",
    "phase",
    "publish",
    prov.CONSISTENCY_OPERATION,
    "scrub-local-fields",
}
PHASE_CODES = set(prov.INVENTORY_ERROR_CODES) | {
    "collect-inputs-failed",
    "local-fingerprint-failed",
    "live-lookup-refused",
    "live-lookup-failed",
    prov.MSG_INVENTORY_FAILED,
    "content-unavailable",
    "scrub-failed",
    "sign-out-failed",
    "build-failed",
    "empty-input",
    prov.DEADLINE_CODE,
    prov.CANCELLED_CODE,
    "worker-crashed",
    "worker-protocol-invalid",
    "worker-reap-failed",
    "worker-start-failed",
    # stamp_tableau_provenance.consistency_faults emits these via normalize_result.
    "result-not-a-mapping",
    "inputs-not-a-list",
    "input-count-not-an-integer",
    "input-count-negative",
    "input-count-mismatch",
    "phase-status-unassessable",
    "success-without-inputs",
}
KNOWN_INTEGRITY_DAMAGE = {
    pfs.CODE_DIGEST_MISMATCH,
    pfs.CODE_FILE_MISSING,
    pfs.CODE_FILE_UNDECLARED,
}


@dataclass
class Finding:
    code: str
    source: str
    reason: str
    unit: str | None = None
    unassessable: bool = False


@dataclass
class Occurrence:
    source: str
    unit: str
    kind: str
    status: str = "observed"


@dataclass
class Location:
    """Where a role's directory WOULD be, plus what was actually observed there.

    `expected` says the path is the standard documented location for that role (or a package
    directory the existing bounded discovery already found); it never asserts that the directory
    exists. `observed` is the only existence claim, and `relationship` is explanatory only - it
    describes spelling, not identity, ownership or safety.
    """

    name: str
    path: str | None
    expected: str
    observed: str
    relationship: str
    relative_path: str | None = None


@dataclass
class PackageObservation:
    relative_path: str
    unit: str | None = None
    kind: str | None = None
    scope: str = "UNSCOPED_PACKAGE"
    integrity_status: str = "unassessable"
    integrity_codes: list[str] = field(default_factory=list)
    construction_status: str = "not_recorded"
    self_contained: bool | None = None
    has_engine_working_copy: bool | None = None
    binding_state: str = "not_recorded"
    model_binding: dict[str, Any] = field(default_factory=dict)
    reference: dict[str, Any] = field(default_factory=lambda: {"status": "not_recorded"})
    stored_readiness: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class UnitStatus:
    unit: str | None
    kind: str
    scope: str = "scoped"
    occurrences: list[Occurrence] = field(default_factory=list)
    generated_working_copy: str = "missing"
    handover: str = "missing"
    handover_sources: list[str] = field(default_factory=list)
    package: PackageObservation | None = None
    current_certification: str = CERTIFICATION_NOT_CHECKED
    id: str | None = None  # pylint: disable=invalid-name
    name: str | None = None
    stage: str = "reported"
    working_package: str = "not-started"


@dataclass(kw_only=True)
class _WorkspaceScopeUnit(UnitStatus):
    """Unmatched survey row. The private display ID is never an engine or package key."""

    scope_luid: str


def _problem(findings: list[Finding], source: str, reason: str, unit: str | None = None) -> None:
    findings.append(Finding("UNASSESSABLE_EVIDENCE", source, reason, unit, unassessable=True))


def _safe_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and "/" not in value
        and pfs.is_canonical_key(value)
        and not any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in value)
    )


def _entry_state(path: Path) -> str:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "missing"
    except NotADirectoryError:
        return "not_directory"
    except (OSError, ValueError):
        return "unreadable"
    if is_reparse_entry(info):
        return "unsafe_reparse"
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode):
        return "regular"
    return "special"


def _dir_state(path: Path) -> str:
    state = _entry_state(path)
    if state == "directory":
        return "present"
    if state in {"regular", "special"}:
        state = "not_directory"
    return "missing" if state == "missing" else f"unassessable:{state}"


def _printable(path: Path) -> str | None:
    """A copyable native spelling, withheld when printing it could spoof or reorder output."""
    text = str(path)
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in text):
        return None
    return text


def _relationship(path: Path | None) -> str:
    """Component-aware containment against the toolkit checkout; a lookalike sibling is outside.

    This compares path SPELLING only. It deliberately does not resolve aliases, so it is an
    explanatory label, never an identity, ownership or safety authority.
    """
    if path is None:
        return LOCATION_UNOBSERVED
    toolkit = [os.path.normcase(part) for part in TOOLKIT_ROOT.parts]
    candidate = [os.path.normcase(part) for part in path.parts]
    if candidate == toolkit:
        return "is_toolkit"
    return "inside_toolkit" if candidate[: len(toolkit)] == toolkit else "outside_toolkit"


def _location(name: str, path: Path | None, expected: str, observed: str, relative_path: str | None = None) -> Location:
    """`observed` is a closed three-value vocabulary. Anything a directory reader could not settle
    collapses to `cannot_establish` here; the detailed canonical state and its finding are retained
    unchanged in `canonical_subdirs` and `findings`.
    """
    return Location(
        name=name,
        path=None if path is None else _printable(path),
        expected=expected,
        observed=observed if observed in {"present", "missing"} else LOCATION_UNOBSERVED,
        relationship=_relationship(path),
        relative_path=relative_path,
    )


def _toolkit_location() -> Location:
    """Observed 'present' from this module's own import location, never from a filesystem probe:
    `work_dirs` was loaded out of `<toolkit>/scripts`, so the checkout root existed at import. This
    keeps a rejected selection from triggering any syscall at all.
    """
    return _location("toolkit", TOOLKIT_ROOT, "standard", "present")


def _unestablished_locations() -> list[Location]:
    """Identity was not accepted, so no run-derived location is offered - not even its spelling."""
    return [_toolkit_location(), _location("selected_run", None, "standard", LOCATION_UNOBSERVED)]


def _locations(run: Path, states: dict[str, str], packages: list[tuple[Path, PackageObservation]]) -> list[Location]:
    """Standard roots of the ACCEPTED selected run, plus already-discovered package directories.

    Children of package roots not observed present stay unobserved; this is not an atomic snapshot.
    """
    rows = [
        _toolkit_location(),
        _location("selected_run", run, "standard", "present"),
        *(_location(name, run / name, "standard", states[name]) for name in ("bundle", "oracle", "packages")),
    ]
    for path, observation in packages:
        package_state = _dir_state(path)
        rows.append(_location("package", path, "discovered", package_state, observation.relative_path))
        rows.append(
            _location(
                "package_working_copy",
                path / PACKAGE_EDIT_SUBDIR,
                "standard",
                _dir_state(path / PACKAGE_EDIT_SUBDIR) if package_state == "present" else LOCATION_UNOBSERVED,
                observation.relative_path,
            )
        )
    return rows


def _strict_json_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Only called beneath an accepted directory; never follows a rejected parent or marker."""
    state = _entry_state(path)
    if state != "regular":
        return None, "not_regular" if state == "directory" else state
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, "not_utf8"
    except (OSError, ValueError):
        return None, "unreadable"
    try:
        return pfs.parse_manifest_text(text), None
    except pfs._ManifestError as exc:  # pylint: disable=protected-access
        return None, "not_object" if exc.code == pfs.CODE_MANIFEST_NOT_OBJECT else "invalid_json"


def _rel(path: Path, run: Path) -> str:
    return path.relative_to(run).as_posix()


def _directory(path: Path, run: Path, findings: list[Finding]) -> str:
    state = _dir_state(path)
    if state.startswith("unassessable:"):
        _problem(findings, _rel(path, run), state.removeprefix("unassessable:"))
    return state


def _entries(path: Path, run: Path, findings: list[Finding]) -> list[Path] | None:
    try:
        with os.scandir(path) as entries:
            return [path / entry.name for entry in sorted(entries, key=lambda entry: entry.name)]
    except (OSError, ValueError):
        _problem(findings, _rel(path, run), "directory_unreadable")
        return None


def _local_path_problem(raw: str) -> str | None:
    # Inspect the spelling BEFORE Path can normalize it and before any filesystem call.
    spelling = raw.replace("\\", "/")
    if spelling.startswith("//") or spelling.lower().startswith(
        ("/??/", "/device/", "/global??/", "/globalroot/", "/dosdevices/")
    ):
        return "network_or_device_path"
    path = Path(raw)
    if not path.is_absolute():
        return "absolute_local_path_required"
    if os.name == "nt" and (len(path.drive) != 2 or not path.drive[0].isalpha() or path.drive[1] != ":"):
        return "network_or_device_path"
    if any(not _safe_name(part) for part in path.parts[1:]):
        return "unsafe_path_component"
    # A Windows device/drive spelling is not a local POSIX path either.
    if os.name != "nt" and PureWindowsPath(raw).drive:
        return "network_or_device_path"
    return None


def _known(value: Any, allowed: set[str], findings: list[Finding], source: str, unit: str | None = None) -> str | None:
    if isinstance(value, str) and value in allowed:
        return value
    _problem(findings, source, "unknown_recorded_value", unit)
    return None


def _display_known(value: Any, allowed: set[str], findings: list[Finding], source: str, unit: str | None = None) -> str:
    """The display fallback is an observation state, never an accepted identity."""
    return _known(value, allowed, findings, source, unit) or "unknown"


def _flag(value: Any, findings: list[Finding], source: str, unit: str | None) -> bool | None:
    if isinstance(value, bool):
        return value
    _problem(findings, source, "invalid_boolean", unit)
    return None


def _timestamp(value: Any, findings: list[Finding], source: str, unit: str | None = None) -> str | None:
    if isinstance(value, str) and not any(char.isspace() for char in value):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc).isoformat()
        except (ValueError, OverflowError):
            pass
    _problem(findings, source, "invalid_timestamp", unit)
    return None


def _report_occurrences(bundle: Path, findings: list[Finding]) -> tuple[str, list[Occurrence]]:
    report, reason = _strict_json_file(bundle / "report.json")
    if reason is not None:
        _problem(findings, "bundle/report.json", reason)
        return "unestablished", []
    occurrences: list[Occurrence] = []
    scope = "established"
    for key, kind in (("workbooks", "workbook"), ("datasources", "datasource")):
        rows = report.get(key)
        if not isinstance(rows, list):
            _problem(findings, f"bundle/report.json#{key}", "scope_collection_missing_or_invalid")
            scope = "unestablished"
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or not _safe_name(row.get("name")):
                _problem(findings, f"bundle/report.json#{key}[{index}]", "invalid_unit_identity")
                scope = "unestablished"
                continue
            failed = (
                row.get("pbip_status") == "failed" or row.get("viz_status") == "error"
                if kind == "workbook"
                else row.get("status") == "error"
            )
            if failed:
                source = f"bundle/report.json#{key}[{index}]"
                findings.append(Finding("ENGINE_UNIT_FAILED", source, "conversion_failed", row["name"]))
            occurrences.append(Occurrence("engine_report", row["name"], kind, "failed" if failed else "observed"))
    return scope, occurrences


def _pbip_occurrences(run: Path, findings: list[Finding]) -> tuple[str, list[Occurrence]]:
    pbip = run / "bundle" / "pbip"
    state = _directory(pbip, run, findings)
    occurrences: list[Occurrence] = []
    if state == "present":
        children = _entries(pbip, run, findings)
        if children is None:
            return "unassessable:directory_unreadable", []
        for index, child in enumerate(children):
            if not _safe_name(child.name):
                _problem(findings, f"bundle/pbip#entry[{index}]", "invalid_unit_identity")
                continue
            child_state = _directory(child, run, findings)
            occurrences.append(Occurrence("working_copy", child.name, "unknown", child_state))
    return state, occurrences


def _handovers(run: Path, findings: list[Finding]) -> tuple[str, dict[str, list[str]]]:
    root = run / "bundle" / "handover"
    state = _directory(root, run, findings)
    identities: dict[str, list[str]] = {}
    if state != "present":
        return state, identities
    children = _entries(root, run, findings)
    if children is None:
        return "unassessable:directory_unreadable", identities
    for path in children:
        entry = _entry_state(path)
        if entry not in {"regular", "directory"}:
            _problem(findings, _rel(path, run), entry)
            state = "unassessable:handover_inventory"
            continue
        if entry != "regular" or path.suffix.lower() != ".json":
            continue
        document, reason = _strict_json_file(path)
        if reason is not None:
            _problem(findings, _rel(path, run), reason)
            state = "unassessable:handover_inventory"
            continue
        workbook = document.get("workbook")
        if not isinstance(workbook, dict) or not _safe_name(workbook.get("name")):
            _problem(findings, _rel(path, run), "invalid_handover_identity")
            state = "unassessable:handover_inventory"
            continue
        identities.setdefault(workbook["name"], []).append(_rel(path, run))
    for name, paths in identities.items():
        if len(paths) > 1:
            _problem(findings, "bundle/handover", "ambiguous_handover_identity", name)
    return state, identities


def _discover_package_dirs(run: Path, findings: list[Finding]) -> list[Path]:
    found: list[Path] = []

    def walk(root: Path, depth: int) -> None:
        if _entry_state(root / PACKAGE_MARKER) != "missing":
            found.append(root)
            return  # Even a malformed marker is a boundary, never a grouping directory.
        if depth >= PACKAGE_SEARCH_DEPTH:
            return
        for path in _entries(root, run, findings) or []:
            state = _entry_state(path)
            if state == "directory":
                walk(path, depth + 1)
            elif state != "regular":
                _problem(findings, _rel(path, run), state)

    walk(run / "packages", 0)
    return found


def _bindings(manifest: dict[str, Any], observation: PackageObservation, findings: list[Finding]) -> None:
    source, unit = observation.relative_path, observation.unit
    model = manifest.get("model_binding")
    if "model_binding" in manifest:
        if not isinstance(model, dict) or not ({"kind", "state"} & model.keys()):
            _problem(findings, source, "invalid_model_binding", unit)
        else:
            for key, allowed in (
                ("kind", {"no_report", "unreadable", "absent", "byConnection", "byPath"}),
                ("state", {"bound", "unbound"}),
            ):
                if key in model:
                    observation.model_binding[key] = _display_known(model[key], allowed, findings, source, unit)
            if "resolves_in_package" in model:
                observation.model_binding["resolves_in_package"] = _flag(
                    model["resolves_in_package"], findings, source, unit
                )
    # Data-folder binding is the producer's state; model_binding.kind describes a different join.
    if "data_sources" in manifest:
        data = manifest["data_sources"]
        if not isinstance(data, dict) or "binding" not in data:
            _problem(findings, source, "invalid_data_binding", unit)
            observation.binding_state = "unknown"
        elif data["binding"] is None:
            observation.binding_state = "not_required"
        elif isinstance(data["binding"], dict):
            observation.binding_state = _display_known(
                data["binding"].get("state"), {"bound", "unbound"}, findings, source, unit
            )
        else:
            _problem(findings, source, "invalid_data_binding", unit)
            observation.binding_state = "unknown"
    elif "state" in observation.model_binding:
        observation.binding_state = observation.model_binding["state"]  # Recorded legacy shape only.


def _oracle_object_counts(obj: Any) -> tuple[int, int] | None:
    if not isinstance(obj, dict) or not isinstance(obj.get("images"), list) or "data" not in obj:
        return None
    if not all(isinstance(image, str) and pfs.is_canonical_key(image) for image in obj["images"]):
        return None
    if obj["data"] is not None and not (isinstance(obj["data"], str) and pfs.is_canonical_key(obj["data"])):
        return None
    return len(obj["images"]), int(obj["data"] is not None)


def _reference_images(path: Path, integrity: pfs.PackageFilesystemResult) -> int:
    """Count distinct recorded image members, not page matches or coverage."""
    held = pfs.read_verified_member(path, integrity, "reference/manifest.json")
    if not isinstance(held, pfs.HeldVerifiedMember):
        return 0
    try:
        dashboards = pfs.parse_manifest_text(held.content.decode("utf-8"))["dashboards"]
        images = {
            f"reference/{state['image']}"
            for page in dashboards
            for state in page["states"]
            if isinstance(state["image"], str) and state["image"].lower().endswith(".png")
        }
    except (UnicodeError, pfs._ManifestError, TypeError, KeyError):  # pylint: disable=protected-access
        return 0
    return len(images.intersection(row.relative_path for row in integrity.verified_files))


def _reference(
    manifest: dict[str, Any], observation: PackageObservation, findings: list[Finding], captures: int = 0
) -> dict[str, Any]:
    if "oracle" not in manifest and not captures:
        return {"status": "not_recorded"}
    oracle = manifest.get("oracle", {"objects": [], "omissions": []})
    source, unit = observation.relative_path, observation.unit
    if not isinstance(oracle, dict) or not all(isinstance(oracle.get(key), list) for key in ("objects", "omissions")):
        _problem(findings, source, "invalid_oracle_collections", unit)
        return {"status": "unassessable"}
    images = data = 0
    for obj in oracle["objects"]:
        counts = _oracle_object_counts(obj)
        if counts is None:
            _problem(findings, source, "invalid_oracle_object", unit)
            return {"status": "unassessable"}
        images += counts[0]
        data += counts[1]
    if not all(isinstance(row, dict) for row in oracle["omissions"]) or not all(
        oracle.get(key) is None or isinstance(oracle[key], str) for key in ("route", "reason")
    ):
        _problem(findings, source, "invalid_oracle_summary", unit)
        return {"status": "unassessable"}
    omissions = len(oracle["omissions"])
    has_reason = bool(oracle.get("reason"))
    has_oracle = bool(images or data)
    status = "recorded_present" if has_oracle or captures else "recorded_missing"
    if status == "recorded_present" and (omissions or (has_oracle and has_reason)):
        status = "recorded_partial"
    artifacts = manifest.get("artifacts")
    no_report = isinstance(artifacts, dict) and "report" in artifacts and artifacts["report"] is None
    if (
        observation.kind == "datasource"
        and observation.model_binding.get("kind") == "no_report"
        and no_report
        and not oracle["objects"]
        and not omissions
    ):
        status = "not_applicable"
    return {
        "status": status,
        "objects": len(oracle["objects"]),
        "images": images + captures,
        "data": data,
        "omissions": omissions,
        "reason": "recorded_omission" if has_reason and status != "recorded_present" else "not_recorded",
        "semantics": "recorded presence only; content, coverage and fidelity NOT_CHECKED",
    }


def _stored_readiness(manifest: dict[str, Any], observation: PackageObservation, findings: list[Finding]) -> None:
    for key in ("dispatch_readiness", "start_ready", "complete"):
        if key not in manifest:
            continue
        raw = manifest[key]
        source, unit = observation.relative_path, observation.unit
        value = raw if isinstance(raw, dict) else {"status": raw}
        last = {"status": _display_known(value.get("status"), READINESS_STATUSES, findings, source, unit)}
        if "availability" in value:
            last["availability"] = _display_known(
                value["availability"], {"UNAVAILABLE", "AVAILABLE"}, findings, source, unit
            )
        for time_key in ("recorded_at", "checked_at"):
            if time_key in value:
                last[time_key] = _timestamp(value[time_key], findings, source, unit)
        # Prose, commands, tokens and arbitrary nested dictionaries are deliberately never copied.
        observation.stored_readiness.append(
            {
                "source": key,
                "last_observed": last,
                "current_certification": CERTIFICATION_NOT_CHECKED,
            }
        )


def _projection(path: Path, integrity: pfs.PackageFilesystemResult) -> data_access.DataAccessAssessment | None:
    held = pfs.read_verified_member(path, integrity, "data-access.json")
    if not isinstance(held, pfs.HeldVerifiedMember):
        return None
    try:
        return data_access.parse_data_access(held.content.decode("utf-8"))
    except (UnicodeError, data_access.DataAccessProjectionError):
        return None


def _package_observations(
    run: Path, findings: list[Finding], local_packages: set[str] | None = None
) -> list[tuple[Path, PackageObservation]]:
    """Each already-discovered package directory with its observation; the path is never rebuilt
    later from a raw recorded name."""
    observations: list[tuple[Path, PackageObservation]] = []
    for path in _discover_package_dirs(run, findings):
        observation = PackageObservation(_rel(path, run))
        observations.append((path, observation))
        classification = classify_target(path)
        if not classification.declares_self_contained:
            observation.integrity_codes = [classification.code]
            _problem(findings, observation.relative_path, classification.code)
            continue
        manifest, reason = _strict_json_file(path / PACKAGE_MARKER)
        if reason is not None:
            _problem(findings, observation.relative_path, reason)
            observation.integrity_codes = [f"manifest_{reason}"]
            continue
        integrity = pfs.verify_package(path, classification)
        observation.integrity_status = integrity.status
        observation.integrity_codes = list(integrity.codes())
        if _safe_name(manifest.get("unit")):
            observation.unit = manifest["unit"]
        else:
            _problem(findings, observation.relative_path, "invalid_package_identity")
        observation.kind = _known(
            manifest.get("kind"), KNOWN_KINDS, findings, observation.relative_path, observation.unit
        )
        if integrity.status != "clean":
            findings.append(
                Finding(
                    "PACKAGE_INTEGRITY",
                    observation.relative_path,
                    "inspect_retained_bytes",
                    observation.unit,
                    unassessable=integrity.status == "unassessable"
                    or bool(set(integrity.codes()) - KNOWN_INTEGRITY_DAMAGE),
                )
            )
        if "construction_status" in manifest:
            observation.construction_status = _display_known(
                manifest["construction_status"],
                {"ASSEMBLED", "BLOCKED"},
                findings,
                observation.relative_path,
                observation.unit,
            )
        for key in ("self_contained", "has_engine_working_copy"):
            if key in manifest:
                setattr(observation, key, _flag(manifest[key], findings, observation.relative_path, observation.unit))
        _bindings(manifest, observation, findings)
        artifacts = manifest.get("artifacts") if isinstance(manifest.get("artifacts"), dict) else {}
        captures = 0
        if integrity.is_clean and artifacts.get("reference") == "reference":
            captures = _reference_images(path, integrity)
            if not captures:
                _problem(findings, observation.relative_path, "invalid_reference_images", observation.unit)
        observation.reference = _reference(manifest, observation, findings, captures)
        _stored_readiness(manifest, observation, findings)
        if not integrity.is_clean:
            continue
        if observation.binding_state == "unbound":
            if "data_access" not in artifacts and not any(
                row.relative_path == "data-access.json" for row in integrity.verified_files
            ):
                continue  # Legacy package without a projection.
            recorded = _projection(path, integrity)
            if recorded is None or recorded.state in ("blocked", "cannot_establish"):
                findings.extend(
                    Finding("PACKAGE_DATA_ACCESS", observation.relative_path, code, observation.unit)
                    for code in (recorded.codes if recorded else ("projection-invalid",))
                )
        elif local_packages is not None and observation.self_contained and observation.kind == "workbook":
            recorded = _projection(path, integrity)
            if recorded and recorded.state == "local_import_ready" and recorded.effective_scope == "model_and_report":
                local_packages.add(observation.relative_path)
    return observations


def _assemble_units(  # pylint: disable=too-many-arguments
    occurrences: list[Occurrence],
    packages: list[PackageObservation],
    findings: list[Finding],
    *,
    pbip_state: str,
    handover_state: str,
    handovers: dict[str, list[str]],
) -> tuple[list[UnitStatus], list[PackageObservation]]:
    # This join uses already-read observations only. In particular, it never rebuilds a path from
    # a raw unit name, and cannot re-enter a directory an earlier reader rejected.
    kinds: dict[str, set[str]] = {}
    counts: dict[tuple[str, str], int] = {}
    for row in occurrences:
        if row.source == "engine_report":
            kinds.setdefault(row.unit, set()).add(row.kind)
            key = row.kind, row.unit
            counts[key] = counts.get(key, 0) + 1
    ambiguous = {name for name, values in kinds.items() if len(values) > 1}
    ambiguous.update(name for (_kind, name), count in counts.items() if count > 1)
    units: dict[tuple[str, str], UnitStatus] = {}
    for row in occurrences:
        if row.source == "working_copy" and len(kinds.get(row.unit, set())) == 1:
            row.kind = next(iter(kinds[row.unit]))
        key = row.kind, row.unit
        unit = units.setdefault(key, UnitStatus(row.unit, row.kind))
        unit.occurrences.append(row)
        if row.unit in ambiguous:
            unit.scope = "ambiguous"
        elif row.unit not in kinds:
            unit.scope = "working_copy_only"
    for name in sorted(ambiguous):
        findings.append(Finding("AMBIGUOUS_UNIT_IDENTITY", "inventory", "duplicate_or_cross_kind_identity", name))
    for unit in units.values():
        working = [row.status for row in unit.occurrences if row.source == "working_copy"]
        unit.generated_working_copy = working[0] if working else ("missing" if pbip_state == "present" else pbip_state)
        unit.handover_sources = handovers.get(unit.unit, []) if unit.kind == "workbook" else []
        if unit.kind == "datasource":
            unit.handover = "not_applicable"
        elif len(unit.handover_sources) > 1 or (unit.handover_sources and unit.unit in ambiguous):
            unit.handover = "ambiguous"
        elif handover_state.startswith("unassessable:"):
            unit.handover = handover_state
        elif unit.handover_sources:
            unit.handover = "present"
        else:
            unit.handover = "missing" if handover_state == "present" else handover_state
    for name, paths in handovers.items():
        if ("workbook", name) not in units:
            findings.extend(Finding("UNSCOPED_HANDOVER", path, "preserve_and_inspect_identity", name) for path in paths)
    package_counts: dict[tuple[str | None, str | None], int] = {}
    for package in packages:
        key = package.kind, package.unit
        package_counts[key] = package_counts.get(key, 0) + 1
    for package in packages:
        key = package.kind, package.unit
        if package.kind in KNOWN_KINDS and key in units and package.unit not in ambiguous and package_counts[key] == 1:
            units[key].package = package
            package.scope = "associated"
        else:
            findings.append(
                Finding("UNSCOPED_PACKAGE", package.relative_path, "preserve_and_inspect_association", package.unit)
            )
    return sorted(units.values(), key=lambda unit: (unit.kind, unit.unit)), [
        package for package in packages if package.scope == "UNSCOPED_PACKAGE"
    ]


def _phase_record(row: Any, source: str, findings: list[Finding]) -> dict[str, Any]:
    if not isinstance(row, dict):
        _problem(findings, source, "invalid_phase")
        return {"source": source, "last_observed": {"status": "unknown"}, "failed": False}
    last: dict[str, Any] = {}
    if "status" in row:
        last["status"] = _display_known(row["status"], PHASE_STATUSES, findings, source)
    failed = last.get("status") in FAILED_PHASE_STATUSES
    if "exit_code" in row:
        code = row["exit_code"]
        if isinstance(code, int) and not isinstance(code, bool) and -(2**31) <= code < 2**32:
            last["exit_code"] = code
            failed |= code != 0
        else:
            _problem(findings, source, "invalid_exit_code")
    for key in ("elapsed_sec", "started_wall"):
        if key not in row:
            continue
        value = row[key]
        if type(value) not in {int, float} or not 0 <= value < 1e12 or not math.isfinite(value):
            _problem(findings, source, "invalid_phase_time")
            continue
        if key == "started_wall":
            try:
                last["started_at"] = datetime.fromtimestamp(value, timezone.utc).isoformat()
            except (ValueError, OSError, OverflowError):
                _problem(findings, source, "invalid_phase_time")
        else:
            last[key] = value
    phase = _display_known(row.get("phase"), PHASE_NAMES, findings, source)
    return {"source": source, "phase": phase, "last_observed": last, "failed": failed}


def _recorded_phases(run: Path, findings: list[Finding]) -> tuple[dict[str, str], list[dict[str, Any]]]:
    evidence: dict[str, str] = {}
    records: list[dict[str, Any]] = []
    for name in ("source-provenance.json", "phase-timings.json"):
        source = f"bundle/{name}"
        document, reason = _strict_json_file(run / "bundle" / name)
        evidence[source] = reason or "recorded"
        if reason is not None:
            if reason != "missing":
                _problem(findings, source, reason)
            continue
        if name == "phase-timings.json":
            phases = document.get("phases")
            if not isinstance(phases, list):
                _problem(findings, source, "invalid_phase_collection")
                continue
            records.extend(
                _phase_record(row, f"{source}#phases[{index}]", findings) for index, row in enumerate(phases)
            )
            continue
        phase = document.get("phase")
        if not isinstance(phase, dict) or "status" not in phase or not isinstance(phase.get("errors"), list):
            _problem(findings, source, "invalid_provenance_phase")
            continue
        record = _phase_record({**phase, "phase": "provenance"}, source, findings)
        errors = []
        for index, error in enumerate(phase["errors"]):
            error_source = f"{source}#errors[{index}]"
            if not isinstance(error, dict):
                _problem(findings, error_source, "invalid_phase_error")
                errors.append({"code": "unknown", "operation": "unknown"})
                continue
            errors.append(
                {
                    "code": _display_known(error.get("code"), PHASE_CODES, findings, error_source),
                    "operation": _display_known(error.get("operation"), OPERATIONS, findings, error_source),
                }
            )
        record["last_observed"]["errors"] = errors
        record["failed"] |= bool(errors)
        records.append(record)
    return evidence, records


def _model_exit(records: list[dict]) -> int | None:
    verdicts = [record["last_observed"].get("exit_code") for record in records if record.get("phase") == "adjudicate"]
    return verdicts[0] if len(verdicts) == 1 else None


def model_conversion_passed(run: Path) -> bool:
    """An engine receipt alone does not show that standalone adjudication finished."""
    findings: list[Finding] = []
    _, records = _recorded_phases(run, findings)
    return not findings and _model_exit(records) == 0 and not any(row["failed"] for row in records)


def _scope_bridge(
    bundle: Path, units: list[UnitStatus], findings: list[Finding], *, workspace: bool
) -> dict[str, Any] | None:
    """Original names from the receipt-sealed scope bridge; the engine identity stays the join key."""
    manifest, reason = _strict_json_file(bundle / "input_manifest.json")
    bridge = manifest.get("scope_bridge") if reason is None else None
    if not isinstance(bridge, dict):
        return None
    receipt, _reason = _strict_json_file(bundle / ENGINE_RECEIPT)
    try:
        digest = hashlib.sha256((bundle / "input_manifest.json").read_bytes()).hexdigest()
    except OSError:
        digest = None
    if digest is None or not isinstance(receipt, dict) or receipt.get("input_manifest_sha256") != digest:
        findings.append(Finding("SCOPE_BRIDGE_UNSEALED", "bundle/input_manifest.json", "names_not_used"))
        return None
    status = bridge.get("denominator_status")
    counts = bridge.get("counts") if isinstance(bridge.get("counts"), dict) else {}
    denominator = {
        "status": status if status in {"established", "cannot_establish"} else "unknown",
        "counts": {
            key: value for key, value in counts.items() if isinstance(value, int) and not isinstance(value, bool)
        },
    }
    if status != "established":
        return denominator
    report, _reason = _strict_json_file(bundle / "report.json")
    rows = {(unit.kind, unit.unit): unit for unit in units}
    for occurrence in bridge.get("occurrences") or []:
        if not isinstance(occurrence, dict) or occurrence.get("kind") not in KNOWN_KINDS:
            continue
        display = occurrence.get("display")
        name = display.get("name") if isinstance(display, dict) else None
        if not isinstance(name, str):
            continue
        match = occurrence.get("match")
        if occurrence.get("status") == "established" and isinstance(match, dict) and isinstance(report, dict):
            collection, index = report.get(match.get("report_collection")), match.get("report_index")
            if (
                isinstance(collection, list)
                and isinstance(index, int)
                and not isinstance(index, bool)
                and 0 <= index < len(collection)
            ):
                engine = collection[index].get("name") if isinstance(collection[index], dict) else None
                if (occurrence["kind"], engine) in rows:
                    rows[occurrence["kind"], engine].name = name
        elif not bridge.get("issues"):
            luid = occurrence.get("luid")
            if (
                workspace
                and isinstance(luid, str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", luid)
                and not _CREDENTIAL_SHAPE_RE.search(luid)
            ):
                units.append(
                    _WorkspaceScopeUnit(None, occurrence["kind"], name=name, stage="not_started", scope_luid=luid)
                )
            else:
                units.append(UnitStatus(None, occurrence["kind"], name=name, stage="not_started"))
    return denominator


def _unit_columns(run: Path, units: list[UnitStatus], findings: list[Finding]) -> None:
    try:
        index = unit_ids.read_unit_index(run) or []
    except unit_ids.UnitIndexInvalid as exc:
        findings.append(Finding("UNIT_INDEX_INVALID", unit_ids.INDEX_FILE_NAME, exc.reason))
        index = []
    allocated = {(entry["source"]["kind"], entry["id"]) for entry in index}
    for unit in units:
        if unit.unit is None:
            continue
        unit.id = unit.unit if (unit.kind, unit.unit) in allocated else None
        unit.name = unit.name or unit.unit
        if unit.package is not None:
            unit.stage = "packaged"
            unit.working_package = f"{unit.package.relative_path}/{PACKAGE_EDIT_SUBDIR}"
        elif unit.generated_working_copy == "present":
            unit.stage = "converted"


def _path_budget(run: Path, states: dict[str, str]) -> dict[str, Any]:
    """Longest live path per kind under bundle/ and packages/; a pure directory walk."""
    longest: dict[str, dict[str, Any]] = {}
    unknown = 0
    for name in ("bundle", "packages"):
        if states.get(name) != "present":
            continue
        measured, missing = ceiling.collect(run / name, allow_directory=lambda child: _dir_state(child) == "present")
        unknown += len(missing)
        for record in measured:
            best = longest.get(record["kind"])
            if best is None or record["length"] > best["length"]:
                longest[record["kind"]] = record
    repo_runs = [os.path.normcase(part) for part in (TOOLKIT_ROOT / "_runs").parts]
    budget: dict[str, Any] = {
        "runs_parent": _printable(run.parent),
        "root_kind": (
            "repo_local" if [os.path.normcase(part) for part in run.parent.parts] == repo_runs else "external"
        ),
        "unknown": unknown,
    }
    for kind, limit in ((ceiling.KIND_FILE, ceiling.FILE_CEILING), (ceiling.KIND_DIR, ceiling.DIR_CEILING)):
        record = longest.get(kind)
        budget[kind] = {
            "ceiling": limit,
            "longest": None if record is None else record["length"],
            "path": None if record is None else Path(record["path"]).relative_to(run).as_posix(),
            "remaining": None if record is None else limit - record["length"],
        }
    return budget


def _retained_file(run: Path, selection: dict[str, Any]) -> tuple[Path | None, str | None]:
    from migration_bundle import sha256_file  # pylint: disable=import-outside-toplevel

    relative = selection.get("file")
    name = relative.removeprefix("assets/") if isinstance(relative, str) else ""
    digest = selection.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        return None, "invalid_file_selection"
    if (
        set(selection) != {"file", "sha256"}
        or relative != f"assets/{name}"
        or not _safe_name(name)
        or Path(name).suffix.lower() not in (".twb", ".twbx")
    ):
        return None, "invalid_file_selection"
    asset = run / "assets" / name
    if _entry_state(asset.parent) != "directory" or _entry_state(asset) != "regular":
        return None, "retained_file_missing_or_unsafe"
    try:
        if sha256_file(asset) != digest:
            return None, "retained_file_digest_mismatch"
    except OSError:
        return None, "retained_file_unreadable"
    return asset, None


def _rerun(run: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """The front door's own rerun command, rebuilt from the run's recorded selection."""
    import start_migration  # pylint: disable=import-outside-toplevel

    scope = manifest.get("scope") if isinstance(manifest.get("scope"), dict) else {}
    selection = scope.get("selection") if isinstance(scope.get("selection"), dict) else {}
    kind = scope.get("kind")
    front = manifest.get("front_door") if isinstance(manifest.get("front_door"), dict) else {}
    recorded = isinstance(front.get("env"), str)
    attribution = manifest.get("attribution") if isinstance(manifest.get("attribution"), dict) else {}

    def withheld(reason: str) -> dict[str, Any]:
        return {
            "command": None,
            "runs_parent": str(start_migration.SHORT_RUNS_PARENT),
            "authoritative": False,
            "reason": reason,
        }

    def text(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    if kind == "datasource" or "datasource_id" in selection:
        return withheld("requires_source_assessment")
    batch = selection.get("workbook_ids", [])
    if scope.get("kind") == "workbook_batch" or "workbook_ids" in selection:
        if (
            scope.get("kind") != "workbook_batch"
            or set(selection) != {"workbook_ids"}
            or not start_migration.valid_workbook_ids(batch)
        ):
            return withheld("invalid_workbook_batch")
    numeric = front.get("require_numeric_comparison", False)
    if not isinstance(numeric, bool):
        return withheld("invalid_numeric_request")
    args = argparse.Namespace(
        file=None,
        require_numeric_comparison=numeric,
        project=text(selection.get("project")),
        workbook=text(selection.get("workbook")),
        workbook_id=batch,
        storage_decision=text(front.get("storage_decision")) if recorded or kind == "file" else None,
        session_id=text(attribution.get("session_id")),
    )
    if kind == "file":
        if "env" in front or {"server", "site", "project", "workbook"} & scope.keys():
            return withheld("invalid_file_selection")
        if front.get("storage_decision") is not None and (
            not args.storage_decision or _local_path_problem(args.storage_decision)
        ):
            return withheld("invalid_storage_decision")
        if args.session_id and not all(char.isalnum() or char == "-" for char in args.session_id):
            return withheld("invalid_session_id")
        args.file, reason = _retained_file(run, selection)
        if reason:
            return withheld(reason)
        # The Windows front door renders a native command line, not shell escaping.
        if os.name == "nt" and any(char in f"{args.file}{args.storage_decision}" for char in "&;`$%!'()^"):
            return withheld("retained_file_unsafe_command")
        command = start_migration._front_door_command(args, None, start_migration.SHORT_RUNS_PARENT)  # pylint: disable=protected-access
        return {"command": command, "runs_parent": str(start_migration.SHORT_RUNS_PARENT), "authoritative": True}

    expected = "workbook" if args.workbook else "project" if args.project else "site"
    if not batch and expected == "site" and (kind != "site" or selection != {"project": None, "workbook": None}):
        return withheld("invalid_run_selection")
    if not batch and (
        not selection
        or set(selection) - {"project", "workbook"}
        or any(value is not None and (not isinstance(value, str) or not value.strip()) for value in selection.values())
        or scope.get("kind", expected) != expected
    ):
        return withheld("invalid_run_selection")
    env = Path(front["env"]) if recorded else start_migration.build_parser().get_default("env")
    rerun: dict[str, Any] = {
        "command": start_migration._front_door_command(  # pylint: disable=protected-access
            args, env, start_migration.SHORT_RUNS_PARENT
        ),
        "runs_parent": str(start_migration.SHORT_RUNS_PARENT),
        "authoritative": recorded,
    }
    if not recorded:
        rerun["reason"] = "env_and_storage_decision_not_recorded"
        rerun["note"] = "This run did not record its env file or storage decision; check both before rerunning."
    return rerun


def _binding_action(run: Path | None, packages: list[PackageObservation], findings: list[Finding]) -> dict[str, Any]:
    refused = [row for row in findings if row.code == "PACKAGE_DATA_ACCESS"]
    excluded = {row.source for row in refused}
    unbound = [p for p in packages if p.binding_state == "unbound" and p.relative_path not in excluded]
    command = None
    if unbound:
        first = min(p.relative_path for p in unbound)
        target = run / first if run is not None else Path(first)
        command = f'python scripts/set_data_folder.py --package "{target}"'
    headline = "Bind the retained package with `python scripts/set_data_folder.py --package <absolute-package>`."
    if refused:
        codes = ", ".join(sorted({row.reason for row in refused}))
        headline = f"Cannot establish data access ({codes}). Confirm the source with its owner before repackaging."
    return {
        "headline": headline,
        "affected_units": sorted({row.unit for row in refused or unbound if row.unit}),
        "details": [asdict(row) for row in refused],
        "kind": "command" if command else "human",
        "command": command,
        "owner": "set_data_folder.py" if command else "package_unit.py",
        "gate": "data_binding",
    }


def _next_action(  # pylint: disable=too-many-arguments
    run_ok: bool,
    report_scope: str,
    units: list[UnitStatus],
    packages: list[PackageObservation],
    failures: list[dict[str, Any]],
    *,
    findings: list[Finding],
    run: Path | None = None,
    rerun: dict[str, Any] | None = None,
    local_packages: set[str] | None = None,
    standalone: bool = False,
) -> dict[str, Any]:
    affected = sorted(
        {unit.unit for unit in units if unit.unit is not None}
        | {package.unit or package.relative_path for package in packages}
    )
    details: list[Any] = []
    command = None
    if not run_ok:
        headline = "Confirm the explicitly selected local run; child evidence was not read."
        kind, owner, gate = "human", "work_dirs.py", "run_location"
    elif any(finding.unassessable for finding in findings):
        headline = "Inspect unassessable evidence in place; preserve retained work before deciding what to do."
        details = [asdict(finding) for finding in findings if finding.unassessable]
        kind, owner, gate = "agent", "run_status.py", "evidence_unassessable"
    elif failures:
        headline = "Inspect the recorded failed phase; preserve retained work."
        details = failures
        kind, owner, gate = "agent", "run_estate.py", str(failures[0].get("phase"))
        if rerun and any(row["phase"] == "path_ceiling" for row in failures):
            command, gate = rerun["command"], "path_ceiling"
            kind = "command" if command else "agent"
            headline = (
                "Rerun the front door under the short runs parent in a new run; the old run is retained."
                if command
                else f"Inspect the retained selection before a fresh run. No retry command: {rerun['reason']}."
            )
    elif standalone:
        return {
            "headline": "Model conversion only. Check the saved migration plan for the separate package handoff.",
            "affected_units": affected,
            "details": [],
            "kind": "human",
            "command": None,
            "owner": "run_estate.py",
            "gate": "model_conversion",
        }
    elif failed := [row for row in findings if row.code == "ENGINE_UNIT_FAILED"]:
        affected, details = sorted({row.unit for row in failed}), [asdict(row) for row in failed]
        headline = f"Inspect conversion failures for {json.dumps(affected)}; preserve the failed run."
        independent = sorted(
            unit.unit
            for unit in units
            if unit.scope == "scoped"
            and unit.unit not in affected
            and unit.package
            and unit.package.relative_path in (local_packages or ())
        )
        if independent:
            headline += f" In parallel, check reference readiness read-only for {json.dumps(independent)}."
        kind, owner, gate = "agent", "run_estate.py", "engine_run"
    elif any(package.scope == "UNSCOPED_PACKAGE" for package in packages):
        headline = (
            "Preserve package-only or ambiguous package work and inspect its exact identity before associating it."
        )
        details = [asdict(package) for package in packages if package.scope == "UNSCOPED_PACKAGE"]
        kind, owner, gate = "agent", "package_unit.py", "package_association"
    elif any(package.integrity_status != "clean" for package in packages):
        headline = (
            "Inspect retained package changes against the recorded manifest; keep the existing bytes and hashes. "
            "Only if resuming already-admitted work, see docs/reference-readiness.md#resuming-package-review."
        )
        details = [
            {"source": package.relative_path, "codes": package.integrity_codes}
            for package in packages
            if package.integrity_codes
        ]
        kind, owner, gate = "human", "package_unit.py", "package_integrity"
    elif any(package.binding_state == "unbound" for package in packages):
        return _binding_action(run, packages, findings)
    elif gaps := sorted(
        p.unit
        for p in packages
        if p.unit and p.reference["status"] in {"recorded_partial", "recorded_missing", "not_recorded"}
    ):
        affected = gaps
        headline = (
            f"Inspect retained references for {json.dumps(affected)}. Use check_reference_readiness.py on each "
            "requested package cohort to identify missing pages before asking for screenshots."
        )
        kind, owner, gate = "agent", "check_reference_readiness.py", "reference_readiness"
    elif report_scope != "established":
        headline = "Inspect the engine report before treating inventory scope as established."
        kind, owner, gate = "agent", "run_estate.py", "inventory_scope"
    elif any(unit.unit is not None and unit.package is None for unit in units):
        headline = "Dispatch @tableau-migrator for each requested unit. Packaging generates the brief."
        affected = sorted(unit.unit for unit in units if unit.unit is not None and unit.package is None)
        kind, owner, gate = "agent", "tableau-migrator", "not_packaged"
    else:
        headline = (
            "Dispatch @tableau-migrator per unit to check reference coverage and START_READY. Status checked neither."
        )
        kind, owner, gate = "agent", "check_reference_readiness.py", "START_READY"
    return {
        "headline": headline,
        "affected_units": affected,
        "details": details,
        "kind": kind,
        "command": command,
        "owner": owner,
        "gate": gate,
    }


def _assessment_observations(
    run: Path,
    states: dict[str, str],
    findings: list[Finding],
    *,
    html_requested: bool,
    workspace: bool,
) -> tuple[dict[str, Any], list[Location]]:
    """Project the assessment reader's fixed vocabulary without reading its evidence here."""
    assessment_dir = run / "assessment"
    requested = ("assets", "oracle", "bundle", "packages")
    not_requested = {name: "not_requested" for name in requested}
    for name in requested:
        if states.get(name) != "present":
            continue
        entries = _entries(run / name, run, findings)
        if entries:
            _problem(findings, name, "unexpected_assessment_content")

    evidence_names = (
        "estate_survey.json",
        "assessment.json",
        "estate.db",
        "admin_insights.json",
    ) + (("assessment-report.html",) if html_requested else ())
    unsafe = states.get("assessment") not in {"present", "missing"}
    if states.get("assessment") == "present":
        for name in evidence_names:
            entry = _entry_state(assessment_dir / name)
            if entry not in {"regular", "missing"}:
                _problem(findings, f"assessment/{name}", "evidence_unrecognized")
                unsafe = True
    if unsafe:
        evidence = {
            "assessment": "unrecognized",
            "assessment_reason": "evidence_unrecognized",
            "admin_insights": "not_judged",
            "admin_insights_reason": "not_judged",
            "report": "not_judged",
            "report_reason": "not_judged",
        }
    else:
        import assessment_report  # pylint: disable=import-outside-toplevel

        evidence = assessment_report.evidence_state(assessment_dir, workspace=workspace, html_requested=html_requested)

    if evidence["assessment"] == "degraded_primary":
        _problem(findings, "assessment/assessment.json", "assessment_degraded_primary")
    elif evidence["assessment_reason"] == "lineage_incomplete":
        _problem(findings, "assessment/estate_survey.json", "lineage_incomplete")
    elif evidence["assessment"] == "missing":
        _problem(findings, "assessment", "evidence_missing")
    elif evidence["assessment"] == "unrecognized":
        _problem(findings, "assessment", "evidence_unrecognized")
    if evidence["assessment"] in {"established", "degraded_primary"}:
        if evidence["admin_insights"] == "cannot_establish":
            _problem(findings, "assessment/admin_insights.json", "admin_insights_cannot_establish")
        elif evidence["admin_insights"] == "unrecognized":
            _problem(findings, "assessment/admin_insights.json", "evidence_unrecognized")
        elif (
            evidence["admin_insights"] == "not_collected" and evidence["admin_insights_reason"] == "collector_no_result"
        ):
            _problem(findings, "assessment/admin_insights.json", "evidence_missing")
        if evidence["report"] == "stale":
            _problem(findings, "assessment/assessment-report.html", "report_stale")
        elif evidence["report"] == "missing":
            _problem(findings, "assessment/assessment-report.html", "report_missing")
        elif evidence["report"] == "unrecognized":
            _problem(findings, "assessment/assessment-report.html", "evidence_unrecognized")

    status_evidence = {
        key: evidence.get(key)
        for key in (
            "assessment",
            "assessment_reason",
            "admin_insights",
            "admin_insights_reason",
            "report",
            "report_reason",
        )
    }
    locations = _locations(run, states, [])
    locations.append(_location("assessment", assessment_dir, "standard", states.get("assessment", "missing")))
    return {
        "intent": "assessment",
        "not_requested": not_requested,
        "assessment": status_evidence,
        **({"planning": evidence["planning"]} if "planning" in evidence else {}),
        "inventory_scope": "not_requested",
        "child_evidence": {
            name: "not_requested"
            for name in ("survey", "assessment", "admin_insights", "report", "harvest", "reference", "bundle")
        },
        "locations": [asdict(row) for row in locations],
        "canonical_subdirs": states,
        "findings": [asdict(finding) for finding in findings],
        "next_action": (
            {
                "headline": "Inspect incomplete assessment evidence before choosing scope.",
                "affected_units": [],
                "details": [asdict(finding) for finding in findings if finding.unassessable],
                "kind": "human",
                "command": None,
                "owner": "assessment_report.py",
                "gate": "evidence_unassessable",
            }
            if findings
            else {
                "headline": (
                    "Review the HTML assessment and choose scope; this does not establish migration readiness."
                    if html_requested and not workspace
                    else "Choose scope in Migration Cockpit. Assessment does not establish migration readiness."
                ),
                "affected_units": [],
                "details": [],
                "kind": "human",
                "command": None,
                "owner": "start_migration.py",
                "gate": "scope_choice",
            }
        ),
    }, locations


def _site_key(server: Any, site: str) -> str | None:
    """Compare recorded origins and exact contentUrls, not immutable Tableau identities.

    A changed contentUrl cannot match. A display-only rename or reuse of the same URL
    cannot be detected. The digest is for private compatibility checks, not anonymization.
    """
    if not isinstance(server, str):
        return None
    # Accept only bare HTTP(S) origins with DNS-style hosts, never URL credentials or paths.
    match = re.fullmatch(r"(https?)://([a-z0-9.-]+)(?::([0-9]{1,5}))?/?", server, re.ASCII | re.IGNORECASE)
    if not match:
        return None
    scheme, host, port = match.groups()
    if len(host) > 253 or any(
        not label or len(label) > 63 or label.startswith("-") or label.endswith("-") for label in host.split(".")
    ):
        return None
    scheme = scheme.lower()
    number = int(port) if port else (443 if scheme == "https" else 80)
    if not 1 <= number <= 65535:
        return None
    identity = f"t2p-site/1\0{scheme}://{host.lower()}:{number}\0{site}"
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


def _assessment_scope(manifest: dict[str, Any], scope: dict[str, Any]) -> str | None:
    """Collection mode only, never proof of coverage. None means an undeclared historical mode.

    A selector or project/workbook kind implies catalogue-only collection. Conflicting
    declarations are unknown and must not enable usage or IAM planning.
    """
    mode = manifest.get("assessment_scope")
    kind = scope.get("kind")
    selection = scope.get("selection", {})
    if isinstance(selection, dict) and (kind == "datasource" or "datasource_id" in selection):
        import start_migration  # pylint: disable=import-outside-toplevel

        if (
            kind == "datasource"
            and set(selection) == {"datasource_id"}
            and start_migration.valid_workbook_ids([selection["datasource_id"]])
            and mode == "catalogue"
            and "intent" not in manifest
        ):
            return "catalogue"
        return "unknown"
    if not isinstance(selection, dict) or kind not in (None, "site", "project", "workbook", "workbook_batch"):
        return "unknown"
    if kind == "workbook_batch" or "workbook_ids" in selection:
        import start_migration  # pylint: disable=import-outside-toplevel

        if (
            kind != "workbook_batch"
            or set(selection) != {"workbook_ids"}
            or not start_migration.valid_workbook_ids(selection["workbook_ids"])
        ):
            return "unknown"
    scoped = kind in ("project", "workbook", "workbook_batch") or any(
        selection.get(k) is not None for k in ("project", "workbook")
    )
    if scoped and (kind == "site" or manifest.get("intent") == "assessment" or mode == "site"):
        return "unknown"
    if "assessment_scope" not in manifest:
        return None
    if mode == "catalogue" and (kind == "site" or manifest.get("intent") == "assessment"):
        return "unknown"
    return mode if mode in ("site", "catalogue") else "unknown"


def _site_context(scope: dict[str, Any], mode: str | None) -> dict[str, str | None]:
    """Use only the recorded contentUrl, never a selector, display name or environment fallback."""
    site = scope.get("site")
    # Explicit empty contentUrl is Tableau Server's Default site; absence is not.
    known = (
        isinstance(site, str) and re.fullmatch(r"[A-Za-z0-9_-]{0,100}", site) and not _CREDENTIAL_SHAPE_RE.search(site)
    )
    return {
        "site": (site or "Default") if known else None,
        "site_key": _site_key(scope.get("server"), site) if known else None,
        "assessment_scope": mode or "unknown",
    }


def _workspace_reviews(discovered: list[tuple[Path, PackageObservation]]) -> dict[str, Any]:
    """Use the same admitted paths and unambiguous associations as the status inventory."""
    from iteration_receipt import recorded_review  # pylint: disable=import-outside-toplevel

    reviews = {}
    for path, package in discovered:
        if package.scope == "associated" and package.integrity_status != "unassessable":
            review = recorded_review(path)
            if review is not None:
                reviews[package.relative_path] = review
    return reviews


def build_status(run: Path | str, *, workspace: bool = False) -> tuple[dict[str, Any], int]:  # pylint: disable=too-many-statements
    raw = str(run)
    findings: list[Finding] = []
    status: dict[str, Any] = {
        "schema_version": 2,
        "selected_run": raw,
        "diagnostic_contract": "inventory only; not START_READY, COMPLETE, migration readiness or process liveness",
        "current_certification": CERTIFICATION_NOT_CHECKED,
    }
    reason = _local_path_problem(raw)
    path = Path(raw)
    if reason is None:
        # lstat(target) alone still traverses ancestors. Prove them top-down, stopping at the first
        # rejected component; no descendant syscall may pass that boundary.
        for ancestor in [*reversed(path.parents), path]:
            state = _dir_state(ancestor)
            if state != "present":
                reason = f"run_boundary_{state}"
                break
    if reason is not None:
        _problem(findings, "selected_run", reason)
        status["locations"] = [asdict(row) for row in _unestablished_locations()]
        status["findings"] = [asdict(finding) for finding in findings]
        status["next_action"] = _next_action(False, "unestablished", [], [], [], findings=findings)
        return status, 2 if reason in {
            "absolute_local_path_required",
            "network_or_device_path",
            "unsafe_path_component",
        } else 1
    manifest, reason = _strict_json_file(path / "run.json")
    if reason is not None:
        _problem(findings, "run.json", reason)
    else:
        location = check_run_location(manifest, path)
        # The shared location reader's detail contains manifest text. Only its fixed verdicts leave here.
        status["run_location"] = {
            "state": location.state,
            "derived_name_check": location.derived_name_check,
            "path_check": location.path_check,
        }
        if location.state != RUN_LOCATION_INTACT:
            _problem(findings, "run.json", "run_location_unestablished")
    if findings:
        status["locations"] = [asdict(row) for row in _unestablished_locations()]
        status["findings"] = [asdict(finding) for finding in findings]
        status["next_action"] = _next_action(False, "unestablished", [], [], [], findings=findings)
        return status, 1

    status["run_recorded_status"] = (
        _display_known(manifest["status"], {"active"}, findings, "run.json") if "status" in manifest else "not_recorded"
    )
    status["run_recorded_status_semantics"] = "allocation metadata only; not proof of process liveness"
    intent = None
    if "intent" in manifest:
        intent = _display_known(manifest["intent"], {"assessment"}, findings, "run.json")
        status["intent"] = intent
    scope = manifest.get("scope") if isinstance(manifest.get("scope"), dict) else {}
    standalone = scope.get("kind") == "datasource"
    if workspace and intent in (None, "assessment"):
        mode = _assessment_scope(manifest, scope)
        status["site_context"] = _site_context(scope, mode)
        if intent == "assessment" and mode == "unknown":
            _problem(findings, "run.json", "invalid_assessment_scope")
            workspace = False  # Withhold planning, but still diagnose the existing evidence.
    states = {name: _directory(path / name, path, findings) for name in CANONICAL_SUBDIRS}
    if intent == "assessment":
        html_requested = manifest.get("assessment_html", True)
        if not isinstance(html_requested, bool):
            _problem(findings, "run.json", "invalid_assessment_html")
        status.update(
            _assessment_observations(
                path, states, findings, html_requested=html_requested is not False, workspace=workspace
            )[0]
        )
        status["findings"] = [asdict(finding) for finding in findings]
        return status, int(any(finding.unassessable for finding in findings))
    report_scope, reported, working, handovers, records = "unestablished", [], [], {}, []
    pbip_state = handover_state = "not_read"
    phase_evidence = {"bundle/source-provenance.json": "not_read", "bundle/phase-timings.json": "not_read"}
    if states["bundle"] == "present":
        report_scope, reported = _report_occurrences(path / "bundle", findings)
        pbip_state, working = _pbip_occurrences(path, findings)
        handover_state, handovers = _handovers(path, findings)
        phase_evidence, records = _recorded_phases(path, findings)
    else:
        _problem(findings, "bundle/report.json", "parent_boundary_not_established")
    local_packages = set() if any(row.code == "ENGINE_UNIT_FAILED" for row in findings) else None
    discovered = _package_observations(path, findings, local_packages) if states["packages"] == "present" else []
    packages = [observation for _path, observation in discovered]
    units, unscoped = _assemble_units(
        [*reported, *working],
        packages,
        findings,
        pbip_state=pbip_state,
        handover_state=handover_state,
        handovers=handovers,
    )
    failures = [record for record in records if record["failed"]]
    denominator = (
        _scope_bridge(path / "bundle", units, findings, workspace=workspace) if states["bundle"] == "present" else None
    )
    _unit_columns(path, units, findings)
    if standalone and (failures or findings or _model_exit(records) != 0):
        if not failures and _model_exit(records) is None:
            _problem(findings, "bundle/phase-timings.json", "model_verdict_unavailable")
        for unit in units:
            unit.stage = "failed" if failures else "unknown"
    if workspace and discovered:
        status["reviews"] = _workspace_reviews(discovered)
    budget = _path_budget(path, states)
    over = any((budget[kind]["remaining"] or 0) < 0 for kind in (ceiling.KIND_FILE, ceiling.KIND_DIR))
    path_failed = any(record.get("phase") == "path_ceiling" for record in failures)
    budget["rerun"] = _rerun(path, manifest) if over or path_failed else None
    status.update(
        {
            "locations": [asdict(row) for row in _locations(path, states, discovered)],
            "canonical_subdirs": states,
            "inventory_scope": report_scope,
            "scope_denominator": denominator,
            "path_budget": budget,
            "child_evidence": {"bundle/pbip": pbip_state, "bundle/handover": handover_state, **phase_evidence},
            "units": [asdict(unit) for unit in units],
            "unscoped_packages": [asdict(package) for package in unscoped],
            "recorded_phases": records,
            "recorded_failures": failures,
            "findings": [asdict(finding) for finding in findings],
            "next_action": _next_action(
                True,
                report_scope,
                units,
                packages,
                failures,
                findings=findings,
                run=path,
                rerun=budget["rerun"],
                local_packages=local_packages,
                standalone=standalone,
            ),
        }
    )
    return status, int(report_scope != "established" or any(finding.unassessable for finding in findings))


def render_human(status: dict[str, Any]) -> str:
    """One rendering of the SAME normalized records, including duplicates and action details."""
    lines = ["RUN STATUS: DIAGNOSTIC ONLY (NOT readiness)"]
    locations = status.get("locations", [])
    lines.append(f"LOCATIONS: {len(locations)}")
    if status.get("intent") == "assessment":
        lines.append("Intent: assessment")
        lines.append("Not requested: " + json.dumps(status.get("not_requested"), sort_keys=True))
        assessment = status.get("assessment") or {}
        lines.append(f"Assessment: {assessment.get('assessment')} ({assessment.get('assessment_reason')})")
        lines.append(f"Admin Insights: {assessment.get('admin_insights')} ({assessment.get('admin_insights_reason')})")
        lines.append(f"Report: {assessment.get('report')} ({assessment.get('report_reason')})")
    for row in locations:
        # The record keeps its escaped rendering; the copyable native spelling gets its own
        # indented line, and is withheld outright when it could carry control characters.
        record = {key: value for key, value in row.items() if key != "path"}
        lines.append(f"  {json.dumps(record, sort_keys=True, ensure_ascii=True)}")
        lines.append(f"    path: {PATH_WITHHELD if row['path'] is None else row['path']}")
    for key, value in status.items():
        if key == "locations":
            continue
        label = "NEXT ACTION" if key == "next_action" else key
        if isinstance(value, list):
            lines.append(f"{label}: {len(value)}")
            lines.extend(f"  {json.dumps(row, sort_keys=True, ensure_ascii=True)}" for row in value)
        else:
            lines.append(f"{label}: {json.dumps(value, sort_keys=True, ensure_ascii=True)}")
    return "\n".join(lines)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse's default diagnostic interpolates arbitrary argv, including control characters.
        del message
        super().error("invalid arguments; use --help")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = _ArgumentParser(
        prog="run_status.py", description="Print read-only run-status diagnostics for one absolute local run."
    )
    parser.add_argument(
        "--run", required=True, help="absolute local run directory; UNC, devices and reparse aliases refused"
    )
    parser.add_argument("--json", action="store_true", help="print the same normalized observations as JSON")
    parser.add_argument("--workspace", action="store_true", help="include private site, planning and review details")
    args = parser.parse_args(argv)
    if args.workspace and not args.json:
        parser.error("--workspace requires --json")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    status, exit_code = build_status(args.run, workspace=args.workspace)
    print(
        json.dumps(status, indent=None if args.workspace else 2, sort_keys=True) if args.json else render_human(status)
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
