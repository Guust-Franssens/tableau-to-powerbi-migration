"""
purpose: Attribute a shared preparation's evidence to exact Tableau workbook IDs.
usage:   Imported by atlas_plan.py after a batch front door has returned.
"""

import json
from collections import Counter
from pathlib import Path

import read_handover
import run_estate
import run_status
import unit_ids
from engine_input_staging import bound_model

REVIEWABLE = {
    run_estate.EXIT_OK,
    run_estate.EXIT_DOD_FAILED,
    run_estate.EXIT_INVALID_PBIR,
    run_estate.EXIT_BLANK_PLACEHOLDER,
    run_estate.EXIT_EMPTY_MODEL,
    run_estate.EXIT_VALIDATION_UNAVAILABLE,
}


def _read(path: Path) -> dict:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("Expected batch evidence object")
    return data


def _identities(root: Path, ids: list[str], site: str) -> tuple[dict[str, str], set[str]]:
    snapshot, code = run_status.build_status(root, workspace=True)
    index = unit_ids.read_unit_index(root) or []
    entries = [entry for entry in index if entry["source"]["kind"] == "workbook"]
    if (
        code != 0
        or snapshot["site_context"]["site_key"] != site
        or snapshot["site_context"]["assessment_scope"] != "catalogue"
        or snapshot.get("recorded_failures")
        or snapshot.get("scope_denominator", {}).get("status") != "established"
    ):
        raise ValueError("Batch status not established")
    if Counter(entry["source"]["luid"] for entry in entries) != Counter(ids):
        raise ValueError("Unit index does not match selection")
    units = {entry["source"]["luid"]: entry["id"] for entry in entries}
    books = [unit for unit in snapshot["units"] if unit["kind"] == "workbook"]
    if len(set(units.values())) != len(ids) or Counter(unit["id"] for unit in books) != Counter(units.values()):
        raise ValueError("Ambiguous batch inventory")
    return units, {unit["id"] for unit in books if unit["stage"] == "converted" and unit["handover"] == "present"}


def generated_projects(root: Path, ids: list[str], site: str) -> set[str]:
    """Count retained projects by source ID, without clearing a group-level refusal."""
    units, converted = _identities(root, ids, site)
    generated = set()
    for key, unit in units.items():
        project = root / "bundle" / "pbip" / unit / f"{unit}.pbip"
        if unit in converted and project.resolve() == project and project.is_file():
            generated.add(key)
    return generated


def _reports(bundle: Path, units: dict[str, str]) -> tuple[list, dict]:
    """Use report owners, not array order or workbook display names, to isolate gate failures."""
    report = _read(bundle / "report.json")
    bridge = _read(bundle / "input_manifest.json")["scope_bridge"]
    if bridge["status"] != "established":
        raise ValueError("Missing scope bridge")
    books = report["workbooks"]
    linked = [item for item in bridge["occurrences"] if item["kind"] == "workbook"]
    if Counter(item["luid"] for item in linked) != Counter(units.keys()):
        raise ValueError("Scope mismatch")
    for item in linked:
        match = item["match"]
        if (
            item["status"] != "established"
            or match["report_collection"] != "workbooks"
            or books[match["report_index"]]["name"] != units[item["luid"]]
        ):
            raise ValueError("Report and unit identity disagree")
    checks = report["definition_of_done"]["workbooks"]
    if Counter(book["name"] for book in books) != Counter(units.values()) or Counter(
        check["workbook"] for check in checks
    ) != Counter(units.values()):
        raise ValueError("Incomplete per-workbook report")
    return books, {check["workbook"]: check for check in checks}


def _model_checks(bundle: Path, unit: str, models: list[dict]) -> list[str]:
    """A shared model's owner can differ from the workbook consuming it."""
    model = bound_model(bundle, unit)
    if not model or not model.is_relative_to(bundle):
        return []
    return [item["status"] for item in models if Path(item["model_path"]) == model.relative_to(bundle)]


