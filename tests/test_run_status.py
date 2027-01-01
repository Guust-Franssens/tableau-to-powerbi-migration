"""Boundary -> producer-shaped reader -> normalized rendering -> exit controls for run_status."""

from __future__ import annotations

# pylint: disable=missing-function-docstring,protected-access

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "run_status.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import run_status as rs  # noqa: E402  # pylint: disable=wrong-import-position
import assessment_report  # noqa: E402  # pylint: disable=wrong-import-position
import assess_estate  # noqa: E402  # pylint: disable=wrong-import-position
import stamp_tableau_provenance as prov  # noqa: E402  # pylint: disable=wrong-import-position
import unit_ids  # noqa: E402  # pylint: disable=wrong-import-position
from bundle_corpus import is_reparse_entry  # noqa: E402  # pylint: disable=wrong-import-position


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _run(tmp_path: Path, name: str = "001-estate") -> Path:
    run = tmp_path / "_runs" / name
    for subdir in ("assessment", "assets", "bundle", "oracle", "packages", "scratch"):
        (run / subdir).mkdir(parents=True, exist_ok=True)
    _write_json(
        run / "run.json",
        {
            "run": 1,
            "unit_key": "estate",
            "status": "active",
            "allocated_dir_name": name,
            "allocated_abs_path": str(run),
        },
    )
    return run


def _assessment_run(
    tmp_path: Path,
    *,
    name: str = "001-estate",
    outcome: str = "unavailable",
    degraded: bool = False,
    collector: bool = True,
) -> Path:
    run = _run(tmp_path, name)
    record = json.loads((run / "run.json").read_text(encoding="utf-8"))
    record["run"] = int(name.split("-", 1)[0])
    record["unit_key"] = name.split("-", 1)[1]
    record["intent"] = "assessment"
    _write_json(run / "run.json", record)
    root = run / "assessment"
    survey = {
        "degraded": False,
        "workbooks": [{"luid": "workbook-1", "name": "Book"}],
        "required_datasources": [],
        "summary": {"workbooks_total": 1, "degraded": False},
    }
    _write_json(root / "estate_survey.json", survey)
    assessed = {
        "luid": "workbook-1",
        "name": "Book",
        "rank": 1,
        "cumulative_share": 1.0,
        "tier": "High",
        "tier_reason": "synthetic usage",
        "complexity": 0.0 if degraded else 1.0,
        "views_lifetime": 1,
    }
    assessment = {
        "workbooks": [assessed],
        "listing_errors": [{"listing": "structure", "severity": "primary", "status": 503}] if degraded else [],
        "degraded": degraded,
        "degraded_primary": degraded,
        "iam_hard_cases": [],
        "datasource_hazards": {},
        "summary": {"workbooks_total": 1, "degraded": degraded, "degraded_primary": degraded},
    }
    _write_json(root / "assessment.json", assessment)
    connection = sqlite3.connect(root / "estate.db")
    connection.executescript(assess_estate.SCHEMA)
    connection.execute(
        "INSERT INTO workbook (luid, name, project_luid, complexity, complexity_understated, "
        "views_lifetime, view_count, rank, cumulative_share, tier, tier_reason) "
        "VALUES ('workbook-1', 'Book', '', ?, 0, 1, 1, 1, 1.0, 'High', 'synthetic usage')",
        (assessed["complexity"],),
    )
    connection.execute(
        "INSERT INTO assessment_run VALUES ('2026-10-01T10:00:00Z', ?, ?, 1, ?)",
        (int(degraded), int(degraded), int(degraded)),
    )
    connection.execute("INSERT INTO permission_collection VALUES (0)")
    if degraded:
        connection.execute("INSERT INTO listing_error (listing, severity, status) VALUES ('structure', 'primary', 503)")
    connection.commit()
    connection.close()
    if collector:
        reason = "datasource_not_found" if outcome == "unavailable" else "transport_failure"
        _write_json(
            root / "admin_insights.json",
            {
                "schema": "admin-insights-aggregate/1",
                "outcome": outcome,
                "reason": None if outcome == "available" else reason,
                "datasource_luid": None,
                "window": {"first_day": None, "last_day": None},
                "rows": [],
                "unmapped_events": 0,
            },
        )
    assert assessment_report.main(["--run", str(root)]) == 0
    return run


def _report(run: Path, workbooks: tuple[str, ...] = ("Book",), datasources: tuple[str, ...] = ()) -> dict:
    report = {
        "workbooks": [{"name": name} for name in workbooks],
        "datasources": [{"name": name} for name in datasources],
    }
    _write_json(run / "bundle" / "report.json", report)
    return report


def _package(root: Path, unit: str = "Book", kind: str = "workbook", **updates: object) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("synthetic package\n", encoding="utf-8")
    manifest = {
        "unit": unit,
        "kind": kind,
        "construction_status": "ASSEMBLED",
        "self_contained": False,
        "has_engine_working_copy": False,
        "model_binding": {"kind": "no_report", "path": None, "resolves_in_package": True},
        "data_sources": {"binding": {"state": "unbound"}},
        "oracle": {"objects": [], "omissions": [], "route": None, "reason": "no oracle capture supplied"},
        "dispatch_readiness": {"availability": "UNAVAILABLE", "status": "NOT_EVALUATED"},
        "contents": {"files": {"README.md": hashlib.sha256((root / "README.md").read_bytes()).hexdigest()}},
    }
    manifest.update(updates)
    _write_json(root / "package-manifest.json", manifest)
    return manifest


def _invoke(
    run: Path | str, *extra: str, env: dict[str, str] | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """The documented command. With `cwd`, the documented absolute `<toolkit>\\scripts` spelling."""
    script = str(SCRIPT) if cwd is not None else str(Path("scripts") / "run_status.py")
    return subprocess.run(
        [sys.executable, "-B", script, "--run", str(run), *extra],
        cwd=cwd or REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
        env=env,
    )


def _human_payload(text: str) -> dict:
    """Decode every displayed record, not selected substrings; counts independently check multiplicity."""
    lines = text.splitlines()
    assert lines.pop(0) == "RUN STATUS: DIAGNOSTIC ONLY (NOT readiness)"
    payload: dict[str, Any] = {}
    counts: dict[str, int] = {}
    key = ""
    for line in lines:
        if line.startswith("    path: "):
            shown = line.removeprefix("    path: ")
            record = payload["locations"][-1]
            assert "path" not in record, "each displayed location carries exactly one native path line"
            record["path"] = None if shown == rs.PATH_WITHHELD else shown
            continue
        if line.startswith("  "):
            payload[key].append(json.loads(line))
            continue
        key, value = line.split(": ", 1)
        key = "next_action" if key == "NEXT ACTION" else key
        key = "locations" if key == "LOCATIONS" else key
        assert payload or key == "locations", "the Locations block is displayed first"
        parsed = json.loads(value)
        if key in {"locations", "units", "unscoped_packages", "recorded_phases", "recorded_failures", "findings"}:
            counts[key] = parsed
            payload[key] = []
        else:
            payload[key] = parsed
    assert all(len(payload[key]) == count for key, count in counts.items())
    return payload


def _both(run: Path | str, expected: int) -> dict:
    machine = _invoke(run, "--json")
    human = _invoke(run)
    assert machine.returncode == expected, machine.stderr + machine.stdout
    assert human.returncode == expected, human.stderr + human.stdout
    payload = json.loads(machine.stdout)
    assert _human_payload(human.stdout) == payload
    assert payload["current_certification"] == "NOT_CHECKED"
    return payload


def test_assessable_mixed_inventory_and_real_cli_are_read_only(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run, datasources=("SharedData",))
    (run / "bundle" / "pbip" / "Book").mkdir(parents=True)
    (run / "bundle" / "pbip" / "PbipOnly").mkdir()
    _write_json(run / "bundle" / "handover" / "Book.json", {"workbook": {"name": "Book"}})
    _package(run / "packages" / "Book")
    _package(run / "packages" / "Recovered", "Recovered")
    _write_json(
        run / "bundle" / "source-provenance.json",
        {
            "phase": {"status": "failed", "errors": [{"code": "collect-inputs-failed", "operation": "collect-inputs"}]},
        },
    )
    before = _hash_tree(run)

    payload = _both(run, 0)

    assert before == _hash_tree(run)
    assert payload["inventory_scope"] == "established"
    assert {(unit["kind"], unit["unit"]) for unit in payload["units"]} == {
        ("workbook", "Book"),
        ("datasource", "SharedData"),
        ("unknown", "PbipOnly"),
    }
    book = next(unit for unit in payload["units"] if unit["unit"] == "Book")
    assert book["generated_working_copy"] == "present"
    assert book["handover"] == "present"
    assert len(book["occurrences"]) == 2
    assert [package["unit"] for package in payload["unscoped_packages"]] == ["Recovered"]
    assert payload["recorded_failures"][0]["last_observed"]["errors"] == [
        {"code": "collect-inputs-failed", "operation": "collect-inputs"},
    ]
    assert payload["next_action"]["headline"].startswith("Inspect the recorded failed phase")
    assert payload["next_action"]["affected_units"] == ["Book", "PbipOnly", "Recovered", "SharedData"]


def test_workspace_only_reads_reviews_for_uniquely_associated_packages(tmp_path: Path, monkeypatch) -> None:
    import iteration_receipt  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    _package(run / "packages" / "Recovered", "Recovered")
    seen = []

    def review(package: Path) -> dict:
        seen.append(package)
        return {"state": "pending"}

    monkeypatch.setattr(iteration_receipt, "recorded_review", review)
    assert "reviews" not in rs.build_status(run)[0]
    result, _ = rs.build_status(run, workspace=True)
    assert seen == [run / "packages" / "Book"]
    assert result["reviews"] == {"packages/Book": {"state": "pending"}}
    assert result["units"][0]["current_certification"] == "NOT_CHECKED"


def test_assessment_intent_reports_not_requested_and_unavailable_disclosure(tmp_path: Path) -> None:
    run = _assessment_run(tmp_path, outcome="unavailable")

    before = _hash_tree(run)
    status, code = rs.build_status(run)

    assert code == 0
    assert status["intent"] == "assessment"
    assert status["inventory_scope"] == "not_requested"
    assert set(status["not_requested"].values()) == {"not_requested"}
    assert status["canonical_subdirs"]["assets"] == "present"
    assert status["assessment"] == {
        "assessment": "established",
        "assessment_reason": None,
        "admin_insights": "unavailable",
        "admin_insights_reason": "datasource_not_found",
        "report": "current",
        "report_reason": None,
    }
    human = rs.render_human(status)
    assert "Intent: assessment" in human
    assert "Not requested:" in human
    assert "Assessment: established (None)" in human
    assert "Admin Insights: unavailable (datasource_not_found)" in human
    assert "Report: current (None)" in human
    assert "Review the HTML assessment and choose scope" in human
    assert _hash_tree(run) == before


def test_assessment_cannot_establish_missing_collector_and_degradation_findings(tmp_path: Path) -> None:
    cannot = _assessment_run(tmp_path, name="001-cannot", outcome="cannot_establish")
    status, code = rs.build_status(cannot)
    assert code == 1
    assert status["assessment"]["admin_insights"] == "cannot_establish"
    assert any(row["reason"] == "admin_insights_cannot_establish" for row in status["findings"])

    missing = _assessment_run(tmp_path, name="002-missing", collector=False)
    status, code = rs.build_status(missing)
    assert code == 1
    assert status["assessment"]["admin_insights"] == "not_collected"
    assert any(row["reason"] == "evidence_missing" for row in status["findings"])

    degraded = _assessment_run(tmp_path, name="003-degraded", degraded=True, collector=False)
    status, code = rs.build_status(degraded)
    assert code == 1
    assert status["assessment"]["assessment"] == "degraded_primary"
    assert [row["reason"] for row in status["findings"]] == ["assessment_degraded_primary"]


@pytest.mark.parametrize("requested,expected", [(False, 0), (True, 1), ("false", 1)])
def test_assessment_export_is_optional_only_when_explicitly_disabled(tmp_path: Path, requested, expected) -> None:
    run = _assessment_run(tmp_path)
    manifest = run / "run.json"
    _write_json(manifest, {**json.loads(manifest.read_text(encoding="utf-8")), "assessment_html": requested})
    (run / "assessment" / "assessment-report.html").unlink()
    before = _hash_tree(run)
    status, code = rs.build_status(run, workspace=True)
    assert code == expected
    assert status["assessment"]["report"] == ("missing" if expected else "not_requested")
    assert status["planning"]["workbooks"][0]["luid"] == "workbook-1"
    assert status["planning"]["sparse"] and status["planning"]["events"] is None
    assert "planning" not in rs.build_status(run)[0]
    assert _hash_tree(run) == before
    (run / "assessment" / "estate.db").unlink()
    status, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in status


@pytest.mark.parametrize(
    "filename,mutation",
    [
        ("assessment.json", {"iam_hard_cases": [None]}),
        ("admin_insights.json", {"outcome": []}),
        ("admin_insights.json", {"reason": {}}),
    ],
)
def test_workspace_refuses_invalid_planning_data(tmp_path: Path, filename: str, mutation: dict) -> None:
    run = _assessment_run(tmp_path)
    path = run / "assessment" / filename
    _write_json(path, {**json.loads(path.read_text(encoding="utf-8")), **mutation})
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result
    assert result["assessment"]["assessment"] == "unrecognized"


def _record_scope(run: Path, scope: object, **metadata: Any) -> None:
    path = run / "run.json"
    _write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "scope": scope, **metadata})


