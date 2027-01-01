"""
purpose: Persist an Atlas selection and run its explicitly requested front doors serially.
usage:   python -B atlas_plan.py (private JSON request from the panel on stdin)
"""

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from functools import partial
from pathlib import Path
from typing import TextIO

import assess_site
import atlas_batch
import atlas_package
import atlas_retry
import batch_recovery
import read_handover
import run_estate
import run_status
import start_migration
import unit_ids
import work_dirs

STAGES = ("preflight", "survey", "assessment", "harvest", "reference", "bundle")
PACKAGE_WORKERS = 4


def plan_file(request: dict) -> Path:
    """Use the dated assessment, not a panel ID, as the storage boundary."""
    key = json.dumps([os.path.normcase(request["run"]), request["site"], request["date"]]).encode()
    root = assess_site.ROOT / "_runs"
    if root.resolve() != root:
        raise OSError("Unsafe runs location")
    return root / f".atlas-plan-{hashlib.sha256(key).hexdigest()}.json"


def read_plan(path: Path) -> dict:
    """Read one atomic revision. Never replace unreadable history with an empty draft."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"revision": None, "ids": [], "results": {}, "batch": [], "running": False}
    if path.resolve() != path or not path.is_file() or info.st_nlink != 1:
        raise OSError("Invalid plan file")
    plan = json.loads(path.read_bytes())
    if plan["running"]:
        plan["updatedAt"] = info.st_mtime_ns // 1_000_000
    for row in plan["results"].values():
        if row.get("state") == "failed" and row["stages"].get("bundle") == "failed" and "bundleExit" not in row:
            legacy_projection(row)
    return plan


def legacy_projection(row: dict) -> None:
    """Older results lost the native exit. Show a lower bound, never infer the historical code."""
    run = Path(row.get("run", ""))
    if run.parent != assess_site.ROOT / "_runs" or run.resolve() != run:
        return
    projection = run_estate.project_estate_path_ceiling(run / "bundle", [unit_ids.format_unit_id(1)])
    if projection["status"] == "over_ceiling":
        row["minimumPath"] = {
            item["kind"]: {"length": item["length"], "ceiling": item["ceiling"]} for item in projection["offenders"]
        }


def store(path: Path, plan: dict) -> None:
    """Publish a whole revision even if the panel or worker closes during a write."""
    plan["revision"] = uuid.uuid4().hex
    plan.pop("updatedAt", None)
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="ascii")
    try:
        with temp:
            json.dump(plan, temp, ensure_ascii=True)
        # On Windows a panel reading the previous revision can briefly block replacement.
        for delay in (0.01, 0.02, 0.04, 0.08, 0.16, 0.32, None):
            try:
                os.replace(temp.name, path)
                break
            except PermissionError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                    raise
                time.sleep(delay)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def interrupt(plan: dict) -> None:
    """A free plan lock proves no worker is still writing this batch."""
    if source := plan.pop("modelOperation", None):
        plan["modelResults"][source]["state"] = "interrupted"
        plan["running"] = False
        return
    plan.update(running=False, stopped="interrupted")
    if current := plan.pop("packaging", None):
        for key in plan["batch"]:
            row = plan["results"][key]
            if key in current.get("active", [current["id"]]) or atlas_package.eligible(row):
                previous = row.get("package") or {}
                row["package"] = {**previous, "state": "interrupted", "assembled": bool(previous.get("assembled"))}
    operation = plan.get("operation", {})
    if operation:
        operation["state"] = "interrupted"
    for result in plan["results"].values():
        if result["state"] == "running":
            result["state"] = "interrupted"
            if operation.get("run"):
                result.update(run=operation["run"], stages=operation["stages"])


def matches_assessment(request: dict, ids: list[str], *, models: bool = False) -> bool:
    """Re-admit the local snapshot and every ID immediately before downloading."""
    run = Path(request["run"])
    if run.parent != assess_site.ROOT / "_runs" or run.resolve() != run:
        return False
    snapshot, _ = run_status.build_status(run, workspace=True)
    context = snapshot.get("site_context") or {}
    planning = snapshot.get("planning") or {}
    counts = Counter(item["luid"] for item in planning.get("datasources" if models else "workbooks", []))
    return (
        snapshot.get("intent") == "assessment"
        and context.get("assessment_scope") == "site"
        and context.get("site_key") == request["site"]
        and planning.get("assessed_at") == request["date"]
        and snapshot["assessment"]["assessment"] == "established"
        and all(counts[luid] == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", luid) for luid in ids)
    )


class ScopeChanged(ValueError):
    """An exact ID must never fall back to another workbook's name."""


