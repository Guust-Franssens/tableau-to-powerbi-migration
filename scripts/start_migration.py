"""
purpose: start one Tableau migration. For --file, exit 0 means conversion only, references pending.
usage:   python -B scripts/start_migration.py --file PATH [--runs-parent PATH]
                                               [--storage-decision PATH] [--session-id UUID]
         python -B scripts/start_migration.py [--project NAME|LUID] [--workbook NAME|LUID]
                                               [--env PATH] [--runs-parent PATH]
                                               [--storage-decision PATH] [--session-id UUID]
         python -B scripts/start_migration.py --workbook-id UUID [--workbook-id UUID ...]
         python -B scripts/start_migration.py --datasource-id UUID --from-assessment RUN
         python -B scripts/start_migration.py --assess-only [--html] [--env PATH] [--runs-parent PATH]
                                               [--session-id UUID]

Live workbook starts capture images. Add --require-numeric-comparison only for an explicit comparison
request. Local starts list missing visible pages. Assessment alone never runs a migration.
No start establishes fidelity, START_READY, COMPLETE or deployability.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import lzma
import os
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Protocol, TypeVar

from lxml import etree

if TYPE_CHECKING:
    from run_estate import ProviderInput

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_estate_assets as harvest  # noqa: E402  # pylint: disable=wrong-import-position
import stamp_tableau_provenance as provenance  # noqa: E402  # pylint: disable=wrong-import-position
import work_dirs  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_inventory import inventory_object  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_oracle_manifest import check_recovery_path  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_env import diagnose_env, engine_child_env, require, resolve_env  # noqa: E402  # pylint: disable=wrong-import-position

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
HEARTBEAT_SECONDS = 15.0
SHORT_RUNS_PARENT = Path("C:/t2p")
FRONT_DOOR_ARTIFACTS = (
    "run.json",
    "assessment/estate_survey.json",
    "assessment/assessment.json",
    "assessment/estate.db",
    "assessment/raw/workbooks.json",
    "assets/harvested-workbook.twb",
    "assets/harvested-workbook.twbx",
    "assets/harvested-datasource.tds",
    "assets/harvested-datasource.tdsx",
    "parse-sweep.json",
    "parse-sweep.md",
    "parse-sweep-totals.json",
    "oracle/oracle-manifest.json",
    "oracle/images/reference.png",
    "oracle/data/reference.csv",
    "bundle/report.json",
    "bundle/input_manifest.json",
    "bundle/pbip/reference.json",
)
FRONT_DOOR_HINT = "Fix: use `--runs-parent <short path>` for a new run; never bypass the output guard."
DEFAULT_SITE_NOTE = (
    "NOTE: TABLEAU_SITE is empty, so the Default site of a Tableau Server is used. On Tableau Cloud or any "
    "named site set TABLEAU_SITE in {env_file} to the site contentUrl (the segment after /site/ in the "
    "browser URL), then re-run."
)


class RetryInputs(Protocol):
    """Optional in-process adapter for a verified retry, never selected from CLI paths."""

    def seed(self, root: Path, expected: set[tuple[str, str]]) -> int:
        """Stage unchanged downloads for the native harvester."""

    def views(self, views: list[dict], out: Path, env: dict, *, images_only: bool) -> tuple[list[dict], dict | None]:
        """Retain complete captures for current view revisions."""


class EvidenceError(ValueError):
    """Required evidence is missing, malformed, inconsistent or out of scope."""


@dataclass(frozen=True)
class StageResult:
    """Native child outcome and the artifact path the stage was expected to produce."""

    name: str
    code: int | None
    output: Path


def build_parser() -> argparse.ArgumentParser:
    """CLI surface."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--project",
        help="one exact Tableau project name or LUID (assessment stage is catalogue-only, no usage/IAM/scoring)",
    )
    parser.add_argument(
        "--workbook", help="one exact Tableau workbook name or LUID (assessment stage is catalogue-only)"
    )
    parser.add_argument(
        "--workbook-id",
        action="append",
        default=[],
        metavar="UUID",
        help="Exact Tableau workbook LUID; repeat for one selected batch. No name fallback or project expansion.",
    )
    parser.add_argument("--datasource-id", action="append", metavar="UUID", help="convert one published source only")
    parser.add_argument(
        "--from-assessment", action="append", type=Path, metavar="RUN", help="source site assessment run"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--env", type=Path, default=REPO_ROOT / ".env", help="Tableau environment file")
    source.add_argument(
        "--file", type=Path, action="append", help="one local .twb/.twbx, without Tableau Server access"
    )
    parser.add_argument(
        "--runs-parent", type=Path, help="parent of _runs (default: home/t2p for Windows --file, toolkit otherwise)"
    )
    parser.add_argument("--storage-decision", type=Path, help="engine-owned datasource storage policy JSON")
    parser.add_argument("--session-id", help="Copilot session UUID for run-cost attribution")
    parser.add_argument(
        "--require-numeric-comparison", action="store_true", help="request comparison; also export CSV on live starts"
    )
    parser.add_argument(
        "--assess-only", action="store_true", help="assess a site for Migration Cockpit; do not migrate"
    )
    parser.add_argument("--html", action="store_true", help="also export offline HTML (requires --assess-only)")
    return parser


def valid_workbook_ids(values: object) -> bool:
    """Require canonical IDs; duplicate selectors must not silently collapse downstream."""
    if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
        return False
    try:
        canonical = [str(uuid.UUID(value)) for value in values]
    except ValueError:
        return False
    return canonical == [value.lower() for value in values] and len(set(canonical)) == len(values)


def _read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"{label} is missing or unreadable: {type(exc).__name__}") from exc


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# The shape checks intentionally mirror the survey's machine-readable completeness contract.
# pylint: disable=too-many-branches
def _survey_workbooks(survey: dict, args: argparse.Namespace) -> tuple[dict, list[dict], list[str]]:
    if not isinstance(survey, dict):
        raise EvidenceError("survey must be a JSON object")
    rows = survey.get("workbooks")
    scope = survey.get("scope")
    summary = survey.get("summary")
    if not isinstance(rows, list) or not isinstance(scope, dict) or not isinstance(summary, dict):
        raise EvidenceError("survey workbooks, scope and summary must be present")
    if scope.get("unmatched") != []:
        detail = (
            "; a workbook-centric survey cannot distinguish a missing project from a datasource-only project"
            if args.project
            else ""
        )
        raise EvidenceError(f"survey scope is unmatched or its unmatched evidence is unavailable{detail}")
    selected = scope.get("workbooks_selected")
    total = summary.get("workbooks_total")
    scoped = scope.get("scoped")
    if not _count(selected) or selected != len(rows) or not _count(total) or total != len(rows):
        raise EvidenceError("survey scope counts do not reconcile")
    if not isinstance(scoped, bool) or summary.get("scoped") is not scoped:
        raise EvidenceError("survey scoped flag is missing or inconsistent")
    if any(
        not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values)
        for values in (scope.get("projects"), scope.get("workbooks"))
    ):
        raise EvidenceError("survey selector evidence is unavailable")
    if not rows:
        detail = (
            "; a workbook-centric survey cannot distinguish a missing project from a datasource-only project"
            if args.project
            else ""
        )
        raise EvidenceError(f"survey scope is empty{detail}")
    if bool(args.project or args.workbook or args.workbook_id) != scoped:
        raise EvidenceError("survey scope does not match the requested selectors")
    if not scoped:
        on_site = scope.get("workbooks_on_site")
        if not _count(on_site) or on_site != len(rows):
            raise EvidenceError("site-wide survey completeness is unavailable")
    ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("luid"), str) or not row["luid"]:
            raise EvidenceError("survey contains a workbook without an established LUID")
        ids.append(row["luid"])
    if len(set(ids)) != len(ids):
        raise EvidenceError("survey contains duplicate workbook LUIDs")
    if args.workbook_id and set(ids) != set(args.workbook_id):
        raise EvidenceError("survey workbook LUIDs do not equal the exact batch")
    sources = survey.get("required_datasources")
    if not isinstance(sources, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("luid"), str) or not row["luid"] for row in sources
    ):
        raise EvidenceError("survey required_datasources evidence is unavailable")
    return survey, rows, ids


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_identity(kind: str, luid: object, name: object, *, name_required: bool = True) -> None:
    if not _nonblank(luid):
        raise EvidenceError(f"assessment {kind} is missing a valid LUID")
    if (name is not None and not isinstance(name, str)) or (name_required and not _nonblank(name)):
        raise EvidenceError(f"assessment {kind} is missing a valid name")


