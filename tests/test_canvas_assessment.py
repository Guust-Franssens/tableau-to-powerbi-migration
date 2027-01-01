"""Exercise the Migration Cockpit adapter without a login, preflight or real runs."""

import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock

import pytest
import test_assessment_report as fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "extensions" / "t2p-run-overview"))
import assess_estate  # noqa: E402  # pylint: disable=wrong-import-position
import assess_site  # noqa: E402  # pylint: disable=wrong-import-position
import assessment_report  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_access  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_artifacts  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_history  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_library  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_package  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_plan  # noqa: E402  # pylint: disable=wrong-import-position
import atlas_vault  # noqa: E402  # pylint: disable=wrong-import-position
import tableau_env  # noqa: E402  # pylint: disable=wrong-import-position
import work_dirs  # noqa: E402  # pylint: disable=wrong-import-position

SESSION = "11111111-1111-4111-8111-111111111111"
FIELDS = {
    "server": "https://example.online.tableau.com",
    "site": "reporting",
    "tokenName": "Atlas trial",
    "secret": "fixture-only",
}


@pytest.fixture(autouse=True)
def vault(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never access a user's credential store in these tests."""
    records = []
    monkeypatch.setattr(atlas_vault, "load", lambda: records[-1] if records else None)
    monkeypatch.setattr(atlas_vault, "store", records.append)


def test_atlas_captures_are_scoped_to_one_workbook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only declared, intact PNGs attributed to this workbook are viewable."""
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    digest = hashlib.sha256(png).hexdigest()
    relative = f"images/{SESSION}.png"
    oracle = tmp_path / "oracle"
    (oracle / "images").mkdir(parents=True)
    (oracle / relative).write_bytes(png)
    unit = {"id": "u0001", "kind": "workbook", "scope": "scoped"}
    site = atlas_library.site_identity(FIELDS["server"], FIELDS["site"])
    snap = {
        "site_context": {"site_key": site},
        "run_location": {"state": work_dirs.RUN_LOCATION_INTACT},
        "units": [unit],
    }
    monkeypatch.setattr(
        atlas_artifacts.unit_ids,
        "read_unit_index",
        lambda _: [{"id": "u0001", "source": {"kind": "workbook", "luid": "book"}}],
    )
    (tmp_path / "run.json").write_text('{"scope":{}}', encoding="utf-8")
    image = {"status": "ok", "format": "png", "path": relative, "sha256": digest}
    view = {"workbook_luid": "book", "view_luid": SESSION, "view_name": "First", "image": image}
    manifest = {"schema": "tableau-oracle/1", "server": FIELDS["server"], "site": FIELDS["site"], "views": [view]}
    file = oracle / "oracle-manifest.json"
    file.write_text(json.dumps(manifest), encoding="utf-8")
    assert atlas_artifacts.project(tmp_path, snap, target="u0001", digest=digest) == png
    assert unit["tableauViews"] == [{"name": "First", "kind": "view", "digest": digest}]
    (oracle / relative).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Invalid captured PNG"):
        atlas_artifacts.project(tmp_path, snap, target="u0001", digest=digest)
    for invalid in (
        {"workbook_luid": "other"},
        {"image": dict(image, path="../unrelated.png")},
        {"image": dict(image, format="svg")},
    ):
        manifest["views"] = [{**view, **invalid}]
        file.write_text(json.dumps(manifest), encoding="utf-8")
        assert atlas_artifacts.project(tmp_path, snap, target="u0001", digest=digest) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows folder action")
def test_atlas_opens_only_associated_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never execute the PBIP or follow a package path supplied in a request."""
    root = tmp_path / "packages" / "u0001"
    root.mkdir(parents=True)
    package = {
        "kind": "workbook",
        "scope": "associated",
        "unit": "u0001",
        "integrity_status": "clean",
        "relative_path": "packages/u0001",
        "has_engine_working_copy": True,
    }
    unit = {"kind": "workbook", "scope": "scoped", "id": "u0001", "package": package}
    snap = {
        "site_context": {"site_key": "test"},
        "run_location": {"state": work_dirs.RUN_LOCATION_INTACT},
        "units": [unit],
    }
    launch = Mock()
    monkeypatch.setattr(os, "startfile", launch)
    assert atlas_artifacts.project(tmp_path, snap, target="u0001") == b"opened"
    launch.assert_called_once_with(str(root), "explore")
    package["relative_path"] = "packages/u0002"
    with pytest.raises(ValueError, match="verified package"):
        atlas_artifacts.project(tmp_path, snap, target="u0001")
    assert launch.call_count == 1


@pytest.mark.parametrize(
    "verdict,code,expected", [("START_READY", 0, "ready"), ("READY", 0, "check"), ("START_READY", 3, "check")]
)
def test_atlas_package_checked_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: str, code: int, expected: str
) -> None:
    """Explicit collection oracle, owned package, fresh-only binding and both readiness conditions."""
    root = tmp_path / "recovery"
    source = tmp_path / "original"
    (root / "scratch").mkdir(parents=True)
    (root / "packages").mkdir()
    (source / "oracle").mkdir(parents=True)
    snapshot = {
        "site_context": {"site_key": "demo"},
        "units": [{"kind": "workbook", "id": "u0001", "stage": "converted", "handover": "present", "package": None}],
    }
    monkeypatch.setattr(atlas_package.run_status, "build_status", Mock(return_value=(snapshot, 0)))
    monkeypatch.setattr(
        atlas_package.unit_ids,
        "read_unit_index",
        lambda _: [{"id": "u0001", "source": {"kind": "workbook", "luid": "id"}}],
    )
    monkeypatch.setattr(atlas_package, "_owned", lambda *_: True)
    monkeypatch.setattr(assess_site.start_migration.harvest, "refuse_unignored_output", lambda *_a, **_kw: False)
    calls = []

    def construct(args: list[str]) -> int:
        calls.append("assemble")
        assert Path(args[args.index("--oracle") + 1]) == source / "oracle"
        assert Path(args[args.index("--assets") + 1]) == root / "assets"
        assert not {"--discard-package-edits", "--provider-package", "--json"}.intersection(args)
        package = root / "packages" / "u0001"
        package.mkdir()
        (package / "migration-brief.md").touch()
        data = {
            "unit": "u0001",
            "construction_status": "ASSEMBLED",
            "self_contained": True,
            "has_engine_working_copy": True,
            "data_sources": {"binding": {"state": "unbound"}},
            "artifacts": {"migration_spec": "migration-spec.json"},
        }
        (package / "package-manifest.json").write_text(json.dumps(data), encoding="utf-8")
        return 0

    def invoke(script: str, *args: str | Path) -> subprocess.CompletedProcess:
        calls.append(script)
        report = {
            "status": verdict,
            "package_readiness": [{"status": verdict}],
            "packages_scanned": 1,
            "packages_start_ready": 1,
        }
        return subprocess.CompletedProcess(
            args, code if script == "check_reference_readiness.py" else 0, json.dumps(report)
        )

    monkeypatch.setattr(atlas_package, "_invoke", invoke)
    monkeypatch.setattr(atlas_package.package_unit, "main", construct)
    bind = Mock(return_value=Mock(exit_code=0))
    monkeypatch.setattr(atlas_package.package_unit, "bind_package", bind)
    row = {
        "state": "failed",
        "id": "id",
        "run": str(root),
        "collectionRun": str(source),
        "bundleExit": 8,
        "stages": {key: "failed" if key == "bundle" else "ok" for key in atlas_plan.STAGES},
    }
    with ExitStack() as stack:
        inputs = atlas_package.admit_run(root, "demo", stack)
        atlas_package.package_workbook(row, inputs, lambda _: None)
        assert row["package"]["state"] == expected and row["state"] == "failed"
        row.pop("package")
        atlas_package.package_workbook(row, inputs, lambda _: None)
    assert row["package"]["state"] == "existing"
    bind.assert_called_once_with(str(root / "packages" / "u0001"))
    assert calls == ["assemble", "check_reference_readiness.py"]


