"""Offline assessment-only controls for the engine's v1.0 ambiguity response."""

import json
from pathlib import Path

import pytest
from test_start_migration import DATASOURCE, ENV, WORKBOOK, _Pipeline, _assessment_run, _captured, _survey

from assess_estate import _parse_dependencies, _render_sequencing
from run_estate import _scope_document, _scope_inventory, ambiguous_assessment_survey
import run_status
import start_migration
import t2p


def _ambiguous() -> dict:
    survey = _survey()
    survey["required_datasources"][0]["project"] = "Finance"
    candidates = [{"luid": key, "name": "Shared", "project": key} for key in ("a", "b", "c")]
    edge = {"datasource_name": "Shared", "status": "ambiguous", "candidates": candidates}
    survey["workbooks"][0].update(
        dependencies_unknown=False,
        complexity_understated=True,
        published_dependencies=[
            {
                "datasource_name": "Ledger",
                "status": "resolved",
                "luid": DATASOURCE,
                "project": "Finance",
                "connection_datasource_id": "ledger-opaque",
                "candidates": [{"luid": DATASOURCE, "name": "Ledger", "project": "Finance"}],
            },
            {**edge, "luid": "", "project": "", "connection_datasource_id": "opaque"},
        ],
    )
    survey.update(
        schema_version="1.0",
        listing_errors=[],
        connection_read_errors=[],
        unresolved_dependencies=[{"workbook": "Finance", **edge}],
        fetch_order=[
            {"kind": "datasource", "name": "Ledger", "luid": DATASOURCE},
            {"kind": "workbook", "name": "Finance", "luid": WORKBOOK},
        ],
    )
    survey["summary"].update(
        listing_errors=0,
        connection_read_errors=0,
        dependencies_unknown=0,
        workbooks_with_published_dependency=1,
        required_datasources=1,
        unresolved_dependencies=1,
    )
    return survey


def test_ambiguity_preserves_inventory_not_migration_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """The native survey refusal remains visible after the report is produced."""
    survey = _ambiguous()
    pipeline = _Pipeline(monkeypatch, tmp_path, capsys, survey=survey, exit_codes={"run_engine_survey.py": 1})
    monkeypatch.setattr(
        start_migration,
        "diagnose_env",
        lambda *a, **k: (dict(ENV), {"status": "READY_TO_ATTEMPT", "checks": [], "reason": "presence_only"}),
    )
    assert t2p.main(["assess", "--html", "--json"]) == 3
    result = json.loads(capsys.readouterr().out)
    stage = next(row for row in result["stages"] if row["stage"] == "survey")
    assert (stage["native_exit_code"], stage["state"]) == (1, "cannot_establish")
    assert [Path(cmd[3]).name for cmd in pipeline.commands] == [
        "run_engine_survey.py",
        "assess_estate.py",
        "admin_insights_collector.py",
        "assessment_report.py",
    ]
    run = _assessment_run(pipeline)
    report = (run / "assessment" / "assessment-report.html").read_text(encoding="utf-8")
    assert "INCOMPLETE lineage" in report and "No-consumer conclusion unknown" in report
    status, code = run_status.build_status(run)
    assert code == 1 and status["assessment"]["report"] == "current"
    assert status["assessment"]["assessment_reason"] == "lineage_incomplete"
    assert [finding["reason"] for finding in status["findings"]] == ["lineage_incomplete"]
    _, rows = _parse_dependencies(survey)
    text = "\n".join(_render_sequencing({"dependencies": rows}, []))
    assert "ORDER is unknown" in text and "migrate first" not in text


