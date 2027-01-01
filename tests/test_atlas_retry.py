"""Atlas retry boundaries: disposable snapshots, no Tableau requests or user credentials."""

from collections.abc import Callable
import hashlib
import io
import json
from pathlib import Path
import threading

import pytest
import test_atlas_batch as batch
import test_capture_tableau_oracle_parallel as captures

import atlas_package
import atlas_plan
import atlas_retry
import start_migration as front

# Exercise the real admission and capture seams with the existing synthetic fixtures.
# pylint: disable=protected-access


def _catalogue(root: Path) -> None:
    raw = root / "assessment" / "raw"
    raw.mkdir()
    books = [{"id": key, "name": "Same", "updatedAt": "2026-01-01T00:00:00Z"} for key in batch.IDS]
    (raw / "workbooks.json").write_text(json.dumps(books), encoding="utf-8")
    (raw / "datasources.json").write_text("[]", encoding="utf-8")


def _downloads(root: Path) -> None:
    sweep = root / "parse-sweep.json"
    rows = json.loads(sweep.read_bytes())
    for row in rows:
        path = root / "assets" / f"{row['luid']}_Same.twb"
        Path(row["engine_input"]["path"]).rename(path)
        row["name"] = "Same"
        row["engine_input"]["path"] = row["file"] = str(path)
    sweep.write_text(json.dumps(rows), encoding="utf-8")


@pytest.mark.parametrize("change", ["missing", "edited", "new-revision", "failed"])
def test_reuse_download_only_for_exact_unchanged_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """A same-name sibling cannot fill in a missing download or inherit a stale view."""
    monkeypatch.setattr(atlas_retry.assess_site, "ROOT", tmp_path)
    old = batch._captured_batch(tmp_path)
    new = front.work_dirs.allocate_run("retry", repo_root=tmp_path).root
    for root in (old, new):
        _catalogue(root)
    survey = Path("assessment") / "estate_survey.json"
    (new / survey).write_bytes((old / survey).read_bytes())
    _downloads(old)
    key, other = batch.IDS
    file = old / "assets" / f"{key}_Same.twb"
    if change == "missing":
        file.unlink()
    elif change == "edited":
        file.write_bytes(b"x" * len(key))
    elif change == "new-revision":
        catalog = new / "assessment" / "raw" / "workbooks.json"
        catalog.write_bytes(catalog.read_bytes().replace(b"2026-01", b"2026-02", 1))
    else:
        sweep = old / "parse-sweep.json"
        rows = json.loads(sweep.read_bytes())
        rows[0]["download_error"] = "partial"
        sweep.write_text(json.dumps(rows), encoding="utf-8")
    prior = {
        k: {"collectionRun": str(old), "run": "not-the-collection", "stages": {"assessment": "ok"}} for k in batch.IDS
    }
    retry = atlas_retry.RetryInputs(prior, atlas_retry.assess_site.site_identity("https://example.invalid", "demo"))
    assert retry.seed(new, {("workbook", k) for k in batch.IDS}) == 1
    assert front.harvest.existing_asset(new / "assets", "workbook", "Same", key) is None
    assert front.harvest.existing_asset(new / "assets", "workbook", "Same", other).read_bytes() == other.encode()
    assert retry.references == {old: {other}}


def _capture_record(root: Path, view: dict) -> dict:
    record = captures._record(view)
    record["updated_at"] = view["updatedAt"]
    for leg, name in (("data", f"data/{view['id']}.csv"), ("image", f"images/{view['id']}.png")):
        path = root / name
        path.parent.mkdir(exist_ok=True)
        data = path.name.encode()
        path.write_bytes(data)
        record.setdefault(leg, {}).update(
            status="ok", path=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()
        )
    return record