def record_stage(result: dict, event: dict, ids: list[str] | None = None) -> None:
    """Persist only fixed stage outcomes, never command output or credential diagnostics."""
    if event["event"] == "allocated":
        result["run"] = event["run"]
    elif event["event"] == "path_gate" and event.get("verdict") == "OVER_CEILING":
        result["pathLimits"] = {
            kind: {"length": item["length"], "ceiling": item["ceiling"]}
            for kind, item in event["measurements"].items()
            if kind in {"file", "directory"} and item["length"] > item["ceiling"]
        }
    elif event["event"] == "stage" and event["stage"] in STAGES:
        stage = event["stage"]
        ok = event["state"] == "ok" and event["native_exit_code"] == 0
        if stage == "reference" and not ok:
            result["referenceExit"] = event["native_exit_code"]
        if stage == "bundle":
            result["bundleExit"] = event["native_exit_code"]
            if result["bundleExit"] == run_estate.EXIT_PATH_CEILING:
                result["problem"] = "path" if exceeded_limit(result) else "unknownPath"
        if stage == "survey" and ok:
            survey = Path(result["run"]) / "assessment" / "estate_survey.json"
            data = json.loads(survey.read_bytes())
            if Counter(row["luid"] for row in data["workbooks"]) != Counter(ids or [result["id"]]):
                result["stages"][stage] = "failed"
                raise ScopeChanged
            if not ids:
                result["requiredSources"] = len({row["luid"] for row in data["required_datasources"]})
        result["stages"][stage] = "ok" if ok else "failed"


def review(result: dict, site: str) -> None:
    """Capture the converted workbook unit, not a successful process inferred from files."""
    snapshot, code = run_status.build_status(result["run"], workspace=True)
    books = [unit for unit in snapshot.get("units", []) if unit["kind"] == "workbook"]
    converted = len(books) == 1 and books[0]["stage"] == "converted" and books[0]["id"]
    if (
        code == 0
        and snapshot["site_context"]["site_key"] == site
        and not snapshot.get("recorded_failures")
        and converted
    ):
        report = json.loads((Path(result["run"]) / "bundle" / "report.json").read_bytes())
        (workbook,) = report["workbooks"]
        requests = read_handover.handoff_of(workbook).get("requests")
        if isinstance(requests, list) and all(isinstance(row, dict) for row in requests):
            result["translationRequests"] = len(requests)
        result.update(state="prepared", unit=books[0]["id"])
    else:
        result["problem"] = "evidence"


def stage_observer(path: Path, plan: dict, result: dict) -> Callable[[dict], None]:
    """A shared phase is evidence of batch progress, not an individual workbook verdict."""
    last_write = 0.0

    def observe(event: dict) -> None:
        nonlocal last_write
        if event["event"] == "reuse":
            stage, count, total = event["stage"], event["count"], event["total"]
            if stage not in {"harvest", "reference"} or not 0 <= count <= total:
                raise ValueError("Invalid reuse count")
            result.setdefault("reused", {})[stage] = {"count": count, "total": total}
            store(path, plan)
            return
        if event["event"] == "progress":
            stage, current, total = event["stage"], event["current"], event["total"]
            if stage not in {"harvest", "reference"} or not 0 <= current <= total:
                raise ValueError("Unexpected preparation progress")
            result.setdefault("progress", {})[stage] = {"current": current, "total": total}
            now = time.monotonic()
            if current in (0, total) or now - last_write >= 0.5:
                store(path, plan)
                last_write = now
            return
        record_stage(result, event, plan.get("buildIds", plan["batch"]) if plan["shared"] else None)
        if event["event"] in {"allocated", "stage"}:
            store(path, plan)

    return observe