def test_ambiguity_console_guidance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Operators can review the inventory without relying on it for migration order."""
    pipeline = _Pipeline(monkeypatch, tmp_path, capsys, survey=_ambiguous(), exit_codes={"run_engine_survey.py": 1})
    assert start_migration.main(["--assess-only"]) == 3
    assert (
        "ASSESSMENT INCOMPLETE (lineage_incomplete); review inventory, not migration order"
        in _captured(capsys, pipeline)[0]
    )


@pytest.mark.parametrize(
    "case", ["scoped", "not_found", "missing_luid", "named_project", "duplicate_provider", "null_fetch"]
)
def test_ambiguity_exception_requires_complete_site_evidence(tmp_path: Path, case: str) -> None:
    """Reject invalid evidence even when the summary still advertises ambiguity."""
    survey = _ambiguous()
    edge = survey["workbooks"][0]["published_dependencies"][-1]
    if case == "scoped":
        survey["scope"].update(scoped=True, projects=["Finance"], workbooks_on_site=2)
        survey["summary"]["scoped"] = True
    elif case == "not_found":
        edge.update(status="not_found", candidates=[])
        survey["unresolved_dependencies"][0]["candidates"] = []
    elif case == "missing_luid":
        del edge["luid"]
    elif case == "named_project":
        edge["project"] = "Finance"
    elif case == "duplicate_provider":
        survey["required_datasources"] *= 2
        survey["summary"]["required_datasources"] = 2
        survey["fetch_order"].insert(0, survey["fetch_order"][0])
    elif case == "null_fetch":
        survey["fetch_order"].append(None)
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(survey), encoding="utf-8")
    assert ambiguous_assessment_survey(path) is None


def test_display_only_summary_is_not_migration_authority(tmp_path: Path) -> None:
    """The same survey can support inventory but cannot establish a migration scope."""
    path = tmp_path / "survey.json"
    survey = _ambiguous()
    path.write_text(json.dumps(survey), encoding="utf-8")
    assert ambiguous_assessment_survey(path) == survey
    inventory = _scope_inventory(_scope_document(path))
    assert inventory["denominator_status"] == "cannot_establish"
    assert "invalid_unresolved_dependency_identity" in inventory["issues"]


@pytest.mark.parametrize(
    "case",
    [
        "provider",
        "mixed",
        "reused",
        "dependency_project",
        "candidate_project",
        "provider_project",
        "workbook_project",
        "project_mismatch",
    ],
)
def test_inconsistent_provider_evidence_refused(tmp_path: Path, case: str) -> None:
    """All occurrences must agree with a single site catalog."""
    survey = _ambiguous()
    resolved, edge = survey["workbooks"][0]["published_dependencies"]
    if case == "provider":
        survey["required_datasources"].append(None)
        survey["summary"]["required_datasources"] = 2
    elif case == "mixed":
        edge["datasource_name"] = survey["unresolved_dependencies"][0]["datasource_name"] = "LEDGER"
        for item in edge["candidates"]:
            item["name"] = "Ledger"
    elif case == "reused":
        edge["candidates"][0]["luid"] = DATASOURCE
    elif case == "dependency_project":
        resolved["project"] = ["bad"]
    elif case == "candidate_project":
        edge["candidates"][0]["project"] = ["bad"]
    elif case == "provider_project":
        survey["required_datasources"][0]["project"] = ["bad"]
    elif case == "workbook_project":
        survey["workbooks"][0]["project"] = []
    elif case == "project_mismatch":
        resolved["project"] = "Different"
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(survey), encoding="utf-8")
    assert ambiguous_assessment_survey(path) is None


@pytest.mark.parametrize("same_candidates", [True, False])
def test_repeated_ambiguity_requires_same_candidate_set(tmp_path: Path, same_candidates: bool) -> None:
    """Ignore candidate order and name casing, but not conflicting identities."""
    survey = _ambiguous()
    book = survey["workbooks"][0]
    resolved, ambiguous = book["published_dependencies"]
    resolved["project"] = resolved["candidates"][0]["project"] = survey["required_datasources"][0]["project"] = ""
    ambiguous["candidates"][0]["project"] = ""
    candidates = [dict(item) for item in reversed(ambiguous["candidates"])]
    if not same_candidates:
        candidates[0]["luid"] = "different"
    edge = {**ambiguous, "datasource_name": "SHARED", "candidates": candidates}
    survey["workbooks"].append({**book, "name": "Other", "luid": "other", "published_dependencies": [edge]})
    survey["unresolved_dependencies"].append(
        {"workbook": "Other", "datasource_name": "SHARED", "status": "ambiguous", "candidates": candidates}
    )
    survey["fetch_order"].append({"kind": "workbook", "name": "Other", "luid": "other"})
    survey["scope"].update(workbooks_selected=2, workbooks_on_site=2)
    survey["summary"].update(workbooks_total=2, workbooks_with_published_dependency=2, unresolved_dependencies=2)
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(survey), encoding="utf-8")
    assert ambiguous_assessment_survey(path) == (survey if same_candidates else None)


@pytest.mark.parametrize(
    "case",
    [
        "start",
        "malformed",
        "version",
        "degraded",
        "read",
        "unknown",
        "count",
        "mismatch",
        "missing",
        "duplicate",
        "candidate_name",
        "fetch_order",
        "no_gap",
        "other_exit",
    ],
)
def test_other_survey_failures_still_stop(
    case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Only an explained ambiguity in a complete assessment can continue."""
    survey = _ambiguous()
    book = survey["workbooks"][0]
    edge = book["published_dependencies"][-1]
    declared = survey["unresolved_dependencies"][0]
    if case == "version":
        survey["schema_version"] = "2.0"
    elif case == "degraded":
        survey["degraded"] = True
    elif case == "read":
        survey["connection_read_errors"] = [{"luid": WORKBOOK}]
    elif case == "unknown":
        book["dependencies_unknown"] = True
    elif case == "count":
        survey["summary"]["unresolved_dependencies"] = 2
    elif case == "mismatch":
        declared["datasource_name"] = "Other"
    elif case == "missing":
        for row in (edge, declared):
            row.update(status="not_found", candidates=[])
    elif case == "duplicate":
        edge["candidates"][1]["luid"] = "a"
    elif case == "candidate_name":
        edge["candidates"][0]["name"] = "Unrelated"
    elif case == "fetch_order":
        survey["fetch_order"][0]["luid"] = "a"
    elif case == "no_gap":
        book["published_dependencies"].pop()
        survey["unresolved_dependencies"].clear()
        survey["summary"]["unresolved_dependencies"] = 0
    pipeline = _Pipeline(
        monkeypatch,
        tmp_path,
        capsys,
        survey=survey,
        malformed_survey=case == "malformed",
        exit_codes={"run_engine_survey.py": 7 if case == "other_exit" else 1},
    )
    assert start_migration.main([] if case == "start" else ["--assess-only"]) == 1
    assert [Path(cmd[3]).name for cmd in pipeline.commands] == ["run_engine_survey.py"]