def test_workspace_site_context_is_private_and_scoped_to_the_admitted_run(tmp_path: Path) -> None:
    run = _assessment_run(tmp_path)
    _record_scope(
        run,
        {"kind": "site", "site": "Team-01", "server": "https://BI.example:443/", "display": "Team-01"},
        assessment_scope="site",
        front_door={"env": "private.env"},
        attribution={"driver": "operator", "user": "private-user"},
    )
    before = _hash_tree(run)
    result = _invoke(run, "--json", "--workspace")
    assert result.returncode == 0, result.stderr
    context = json.loads(result.stdout)["site_context"]
    key = context["site_key"]
    assert isinstance(key, str) and key
    assert context == {"site": "Team-01", "site_key": key, "assessment_scope": "site"}
    assert not any(value in result.stdout.lower() for value in ("bi.example", "private.env", "private-user"))
    for args in ((), ("--json",)):
        ordinary = _invoke(run, *args)
        assert ordinary.returncode == 0
        assert not any(value in ordinary.stdout for value in ('"site_context":', "Team-01", key, '"project_tree":'))
    assert _hash_tree(run) == before
    moved = run.rename(run.with_name("002-other"))
    status, code = rs.build_status(moved, workspace=True)
    assert code == 1 and "site_context" not in status


def test_workspace_catalogue_uses_origin_and_exact_site_not_selection_or_display(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)

    def context(server: str, site: str) -> dict:
        _record_scope(
            run,
            {
                "kind": "workbook",
                "site": site,
                "server": server,
                "display": "Book",
                "selection": {"project": None, "workbook": "Book"},
            },
            assessment_scope="catalogue",
        )
        result, code = rs.build_status(run, workspace=True)
        assert code == 0 and "planning" not in result
        return result["site_context"]

    origin = "https://bi.example"
    expected = context(origin, "Team")
    assert expected["site"] == "Team" and expected["assessment_scope"] == "catalogue"
    assert expected == context("HTTPS://BI.EXAMPLE:443/", "Team")
    assessment = _assessment_run(tmp_path / "other")
    _record_scope(assessment, {"site": "Team", "server": origin, "kind": "site"}, assessment_scope="site")
    assert rs.build_status(assessment, workspace=True)[0]["site_context"]["site_key"] == expected["site_key"]
    default = context(origin, "")
    assert default["site"] == "Default"
    keys = [
        expected["site_key"],
        default["site_key"],
        context(origin, "Default")["site_key"],
        context(origin, "team")["site_key"],
        context(origin, "Renamed")["site_key"],
        context("https://other.example", "Team")["site_key"],
        context("https://bi.example:8443", "Team")["site_key"],
        context("http://bi.example", "Team")["site_key"],
    ]
    assert all(keys) and len(set(keys)) == len(keys)


@pytest.mark.parametrize(
    "scope,display",
    [
        (None, None),
        ({"server": "https://bi.example", "display": "Named"}, None),
        ({"site": "Team"}, "Team"),
        ({"site": {"name": "private"}}, None),
        ({"site": "who@example.org", "server": "https://bi.example"}, None),
        ({"site": "private.env", "server": "https://bi.example"}, None),
        ({"site": "ghp_synthetic", "server": "https://bi.example"}, None),
        ({"site": "folder\\private", "server": "https://bi.example"}, None),
        ({"site": "Team\n", "server": "https://bi.example"}, None),
        ({"site": "Team", "server": "https://user:private@bi.example"}, "Team"),
        ({"site": "Team", "server": "https://bi.example/?token=private"}, "Team"),
        ({"site": "Team", "server": "https://bi.example/path"}, "Team"),
        ({"site": "Team", "server": "https://bi.example:65536"}, "Team"),
        ({"site": "Team", "server": ["https://bi.example"]}, "Team"),
    ],
)
def test_workspace_never_infers_site_identity_from_partial_or_unsafe_scope(
    tmp_path: Path, scope: object, display: str | None
) -> None:
    run = _run(tmp_path)
    _report(run)
    _record_scope(run, scope)
    result, code = rs.build_status(run, workspace=True)
    assert code == 0
    assert result["site_context"] == {"site": display, "site_key": None, "assessment_scope": "unknown"}


def test_workspace_historical_assessment_keeps_validated_plan_without_guessing_site(tmp_path: Path) -> None:
    run = _assessment_run(tmp_path)
    result, code = rs.build_status(run, workspace=True)
    assert code == 0 and result["planning"]["workbooks"]
    assert result["site_context"] == {"site": None, "site_key": None, "assessment_scope": "unknown"}
    assert result["planning"]["projects"] == 0 and result["planning"]["project_tree"] == []


@pytest.mark.parametrize(
    "scope,mode",
    [
        ({"kind": "site"}, "catalogue"),
        ({"kind": "site"}, []),
        ({"kind": "workbook"}, "site"),
        ({"kind": "site", "selection": {"project": "Finance"}}, "site"),
    ],
)
def test_workspace_conflicting_assessment_scope_withholds_planning(tmp_path: Path, scope: dict, mode: object) -> None:
    run = _assessment_run(tmp_path)
    _record_scope(run, scope, assessment_scope=mode)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result
    assert result["site_context"]["assessment_scope"] == "unknown"
    assert result["findings"][0]["reason"] == "invalid_assessment_scope"


def _planning_run(tmp_path: Path, *, ambiguous: bool = False) -> Path:
    run = _assessment_run(tmp_path)
    manifest = run / "run.json"
    _write_json(manifest, {**json.loads(manifest.read_text(encoding="utf-8")), "assessment_html": False})
    root = run / "assessment"
    survey = json.loads((root / "estate_survey.json").read_text(encoding="utf-8"))
    dependencies = [{"datasource_name": "Shared", "luid": "ds-1", "status": "resolved"}]
    if ambiguous:
        dependencies.append(
            {"datasource_name": "Shared", "luid": "", "status": "ambiguous", "candidates": [{"luid": "ds-2"}]}
        )
    survey["workbooks"][0]["published_dependencies"] = dependencies
    _write_json(root / "estate_survey.json", survey)
    assessment = json.loads((root / "assessment.json").read_text(encoding="utf-8"))
    assessment["workbooks"][0].update(
        project="Finance",
        project_luid="p1",
        complexity_understated=1,
        sheets=1,
        subscriptions=0,
        alerts=0,
        custom_views=2,
    )
    _, assessment["dependencies"] = assess_estate._parse_dependencies(survey)
    _write_json(root / "assessment.json", assessment)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute(
            "UPDATE workbook SET project='Finance', project_luid='p1', complexity_understated=1, "
            "sheets=1, subscriptions=0, alerts=0, custom_views=2"
        )
        connection.execute("INSERT INTO project (luid, name, content_permissions) VALUES ('p1', 'Finance', 'Locked')")
        connection.executemany("INSERT INTO datasource (luid, name) VALUES (?, 'Shared')", [("ds-1",), ("ds-2",)])
        connection.executemany(
            "INSERT INTO dependency VALUES "
            "(:workbook_name, :workbook_luid, :datasource_name, :datasource_luid, :source)",
            assessment["dependencies"],
        )
    return run


def test_workspace_keeps_nested_duplicate_and_unmatched_project_links(tmp_path: Path) -> None:
    run = _planning_run(tmp_path)
    with sqlite3.connect(run / "assessment" / "estate.db") as connection:
        connection.executemany(
            "INSERT INTO project (luid, name, parent_luid) VALUES (?, ?, ?)",
            [("p2", "Finance", "p1"), ("p3", "Sales", "p2"), ("p4", "Detached", "absent"), ("p5", "Loop", "p5")],
        )
        connection.execute("UPDATE datasource SET project='Finance', project_luid='p2' WHERE luid='ds-1'")
        connection.execute("UPDATE datasource SET project='Finance', project_luid='absent' WHERE luid='ds-2'")
        connection.execute("INSERT INTO datasource (luid, name, project) VALUES ('ds-3', 'Shared', 'Finance')")
    result, code = rs.build_status(run, workspace=True)
    assert code == 0
    plan = result["planning"]
    assert plan["projects"] == 5
    assert plan["project_tree"] == [
        {"luid": "p1", "name": "Finance", "parent_luid": None},
        {"luid": "p2", "name": "Finance", "parent_luid": "p1"},
        {"luid": "p3", "name": "Sales", "parent_luid": "p2"},
        {"luid": "p4", "name": "Detached", "parent_luid": "absent"},
        {"luid": "p5", "name": "Loop", "parent_luid": "p5"},
    ]
    assert plan["workbooks"][0]["project_luid"] == "p1"
    assert {row["luid"]: row["project_luid"] for row in plan["datasources"]} == {
        "ds-1": "p2",
        "ds-2": "absent",
        "ds-3": None,
    }


def test_workspace_withholds_private_project_labels_without_losing_links(tmp_path: Path) -> None:
    run = _planning_run(tmp_path)
    labels = (
        "analyst@example.invalid",
        "bi.example",
        "https://host",
        "token=synthetic",
        "C:\\private.env",
        "bi-internal:8443",
        "[2001:db8::12]:8443",
        "analyst%40example%2Einvalid",
        "Bearer synthetic",
    )
    with sqlite3.connect(run / "assessment" / "estate.db") as connection:
        connection.executemany(
            "INSERT INTO project (luid, name, parent_luid) VALUES (?, ?, 'p1')",
            [(f"q{i}", label) for i, label in enumerate(labels)],
        )
    status, code = rs.build_status(run, workspace=True)
    assert code == 0
    assert status["planning"]["project_tree"][1:] == [
        {"luid": f"q{i}", "name": None, "parent_luid": "p1"} for i in range(len(labels))
    ]
    assert not any(label in json.dumps(status) for label in labels)


def test_workspace_withholds_the_same_project_label_across_all_references(tmp_path: Path) -> None:
    root = _planning_run(tmp_path, ambiguous=True) / "assessment"
    label = "analyst@example.invalid"
    assessment = json.loads((root / "assessment.json").read_bytes())
    assessment["workbooks"][0]["project"] = label
    _write_json(root / "assessment.json", assessment)
    survey = json.loads((root / "estate_survey.json").read_bytes())
    survey["workbooks"][0]["published_dependencies"][1]["candidates"][0]["project"] = label
    _write_json(root / "estate_survey.json", survey)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute("UPDATE project SET name=?", (label,))
        connection.execute("UPDATE workbook SET project=?", (label,))
    result, code = rs.build_status(root.parent, workspace=True)
    assert code == 1 and result["assessment"]["assessment_reason"] == "lineage_incomplete"
    assert label not in json.dumps(result)
    plan = result["planning"]
    assert plan["project_tree"] == [{"luid": "p1", "name": None, "parent_luid": None}]
    assert plan["locked_projects"] == [None]
    assert plan["workbooks"][0]["project"] is None and plan["workbooks"][0]["project_luid"] == "p1"
    assert plan["ambiguous_references"][0]["candidates"] == [{"luid": "ds-2", "project": None}]