def exceeded_limit(result: dict) -> bool:
    """Exit 10 also covers unknown projections. Retry only a measured overrun."""
    if result.get("pathLimits"):
        return True
    if not result.get("run"):
        return False
    report = Path(result["run"]) / "bundle" / run_estate.PATH_CEILING_REPORT
    return report.is_file() and json.loads(report.read_bytes()).get("status") == "over_ceiling"


def needs_short_root(luid: str) -> bool:
    """Project a minimum run path without allocating a run or reserving a unit."""
    if not start_migration.SHORT_RUNS_PARENT.is_absolute():
        return False
    folder = f"000-{work_dirs.sanitize_unit_key(luid)}"
    bundle = work_dirs.runs_root(assess_site.ROOT) / folder / "bundle"
    return run_estate.project_estate_path_ceiling(bundle, [unit_ids.format_unit_id(1)])["status"] == "over_ceiling"


def queued(luid: str, prior: dict) -> dict:
    """Retain earlier attempts, never their stage outcomes."""
    runs = [prior.get("run"), prior.get("previousRun"), *prior.get("previousRuns", [])]
    return {
        "id": luid,
        "state": "queued",
        "stages": {},
        "previousRuns": [run for run in runs if run],
        "short": bool(
            prior.get("short") or prior.get("minimumPath") or prior.get("problem") == "path" or needs_short_root(luid)
        ),
    }


def run_selection(path: Path, plan: dict, request: dict, revision: str) -> dict:
    """Run exactly the selected IDs. A measured overrun permits one fresh short-root attempt."""
    ids = plan.get("buildIds", plan["batch"])
    short = any(plan["results"][key]["short"] for key in ids)
    while True:
        result = {"state": "running", "stages": {}, "short": short}
        if plan["shared"]:
            plan["operation"] = result
            scope = [value for key in ids for value in ("--workbook-id", key)]
            for key in ids:
                plan["results"][key].update(state="running", short=short)
        else:
            result = plan["results"][ids[0]]
            result["state"] = "running"
            scope = ["--workbook", ids[0]]
        if short:
            parent = start_migration.SHORT_RUNS_PARENT
            if not parent.is_absolute() or (parent / "_runs").resolve() != parent / "_runs":
                result.update(state="failed", problem="shortRoot")
                return result
            scope.extend(["--runs-parent", str(parent)])
        store(path, plan)

        try:
            options = {"retry": request["retry"]} if request.get("retry") else {}
            code = assess_site.front_door(
                request["session"], revision, scope, stage_observer(path, plan, result), **options
            )
            result.update(code=code, state="failed")
            if not plan["shared"] and code == 0 and all(result["stages"].get(stage) == "ok" for stage in STAGES):
                review(result, request["site"])
        except assess_site.ConnectionChanged:
            result.update(state="failed", problem="connection")
        except ScopeChanged:
            result.update(state="failed", problem="scope")
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, IndexError, SystemExit):
            result.update(state="failed", problem="worker")
        if (
            result.get("problem") != "path"
            or short
            or result.get("code") != 1
            or result["stages"].get("reference") != "ok"
        ):
            return result
        short = True
        for key in ids:
            prior = {**plan["results"][key], **result}
            plan["results"][key] = queued(key, prior)


def _review(rows: list[dict], site: str) -> None:
    try:
        atlas_batch.review(rows, site)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError, AttributeError):
        for row in rows:
            row.update(state="failed", problem="evidence")