def test_collector_failure_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """A report cannot turn a later hard failure into an ambiguity warning."""
    pipeline = _Pipeline(
        monkeypatch,
        tmp_path,
        capsys,
        survey=_ambiguous(),
        exit_codes={"run_engine_survey.py": 1, "admin_insights_collector.py": 1},
    )
    assert start_migration.main(["--assess-only"]) == 1
    assert "ASSESSMENT FAILED (collector_no_result)" in _captured(capsys, pipeline)[0]


def test_primary_degradation_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """A later primary failure still skips the collector and retains both warnings."""
    pipeline = _Pipeline(
        monkeypatch,
        tmp_path,
        capsys,
        survey=_ambiguous(),
        primary_degradation=True,
        exit_codes={"run_engine_survey.py": 1, "assess_estate.py": 3},
    )
    assert start_migration.main(["--assess-only", "--html"]) == 3
    assert "ASSESSMENT INCOMPLETE (degraded_primary)" in _captured(capsys, pipeline)[0]
    assert all(Path(cmd[3]).name != "admin_insights_collector.py" for cmd in pipeline.commands)
    report = (_assessment_run(pipeline) / "assessment" / "assessment-report.html").read_text(encoding="utf-8")
    assert "primary listing evidence is degraded" in report and "INCOMPLETE lineage" in report