def test_workspace_project_and_site_identity_are_independent_of_process_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _planning_run(tmp_path)
    _record_scope(run, {"server": "https://bi.example", "site": "Team-1234"}, assessment_scope="site")
    with sqlite3.connect(run / "assessment" / "estate.db") as connection:
        connection.execute("INSERT INTO project (luid, name) VALUES ('project-1234', 'Group 1234 & Partners')")
    expected, code = rs.build_status(run, workspace=True)
    assert code == 0 and expected["site_context"]["site_key"]
    assert expected["planning"]["project_tree"][-1]["name"] == "Group 1234 & Partners"
    monkeypatch.setenv("UNRELATED_PASSWORD", "1234")
    assert rs.build_status(run, workspace=True) == (expected, 0)


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE datasource SET project_luid=x'ff'",
        "UPDATE project SET parent_luid=x'ff'",
        "UPDATE datasource SET project_luid='https://bi.example'",
        "UPDATE workbook SET project_luid='https://bi.example'",
        "UPDATE project SET parent_luid='analyst@example.invalid'",
        "UPDATE project SET luid='private.env'",
    ],
)
def test_workspace_link_validation_does_not_change_ordinary_status(tmp_path: Path, mutation: str) -> None:
    run = _planning_run(tmp_path)
    # Historical JSON can omit the link, so only SQLite can establish it.
    path = run / "assessment" / "assessment.json"
    assessment = json.loads(path.read_bytes())
    assessment["workbooks"][0].pop("project_luid")
    _write_json(path, assessment)
    before, code = rs.build_status(run)
    assert code == 0
    with sqlite3.connect(run / "assessment" / "estate.db") as connection:
        connection.execute(mutation)
    assert rs.build_status(run) == (before, 0)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result
    assert result["assessment"]["assessment"] == "unrecognized"


def test_empty_omissions_do_not_disqualify_a_full_assessment(tmp_path: Path) -> None:
    run = _planning_run(tmp_path)
    path = run / "assessment" / "assessment.json"
    _write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "omitted": []})
    assert rs.build_status(run)[1] == 0
    result, code = rs.build_status(run, workspace=True)
    assert code == 0 and result["planning"]["project_tree"]


@pytest.mark.parametrize("marker", [{"coverage": "catalogue"}, {"omitted": ["usage", "iam"]}])
def test_workspace_catalogue_evidence_cannot_supply_planning_even_with_scores(tmp_path: Path, marker: dict) -> None:
    run = _planning_run(tmp_path)
    path = run / "assessment" / "assessment.json"
    _write_json(path, {**json.loads(path.read_text(encoding="utf-8")), **marker})
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result
    assert result["assessment"]["assessment"] == "unrecognized"


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE workbook SET name='Other'",
        "UPDATE workbook SET project='Other'",
        "UPDATE workbook SET project_luid='p2'",
        "UPDATE workbook SET complexity_understated=0",
        "UPDATE workbook SET sheets=2",
        "UPDATE workbook SET subscriptions=1",
        "UPDATE workbook SET project=x'ff'",
        "UPDATE workbook SET lods=-1",
        "UPDATE datasource SET name=x'ff'",
        "UPDATE project SET name=x'ff'",
        "UPDATE assessment_run SET assessed_at=x'ff'",
        "UPDATE dependency SET datasource_luid='ds-2' WHERE datasource_luid='ds-1'",
        "UPDATE dependency SET source='sqlproxy/ambiguous' WHERE datasource_luid='ds-1'",
        "UPDATE dependency SET source='embedded' WHERE datasource_luid='ds-1'",
        "UPDATE datasource SET luid='ds-3' WHERE luid='ds-1'",
        "DELETE FROM dependency WHERE datasource_luid=''",
    ],
)
def test_workspace_rejects_corrupt_planning_projection(tmp_path: Path, mutation: str) -> None:
    run = _planning_run(tmp_path, ambiguous=True)
    with sqlite3.connect(run / "assessment" / "estate.db") as connection:
        connection.execute(mutation)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result
    assert result["assessment"]["assessment"] == "unrecognized"
    json.dumps(result, allow_nan=False)


def test_workspace_checks_survey_project_when_older_assessment_omits_it(tmp_path: Path) -> None:
    run = _planning_run(tmp_path)
    root = run / "assessment"
    assessment = json.loads((root / "assessment.json").read_text(encoding="utf-8"))
    survey = json.loads((root / "estate_survey.json").read_text(encoding="utf-8"))
    for field in ("project", "project_luid"):
        survey["workbooks"][0][field] = assessment["workbooks"][0].pop(field)
    _write_json(root / "assessment.json", assessment)
    _write_json(root / "estate_survey.json", survey)
    assert rs.build_status(run, workspace=True)[1] == 0
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute("UPDATE workbook SET project_luid='p2'")
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result


@pytest.mark.parametrize("declaration", ["absent", "legacy", "addressed"])
def test_workspace_keeps_same_name_lineage_candidates_out_of_confirmed_edges(tmp_path: Path, declaration: str) -> None:
    run = _planning_run(tmp_path, ambiguous=True)
    path = run / "assessment" / "estate_survey.json"
    survey = json.loads(path.read_text(encoding="utf-8"))
    reference = survey["workbooks"][0]["published_dependencies"][1]
    reference["candidates"] = [
        {"luid": "ds-2", "project": "A", "owner": "not for display"},
        {"luid": "ds-3", "project": "A"},
        {"luid": "ds-3", "project": "A"},
    ]
    if declaration != "absent":
        row = {"workbook": "Book", **reference, "candidates": [{"luid": "ds-3"}, {"luid": "ds-2"}]}
        if declaration == "addressed":
            row.update(parent_workbook_luid="workbook-1", dependency_ordinal=1)
        survey["unresolved_dependencies"] = [row]
        survey["summary"]["unresolved_dependencies"] = 1
    _write_json(path, survey)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and result["assessment"]["assessment_reason"] == "lineage_incomplete"
    assert [finding["reason"] for finding in result["findings"]] == ["lineage_incomplete"]
    assert assessment_report.main(["--run", str(path.parent)]) == 0
    assert "INCOMPLETE lineage" in (path.parent / "assessment-report.html").read_text(encoding="utf-8")
    plan = result["planning"]
    assert plan["ambiguous_references"] == [
        {
            "workbook": "workbook-1",
            "name": "Shared",
            "candidates": [{"luid": "ds-2", "project": "A"}, {"luid": "ds-3", "project": "A"}],
        }
    ]
    assert plan["unresolved"] == 1
    assert [source["consumers"] for source in plan["datasources"]] == [["workbook-1"], []]
    if declaration != "absent":
        row["candidates"][0]["luid"] = "ds-4"
        _write_json(path, survey)
        result, code = rs.build_status(run, workspace=True)
        assert code == 1 and "planning" not in result
        assert result["assessment"]["assessment_reason"] == "survey_unrecognized"


@pytest.mark.parametrize("mutation", ["extra", "missing", "status", "summary", "declared"])
def test_workspace_reconciles_survey_ambiguity_with_recorded_rows(tmp_path: Path, mutation: str) -> None:
    run = _planning_run(tmp_path, ambiguous=True)
    path = run / "assessment" / "estate_survey.json"
    survey = json.loads(path.read_bytes())
    deps = survey["workbooks"][0]["published_dependencies"]
    if mutation == "extra":
        deps.append(deps[1])
    elif mutation == "missing":
        deps.pop()
    elif mutation == "status":
        deps[1]["status"] = "not_found"
    elif mutation == "summary":
        survey["summary"]["unresolved_dependencies"] = 0
    else:
        survey["unresolved_dependencies"] = []
    _write_json(path, survey)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result


def test_workspace_checks_candidates_even_with_an_unrelated_legacy_workbook(tmp_path: Path) -> None:
    from test_assessment_report import _write_full  # pylint: disable=import-outside-toplevel

    root = _write_full(tmp_path / "assessment")
    path = root / "estate_survey.json"
    survey = json.loads(path.read_bytes())
    del survey["workbooks"][-1]["published_dependencies"]
    reference = {"datasource_name": "Shared", "status": "ambiguous", "candidates": [{"luid": "ds-2"}]}
    survey["workbooks"][0]["published_dependencies"].append(reference)
    survey["unresolved_dependencies"] = [{"workbook": "Book A", **reference}]
    _write_json(path, survey)
    assert assessment_report.evidence_state(root, workspace=True)["planning"]["unresolved"] == 1
    survey["unresolved_dependencies"][0]["candidates"] = [{"luid": "ds-3"}]
    _write_json(path, survey)
    state = assessment_report.evidence_state(root, workspace=True)
    assert "planning" not in state and state["assessment_reason"] == "survey_unrecognized"


@pytest.mark.parametrize("gap", ["none", "summary", "endpoint"])
def test_workspace_legacy_lineage_without_per_book_dependencies(tmp_path: Path, gap: str) -> None:
    run = _assessment_run(tmp_path)
    root = run / "assessment"
    path = root / "estate_survey.json"
    survey = json.loads(path.read_bytes())
    survey["summary"]["unresolved_dependencies"] = int(gap == "summary")
    _write_json(path, survey)
    if gap == "endpoint":
        with sqlite3.connect(root / "estate.db") as connection:
            connection.execute("INSERT INTO dependency VALUES ('Book', 'workbook-1', 'Missing', 'ds-1', 'survey')")
    assert assessment_report.main(["--run", str(root)]) == 0
    result, code = rs.build_status(run, workspace=True)
    assert code == int(gap != "none")
    assert result["assessment"]["assessment_reason"] == (None if gap == "none" else "lineage_incomplete")
    assert ("INCOMPLETE lineage" in (root / "assessment-report.html").read_text(encoding="utf-8")) == (gap != "none")
    if gap == "endpoint":
        assert result["planning"]["unresolved"] == 1


@pytest.mark.parametrize("ambiguous", [False, True])
def test_workspace_keeps_legacy_survey_edges_and_counts_unstored_ambiguity(tmp_path: Path, ambiguous: bool) -> None:
    run = _planning_run(tmp_path, ambiguous=ambiguous)
    root = run / "assessment"
    path = root / "assessment.json"
    assessment = json.loads(path.read_bytes())
    del assessment["dependencies"]
    _write_json(path, assessment)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute("UPDATE dependency SET source='survey' WHERE datasource_luid='ds-1'")
        connection.execute("DELETE FROM dependency WHERE datasource_luid=''")
        connection.execute("INSERT INTO dependency VALUES ('Book', 'workbook-1', 'Local', '', 'embedded')")
    result, code = rs.build_status(run, workspace=True)
    assert code == int(ambiguous)
    assert result["assessment"]["assessment_reason"] == ("lineage_incomplete" if ambiguous else None)
    plan = result["planning"]
    assert [source["consumers"] for source in plan["datasources"]] == [["workbook-1"], []]
    assert plan["embedded"] == 1 and plan["unresolved"] == int(ambiguous)


@pytest.mark.parametrize("failed,views", [(False, 0), (True, 0), (True, 1)])
def test_workspace_distinguishes_failed_views_from_measured_zero(tmp_path: Path, failed: bool, views: int) -> None:
    root = _planning_run(tmp_path) / "assessment"
    assessment = json.loads((root / "assessment.json").read_bytes())
    share = float(views)
    assessment["workbooks"][0].update(views_lifetime=views, view_count=views, cumulative_share=share)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute(
            "UPDATE workbook SET views_lifetime=?, view_count=?, cumulative_share=?", (views, views, share)
        )
        if failed:
            for record in (assessment, assessment["summary"]):
                record.update(degraded=True, degraded_primary=True)
            assessment["listing_errors"] = [{"listing": "views", "severity": "primary", "status": 503}]
            connection.execute("UPDATE assessment_run SET degraded=1, degraded_primary=1, listing_errors=1")
            connection.execute("INSERT INTO listing_error (listing, severity, status) VALUES ('views', 'primary', 503)")
    _write_json(root / "assessment.json", assessment)
    result, code = rs.build_status(root.parent, workspace=True)
    assert code == int(failed)
    plan = result["planning"]
    book = plan["workbooks"][0]
    assert book["views_lifetime"] == (None if failed else 0)
    assert book["rank"] == (None if failed else 1)
    assert book["cumulative_share"] == (None if failed else 0.0)
    assert plan["published_views"] == (None if failed else 0)
    assert plan["sparse"] is (None if failed else True)
    assert plan["coverage"] == {"80": None, "99": None}
    assert assessment_report.main(["--run", str(root)]) == 0