def _retry_groups(rows: list[dict], site: str) -> list[list[str]]:
    """Apply the same isolation rules to the initial build and every smaller build."""
    if len(rows) < 2:
        return []
    code = rows[0]["batchExit"]
    ids = [row["id"] for row in rows]
    if code == run_estate.EXIT_ENGINE_FAILED:
        return list(batch_recovery.split(Path(rows[0]["run"]), ids))
    if code == run_estate.EXIT_COLLISION:
        return atlas_batch.collision_groups(Path(rows[0]["run"]), ids, site)
    unaffected = [row["id"] for row in rows if row["state"] == "observed"]
    if unaffected and any(row.get("bundleExit") for row in rows):
        return [unaffected]
    return []


def _recover(path: Path, plan: dict, site: str, revision: str) -> None:
    operation = plan["operation"]

    def begin_group(count: int) -> dict[str, str]:
        operation["groupSize"] = count
        store(path, plan)
        return assess_site.recovery_connection(revision, site)

    def pending(ids: list[str]) -> list[list[str]]:
        groups = _retry_groups([plan["results"][key] for key in ids], site)
        for group in groups:
            for key in group:
                plan["results"][key]["state"] = "running"
        return groups

    def record(ids: list[str], root: Path, code: int | None) -> list[list[str]]:
        rows = [plan["results"][key] for key in ids]
        for row in rows:
            row["previousRuns"].insert(0, row["run"])
            for field in ("problem", "unit", "projectGenerated", "bundleExit", "translationRequests", "views"):
                row.pop(field, None)
            row.update(
                run=str(root),
                collectionRun=operation["run"],
                batchExit=code,
                stages={**operation["stages"], "bundle": "ok" if code == 0 else "failed"},
                code=0 if code == 0 else 1,
                state="failed",
            )
        if code in atlas_batch.REVIEWABLE:
            _review(rows, site)
        groups = pending(ids)
        store(path, plan)
        return groups

    try:
        ids = plan.get("buildIds", plan["batch"])
        retry = pending(ids)
        if not retry:
            return
        operation["isolating"] = True
        store(path, plan)
        batch_recovery.isolate(
            Path(operation["run"]),
            ids,
            record,
            retry=retry,
            begin_group=begin_group,
        )
    except assess_site.ConnectionChanged:
        operation["problem"] = "connection"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError, AttributeError):
        operation["problem"] = "recovery"
    for key in plan.get("buildIds", plan["batch"]):
        row = plan["results"][key]
        if row["state"] == "running":
            row.update(state="failed", problem=operation.get("problem", "recovery"))
    operation["isolating"] = False
    operation.pop("groupSize", None)


def _package_progress(path: Path, plan: dict, total: int) -> Callable[[dict, str | None], None]:
    """Only publish complete row snapshots, including simultaneous phase transitions."""
    lock = threading.Lock()
    active: dict[str, str] = {}
    completed = assembled = checked = 0

    def publish(row: dict, phase: str | None) -> None:
        nonlocal completed, assembled, checked
        with lock:
            key = row["id"]
            plan["results"][key] = copy.deepcopy(row)
            if phase is None:
                del active[key]
                completed += 1
                package = row.get("package") or {}
                assembled += int(package.get("assembled") is True)
                checked += int("readinessExit" in package)
            else:
                active[key] = phase
            if active:
                first = next(iter(active))
                plan["packaging"] = {
                    "id": first,
                    "phase": active[first],
                    "position": completed + 1,
                    "completed": completed,
                    "assembled": assembled + sum(stage == "readiness" for stage in active.values()),
                    "checked": checked,
                    "total": total,
                    "active": dict(active),
                }
            else:
                plan.pop("packaging", None)
            store(path, plan)

    return publish


