"""
purpose: Reuse only verified Atlas downloads and complete, revision-matched Tableau views.
usage:   Imported by atlas_plan for an explicit retry under the checkout lock.
"""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil

import assess_site
import atlas_artifacts
import capture_tableau_oracle as capture
import harvest_estate_assets as harvest
import run_estate
import start_migration
import tableau_oracle_manifest as oracle
import work_dirs
from migration_bundle import sha256_file
from tableau_inventory import inventory_object


def admitted_run(value: str, site: str) -> Path:
    """Never follow a path supplied by the browser or accept a relocated run."""
    root = Path(value)
    if (
        not root.is_absolute()
        or root.parent not in {assess_site.ROOT / "_runs", start_migration.SHORT_RUNS_PARENT / "_runs"}
        or not re.fullmatch(r"\d+-[\w-]+", root.name)
    ):
        raise ValueError("Unknown retry location")
    oracle.check_recovery_path(root)
    manifest = atlas_artifacts._document(root / "run.json")  # pylint: disable=protected-access
    scope = manifest["scope"]
    if (
        not work_dirs.check_run_location(manifest, root).is_intact
        or manifest.get("intent") == "assessment"
        or assess_site.site_identity(scope["server"], scope["site"]) != site
    ):
        raise ValueError("Retry identity changed")
    return root


def _versions(root: Path) -> dict[tuple[str, str], tuple[str, str]]:
    versions = {}
    for kind in ("workbook", "datasource"):
        path = oracle.check_recovery_path(root / "assessment" / "raw" / f"{kind}s.json")
        rows = json.loads(path.read_bytes(), object_pairs_hook=inventory_object)
        for row in rows:
            key = (kind, row["id"])
            if key in versions:
                raise ValueError("Ambiguous catalogue identity")
            if row.get("updatedAt") and row.get("name"):
                versions[key] = (row["name"], row["updatedAt"])
    return versions


def _dependencies(survey: dict) -> dict[str, set[str]]:
    return {
        book["luid"]: {dep["luid"] for dep in book["published_dependencies"]}
        for book in survey["workbooks"]
        if book.get("dependencies_unknown") is False
        and all(dep.get("status") == "resolved" for dep in book["published_dependencies"])
    }


def _seed_asset(root: Path, old: Path, row: dict, name: str) -> bool:
    kind, key = row["kind"], row["luid"]
    record = row.get("engine_input", {})
    if record.get("status") != "established" or row.get("download_error") or row.get("name") != name:
        return False
    source = Path(record["path"])
    target = harvest.asset_path(root / "assets", kind, name, key)
    if (
        source.parent != old / "assets"
        or source.stem != target.stem
        or source.suffix not in harvest.ENGINE_INPUT_SUFFIXES[kind]
    ):
        return False
    oracle.check_recovery_path(source)
    if not source.is_file() or source.stat().st_size != record["size_bytes"]:
        return False
    dest = target.with_suffix(source.suffix)
    with source.open("rb") as reader, dest.open("xb") as writer:
        shutil.copyfileobj(reader, writer)
    if sha256_file(dest) != record["sha256"]:
        raise ValueError("Download changed during retry")
    return True


def _verified_inputs(old: Path, keys: set[str], dependencies: dict[str, set[str]]) -> dict:
    survey = oracle.check_recovery_path(old / "assessment" / "estate_survey.json")
    oracle.check_recovery_path(old / "parse-sweep.json")
    assets = oracle.check_recovery_path(old / "assets")
    inputs = run_estate.capture_scope_inputs(survey, assets)
    if inputs.survey.issue or inputs.sweep.issue or not isinstance(inputs.sweep.value, list):
        return {}
    prior = _dependencies(inputs.survey.value)
    wanted = {("workbook", key) for key in keys if key in dependencies and dependencies[key] == prior.get(key)}
    wanted |= {("datasource", dep) for _, key in wanted for dep in dependencies[key]}
    identities = [(row["kind"], row["luid"]) for row in inputs.sweep.value]
    counts = Counter(identities)
    return {
        key: row
        for key, row, evidence in zip(identities, inputs.sweep.value, inputs.engine_inputs, strict=True)
        if key in wanted and counts[key] == 1 and not evidence.issue
    }