def _outcomes(bundle: Path, books: list[dict], definitions: dict) -> dict[str, dict]:
    reports = _read(bundle / run_estate.PBIR_VALID_REPORT)["findings"]
    blanks = _read(bundle / run_estate.BLANK_PLACEHOLDER_REPORT)["findings"]
    models = _read(bundle / run_estate.EMPTY_MODEL_REPORT)["models"]
    result = {}
    for book in books:
        unit = book["name"]
        folder = bundle / "pbip" / unit
        outcome = _unit_verdict(
            definitions[unit],
            [v["status"] for v in reports if Path(v["report"]) == folder / f"{unit}.Report"],
            _model_checks(bundle, unit, models),
            any(f["owner"] == unit and f["severity"] == "REFERENCED" for f in blanks),
        )
        evidence = {"unit": unit, "bundleExit": outcome, "projectGenerated": (folder / f"{unit}.pbip").is_file()}
        requests = read_handover.handoff_of(book).get("requests")
        if isinstance(requests, list) and all(isinstance(item, dict) for item in requests):
            evidence["translationRequests"] = len(requests)
        result[unit] = evidence
    return result


def _conflicts(books: list[dict]) -> dict[str, set[str]]:
    collisions = run_estate.find_approval_collisions({"workbooks": books})
    if not collisions:
        raise ValueError("Cannot reproduce the recorded calculation conflict")
    names: dict[str, set[str]] = {book["name"]: set() for book in books}
    for name, claims in collisions.items():
        for claim in claims:
            names[claim["workbook"]].add(name)
    return names


def _disjoint_groups(claims: dict[str, set[str]]) -> list[list[str]]:
    """Keep each disputed name in at most one workbook per fresh build."""
    buckets: list[tuple[list[str], set[str]]] = []
    for key, names in claims.items():
        for group, taken in buckets:
            if taken.isdisjoint(names):
                group.append(key)
                taken.update(names)
                break
        else:
            buckets.append(([key], names.copy()))
    return [group for group, _ in buckets]


def collision_groups(root: Path, ids: list[str], site: str) -> list[list[str]]:
    """Plan fresh builds only. A collision report never authorizes packaging its output."""
    units, converted = _identities(root, ids, site)
    bundle = root / "bundle"
    books, definitions = _reports(bundle, units)
    names = _conflicts(books)
    outcomes = _outcomes(bundle, books, definitions)
    clean, repairs = {}, {}
    for key in ids:
        unit = units[key]
        evidence = outcomes[unit]
        if evidence["bundleExit"] == 0 and evidence["projectGenerated"] and unit in converted:
            clean[key] = names[unit]
        else:
            repairs[key] = names[unit]
    return _disjoint_groups(clean) + _disjoint_groups(repairs)


def _unit_verdict(check: dict, validation: list[str], model: list[str], referenced: bool) -> int | None:
    if check["status"] == "failed":
        return run_estate.EXIT_DOD_FAILED
    if validation == ["invalid"]:
        return run_estate.EXIT_INVALID_PBIR
    if referenced:
        return run_estate.EXIT_BLANK_PLACEHOLDER
    if "EMPTY" in model:
        return run_estate.EXIT_EMPTY_MODEL
    if validation != ["valid"]:
        return run_estate.EXIT_VALIDATION_UNAVAILABLE
    verified = model == ["OK"] and check["status"] in {"pass", "warn"} and check.get("report_bound") is True
    return run_estate.EXIT_OK if verified else None


def review(rows: list[dict], site: str) -> None:
    """A clean sibling of a blocked run is an observation, never an agent handoff."""
    root = Path(rows[0]["run"])
    units, converted = _identities(root, [row["id"] for row in rows], site)
    bundle = root / "bundle"
    outcomes = _outcomes(bundle, *_reports(bundle, units))
    collection = Path(rows[0].get("collectionRun", root))
    oracle = _read(collection / "oracle" / "oracle-manifest.json")
    views = Counter(view["workbook_luid"] for view in oracle["views"])
    coverage = (
        set(units).issubset(views)
        and (collection != root or set(views) == set(units))
        and oracle.get("captured_complete") == oracle.get("view_count") == len(oracle["views"])
    )
    for row in rows:
        key = row["id"]
        row.update(outcomes[units[key]], views=views[key])
        if row["bundleExit"] is None:
            row.update(problem="evidence")
        elif row["bundleExit"] == 0:
            if not coverage or units[key] not in converted or not row["projectGenerated"]:
                row["problem"] = "evidence"
            elif (
                row["code"] == 0
                and row["batchExit"] == 0
                and all(
                    row["stages"].get(stage) == "ok"
                    for stage in ("preflight", "survey", "assessment", "harvest", "reference", "bundle")
                )
            ):
                row["state"] = "prepared"
            elif row["stages"].get("reference") == "ok" and row["batchExit"] != 0:
                row.update(state="observed", problem="batchBlocked")
            else:
                row["problem"] = "evidence"
