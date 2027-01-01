"""
purpose: Isolate workbook failures in fresh, narrower builds of the same captured batch.
usage:   Called by Atlas after successful collection and a failed batch build.
"""

from collections import Counter
from collections.abc import Callable
import json
import os
from pathlib import Path
import shutil
import sys

import run_estate
import start_migration
import tableau_env
import unit_ids
import work_dirs
from migration_bundle import sha256_file


def _subset(survey: dict, ids: list[str]) -> tuple[dict, set[tuple[str, str]]]:
    """Narrow a validated survey by identity, including the union of required sources."""
    wanted = set(ids)
    books = [item for item in survey["workbooks"] if item["luid"] in wanted]
    if not wanted or Counter(item["luid"] for item in books) != Counter(ids) or len(wanted) != len(ids):
        raise ValueError("Invalid recovery selection")
    providers = {dep["luid"] for book in books for dep in book["published_dependencies"]}
    sources = [item for item in survey["required_datasources"] if item["luid"] in providers]
    keys = {("workbook", key) for key in wanted} | {("datasource", key) for key in providers}
    order = [item for item in survey["fetch_order"] if (item["kind"], item["luid"]) in keys]
    if Counter((item["kind"], item["luid"]) for item in order) != Counter(keys):
        raise ValueError("Missing recovery dependency")
    return {
        **survey,
        "workbooks": books,
        "required_datasources": sources,
        "fetch_order": order,
        "scope": {**survey["scope"], "workbooks": ids, "workbooks_selected": len(ids)},
        "summary": {
            **survey["summary"],
            "workbooks_total": len(ids),
            "required_datasources": len(sources),
            "workbooks_with_published_dependency": sum(bool(item["published_dependencies"]) for item in books),
        },
    }, keys


def _copy_inputs(inputs: run_estate.ScopeInputs, root: Path, keys: set[tuple[str, str]]) -> None:
    rows = []
    for row in inputs.sweep.value:
        if (row["kind"], row["luid"]) not in keys:
            continue
        record = row["engine_input"]
        source = Path(record["path"])
        dest = root / "assets" / source.name
        if source.resolve(strict=True) != source or source.parent != inputs.root or dest.exists():
            raise ValueError("Invalid recovery source")
        with source.open("rb") as original, dest.open("xb") as copy:
            shutil.copyfileobj(original, copy)
        if sha256_file(dest) != record["sha256"]:
            raise ValueError("Recovery source changed")
        rows.append({**row, "file": str(dest), "engine_input": {**record, "path": str(dest)}})
    if Counter((row["kind"], row["luid"]) for row in rows) != Counter(keys):
        raise ValueError("Incomplete recovery inputs")
    (root / "parse-sweep.json").write_text(json.dumps(rows), encoding="utf-8")


def _convert(
    parent: Path, ids: list[str], inputs: run_estate.ScopeInputs, metadata: dict, connection: dict[str, str]
) -> tuple[Path, int | None]:
    survey, keys = _subset(inputs.survey.value, ids)
    label = f"recovery-{len(ids)}"
    manifest = {
        "scope": {**metadata["scope"], "display": label, "selection": {"workbook_ids": ids}},
        "assessment_scope": "catalogue",
        "attribution": metadata["attribution"],
        "recovery": {
            "collection_run": str(parent),
            "survey_sha256": inputs.survey.sha256,
            "parse_sweep_sha256": inputs.sweep.sha256,
        },
    }
    run = work_dirs.allocate_run(label, repo_root=parent.parent.parent, extra_manifest=manifest).root
    survey_path = run / "assessment" / "estate_survey.json"
    survey_path.write_text(json.dumps(survey), encoding="utf-8")
    _copy_inputs(inputs, run, keys)
    bundle = run / "bundle"
    command = [
        sys.executable,
        "-u",
        "-B",
        str(start_migration.REPO_ROOT / "scripts" / "run_estate.py"),
        "--input",
        str(run / "assets"),
        "--output",
        str(bundle),
        "--scope-survey",
        str(survey_path),
        "--tableau-live-lookup",
    ]
    # Native provenance needs the confirmed site, not ambient settings or cwd/.env.
    base = {k: v for k, v in os.environ.items() if k.upper() not in tableau_env.ACCEPTED_ENV_KEYS}
    stage = start_migration._run_child(  # pylint: disable=protected-access
        "bundle",
        5,
        command,
        tableau_env.engine_child_env(connection, base=base),
        bundle / "report.json",
        channel_options={"cwd": str(run / "scratch")},
    )
    return run, stage.code


