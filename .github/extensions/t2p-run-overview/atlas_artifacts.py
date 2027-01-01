"""
purpose: Resolve Tableau PNGs and package folders for a specific admitted Atlas workbook.
usage:   Imported by atlas_library.py. No user-supplied relative paths or shell commands.
"""

import hashlib
import os
import re
from collections import Counter
from pathlib import Path

import package_filesystem as pfs
import reference_evidence
import run_status as status
import unit_ids
import work_dirs

# Reuse the inventory reader's local path and reparse checks, including for recovery runs.
# pylint: disable=protected-access
PNG_LIMIT = 16 * 1024 * 1024


def _document(file: Path) -> dict:
    data, reason = status._strict_json_file(file)
    if reason or data is None or file.lstat().st_nlink != 1:
        raise ValueError("Unavailable artifact manifest")
    return data


def _collection(root: Path, site: str) -> Path:
    manifest = _document(root / "run.json")
    recovery = manifest.get("recovery")
    if recovery is None:
        return root
    parent = Path(recovery["collection_run"])
    if (
        parent.parent != root.parent
        or not re.fullmatch(r"\d+-[\w-]+", parent.name)
        or status._dir_state(parent) != "present"
    ):
        raise ValueError("Missing collection")
    original = _document(parent / "run.json")
    if (
        not work_dirs.check_run_location(original, parent).is_intact
        or status._site_context(original["scope"], "catalogue")["site_key"] != site
        or status._dir_state(parent / "assessment") != "present"
    ):
        raise ValueError("Different collection")
    for file, field in (
        (parent / "assessment" / "estate_survey.json", "survey_sha256"),
        (parent / "parse-sweep.json", "parse_sweep_sha256"),
    ):
        if status._entry_state(file) != "regular" or hashlib.sha256(file.read_bytes()).hexdigest() != recovery[field]:
            raise ValueError("Collection changed")
    return parent


def _views(oracle: Path, site: str) -> list[dict]:
    if status._dir_state(oracle) != "present":
        return []
    manifest = _document(oracle / "oracle-manifest.json")
    if manifest.get("schema") != "tableau-oracle/1" or status._site_context(manifest, "site")["site_key"] != site:
        return []
    return manifest["views"]


def _package_root(root: Path, unit: dict) -> Path | None:
    package = unit.get("package") or {}
    if (
        package.get("scope") != "associated"
        or package.get("kind") != "workbook"
        or package.get("unit") != unit["id"]
        or package.get("integrity_status") != "clean"
        or package.get("has_engine_working_copy") is not True
    ):
        return None
    expected = root / "packages" / unit["id"]
    if (
        package["relative_path"] != f"packages/{unit['id']}"
        or status._dir_state(root / "packages") != "present"
        or status._dir_state(expected) != "present"
        or expected.resolve() != expected
    ):
        return None
    return expected


def _captures(views: list[dict], luid: str, packaged: bool) -> list[tuple[dict, str]]:
    counts = Counter(view.get("view_luid") for view in views)
    result = []
    for view in views:
        image = view.get("image") or {}
        key = view.get("view_luid")
        if view.get("workbook_luid") != luid or not key or counts[key] != 1:
            continue
        if (
            image.get("status") != "ok"
            or image.get("format") != "png"
            or not re.fullmatch("[a-f0-9]{64}", image.get("sha256", ""))
        ):
            continue
        relative = image["path"]
        if not pfs.is_canonical_key(relative) or not relative.endswith(".png"):
            continue
        if packaged:
            if not re.fullmatch(r"(dashboard|worksheet|story|unknown)/images/[^/]+\.png", relative):
                continue
        elif not re.fullmatch(r"images/[a-fA-F0-9-]{36}\.png", relative) or relative != f"images/{key}.png":
            continue
        kind = view.get("view_type")
        label = view.get("view_name")
        result.append(
            (
                {
                    "name": label if isinstance(label, str) and label else "Captured view",
                    "kind": kind if kind in ("dashboard", "worksheet", "story") else "view",
                    "digest": image["sha256"],
                },
                relative,
            )
        )
    return sorted(result, key=lambda item: item[0]["kind"] != "dashboard")


def _for_unit(root: Path, unit: dict, luid: str, originals: list[dict]) -> tuple[list, Path | None]:
    package = _package_root(root, unit)
    unit["canOpenPackage"] = bool(os.name == "nt" and package)
    if package and status._dir_state(package / "oracle") == "present":
        manifest = _document(package / "oracle" / "oracle-manifest.json")
        matches = _captures(manifest["views"], luid, True)
        if matches:
            return matches, package
    return _captures(originals, luid, False), None


def _image(folder: Path, relative: str, digest: str, packaged: bool) -> bytes:
    path = folder / relative
    if any(status._dir_state(parent) != "present" for parent in reversed(path.parents)):
        raise ValueError("Unavailable image directory")
    if status._entry_state(path) != "regular" or path.lstat().st_nlink != 1 or path.stat().st_size > PNG_LIMIT:
        raise ValueError("Unavailable image")
    if packaged:
        files = _document(folder.parent / "package-manifest.json")["contents"]["files"]
        if files.get(f"oracle/{relative}") != digest:
            raise ValueError("Image does not match package")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest or not reference_evidence._png_size(raw):
        raise ValueError("Invalid captured PNG")
    return raw


def _open_package(root: Path, unit: dict) -> bytes:
    package = _package_root(root, unit)
    if os.name != "nt" or not package:
        raise ValueError("No verified package")
    os.startfile(str(package), "explore")  # pylint: disable=no-member
    return b"opened"


def _originals(root: Path, site: str) -> tuple[Path | None, list[dict]]:
    try:
        oracle = _collection(root, site) / "oracle"
        return oracle, _views(oracle, site)
    except (OSError, ValueError, TypeError, KeyError):
        return None, []


def project(root: Path, snapshot: dict, *, target: str | None = None, digest: str | None = None) -> bytes | None:
    """Project labels at inventory time; re-resolve every image or folder request from scratch."""
    site = (snapshot.get("site_context") or {}).get("site_key")
    if (
        not site
        or not snapshot.get("units")
        or snapshot.get("run_location", {}).get("state") != work_dirs.RUN_LOCATION_INTACT
    ):
        return None
    units = [u for u in snapshot["units"] if u["kind"] == "workbook" and u.get("id") and u.get("scope") == "scoped"]
    if target:
        (unit,) = [u for u in units if u["id"] == target]
        if not digest:
            return _open_package(root, unit)
        units = [unit]
    workbooks = {
        entry["id"]: entry["source"]["luid"]
        for entry in unit_ids.read_unit_index(root) or []
        if entry["source"]["kind"] == "workbook"
    }
    unique = {key for key, count in Counter(workbooks.values()).items() if count == 1 and key}
    oracle, originals = _originals(root, site)
    for unit in units:
        if workbooks.get(unit["id"]) not in unique:
            continue
        captures, package = _for_unit(root, unit, workbooks[unit["id"]], originals)
        unit["tableauViews"] = [item for item, _ in captures]
        for item, relative in captures:
            if digest and item["digest"] == digest and (package or oracle):
                return _image(package / "oracle" if package else oracle, relative, digest, bool(package))
    return None
