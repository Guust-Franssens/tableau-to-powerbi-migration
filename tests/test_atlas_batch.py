"""Exact workbook batch controls: no Tableau connection, engine or real runs."""

from collections.abc import Callable
import hashlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from test_harvest_download_watchdog import estate_with_a_binding
import test_start_migration as fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "extensions" / "t2p-run-overview"))
import atlas_plan  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_batch  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_package  # noqa: E402  # pylint: disable=wrong-import-position
import batch_recovery  # noqa: E402  # pylint: disable=wrong-import-position
import start_migration as front  # noqa: E402  # pylint: disable=wrong-import-position

IDS = [fixtures.WORKBOOK, fixtures.EXTRA_WORKBOOK]
ARGS = [part for key in IDS for part in ("--workbook-id", key)]


def test_failed_capture_survives_build_and_reopen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later build is not a recovery of missing references or clearance for packaging."""
    path = tmp_path / "plan.json"
    plan = {"batch": IDS, "shared": True, "running": True, "results": {key: atlas_plan.queued(key, {}) for key in IDS}}

    def collect(_session: str, _revision: str, _scope: list[str], observe: Callable) -> int:
        observe({"event": "allocated", "run": str(tmp_path)})
        observe({"event": "progress", "stage": "reference", "current": 15, "total": 68})
        observe({"event": "stage", "stage": "reference", "state": "failed", "native_exit_code": 3})
        during = atlas_plan.read_plan(path)
        assert during["running"] and during["operation"]["stages"]["reference"] == "failed"
        observe({"event": "stage", "stage": "bundle", "state": "failed", "native_exit_code": 1})
        return 1

    monkeypatch.setattr(atlas_plan.assess_site, "front_door", collect)
    atlas_plan.prepare(path, plan, {"session": fixtures.SESSION, "site": "demo"}, "fixture")
    saved = atlas_plan.read_plan(path)
    assert not saved["running"] and saved["finishedAt"] > 0
    assert saved["operation"]["stages"] == {"reference": "failed", "bundle": "failed"}
    assert saved["operation"]["referenceExit"] == 3 and saved["operation"]["bundleExit"] == 1
    assert saved["operation"]["progress"]["reference"] == {"current": 15, "total": 68}
    assert all("package" not in row for row in saved["results"].values())


def test_batch_progress_counts_each_download_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed file still advances progress, but never changes the native partial exit."""
    db = estate_with_a_binding(tmp_path / "estate.db")
    out = tmp_path / "_sweep"
    monkeypatch.setattr(front.harvest, "engine_scripts_dir", lambda: tmp_path / "engine")
    monkeypatch.setattr(front.harvest, "resolve_env", lambda _: {"TABLEAU_SERVER_URL": "https://example.invalid"})
    monkeypatch.setattr(front.harvest, "require", lambda _: None)
    monkeypatch.setattr(front.harvest, "download", lambda *args, **kwargs: (False, "failed"))
    monkeypatch.setattr(front.harvest, "parse_asset", lambda *_: ({"ok": True}, {"ok": True}))
    monkeypatch.setattr(sys, "argv", ["harvest", "--out", str(out), "--db", str(db), "--allow-unignored-out"])
    assets = out / "assets"
    assets.mkdir(parents=True)
    (assets / "wb-solo_Standalone.twb").write_text("<workbook/>", encoding="utf-8")
    counts = []
    code = front.harvest.main(on_progress=lambda current, total: counts.append((current, total)))
    assert counts == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert code == front.harvest.EXIT_PARTIAL


def _stage_script(tmp_path: Path, script: str, body: str) -> Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for file in (front.REPO_ROOT / "scripts").glob("*.py"):
        shutil.copyfile(file, scripts / file.name)
    (scripts / script).write_text(body, encoding="utf-8")
    return scripts / script