def split(root: Path, ids: list[str]) -> tuple[list[str], list[str]]:
    """An unfinished write is a split hint, never a verdict. Both sides run independently."""
    index = unit_ids.read_unit_index(root) or []
    missing = [
        item["source"]["luid"]
        for item in index
        if item["source"]["kind"] == "workbook"
        and not (root / "bundle" / "pbip" / item["id"] / f"{item['id']}.pbip").is_file()
    ]
    if 0 < len(missing) < len(ids) and missing[0] in ids:
        return [missing[0]], [key for key in ids if key != missing[0]]
    middle = len(ids) // 2
    return ids[:middle], ids[middle:]


def _collection(parent: Path, ids: list[str]) -> tuple[dict, run_estate.ScopeInputs]:
    metadata = json.loads((parent / "run.json").read_bytes())
    if (
        not work_dirs.check_run_location(metadata, parent).is_intact
        or metadata["scope"]["kind"] != "workbook_batch"
        or metadata["scope"]["selection"] != {"workbook_ids": ids}
        or not start_migration.valid_workbook_ids(ids)
        or len(ids) < 2
    ):
        raise ValueError("Unverified recovery scope")
    if start_migration.harvest.refuse_unignored_output(
        parent.parent / "000-recovery",
        None,
        artifacts=start_migration.FRONT_DOOR_ARTIFACTS,
        hint=start_migration.FRONT_DOOR_HINT,
    ):
        raise ValueError("Unsafe recovery output")
    inputs = run_estate.capture_scope_inputs(parent / "assessment" / "estate_survey.json", parent / "assets")
    inventory = run_estate._scope_inventory(inputs.survey)  # pylint: disable=protected-access
    if (
        inventory["issues"]
        or inventory["counts"]["unresolved_dependencies"]
        or inputs.sweep.issue
        or any(item.issue for item in inputs.engine_inputs)
        or Counter(book["luid"] for book in inputs.survey.value["workbooks"]) != Counter(ids)
    ):
        raise ValueError("Unverified collection evidence")
    start_migration._verify_oracle(parent / "oracle" / "oracle-manifest.json", ids)  # pylint: disable=protected-access
    return metadata, inputs


def _groups(ids: list[str], groups: list[list[str]], survey: dict) -> list[list[str]]:
    """Every retry must narrow the last build, with no duplicate or out-of-scope workbook."""
    retry = [key for group in groups for key in group]
    if (
        not start_migration.valid_workbook_ids(retry)
        or not set(retry) <= set(ids)
        or any(not group or len(group) >= len(ids) for group in groups)
    ):
        raise ValueError("Invalid recovery subset")
    published = {book["luid"] for book in survey["workbooks"] if book["published_dependencies"]}
    pending = []
    for needs_provider in (False, True):
        for group in groups:
            if subset := [key for key in group if (key in published) == needs_provider]:
                pending.append(subset)
    return pending


def isolate(
    parent: Path,
    ids: list[str],
    observe: Callable[[list[str], Path, int | None], list[list[str]]],
    *,
    retry: list[list[str]],
    begin_group: Callable[[int], dict[str, str]],
) -> None:
    """Never repeat the failed scope or mix independent workbooks with published-source checks."""
    metadata, inputs = _collection(parent, ids)
    pending = _groups(ids, retry, inputs.survey.value)
    while pending:
        group = pending.pop(0)
        env = begin_group(len(group))
        scope = metadata["scope"]
        if env["TABLEAU_SERVER_URL"] != scope["server"] or env["TABLEAU_SITE"] != scope["site"]:
            raise ValueError("Recovery target changed")
        root, code = _convert(parent, group, inputs, metadata, env)
        smaller = observe(group, root, code)
        if code == run_estate.EXIT_PROVENANCE_FAILED and pending:
            raise ValueError("Source verification stopped recovery")
        if smaller:
            pending[:0] = _groups(group, smaller, inputs.survey.value)
