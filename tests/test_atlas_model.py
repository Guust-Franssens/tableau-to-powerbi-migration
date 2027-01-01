"""Offline checks for explicit model preparation and separate workbook history."""

import io
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_atlas_batch as batch

import atlas_package
import atlas_plan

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
        "role_identity": [{"kind": "datasource", "topology": "standalone_datasource", "verdict": "START_READY"}],
    }
    monkeypatch.setattr(
        atlas_package, "_invoke", lambda *_: SimpleNamespace(stdout=json.dumps(report), returncode=exit_code)
    )
    outcome = {"hasSpec": True, "selfContained": True}
    atlas_package._check(Path("synthetic"), False, outcome, model=True)  # pylint: disable=protected-access
    assert outcome["state"] == ("check" if exit_code else "ready")