def _package_lanes(candidates: list[dict], sources: dict[Path, atlas_package.RunInputs]) -> list[list[dict]]:
    lanes: dict[Path, list[dict]] = {}
    for row in candidates:
        root = Path(row["run"])
        unit = sources[root].books.get(row["id"], {}).get("id")
        # Staging and retirement use the same short digest. Serialize collisions.
        lane = atlas_package.staging_path(root, unit) if unit else root
        lanes.setdefault(lane, []).append(copy.deepcopy(row))
    return list(lanes.values())


def _package(path: Path, plan: dict, site: str) -> None:
    delivery = plan.get("delivery", {})
    candidates = [
        plan["results"][key] for key in plan["batch"] if key in delivery or atlas_package.eligible(plan["results"][key])
    ]
    if not candidates:
        return
    publish = _package_progress(path, plan, len(candidates))

    def process(rows: list[dict]) -> None:
        for row in rows:
            inputs = sources[Path(row["run"])]
            phase = delivery.get(row["id"])
            publish(row, phase or "package")
            if phase:
                atlas_package.retry_delivery(row, inputs, partial(publish, row), phase)
            else:
                atlas_package.package_workbook(row, inputs, partial(publish, row))
            publish(row, None)

    with ExitStack() as stack:
        roots = sorted({Path(row["run"]) for row in candidates})
        retries = {Path(plan["results"][key]["run"]) for key in delivery}
        sources = {root: atlas_package.admit_run(root, site, stack, retry=root in retries) for root in roots}
        lanes = _package_lanes(candidates, sources)
        # Each worker joins the held source transaction, never a sibling's
        # destination transaction. Drain all workers before releasing any lock.
        with ThreadPoolExecutor(
            max_workers=min(PACKAGE_WORKERS, len(lanes)), thread_name_prefix="atlas-package"
        ) as pool:
            jobs = [pool.submit(copy_context().run, process, rows) for rows in lanes]
            for job in jobs:
                job.result()


def prepare(path: Path, plan: dict, request: dict, revision: str) -> None:
    """Retain the shared verdict separately from scoped workbook evidence."""
    ids = plan.get("buildIds", plan["batch"])
    if not ids:
        result = plan["operation"] = {"state": "finished", "stages": {}}
    else:
        result = run_selection(path, plan, request, revision)
    if ids and plan["shared"]:
        rows = [plan["results"][key] for key in ids]
        for row in rows:
            row.update({key: value for key, value in result.items() if key not in {"bundleExit", "progress", "reused"}})
            row["batchExit"] = result.get("bundleExit")
        if result.get("bundleExit") in atlas_batch.REVIEWABLE and not result.get("problem"):
            _review(rows, request["site"])
        if (
            result.get("code") == 1
            and not result.get("problem")
            and all(result["stages"].get(stage) == "ok" for stage in STAGES[:-1])
        ):
            _recover(path, plan, request["site"], revision)
        result["state"] = "finished" if all(row["state"] == "prepared" for row in rows) else "blocked"
    if result["state"] not in {"prepared", "finished"}:
        plan["stopped"] = "blocked"
    _package(path, plan, request["site"])
    if plan.get("delivery"):
        if not ids:
            atlas_package.delivery_summary(result, [plan["results"][key] for key in plan["batch"]])
        if any(plan["results"][key]["package"]["state"] != "ready" for key in plan["delivery"]):
            plan["stopped"] = "blocked"
    plan["running"] = False
    plan["finishedAt"] = time.time_ns() // 1_000_000
    store(path, plan)