@pytest.mark.parametrize(
    ("stage", "script"), [("harvest", "harvest_estate_assets.py"), ("reference", "capture_tableau_oracle.py")]
)
def test_item_progress_over_private_pipe(
    tmp_path: Path, stage: str, script: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real child to plan: progress survives a failed stage and never grants a success verdict."""
    child = _stage_script(
        tmp_path,
        script,
        "def main(*, on_progress):\n"
        "    print('PRIVATE WORKBOOK')\n"
        "    on_progress(0, 4)\n"
        "    on_progress(1, 4)\n"
        "    on_progress(4, 4)\n"
        "    return 3\n",
    )
    operation = {"stages": {}}
    plan = {"shared": True, "operation": operation, "batch": IDS}
    path = tmp_path / "plan.json"
    observe = atlas_plan.stage_observer(path, plan, operation)
    events = []
    replace = os.replace
    blocked = []

    def replace_during_read(source: str, dest: Path) -> None:
        if dest == path and path.exists() and not blocked:
            with path.open("rb") as reader:
                blocked.append(json.load(reader))
                if os.name == "nt":
                    replace(source, dest)
                    pytest.fail("Expected the open Windows reader to prevent replacement")
                error = PermissionError("simulated Windows reader")
                error.winerror = 5
                raise error
        replace(source, dest)

    monkeypatch.setattr(os, "replace", replace_during_read)

    def record(event: dict) -> None:
        events.append(event)
        observe(event)

    result = front._run_child(  # pylint: disable=protected-access
        stage, 3, [sys.executable, "-B", str(child)], dict(os.environ), tmp_path / "out", observer=record
    )
    assert result.code == 3
    assert blocked[0]["operation"]["progress"][stage]["current"] == 0
    assert events == [{"event": "progress", "stage": stage, "current": n, "total": 4} for n in (0, 1, 4)]
    assert json.loads(path.read_bytes())["operation"] == {"stages": {}, "progress": {stage: {"current": 4, "total": 4}}}


def test_progress_storage_failure_drains_pipe_and_surfaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A persistent refusal must not kill capture, silently pass or destroy the prior revision."""
    path = tmp_path / "plan.json"
    path.write_bytes(b"original")
    attempts = []

    def refuse(_source: str, _dest: Path) -> None:
        attempts.append(1)
        error = PermissionError("locked")
        error.winerror = 5
        raise error

    script = _stage_script(
        tmp_path,
        "capture_tableau_oracle.py",
        "from pathlib import Path\n"
        "def main(*, on_progress):\n"
        "    for i in range(4097): on_progress(i, 4096)\n"
        "    Path(__file__).with_suffix('.finished').touch()\n"
        "    return 0\n",
    )
    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(PermissionError, match="locked"):
        front._run_child(  # pylint: disable=protected-access
            "reference",
            4,
            [sys.executable, "-B", str(script)],
            dict(os.environ),
            tmp_path / "out",
            observer=lambda _: atlas_plan.store(path, {}),
        )
    assert script.with_suffix(".finished").exists()
    assert 1 < len(attempts) < 10 and path.read_bytes() == b"original"
    assert set(tmp_path.iterdir()) == {path, script.parent}


@pytest.mark.parametrize(
    "extra",
    [
        ["--project", "More"],
        ["--workbook", "More"],
        ["--assess-only"],
        ["--file", "one.twb"],
        ["--workbook-id", IDS[0].upper()],
        ["--workbook-id", "Sales"],
    ],
)
def test_invalid_batch_never_allocates(extra: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse duplicate IDs, names and competing scopes before setup."""
    monkeypatch.setattr(
        front.harvest, "refuse_unignored_output", lambda *_a, **_kw: pytest.fail("output guard reached")
    )
    with pytest.raises(SystemExit) as exc:
        front.main(ARGS + extra)
    assert exc.value.code == 2


def test_batch_stages_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    """Two namesakes in different projects, shared source, reversed survey, one invocation per stage."""
    survey = fixtures._survey(workbook=True)  # pylint: disable=protected-access
    survey["workbooks"].insert(0, dict(survey["workbooks"][0], luid=IDS[1]))
    survey["scope"].update(workbooks=IDS, workbooks_selected=2, workbooks_on_site=2)
    survey["summary"]["workbooks_total"] = 2
    pipeline = fixtures._Pipeline(  # pylint: disable=protected-access
        monkeypatch, tmp_path, capsys, survey=survey, extra_workbook_project=fixtures.OTHER_PROJECT
    )

    def harvest(folder: Path, **_kwargs: str) -> None:
        assets = [{"kind": "workbook", "luid": key} for key in IDS] + [
            {"kind": "datasource", "luid": fixtures.DATASOURCE}
        ]
        (folder / "parse-sweep.json").write_text(json.dumps(assets), encoding="utf-8")
        totals = {
            "total": 3,
            "both_ok": 3,
            "ours_only": 0,
            "theirs_only": 0,
            "both_fail": 0,
            "invalid": 0,
            "never_downloaded": 0,
        }
        (folder / "parse-sweep-totals.json").write_text(json.dumps(totals), encoding="utf-8")

    def oracle(folder: Path) -> None:
        data = {
            "schema": "tableau-oracle/1",
            "view_count": 2,
            "captured_complete": 2,
            "views": [{"workbook_luid": key} for key in IDS],
        }
        (folder / "oracle-manifest.json").write_text(json.dumps(data), encoding="utf-8")

    monkeypatch.setattr(fixtures, "_write_harvest", harvest)
    monkeypatch.setattr(fixtures, "_write_oracle", oracle)
    assert front.main(ARGS) == 0
    assert len(pipeline.preflight) == 1 and len(pipeline.commands) == 5
    for i, flag in [(0, "--workbook"), (2, "--workbook-id"), (3, "--workbook-id")]:
        command = pipeline.commands[i]
        assert [command[j + 1] for j, arg in enumerate(command) if arg == flag] == IDS
    assert "--catalogue-only" in pipeline.commands[1]
    oracle_args = pipeline.commands[3]
    assert oracle_args[oracle_args.index("--workers") + 1] == "4"
    manifest = json.loads(next((pipeline.root / "_runs").glob("*/run.json")).read_bytes())
    assert manifest["scope"]["selection"] == {"workbook_ids": IDS}
    root = next((pipeline.root / "_runs").glob("*/run.json")).parent
    rerun = atlas_plan.run_status._rerun(root, manifest)  # pylint: disable=protected-access
    assert rerun["command"].count("--workbook-id") == 2 and all(key in rerun["command"] for key in IDS)
    assert "--images-only" in oracle_args and "--images" not in oracle_args
    manifest["front_door"]["require_numeric_comparison"] = True
    command = atlas_plan.run_status._rerun(root, manifest)["command"]  # pylint: disable=protected-access
    assert "--require-numeric-comparison" in command and all(key in command for key in IDS)


def test_batch_wrong_survey_stops_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """An incomplete survey must never become a singleton download."""
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys)  # pylint: disable=protected-access
    assert front.main(ARGS) == 3
    assert len(pipeline.commands) == 1


def _captured_batch(tmp_path: Path, keys: list[str] | None = None) -> Path:
    keys = IDS if keys is None else keys
    parent = front.work_dirs.allocate_run(
        "original",
        repo_root=tmp_path,
        extra_manifest={
            "scope": {
                "kind": "workbook_batch",
                "selection": {"workbook_ids": keys},
                "server": "https://example.invalid",
                "site": "demo",
            },
            "attribution": {"driver": "operator"},
        },
    ).root
    survey = fixtures._survey(workbook=True)  # pylint: disable=protected-access
    survey["scope"].update(
        workbooks=keys, workbooks_selected=len(keys), workbooks_on_site=len(keys), datasource_index="site-wide"
    )
    survey.update(
        schema_version="1.0",
        degraded=False,
        listing_errors=[],
        connection_read_errors=[],
        required_datasources=[],
        unresolved_dependencies=[],
        fetch_order=[{"kind": "workbook", "luid": key} for key in keys],
        workbooks=[
            {
                "luid": key,
                "name": "Same",
                "published_dependencies": [],
                "dependencies_unknown": False,
                "complexity_understated": False,
            }
            for key in keys
        ],
    )
    survey["summary"].update(
        workbooks_total=len(keys),
        required_datasources=0,
        unresolved_dependencies=0,
        workbooks_with_published_dependency=0,
        dependencies_unknown=0,
        listing_errors=0,
        connection_read_errors=0,
    )
    (parent / "assessment" / "estate_survey.json").write_text(json.dumps(survey), encoding="utf-8")
    sweep = []
    for key in keys:
        asset = parent / "assets" / f"{key}.twb"
        asset.write_bytes(key.encode())
        sweep.append(
            {
                "kind": "workbook",
                "luid": key,
                "engine_input": {
                    "version": 1,
                    "path": str(asset),
                    "status": "established",
                    "size_bytes": len(key),
                    "sha256": hashlib.sha256(key.encode()).hexdigest(),
                },
            }
        )
    (parent / "parse-sweep.json").write_text(json.dumps(sweep), encoding="utf-8")
    manifest = {
        "schema": "tableau-oracle/1",
        "views": [{"workbook_luid": key} for key in keys],
        "view_count": len(keys),
        "captured_complete": len(keys),
    }
    (parent / "oracle" / "oracle-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return parent


def _confirmed_site(monkeypatch: pytest.MonkeyPatch) -> dict:
    fields = {"server": "https://example.invalid", "site": "demo", "tokenName": "name", "secret": "confirmed-only"}
    monkeypatch.setattr(atlas_plan.assess_site.atlas_vault, "load", lambda: fields)
    monkeypatch.setenv("TABLEAU_SERVER_URL", "https://other.invalid")
    monkeypatch.setenv("TABLEAU_PAT_VALUE", "fixture")
    monkeypatch.setenv("TABLEAU_DBX_TOKEN", "unrelated")
    return atlas_plan.assess_site.preview()


def test_recovery_rejects_rotated_or_different_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not change Tableau connections between the initial run and a subgroup."""
    target = _confirmed_site(monkeypatch)
    with pytest.raises(atlas_plan.assess_site.ConnectionChanged):
        atlas_plan.assess_site.recovery_connection(target["revision"], "other")
    with pytest.raises(atlas_plan.assess_site.ConnectionChanged):
        atlas_plan.assess_site.recovery_connection("obsolete", target["siteKey"])


def _verified_group(command: list[str], env: dict, output: Path, cwd: str, parent: Path) -> list[str]:
    assert "--tableau-live-lookup" in command
    root = output.parent.parent
    assert env["TABLEAU_SERVER_URL"] == "https://example.invalid" and env["TABLEAU_SITE"] == "demo"
    assert env["TABLEAU_PAT_VALUE"] == env["TABLEAU_PAT_SECRET"] == "confirmed-only"
    assert "TABLEAU_DBX_TOKEN" not in env and "confirmed-only" not in str(command)
    assert Path(cwd) == root / "scratch"
    source = Path(command[command.index("--input") + 1])
    assert root != parent and source == root / "assets"
    selected = json.loads((root / "run.json").read_bytes())["scope"]["selection"]["workbook_ids"]
    assert len(selected) == 1 and [file.read_text() for file in source.iterdir()] == selected
    return selected


@pytest.mark.parametrize("failure", [1, 3])
def test_shared_worker_isolates_failure_and_preserves_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: int
) -> None:
    """Only a separate passing build can package the unaffected sibling."""
    parent = _captured_batch(tmp_path)
    target = _confirmed_site(monkeypatch)
    monkeypatch.setattr(front.harvest, "refuse_unignored_output", lambda *_a, **_kw: False)
    monkeypatch.setattr(front, "SHORT_RUNS_PARENT", tmp_path)
    sentinel = parent / "bundle" / "retained"
    sentinel.write_bytes(b"original")
    calls = []

    def collect(_session: str, _revision: str, scope: list[str], observe: Callable) -> int:
        calls.append(scope)
        observe({"event": "allocated", "run": str(parent)})
        for stage in atlas_plan.STAGES:
            failed = stage == "bundle"
            observe(
                {
                    "event": "stage",
                    "stage": stage,
                    "state": "failed" if failed else "ok",
                    "native_exit_code": failure if failed else 0,
                }
            )
        return 1

    def convert(
        name: str, index: int, command: list[str], env: dict, output: Path, **options: dict
    ) -> front.StageResult:
        assert (name, index) == ("bundle", 5)
        selected = _verified_group(command, env, output, options["channel_options"]["cwd"], parent)
        calls.append(selected)
        return front.StageResult(name, int(selected == IDS[:1]), output)

    def review(rows: list[dict], site: str) -> None:
        assert site == target["siteKey"]
        if rows[0]["run"] == str(parent):
            assert failure == 3
            rows[0].update(bundleExit=3, projectGenerated=False)
            rows[1].update(state="observed", bundleExit=0, problem="batchBlocked")
        else:
            assert len(rows) == 1 and rows[0]["id"] == IDS[1] and rows[0]["batchExit"] == 0
            rows[0].update(state="prepared", bundleExit=0, unit="u0001")

    def package(row: dict, _site: str, progress: Callable) -> None:
        assert row["id"] == IDS[1] and row["collectionRun"] == str(parent)
        progress("readiness")
        row["package"] = {"state": "ready"}

    monkeypatch.setattr(atlas_batch, "review", review)
    monkeypatch.setattr(atlas_package, "package_workbook", package)
    monkeypatch.setattr(atlas_plan.assess_site, "front_door", collect)
    monkeypatch.setattr(front, "_run_child", convert)
    plan = {"batch": IDS, "results": {key: atlas_plan.queued(key, {}) for key in IDS}, "running": True, "shared": True}
    plan["results"][IDS[0]]["short"] = True
    path = tmp_path / "plan.json"
    atlas_plan.prepare(path, plan, {"session": fixtures.SESSION, "site": target["siteKey"]}, target["revision"])
    assert calls == [ARGS + ["--runs-parent", str(tmp_path)], *([IDS[:1]] if failure == 1 else []), IDS[1:]]
    assert sentinel.read_bytes() == b"original"
    plan = atlas_plan.read_plan(path)
    bad, good = (plan["results"][key] for key in IDS)
    assert plan["operation"]["bundleExit"] == failure and plan["stopped"] == "blocked"
    assert bad["state"] == "failed" and "package" not in bad and bad["run"] != good["run"]
    assert good["previousRuns"] == [str(parent)] and good["package"]["state"] == "ready"
    assert "confirmed-only" not in path.read_text(encoding="ascii")
    assert atlas_plan.selection(dict(plan, ids=IDS), {"action": "prepare", "ids": IDS}) == (
        IDS[:1] if failure == 1 else []
    )


def test_recovery_rechecks_collection_before_connecting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A changed input cannot be reused even if its sibling passed individual checks."""
    parent = _captured_batch(tmp_path)
    monkeypatch.setattr(front.harvest, "refuse_unignored_output", lambda *_a, **_kw: False)
    (parent / "assets" / f"{IDS[1]}.twb").write_bytes(b"changed")
    with pytest.raises(ValueError, match="collection evidence"):
        batch_recovery.isolate(
            parent,
            IDS,
            lambda *_: pytest.fail("changed input accepted"),
            retry=[IDS[:1], IDS[1:]],
            begin_group=lambda _: pytest.fail("unexpected connection"),
        )


def test_shared_source_only_once_in_recovery() -> None:
    """Follow actual dependency IDs; don't include a provider just because it is on site."""
    survey = {
        "scope": {},
        "summary": {},
        "workbooks": [{"luid": key, "published_dependencies": [{"luid": "shared"}]} for key in IDS],
        "required_datasources": [{"luid": "shared"}, {"luid": "unrelated"}],
        "fetch_order": [
            {"kind": "datasource", "luid": "shared"},
            {"kind": "datasource", "luid": "unrelated"},
            *[{"kind": "workbook", "luid": key} for key in IDS],
        ],
    }
    scoped, keys = batch_recovery._subset(survey, IDS)  # pylint: disable=protected-access
    assert scoped["required_datasources"] == [{"luid": "shared"}]
    assert len(keys) == 3 and len(scoped["fetch_order"]) == 3


def test_recovery_separates_published_authority_from_embedded_workbooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A published-source refusal cannot block the independent workbooks in the same split."""
    parent = _captured_batch(tmp_path)
    monkeypatch.setattr(front.harvest, "refuse_unignored_output", lambda *_a, **_kw: False)
    metadata, inputs = batch_recovery._collection(parent, IDS)  # pylint: disable=protected-access
    published = "55555555-5555-4555-8555-555555555555"
    inputs.survey.value["workbooks"].append({"luid": published, "published_dependencies": [{"luid": "shared"}]})
    monkeypatch.setattr(batch_recovery, "_collection", lambda *_: (metadata, inputs))
    groups = []

    def convert(_parent: Path, group: list[str], *_args: object) -> tuple[Path, int]:
        assert group == [published] or published not in group
        return tmp_path, 11 if published in group else 0

    monkeypatch.setattr(batch_recovery, "_convert", convert)
    selected = [IDS[0], published, IDS[1]]
    env = {"TABLEAU_SERVER_URL": "https://example.invalid", "TABLEAU_SITE": "demo"}
    batch_recovery.isolate(
        parent,
        selected,
        lambda group, _, code: groups.append((group, code)) or [],
        retry=[selected[:1], selected[1:]],
        begin_group=lambda _: env,
    )
    assert groups == [(IDS[:1], 0), (IDS[1:], 0), ([published], 11)]
    with pytest.raises(ValueError, match="target changed"):
        batch_recovery.isolate(
            parent,
            selected,
            lambda *_: pytest.fail("changed site accepted"),
            retry=[selected[:1], selected[1:]],
            begin_group=lambda _: dict(env, TABLEAU_SITE="other"),
        )


def _write_checks(root: Path, ids: list[str], failing: str, keys: list[str] | None = None) -> None:
    """Produce reversed checks to catch ordinal or name-only joins."""
    keys = IDS if keys is None else keys
    bundle = root / "bundle"
    statuses = [
        {"workbook": unit, "report_bound": True, "status": "failed" if unit == failing else "pass"}
        for unit in reversed(ids)
    ]
    report = {"workbooks": [{"name": unit} for unit in ids], "definition_of_done": {"workbooks": statuses}}
    links = [
        {
            "kind": "workbook",
            "status": "established",
            "luid": keys[i],
            "match": {"report_index": i, "report_collection": "workbooks"},
        }
        for i in range(len(ids))
    ]
    validations = []
    (bundle / "semantic_models" / "Shared.SemanticModel").mkdir(parents=True)
    for unit in ids:
        folder = bundle / "pbip" / unit
        folder.mkdir(parents=True)
        (folder / f"{unit}.pbip").touch()
        report_folder = folder / f"{unit}.Report"
        report_folder.mkdir()
        (report_folder / "definition.pbir").write_text(
            json.dumps({"datasetReference": {"byPath": {"path": "../../../semantic_models/Shared.SemanticModel"}}}),
            encoding="utf-8",
        )
        validations.append({"report": str(folder / f"{unit}.Report"), "status": "valid"})
    for filename, data in [
        ("report.json", report),
        ("input_manifest.json", {"scope_bridge": {"status": "established", "occurrences": links}}),
        ("pbir-validity-check.json", {"findings": validations}),
        (
            "empty-model-check.json",
            {"models": [{"model_path": "semantic_models/Shared.SemanticModel", "status": "OK"}]},
        ),
        ("blank-placeholder-check.json", {"findings": []}),
    ]:
        (bundle / filename).write_text(json.dumps(data), encoding="utf-8")
    if not (root / "oracle").exists():
        (root / "oracle").mkdir()
        (root / "oracle" / "oracle-manifest.json").write_text(
            json.dumps(
                {
                    "views": [{"workbook_luid": key} for key in keys],
                    "view_count": len(ids),
                    "captured_complete": len(ids),
                }
            ),
            encoding="utf-8",
        )


def _collision_build(root: Path, keys: list[str], units: dict[str, str]) -> int:
    ordered = list(reversed(keys))
    _write_checks(root, [units[k] for k in ordered], "u0004", ordered)
    path = root / "bundle" / "report.json"
    report = json.loads(path.read_bytes())
    for book in report["workbooks"]:
        unit = book["name"]
        book["bound_model"] = unit
        if unit in {"u0002", "u0003"}:
            name = " Tax " if unit == "u0002" else "tax"
            book["model_translation_handoff"] = {"requests": [{"name": name, "formula": unit}]}
    path.write_text(json.dumps(report), encoding="utf-8")
    if atlas_batch.run_estate.find_approval_collisions(report):
        return 4
    return 3 if "u0004" in {units[k] for k in keys} else 0


@pytest.mark.parametrize("nested", [False, True])
def test_collision_rebuilds_passing_and_repair_groups_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nested: bool
) -> None:
    """An initial or post-crash name collision never grants a handoff or poisons clean siblings."""
    units = {f"00000000-0000-4000-8000-{n:012d}": f"u{n:04d}" for n in range(1, 5)}
    keys = list(units)
    batch = [*keys, IDS[0]] if nested else keys
    parent = _captured_batch(tmp_path, batch)
    target = _confirmed_site(monkeypatch)
    calls = []

    def start(_path: Path, plan: dict, *_args: object) -> dict:
        code = 1 if nested else _collision_build(parent, keys, units)
        stages = {stage: "failed" if stage == "bundle" else "ok" for stage in atlas_plan.STAGES}
        plan["operation"] = {"run": str(parent), "stages": stages, "state": "failed", "bundleExit": code, "code": 1}
        return plan["operation"]

    def build(_name: str, _index: int, _cmd: list[str], _env: dict, output: Path, **_kwargs: dict) -> front.StageResult:
        root = output.parent.parent
        group = json.loads((root / "run.json").read_bytes())["scope"]["selection"]["workbook_ids"]
        calls.append(group)
        code = 1 if group == IDS[:1] else _collision_build(root, group, units)
        return front.StageResult("bundle", code, output)

    def package(row: dict, _site: str, _progress: Callable) -> None:
        assert row["batchExit"] in {0, 3} and row["run"] != str(parent)
        assert row["collectionRun"] == str(parent)
        row["package"] = {"state": "ready", "assembled": True}

    monkeypatch.setattr(front.harvest, "refuse_unignored_output", lambda *_a, **_kw: False)
    monkeypatch.setattr(atlas_plan, "run_selection", start)
    monkeypatch.setattr(batch_recovery, "split", lambda *_: (IDS[:1], keys))
    monkeypatch.setattr(
        atlas_batch, "_identities", lambda _, group, site: ({k: units[k] for k in group}, set(units.values()))
    )
    monkeypatch.setattr(front, "_run_child", build)
    monkeypatch.setattr(atlas_package, "package_workbook", package)
    plan = {"batch": batch, "shared": True, "running": True, "results": {k: atlas_plan.queued(k, {}) for k in batch}}
    path = tmp_path / "plan.json"
    atlas_plan.prepare(path, plan, {"site": target["siteKey"]}, target["revision"])
    assert calls == ([IDS[:1], keys] if nested else []) + [keys[:2], keys[2:3], keys[3:]]
    rows = atlas_plan.read_plan(path)["results"]
    assert [rows[k]["state"] for k in keys] == ["prepared"] * 3 + ["failed"]
    assert all(rows[k]["package"]["assembled"] for k in keys)
    assert rows[keys[3]]["bundleExit"] == 3
    assert all(len(rows[k]["previousRuns"]) == 1 + int(nested) for k in keys)
    if nested:
        assert rows[IDS[0]]["batchExit"] == 1 and "package" not in rows[IDS[0]]


@pytest.mark.parametrize("groups", [[IDS], [IDS[:1], IDS[:1]], [[fixtures.DATASOURCE]]])
def test_recovery_rejects_unchanged_overlapping_or_foreign_groups(groups: list[list[str]]) -> None:
    """Even a faulty split cannot expand scope or cause an infinite series of rebuilds."""
    with pytest.raises(ValueError, match="Invalid recovery subset"):
        batch_recovery._groups(IDS, groups, {})  # pylint: disable=protected-access


def test_collision_display_counts_retained_projects_without_changing_verdicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group refusal is not evidence that every project was written or that any may proceed."""
    root = tmp_path / "_runs" / "037-recovery-2"
    _write_checks(root, ["u0001", "u0002"], "u0001", list(reversed(IDS)))
    (root / "bundle" / "pbip" / "u0002" / "u0002.pbip").unlink()
    monkeypatch.setattr(atlas_plan.assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(atlas_batch, "_identities", lambda *_: ({IDS[1]: "u0001", IDS[0]: "u0002"}, {"u0001", "u0002"}))
    rows = {key: {"state": "failed", "batchExit": 4, "run": str(root)} for key in IDS}
    plan = {"batch": IDS, "results": rows}
    stream = io.StringIO()
    atlas_plan._emit_plan(stream, plan, "fixture")  # pylint: disable=protected-access
    displayed = json.loads(stream.getvalue())["results"]
    assert [displayed[key]["projectGenerated"] for key in IDS] == [False, True]
    assert all(row["state"] == "failed" and not atlas_package.eligible(row) for row in displayed.values())
    candidate = dict(displayed[IDS[1]], bundleExit=3, stages={s: "ok" for s in atlas_plan.STAGES})
    candidate["stages"]["bundle"] = "failed"
    assert atlas_package.eligible(dict(candidate, batchExit=3))
    assert not atlas_package.eligible(candidate)
    with pytest.raises(ValueError, match="Cannot reproduce"):
        atlas_batch.collision_groups(root, IDS, "fixture")
    assert all("projectGenerated" not in row for row in rows.values())
    monkeypatch.setattr(atlas_plan.assess_site, "ROOT", tmp_path / "other")
    stream = io.StringIO()
    atlas_plan._emit_plan(stream, plan, "fixture")  # pylint: disable=protected-access
    assert json.loads(stream.getvalue()) == plan


def test_mixed_verdict_does_not_clear_or_condemn_siblings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A valid sibling is observable but cannot reach handoff on a nonzero batch exit."""
    units = ["u0001", "u0002"]
    _write_checks(tmp_path, units, units[0])
    index = [{"id": unit, "source": {"kind": "workbook", "luid": key}} for key, unit in zip(IDS, units, strict=True)]
    status = {
        "site_context": {"site_key": "fixture", "assessment_scope": "catalogue"},
        "scope_denominator": {"status": "established"},
        "units": [{"kind": "workbook", "id": unit, "stage": "converted", "handover": "present"} for unit in units],
    }
    monkeypatch.setattr(atlas_batch.run_status, "build_status", lambda *_a, **_kw: (status, 0))
    monkeypatch.setattr(atlas_batch.unit_ids, "read_unit_index", lambda _: list(reversed(index)))
    rows = [
        {"id": key, "run": str(tmp_path), "batchExit": 3, "code": 1, "state": "failed", "stages": {"reference": "ok"}}
        for key in IDS
    ]
    atlas_batch.review(rows, "fixture")
    assert [(row["state"], row["bundleExit"]) for row in rows] == [("failed", 3), ("observed", 0)]
    assert atlas_plan.selection(
        {"ids": IDS, "results": {row["id"]: row for row in rows}}, {"ids": IDS, "action": "prepare"}
    ) == [IDS[1]]
    status["units"][0]["stage"] = "reported"
    status["units"][1]["handover"] = "missing"
    rows[1].update(state="failed", code=0, batchExit=0, stages={stage: "ok" for stage in atlas_plan.STAGES})
    atlas_batch.review(rows, "fixture")
    assert rows[0]["bundleExit"] == 3 and rows[1]["problem"] == "evidence" and rows[1]["state"] == "failed"
    status["units"][1]["handover"] = "present"
    check_file = tmp_path / "bundle" / "empty-model-check.json"
    model_check = json.loads(check_file.read_bytes())
    model_check["models"][0]["status"] = "EMPTY"
    check_file.write_text(json.dumps(model_check), encoding="utf-8")
    atlas_batch.review(rows, "fixture")
    assert rows[1]["bundleExit"] == 6 and rows[0]["bundleExit"] == 3
    (tmp_path / "bundle" / "empty-model-check.json").write_text('{"models":[]}', encoding="utf-8")
    atlas_batch.review(rows, "fixture")
    assert rows[0]["bundleExit"] == 3 and rows[1]["bundleExit"] is None and rows[1]["state"] == "failed"
    index.pop()
    with pytest.raises(ValueError, match="Unit index"):
        atlas_batch.review(rows, "fixture")


def test_exhausted_batch_path_recovery_is_not_queued() -> None:
    """A shared gate refusal is not stored as an individual conversion exit."""
    plan = {
        "ids": IDS,
        "results": {key: {"state": "failed", "short": True, "batchExit": 10, "problem": "path"} for key in IDS},
    }
    assert not atlas_plan.selection(plan, {"ids": IDS, "action": "prepare"})