def test_degraded_datasource_listing_retains_unresolved_inventory(tmp_path: Path) -> None:
    run = _planning_run(tmp_path, ambiguous=True)
    root = run / "assessment"
    assessment = json.loads((root / "assessment.json").read_text(encoding="utf-8"))
    for record in (assessment, assessment["summary"]):
        record.update(degraded=True, degraded_primary=True)
    assessment["listing_errors"] = [{"listing": "datasources", "severity": "primary", "status": 503}]
    _write_json(root / "assessment.json", assessment)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute("UPDATE assessment_run SET degraded=1, degraded_primary=1, listing_errors=1")
        connection.execute(
            "INSERT INTO listing_error (listing, severity, status) VALUES ('datasources', 'primary', 503)"
        )
        connection.execute("DELETE FROM datasource WHERE luid='ds-1'")
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and result["assessment"]["assessment"] == "degraded_primary"
    assert result["planning"]["unresolved"] == 2
    assert result["planning"]["datasources"][0]["consumers"] == []


@pytest.mark.parametrize("filename", ["estate_survey.json", "assessment.json"])
def test_workspace_compares_each_recorded_edge_by_luid(tmp_path: Path, filename: str) -> None:
    run = _planning_run(tmp_path, ambiguous=True)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and result["assessment"]["assessment_reason"] == "lineage_incomplete"
    assert result["planning"]["unresolved"] == 1
    assert [row["consumers"] for row in result["planning"]["datasources"]] == [["workbook-1"], []]
    path = run / "assessment" / filename
    data = json.loads(path.read_text(encoding="utf-8"))
    if filename == "estate_survey.json":
        data["workbooks"][0]["published_dependencies"][0]["luid"] = "ds-2"
    else:
        data["dependencies"][0]["datasource_luid"] = "ds-2"
    _write_json(path, data)
    result, code = rs.build_status(run, workspace=True)
    assert code == 1 and "planning" not in result


@pytest.mark.parametrize("listing,score", [("structure", 1), ("subscriptions", 0), ("alerts", 1)])
def test_secondary_listing_limits_planning_not_inventory(tmp_path: Path, listing: str, score: int) -> None:
    run = _planning_run(tmp_path)
    root = run / "assessment"
    assessment = json.loads((root / "assessment.json").read_text(encoding="utf-8"))
    assessment["degraded"] = assessment["summary"]["degraded"] = True
    assessment["listing_errors"] = [{"listing": listing, "severity": "secondary", "status": 503}]
    assessment["workbooks"][0].update(complexity=score, sheets=score)
    _write_json(root / "assessment.json", assessment)
    with sqlite3.connect(root / "estate.db") as connection:
        connection.execute("UPDATE assessment_run SET degraded=1, listing_errors=1")
        connection.execute(
            "INSERT INTO listing_error (listing, severity, status) VALUES (?, 'secondary', 503)", (listing,)
        )
        connection.execute("UPDATE workbook SET complexity=?, sheets=?", (score, score))
    result, code = rs.build_status(run, workspace=True)
    assert code == 0 and result["assessment"]["assessment"] == "established"
    plan = result["planning"]
    assert plan["tiers_provisional"] and plan["degraded_secondary"]
    book = plan["workbooks"][0]
    assert book["complexity"] == book["sheets"] == (1 if listing == "alerts" else None)
    assert book["subscriptions"] == (None if listing == "subscriptions" else 0)
    assert book["alerts"] == (None if listing == "alerts" else 0)
    assert book["custom_views"] == 2
    assert assessment_report.main(["--run", str(root)]) == 0
    html = (root / "assessment-report.html").read_text(encoding="utf-8")
    assert ("<td>unknown</td>" in html) == (book["complexity"] is None)


@pytest.mark.parametrize("report_state", ["missing", "stale"])
def test_assessment_report_missing_or_stale_is_unassessable(tmp_path: Path, report_state: str) -> None:
    run = _assessment_run(tmp_path, name=f"001-{report_state}")
    report = run / "assessment" / "assessment-report.html"
    if report_state == "missing":
        report.unlink()
    else:
        assessment_path = run / "assessment" / "assessment.json"
        assessment = json.loads(assessment_path.read_text(encoding="utf-8"))
        assessment["iam_hard_cases"] = [{"case": "explicit_deny"}]
        _write_json(assessment_path, assessment)

    status, code = rs.build_status(run)
    assert code == 1
    assert status["assessment"]["report"] == report_state
    assert any(row["reason"] == f"report_{report_state}" for row in status["findings"])


def test_assessment_unsafe_evidence_is_not_read_and_unknown_intent_is_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _assessment_run(tmp_path)
    target = tmp_path / "outside.json"
    target.write_text('{"private":"not read"}', encoding="utf-8")
    assessment = run / "assessment" / "assessment.json"
    assessment.unlink()
    try:
        assessment.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("this platform/account cannot create symlinks without elevation")
    monkeypatch.setattr(
        assessment_report,
        "evidence_state",
        lambda _path: pytest.fail("unsafe evidence must not reach the shared reader"),
    )

    status, code = rs.build_status(run)
    assert code == 1
    assert status["assessment"]["assessment"] == "unrecognized"
    assert any(row["reason"] == "evidence_unrecognized" for row in status["findings"])

    clean = _run(tmp_path, "002-unknown-intent")
    manifest = json.loads((clean / "run.json").read_text(encoding="utf-8"))
    manifest["run"] = 2
    manifest["unit_key"] = "unknown-intent"
    manifest["intent"] = "future"
    _write_json(clean / "run.json", manifest)
    status, code = rs.build_status(clean)
    assert code == 1
    assert any(row["source"] == "run.json" and row["reason"] == "unknown_recorded_value" for row in status["findings"])


def test_assessment_rejects_unexpected_unrequested_content_and_legacy_intent_is_absent(tmp_path: Path) -> None:
    run = _assessment_run(tmp_path)
    (run / "assets" / "unexpected.json").write_text("{}", encoding="utf-8")
    status, code = rs.build_status(run)
    assert code == 1
    assert status["not_requested"]["assets"] == "not_requested"
    assert any(row["reason"] == "unexpected_assessment_content" for row in status["findings"])

    legacy = _run(tmp_path, "002-legacy")
    status, _code = rs.build_status(legacy)
    assert "intent" not in status


def test_explicit_empty_collections_are_empty_diagnostics_not_readiness(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run, ())
    payload = _both(run, 0)
    assert payload["units"] == []
    assert payload["inventory_scope"] == "established"
    assert payload["child_evidence"]["bundle/source-provenance.json"] == "missing"


def test_only_the_explicit_run_is_read_when_numbers_repeat(tmp_path: Path) -> None:
    selected, other = _run(tmp_path / "selected"), _run(tmp_path / "other")
    _report(selected, ("Chosen",))
    _report(other, ("Foreign",))
    payload = _both(selected, 0)
    assert [unit["unit"] for unit in payload["units"]] == ["Chosen"]
    assert "Foreign" not in json.dumps(payload)


@pytest.mark.parametrize(
    "document",
    [
        None,
        "{",
        {},
        {"workbooks": []},
        {"datasources": []},
        {"workbooks": [], "datasources": None},
        {"workbooks": "wrong", "datasources": []},
    ],
)
def test_unestablished_report_never_erases_package_only_work(tmp_path: Path, document: Any) -> None:
    run = _run(tmp_path)
    if document == "{":
        (run / "bundle" / "report.json").write_text("{", encoding="utf-8")
    elif document is not None:
        _write_json(run / "bundle" / "report.json", document)
    _package(run / "packages" / "Recovered", "Recovered")
    payload = _both(run, 1)
    assert payload["inventory_scope"] == "unestablished"
    assert payload["unscoped_packages"][0]["unit"] == "Recovered"
    assert payload["unscoped_packages"][0]["scope"] == "UNSCOPED_PACKAGE"
    assert any(finding["unassessable"] for finding in payload["findings"])