def selection(plan: dict, request: dict) -> list[str]:
    """Only the saved selection is authorized. Skip completed and review-only work."""
    ids = plan["ids"]
    if (
        request["action"] not in {"prepare", "fresh"}
        or ids != request["ids"]
        or len(ids) != len(set(ids))
        or plan.get("sourceIds", []) != request.get("sourceIds", [])
    ):
        return []
    if request["action"] == "fresh":
        return ids
    batch = []
    for key in ids:
        row = plan["results"].get(key, {})
        if row.get("stages", {}).get("reference") == "failed":
            batch.append(key)
            continue
        if atlas_package.retry_stage(row):
            batch.append(key)
            continue
        if row.get("state") == "prepared" or row.get("bundleExit") in {
            run_estate.EXIT_DOD_FAILED,
            run_estate.EXIT_EMPTY_MODEL,
            run_estate.EXIT_INVALID_PBIR,
            run_estate.EXIT_BLANK_PLACEHOLDER,
            run_estate.EXIT_VALIDATION_UNAVAILABLE,
        }:
            continue
        if row.get("bundleExit", row.get("batchExit")) == run_estate.EXIT_PATH_CEILING and (
            row.get("short") or row.get("problem") != "path"
        ):
            continue
        batch.append(key)
    return batch


def launch(path: Path, plan: dict, request: dict, stream: TextIO) -> None:
    """Acknowledge only after both locks and a durable initial record exist."""
    batch = selection(plan, request)
    if (
        not batch
        or (len(batch) > 1 and not start_migration.valid_workbook_ids(batch))
        or not matches_assessment(request, batch)
    ):
        assess_site.emit(stream, error="scope")
        return
    with assess_site.operation_lock():
        prior = {key: plan["results"].get(key, {}) for key in batch} if request["action"] != "fresh" else {}
        delivery = {key: stage for key, row in prior.items() if (stage := atlas_package.retry_stage(row))}
        builds = [key for key in batch if key not in delivery]
        target = assess_site.preview() if builds else {}
        if builds and (not target.get("revision") or target.get("siteKey") != request["site"]):
            assess_site.emit(stream, error="connection")
            return
        plan.pop("operation", None)
        plan.pop("finishedAt", None)
        plan.update(
            batch=batch,
            buildIds=builds,
            delivery=delivery,
            shared=len(batch) > 1 or not builds,
            running=True,
            stopped=None,
            startedAt=time.time_ns() // 1_000_000,
        )
        retry = atlas_retry.RetryInputs({key: prior[key] for key in builds if key in prior}, request["site"])
        for luid in builds:
            plan["results"][luid] = queued(luid, plan["results"].get(luid, {}))
        store(path, plan)
        assess_site.emit(stream, **plan)
        stream.close()
        prepare(path, plan, dict(request, retry=retry if retry.sources else None), target.get("revision", ""))


def launch_model(path: Path, plan: dict, request: dict, stream: TextIO) -> None:
    """One explicit source action; preserve the workbook batch and its retry history."""
    source = request.get("sourceId")
    if (
        not start_migration.valid_workbook_ids([source])
        or source not in plan.get("sourceIds", [])
        or request.get("sourceIds") != plan["sourceIds"]
        or request.get("ids") != plan["ids"]
        or not matches_assessment(request, [source], models=True)
    ):
        assess_site.emit(stream, error="scope")
        return
    with assess_site.operation_lock():
        target = assess_site.preview()
        if not target.get("revision") or target.get("siteKey") != request["site"]:
            assess_site.emit(stream, error="connection")
            return
        results = plan.setdefault("modelResults", {})
        row = results[source] = queued(source, results.get(source, {}))
        row.update(state="running", phase="preflight")
        plan.update(running=True, modelOperation=source)
        store(path, plan)
        assess_site.emit(stream, **plan)
        stream.close()
        _prepare_model(path, plan, request, target["revision"])


