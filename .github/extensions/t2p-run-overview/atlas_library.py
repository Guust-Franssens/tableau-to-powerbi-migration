"""
purpose: List local history or read a single private snapshot for the Atlas panel.
usage:   python -B atlas_library.py [--run <absolute run folder>] (no Tableau connection)
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import run_status as status  # noqa: E402  # pylint: disable=wrong-import-position
import work_dirs  # noqa: E402  # pylint: disable=wrong-import-position
from atlas_access import access_snapshot  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_artifacts  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_inventory import inventory_object  # noqa: E402  # pylint: disable=wrong-import-position

# Reuse the status reader's admission rules without changing its single-run CLI.
# pylint: disable=protected-access


def site_identity(server: str, site: str) -> str | None:
    """Use exactly the same origin and site rules for configuration and recorded evidence."""
    return status._site_context({"server": server, "site": site}, "site")["site_key"]


def _asset_pages(path: Path, prefix: str, kind: str) -> dict:
    """Accept only unambiguous pages of the expected asset type from the selected site."""
    raw = path / "assessment" / "raw"
    file = raw / f"{kind}.json"
    if status._dir_state(raw) != "present" or status._entry_state(file) != "regular":
        return {}
    try:
        if file.lstat().st_nlink != 1:
            return {}
        rows = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=inventory_object)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows):
        return {}
    ids = Counter(row["id"] for row in rows)
    urls = Counter(row["webpageUrl"] for row in rows if isinstance(row.get("webpageUrl"), str))
    route = re.compile(re.escape(f"{prefix}{kind}/") + r"[0-9]+")
    return {
        row["id"]: row
        for row in rows
        if ids[row["id"]] == 1
        and isinstance(row.get("webpageUrl"), str)
        and urls[row["webpageUrl"]] == 1
        and route.fullmatch(row["webpageUrl"])
    }


def selected_run(run: str) -> tuple[dict, int]:
    """Keep optional browser links out of history, exports and the run_status CLI contract."""
    snapshot, code = status.build_status(run, workspace=True)
    path = Path(run)
    if snapshot.get("units"):
        try:
            atlas_artifacts.project(path, snapshot)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
            snapshot["artifact_error"] = True
    if snapshot.get("planning"):
        snapshot["planning"]["access"] = access_snapshot(path / "assessment" / "estate.db", snapshot["planning"])
    context = snapshot.get("site_context") or {}
    if path.parent != work_dirs.runs_root(ROOT) or not snapshot.get("planning") or not context.get("site_key"):
        return snapshot, code
    manifest, reason = status._strict_json_file(path / "run.json")
    if reason or not manifest or not work_dirs.check_run_location(manifest, path).is_intact:
        return snapshot, code
    scope = manifest.get("scope")
    if not isinstance(scope, dict) or status._site_context(scope, "site") != context:
        return snapshot, code
    origin = scope["server"].rstrip("/").lower()
    if not origin.startswith("https://"):
        return snapshot, code
    site = scope["site"]
    prefix = f"{origin}/#/" + (f"site/{site}/" if site else "")
    for kind in ("workbooks", "datasources"):
        pages = _asset_pages(path, prefix, kind)
        for asset in snapshot["planning"][kind]:
            row = pages.get(asset["luid"])
            if not row or row.get("name") != asset["name"] or not isinstance(row.get("project"), dict):
                continue
            if asset["project_luid"] and row["project"].get("id") == asset["project_luid"]:
                asset["tableauUrl"] = row["webpageUrl"]
    return snapshot, code


def archive_marker(path: Path) -> Path:
    """Archive outside the run: moving a run breaks absolute paths in its models."""
    return path.parent / f".atlas-archived-{hashlib.sha256(path.name.encode()).hexdigest()}"


def _history_entry(path: Path, manifest: dict, row: dict) -> dict | None:
    info = path.lstat()
    identity = json.dumps([path.name, info.st_dev, info.st_ino, manifest, row], sort_keys=True)
    row["stamp"] = hashlib.sha256(identity.encode()).hexdigest()
    marker = archive_marker(path)
    state = status._entry_state(marker)
    if state != "missing" and (state != "regular" or marker.lstat().st_nlink != 1 or marker.stat().st_size):
        return None
    row["archived"] = state == "regular"
    return row


def entry(path: Path) -> dict | None:
    """Expose only the fields needed for navigation, never an entire manifest or raw logs."""
    manifest, reason = status._strict_json_file(path / "run.json")
    if reason or not manifest or not work_dirs.check_run_location(manifest, path).is_intact:
        return None
    scope = manifest.get("scope")
    if not isinstance(scope, dict) or scope.get("kind") not in (
        "site",
        "project",
        "workbook",
        "workbook_batch",
        "datasource",
    ):
        return None
    context = status._site_context(scope, status._assessment_scope(manifest, scope))
    if not context["site_key"] or context["assessment_scope"] == "unknown":
        return None
    assessment = manifest.get("intent") == "assessment"
    if "intent" in manifest and not assessment:
        return None
    row = {
        "folder": path.name,
        "number": manifest["run"],
        "site": context["site"],
        "key": context["site_key"],
        "origin": scope["server"].rstrip("/").lower(),
        "created": status._timestamp(manifest.get("created"), [], "run.json"),
        "kind": scope["kind"],
        "mode": "assessment" if assessment else "migration",
    }
    if assessment:
        snapshot, code = status.build_status(path, workspace=True)
        planning = snapshot.get("planning")
        if not planning or snapshot.get("site_context") != context or snapshot.get("intent") != "assessment":
            return None
        row.update(
            date=planning["assessed_at"],
            workbooks=len(planning["workbooks"]),
            partial=bool(code or planning["degraded"]),
            established=snapshot["assessment"]["assessment"] == "established",
        )
    return _history_entry(path, manifest, row)


def catalogue() -> dict:
    """Inspect direct run directories only. Do not traverse links, other worktrees or external roots."""
    root = work_dirs.runs_root(ROOT)
    if status._local_path_problem(str(root)) or any(
        status._dir_state(parent) != "present" for parent in reversed(root.parents)
    ):
        return {"error": "unavailable"}
    state = status._dir_state(root)
    if state == "missing":
        return {"entries": [], "skipped": 0}
    if state != "present":
        return {"error": "unavailable"}
    try:
        children = list(root.iterdir())
    except OSError:
        return {"error": "unavailable"}
    entries = []
    skipped = 0
    for path in children:
        if not re.fullmatch(r"[0-9]+(?:-.*)?", path.name):
            continue
        row = None
        if not status._local_path_problem(str(path)) and status._dir_state(path) == "present":
            row = entry(path)
        if row is None:
            skipped += 1
        else:
            entries.append(row)
    return {"entries": entries, "skipped": skipped}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run")
    parser.add_argument("--unit")
    parser.add_argument("--image")
    parser.add_argument("--open-package", action="store_true")
    args = parser.parse_args()
    if args.unit or args.image or args.open_package:
        if not args.run or not args.unit or bool(args.image) == args.open_package:
            sys.exit(2)
        current, _ = status.build_status(args.run, workspace=True)
        try:
            payload = atlas_artifacts.project(Path(args.run), current, target=args.unit, digest=args.image)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
            sys.exit(1)
        if not payload:
            sys.exit(1)
        sys.stdout.buffer.write(payload)
        sys.exit(0)
    result, exit_code = selected_run(args.run) if args.run else (catalogue(), 0)
    print(json.dumps(result, ensure_ascii=True))
    sys.exit(exit_code)
