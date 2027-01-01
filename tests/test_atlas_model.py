"""Offline checks for explicit model preparation and separate workbook history."""

import io
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_atlas_batch as batch

import atlas_package
import atlas_plan
import test_check_reference_readiness as fixtures
from test_package_role_identity import DS_LUID, DS_UNIT

SOURCE = batch.IDS[0]


@pytest.mark.parametrize("code", [0, 10, 11])
def test_model_action_preserves_same_id_workbook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    """Only the selected source can launch under both locks. A failed build cannot package."""
    site = atlas_plan.assess_site
    monkeypatch.setattr(site, "ROOT", tmp_path)
    monkeypatch.setattr(site, "ignored", lambda _: True)
    monkeypatch.setattr(site, "preview", lambda: {"revision": "r", "siteKey": "site"})
    monkeypatch.setattr(atlas_plan, "needs_short_root", lambda _: False)
    snapshot = {
        "intent": "assessment",
        "assessment": {"assessment": "established"},
        "site_context": {"assessment_scope": "site", "site_key": "site"},
        "planning": {"datasources": [{"luid": SOURCE}], "assessed_at": "today"},
    }
    monkeypatch.setattr(atlas_plan.run_status, "build_status", lambda *a, **k: (snapshot, 0))
    request = {
        "site": "site",
        "date": "today",
        "run": str(tmp_path / "_runs" / "001-site"),
        "session": SOURCE,
        "action": "model",
        "ids": [SOURCE],
        "sourceIds": [SOURCE],
        "sourceId": SOURCE,
    }
    path = atlas_plan.plan_file(request)
    path.parent.mkdir()
    workbook = {SOURCE: {"state": "prepared", "unit": "U001"}}
    plan = {"ids": [SOURCE], "sourceIds": [SOURCE], "running": False, "batch": [SOURCE], "results": workbook}
    atlas_plan.store(path, plan)
    request["revision"] = plan["revision"]

    def start(_session: str, _revision: str, args: list[str], observe: Callable) -> int:
        assert args == ["--datasource-id", SOURCE, "--from-assessment", request["run"]]
        assert atlas_plan.read_plan(path)["modelOperation"] == SOURCE
        with pytest.raises(BlockingIOError), site.operation_lock():
            pytest.fail("checkout lock missing")
        concurrent = io.StringIO()
        atlas_plan.handle(request, concurrent)
        assert json.loads(concurrent.getvalue()) == {"error": "locked"}
        observe({"event": "allocated", "run": str(tmp_path / "model")})
        if code == 10:
            observe(
                {
                    "event": "path_gate",
                    "verdict": "OVER_CEILING",
                    "measurements": {"file": {"length": 272, "ceiling": 259}},
                }
            )
        for stage in ("preflight", "harvest", "bundle"):
            observe(
                {"event": "stage", "stage": stage, "state": "ok", "native_exit_code": code if stage == "bundle" else 0}
            )
        return code

    def assemble(row: dict, _site: str, progress: Callable) -> None:
        assert not code
        progress("readiness")
        row["package"] = {"state": "ready"}

    monkeypatch.setattr(site, "front_door", start)
    monkeypatch.setattr(atlas_package, "package_model", assemble)
    refused = io.StringIO()
    atlas_plan.handle(dict(request, sourceIds=[]), refused)
    assert json.loads(refused.getvalue()) == {"error": "scope"}
    atlas_plan.handle(request, io.StringIO())
    result = atlas_plan.read_plan(path)
    assert not result["running"] and "modelOperation" not in result
    assert result["batch"] == [SOURCE] and result["results"] == workbook
    assert result["modelResults"][SOURCE]["state"] == ("failed" if code else "prepared")
    if code == 10:
        retry = atlas_plan.queued(SOURCE, result["modelResults"][SOURCE])
        assert retry["short"] and retry["previousRuns"] == [str(tmp_path / "model")]