def _copy_view(source: Path, dest: Path, record: dict, renders: set[str], images_only: bool) -> bool:
    if not images_only and oracle.unassessable_reason(record):
        return False
    stem = capture.artifact_stem(record["view_luid"])
    files = {}
    for kind in renders if images_only else {"data", *renders}:
        leg = oracle.KIND_TO_LEG[kind]
        entry = record.get(leg, {})
        relative = f"data/{stem}.csv" if kind == "data" else f"images/{stem}.{kind}"
        if entry.get("status") != "ok" or entry.get("path") != relative:
            return False
        path = oracle.check_recovery_path(source / relative)
        if not path.is_file() or path.stat().st_size != entry.get("bytes"):
            return False
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
            return False
        files[dest / relative] = data
    for path, data in files.items():
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
    return True


class RetryInputs:
    """One attempt. Only the current assessment decides which prior assets may be reused."""

    def __init__(self, prior: dict[str, dict], site: str) -> None:
        self.site = site
        self.sources: dict[str, set[str]] = defaultdict(set)
        self.references: dict[Path, set[str]] = {}
        for key, row in prior.items():
            source = row.get("collectionRun") or row.get("run")
            if source and row.get("stages", {}).get("assessment") == "ok":
                self.sources[source].add(key)

    def seed(self, root: Path, expected: set[tuple[str, str]]) -> int:
        """Seed a new, empty harvest. The native harvester parses again and fetches missing files."""
        self.references.clear()
        current = _versions(root)
        dependencies = _dependencies(atlas_artifacts._document(root / "assessment" / "estate_survey.json"))  # pylint: disable=protected-access
        reused = set()
        for source, keys in self.sources.items():
            old = admitted_run(source, self.site)
            previous = _versions(old)
            copied = set()
            for key, row in _verified_inputs(old, keys, dependencies).items():
                if key not in expected or key not in current or previous.get(key) != current[key]:
                    continue
                if key not in reused and _seed_asset(root, old, row, current[key][0]):
                    reused.add(key)
                    copied.add(key)
            self.references[old] = {
                key
                for kind, key in copied
                if kind == "workbook" and all(("datasource", dep) in copied for dep in dependencies[key])
            }
        return len(reused)

    def views(self, views: list[dict], out: Path, env: dict, *, images_only: bool) -> tuple[list[dict], dict | None]:
        """Join by view, owner and published revision. Never mix render policies."""
        live = {v["id"]: (v["workbook"]["id"], v.get("updatedAt")) for v in views}
        records = []
        report = None
        for old, keys in self.references.items():
            source = old / "oracle"
            path = oracle.check_recovery_path(source / "oracle-manifest.json")
            if not keys or not path.is_file():
                continue
            manifest = atlas_artifacts._document(path)  # pylint: disable=protected-access
            policy = _policy(manifest, env)
            if not policy or (
                report
                and any(
                    policy.get(key) != report.get(key)
                    for key in ("selected_tier", "selected_api_version", "configured_api_version")
                )
            ):
                continue
            for row in _matching_views(manifest, keys, live):
                if _copy_view(source, out, row, set(manifest["requested_renders"]), images_only):
                    if images_only:
                        row.pop("data", None)
                        row["flags"] = [oracle.FLAG_DATA_NOT_REQUESTED]
                    records.append(row)
                    report = {**policy, "probe_performed": False}
        return records, report


def _matching_views(manifest: dict, keys: set[str], live: dict) -> list[dict]:
    counts = Counter(row["view_luid"] for row in manifest["views"])
    return [
        row
        for row in manifest["views"]
        if row["workbook_luid"] in keys
        and counts[row["view_luid"]] == 1
        and row.get("updated_at")
        and live.get(row["view_luid"]) == (row["workbook_luid"], row["updated_at"])
    ]


def _policy(manifest: dict, env: dict) -> dict | None:
    if (
        manifest.get("schema") != "tableau-oracle/1"
        or manifest.get("server") != env["TABLEAU_SERVER_URL"]
        or manifest.get("site") != env["TABLEAU_SITE"]
        or manifest.get("rest_api_version") != env.get("TABLEAU_REST_API_VERSION", oracle.DEFAULT_REST_API_VERSION)
        or manifest.get("max_age_minutes") != capture.DEFAULT_MAX_AGE_MINUTES
    ):
        return None
    report = oracle.validated_render_capability(manifest.get("render_capability"))
    if manifest.get("reference_required") is not True or not report or not report.get("selected_tier"):
        return None
    wants = {"png"}
    capture.capability.apply_selected_tier(report, wants, {}, env)
    return report if wants == set(manifest["requested_renders"]) else None