def test_partial_report_retains_readable_occurrences(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _write_json(run / "bundle" / "report.json", {"workbooks": [{"name": "Book"}]})
    payload = _both(run, 1)
    assert payload["units"][0]["occurrences"] == [
        {"source": "engine_report", "unit": "Book", "kind": "workbook", "status": "observed"},
    ]


@pytest.mark.parametrize("kind", ["PRIVATE_INVALID_KIND", "unknown", None, ["workbook"]])
def test_invalid_package_kind_cannot_associate_with_a_working_copy_only_unit(tmp_path: Path, kind: Any) -> None:
    run = _run(tmp_path)
    _report(run, ())
    (run / "bundle" / "pbip" / "Recovered").mkdir(parents=True)
    _package(run / "packages" / "Recovered", "Recovered", kind)

    payload = _both(run, 1)

    unit = payload["units"][0]
    assert unit["kind"] == "unknown" and unit["scope"] == "working_copy_only"
    assert unit["package"] is None, "an unestablished package kind must never establish an association"
    package = payload["unscoped_packages"][0]
    assert package["kind"] is None, "the display sentinel is not a package identity"
    assert package["unit"] == "Recovered" and package["scope"] == "UNSCOPED_PACKAGE"
    assert any(
        finding["code"] == "UNSCOPED_PACKAGE" and finding["reason"] == "preserve_and_inspect_association"
        for finding in payload["findings"]
    )
    assert "preserve retained work" in payload["next_action"]["headline"]
    assert "PRIVATE_INVALID_KIND" not in json.dumps(payload)


@pytest.mark.parametrize("kind", ["workbook", "datasource"])
def test_valid_package_kinds_remain_associated_or_retained_package_only(tmp_path: Path, kind: str) -> None:
    run = _run(tmp_path)
    _report(run, ("Book",) if kind == "workbook" else (), ("Book",) if kind == "datasource" else ())
    _package(run / "packages" / "Book", "Book", kind)
    _package(run / "packages" / "Recovered", "Recovered", kind)

    payload = _both(run, 0)

    assert payload["units"][0]["package"]["kind"] == kind
    assert payload["units"][0]["package"]["scope"] == "associated"
    package = payload["unscoped_packages"][0]
    assert (package["unit"], package["kind"], package["scope"]) == ("Recovered", kind, "UNSCOPED_PACKAGE")
    assert payload["next_action"]["headline"].startswith("Preserve package-only or ambiguous package work")


def test_package_join_requires_an_accepted_kind_not_a_display_sentinel() -> None:
    package = rs.PackageObservation("packages/Recovered", "Recovered", "unknown")
    findings: list[rs.Finding] = []

    units, unscoped = rs._assemble_units(
        [rs.Occurrence("working_copy", "Recovered", "unknown", "present")],
        [package],
        findings,
        pbip_state="present",
        handover_state="missing",
        handovers={},
    )

    assert units[0].package is None, "the package join must require a KNOWN_KINDS member"
    assert unscoped == [package] and package.scope == "UNSCOPED_PACKAGE"
    assert findings[0].code == "UNSCOPED_PACKAGE"


@pytest.mark.parametrize("cross_kind", [False, True])
def test_duplicate_and_cross_kind_identities_preserve_occurrences_without_association(
    tmp_path: Path, cross_kind: bool
) -> None:
    run = _run(tmp_path)
    _report(run, ("Dup",) if cross_kind else ("Dup", "Dup"), ("Dup",) if cross_kind else ())
    _package(run / "packages" / "Dup", "Dup")
    payload = _both(run, 0)
    assert sum(len(unit["occurrences"]) for unit in payload["units"]) == 2
    assert all(unit["scope"] == "ambiguous" and unit["package"] is None for unit in payload["units"])
    assert payload["unscoped_packages"][0]["unit"] == "Dup"


def test_duplicate_packages_never_silently_choose_the_first_one(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    _package(run / "packages" / "batch" / "Book")
    payload = _both(run, 0)
    assert payload["units"][0]["package"] is None
    assert {package["relative_path"] for package in payload["unscoped_packages"]} == {
        "packages/Book",
        "packages/batch/Book",
    }


@pytest.mark.parametrize(
    "spelling",
    [
        "_runs/001-estate",
        r"\\invalid.example\share\_runs\001-estate",
        "//invalid.example/share/_runs/001-estate",
        r"\/invalid.example\share\001-estate",
        r"\\?\UNC\invalid.example\share\001-estate",
        r"\\?\C:\_runs\001-estate",
        r"\\.\C:\_runs\001-estate",
        r"\??\C:\_runs\001-estate",
        r"\Device\Mup\share",
        "file://invalid.example/share",
        "C:relative",
        "C:\\x\\..\\001-estate",
    ],
)
def test_cli_rejects_network_device_and_nonlocal_spellings_before_any_syscall(
    spelling: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("a rejected spelling reached a filesystem syscall")

    with monkeypatch.context() as context:
        context.setattr(rs.os, "lstat", forbidden)
        context.setattr(rs.os, "scandir", forbidden)
        context.setattr(Path, "read_text", forbidden)
        assert rs.main(["--run", spelling, "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert "units" not in payload
    assert payload["findings"][0]["unassessable"]


def _link_directory(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
        if result.returncode:
            pytest.skip(f"could not create junction: {result.stderr.decode(errors='replace').strip()}")
    else:
        link.symlink_to(target, target_is_directory=True)
    assert is_reparse_entry(os.lstat(link)), "the negative control must be a real native reparse entry"


@pytest.mark.parametrize(
    "boundary",
    [
        "run",
        "ancestor",
        "bundle",
        "oracle",
        "packages",
        "bundle/pbip",
        "bundle/pbip/Book",
        "bundle/handover",
        "bundle/handover/Book.json",
        "packages/batch",
        "packages/batch/Book",
        "packages/batch/Book/package-manifest.json",
    ],
)
def test_native_reparse_boundaries_stop_all_later_readers(
    tmp_path: Path, boundary: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path)
    _report(run)
    (run / "bundle" / "pbip" / "Book").mkdir(parents=True)
    _write_json(run / "bundle" / "handover" / "Book.json", {"workbook": {"name": "Book"}})
    _package(run / "packages" / "batch" / "Book")
    target = tmp_path / "outside"
    link = run if boundary == "run" else run.parent if boundary == "ancestor" else run.joinpath(*boundary.split("/"))
    if link.is_file():
        target.mkdir()
        link.rename(target / "original.json")
    else:
        link.rename(target)
    _write_json(target / "report.json", {"workbooks": [{"name": "OUTSIDE_SENTINEL"}], "datasources": []})
    _link_directory(link, target)
    lstat = os.lstat

    def no_descendant(path: Path | str, *args: Any, **kwargs: Any) -> os.stat_result:
        assert link not in Path(path).parents, "reader crossed an already rejected native reparse boundary"
        return lstat(path, *args, **kwargs)

    try:
        # Real CLI output and a syscall interception have independent failure assertions.
        payload = _both(run, 1)
        assert "OUTSIDE_SENTINEL" not in json.dumps(payload)
        with monkeypatch.context() as context:
            context.setattr(rs.os, "lstat", no_descendant)
            observed, code = rs.build_status(run)
        assert code == 1 and observed == payload
    finally:
        if sys.platform == "win32":
            link.rmdir()
        else:
            link.unlink()


@pytest.mark.parametrize(
    "relative",
    [
        "bundle",
        "packages",
        "bundle/pbip",
        "bundle/pbip/Book",
        "bundle/handover",
    ],
)
def test_file_in_place_of_directory_is_not_absence(tmp_path: Path, relative: str) -> None:
    run = _run(tmp_path)
    _report(run)
    path = run.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        path.rename(tmp_path / "retained-directory")
    path.write_text("retained non-directory entry", encoding="utf-8")
    payload = _both(run, 1)
    assert any(finding["reason"] == "not_directory" for finding in payload["findings"])


@pytest.mark.parametrize(
    "relative,operation",
    [
        ("bundle/pbip", "scandir"),
        ("bundle/handover", "scandir"),
        ("packages", "scandir"),
        ("bundle/report.json", "read_text"),
        ("bundle/source-provenance.json", "read_text"),
        ("bundle/phase-timings.json", "read_text"),
        ("bundle/handover/Book.json", "read_text"),
        ("packages/Book/package-manifest.json", "read_text"),
    ],
)
def test_unreadable_consumed_inputs_are_nonzero_and_never_echo_exceptions(
    tmp_path: Path, relative: str, operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path)
    _report(run)
    (run / "bundle" / "pbip").mkdir()
    _write_json(run / "bundle" / "handover" / "Book.json", {"workbook": {"name": "Book"}})
    _write_json(run / "bundle" / "source-provenance.json", {"phase": {"status": "local_only", "errors": []}})
    _write_json(run / "bundle" / "phase-timings.json", {"phases": []})
    _package(run / "packages" / "Book")
    rejected = run.joinpath(*relative.split("/"))
    owner = rs.os if operation == "scandir" else Path
    original = getattr(owner, operation)

    def denied(path: Path | str, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == rejected:
            raise PermissionError("PRIVATE_EXCEPTION_SENTINEL")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(owner, operation, denied)
        payload, code = rs.build_status(run)
    assert code == 1
    assert any(finding["unassessable"] for finding in payload["findings"])
    assert "PRIVATE_EXCEPTION_SENTINEL" not in json.dumps(payload)
    assert _human_payload(rs.render_human(payload)) == payload
    if relative in {"bundle/pbip", "bundle/handover"}:
        assert payload["child_evidence"][relative] == "unassessable:directory_unreadable"


@pytest.mark.parametrize(
    "name,document",
    [
        ("source-provenance.json", "{"),
        ("source-provenance.json", {}),
        ("source-provenance.json", {"phase": {"status": [], "errors": []}}),
        ("source-provenance.json", {"phase": {"status": {}, "errors": []}}),
        ("source-provenance.json", {"phase": {"status": "failed", "errors": "wrong"}}),
        ("source-provenance.json", {"phase": {"status": "failed", "errors": [None]}}),
        ("phase-timings.json", "{"),
        ("phase-timings.json", {"phases": None}),
        ("phase-timings.json", {"phases": [None]}),
        ("phase-timings.json", {"phases": [{"phase": "engine_run", "exit_code": True}]}),
    ],
)
def test_malformed_phase_evidence_is_not_an_empty_failure_list(tmp_path: Path, name: str, document: Any) -> None:
    run = _run(tmp_path)
    _report(run)
    path = run / "bundle" / name
    if document == "{":
        path.write_text("{", encoding="utf-8")
    else:
        _write_json(path, document)
    payload = _both(run, 1)
    assert payload["next_action"]["headline"].startswith("Inspect unassessable evidence")


def test_valid_success_and_known_failed_phase_records_are_observations(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _write_json(run / "bundle" / "source-provenance.json", {"phase": {"status": "local_only", "errors": []}})
    _write_json(
        run / "bundle" / "phase-timings.json",
        {
            "phases": [
                {"phase": "engine_run", "exit_code": 0, "elapsed_sec": 12.5, "started_wall": 0},
                {"phase": "provenance", "status": "failed", "elapsed_sec": 3},
            ]
        },
    )
    payload = _both(run, 0)
    assert len(payload["recorded_phases"]) == 3
    assert len(payload["recorded_failures"]) == 1
    assert payload["recorded_phases"][1]["last_observed"]["started_at"] == "1970-01-01T00:00:00+00:00"


@pytest.mark.parametrize(
    "code,operation",
    [
        ("build-failed", "build"),
        ("live-lookup-failed", "lookup-origin"),
        ("content-unavailable", "download-workbook"),
    ],
)
def test_producer_failure_codes_preserve_the_recorded_failed_phase_action(
    tmp_path: Path, code: str, operation: str
) -> None:
    run = _run(tmp_path)
    _report(run, ())
    produced = prov.failure_result(code, operation, RuntimeError("PRIVATE_EXCEPTION_SENTINEL"))
    _write_json(run / "bundle" / "source-provenance.json", produced)

    payload = _both(run, 0)

    assert payload["recorded_failures"] == payload["recorded_phases"]
    assert payload["recorded_failures"][0]["last_observed"] == {
        "status": "failed",
        "errors": [{"code": code, "operation": operation}],
    }
    assert payload["next_action"]["headline"].startswith("Inspect the recorded failed phase")
    assert payload["findings"] == []
    assert "PRIVATE_EXCEPTION_SENTINEL" not in json.dumps(payload)


@pytest.mark.parametrize(
    "overrides,expected_code",
    [
        (None, "result-not-a-mapping"),
        ({"inputs": None}, "inputs-not-a-list"),
        ({"input_count": None}, "input-count-not-an-integer"),
        ({"input_count": -1}, "input-count-negative"),
        ({"input_count": 1}, "input-count-mismatch"),
        ({"phase": None}, "phase-status-unassessable"),
        ({"phase": {"status": "success", "errors": []}}, "success-without-inputs"),
    ],
)
def test_producer_normalization_failures_remain_assessable_diagnostics(
    tmp_path: Path, overrides: dict | None, expected_code: str
) -> None:
    run = _run(tmp_path)
    _report(run, ())
    raw = None if overrides is None else {**prov.phase_result([], "failed"), **overrides}
    produced = prov.normalize_result(raw)
    assert [error["code"] for error in produced["phase"]["errors"]] == [expected_code]
    _write_json(run / "bundle" / "source-provenance.json", produced)

    payload = _both(run, 0)

    assert payload["recorded_failures"][0]["last_observed"] == {
        "status": "failed",
        "errors": [{"code": expected_code, "operation": "validate-result"}],
    }
    assert payload["next_action"]["headline"].startswith("Inspect the recorded failed phase")
    assert payload["findings"] == []


@pytest.mark.parametrize("field", ["code", "operation"])
def test_unknown_code_like_producer_error_values_are_withheld(tmp_path: Path, field: str) -> None:
    run = _run(tmp_path)
    _report(run, ())
    error = prov.phase_error("build-failed", "build")
    error[field] = "private-unknown-sentinel"
    _write_json(run / "bundle" / "source-provenance.json", prov.phase_result([], "failed", [error]))

    payload = _both(run, 1)

    assert payload["recorded_failures"][0]["last_observed"]["errors"] == [{**error, field: "unknown"}]
    assert payload["next_action"]["headline"].startswith("Inspect unassessable evidence")
    assert "private-unknown-sentinel" not in json.dumps(payload)


@pytest.mark.parametrize(
    "field_path",
    [
        ("run", "status"),
        ("run", "allocated_dir_name"),
        ("run", "allocated_abs_path"),
        ("package", "construction_status"),
        ("package", "self_contained"),
        ("package", "has_engine_working_copy"),
        ("package", "model_binding", "kind"),
        ("package", "model_binding", "state"),
        ("package", "model_binding", "resolves_in_package"),
        ("package", "data_sources", "binding", "state"),
        ("package", "dispatch_readiness", "status"),
        ("package", "dispatch_readiness", "availability"),
        ("package", "dispatch_readiness", "recorded_at"),
        ("package", "dispatch_readiness", "checked_at"),
        ("package", "start_ready"),
        ("package", "complete"),
        ("package", "oracle", "objects"),
        ("provenance", "phase", "status"),
        ("provenance", "phase", "errors", 0, "code"),
        ("provenance", "phase", "errors", 0, "operation"),
        ("timings", "phases", 0, "phase"),
        ("timings", "phases", 0, "status"),
        ("timings", "phases", 0, "exit_code"),
        ("timings", "phases", 0, "elapsed_sec"),
        ("timings", "phases", 0, "started_wall"),
    ],
)
def test_unknown_values_in_every_projected_family_are_closed_not_echoed(tmp_path: Path, field_path: tuple) -> None:
    run = _run(tmp_path)
    _report(run)
    manifest = _package(run / "packages" / "Book")
    paths = {
        "run": run / "run.json",
        "package": run / "packages" / "Book" / "package-manifest.json",
        "provenance": run / "bundle" / "source-provenance.json",
        "timings": run / "bundle" / "phase-timings.json",
    }
    documents = {
        "run": json.loads(paths["run"].read_text(encoding="utf-8")),
        "package": manifest,
        "provenance": {"phase": {"status": "failed", "errors": [{"code": "deadline-expired", "operation": "phase"}]}},
        "timings": {"phases": [{"phase": "engine_run", "exit_code": 0}]},
    }
    row = documents[field_path[0]]
    for key in field_path[1:-1]:
        row = row[key]
    row[field_path[-1]] = "PRIVATE_RAW_SENTINEL"
    for key, document in documents.items():
        _write_json(paths[key], document)
    payload = _both(run, 1)
    assert "PRIVATE_RAW_SENTINEL" not in json.dumps(payload)


def test_freeform_objects_are_not_copied_and_all_stored_statuses_survive(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(
        run / "packages" / "Book",
        dispatch_readiness={
            "status": "START_READY",
            "recorded_at": "2026-01-01T01:00:00+01:00",
            "token": "PRIVATE_RAW_SENTINEL",
            "message": "PRIVATE_RAW_SENTINEL",
            "nested": {"path": "PRIVATE_RAW_SENTINEL"},
        },
        start_ready="START_READY",
        complete={"status": "COMPLETE", "command": "PRIVATE_RAW_SENTINEL"},
    )
    payload = _both(run, 0)
    observations = payload["units"][0]["package"]["stored_readiness"]
    assert [row["source"] for row in observations] == ["dispatch_readiness", "start_ready", "complete"]
    assert observations[0]["last_observed"] == {"status": "START_READY", "recorded_at": "2026-01-01T00:00:00+00:00"}
    assert all(row["current_certification"] == "NOT_CHECKED" for row in observations)
    assert "PRIVATE_RAW_SENTINEL" not in json.dumps(payload)


def test_later_stored_complete_cannot_hide_malformed_earlier_evidence(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book", dispatch_readiness={"status": []}, complete="COMPLETE")
    payload = _both(run, 1)
    observations = payload["units"][0]["package"]["stored_readiness"]
    assert [row["last_observed"]["status"] for row in observations] == ["unknown", "COMPLETE"]


@pytest.mark.parametrize(
    "text", ["Book\nNEXT ACTION: DELETE EVERYTHING", "Book\rFORGED", "Book\x1b[31m", "Book\u202eFORGED"]
)
def test_control_bearing_names_do_not_forge_human_lines(tmp_path: Path, text: str) -> None:
    run = _run(tmp_path)
    _write_json(run / "bundle" / "report.json", {"workbooks": [{"name": text}], "datasources": []})
    payload = _both(run, 1)
    assert payload["units"] == []
    assert "DELETE EVERYTHING" not in json.dumps(payload)
    human = _invoke(str(run) + text).stdout
    assert sum(line.startswith("NEXT ACTION:") for line in human.splitlines()) == 1
    assert "\x1b" not in human and "\u202e" not in human
    assert _human_payload(human)["current_certification"] == "NOT_CHECKED"


@pytest.mark.parametrize("extra", [(), ("--json",)])
def test_argparse_errors_do_not_echo_control_bearing_arguments(tmp_path: Path, extra: tuple[str, ...]) -> None:
    result = _invoke(tmp_path, *extra, "--PRIVATE_RAW_SENTINEL\nNEXT ACTION: DELETE EVERYTHING")
    assert result.returncode == 2
    assert "PRIVATE_RAW_SENTINEL" not in result.stderr
    assert "DELETE EVERYTHING" not in result.stderr
    assert "invalid arguments; use --help" in result.stderr


def test_package_discovery_ignores_regular_files_and_stops_at_a_marker(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    (run / "packages" / "README.md").write_text("package grouping directory", encoding="utf-8")
    _write_json(run / "packages" / "packaging.json", {"note": "not a directory"})
    # A nested marker is a package CONTENT, not a second discovery boundary.
    _write_json(run / "packages" / "Book" / "nested" / "package-manifest.json", {})
    payload = _both(run, 0)
    assert payload["unscoped_packages"] == []
    assert not any(finding["code"] == "UNSAFE_PACKAGE_ENTRY" for finding in payload["findings"])
    assert payload["units"][0]["package"]["integrity_codes"] == ["package_file_undeclared"]


@pytest.mark.parametrize("marker", ["invalid_json", "directory"])
def test_malformed_package_markers_remain_visible_without_descending(tmp_path: Path, marker: str) -> None:
    run = _run(tmp_path)
    _report(run, ())
    package = run / "packages" / "Damaged"
    path = package / "package-manifest.json"
    package.mkdir()
    if marker == "directory":
        path.mkdir()
    else:
        path.write_text("{", encoding="utf-8")
    payload = _both(run, 1)
    assert payload["unscoped_packages"][0]["relative_path"] == "packages/Damaged"
    assert payload["unscoped_packages"][0]["integrity_status"] == "unassessable"


@pytest.mark.parametrize("capture", ["present", "omitted", "missing"])
def test_real_package_producer_oracle_contract_reaches_both_renderers(tmp_path: Path, capture: str) -> None:
    import package_unit as producer  # pylint: disable=import-outside-toplevel
    from test_package_unit import _bundle  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    bundle, oracle = _bundle(run)
    _producer_handovers(bundle)
    if capture == "omitted":
        for path in oracle.rglob("*.png"):
            path.unlink()
    produced = producer.package_unit(
        bundle, "Book", run / "packages", oracle_dir=None if capture == "missing" else oracle, assets_dir=run / "assets"
    )
    # The fixture's legacy provenance has no phase. Remove that OPTIONAL synthetic input, rather
    # than claim it is an assessable current producer phase. The produced package stays untouched.
    (bundle / "source-provenance.json").unlink()
    payload = _both(run, 0)
    package = payload["units"][0]["package"]
    reference = package["reference"]
    assert reference["objects"] == len(produced["oracle"]["objects"])
    assert reference["omissions"] == len(produced["oracle"]["omissions"])
    assert reference["status"] == ("recorded_present" if capture == "present" else "recorded_missing")
    assert package["integrity_status"] == "clean"
    assert package["stored_readiness"][0]["last_observed"]["status"] == "NOT_EVALUATED"
    assert "complete" not in reference["status"]


def _manual_run(tmp_path: Path) -> Path:
    from test_package_unit import LOCAL_ONLY, _fresh_reference_package  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    _report(run)
    package = _fresh_reference_package(
        tmp_path,
        bundle_options={"asset_prefix": None, "local_provenance": {"phase": LOCAL_ONLY, "inputs": [{}]}},
    )
    shutil.copytree(package, run / "packages" / "Book")
    return run


def test_manual_package_is_recorded_without_certifying(tmp_path: Path) -> None:
    import check_reference_readiness as readiness  # pylint: disable=import-outside-toplevel

    run = _manual_run(tmp_path)
    root = run / "packages" / "Book"
    scan = readiness.scan(root)
    assert scan["status"] == "START_READY" and scan["pages_ready"] == 1 and not scan["all_evidence_validation_grade"]
    before = _hash_tree(run)
    status = _both(run, 0)
    assert before == _hash_tree(run)
    reference = status["units"][0]["package"]["reference"]
    assert (reference["status"], reference["images"]) == ("recorded_present", 1)
    assert not status["findings"] and status["next_action"]["gate"] == "START_READY"
    assert status["units"][0]["current_certification"] == "NOT_CHECKED"

    marker = root / "package-manifest.json"
    manifest = json.loads(marker.read_bytes())
    manifest["oracle"]["omissions"] = [{"reason": "missing view"}]
    _write_json(marker, manifest)
    status, _ = rs.build_status(run)
    assert status["units"][0]["package"]["reference"]["status"] == "recorded_partial"
    assert status["next_action"]["gate"] == "reference_readiness"

    (root / "reference" / "tableau-Sales.png").unlink()
    status, _ = rs.build_status(run)
    assert status["units"][0]["package"]["reference"]["images"] == 0
    assert status["next_action"]["gate"] == "package_integrity"


def test_failed_unit_allows_only_independent_inspection(tmp_path: Path) -> None:
    run = _manual_run(tmp_path)
    report = _report(run, ("Book", "Consumer"))
    report["workbooks"].append({"name": "Broken", "pbip_status": "failed"})
    _write_json(run / "bundle" / "report.json", report)
    consumer = run / "packages" / "Consumer"
    manifest = _package(consumer, "Consumer", self_contained=True, data_sources={"binding": None})
    inherited = (
        rs.data_access.DataAccessAssessment(
            "provider_inherited",
            (),
            rs.data_access.provider_reference("Shared"),
            "local_import_ready",
            "validated",
            "report_only_shared_model",
            "data_validated",
            ("provider-exact",),
        )
        .dumps()
        .encode()
    )
    (consumer / "data-access.json").write_bytes(inherited)
    manifest["contents"]["files"]["data-access.json"] = hashlib.sha256(inherited).hexdigest()
    _write_json(consumer / "package-manifest.json", manifest)
    status, code = rs.build_status(run)
    action = status["next_action"]
    assert code == 0 and action["affected_units"] == ["Broken"]
    assert action["kind"] == "agent" and action["gate"] == "engine_run" and action["command"] is None
    assert "Book" in action["headline"] and "Consumer" not in action["headline"]
    assert status["findings"][0]["code"] == "ENGINE_UNIT_FAILED"

    _write_json(run / "bundle" / "phase-timings.json", {"phases": [{"phase": "engine_run", "exit_code": 1}]})
    status, _ = rs.build_status(run)
    assert status["recorded_failures"] and "parallel" not in status["next_action"]["headline"]


def test_real_datasource_package_has_legitimate_reference_not_applicable(tmp_path: Path) -> None:
    import package_unit as producer  # pylint: disable=import-outside-toplevel
    from test_package_unit_gates import DS_UNIT, _bundle  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    bundle, _oracle, _objects = _bundle(run, covered=None, datasource_only=True)
    _producer_handovers(bundle)
    produced = producer.package_unit(bundle, DS_UNIT, run / "packages", oracle_dir=None, assets_dir=run / "assets")
    provenance = bundle / "source-provenance.json"
    if provenance.exists():
        provenance.unlink()
    payload = _both(run, 0)
    observed = next(unit for unit in payload["units"] if unit["kind"] == "datasource")["package"]
    assert produced["kind"] == "datasource" and produced["artifacts"]["report"] is None
    assert observed["reference"]["status"] == "not_applicable"


def _producer_handovers(bundle: Path) -> None:
    from run_estate import slice_handovers  # pylint: disable=import-outside-toplevel

    report = json.loads((bundle / "report.json").read_text(encoding="utf-8"))
    for workbook in report["workbooks"]:
        path = bundle / "handover" / f"{workbook['name']}.json"
        workbook.update(json.loads(path.read_text(encoding="utf-8"))["workbook"])
    slice_handovers(report, bundle)


def test_punctuated_handover_uses_real_producer_embedded_identity(tmp_path: Path) -> None:
    from run_estate import slice_handovers  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    report = _report(run, ("Book.One",))
    written = slice_handovers(report, run / "bundle")
    assert [path.name for path in written] == ["Book_One.json"]
    payload = _both(run, 0)
    assert payload["units"][0]["handover"] == "present"
    assert payload["units"][0]["handover_sources"] == ["bundle/handover/Book_One.json"]


def test_colliding_producer_filenames_never_associate_the_survivor_with_both_units(tmp_path: Path) -> None:
    from run_estate import slice_handovers  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    report = _report(run, ("Book.One", "Book_One"))
    written = slice_handovers(report, run / "bundle")
    assert len(written) == 2 and len(set(written)) == 1, "real producer collision control"
    payload = _both(run, 0)
    assert {unit["unit"]: unit["handover"] for unit in payload["units"]} == {
        "Book.One": "missing",
        "Book_One": "present",
    }


def test_duplicate_embedded_handover_identity_is_unassessable_not_first_match(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    for name in ("A.json", "B.json"):
        _write_json(run / "bundle" / "handover" / name, {"workbook": {"name": "Book"}})
    payload = _both(run, 1)
    assert payload["units"][0]["handover"] == "ambiguous"
    assert len(payload["units"][0]["handover_sources"]) == 2


def test_misnamed_handover_and_corrupt_handover_are_not_assumed_present(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _write_json(run / "bundle" / "handover" / "Book.json", {"workbook": {"name": "Other"}})
    payload = _both(run, 0)
    assert payload["units"][0]["handover"] == "missing"
    assert any(finding["code"] == "UNSCOPED_HANDOVER" for finding in payload["findings"])
    (run / "bundle" / "handover" / "Book.json").write_text("{", encoding="utf-8")
    payload = _both(run, 1)
    assert payload["units"][0]["handover"].startswith("unassessable:")


@pytest.mark.parametrize("condition", ["unbound", "references", "edited", "edited_with_evidence"])
def test_known_pending_or_changed_work_remains_actionable_without_certification(tmp_path: Path, condition: str) -> None:
    run = _run(tmp_path)
    _report(run)
    root = run / "packages" / "Book"
    _package(
        root,
        data_sources={"binding": {"state": "unbound" if condition == "unbound" else "bound"}},
        complete={"status": "COMPLETE", "recorded_at": "2026-01-01T00:00:00Z"},
    )
    edited = condition in {"edited", "edited_with_evidence"}
    if edited:
        (root / "README.md").write_text("retained edits", encoding="utf-8")
    if condition == "edited_with_evidence":
        _write_json(root / "_build" / "repair.json", {"note": "retained replay evidence"})
    payload = _both(run, 0)
    package = payload["units"][0]["package"]
    assert package["stored_readiness"][-1]["last_observed"]["status"] == "COMPLETE"
    action = payload["next_action"]
    assert action["affected_units"] == ["Book"]
    assert not any(word in action["headline"].lower() for word in ("delete", "rebuild", "reharvest"))
    pointer = "docs/reference-readiness.md#resuming-package-review"
    assert (pointer in action["headline"]) == edited
    if condition == "unbound":
        assert "set_data_folder.py --package <absolute-package>" in action["headline"]
    elif condition == "references":
        assert action["kind"] == "agent" and action["owner"] == "check_reference_readiness.py"
        assert "Book" in action["headline"] and "provider-package" not in action["headline"]
    else:
        codes = {"package_file_digest_mismatch"}
        if condition == "edited_with_evidence":
            codes.add("package_file_undeclared")
        assert set(package["integrity_codes"]) == codes
        assert action["kind"] == "human" and action["command"] is None
        assert action["gate"] == "package_integrity" and action["owner"] == "package_unit.py"
        assert "Only if resuming already-admitted work" in action["headline"]
        guide = (REPO_ROOT / "docs" / "reference-readiness.md").read_text(encoding="utf-8")
        assert "### Resuming package review" in guide.splitlines()


def test_moved_or_malformed_run_never_reads_children(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = _run(tmp_path)
    moved = run.rename(run.parent / "001-moved")
    _report(moved, ("ShouldNotBeRead",))
    payload = _both(moved, 1)
    assert payload["run_location"]["state"] == "moved"
    assert "units" not in payload
    original = os.lstat

    def no_children(path: Path | str, *args: Any, **kwargs: Any) -> os.stat_result:
        assert not (moved in Path(path).parents and Path(path) != moved / "run.json")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(rs.os, "lstat", no_children)
        assert rs.build_status(moved)[1] == 1
    (moved / "run.json").write_text("{", encoding="utf-8")
    assert _both(moved, 1)["findings"][0]["reason"] == "invalid_json"


def test_exact_documented_entrypoint_does_not_write_bytecode_even_outside_the_run(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    for documentation in (REPO_ROOT / "scripts" / "README.md", REPO_ROOT / "_runs" / "README.md"):
        assert "python -B scripts\\run_status.py --run" in documentation.read_text(encoding="utf-8")
    prefix = tmp_path / "fresh-bytecode-prefix"
    env = dict(os.environ)
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    env["PYTHONPYCACHEPREFIX"] = str(prefix)
    before = _hash_tree(run)
    for extra in ((), ("--json",)):
        result = _invoke(run, *extra, env=env)
        assert result.returncode == 0, result.stderr + result.stdout
    assert not prefix.exists(), "the documented Python startup flag must prevent even import caches"
    assert before == _hash_tree(run)


def test_source_does_not_invoke_network_processes_or_writers() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    forbidden = ["subprocess", "socket", "requests", "urllib", ".write_text(", ".write_bytes(", "open("]
    assert all(token not in source for token in forbidden)
    assert "allocate_run" not in source


def _locations(payload: dict) -> dict[tuple[str, str | None], dict]:
    rows = {(row["name"], row["relative_path"]): row for row in payload["locations"]}
    assert len(rows) == len(payload["locations"]), "each displayed location is addressed exactly once"
    return rows


@pytest.mark.parametrize("replacement", ["missing", "reparse"])
def test_locations_stop_below_a_discovered_package_that_is_no_longer_present(
    tmp_path: Path, replacement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path)
    package = run / "packages" / "Book"
    _package(package)
    (package / "fabric").mkdir()
    discovered = rs._package_observations(run, [])
    assert len(discovered) == 1 and discovered[0][0] == package
    retained = package.rename(tmp_path / "retained-package")
    lstat = os.lstat
    reads: list[Path] = []

    def no_descendant(path: Path | str, *args: Any, **kwargs: Any) -> os.stat_result:
        reads.append(Path(path))
        assert package not in Path(path).parents, "location reader crossed a rejected package parent"
        return lstat(path, *args, **kwargs)

    try:
        if replacement == "reparse":
            _link_directory(package, retained)
        with monkeypatch.context() as context:
            context.setattr(rs.os, "lstat", no_descendant)
            rows = rs._locations(run, dict.fromkeys(("bundle", "oracle", "packages"), "present"), discovered)
        assert reads == [package], "the package root is observed once and its child is not read"
        assert [(row.name, row.path, row.expected, row.observed, row.relative_path) for row in rows[-2:]] == [
            (
                "package",
                str(package),
                "discovered",
                "missing" if replacement == "missing" else "cannot_establish",
                "packages/Book",
            ),
            ("package_working_copy", str(package / "fabric"), "standard", "cannot_establish", "packages/Book"),
        ]
    finally:
        if os.path.lexists(package):
            if sys.platform == "win32":
                package.rmdir()
            else:
                package.unlink()
        retained.rename(package)


def test_locations_observe_a_present_working_copy_without_scoping_or_certifying_its_package(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run, ())
    package = run / "packages" / "Recovered"
    _package(package, "Recovered")
    (package / "fabric").mkdir()
    before = _hash_tree(run)

    payload = _both(run, 0)

    rows = _locations(payload)
    assert rows[("package", "packages/Recovered")]["observed"] == "present"
    assert rows[("package_working_copy", "packages/Recovered")]["observed"] == "present"
    assert rows[("package_working_copy", "packages/Recovered")]["path"] == str(package / "fabric")
    assert payload["units"] == []
    assert payload["unscoped_packages"][0]["scope"] == "UNSCOPED_PACKAGE"
    assert before == _hash_tree(run)


@pytest.mark.parametrize("from_toolkit", [True, False])
def test_locations_follow_the_selected_run_and_stay_outside_the_toolkit(tmp_path: Path, from_toolkit: bool) -> None:
    # A lookalike parent carrying the toolkit's own directory name is still outside the toolkit.
    run = _run(tmp_path / REPO_ROOT.name / "external")
    other = _run(tmp_path / "other")
    _report(run)
    _report(other, ("Foreign",))
    (run / "oracle").rmdir()
    _package(run / "packages" / "Book")
    before = _hash_tree(run)

    machine = _invoke(run, "--json", cwd=None if from_toolkit else tmp_path)
    human = _invoke(run, cwd=None if from_toolkit else tmp_path)
    assert machine.returncode == 0 and human.returncode == 0, machine.stderr + human.stderr
    payload = json.loads(machine.stdout)
    assert _human_payload(human.stdout) == payload, "the human Locations block carries the same observations"

    rows = _locations(payload)
    assert rows[("toolkit", None)] == {
        "name": "toolkit",
        "path": str(REPO_ROOT),
        "expected": "standard",
        "observed": "present",
        "relationship": "is_toolkit",
        "relative_path": None,
    }
    assert {name: (row["path"], row["observed"], row["relationship"]) for (name, _rel), row in rows.items()} == {
        "toolkit": (str(REPO_ROOT), "present", "is_toolkit"),
        "selected_run": (str(run), "present", "outside_toolkit"),
        "bundle": (str(run / "bundle"), "present", "outside_toolkit"),
        "oracle": (str(run / "oracle"), "missing", "outside_toolkit"),
        "packages": (str(run / "packages"), "present", "outside_toolkit"),
        "package": (str(run / "packages" / "Book"), "present", "outside_toolkit"),
        "package_working_copy": (str(run / "packages" / "Book" / "fabric"), "missing", "outside_toolkit"),
    }
    assert rows[("package", "packages/Book")]["expected"] == "discovered"
    assert rows[("package_working_copy", "packages/Book")]["expected"] == "standard"
    assert not (run / "oracle").exists() and not (run / "packages" / "Book" / "fabric").exists()
    assert before == _hash_tree(run)
    assert str(other) not in machine.stdout and str(other) not in human.stdout


@pytest.mark.parametrize("relative", ["oracle", "packages/Book/fabric"])
def test_an_unsettled_directory_is_cannot_establish_not_present_or_missing(tmp_path: Path, relative: str) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    path = run.joinpath(*relative.split("/"))
    if path.is_dir():
        path.rmdir()
    path.write_text("retained non-directory entry", encoding="utf-8")

    payload = _both(run, 1 if relative == "oracle" else 0)

    name = "oracle" if relative == "oracle" else "package_working_copy"
    row = next(row for row in payload["locations"] if row["name"] == name)
    assert row["observed"] == "cannot_establish", "a computed path is never present, and a file is not absence"
    assert row["path"] == str(path)
    if relative == "oracle":
        assert payload["canonical_subdirs"]["oracle"] == "unassessable:not_directory"
        assert any(finding["reason"] == "not_directory" for finding in payload["findings"])
    else:
        # Location safety and package seal integrity stay separate observations: the package root
        # is still safely located while its seal reports the retained extra bytes.
        assert next(row for row in payload["locations"] if row["name"] == "package")["observed"] == "present"
        assert payload["units"][0]["package"]["integrity_codes"] == ["package_file_undeclared"]


def test_containment_is_component_aware_not_a_string_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toolkit = tmp_path / "toolkit"
    inside = _run(toolkit)
    lookalike = _run(tmp_path / "toolkit-lookalike")
    for run in (inside, lookalike):
        _report(run, ())
    with monkeypatch.context() as context:
        context.setattr(rs, "TOOLKIT_ROOT", toolkit)
        observed = {run: _locations(rs.build_status(run)[0]) for run in (inside, lookalike)}
    assert observed[inside][("selected_run", None)]["relationship"] == "inside_toolkit"
    assert observed[inside][("bundle", None)]["relationship"] == "inside_toolkit"
    assert observed[inside][("toolkit", None)] == {
        "name": "toolkit",
        "path": str(toolkit),
        "expected": "standard",
        "observed": "present",
        "relationship": "is_toolkit",
        "relative_path": None,
    }
    assert str(lookalike).startswith(str(toolkit)), "the fixture is a genuine string prefix"
    assert observed[lookalike][("selected_run", None)]["relationship"] == "outside_toolkit"
    assert observed[lookalike][("packages", None)]["relationship"] == "outside_toolkit"


@pytest.mark.parametrize("condition", ["moved", "malformed", "unsafe_spelling"])
def test_unestablished_identity_offers_no_run_derived_location(tmp_path: Path, condition: str) -> None:
    run = _run(tmp_path)
    _report(run, ("ShouldNotBeRead",))
    if condition == "moved":
        selected: Path | str = run.rename(run.parent / "001-moved")
    elif condition == "malformed":
        (run / "run.json").write_text("{", encoding="utf-8")
        selected = run
    else:
        selected = str(run / "..") + "\\001-estate"

    payload = _both(selected, 2 if condition == "unsafe_spelling" else 1)

    rows = _locations(payload)
    assert set(rows) == {("toolkit", None), ("selected_run", None)}
    assert rows[("toolkit", None)]["path"] == str(REPO_ROOT)
    assert rows[("selected_run", None)] == {
        "name": "selected_run",
        "path": None,
        "expected": "standard",
        "observed": "cannot_establish",
        "relationship": "cannot_establish",
        "relative_path": None,
    }
    assert "bundle" not in {name for name, _relative in rows}
    assert "ShouldNotBeRead" not in json.dumps(payload)


@pytest.mark.parametrize("text", ["run\x1b[31m", "run\nNEXT ACTION: DELETE EVERYTHING", "run\u202eFORGED"])
def test_unprintable_location_paths_are_withheld_from_the_copyable_line(tmp_path: Path, text: str) -> None:
    assert rs._printable(tmp_path / "plain-run") == str(tmp_path / "plain-run")
    assert rs._printable(tmp_path / text) is None
    status = {
        "locations": [
            {
                "name": "package",
                "path": rs._printable(tmp_path / text),
                "expected": "discovered",
                "observed": "present",
                "relationship": "outside_toolkit",
                "relative_path": f"packages/{text}",
            }
        ],
        "current_certification": "NOT_CHECKED",
    }
    human = rs.render_human(status)
    assert f"    path: {rs.PATH_WITHHELD}" in human
    assert "\x1b" not in human and "\u202e" not in human
    assert sum(line.startswith("NEXT ACTION") for line in human.splitlines()) == 0
    assert _human_payload(human) == status


def test_next_is_one_exact_command_or_a_named_agent_step(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    payload, _code = rs.build_status(str(run))
    action = payload["next_action"]
    assert (action["kind"], action["owner"], action["gate"]) == ("command", "set_data_folder.py", "data_binding")
    assert action["command"] == f'python scripts/set_data_folder.py --package "{run / "packages" / "Book"}"'
    assert (payload["units"][0]["stage"], payload["units"][0]["working_package"]) == (
        "packaged",
        "packages/Book/fabric",
    )

    converted = _run(tmp_path / "converted")
    _report(converted)
    (converted / "bundle" / "pbip" / "Book").mkdir(parents=True)
    payload, _code = rs.build_status(str(converted))
    action = payload["next_action"]
    assert (action["kind"], action["command"], action["owner"], action["gate"]) == (
        "agent",
        None,
        "tableau-migrator",
        "not_packaged",
    ), "a converted but unpackaged unit names the agent step, not START_READY"
    assert "Packaging generates the brief" in action["headline"]
    assert (payload["units"][0]["stage"], payload["units"][0]["working_package"]) == ("converted", "not-started")


@pytest.mark.parametrize(
    "state,reason",
    [
        ("cannot_establish", "source-key-invalid"),
        ("blocked", "unknown-target"),
        ("PRIVATE_TEXT", "projection-invalid"),
        ("missing", "projection-invalid"),
    ],
)
def test_refused_package_never_gets_the_bind_command(tmp_path: Path, capsys, state: str, reason: str) -> None:
    import t2p  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    _report(run)
    root = run / "packages" / "Book"
    manifest = _package(root, artifacts={"data_access": "data-access.json"})
    if state != "missing":
        projection = rs.data_access.DataAccessAssessment(
            state, (), None, None, "not_established", None, "none", (reason,)
        )
        (root / "data-access.json").write_text(projection.dumps(), encoding="utf-8")
        manifest["contents"]["files"]["data-access.json"] = hashlib.sha256(
            (root / "data-access.json").read_bytes()
        ).hexdigest()
        _write_json(root / "package-manifest.json", manifest)

    payload, code = rs.build_status(str(run))
    action = payload["next_action"]
    assert code == 0 and action["kind"] == "human" and action["command"] is None
    assert reason in action["headline"] and "PRIVATE_TEXT" not in json.dumps(payload)

    _report(run, ("Book", "Other"))
    other = run / "packages" / "Other"
    _package(other, "Other")
    assert t2p.main(["status", "--run", str(run)]) == 0
    output = capsys.readouterr().out
    assert 'Cannot bind: ["Book"]' in output and reason in output
    assert f'Next: python scripts/set_data_folder.py --package "{other}"' in output


def _path_failure(run: Path, front_door: dict | None) -> None:
    record = json.loads((run / "run.json").read_text(encoding="utf-8"))
    record["scope"] = {"selection": {"project": "Finance", "workbook": None}}
    record["attribution"] = {"driver": "copilot", "session_id": "session-843"}
    if front_door is not None:
        record["front_door"] = front_door
    _write_json(run / "run.json", record)
    _report(run)
    _write_json(
        run / "bundle" / "phase-timings.json",
        {"phases": [{"phase": "path_ceiling", "status": "failed", "exit_code": 10, "elapsed_sec": 1}]},
    )


def test_path_ceiling_failure_offers_the_front_door_rerun(tmp_path: Path) -> None:
    import start_migration  # pylint: disable=import-outside-toplevel

    run = _run(tmp_path)
    env, decision = tmp_path / "customer.env", tmp_path / "storage.json"
    _path_failure(run, {"env": str(env), "storage_decision": str(decision), "require_numeric_comparison": True})
    payload, _code = rs.build_status(str(run))
    action = payload["next_action"]
    assert (action["kind"], action["owner"], action["gate"]) == ("command", "run_estate.py", "path_ceiling")
    for part in (str(env), "--project", "Finance", "--storage-decision", str(decision), "--session-id", "session-843"):
        assert part in action["command"], part
    assert f"--runs-parent {start_migration.SHORT_RUNS_PARENT}" in action["command"]
    assert "--require-numeric-comparison" in action["command"]
    rerun = payload["path_budget"]["rerun"]
    assert (rerun["command"], rerun["authoritative"]) == (action["command"], True)

    legacy = _run(tmp_path / "legacy")
    _path_failure(legacy, None)
    payload, _code = rs.build_status(str(legacy))
    rerun = payload["path_budget"]["rerun"]
    default_env = str(start_migration.build_parser().get_default("env"))
    assert payload["next_action"]["command"] == rerun["command"] and default_env in rerun["command"]
    assert "--storage-decision" not in rerun["command"]
    assert (rerun["authoritative"], rerun["reason"]) == (False, "env_and_storage_decision_not_recorded")
    assert "check both" in rerun["note"]


def test_file_retry_requires_exact_retained_bytes_and_file_front_door(tmp_path: Path) -> None:
    """A retry selects the retained copy, not an ambient site or an altered file."""
    run = _run(tmp_path)
    decision = tmp_path / "storage.json"
    _path_failure(run, {"storage_decision": str(decision)})
    record = json.loads((run / "run.json").read_bytes())
    source = run / "assets" / "One Book.twbx"
    source.write_bytes(b"original")
    selection = {"file": "assets/One Book.twbx", "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    record["scope"] = {"kind": "file", "display": source.name, "selection": selection}
    _write_json(run / "run.json", record)

    def check_refusal(reason: str) -> None:
        status, _ = rs.build_status(run)
        retry = status["path_budget"]["rerun"]
        action = status["next_action"]
        assert retry["command"] is action["command"] is None and not retry["authoritative"]
        assert retry["reason"] == reason and reason in action["headline"] and action["kind"] == "agent"

    status, _ = rs.build_status(run)
    command = status["next_action"]["command"]
    assert "--file" in command and str(source) in command and str(decision) in command
    assert "--env" not in command and "--project" not in command and "--workbook" not in command
    source.write_bytes(b"changed")
    check_refusal("retained_file_digest_mismatch")
    source.unlink()
    check_refusal("retained_file_missing_or_unsafe")
    for invalid in (
        None,
        {},
        {**selection, "sha256": "A" * 64},
        {"file": "../One Book.twbx", "sha256": selection["sha256"]},
        {**selection, "project": "X"},
    ):
        record["scope"]["selection"] = invalid
        _write_json(run / "run.json", record)
        check_refusal("invalid_file_selection")


def test_only_explicit_site_selection_allows_a_site_retry(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _path_failure(run, {"env": "site.env"})
    record = json.loads((run / "run.json").read_bytes())
    selection = {"project": None, "workbook": None}
    for scope in (
        None,
        {"selection": selection},
        {"kind": "workbook", "selection": selection},
        {"kind": "site", "selection": {"file": "assets/Book.twb"}},
    ):
        retry = rs._rerun(run, {**record, "scope": scope})
        assert retry["command"] is None and not retry["authoritative"]
    record["scope"] = {"kind": "site", "selection": selection}
    assert "--env" in rs._rerun(run, record)["command"]
    record["scope"] = {"kind": "workbook", "selection": {"project": "Finance", "workbook": "Sales"}}
    assert "--project Finance --workbook Sales" in rs._rerun(run, record)["command"]


def _bridge(run: Path, occurrences: list[dict], issues: list | None = None) -> bytes:
    manifest = {
        "scope_bridge": {
            "version": 1,
            "denominator_status": "established",
            "issues": issues or [],
            "counts": {"workbooks": len(occurrences), "required_datasources": 0, "bogus": "x"},
            "occurrences": occurrences,
        }
    }
    _write_json(run / "bundle" / "input_manifest.json", manifest)
    data = (run / "bundle" / "input_manifest.json").read_bytes()
    _write_json(run / "bundle" / rs.ENGINE_RECEIPT, {"input_manifest_sha256": hashlib.sha256(data).hexdigest()})
    return data


def _occurrence(name: str, index: int | None) -> dict:
    match = None if index is None else {"report_collection": "workbooks", "report_index": index}
    status = "unresolved" if index is None else "established"
    return {"kind": "workbook", "display": {"name": name}, "status": status, "match": match}


@pytest.mark.parametrize("indexed", [False, True])
def test_scope_bridge_shows_original_names_and_not_started_units(tmp_path: Path, indexed: bool) -> None:
    run = _run(tmp_path)
    _report(run, ("sales_overview_2", "u0001"))
    _package(run / "packages" / "sales_overview_2", unit="sales_overview_2")
    (run / "bundle" / "pbip" / "u0001").mkdir(parents=True)
    _bridge(run, [_occurrence("Sales Overview", 0), _occurrence("Margins", 1), _occurrence("Forecast", None)])
    if indexed:
        unit_ids.allocate_unit_ids(
            run, [unit_ids.UnitRequest(key="assets/margins.twbx", kind="workbook", name="Margins")]
        )
    payload, _code = rs.build_status(str(run))
    rows = {(row["id"], row["name"], row["stage"], row["working_package"]) for row in payload["units"]}
    assert rows == {
        (None, "Sales Overview", "packaged", "packages/sales_overview_2/fabric"),
        ("u0001" if indexed else None, "Margins", "converted", "not-started"),
        (None, "Forecast", "not_started", "not-started"),
    }, "names come from the bridge; the package still associates by engine identity"
    assert payload["scope_denominator"] == {
        "status": "established",
        "counts": {"workbooks": 3, "required_datasources": 0},
    }


def test_unsealed_scope_bridge_is_not_used(tmp_path: Path) -> None:
    run = _run(tmp_path)
    _report(run, ("sales_overview_2",))
    data = _bridge(run, [_occurrence("Sales Overview", 0), _occurrence("Forecast", None)])
    (run / "bundle" / "input_manifest.json").write_bytes(data.replace(b"Sales Overview", b"Sales 0verview"))
    payload, _code = rs.build_status(str(run))
    assert [(row["name"], row["stage"]) for row in payload["units"]] == [("sales_overview_2", "reported")]
    assert payload["scope_denominator"] is None
    assert [(row["code"], row["reason"]) for row in payload["findings"]] == [
        ("SCOPE_BRIDGE_UNSEALED", "names_not_used")
    ]


def test_path_budget_measures_live_paths_and_offers_rerun_when_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path)
    _report(run)
    _package(run / "packages" / "Book")
    payload, _code = rs.build_status(str(run))
    budget = payload["path_budget"]
    longest = len(str(run / "packages" / "Book" / "package-manifest.json"))
    assert budget["file"]["longest"] == longest and budget["file"]["path"] == "packages/Book/package-manifest.json"
    assert budget["file"]["remaining"] == rs.ceiling.FILE_CEILING - longest
    assert (budget["unknown"], budget["root_kind"], budget["rerun"]) == (0, "external", None)

    monkeypatch.setattr(rs.ceiling, "FILE_CEILING", longest - 5)
    payload, _code = rs.build_status(str(run))
    assert payload["path_budget"]["file"]["remaining"] == -5
    retry = payload["path_budget"]["rerun"]
    assert retry["command"] is None and retry["reason"] == "invalid_run_selection", "unknown scope is not the site"
    record = json.loads((run / "run.json").read_bytes())
    record["scope"] = {"kind": "project", "selection": {"project": "Finance", "workbook": None}}
    _write_json(run / "run.json", record)
    payload, _code = rs.build_status(run)
    assert "--project Finance" in payload["path_budget"]["rerun"]["command"]