_Project = tuple[str, str | None]
_Workbook = tuple[str, str | None, str | None]
_CatalogRow = TypeVar("_CatalogRow", _Project, _Workbook)


def _catalog(database: Path, args: argparse.Namespace) -> tuple[list[_Project], list[_Workbook], bool]:
    try:
        connection = _read_only_database(database)
        try:
            projects = list(connection.execute("SELECT luid, name FROM project"))
            workbooks = list(connection.execute("SELECT luid, name, project_luid FROM workbook"))
        finally:
            connection.close()
    except (OSError, sqlite3.Error) as exc:
        raise EvidenceError(f"assessment catalog is unavailable: {type(exc).__name__}") from exc
    # Only an exact workbook LUID can rule out unnamed candidates. A project name
    # selector still needs every project name to establish uniqueness.
    exact = {row[0] for row in workbooks if row[0] == args.workbook or row[0] in args.workbook_id}
    owners = {row[2] for row in workbooks if row[0] in exact}
    for luid, name in projects:
        required = not exact or (args.project is not None and args.project not in owners) or luid in owners
        _require_identity("project", luid, name, name_required=required)
    for luid, name, _owner in workbooks:
        _require_identity("workbook", luid, name, name_required=not exact or luid in exact)
    return projects, workbooks, any(not _nonblank(row[1]) for row in projects + workbooks)


def _resolve_named(token: str, rows: list[_CatalogRow], label: str) -> _CatalogRow:
    luid_matches = [row for row in rows if row[0] == token]
    matches = luid_matches or [row for row in rows if row[1] and row[1].casefold() == token.casefold()]
    if not matches:
        raise EvidenceError(f"requested {label} did not match the assessment catalog")
    if len(matches) != 1:
        raise EvidenceError(f"requested {label} name is ambiguous; use its LUID")
    return matches[0]


def _resolve_selection(
    database: Path, survey_ids: list[str], args: argparse.Namespace
) -> tuple[list[str], str | None, list[str], bool]:
    projects, workbooks, missing_names = _catalog(database, args)
    catalog_ids = {row[0] for row in workbooks}
    surveyed = set(survey_ids)
    if not surveyed.issubset(catalog_ids):
        raise EvidenceError("survey workbook LUIDs do not join to the assessment catalog")
    project_luid = _resolve_named(args.project, projects, "project")[0] if args.project else None
    # Resolve against every candidate before tolerating any unrelated membership gaps.
    requested = _resolve_named(args.workbook, workbooks, "workbook") if args.workbook else None
    gaps = {luid for luid, _name, owner in workbooks if not _nonblank(owner)}
    if gaps and (not (requested or args.workbook_id) or gaps & surveyed):
        raise EvidenceError("assessment workbook is missing a valid project_luid")
    if args.workbook_id:
        selected = args.workbook_id
        if len([row for row in workbooks if row[0] in surveyed]) != len(selected):
            raise EvidenceError("ambiguous or missing workbook in the assessment catalog")
    elif requested:
        if project_luid and requested[2] != project_luid:
            raise EvidenceError("requested workbook is outside the selected project")
        selected = [requested[0]]
    elif project_luid:
        selected = [row[0] for row in workbooks if row[2] == project_luid]
        if not selected:
            raise EvidenceError("selected project has no workbooks; datasource-only projects are not supported")
    else:
        if surveyed != catalog_ids:
            raise EvidenceError("survey workbook LUIDs do not equal the site catalog")
        selected = survey_ids
    if not selected:
        raise EvidenceError("requested scope contains no workbooks")
    if set(selected) != surveyed:
        raise EvidenceError("survey workbook LUIDs do not equal the requested scope")
    project_ids = {row[0] for row in projects}
    if any(owner not in project_ids for luid, _name, owner in workbooks if luid in surveyed):
        raise EvidenceError("selected workbook project_luid does not match an assessment project")
    return selected, project_luid, selected if requested or args.workbook_id else [], missing_names or bool(gaps)


def _expected_harvest(database: Path, project_luid: str | None, workbook_ids: list[str]) -> set[tuple[str, str]]:
    try:
        connection = _read_only_database(database)
        try:
            if workbook_ids:
                args = (connection, [], [], False, workbook_ids)
            elif project_luid:
                # Project filtering would silently drop standalone sources with unknown membership.
                if any(not _nonblank(owner) for (owner,) in connection.execute("SELECT project_luid FROM datasource")):
                    raise EvidenceError("assessment datasource is missing a valid project_luid")
                args = (connection, [], [project_luid], False)
            else:
                args = (connection, [], [], False)
            todo, _projects, _workbooks, _in_project, _pulled = harvest.scoped_todo(*args)
        finally:
            connection.close()
    except EvidenceError:
        raise
    except TypeError as exc:
        # Project scope sorts providers by name and LUID before returning the selected rows.
        raise EvidenceError("assessment datasource name or LUID is invalid for harvest selection") from exc
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise EvidenceError(f"assessment harvest scope is unavailable: {type(exc).__name__}") from exc
    for kind, luid, name in todo:
        _require_identity(kind, luid, name)
    return {(kind, luid) for kind, luid, _name in todo}