@pytest.mark.parametrize("change", ["none", "modified", "failed", "revision", "images-only"])
def test_capture_retry_exports_only_unverified_views(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Exercise the native parallel coordinator, final manifest, and numeric observer together."""
    old = tmp_path / "old" / "oracle"
    old.mkdir(parents=True)
    views = [
        dict(captures._view(key, captures.WB_1), updatedAt="2026-01-01T00:00:00Z")
        for key in (captures.LUID_1, captures.LUID_2)
    ]
    records = [_capture_record(old, v) for v in views]
    if change == "modified":
        path = old / records[1]["image"]["path"]
        path.write_bytes(b"z" * path.stat().st_size)
    elif change == "failed":
        records[1]["data"] = {"status": "failed"}
    elif change == "revision":
        views[1]["updatedAt"] = "2026-02-01T00:00:00Z"
    elif change == "images-only":
        records[1].pop("data")
        records[1]["flags"] = [atlas_retry.oracle.FLAG_DATA_NOT_REQUESTED]
    manifest = {
        "schema": "tableau-oracle/1",
        "server": captures._main_env()["TABLEAU_SERVER_URL"],
        "site": captures._main_env()["TABLEAU_SITE"],
        "rest_api_version": "3.29",
        "max_age_minutes": 1,
        "reference_required": True,
        "requested_renders": ["png"],
        "render_capability": {"selected_tier": "png_high"},
        "views": records,
    }
    (old / "oracle-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    out = tmp_path / "retry"
    captures._configure_main(monkeypatch, captures._MainSession(), views, out)
    exported, events = [], []

    def export(_session: object, view: dict, *_args: object, **_kwargs: object) -> dict:
        exported.append(view["id"])
        return _capture_record(out, view)

    monkeypatch.setattr(captures.oracle, "capture_view", export)
    monkeypatch.setattr(captures.oracle.capability, "probe_render_capability", lambda *_a, **_kw: pytest.fail("probe"))
    retry = atlas_retry.RetryInputs({}, "fixture")
    retry.references[old.parent] = {captures.WB_1}
    output = out / "oracle-manifest.json"
    result = front._retry_capture(
        retry,
        [
            "--out",
            str(out),
            "--images-only" if change == "images-only" else "--images",
            "--reference-best",
            "--workers",
            "2",
        ],
        output,
        events.append,
        captures._main_env(),
    )
    assert result.code == 0
    assert exported == ([] if change in {"none", "images-only"} else [captures.LUID_2])
    if change == "images-only":
        assert not (out / "data").exists()
        assert all("data" not in item for item in json.loads(output.read_bytes())["views"])
    assert [event["count"] for event in events if event["event"] == "reuse"] == [2 - len(exported)]
    assert events[-1]["current"] == 2
    assert [r["view_luid"] for r in front._verify_oracle(output, [captures.WB_1])["views"]] == [v["id"] for v in views]
    assert (out / records[0]["image"]["path"]).read_bytes() == (old / records[0]["image"]["path"]).read_bytes()


def test_retry_capture_failure_still_builds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """A failed capture retry leaves the conversion available, not a successful migration."""
    pipeline = batch.fixtures._Pipeline(monkeypatch, tmp_path, capsys)
    retry = atlas_retry.RetryInputs({}, "fixture")
    monkeypatch.setattr(retry, "seed", lambda *_args: 0)

    def fail(**_kwargs: object) -> int:
        raise RuntimeError("synthetic sign-in failure")

    monkeypatch.setattr(captures.oracle, "main", fail)
    assert front.main([], retry=retry) == 1
    out, _ = batch.fixtures._captured(capsys, pipeline)
    assert "reference - FAILED exit=1" in out
    assert batch.fixtures._script_name(pipeline.commands[-1]) == "run_estate.py"


def test_retry_progress_failure_is_not_a_capture_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A broken observer cannot be mistaken for a failed Tableau request."""

    def capture(*, on_progress: Callable, **_kwargs: object) -> int:
        on_progress(1, 1)
        return 0

    def failed_write(_record: dict) -> None:
        raise RuntimeError("synthetic write failure")

    monkeypatch.setattr(captures.oracle, "main", capture)
    with pytest.raises(front.EvidenceError, match="retry progress"):
        front._retry_capture(atlas_retry.RetryInputs({}, "fixture"), [], tmp_path, failed_write, {})


def test_interruption_between_packaging_workers_retries_only_unfinished_delivery(tmp_path: Path) -> None:
    """The last worker has finished but another converted workbook has not been packaged yet."""
    row = {"run": str(tmp_path), "state": "prepared", "bundleExit": 0, "stages": dict.fromkeys(atlas_plan.STAGES, "ok")}
    rows = {
        "first": dict(row, unit="u0001", package={"state": "ready", "assembled": True}),
        "next": dict(row, unit="u0002"),
    }
    plan = {"ids": list(rows), "batch": list(rows), "running": True, "results": rows}
    atlas_plan.interrupt(plan)
    assert atlas_plan.selection(plan, {"action": "prepare", "ids": list(rows)}) == ["next"]
    assert atlas_package.retry_stage(rows["next"]) == "package"
    assert rows["first"]["package"]["state"] == "ready"


@pytest.mark.parametrize("phase", ["package", "readiness"])
def test_local_retry_skips_collection_and_never_reassembles_for_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    """Use the real plan lock and prove which delivery operation actually ran."""
    monkeypatch.setattr(atlas_plan.assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(atlas_plan.assess_site, "preview", lambda: pytest.fail("unexpected Tableau connection"))
    monkeypatch.setattr(atlas_plan, "matches_assessment", lambda *_: True)
    root = batch._captured_batch(tmp_path)
    site = atlas_retry.assess_site.site_identity("https://example.invalid", "demo")
    key = batch.IDS[0]
    previous = (
        {"state": "assembly", "assembled": False}
        if phase == "package"
        else {
            "state": "check",
            "assembled": True,
            "hasSpec": True,
            "selfContained": True,
            "assemblyExit": 0,
            "readinessExit": 3,
        }
    )
    row = {
        "id": key,
        "unit": "u0001",
        "run": str(root),
        "state": "prepared",
        "bundleExit": 0,
        "stages": dict.fromkeys(atlas_plan.STAGES, "ok"),
        "package": previous,
    }
    plan = {"ids": [key], "results": {key: row}, "running": False}
    path = tmp_path / "_runs" / "check.json"
    calls = []

    def package(item: dict, _site: str, progress: Callable) -> None:
        calls.append("package")
        progress("readiness")
        item["package"] = {"state": "ready", "assembled": True}

    def check(_path: Path, bind: bool, outcome: dict) -> None:
        assert not bind and "readinessExit" not in outcome
        calls.append("readiness")
        outcome.update(state="ready", readinessExit=0)

    monkeypatch.setattr(atlas_package, "_unchanged_project", lambda _: True)
    monkeypatch.setattr(atlas_package, "_owned", lambda *_: True)
    monkeypatch.setattr(atlas_package, "package_workbook", package)
    monkeypatch.setattr(atlas_package, "_check", check)
    monkeypatch.setattr(atlas_package.atlas_artifacts, "_package_root", lambda *_: root / "packages" / "u0001")
    snapshot = {"site_context": {"site_key": site}, "units": [{"kind": "workbook", "id": "u0001"}]}
    monkeypatch.setattr(atlas_package.run_status, "build_status", lambda *_a, **_kw: (snapshot, 0))
    monkeypatch.setattr(
        atlas_package.unit_ids,
        "read_unit_index",
        lambda _: [{"id": "u0001", "source": {"kind": "workbook", "luid": key}}],
    )
    atlas_plan.launch(path, plan, {"action": "prepare", "ids": [key], "site": site}, io.StringIO())
    saved = atlas_plan.read_plan(path)
    assert calls == [phase] and saved["buildIds"] == []
    assert saved["results"][key]["previousPackages"] == [previous]
    assert saved["operation"]["reused"]["bundle"] == {"count": 1, "total": 1}
    assert not atlas_plan.selection(saved, {"action": "prepare", "ids": [key]})
    assert atlas_plan.selection(saved, {"action": "fresh", "ids": [key]}) == [key]


@pytest.mark.parametrize("action", ["prepare", "fresh"])
def test_plan_routes_retry_and_explicit_fresh_to_different_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """The browser controls the action, not which local run is trusted for reuse."""
    monkeypatch.setattr(atlas_plan.assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(atlas_plan, "matches_assessment", lambda *_: True)
    monkeypatch.setattr(atlas_plan, "needs_short_root", lambda _: False)
    target = batch._confirmed_site(monkeypatch)
    old = batch._captured_batch(tmp_path)
    key, ready = batch.IDS
    prior = {"run": str(old), "stages": {"assessment": "ok", "harvest": "ok", "reference": "failed"}}
    plan = {
        "ids": batch.IDS,
        "results": {
            key: {**prior, "state": "failed", "bundleExit": 3},
            ready: {"run": str(old), "state": "prepared", "stages": {}},
        },
        "running": False,
    }
    calls = []

    def run(_session: str, _revision: str, scope: list[str], observe: Callable, **options: object) -> int:
        calls.append(scope)
        if action == "fresh":
            assert "retry" not in options
        else:
            assert options["retry"].sources == {str(old): {key}}
            observe({"event": "reuse", "stage": "harvest", "count": 1, "total": 1})
        return 1

    monkeypatch.setattr(atlas_plan.assess_site, "front_door", run)
    request = {"action": action, "site": target["siteKey"], "ids": batch.IDS, "session": "test", "retry": "ignored"}
    path = tmp_path / "_runs" / "plan.json"
    atlas_plan.launch(path, plan, request, io.StringIO())
    saved = atlas_plan.read_plan(path)
    assert calls == [batch.ARGS if action == "fresh" else ["--workbook", key]]
    assert saved["results"][key]["previousRuns"] == [str(old)]
    if action != "fresh":
        assert saved["results"][key]["reused"]["harvest"] == {"count": 1, "total": 1}
        assert saved["results"][ready]["state"] == "prepared"


def test_packaging_overlaps_disjoint_staging_paths_in_one_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One shared source lock, two staging lanes, and serialized colliding siblings within each lane."""
    path = tmp_path / "plan.json"
    rows = {
        key: {
            "id": key,
            "run": str(tmp_path),
            "unit": key,
            "state": "prepared",
            "bundleExit": 0,
            "stages": dict.fromkeys(atlas_plan.STAGES, "ok"),
        }
        for key in ("a1", "a2", "b1", "b2")
    }
    plan = {"batch": list(rows), "running": True, "results": rows}
    barrier = threading.Barrier(2, timeout=10)
    seen = []
    scans = []

    def snapshot(root: Path, *, workspace: bool) -> tuple[dict, int]:
        assert workspace and root == tmp_path and not seen
        scans.append(root)
        return {"site_context": {"site_key": "fixture"}, "units": [{"kind": "workbook", "id": k} for k in rows]}, 0

    def package(row: dict, inputs: atlas_package.RunInputs, progress: Callable) -> None:
        assert inputs.books[row["id"]]["id"] == row["unit"]
        with atlas_package.package_data_access.gate_transaction(tmp_path / "bundle", timeout=0):
            barrier.wait()
        row["package"] = {"state": "check", "assembled": True}
        progress("readiness")
        barrier.wait()
        snapshot = atlas_plan.read_plan(path)
        active = snapshot["packaging"]["active"]
        assert active == {folder + row["id"][1]: "readiness" for folder in ("a", "b")}
        assert snapshot["packaging"]["completed"] == (0 if row["id"][1] == "1" else 2)
        atlas_plan.interrupt(snapshot)
        assert all(snapshot["results"][key]["package"]["state"] == "interrupted" for key in active)
        seen.append(row["id"])
        barrier.wait()
        row["package"]["state"] = "ready" if row["id"] != "a1" else "check"

    monkeypatch.setattr(atlas_package.run_status, "build_status", snapshot)
    monkeypatch.setattr(
        atlas_package.unit_ids,
        "read_unit_index",
        lambda _: [{"id": key, "source": {"kind": "workbook", "luid": key}} for key in rows],
    )
    monkeypatch.setattr(atlas_package.package_unit, "_short_stem", lambda name: name[0])
    monkeypatch.setattr(atlas_package, "package_workbook", package)
    atlas_plan._package(path, plan, "fixture")
    assert scans == [tmp_path]
    saved = atlas_plan.read_plan(path)
    assert "packaging" not in saved and sorted(seen) == sorted(rows)
    assert [saved["results"][key]["package"]["state"] for key in rows] == ["check", "ready", "ready", "ready"]