def _prepare_model(path: Path, plan: dict, request: dict, revision: str) -> None:
    row = plan["modelResults"][plan["modelOperation"]]
    scope = ["--datasource-id", row["id"], "--from-assessment", request["run"]]

    def progress(phase: str) -> None:
        row["phase"] = phase
        store(path, plan)

    def observe(event: dict) -> None:
        if event["event"] == "allocated":
            row["run"] = event["run"]
            store(path, plan)
        if event["event"] == "stage" and event["stage"] in {"preflight", "harvest", "bundle"}:
            stage = event["stage"]
            ok = event["state"] == "ok" and event["native_exit_code"] == 0
            row["stages"][stage] = "ok" if ok else "failed"
            if stage == "bundle":
                row["bundleExit"] = event["native_exit_code"]
            if ok:
                if assess_site.preview().get("revision") != revision:
                    raise assess_site.ConnectionChanged
                progress({"preflight": "harvest", "harvest": "bundle", "bundle": "package"}[stage])

    try:
        if row["short"]:
            parent = start_migration.SHORT_RUNS_PARENT
            if not parent.is_absolute() or (parent / "_runs").resolve() != parent / "_runs":
                raise ValueError("Unsafe short runs location")
            scope.extend(["--runs-parent", str(parent)])
        row["code"] = assess_site.front_door(request["session"], revision, scope, observe)
        row["state"] = "failed"
        if row["code"] == 0 and all(row["stages"].get(key) == "ok" for key in ("preflight", "harvest", "bundle")):
            atlas_package.package_model(row, request["site"], progress)
            if row["package"]["state"] == "ready":
                row["state"] = "prepared"
    except assess_site.ConnectionChanged:
        row.update(state="failed", problem="connection")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, SystemExit):
        row.update(state="failed", problem="evidence")
    plan.pop("modelOperation")
    plan["running"] = False
    store(path, plan)


def _emit_plan(stream: TextIO, plan: dict, site: str) -> None:
    """Overlay build evidence for blocked groups on display only, never on retry or handoff."""
    groups: dict[Path, list[str]] = {}
    for key in plan["batch"]:
        row = plan["results"].get(key, {})
        if row.get("state") == "failed" and row.get("batchExit") == run_estate.EXIT_COLLISION and row.get("run"):
            groups.setdefault(Path(row["run"]), []).append(key)
    results = plan["results"].copy()
    for root, ids in groups.items():
        if root.parent not in {assess_site.ROOT / "_runs", start_migration.SHORT_RUNS_PARENT / "_runs"}:
            continue
        try:
            if not root.is_absolute() or not re.fullmatch(r"\d+-[\w-]+", root.name) or root.resolve() != root:
                continue
            generated = atlas_batch.generated_projects(root, ids, site)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
            # No count is better than reporting unavailable evidence as a failed build.
            continue
        for key in ids:
            results[key] = {**results[key], "projectGenerated": key in generated}
    assess_site.emit(stream, **{**plan, "results": results})


def handle(request: dict, stream: TextIO) -> None:
    """The per-plan lock doubles as a liveness signal independent of the assessment lock."""
    path = plan_file(request)
    reading = request["action"] == "read"
    if reading and not path.exists():
        assess_site.emit(stream, **read_plan(path))
        return
    if not assess_site.ignored(path):
        assess_site.emit(stream, error="storage")
        return
    try:
        with assess_site.operation_lock(path.with_suffix(".lock").name):
            plan = read_plan(path)
            if plan["running"]:
                interrupt(plan)
                store(path, plan)
            if reading:
                _emit_plan(stream, plan, request["site"])
            elif plan["revision"] != request["revision"]:
                assess_site.emit(stream, error="stale")
            elif request["action"] == "save":
                plan["ids"] = request["ids"]
                plan["sourceIds"] = request.get("sourceIds", [])
                store(path, plan)
                _emit_plan(stream, plan, request["site"])
            elif request["action"] in {"prepare", "fresh"}:
                uuid.UUID(request["session"])
                launch(path, plan, request, stream)
            elif request["action"] == "model":
                uuid.UUID(request["session"])
                launch_model(path, plan, request, stream)
            else:
                assess_site.emit(stream, error="invalid")
    except BlockingIOError:
        if not stream.closed:
            assess_site.emit(stream, **(read_plan(path) if reading else {"error": "locked"}))


if __name__ == "__main__":
    with os.fdopen(os.dup(1), "w", encoding="ascii") as channel:
        os.dup2(2, 1)
        handle(json.load(sys.stdin.buffer), channel)