def _read_only_database(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise EvidenceError("assessment database is absent")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _verify_harvest(path: Path, totals_path: Path, expected: set[tuple[str, str]]) -> dict:
    rows = _read_json(path, "harvest parse-sweep")
    totals = _read_json(totals_path, "harvest totals")
    if not isinstance(rows, list) or not isinstance(totals, dict):
        raise EvidenceError("harvest artifacts have the wrong shape")
    identities = []
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in {"workbook", "datasource"}:
            raise EvidenceError("harvest contains an asset without an established identity")
        luid = row.get("luid")
        if not isinstance(luid, str) or not luid:
            raise EvidenceError("harvest contains an asset without an established LUID")
        identities.append((row["kind"], luid))
    if len(set(identities)) != len(identities) or set(identities) != expected:
        raise EvidenceError("harvest asset identities do not equal the requested scope")
    keys = ("both_ok", "ours_only", "theirs_only", "both_fail", "invalid", "never_downloaded")
    if (
        not _count(totals.get("total"))
        or totals["total"] != len(rows)
        or any(not _count(totals.get(key)) for key in keys)
    ):
        raise EvidenceError("harvest totals are incomplete or inconsistent")
    if sum(totals[key] for key in keys) != totals["total"]:
        raise EvidenceError("harvest outcome totals do not close")
    if totals["invalid"] or totals["never_downloaded"]:
        raise EvidenceError(
            f"zero-exit harvest contradicts invalid={totals['invalid']} never_downloaded={totals['never_downloaded']}"
        )
    return totals


def _verify_oracle(path: Path, expected_workbooks: list[str]) -> dict:
    manifest = _read_json(path, "oracle manifest")
    if not isinstance(manifest, dict) or manifest.get("schema") != "tableau-oracle/1":
        raise EvidenceError("oracle manifest schema is unavailable")
    views = manifest.get("views")
    if (
        not isinstance(views, list)
        or not _count(manifest.get("view_count"))
        or manifest["view_count"] != len(views)
        or not _count(manifest.get("captured_complete"))
        or manifest["captured_complete"] != len(views)
    ):
        raise EvidenceError("oracle manifest view coverage is unavailable")
    coverage = set()
    for view in views:
        if not isinstance(view, dict) or not isinstance(view.get("workbook_luid"), str) or not view["workbook_luid"]:
            raise EvidenceError("oracle manifest has a view without an established workbook LUID")
        coverage.add(view["workbook_luid"])
    if not set(expected_workbooks).issubset(coverage) or not coverage.issubset(set(expected_workbooks)):
        raise EvidenceError("oracle workbook coverage does not equal the requested scope")
    return manifest


def _verify_bundle(bundle: Path) -> dict:
    report = _read_json(bundle / "report.json", "bundle report")
    try:
        manifest = _read_json(bundle / "input_manifest.json", "bundle input manifest")
    except EvidenceError as exc:
        raise EvidenceError("bundle input_manifest.scope_bridge is missing or unreadable") from exc
    bridge = manifest.get("scope_bridge") if isinstance(manifest, dict) else None
    if not isinstance(report, dict) or not isinstance(bridge, dict) or bridge.get("status") != "established":
        raise EvidenceError("bundle scope_bridge is missing or not established")
    if not isinstance(report.get("workbooks"), list) or not isinstance(report.get("datasources"), list):
        raise EvidenceError("bundle report counts are unavailable")
    return report


def _stop_process(process: subprocess.Popen) -> None:
    """Stop only this invocation's child process group and reap its direct child."""
    try:
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _path_gate_record(projection: dict | None, allowed: bool | None) -> dict:
    """Select numeric evidence from the owner's result, never source names or another bound."""
    state = projection.get("status") if projection else None
    verdict = (
        "PASS"
        if allowed is True and state == "ok"
        else "OVER_CEILING"
        if allowed is False and state == "over_ceiling"
        else "CANNOT_ESTABLISH"
    )
    measurements = {}
    for kind in ("file", "directory"):
        rows = [row for row in (projection or {}).get("paths", []) if row["kind"] == kind]
        if rows:
            longest = max(rows, key=lambda row: row["length"])
            measurements[kind] = {"length": longest["length"], "ceiling": longest["ceiling"]}
    return {
        "event": "path_gate",
        "owner": "run_estate.py",
        "verdict": verdict,
        "reason": {
            "PASS": "owner_projection_fits",
            "OVER_CEILING": "owner_projection_over_ceiling",
            "CANNOT_ESTABLISH": "owner_projection_unavailable",
        }[verdict],
        "evidence": "bundle#pre_conversion_path_projection",
        "measurements": measurements,
    }


@contextmanager
def _observe_path_gate(owner: Any, observer: Callable[[dict], None]) -> Iterator[None]:
    """Observe the exact child gate and its own projection without changing either result."""
    original_projection = owner.project_estate_path_ceiling
    original_gate = owner.preflight_estate_path_ceiling
    projection = None

    def project(*args: Any, **kwargs: Any) -> dict:
        nonlocal projection
        projection = original_projection(*args, **kwargs)
        return projection

    def gate(*args: Any, **kwargs: Any) -> tuple[bool, str]:
        allowed = None
        try:
            result = original_gate(*args, **kwargs)
            allowed = result[0]
            return result
        finally:
            observer(_path_gate_record(projection, allowed))

    owner.project_estate_path_ceiling = project
    owner.preflight_estate_path_ceiling = gate
    try:
        yield
    finally:
        owner.project_estate_path_ceiling = original_projection
        owner.preflight_estate_path_ceiling = original_gate


def _observed_stage_entry() -> int:
    """Keep numeric progress off stdout and separate from source-controlled names and logs."""
    handle, script, *arguments = sys.argv[1:]
    if os.name == "nt":
        import msvcrt  # pylint: disable=import-outside-toplevel,import-error

        binary_flag: int = getattr(os, "O_BINARY", 0)
        descriptor = msvcrt.open_osfhandle(int(handle), os.O_WRONLY | binary_flag)
    else:
        descriptor = int(handle)
    os.set_inheritable(descriptor, False)
    sys.argv = [script, *arguments]
    with os.fdopen(descriptor, "w", encoding="utf-8") as channel:

        def emit(record: dict) -> None:
            channel.write(json.dumps(record, ensure_ascii=True) + "\n")
            channel.flush()

        stage = {"harvest_estate_assets.py": "harvest", "capture_tableau_oracle.py": "reference"}.get(Path(script).name)

        def progress(current: int, total: int) -> None:
            emit({"event": "progress", "stage": stage, "current": current, "total": total})

        if stage == "harvest":
            return harvest.main(on_progress=progress)
        if stage == "reference":
            import capture_tableau_oracle  # pylint: disable=import-outside-toplevel

            return capture_tableau_oracle.main(on_progress=progress)
        import run_estate  # pylint: disable=import-outside-toplevel

        with _observe_path_gate(run_estate, emit):
            return run_estate.main(arguments)


@contextmanager
def _path_gate_channel(command: list[str], observer: Callable[[dict], None]) -> Iterator[tuple[list[str], dict]]:
    """Keep structured observations separate from inherited live stdout/stderr; no state file."""
    script_indexes = [index for index, token in enumerate(command) if token.endswith(".py")]
    if not script_indexes:
        raise ValueError("bundle script argument unavailable")
    script_index = script_indexes[0]
    read_descriptor, write_descriptor = os.pipe()
    os.set_inheritable(write_descriptor, True)
    options: dict[str, Any]
    if os.name == "nt":
        import msvcrt  # pylint: disable=import-outside-toplevel,import-error

        handle = msvcrt.get_osfhandle(write_descriptor)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [handle]}
        options = {"startupinfo": startup, "close_fds": True}
    else:
        handle = write_descriptor
        options = {"pass_fds": (write_descriptor,)}
    bootstrap = (
        "import sys;sys.path.insert(0,sys.argv.pop(2));"
        "import start_migration;raise SystemExit(start_migration._observed_stage_entry())"
    )
    observed_command = [
        *command[:script_index],
        "-c",
        bootstrap,
        str(handle),
        str(Path(command[script_index]).parent),
        *command[script_index:],
    ]

    observer_errors = []

    def receive() -> None:
        with os.fdopen(read_descriptor, "r", encoding="utf-8") as channel:
            # Keep draining after a storage error: breaking the pipe also kills the producer.
            for line in channel:
                if not observer_errors:
                    try:
                        observer(json.loads(line))
                    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                        observer_errors.append(exc)

    reader = threading.Thread(target=receive, name="path-gate-observer")
    reader.start()
    try:
        yield observed_command, options
    finally:
        os.close(write_descriptor)
        reader.join()
    if observer_errors:
        raise observer_errors[0]


def _run_child(  # pylint: disable=too-many-arguments,too-many-locals
    name: str,
    index: int,
    command: list[str],
    env: dict[str, str],
    output: Path,
    *,
    observer: Callable[[dict], None] | None = None,
    channel_options: dict | None = None,
    total: int = 5,
) -> StageResult:
    if name in {"harvest", "reference", "bundle"} and observer is not None:
        with _path_gate_channel(command, observer) as (observed_command, inherited_options):
            return _run_child(
                name, index, observed_command, env, output, channel_options=inherited_options, total=total
            )
    print(f"[{index}/{total}] {name} - started {time.strftime('%H:%M:%S')}", flush=True)
    options: dict[str, Any] = {"cwd": str(REPO_ROOT), "env": env, "stdout": None, "stderr": None}
    options.update(channel_options or {})
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        options["start_new_session"] = True
    try:
        process_context = subprocess.Popen(command, **options)
    except OSError as exc:
        print(f"[{index}/{total}] {name} - FAILED exit=launch-failed out={output}", flush=True)
        print(f"Could not start {name}: {type(exc).__name__}", file=sys.stderr, flush=True)
        return StageResult(name, None, output)
    with process_context as process:
        started = time.monotonic()
        heartbeat = started + HEARTBEAT_SECONDS
        try:
            while process.poll() is None:
                now = time.monotonic()
                if now >= heartbeat:
                    print(f"[{index}/{total}] {name} - running elapsed={int(now - started)}s", flush=True)
                    heartbeat = now + HEARTBEAT_SECONDS
                time.sleep(min(0.2, max(0.01, heartbeat - now)))
            return StageResult(name, process.wait(), output)
        except KeyboardInterrupt:
            _stop_process(process)
            raise


def _finish_stage(result: StageResult, index: int, status: str, detail: str = "", *, total: int = 5) -> None:
    native = str(result.code) if result.code is not None else "launch-failed"
    suffix = f" {detail}" if detail else ""
    print(f"[{index}/{total}] {result.name} - {status} exit={native}{suffix} out={result.output}", flush=True)