@pytest.mark.parametrize("exit_code", [0, 1])
def test_model_requires_native_handoff_exit(monkeypatch: pytest.MonkeyPatch, exit_code: int) -> None:
    """A printed ready status cannot override a nonzero native exit."""
    report = {
        "status": "START_READY",
        "packages_scanned": 1,
        "packages_start_ready": 1,
        "package_readiness": [{"status": "START_READY"}],
        "role_identity": [
            {
                "kind": "datasource",
                "topology": "standalone_datasource",
                "verdict": "START_READY",
                "source_identity": {"kind": "datasource", "sha256": "a" * 64},
            }
        ],
    }
    monkeypatch.setattr(
        atlas_package, "_invoke", lambda *_, **_kw: SimpleNamespace(stdout=json.dumps(report), returncode=exit_code)
    )
    outcome = {"hasSpec": True, "selfContained": True}
    atlas_package._check(Path("synthetic"), False, outcome, expected=b"fixture", digest="a" * 64)  # pylint: disable=protected-access
    assert outcome["state"] == ("check" if exit_code else "ready")


def test_private_checker_detects_swap_restored_before_parent_read(tmp_path: Path) -> None:
    """The original root and bytes are identical at both parent observations."""
    package = fixtures.datasource_package(tmp_path.resolve() / "packages" / DS_UNIT)
    asset = next((package / "assets").glob("*.tdsx"))
    digest = atlas_package.migration_bundle.sha256_file(asset)
    expected = atlas_package.readiness.model_expectation(package, DS_UNIT, DS_LUID, digest)

    def check(payload: bytes) -> int:
        result = atlas_package._invoke(  # pylint: disable=protected-access
            "check_reference_readiness.py", package, "--json", "-", "--commissioned-model", expected=payload
        )
        assert DS_LUID.encode() not in result.stdout + result.stderr
        assert DS_UNIT.encode() not in result.stdout + result.stderr
        assert json.loads(result.stdout)["status"] == ("START_READY" if not result.returncode else "CANNOT_ESTABLISH")
        return result.returncode

    assert check(expected) == 0
    assert check(expected + b"{}") == 3
    assert check(expected.replace(DS_LUID.encode(), SOURCE.encode())) == 3
    original = package.rename(tmp_path / "original")
    shutil.copytree(original, package)
    assert check(expected) == 3
    package.rename(tmp_path / "replacement")
    original.rename(package)
    assert expected == atlas_package.readiness.model_expectation(package, DS_UNIT, DS_LUID, digest)
    with atlas_package.package_data_access.gate_transaction(package):
        assert check(expected) == 3


@pytest.mark.parametrize("changed", [False, True])
def test_commission_rechecked_after_assembly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool) -> None:
    """A valid package for a previous commission cannot clear a changed run."""
    root = tmp_path.resolve()
    for directory in ("bundle", "packages", "scratch"):
        (root / directory).mkdir()
    dest = root / "packages" / DS_UNIT
    package = fixtures.datasource_package(root / "original" / DS_UNIT)
    digest = atlas_package.migration_bundle.sha256_file(next((package / "assets").glob("*.tdsx")))
    provider = SimpleNamespace(luid=DS_LUID, physical=SimpleNamespace(sha256=digest), record={"legacy_folder": DS_UNIT})
    monkeypatch.setattr(atlas_package.atlas_retry, "admitted_run", lambda *_: root)
    monkeypatch.setattr(
        atlas_package.start_migration,
        "verified_commission",
        lambda *_: (provider, {"revision": 2 if changed and dest.exists() else 1}),
    )

    def assemble(_root: Path, _oracle: None, _unit: str, outcome: dict) -> bool:
        shutil.copytree(package, dest)
        outcome.update(assembled=True, hasSpec=True, selfContained=True, assemblyExit=0)
        return False

    monkeypatch.setattr(atlas_package, "_assemble", assemble)
    row = {"id": DS_LUID, "run": str(root)}
    if changed:
        with pytest.raises(ValueError, match="Commission changed"):
            atlas_package.package_model(row, "site", lambda _: None)
        assert row["package"]["state"] != "ready"
    else:
        atlas_package.package_model(row, "site", lambda _: None)
        assert row["package"]["state"] == "ready"
    assert dest.is_dir()
