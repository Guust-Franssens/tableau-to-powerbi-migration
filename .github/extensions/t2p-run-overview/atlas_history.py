"""
purpose: Archive, restore or remove one confirmed checkout-local Atlas history entry.
usage:   python -B atlas_history.py (panel-owned JSON on stdin; never accepts an external run)
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import BinaryIO

import assess_site
import atlas_library
import atlas_plan
import build_migration_feedback as handles
import package_filesystem as pfs
import run_status
import work_dirs

# Reuse the toolkit's no-follow directory handles and strict inventory readers.
# pylint: disable=protected-access


class Refused(Exception):
    """Only fixed, public-safe reason codes cross the panel boundary."""


def _document(path: Path) -> dict:
    doc, reason = run_status._strict_json_file(path)
    if reason or not doc or path.lstat().st_nlink != 1:
        raise Refused("unverified")
    return doc


def _references(value: object, target: Path) -> bool:
    if isinstance(value, dict):
        return any(_references(item, target) for item in value.values())
    if isinstance(value, list):
        return any(_references(item, target) for item in value)
    return isinstance(value, str) and Path(os.path.normpath(value)).is_relative_to(target)


def _dependencies(target: Path) -> None:
    # Include archived and incomplete runs. A hidden parent can still supply original captures.
    for other in target.parent.iterdir():
        if other == target:
            continue
        if other.name.startswith(".atlas-plan-") and other.suffix == ".json":
            plan = _document(other)
            if plan.get("running") is not False:
                raise Refused("locked")
            if not isinstance(plan.get("results"), dict):
                raise Refused("unverified")
            if _references(plan, target):
                raise Refused("plan")
        elif re.fullmatch(r"[0-9]+(?:-.*)?", other.name):
            if run_status._dir_state(other) != "present":
                raise Refused("unverified")
            manifest = _document(other / "run.json")
            if not work_dirs.check_run_location(manifest, other).is_intact:
                raise Refused("unverified")
            if _references(manifest, target):
                raise Refused("dependency")
            if "recovery" in manifest:
                recovery = manifest["recovery"]
                if not isinstance(recovery, dict) or not Path(recovery.get("collection_run", "")).is_absolute():
                    raise Refused("unverified")


def _digest(path: Path, stream: BinaryIO) -> str:
    if path.name.casefold() != "package-manifest.json":
        return hashlib.file_digest(stream, "sha256").hexdigest()
    # Parse exactly the bytes being approved, with a bounded exception for package metadata.
    limit = 16 * 1024 * 1024
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise Refused("unverified")
    try:
        manifest = pfs.parse_manifest_text(raw.decode("utf-8"))
    except (UnicodeError, pfs._ManifestError) as exc:
        raise Refused("unverified") from exc
    if manifest.get("kind") != "workbook":
        raise Refused("provider")
    return hashlib.sha256(raw).hexdigest()


def _snapshot(fs: handles._Filesystem, path: Path, info: os.stat_result) -> tuple:
    """Stream one regular file through its verified, no-follow handle."""
    parent = fs.directory(path.parent)
    state = handles._file_state(info)
    if os.name == "nt":
        descriptor = handles._windows_open(path, directory=False, create=False, movable=False)
    else:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK  # pylint: disable=no-member
        descriptor = os.open(path.name, flags, dir_fd=parent)
    with os.fdopen(descriptor, "rb") as stream:
        if handles._file_state(os.fstat(descriptor)) != state:
            raise Refused("changed")
        digest = _digest(path, stream)
        fs.verify_directory(path.parent)
        if not handles._file_state(os.fstat(descriptor)) == state == handles._file_state(path.lstat()):
            raise Refused("changed")
    return (*state, digest)


def _inventory(fs: handles._Filesystem, run: Path) -> dict[Path, tuple]:
    """Pin every directory and enumerate exact leaves. Never follow a link or recurse during deletion."""
    entries = {}
    pending = [run]
    while pending:
        folder = pending.pop()
        fs.directory(folder, movable=True)
        entries[folder] = handles._identity(folder.lstat())
        for child in sorted(folder.iterdir()):
            info = child.lstat()
            if child.name.casefold() == ".git" or info.st_dev != entries[run][0] or run_status.is_reparse_entry(info):
                raise Refused("unsafe")
            if os.name == "nt" and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
                raise Refused("unsafe")
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
            else:
                if folder != run and child.name.casefold() == "run.json":
                    raise Refused("dependency")
                entries[child] = _snapshot(fs, child, info)
        if folder.parent == run / "packages" and folder / "package-manifest.json" not in entries:
            raise Refused("unverified")
    return entries


def _remove(fs: handles._Filesystem, entries: dict[Path, tuple]) -> None:
    """Use only the pinned parents and the exact file list rechecked after confirmation."""
    for path, identity in reversed(entries.items()):
        parent = fs.directory(path.parent)
        if path in fs.directories:
            descriptor = fs.directory(path)
            if os.name == "nt":
                handles._windows_move(descriptor, None)  # delete the held, now empty directory on close
            else:
                os.rmdir(path.name, dir_fd=parent)
            fs._close(descriptor)
            del fs.directories[path]
        else:
            if _snapshot(fs, path, path.lstat()) != identity:
                raise Refused("partial")
            if os.name == "nt":
                path.unlink()
            else:
                os.unlink(path.name, dir_fd=parent)


def _preview(run: Path, entries: dict, extras: dict, plan: Path | None) -> dict:
    fingerprint = hashlib.sha256()
    areas = set()
    count = size = 0
    for path, info in {**entries, **extras}.items():
        fingerprint.update(json.dumps([str(path), info]).encode())
        if len(info) > 2:
            count += 1
            size += info[3]
            if path not in extras:
                areas.add(path.relative_to(run).parts[0])
    return {
        "fingerprint": fingerprint.hexdigest(),
        "folder": run.name,
        "files": count,
        "bytes": size,
        "areas": sorted(areas),
        "plan": plan in extras,
    }


def _deletion(run: Path, marker: Path, plan: Path | None, expected: str | None) -> dict:
    _dependencies(run)
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", str(run)],
        cwd=assess_site.ROOT,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if tracked.returncode or tracked.stdout:
        raise Refused("unsafe")
    with handles._Filesystem() as fs:
        entries = _inventory(fs, run)
        extras = {}
        for file in (marker, plan):
            if file is not None and os.path.lexists(file):
                if not assess_site.ignored(file):
                    raise Refused("unsafe")
                extras[file] = _snapshot(fs, file, file.lstat())
        preview = _preview(run, entries, extras, plan)
        if expected is None:
            return preview
        if expected != preview["fingerprint"]:
            raise Refused("changed")
        fs.verify()
        # Remove the manifest last among run files. If the OS refuses a deletion, report it.
        ordered = {run: entries.pop(run), run / "run.json": entries.pop(run / "run.json")}
        try:
            _remove(fs, {**extras, **ordered, **entries})
        except (handles.FeedbackError, OSError, Refused) as exc:
            raise Refused("partial") from exc
        return {"done": True}


def _apply(request: dict, run: Path) -> dict:
    row = atlas_library.entry(run)
    if not row or row["stamp"] != request["stamp"] or row["archived"] != request["archived"]:
        raise Refused("changed")
    marker = atlas_library.archive_marker(run)
    action = request["action"]
    if action in ("archive", "restore"):
        if row["archived"] != (action == "restore") or not assess_site.ignored(marker):
            raise Refused("changed")
        if action == "archive":
            marker.touch(exist_ok=False)
        else:
            marker.unlink()
        return {"done": True}
    if action not in ("preview", "delete"):
        raise Refused("invalid")
    expected = request.get("fingerprint") if action == "delete" else None
    if action == "delete" and not re.fullmatch("[0-9a-f]{64}", expected or ""):
        raise Refused("invalid")
    reservation = run.parent / ".run-number-reservations" / f"{row['number']:03d}"
    if any(run_status._dir_state(p) != "present" for p in (reservation.parent, reservation)):
        raise Refused("unverified")
    plan = None
    if row["mode"] == "assessment":
        plan = atlas_plan.plan_file({"run": str(run), "site": row["key"], "date": row["date"]})
    with assess_site.operation_lock(plan.with_suffix(".lock").name) if plan else nullcontext():
        return _deletion(run, marker, plan, expected)


def manage(request: dict) -> dict:
    """Only the panel can resolve a history index to a run. Re-admit under the worker lock."""
    try:
        run = Path(request["run"])
        if (
            run.parent != work_dirs.runs_root(assess_site.ROOT)
            or not re.fullmatch(r"[0-9]+(?:-.*)?", run.name)
            or run_status._local_path_problem(request["run"])
            or any(run_status._dir_state(p) != "present" for p in reversed((run, *run.parents)))
            or not assess_site.ignored(run)
        ):
            raise Refused("unsafe")
        with assess_site.operation_lock():
            return _apply(request, run)
    except BlockingIOError:
        return {"error": "locked"}
    except Refused as exc:
        return {"error": str(exc)}
    except (OSError, ValueError, TypeError, KeyError, RecursionError, handles.FeedbackError):
        return {"error": "unsafe"}


if __name__ == "__main__":
    print(json.dumps(manage(json.load(sys.stdin.buffer))))