def _preflight(env: dict[str, str], *, observer: Callable[[dict], None] | None = None) -> int:
    command = [
        "powershell",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(REPO_ROOT / "scripts" / "preflight.ps1"),
    ]
    native = None
    state = "launch_failed"
    try:
        native = subprocess.run(command, cwd=REPO_ROOT, env=env, check=False).returncode
        state = "ok" if native == 0 else "failed"
        return native
    except KeyboardInterrupt:
        state = "interrupted"
        return 130
    except OSError as exc:
        print(f"Migration preflight could not start: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 1
    finally:
        if observer is not None:
            observer(
                {"event": "stage", "stage": "preflight", "native_exit_code": native, "state": state, "artifact": None}
            )


def _scope_label(args: argparse.Namespace, env: dict[str, str]) -> tuple[str, str]:
    if args.datasource_id:
        return "datasource", f"model-{args.datasource_id[0][:8]}"
    if args.workbook_id:
        return "workbook_batch", f"{len(args.workbook_id)} workbooks"
    if args.workbook:
        return "workbook", args.workbook
    if args.project:
        return "project", args.project
    site = env.get("TABLEAU_SITE") or "Default"
    return "site", site


def _attribution(args: argparse.Namespace, environ: dict[str, str]) -> dict[str, str]:
    supplied = args.session_id if args.session_id is not None else environ.get("COPILOT_AGENT_SESSION_ID")
    if supplied is None:
        return {"driver": "operator"}
    try:
        session_id = str(uuid.UUID(supplied))
    except (AttributeError, ValueError) as exc:
        raise ValueError("--session-id/COPILOT_AGENT_SESSION_ID must be a UUID") from exc
    return {"driver": "copilot", "session_id": session_id}


def _front_door_command(args: argparse.Namespace, env_path: Path | None, short_root: Path) -> str:
    selector = ["--file", str(args.file)] if args.file else ["--env", str(env_path)]
    command = [sys.executable, "-B", str(SCRIPT), *selector, "--runs-parent", str(short_root)]
    if args.require_numeric_comparison:
        command.append("--require-numeric-comparison")
    for luid in args.workbook_id:
        command.extend(["--workbook-id", luid])
    for flag, value in (
        ("--project", args.project),
        ("--workbook", args.workbook),
        ("--storage-decision", str(args.storage_decision) if args.storage_decision else None),
        ("--session-id", args.session_id),
    ):
        if value:
            command.extend([flag, value])
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def _verify_file_bundle(bundle: Path, digest: str) -> None:
    """A local conversion has no survey bridge. Bind it to the supervised fingerprint instead."""
    report = _read_json(bundle / "report.json", "bundle report")
    workbooks = report.get("workbooks") if isinstance(report, dict) else None
    if not isinstance(workbooks, list) or len(workbooks) != 1 or not isinstance(workbooks[0], dict):
        raise EvidenceError("expected one converted workbook")
    stamp = _read_json(bundle / "source-provenance.json", "source provenance")
    if (
        not provenance.is_success(stamp)
        or stamp["phase"] != {"status": "local_only", "errors": []}
        or stamp["input_count"] != 1
    ):
        raise EvidenceError("expected one local fingerprint")
    record = stamp["inputs"][0]
    local = record.get("input") if isinstance(record, dict) else None
    if not isinstance(local, dict) or local.get("sha256") != digest or record.get("origin") is not None:
        raise EvidenceError("local fingerprint does not match the selected file")


def _file_location_error(parent: Path, source: Path) -> str | None:
    """Check the default Windows destination before reserving a run number or unit ID."""
    root = work_dirs.runs_root(parent)
    if parent.drive.startswith("\\\\") or root.resolve() != root:
        return "the default workbook location must be local and not redirected"

    import run_estate  # pylint: disable=import-outside-toplevel
    import unit_ids  # pylint: disable=import-outside-toplevel

    run = work_dirs.projected_run_dir(root, source.stem)
    unit = unit_ids.format_unit_id(unit_ids.highest_reserved(root) + 1)
    if (
        run_estate.project_estate_path_ceiling(run / "bundle", [unit])["status"] != "ok"
        or run_estate.utf16_len(str(run / "assets" / source.name)) > run_estate.FILE_CEILING
    ):
        return "Desktop path limit exceeded at the default workbook location"
    return None


def _retain_file(
    args: argparse.Namespace, parent: Path | None, attribution: dict, emit: Callable[[dict], None]
) -> tuple[work_dirs.RunPaths, str] | None:
    """Retain the validated snapshot, never the containing directory or a link to the original."""
    try:
        source = args.file.expanduser()
        if not source.is_file() or source.suffix.lower() not in provenance.WORKBOOK_SUFFIXES or "\\" in source.name:
            raise ValueError("not a workbook file")
        raw = source.read_bytes()
        provenance.workbook_root(source, raw, single=True)
    except (
        OSError,
        ValueError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        zlib.error,
        lzma.LZMAError,
        etree.XMLSyntaxError,
    ) as exc:
        print(
            f"--file needs one readable .twb or .twbx containing exactly one workbook ({type(exc).__name__}).",
            file=sys.stderr,
        )
        return None

    relative = f"assets/{source.name}"

    def guard(run_dir: Path) -> None:
        # Probe actual file paths before allocation. Git cannot reliably match directory-only
        # exceptions against a nonexistent directory, so check it again before staging any bytes.
        name = run_dir.name
        if harvest.refuse_unignored_output(
            work_dirs.runs_root(args.runs_parent or parent),
            None,
            artifacts=(name, f"{name}/run.json", f"{name}/{relative}"),
            hint=FRONT_DOOR_HINT,
        ):
            emit({"event": "output_guard", "state": "blocked"})
            raise PermissionError("output guard refused")

    digest = hashlib.sha256(raw).hexdigest()
    metadata = {
        "scope": {"kind": "file", "display": source.name, "selection": {"file": relative, "sha256": digest}},
        "attribution": attribution,
        "front_door": _front_door_options(args),
    }
    try:
        if parent is None:
            parent = work_dirs.default_file_parent()
            if parent is not None and (reason := _file_location_error(parent, source)):
                print(f"Cannot start: {reason}. {FRONT_DOOR_HINT}", file=sys.stderr)
                return None
        guard(work_dirs.runs_root(parent) / "000-front-door-preflight")
        run = work_dirs.allocate_run(source.stem, repo_root=parent, extra_manifest=metadata, before_write=guard)
        guard(run.root)
        print(run.root, flush=True)
        emit({"event": "allocated", "run": str(run.root), "output_guard": "passed"})
        args.file = run.assets / source.name
        with args.file.open("xb") as retained:
            retained.write(raw)
        return run, digest
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Cannot allocate or retain local workbook: {type(exc).__name__}. {FRONT_DOOR_HINT}", file=sys.stderr)
        return None


def _bundle_command(run: work_dirs.RunPaths, storage: Path | None, *, site: bool) -> list[str]:
    command = [
        sys.executable,
        "-u",
        "-B",
        str(REPO_ROOT / "scripts" / "run_estate.py"),
        "--input",
        str(run.assets),
        "--output",
        str(run.bundle),
    ]
    if site:
        command.extend(["--scope-survey", str(run.assessment / "estate_survey.json"), "--tableau-live-lookup"])
    if storage:
        command.extend(["--storage-decision", str(storage)])
    return command


def _front_door_options(args: argparse.Namespace) -> dict:
    # The engine child runs with cwd=REPO_ROOT, so a relative policy resolves there.
    decision = args.storage_decision
    options: dict[str, str | bool | None] = {
        "storage_decision": str((REPO_ROOT / decision.expanduser()).resolve()) if decision else None
    }
    if args.require_numeric_comparison:
        options["require_numeric_comparison"] = True
    return options


def _engine_started(bundle: Path) -> bool | None:
    if (bundle / "engine-output-receipt.json").exists():
        return True
    phase_file = bundle / "phase-timings.json"
    if not phase_file.exists():
        return False
    try:
        data = json.loads(phase_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    phases = data.get("phases") if isinstance(data, dict) else None
    if not isinstance(phases, list):
        return None
    return any(isinstance(phase, dict) and phase.get("phase") == "engine_run" for phase in phases)


def _summary(  # pylint: disable=too-many-arguments,too-many-locals
    run: Path,
    bundle: Path,
    oracle: Path,
    overall: int,
    *,
    fidelity: str,
    assessing: bool = False,
    report: Path | None = None,
    reason: str = "assessment_evidence_unrecognized",
    admin_insights: str = "not_judged",
    admin_insights_reason: str = "not_judged",
) -> None:
    print("NEXT STEPS", flush=True)
    if assessing:
        if report is not None and report.is_file():
            print(f"REPORT {report}", flush=True)
        print(f"Admin Insights: {admin_insights} ({admin_insights_reason})", flush=True)
        print("Open this run in the Migration Cockpit canvas (t2p-run-overview).", flush=True)
        if overall == 0:
            print("1. Review the assessment and choose scope; this is not migration readiness.", flush=True)
            print(
                "2. `t2p start --project <name>` creates a NEW run, repeats the survey and reads a "
                "catalogue-only assessment until future bundle support.",
                flush=True,
            )
            print("ASSESSMENT COMPLETE (not migration readiness)", flush=True)
        elif overall == 3 and reason == "lineage_incomplete":
            print("ASSESSMENT INCOMPLETE (lineage_incomplete); review inventory, not migration order.", flush=True)
        elif overall == 3:
            print(f"ASSESSMENT INCOMPLETE ({reason}); fix the cause before deciding next steps.", flush=True)
        elif overall == 130:
            print("ASSESSMENT INTERRUPTED; inspect retained evidence before deciding next steps.", flush=True)
        else:
            print(f"ASSESSMENT FAILED ({reason}); fix the cause before deciding next steps.", flush=True)
        print(f"Overall exit={overall}.", flush=True)
        print(f"RUN {run}", flush=True)
        return
    if overall == 0:
        print("1. Compare the working/shipping report with Tableau before calling the migration done.", flush=True)
    else:
        print(
            "1. Remedy the reported blocking input or reference-capture issue, then inspect retained artifacts.",
            flush=True,
        )
    handover = bundle / "handover"
    for label, path, present in (
        ("BUNDLE", bundle, (bundle / "report.json").is_file()),
        ("HANDOVER", handover, handover.is_dir()),
        ("REFERENCES", oracle, (oracle / "oracle-manifest.json").is_file()),
    ):
        state = "present" if present else "absent"
        print(f"{label} {path} ({state})", flush=True)
    units = run / "UNITS.md"
    if units.is_file():
        print(f"UNITS {units}", flush=True)
        print(
            "Unit IDs: `python scripts/t2p.py units list --runs-parent "
            f"{run.parent.parent}`; use the exact printed unit ID for handoff.",
            flush=True,
        )
    if overall == 0:
        print("2. Continue in this run with @tableau-migrator. Packaging generates the brief.", flush=True)
    phrase = (
        "BUNDLE + REFERENCES CAPTURED; fidelity NOT VERIFIED; not START_READY, COMPLETE or deployable."
        if overall == 0
        else f"Migration front door did not establish success; {fidelity}."
    )
    print(f"Overall exit={overall}. {phrase}", flush=True)
    print(f"RUN {run}", flush=True)


def _retry_capture(
    retry: RetryInputs, argv: list[str], output: Path, emit: Callable[[dict], None], env: dict[str, str]
) -> StageResult:
    """The Migration Cockpit worker owns the verified inputs; never put private cache paths on the CLI."""
    import capture_tableau_oracle  # pylint: disable=import-outside-toplevel

    def report(event: dict) -> None:
        try:
            emit(event)
        except RuntimeError as exc:
            raise EvidenceError("Cannot record reference retry progress") from exc

    def reuse(views: list[dict], out: Path, settings: dict) -> tuple[list[dict], dict | None]:
        records, policy = retry.views(views, out, settings, images_only="--images-only" in argv)
        report({"event": "reuse", "stage": "reference", "count": len(records), "total": len(views)})
        return records, policy

    def progress(current: int, total: int) -> None:
        report({"event": "progress", "stage": "reference", "current": current, "total": total})

    try:
        code = capture_tableau_oracle.main(argv=argv, reuse=reuse, on_progress=progress, confirmed_env=env)
    except RuntimeError:
        # Match the capture subprocess: a failed Tableau session does not invalidate downloaded assets.
        code = 1
    return StageResult("reference", code, output)


def _model_json(path: Path) -> Any:
    return json.loads(check_recovery_path(path).read_bytes(), object_pairs_hook=inventory_object)


def _unique_source(rows: object, luid: str, key: str = "id") -> dict:
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise EvidenceError("Invalid datasource inventory")
    matches = [row for row in rows if str(row.get(key)).casefold() == luid]
    if len(matches) != 1 or matches[0][key] != luid:
        raise EvidenceError("Expected one exact published source")
    return matches[0]


def assessed_source(root: Path, luid: str, env: dict[str, str]) -> dict:
    """Join the original dated assessment, raw inventory and catalogue before allocating a model."""
    # Status imports the front door lazily to reconstruct workbook reruns.
    import run_status  # pylint: disable=import-outside-toplevel,cyclic-import

    snapshot, _ = run_status.build_status(root, workspace=True)
    context = snapshot.get("site_context") or {}
    site_key = run_status._site_key(env["TABLEAU_SERVER_URL"], env["TABLEAU_SITE"])  # pylint: disable=protected-access
    planning = snapshot.get("planning") or {}
    if not site_key or context.get("site_key") != site_key or context.get("assessment_scope") != "site":
        raise EvidenceError("Assessment belongs to a different or unknown site")
    if snapshot.get("intent") != "assessment" or snapshot["assessment"]["assessment"] != "established":
        raise EvidenceError("Expected one published source from this site's established assessment")
    assessment = root / "assessment"
    document = _model_json(assessment / "assessment.json")
    projection = document.get("standalone_sources") if isinstance(document, dict) else None
    if (
        not isinstance(projection, dict)
        or not _nonblank(planning.get("assessed_at"))
        or projection.get("assessed_at") != planning["assessed_at"]
        or projection.get("site") != env["TABLEAU_SITE"]
        or not harvest.valid_site_id(projection.get("site_id"))
    ):
        raise EvidenceError("Reassess this site to establish standalone source identity")
    selected = _unique_source(planning.get("datasources"), luid, "luid")
    version = _unique_source(projection.get("datasources"), luid)
    raw = _unique_source(_model_json(assessment / "raw" / "datasources.json"), luid)
    if version != harvest.source_revision(raw) or version["name"] != selected.get("name"):
        raise EvidenceError("Cannot reconcile the datasource inventory")
    return {"site_id": projection["site_id"], "source_revision": version}


def _check_model_scope(root: Path, expected: dict) -> None:
    manifest = _model_json(root / "run.json")
    if not isinstance(manifest, dict) or manifest.get("scope") != expected:
        raise EvidenceError("Commissioned datasource scope changed")


def _check_model_observation(path: Path, admitted: dict) -> None:
    rows = _model_json(path)
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise EvidenceError("Expected one datasource observation")
    row = rows[0]
    if (
        row.get("luid") != admitted["source_revision"]["id"]
        or row.get("kind") != "datasource"
        or not harvest.valid_model_observation(row.get("observation"), admitted)
        or "download_error" in row
    ):
        raise EvidenceError("Cannot confirm commissioned download")


def verified_model(root: Path, luid: str) -> str:
    """Use the native selection, working model and receipt, not a guessed folder name."""
    provider, _ = verified_commission(root, luid)
    return provider.record["legacy_folder"]


def verified_commission(root: Path, luid: str) -> tuple[ProviderInput, dict]:
    """Return the actual input and receipt checked together at the conversion boundary."""
    import migration_bundle  # pylint: disable=import-outside-toplevel
    import run_estate  # pylint: disable=import-outside-toplevel
    import run_status  # pylint: disable=import-outside-toplevel,cyclic-import
    from engine_source import resolve_engine  # pylint: disable=import-outside-toplevel

    bundle = root / "bundle"
    if not run_status.model_conversion_passed(root):
        raise EvidenceError("Standalone model adjudication missing or unsuccessful")
    try:
        provider = run_estate.provider_input(root / "assets", bundle, luid, resolve_engine())
    except ValueError as exc:
        raise EvidenceError("Cannot establish commissioned datasource input") from exc
    report = _read_json(bundle / "report.json", "model report")
    receipt, gap = run_estate.read_engine_receipt(bundle)
    coverage = run_estate.assess_coverage(bundle, receipt, gap)
    if (
        run_estate.provider_output_issue(provider, bundle, report)
        or not receipt
        or not migration_bundle._receipt_matches_bundle(bundle, receipt)  # pylint: disable=protected-access
        or not coverage.complete
        or coverage.gaps
    ):
        raise EvidenceError("Cannot establish one receipted model for the selected datasource")
    if (
        receipt.get("artifacts") != migration_bundle.engine_artifact_records(bundle)
        or run_estate.detect_downstream_work(bundle, coverage).total
    ):
        raise EvidenceError("Model no longer matches its engine baseline")
    return provider, receipt


# This entry point is intentionally the five-stage composition; stage contracts stay adjacent here.
# pylint: disable=too-many-locals,too-many-return-statements,too-many-branches,too-many-statements
def main(
    argv: list[str] | None = None,
    *,
    observer: Callable[[dict], None] | None = None,
    diagnostic_env: bool = False,
    retry: RetryInputs | None = None,
) -> int:
    """Run survey, assessment, harvest, reference capture and deterministic conversion."""
    parser = build_parser()
    args = parser.parse_args(argv)
    assessing = args.assess_only
    if args.datasource_id or args.from_assessment:
        if any(
            (
                args.workbook_id,
                args.file,
                assessing,
                args.project is not None,
                args.workbook is not None,
                args.require_numeric_comparison,
                retry is not None,
            )
        ):
            parser.error("Standalone sources cannot be combined with assessment, workbook or retry options")
        if (
            len(args.datasource_id or []) != 1
            or not valid_workbook_ids(args.datasource_id)
            or len(args.from_assessment or []) != 1
        ):
            parser.error("Expected one --datasource-id UUID and --from-assessment RUN without workbook options")
        args.datasource_id[0] = args.datasource_id[0].lower()
    if args.workbook_id:
        if assessing or args.file or args.project is not None or args.workbook is not None:
            parser.error("--workbook-id cannot be combined with --file, --assess-only, --project or --workbook")
        if not valid_workbook_ids(args.workbook_id):
            parser.error("--workbook-id requires distinct Tableau UUIDs")
    if retry is not None and (assessing or args.file):
        parser.error("Only live migrations accept a retry adapter")
    if args.html and not assessing:
        parser.error("--html requires --assess-only")
    stage_total = (4 if args.html else 3) if assessing else (2 if args.datasource_id else 5)
    if assessing and (
        args.project is not None
        or args.workbook is not None
        or args.storage_decision is not None
        or args.require_numeric_comparison
    ):
        parser.error("--assess-only does not accept migration options")
    if args.require_numeric_comparison:
        print(
            "Numeric comparison requested. Pass --require-numeric-comparison when packaging. "
            "The current checker cannot establish COMPLETE.",
            file=sys.stderr,
        )

    def emit(record: dict) -> None:
        if observer is not None:
            observer(record)

    def finish(result: StageResult, index: int, state: str, detail: str = "") -> None:
        _finish_stage(result, index, state, detail, total=stage_total)
        emit(
            {
                "event": "stage",
                "stage": result.name,
                "native_exit_code": result.code,
                "state": state.lower(),
                "artifact": str(result.output.relative_to(root)),
            }
        )

    def run_child(name: str, index: int, command: list[str], environment: dict[str, str], output: Path) -> StageResult:
        try:
            options = {"total": stage_total} if stage_total != 5 else {}
            if name in {"harvest", "reference", "bundle"} and observer is not None:
                return _run_child(name, index, command, environment, output, observer=observer, **options)
            return _run_child(name, index, command, environment, output, **options)
        except KeyboardInterrupt:
            emit({"event": "stage", "stage": name, "native_exit_code": None, "state": "interrupted", "artifact": None})
            raise

    if args.project is not None and not args.project:
        parser.error("--project must not be empty")
    if args.workbook is not None and not args.workbook:
        parser.error("--workbook must not be empty")
    try:
        attribution = _attribution(args, os.environ)
    except ValueError as exc:
        parser.error(str(exc))
    parent = args.runs_parent.expanduser().resolve() if args.runs_parent else None
    if args.file:
        if len(args.file) != 1 or args.project is not None or args.workbook is not None or assessing:
            parser.error("--file selects one workbook and conflicts with --project, --workbook and --assess-only")
        args.file = args.file[0]
        stage_total = 1
        selected = _retain_file(args, parent, attribution, emit)
        if selected is None:
            return 1
        run, digest = selected
        root = run.root
        provenance.announce_lookup(False)
        print(
            "Conversion only. References pending. Microsoft schema access and database sign-in are separate.",
            flush=True,
        )
        child_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        try:
            code = _preflight(child_env, observer=observer) if observer is not None else _preflight(child_env)
            if code != 0:
                print(f"Migration preflight failed (exit={code}).", file=sys.stderr)
                return 130 if code == 130 else 1
            command = _bundle_command(run, args.storage_decision, site=False)
            result = run_child("bundle", 1, command, child_env, run.bundle / "report.json")
            if result.code != 0:
                finish(result, 1, "FAILED")
                if result.code == 10:
                    print("PATH CEILING: use t2p status --run on the retained run to check safe retry options.")
                return 130 if result.code == 130 else 1
            _verify_file_bundle(run.bundle, digest)
        except KeyboardInterrupt:
            return 130
        except EvidenceError as exc:
            finish(result, 1, "CANNOT_ESTABLISH", str(exc))
            return 3
        finish(result, 1, "OK")
        import capture_tableau_reference as capture  # pylint: disable=import-outside-toplevel

        code = capture.main([str(root), "--bundle", str(run.bundle), "--source", str(args.file)])
        print(f"BUNDLE {run.bundle}\nReferences pending; fidelity NOT VERIFIED.\nRUN {root}", flush=True)
        # A fresh run normally has no screenshots yet. Asking for them is not a conversion failure.
        return 0 if code in (0, 1) else 1
    env_path = args.env.expanduser().resolve()
    candidate = work_dirs.runs_root(parent) / "000-front-door-preflight"
    artifacts = FRONT_DOOR_ARTIFACTS
    if assessing:
        artifacts += ("assessment/admin_insights.json",)
    if args.html:
        artifacts += ("assessment/assessment-report.html",)
    if harvest.refuse_unignored_output(
        candidate,
        None,
        artifacts=artifacts,
        hint=FRONT_DOOR_HINT,
    ):
        emit({"event": "output_guard", "state": "blocked"})
        print(f"Output guard refused before allocation. {FRONT_DOOR_HINT}", file=sys.stderr, flush=True)
        return 1
    try:
        if diagnostic_env:
            env, diagnostic = diagnose_env(env_path, explicit=argv is not None and "--env" in argv)
            emit({"event": "configuration", **diagnostic})
            if diagnostic["status"] != "READY_TO_ATTEMPT":
                return 3 if diagnostic["status"] == "CANNOT_ESTABLISH" else 1
        else:
            env = resolve_env(env_path)
        require(env)
    except (OSError, ValueError, SystemExit) as exc:
        print(f"Cannot establish Tableau environment: {exc}", file=sys.stderr, flush=True)
        return 1
    if assessing and not env.get("TABLEAU_SITE", ""):
        print(DEFAULT_SITE_NOTE.format(env_file=env_path), file=sys.stderr, flush=True)
    kind, display = _scope_label(args, env)
    metadata = {
        "scope": {
            "kind": kind,
            "display": display,
            "server": env.get("TABLEAU_SERVER_URL", ""),
            "site": env.get("TABLEAU_SITE", ""),
            "selection": {"workbook_ids": args.workbook_id}
            if args.workbook_id
            else {"project": args.project, "workbook": args.workbook},
        },
        "assessment_scope": "catalogue" if kind != "site" else "site",
        "attribution": attribution,
        "front_door": {"env": str(env_path), **_front_door_options(args)},
    }
    if assessing:
        metadata["intent"] = "assessment"
        metadata["assessment_html"] = args.html
    allocation = {}
    if args.datasource_id:
        luid = args.datasource_id[0]
        try:
            source_run = check_recovery_path(args.from_assessment[0].expanduser().absolute())
            database = check_recovery_path(source_run / "assessment" / "estate.db")
            admitted = assessed_source(source_run, luid, env)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            print("Cannot establish assessed datasource. Reassess this site before starting a model.", file=sys.stderr)
            return 3
        metadata["scope"].update(selection={"datasource_id": luid}, **admitted)

        def guard_model(folder: Path) -> None:
            outputs = (*artifacts, *harvest.model_artifacts(admitted["source_revision"]))
            if harvest.refuse_unignored_output(folder, None, artifacts=outputs, hint=FRONT_DOOR_HINT):
                emit({"event": "output_guard", "state": "blocked"})
                raise PermissionError("Model run is not private")

        allocation["before_write"] = guard_model
    try:
        run = work_dirs.allocate_run(display, repo_root=parent, extra_manifest=metadata, **allocation)
        if args.datasource_id:
            guard_model(run.root)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Run allocation refused: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    root = run.root.resolve()
    emit({"event": "allocated", "run": str(root), "output_guard": "passed"})
    assessment = root / "assessment"
    survey_path = assessment / "estate_survey.json"
    asset_root = root
    oracle_root = root / "oracle"
    bundle = root / "bundle"
    print(root, flush=True)
    child_env = engine_child_env(env)
    child_env["PYTHONUNBUFFERED"] = "1"
    common_python = [sys.executable, "-u", "-B"]
    failed = False
    invalid = False
    fidelity = "fidelity NOT VERIFIED"
    assessment_observation = {
        "admin_insights": "not_judged",
        "admin_insights_reason": "not_judged",
    }

    def finalize_assessment(code: int, reason: str) -> int:
        return _finalize(
            root,
            bundle,
            oracle_root,
            code == 1,
            code == 3,
            fidelity,
            code=code,
            assessing=True,
            report=assessment / "assessment-report.html" if args.html else None,
            reason=reason,
            admin_insights=assessment_observation["admin_insights"],
            admin_insights_reason=assessment_observation["admin_insights_reason"],
        )

    try:
        preflight_code = _preflight(child_env, observer=observer) if observer is not None else _preflight(child_env)
        if preflight_code == 130:
            print("Migration interrupted during preflight.", flush=True)
            if assessing:
                return finalize_assessment(130, "interrupted")
            return _finalize(root, bundle, oracle_root, True, False, fidelity, code=130)
        if preflight_code != 0:
            print(f"Migration preflight FAILED exit={preflight_code}", flush=True)
            if assessing:
                return finalize_assessment(1, "preflight_failed")
            failed = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)

        if args.datasource_id:
            # A source has no views. Bracket its one download with live reads on the same frozen target.
            emit({"event": "stage", "stage": "reference", "state": "not_applicable", "native_exit_code": None})
            model_stage = "harvest"
            try:
                command = [
                    *common_python,
                    str(REPO_ROOT / "scripts" / "harvest_estate_assets.py"),
                    "--out",
                    str(root),
                    "--db",
                    str(database),
                    "--datasource-id",
                    luid,
                ]
                _check_model_scope(root, metadata["scope"])
                result = run_child("harvest", 1, command, child_env, root / "parse-sweep.json")
                _check_model_scope(root, metadata["scope"])
                if result.code != 0:
                    finish(result, 1, "FAILED")
                    return 130 if result.code == 130 else 1
                _verify_harvest(result.output, root / "parse-sweep-totals.json", {("datasource", luid)})
                _check_model_observation(result.output, admitted)
                finish(result, 1, "OK")
                model_stage = "bundle"
                command = _bundle_command(run, args.storage_decision, site=False) + ["--datasource-id", luid]
                _check_model_scope(root, metadata["scope"])
                _check_model_observation(result.output, admitted)
                result = run_child("bundle", 2, command, child_env, bundle / "report.json")
                if result.code != 0:
                    finish(result, 2, "FAILED")
                    return 130 if result.code == 130 else 1
                _check_model_scope(root, metadata["scope"])
                unit = verified_model(root, luid)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                emit({"event": "stage", "stage": model_stage, "state": "cannot_establish", "native_exit_code": None})
                print(
                    f"Cannot establish datasource {model_stage} ({type(exc).__name__}). "
                    "Check the connection and retained evidence.",
                    file=sys.stderr,
                )
                return 3
            finish(result, 2, "OK")
            print(
                f"MODEL {unit}\nBUNDLE {bundle}\nReferences not applicable. "
                f"Conversion only; not START_READY.\nRUN {root}"
            )
            return 0

        survey_command = [
            *common_python,
            str(REPO_ROOT / "scripts" / "run_engine_survey.py"),
            "--server",
            env["TABLEAU_SERVER_URL"],
            "--site",
            env.get("TABLEAU_SITE", ""),
            "--pat-name",
            env["TABLEAU_PAT_NAME"],
            "--env-file",
            str(env_path),
            "--json",
            str(survey_path),
        ]
        if args.project:
            survey_command.extend(["--project", args.project])
        if args.workbook:
            survey_command.extend(["--workbook", args.workbook])
        for luid in args.workbook_id:
            survey_command.extend(["--workbook", luid])
        result = run_child("survey", 1, survey_command, child_env, survey_path)
        survey = None
        if assessing and result.code == 1:
            import run_estate  # pylint: disable=import-outside-toplevel

            survey = run_estate.ambiguous_assessment_survey(survey_path)
        if result.code != 0 and survey is None:
            finish(result, 1, "FAILED")
            if assessing and not env.get("TABLEAU_SITE", ""):
                print(DEFAULT_SITE_NOTE.format(env_file=env_path), file=sys.stderr, flush=True)
            if assessing:
                return finalize_assessment(3 if result.code == 3 else 1, "survey_failed")
            failed = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        try:
            survey, _survey_rows, survey_ids = _survey_workbooks(survey or _read_json(survey_path, "survey"), args)
            survey_counts = f"workbooks={len(survey_ids)} required_sources={len(survey['required_datasources'])}"
        except EvidenceError as exc:
            finish(result, 1, "CANNOT_ESTABLISH", str(exc))
            if assessing:
                return finalize_assessment(3, "survey_unrecognized")
            invalid = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        incomplete_lineage = result.code == 1
        if incomplete_lineage:
            finish(result, 1, "CANNOT_ESTABLISH", f"{survey_counts} ambiguous sources; continuing assessment only")
        else:
            finish(result, 1, "OK", survey_counts)

        if assessing:
            assess_command = [
                *common_python,
                str(REPO_ROOT / "scripts" / "assess_estate.py"),
                "--env",
                str(env_path),
                "--out",
                str(assessment),
                "--survey",
                str(survey_path),
            ]
            result = run_child("assessment", 2, assess_command, child_env, assessment)
            if result.code != 0 and not env.get("TABLEAU_SITE", ""):
                print(DEFAULT_SITE_NOTE.format(env_file=env_path), file=sys.stderr, flush=True)
            if result.code not in {0, 3}:
                finish(result, 2, "FAILED")
                return finalize_assessment(1, "assessment_failed")

            import assessment_report  # pylint: disable=import-outside-toplevel

            state = assessment_report.evidence_state(assessment, html_requested=False)
            assessment_observation.update(
                admin_insights=state["admin_insights"],
                admin_insights_reason=state["admin_insights_reason"],
            )
            if state["assessment"] not in {"established", "degraded_primary"}:
                finish(result, 2, "CANNOT_ESTABLISH", state["assessment_reason"])
                return finalize_assessment(3, state["assessment_reason"])
            degraded_primary = state["assessment"] == "degraded_primary"
            if result.code == 3 and not degraded_primary:
                finish(result, 2, "CANNOT_ESTABLISH", "assessment_exit_mismatch")
                return finalize_assessment(3, "assessment_exit_mismatch")
            finish(
                result,
                2,
                "OK" if not degraded_primary else "CANNOT_ESTABLISH",
                "degraded_primary" if degraded_primary else "",
            )

            collector_code = 3 if degraded_primary else 0
            if not degraded_primary:
                collector_path = assessment / "admin_insights.json"
                collector_command = [
                    *common_python,
                    str(REPO_ROOT / "scripts" / "admin_insights_collector.py"),
                    "--env",
                    str(env_path),
                    "--db",
                    str(assessment / "estate.db"),
                    "--out",
                    str(collector_path),
                ]
                result = run_child("admin_insights", 3, collector_command, child_env, collector_path)
                collector_code = result.code if result.code is not None else 1
                state = assessment_report.evidence_state(assessment, html_requested=False)
                if collector_code not in {0, 3}:
                    finish(result, 3, "FAILED")
                elif collector_code == 3 or state["admin_insights"] not in {"available", "unavailable"}:
                    finish(result, 3, "CANNOT_ESTABLISH")
                else:
                    finish(result, 3, "OK")

            if args.html:
                report_path = assessment / "assessment-report.html"
                report_command = [
                    *common_python,
                    str(REPO_ROOT / "scripts" / "assessment_report.py"),
                    "--run",
                    str(assessment),
                ]
                result = run_child("report", 4, report_command, child_env, report_path)
                if result.code != 0:
                    finish(result, 4, "FAILED")
                    return finalize_assessment(1, "report_publication_failed")
            try:
                final_state = assessment_report.evidence_state(assessment) if args.html else state
                assessment_observation.update(
                    admin_insights=final_state["admin_insights"],
                    admin_insights_reason=final_state["admin_insights_reason"],
                )
                if args.html:
                    if final_state["report"] != "current":
                        finish(result, 4, "CANNOT_ESTABLISH", "report_not_current")
                        return finalize_assessment(3, "report_not_current")
                    finish(result, 4, "OK")
            except (BrokenPipeError, OSError, RuntimeError):
                return 1
            if final_state["assessment"] not in {"established", "degraded_primary"}:
                return finalize_assessment(1, final_state["assessment_reason"])
            if degraded_primary or final_state["assessment"] == "degraded_primary":
                return finalize_assessment(3, "degraded_primary")
            if collector_code == 3:
                if final_state["admin_insights"] != "cannot_establish":
                    return finalize_assessment(3, "admin_insights_unrecognized")
                return finalize_assessment(3, final_state["admin_insights_reason"])
            if collector_code != 0:
                return finalize_assessment(1, "collector_no_result")
            if final_state["admin_insights"] not in {"available", "unavailable"}:
                return finalize_assessment(1, "collector_no_result")
            if incomplete_lineage or final_state["assessment_reason"] == "lineage_incomplete":
                return finalize_assessment(3, "lineage_incomplete")
            return finalize_assessment(0, "none")

        assess_command = [
            *common_python,
            str(REPO_ROOT / "scripts" / "assess_estate.py"),
            "--env",
            str(env_path),
            "--out",
            str(assessment),
            "--survey",
            str(survey_path),
        ]
        if kind != "site":
            assess_command.append("--catalogue-only")
            print(
                "assessment mode: catalogue only (workbook, datasource and project listings, plus survey "
                "dependencies); usage, IAM and scoring are NOT measured (unknown, not zero). "
                "The three site-wide listings are still read before selection. "
                "Run `t2p assess` for the full estate assessment.",
                flush=True,
            )
        result = run_child("assessment", 2, assess_command, child_env, assessment)
        if result.code != 0:
            finish(result, 2, "FAILED")
            failed = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        degradation_note = ""
        try:
            assessment_doc = _read_json(assessment / "assessment.json", "assessment")
            if not isinstance(assessment_doc, dict):
                raise EvidenceError("assessment JSON or database is absent")
            if assessment_doc.get("degraded") is True and assessment_doc.get("degraded_primary") is False:
                degradation_note = "; secondary assessment degradation"
            if not (assessment / "estate.db").is_file():
                raise EvidenceError("assessment JSON or database is absent")
            selected_workbooks, project_luid, workbook_ids, catalog_gaps = _resolve_selection(
                assessment / "estate.db", survey_ids, args
            )
            expected = _expected_harvest(assessment / "estate.db", project_luid, workbook_ids)
            if {luid for kind, luid in expected if kind == "workbook"} != set(survey_ids):
                raise EvidenceError("harvest workbook LUIDs do not equal the survey scope")
            required = {("datasource", row["luid"]) for row in survey["required_datasources"]}
            if not required.issubset(expected):
                raise EvidenceError("harvest scope is missing a survey-required datasource LUID")
            db_counts = (
                f"workbooks={len(assessment_doc['workbooks'])}"
                if isinstance(assessment_doc.get("workbooks"), list)
                else "workbooks=unavailable"
            )
            if catalog_gaps:
                db_counts += "; incomplete catalog: unrelated name or project_luid missing"
        except (EvidenceError, KeyError) as exc:
            finish(result, 2, "CANNOT_ESTABLISH", str(exc) + degradation_note)
            invalid = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        finish(result, 2, "OK", db_counts + degradation_note)

        harvest_command = [
            *common_python,
            str(REPO_ROOT / "scripts" / "harvest_estate_assets.py"),
            "--env",
            str(env_path),
            "--out",
            str(asset_root),
            "--db",
            str(assessment / "estate.db"),
        ]
        if workbook_ids:
            for luid in workbook_ids:
                harvest_command.extend(["--workbook-id", luid])
        elif project_luid:
            harvest_command.extend(["--project-id", project_luid])
        if retry is not None:
            reused = retry.seed(root, expected)
            emit({"event": "reuse", "stage": "harvest", "count": reused, "total": len(expected)})
        result = run_child("harvest", 3, harvest_command, child_env, asset_root / "parse-sweep.json")
        if result.code != 0:
            finish(result, 3, "FAILED")
            failed = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        try:
            totals = _verify_harvest(asset_root / "parse-sweep.json", asset_root / "parse-sweep-totals.json", expected)
        except EvidenceError as exc:
            finish(result, 3, "CANNOT_ESTABLISH", str(exc))
            invalid = True
            return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)
        finish(result, 3, "OK", f"assets={totals['total']}")

        oracle_command = [
            *common_python,
            str(REPO_ROOT / "scripts" / "capture_tableau_oracle.py"),
            "--env",
            str(env_path),
            "--out",
            str(oracle_root),
            "--images" if args.require_numeric_comparison else "--images-only",
            "--reference-best",
        ]
        for luid in selected_workbooks:
            oracle_command.extend(["--workbook-id", luid])
        if len(args.workbook_id) > 1:
            # One authenticated session, bounded view workers; each view's legs stay serial.
            oracle_command.extend(["--workers", "4"])
        if retry is not None:
            result = _retry_capture(
                retry, oracle_command[len(common_python) + 1 :], oracle_root / "oracle-manifest.json", emit, env
            )
        else:
            result = run_child("reference", 4, oracle_command, child_env, oracle_root / "oracle-manifest.json")
        if result.code == 0:
            try:
                manifest = _verify_oracle(oracle_root / "oracle-manifest.json", selected_workbooks)
                finish(result, 4, "OK", f"views={manifest['view_count']}")
            except EvidenceError as exc:
                finish(result, 4, "CANNOT_ESTABLISH", str(exc))
                invalid = True
        else:
            finish(result, 4, "FAILED")
            failed = True

        bundle_command = _bundle_command(run, args.storage_decision, site=True)
        result = run_child("bundle", 5, bundle_command, child_env, bundle / "report.json")
        if result.code == 10:
            engine_state = _engine_started(bundle)
            if engine_state is False:
                print(
                    "PATH CEILING: stopped before conversion; allocated run and harvested inputs retained.", flush=True
                )
            elif engine_state is True:
                print("PATH CEILING: bundle was built and retained.", flush=True)
            else:
                print(
                    "PATH CEILING: engine phase cannot be established; retained output is not classified.", flush=True
                )
                invalid = True
            print(
                "Workbook folders already use compact unit IDs where eligible, so this refusal names a long "
                "datasource or residual source name. Fallback only: rerun in a new run (old run retained): "
                + _front_door_command(args, env_path, SHORT_RUNS_PARENT),
                flush=True,
            )
            finish(result, 5, "FAILED")
            failed = True
        elif result.code == 12:
            print(
                "UNIT IDS: staging or index evidence was refused; the bundle is retained. "
                "Resolve the named cause, then retry this run; hard-link failures never fall back to copying.",
                flush=True,
            )
            finish(result, 5, "FAILED")
            failed = True
        elif result.code != 0:
            finish(result, 5, "FAILED")
            failed = True
        else:
            try:
                report = _verify_bundle(bundle)
                finish(
                    result,
                    5,
                    "OK",
                    f"workbooks={len(report['workbooks'])} datasources={len(report['datasources'])}",
                )
            except EvidenceError as exc:
                finish(result, 5, "CANNOT_ESTABLISH", str(exc))
                invalid = True
    except KeyboardInterrupt:
        print("Migration interrupted; invocation-owned child work was cancelled and reaped.", flush=True)
        return _finalize(root, bundle, oracle_root, True, False, fidelity, code=130)
    return _finalize(root, bundle, oracle_root, failed, invalid, fidelity)


# The separate flags encode wrapper precedence without conflating invalid evidence and failed stages.
# pylint: disable=too-many-arguments,too-many-positional-arguments
def _finalize(
    run: Path,
    bundle: Path,
    oracle: Path,
    failed: bool,
    invalid: bool,
    fidelity: str,
    *,
    code: int | None = None,
    assessing: bool = False,
    report: Path | None = None,
    reason: str = "assessment_evidence_unrecognized",
    admin_insights: str = "not_judged",
    admin_insights_reason: str = "not_judged",
) -> int:
    overall = code if code is not None else (3 if invalid else 1 if failed else 0)
    _summary(
        run,
        bundle,
        oracle,
        overall,
        fidelity=fidelity,
        assessing=assessing,
        report=report if report is not None and report.is_file() else None,
        reason=reason,
        admin_insights=admin_insights,
        admin_insights_reason=admin_insights_reason,
    )
    return overall


if __name__ == "__main__":
    raise SystemExit(main())