def test_atlas_progress_counts_attempts_not_grants(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Denied checks count, inherited workbooks don't, and no names reach progress events."""
    rows = {
        "projects": [{"id": "p-1", "name": "PRIVATE"}, {"id": "p-2", "contentPermissions": "LockedToProject"}],
        "workbooks": [{"id": "wb-1", "project": {"id": "p-1"}}, {"id": "wb-2", "project": {"id": "p-2"}}],
    }
    site = Mock(site_id="example")
    site.paged.side_effect = lambda _path, collection, _item: (rows.get(collection, []), None)
    site.graphql.return_value = ({}, None)
    site.get_checked.return_value = (None, {"status": 403})
    monkeypatch.setattr(assess_estate, "server_ceiling", lambda _: None)
    caplog.set_level("INFO", logger="assess")
    monkeypatch.delenv("T2P_ATLAS_PROGRESS", raising=False)
    baseline = assess_estate.collect(site, None)
    assert baseline["permission_denied_listings"] == 3 and "[ATLAS]" not in caplog.text
    monkeypatch.setenv("T2P_ATLAS_PROGRESS", "1")
    assert assess_estate.collect(site, None) == baseline
    events = [m for m in caplog.messages if m.startswith("[ATLAS]")]
    assert "[ATLAS] workbooks 2" in events and not any("PRIVATE" in event for event in events)
    assert events[-5:] == [
        "[ATLAS] projectAccess 0/2",
        "[ATLAS] projectAccess 1/2",
        "[ATLAS] projectAccess 2/2",
        "[ATLAS] workbookAccess 0/1",
        "[ATLAS] workbookAccess 1/1",
    ]


def test_workbook_updates_match_by_id_and_never_forward_arbitrary_text(tmp_path: Path) -> None:
    """Optional modification dates do not depend on rank, collection order or an event feed."""
    root = fixtures._write_full(tmp_path)  # pylint: disable=protected-access
    path = root / "assessment.json"
    data = json.loads(path.read_bytes())
    first, second = data["workbooks"][:2]
    first["updated_at"] = "2026-09-30T18:00:00Z"
    second["updated_at"] = "private@example.invalid"
    data["workbooks"].reverse()
    path.write_text(json.dumps(data), encoding="utf-8")
    result = assessment_report.evidence_state(root, workspace=True)
    books = result["planning"]["workbooks"]
    assert {book["luid"]: book["updated_at"] for book in books if "updated_at" in book} == {
        first["luid"]: first["updated_at"]
    }
    assert "private@example.invalid" not in json.dumps(result)
    assert result["planning"]["events"] is None


def test_access_recognizes_tableau_project_locks(tmp_path: Path) -> None:
    """Keep legacy locks and recognize Tableau's inherited rules, without exposing private labels."""
    root = fixtures._write_full(tmp_path, collector=fixtures._collector())  # pylint: disable=protected-access
    with sqlite3.connect(root / "estate.db") as db:
        db.executemany(
            "INSERT INTO project (luid, name, content_permissions) VALUES (?, ?, ?)",
            [
                ("z1", "Finance", "LockedToProject"),
                ("z2", "private@example.invalid", "LockedToProjectWithoutNested"),
                ("z3", "Unspecified", None),
            ],
        )
    plan = assessment_report.evidence_state(root, workspace=True)["planning"]
    assert plan["locked_projects"] == ["Customers", "Finance", None]


def test_access_matrix_keeps_user_ids_private_and_partial_rules_visible(tmp_path: Path) -> None:
    """Keep observed rows separate by ID even when labels repeat or are withheld."""
    root = fixtures._write_full(tmp_path, collector=fixtures._collector())  # pylint: disable=protected-access
    with sqlite3.connect(root / "estate.db") as db:
        db.execute("UPDATE permission_collection SET denied_listings = 1")
        db.execute("DELETE FROM permission")
        db.executemany(
            "INSERT INTO grp VALUES (?, ?, 'local', ?)",
            [("private-a", "Sales", 0), ("private-b", "Sales", None), ("private-c", "private@example.org", 1)],
        )
        db.executemany(
            "INSERT INTO permission VALUES ('project', ?, 'private-name', ?, ?, ?, ?)",
            [
                (fixtures.PROJECT_CUSTOMER, "group", "private-a", "Read", "Allow"),
                (fixtures.PROJECT_CUSTOMER, "group", "private-b", "Read", "Deny"),
                (fixtures.PROJECT_CUSTOMER, "user", "private-a", "Write", "Allow"),
                (fixtures.PROJECT_CUSTOMER, "group", "private-c", "private-capability", "Allow"),
                ("unknown", "group", "private-a", "Read", "Allow"),
            ],
        )
    plan = assessment_report.evidence_state(root, workspace=True)["planning"]
    assert plan["permissions"][2] == "partial" and "access" not in plan
    result = atlas_access.access_snapshot(root / "estate.db", plan)
    assert result["listedGroups"] == 3 and result["locked"] == [fixtures.PROJECT_CUSTOMER]
    assert [s.get("members") for s in result["subjects"]] == [0, None, 1, None]
    assert [row[2:] for row in result["rules"]] == [(0, "Read", "Allow"), (1, "Read", "Deny"), (3, "Write", "Allow")]
    assert result["omitted"] == 2
    assert "private" not in json.dumps(result)
    assert atlas_access.access_snapshot(root / "estate.db", plan | {"assessed_at": "other"}) == {"unavailable": True}


def test_workbook_links_are_local_exact_and_optional(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unmatched, duplicate or off-site REST record must not make a clickable destination."""
    root = tmp_path.resolve()
    monkeypatch.setattr(atlas_library, "ROOT", root)
    site = {"site": "Trial", "server": "https://example.invalid", "kind": "site"}
    manifest = {"intent": "assessment", "assessment_html": False, "assessment_scope": "site", "scope": site}
    run = work_dirs.allocate_run("links", repo_root=root, extra_manifest=manifest).root
    folder = fixtures._write_full(run / "assessment", collector=fixtures._collector())  # pylint: disable=protected-access
    raw = folder / "raw" / "workbooks.json"
    raw.parent.mkdir(exist_ok=True)
    base = "https://example.invalid/#/site/Trial/workbooks/"
    rows = [
        {"id": key, "name": name, "project": {"id": fixtures.PROJECT_CUSTOMER}, "webpageUrl": base + str(i)}
        for i, (key, name) in enumerate(zip(fixtures.WB, fixtures.NAMES, strict=True), 1)
    ]

    def links() -> dict[str, str]:
        snapshot, code = atlas_library.selected_run(str(run))
        assert code == 0 and len(snapshot["planning"]["workbooks"]) == 5
        return {b["luid"]: b["tableauUrl"] for b in snapshot["planning"]["workbooks"] if "tableauUrl" in b}

    assert links() == {}
    rows[1]["webpageUrl"] = base.replace("Trial", "Other") + "2"
    rows[2]["webpageUrl"] = base.replace("example.invalid", "other.invalid") + "3"
    rows[3]["webpageUrl"] += "?private=1"
    rows[4]["project"] = {"id": "wrong"}
    raw.write_text(json.dumps(rows), encoding="utf-8")
    assert links() == {"wb-1": base + "1"}
    assert "tableauUrl" not in json.dumps(atlas_library.catalogue())
    raw.write_text(json.dumps([*rows, rows[0] | {"webpageUrl": base + "99"}]), encoding="utf-8")
    assert links() == {}
    raw.write_text(json.dumps([*rows, rows[1] | {"webpageUrl": base + "1"}]), encoding="utf-8")
    assert links() == {}
    raw.write_text("not json", encoding="utf-8")
    assert links() == {}


def test_published_data_source_links_require_data_source_pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A data source needs no workbook consumer, but a workbook URL is never its page."""
    root = tmp_path.resolve()
    monkeypatch.setattr(atlas_library, "ROOT", root)
    site = {"site": "Trial", "server": "https://example.invalid", "kind": "site"}
    manifest = {"intent": "assessment", "assessment_html": False, "assessment_scope": "site", "scope": site}
    run = work_dirs.allocate_run("sources", repo_root=root, extra_manifest=manifest).root
    folder = fixtures._write_full(run / "assessment", collector=fixtures._collector())  # pylint: disable=protected-access
    raw = folder / "raw" / "datasources.json"
    raw.parent.mkdir(exist_ok=True)
    base = "https://example.invalid/#/site/Trial/"
    project = {"id": fixtures.PROJECT_CUSTOMER}
    rows = [
        {"id": fixtures.DS[1], "name": "Shared", "project": project, "webpageUrl": base + "workbooks/12"},
        {"id": fixtures.DS[2], "name": "Other", "project": project, "webpageUrl": base + "datasources/12"},
    ]
    raw.write_text(json.dumps(rows), encoding="utf-8")
    snapshot, code = atlas_library.selected_run(str(run))
    assert code == 0
    sources = snapshot["planning"]["datasources"]
    assert {s["luid"]: s["tableauUrl"] for s in sources if "tableauUrl" in s} == {
        fixtures.DS[2]: base + "datasources/12"
    }


def test_local_catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Discover only local, intact records and never treat migration catalogues as assessments."""
    root = tmp_path.resolve()
    monkeypatch.setattr(atlas_library, "ROOT", root)
    assert atlas_library.catalogue() == {"entries": [], "skipped": 0}
    assert not (root / "_runs").exists()
    site = {"site": "Trial", "server": "https://example.invalid", "kind": "site"}
    assessment = {"intent": "assessment", "assessment_html": False, "assessment_scope": "site", "scope": site}
    run = work_dirs.allocate_run("trial", repo_root=root, extra_manifest=assessment)
    fixtures._write_full(run.root / "assessment", collector=fixtures._collector())  # pylint: disable=protected-access
    migration = {"scope": site | {"kind": "project"}, "assessment_scope": "catalogue"}
    work_dirs.allocate_run("project", repo_root=root, extra_manifest=migration)
    work_dirs.allocate_run("incomplete", repo_root=root, extra_manifest=assessment)
    work_dirs.allocate_run("contradictory", repo_root=root, extra_manifest=migration | {"intent": "assessment"})
    moved = work_dirs.allocate_run("moved", repo_root=root, extra_manifest=migration)
    moved.root.rename(root / "_runs" / "004-renamed")
    data = atlas_library.catalogue()
    assert data["skipped"] == 3
    saved, pilot = sorted(data["entries"], key=lambda item: item["number"])
    assert saved["established"] and saved["workbooks"] == 5 and saved["mode"] == "assessment"
    assert pilot["mode"] == "migration" and "date" not in pilot
    assert saved["key"] == pilot["key"] == atlas_library.site_identity("https://EXAMPLE.invalid:443", "Trial")
    assert saved["key"] != atlas_library.site_identity("https://other.invalid", "Trial")
    assert saved["key"] != atlas_library.site_identity(site["server"], "trial")
    assert str(root) not in json.dumps(data)


@pytest.fixture(name="history")
def fixture_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict]:
    """All history writes are confined to a separate disposable checkout."""
    root = tmp_path.resolve()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    (root / ".gitignore").write_text("/_runs/\n", encoding="utf-8")
    monkeypatch.setattr(atlas_library, "ROOT", root)
    monkeypatch.setattr(assess_site, "ROOT", root)
    site = {"site": "Trial", "server": "https://example.invalid", "kind": "site"}
    manifest = {"intent": "assessment", "assessment_html": False, "assessment_scope": "site", "scope": site}
    run = work_dirs.allocate_run("trial", repo_root=root, extra_manifest=manifest).root
    fixtures._write_full(run / "assessment", collector=fixtures._collector())  # pylint: disable=protected-access
    return run, _history_request(run)


def _history_request(run: Path) -> dict:
    row = atlas_library.entry(run)
    return {"run": str(run), "stamp": row["stamp"], "archived": row["archived"], "action": "preview"}


def test_history_archive_restore_and_delete(history: tuple[Path, dict]) -> None:
    """Archive is reversible; a fresh preview covers only the run and its dated plan."""
    run, request = history
    original = (run / "run.json").read_bytes()
    assert atlas_history.manage(dict(request, action="archive")) == {"done": True}
    assert atlas_library.catalogue()["entries"][0]["archived"]
    assert (run / "run.json").read_bytes() == original
    assert atlas_history.manage(request) == {"error": "changed"}
    assert atlas_history.manage(dict(_history_request(run), action="restore")) == {"done": True}
    assert not atlas_library.catalogue()["entries"][0]["archived"]
    row = atlas_library.entry(run)
    plan = atlas_plan.plan_file({"run": str(run), "site": row["key"], "date": row["date"]})
    atlas_plan.store(plan, {"running": False, "ids": ["one"], "results": {}})
    preview = atlas_history.manage(request)
    assert preview["plan"] and "assessment" in preview["areas"] and preview["files"] > 1
    assert atlas_history.manage(dict(request, action="delete")) == {"error": "invalid"}
    delete = dict(request, action="delete", fingerprint=preview["fingerprint"])
    (run / "scratch" / "new.txt").write_text("unsaved change", encoding="utf-8")
    assert atlas_history.manage(delete) == {"error": "changed"}
    assert plan.exists() and (run / "run.json").is_file()
    delete["fingerprint"] = atlas_history.manage(request)["fingerprint"]
    assert atlas_history.manage(delete) == {"done": True}
    assert not run.exists() and not plan.exists()
    assert (run.parent / ".run-number-reservations" / "001").is_dir()


@pytest.mark.parametrize("in_plan", [False, True])
def test_history_approval_binds_content(
    history: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch, in_plan: bool
) -> None:
    """Restoring size and mtime cannot authorize changed run files or the associated plan."""
    run, request = history
    if in_plan:
        row = atlas_library.entry(run)
        file = atlas_plan.plan_file({"run": str(run), "site": row["key"], "date": row["date"]})
        atlas_plan.store(file, {"running": False, "ids": ["one"], "results": {}})
    else:
        file = run / "scratch" / "data.bin"
        file.write_bytes(bytes(1024 * 1024) + b"one")
    # Model Windows' unavailable change time on POSIX as well.
    state = atlas_history.handles._file_state  # pylint: disable=protected-access
    monkeypatch.setattr(atlas_history.handles, "_file_state", lambda info: (*state(info)[:-1], 0))
    before = file.stat()
    delete = dict(request, action="delete", fingerprint=atlas_history.manage(request)["fingerprint"])
    file.write_bytes(file.read_bytes().replace(b"one", b"two"))
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert atlas_history.manage(delete) == {"error": "changed"}
    assert file.exists() and run.is_dir()


def test_history_refuses_nested_run(history: tuple[Path, dict]) -> None:
    """An independent run cannot be removed as part of its enclosing run."""
    run, request = history
    inner = work_dirs.allocate_run("inner", repo_root=run / "scratch").root
    assert atlas_history.manage(request) == {"error": "dependency"}
    assert (inner / "run.json").is_file()


def test_history_checks_packages_outside_default_location(history: tuple[Path, dict]) -> None:
    """A provider cannot become deletable just by moving it outside packages."""
    run, request = history
    package = run / "deliverables" / "shared"
    package.mkdir(parents=True)
    manifest = package / "package-manifest.json"
    manifest.write_text('{"kind":"datasource"}', encoding="utf-8")
    assert atlas_history.manage(request) == {"error": "provider"}
    manifest.write_text('{"kind":"workbook"}', encoding="utf-8")
    assert "fingerprint" in atlas_history.manage(request)
    (run / "packages" / "incomplete").mkdir()
    assert "error" in atlas_history.manage(request)


def test_history_protects_archived_recovery_and_plan_links(history: tuple[Path, dict]) -> None:
    """Even an archived sibling or a new link after preview must prevent deleting its inputs."""
    assessment, _ = history
    root = assessment.parent.parent
    scope = {"kind": "project", "site": "Trial", "server": "https://example.invalid"}
    meta = {"scope": scope, "assessment_scope": "catalogue"}
    run = work_dirs.allocate_run("source", repo_root=root, extra_manifest=meta).root
    request = _history_request(run)
    delete = dict(request, action="delete", fingerprint=atlas_history.manage(request)["fingerprint"])
    plan = run.parent / ".atlas-plan-fixture.json"
    atlas_plan.store(plan, {"running": False, "results": {"x": {"previousRuns": [str(run)]}}})
    assert atlas_history.manage(delete) == {"error": "plan"}
    plan.unlink()
    child = work_dirs.allocate_run(
        "retry", repo_root=root, extra_manifest={**meta, "recovery": {"collection_run": str(run)}}
    ).root
    assert atlas_history.manage(dict(_history_request(child), action="archive")) == {"done": True}
    assert atlas_history.manage(delete) == {"error": "dependency"}
    assert atlas_history.manage(request) == {"error": "dependency"}
    remove_child = dict(_history_request(child), action="delete")
    remove_child["fingerprint"] = atlas_history.manage(_history_request(child))["fingerprint"]
    assert atlas_history.manage(remove_child) == {"done": True}
    assert run.is_dir() and assessment.is_dir() and not atlas_library.archive_marker(child).exists()


def test_history_refuses_external_busy_or_linked_files(history: tuple[Path, dict]) -> None:
    """A caller cannot pick another root, delete during preparation or follow linked data."""
    run, request = history
    with assess_site.operation_lock():
        assert atlas_history.manage(request) == {"error": "locked"}
    external = run.parent.parent / "external"
    external.write_bytes(b"preserve")
    assert atlas_history.manage(dict(request, run=str(external))) == {"error": "unsafe"}
    (run / "scratch" / "link").hardlink_to(external)
    assert atlas_history.manage(request) == {"error": "unsafe"}
    assert external.read_bytes() == b"preserve"
    migration = work_dirs.allocate_run(
        "provider",
        repo_root=run.parent.parent,
        extra_manifest={
            "scope": {"site": "Trial", "server": "https://example.invalid", "kind": "project"},
            "assessment_scope": "catalogue",
        },
    ).root
    package = migration / "packages" / "shared"
    package.mkdir()
    (package / "package-manifest.json").write_text('{"kind":"datasource"}', encoding="utf-8")
    assert atlas_history.manage(_history_request(migration)) == {"error": "provider"}


def test_history_archives_but_does_not_delete_staged_links(history: tuple[Path, dict]) -> None:
    """Internal engine links must not relax the single-link deletion boundary."""
    run, _ = history
    original = run / "assets" / "book.twb"
    original.write_bytes(b"synthetic")
    mirror = run / "engine-input" / "u0001.twb"
    mirror.parent.mkdir()
    mirror.hardlink_to(original)
    request = _history_request(run)
    assert atlas_history.manage(request) == {"error": "unsafe"}
    assert atlas_history.manage(dict(request, action="archive")) == {"done": True}
    assert original.samefile(mirror)


def test_save_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A save binds all four fields and requires the prior revision on replacement."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    for change in (
        {"site": ""},
        {"site": "sales.eu"},
        {"site": "s" * 101},
        {"server": "https://example.invalid/path"},
        {"server": "https://name@example.invalid"},
        {"tokenName": "name\nEXTRA=override"},
        {"secret": ""},
        {"secret": "line\nbreak"},
        {"other": "unexpected"},
    ):
        assert assess_site.save_connection(FIELDS | change, None) == {"error": "invalid"}
    assert atlas_vault.load() is None
    saved = assess_site.save_connection(FIELDS, None)
    assert saved == assess_site.preview() and saved["saved"]
    assert FIELDS["secret"] not in json.dumps(saved) and "tokenName" not in saved
    assert not (tmp_path / ".env").exists()
    update = FIELDS | {"site": "elsewhere", "secret": "rotated-test"}
    assert assess_site.save_connection(update, None) == {"error": "changed"}
    assert assess_site.save_connection(update, saved["revision"])["site"] == "elsewhere"
    assert assess_site.save_connection(FIELDS, saved["revision"]) == {"error": "changed"}
    assert atlas_vault.load() == update
    assert assess_site.valid_target("https://server.example.invalid", "")


def test_unusable_saved_site_can_only_be_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An old record has no scan authority, but replacement still checks the confirmed revision."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    atlas_vault.store(FIELDS | {"site": "sales.eu"})
    prior = assess_site.preview()
    assert prior["error"] == "target" and "revision" not in prior
    with pytest.raises(assess_site.ConnectionChanged):
        assess_site.recovery_connection(prior["replacement"], "fixture")
    assert assess_site.save_connection(FIELDS, None) == {"error": "changed"}
    assert assess_site.save_connection(FIELDS, prior["replacement"])["saved"]


def test_vault_failure_never_creates_a_plaintext_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Return no original exception details or credential values to the panel."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(atlas_vault, "store", Mock(side_effect=OSError(FIELDS["secret"])))
    assert assess_site.save_connection(FIELDS, None) == {"error": "vault"}
    assert not any(item.stat().st_size for item in tmp_path.rglob("*") if item.is_file())


def test_vault_scan_ignores_legacy_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The front door and collector read the same saved connection, never mixed with checkout defaults."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    path = tmp_path / ".env"
    path.write_text(
        "TABLEAU_SERVER_URL=https://old.invalid\nTABLEAU_SITE=old\nTABLEAU_PAT_NAME=legacy\n", encoding="utf-8"
    )
    original = path.read_bytes()
    saved = assess_site.save_connection(FIELDS, None)
    keys = ("TABLEAU_SERVER_URL", "TABLEAU_SITE", "TABLEAU_PAT_NAME", "TABLEAU_PAT_SECRET")
    for key in (*keys, "TABLEAU_PAT_VALUE"):
        monkeypatch.delenv(key, raising=False)

    def launch(args: list[str], *, observer: Callable, diagnostic_env: bool) -> int:
        assert diagnostic_env and args[0] == "--assess-only" and FIELDS["secret"] not in str(args)
        neutral = Path(args[args.index("--env") + 1])
        assert neutral != path and not neutral.read_bytes()
        config, diagnostic = tableau_env.diagnose_env(neutral, explicit=True)
        assert diagnostic["status"] == "READY_TO_ATTEMPT"
        observer({"event": "configuration", **diagnostic})
        child = tableau_env.resolve_env(neutral, environ=tableau_env.engine_child_env(config))
        assert [child[key] for key in keys] == [FIELDS[k] for k in ("server", "site", "tokenName", "secret")]
        assert child["TABLEAU_PAT_VALUE"] == FIELDS["secret"]
        return 0

    monkeypatch.setattr(assess_site.start_migration, "main", launch)
    assert assess_site.assess(SESSION, saved["revision"], io.StringIO()) == 0
    assert not any(key in os.environ for key in keys)
    assert path.read_bytes() == original


def test_preview_refuses_an_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read legacy settings from a file shared with another path."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(assess_site.subprocess, "run", Mock(return_value=Mock(returncode=0)))
    original = tmp_path / "original"
    original.touch()
    (tmp_path / ".env").hardlink_to(original)
    assert assess_site.preview() == {"error": "unsafe"}


def test_preview_and_changed_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A preview cannot sign in or authorize a later change of site."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    launch = Mock()
    monkeypatch.setattr(assess_site.start_migration, "main", launch)
    monkeypatch.setattr(assess_site.subprocess, "run", Mock(return_value=Mock(returncode=0)))
    assert assess_site.preview() == {"error": "missing"}
    settings = tmp_path / ".env"
    values = (
        "TABLEAU_SERVER_URL=https://example.invalid\nTABLEAU_SITE=test\n"
        "TABLEAU_PAT_NAME=fixture-name\nTABLEAU_PAT_SECRET=fixture-only\n"
    )
    settings.write_text(values.replace("example.invalid", "example.invalid//"), encoding="utf-8")
    assert assess_site.preview() == {"error": "target"}
    settings.write_text(values, encoding="utf-8")
    preview = assess_site.preview()
    assert preview["site"] == "test" and "fixture" not in json.dumps(preview)
    settings.write_text(values.replace("SITE=test", "SITE=other"), encoding="utf-8")
    output = io.StringIO()
    assert assess_site.assess(SESSION, preview["revision"], output) == 1
    assert json.loads(output.getvalue()) == {"error": "changed"}
    launch.assert_not_called()


def test_only_assessment_front_door(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only allow assessment, emit safe progress and reject a second launch during collection."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(assess_site, "preview", lambda: {"revision": "current"})
    output = io.StringIO()

    def launch(args: list[str], *, observer: Callable, diagnostic_env: bool) -> int:
        assert args == ["--assess-only", "--env", str(tmp_path / ".env"), "--session-id", SESSION]
        assert diagnostic_env
        assert assess_site.assess(SESSION, "current", output) == 1
        assert assess_site.save_connection(FIELDS, None) == {"error": "locked"}
        observer({"event": "configuration", "private": "not for display"})
        observer({"event": "stage", "stage": "survey", "state": "ok", "artifact": "not for display"})
        return 3

    monkeypatch.setattr(assess_site.start_migration, "main", launch)
    assert assess_site.assess(SESSION, "current", output) == 3
    assert [json.loads(line) for line in output.getvalue().splitlines()] == [
        {"error": "locked"},
        {"stage": "survey", "state": "ok"},
    ]
    assert assess_site.save_connection(FIELDS, None)["saved"]


@pytest.fixture(name="plan_request")
def fixture_plan_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """No real connection, Git repository, or live front door."""
    monkeypatch.setattr(assess_site, "ROOT", tmp_path)
    monkeypatch.setattr(assess_site, "ignored", lambda _: True)
    monkeypatch.setattr(assess_site, "front_door", Mock(side_effect=AssertionError("unexpected migration")))
    monkeypatch.setattr(assess_site, "preview", lambda: {"revision": "private", "siteKey": "demo"})
    request = {
        "session": SESSION,
        "run": str(tmp_path / "_runs" / "001-site"),
        "site": "demo",
        "date": "2026-12-29",
        "ids": ["wb-1", "wb-2"],
    }
    snapshot = {
        "intent": "assessment",
        "assessment": {"assessment": "established"},
        "site_context": {"site_key": "demo", "assessment_scope": "site"},
        "planning": {"assessed_at": request["date"], "workbooks": [{"luid": "wb-1"}, {"luid": "wb-2"}]},
    }
    monkeypatch.setattr(atlas_plan.run_status, "build_status", Mock(return_value=(snapshot, 1)))
    saved = _plan_call(dict(request, action="save", revision=None))
    return dict(request, action="prepare", revision=saved["revision"])


def _plan_call(request: dict) -> dict:
    output = io.StringIO()
    atlas_plan.handle(request, output)
    return json.loads(output.getvalue())


def test_model_planning_is_separate_from_preparation(plan_request: dict) -> None:
    """A model-only selection persists without implicitly queuing any consumer or acting as a workbook."""
    saved = _plan_call(dict(plan_request, action="save", ids=[], sourceIds=["ds1"]))
    reopened = _plan_call(dict(plan_request, action="read"))
    assert reopened["sourceIds"] == ["ds1"] and reopened["ids"] == []
    prepare = dict(plan_request, ids=[], sourceIds=["ds1"], revision=saved["revision"])
    assert _plan_call(prepare) == {"error": "scope"}
    mixed = _plan_call(dict(prepare, action="save", ids=["wb-1", "wb-2"]))
    assert atlas_plan.selection(mixed, dict(prepare, ids=mixed["ids"])) == ["wb-1", "wb-2"]
    assert not atlas_plan.selection(mixed, dict(prepare, ids=mixed["ids"], sourceIds=[]))


def test_plan_reopens_and_refuses_stale_scope_and_other_sites(
    plan_request: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saved selections cannot authorize broader, reordered or stale requests."""
    read = dict(plan_request, action="read")
    assert _plan_call(read)["ids"] == ["wb-1", "wb-2"]
    assert not _plan_call(dict(read, date="2026-12-30"))["ids"]
    assert _plan_call(dict(plan_request, revision=None)) == {"error": "stale"}
    assert _plan_call(dict(plan_request, ids=["wb-2"])) == {"error": "scope"}
    plan_request["ids"] = ["wb-1"]
    plan_request["revision"] = _plan_call(dict(plan_request, action="save"))["revision"]
    monkeypatch.setattr(assess_site, "preview", lambda: {"revision": "private", "siteKey": "other"})
    assert _plan_call(plan_request) == {"error": "connection"}
    assert _plan_call(read)["revision"] == plan_request["revision"]


@pytest.mark.parametrize("code", [0, 3])
def test_plan_single_workbook_review(
    plan_request: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, code: int
) -> None:
    """Real lock and disk events, fake child stages. Never promote a nonzero exit."""
    calls = []
    plan_request["ids"] = ["wb-1"]
    plan_request["revision"] = _plan_call(dict(plan_request, action="save"))["revision"]

    def run(session: str, revision: str, scope: list[str], observe: Callable) -> int:
        assert session == SESSION and revision == "private"
        calls.append(scope)
        assert _plan_call(plan_request) == {"error": "locked"}
        assert _plan_call(dict(plan_request, action="read"))["running"]
        with pytest.raises(BlockingIOError), assess_site.operation_lock():
            pytest.fail("shared lock missing")
        folder = tmp_path / "_runs" / scope[1]
        (folder / "assessment").mkdir(parents=True)
        (folder / "bundle").mkdir()
        survey = {"workbooks": [{"luid": scope[1]}], "required_datasources": [{"luid": "source"}]}
        (folder / "assessment" / "estate_survey.json").write_text(json.dumps(survey), encoding="utf-8")
        report = {"workbooks": [{"model_translation_handoff": {"requests": [{"formula": "PRIVATE"}]}}]}
        (folder / "bundle" / "report.json").write_text(json.dumps(report), encoding="utf-8")
        observe({"event": "allocated", "run": str(folder)})
        for stage in ("preflight", "survey", "assessment", "harvest", "reference", "bundle"):
            observe({"event": "stage", "stage": stage, "state": "ok", "native_exit_code": 0})
        snapshot = {
            "site_context": {"site_key": "demo"},
            "units": [{"id": "U001", "kind": "workbook", "stage": "converted"}],
        }
        monkeypatch.setattr(atlas_plan.run_status, "build_status", Mock(return_value=(snapshot, 0)))
        return code

    monkeypatch.setattr(assess_site, "front_door", run)
    atlas_plan.handle(plan_request, io.StringIO())
    assert calls == [["--workbook", "wb-1"]]
    result = _plan_call(dict(plan_request, action="read"))
    assert not result["running"] and "PRIVATE" not in json.dumps(result)
    first = result["results"]["wb-1"]
    if code:
        assert first["state"] == "failed" and first["code"] == 3
    else:
        assert first["state"] == "prepared" and first["unit"] == "U001"
        assert first["translationRequests"] == first["requiredSources"] == 1


def test_plan_blocks_name_fallback_before_harvest(
    plan_request: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A now-missing LUID that matches a different workbook name cannot expand the plan."""

    def run(_session: str, _revision: str, _scope: list[str], observe: Callable) -> int:
        (tmp_path / "assessment").mkdir()
        (tmp_path / "assessment" / "estate_survey.json").write_text(
            '{"workbooks":[{"name":"wb-1","luid":"other"}]}', encoding="utf-8"
        )
        observe({"event": "allocated", "run": str(tmp_path)})
        observe({"event": "stage", "stage": "survey", "state": "ok", "native_exit_code": 0})
        pytest.fail("download would have started")

    monkeypatch.setattr(assess_site, "front_door", run)
    plan_request["ids"] = ["wb-1"]
    plan_request["revision"] = _plan_call(dict(plan_request, action="save"))["revision"]
    atlas_plan.handle(plan_request, io.StringIO())
    result = _plan_call(dict(plan_request, action="read"))
    assert result["results"]["wb-1"]["problem"] == "scope"
    assert not result["running"]


def test_plan_orphan_is_interrupted_not_replayed(plan_request: dict) -> None:
    """An unrelated assessment's operation lock cannot imply preparation is alive."""
    path = atlas_plan.plan_file(plan_request)
    plan = atlas_plan.read_plan(path)
    plan.update(running=True, batch=plan["ids"], results={"wb-1": {"state": "running"}})
    atlas_plan.store(path, plan)
    with assess_site.operation_lock():
        result = _plan_call(dict(plan_request, action="read"))
    assert not result["running"] and result["results"] == {"wb-1": {"state": "interrupted"}}
    assert _plan_call(plan_request) == {"error": "stale"}


def test_atlas_observes_provisional_and_staged_paths() -> None:
    """Staging writes twice to the same child pipe. The second check can reverse the first."""
    records = []
    command = [sys.executable, "-B", "run_estate.py"]
    writer = """
import json, os, sys
fd = int(sys.argv[1])
if os.name == 'nt':
    import msvcrt
    fd = msvcrt.open_osfhandle(fd, os.O_WRONLY)
with os.fdopen(fd, 'w', encoding='utf-8') as pipe:
    for verdict in ('PASS', 'OVER_CEILING'):
        print(json.dumps({'event': 'path_gate', 'verdict': verdict}), file=pipe, flush=True)
"""
    channel = assess_site.start_migration._path_gate_channel  # pylint: disable=protected-access
    with channel(command, records.append) as (args, options):
        subprocess.run([sys.executable, "-c", writer, args[args.index("-c") + 2]], check=True, timeout=15, **options)
    assert [record["verdict"] for record in records] == ["PASS", "OVER_CEILING"]


@pytest.mark.parametrize("review_code", [3, 8, 13])
def test_short_retry_is_automatic_and_bounded(
    plan_request: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_code: int
) -> None:
    """Only one retry of the same workbook; skip reports that need follow-up."""
    path = atlas_plan.plan_file(plan_request)
    plan = atlas_plan.read_plan(path)
    plan["results"]["wb-2"] = {"state": "failed", "stages": {"bundle": "failed"}, "bundleExit": review_code}
    atlas_plan.store(path, plan)
    target = tmp_path / "short"
    monkeypatch.setattr(atlas_plan, "needs_short_root", lambda _: False)
    monkeypatch.setattr(assess_site.start_migration, "SHORT_RUNS_PARENT", target)
    calls = []

    def over_limit(_session: str, _revision: str, scope: list[str], observe: Callable) -> int:
        calls.append(scope)
        assert len(calls) <= 2
        observe({"event": "allocated", "run": str(tmp_path / f"run-{len(calls)}")})
        observe({"event": "stage", "stage": "reference", "native_exit_code": 0, "state": "ok"})
        observe(
            {
                "event": "path_gate",
                "verdict": "OVER_CEILING",
                "measurements": {"file": {"length": 262, "ceiling": 259, "private": "omit"}},
            }
        )
        observe({"event": "stage", "stage": "bundle", "native_exit_code": 10, "state": "failed"})
        return 1

    monkeypatch.setattr(assess_site, "front_door", over_limit)
    atlas_plan.handle(dict(plan_request, revision=plan["revision"], parent="untrusted"), io.StringIO())
    assert calls == [["--workbook", "wb-1"], ["--workbook", "wb-1", "--runs-parent", str(target)]]
    saved = atlas_plan.read_plan(path)
    row = saved["results"]["wb-1"]
    assert row["previousRuns"] == [str(tmp_path / "run-1")]
    assert row["pathLimits"] == {"file": {"length": 262, "ceiling": 259}}
    assert row["state"] == "failed" and not atlas_plan.selection(saved, plan_request)


def test_plan_projects_long_checkout_before_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Known overruns go straight to the short root, unlike an unknown path verdict."""
    monkeypatch.setattr(assess_site.start_migration, "SHORT_RUNS_PARENT", tmp_path / "short")
    monkeypatch.setattr(assess_site, "ROOT", tmp_path / ("long-" * 25))
    assert atlas_plan.queued("wb-1", {})["short"]
    row = {"stages": {}}
    atlas_plan.record_stage(row, {"event": "stage", "stage": "bundle", "native_exit_code": 10, "state": "failed"})
    assert row["problem"] == "unknownPath"


@pytest.mark.skipif(os.name != "nt", reason="Windows console inheritance")
def test_atlas_worker_descendants_inherit_hidden_console(tmp_path: Path) -> None:
    """Exercise the real launcher, a fake panel worker and its own subprocess without Tableau."""
    launcher = shutil.copyfile(Path(atlas_plan.__file__).with_name("atlas_worker.py"), tmp_path / "atlas_worker.py")
    probe = """
import ctypes, json, subprocess, sys
window = ctypes.windll.kernel32.GetConsoleWindow()
assert window and not ctypes.windll.user32.IsWindowVisible(window)
if len(sys.argv) > 1:
    print(window)
else:
    child = subprocess.check_output([sys.executable, __file__, "stage"], text=True)
    print(json.dumps([sys.stdin.read(), window, int(child)]))
"""
    (tmp_path / "atlas_plan.py").write_text(probe, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(launcher), "plan"],
        input="fixture",
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
        creationflags=subprocess.DETACHED_PROCESS,
    )
    message, worker, stage = json.loads(result.stdout)
    assert message == "fixture" and worker == stage
