"""Pinning tests for tiny upstream-engine repro fixtures (``fixtures/upstream-repros``). (#171, #166, #168, #486)"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_source  # noqa: E402  # pylint: disable=wrong-import-position
from check_field_bindings import FieldRef, parse_model, resolve_reference  # noqa: E402  # pylint: disable=wrong-import-position
from check_stub_measures import strip_comments  # noqa: E402  # pylint: disable=wrong-import-position

FIXTURES = REPO / "fixtures" / "upstream-repros"
RUN_ROOT = REPO / ".pytest_cache" / "upstream-repro-pins"
PINNED_ENGINE_VERSION = "2.454.0"
SIMULATE_ENGINE_ABSENT = "T2P_SIMULATE_ENGINE_ABSENT_FOR_TESTS"

_ENGINE_RUN: dict[str, Any] | None = None


def _contract() -> Path | None:
    """The canonical engine root, or None when the deterministic tier is not installed."""
    if os.environ.get(SIMULATE_ENGINE_ABSENT):
        return None
    try:
        return engine_source.engine_root()
    except engine_source.EngineNotFoundError:
        return None


ENGINE_SKIP_REASON = "deterministic tier not installed"


def requires_engine(test):
    """Mark an engine-dependent test and skip it when the canonical engine is absent."""
    test = pytest.mark.engine_dependency(expected_skip_reason=ENGINE_SKIP_REASON)(test)
    return pytest.mark.skipif(_contract() is None, reason=ENGINE_SKIP_REASON)(test)


def _observed_version() -> str:
    run = _ENGINE_RUN
    return str(run["version"]) if run else "unknown"


def _pin_message(issue: str, expectation: str, direction: str) -> str:
    return (
        f"Upstream repro pin {issue} changed from the expectation pinned at engine "
        f"{PINNED_ENGINE_VERSION}: {expectation}. Observed on canonical engine "
        f"{_observed_version()}. This is a signal, not necessarily a local bug: "
        f"{direction}. Verify against the current canonical engine, then update this test's expectation "
        "and pinned engine version."
    )


def _run_engine_once() -> dict[str, Any]:
    global _ENGINE_RUN  # pylint: disable=global-statement
    if _ENGINE_RUN is not None:
        return _ENGINE_RUN

    engine = _contract()
    if engine is None:  # pragma: no cover - requires_engine handles normal collection-time absence.
        pytest.skip("deterministic tier not installed")

    version = engine_source.engine_version(engine)
    if version != PINNED_ENGINE_VERSION:
        # Deliberately NOT an assert: see the module docstring. Failing here short-circuits every
        # behaviour pin in this file, which is how #166/#168/#171 went unevaluated for weeks.
        warnings.warn(
            f"Canonical engine is {version}, but these pins were last verified at "
            f"{PINNED_ENGINE_VERSION}. The behaviour assertions below still run and are the real "
            "signal; re-verify them and update PINNED_ENGINE_VERSION once you have.",
            UserWarning,
            stacklevel=2,
        )

    if RUN_ROOT.exists():
        shutil.rmtree(RUN_ROOT)
    RUN_ROOT.mkdir(parents=True)

    cmd = [
        sys.executable,
        str(engine_source.engine_scripts_dir(engine) / "migrate_estate.py"),
        "-i",
        str(FIXTURES),
        "-o",
        str(RUN_ROOT),
    ]
    completed = subprocess.run(cmd, cwd=REPO, text=True, capture_output=True, timeout=180, check=False)
    assert completed.returncode == 0, (
        "The upstream repro harness could not run the canonical engine. This is a harness failure, "
        "not a pinned behaviour change.\n"
        f"Command: {cmd}\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
    )

    report = json.loads((RUN_ROOT / "report.json").read_text(encoding="utf-8"))
    workbooks = {workbook["name"]: workbook for workbook in report["workbooks"]}
    _ENGINE_RUN = {"root": RUN_ROOT, "version": version, "report": report, "workbooks": workbooks}
    return _ENGINE_RUN


def _workbook(slug: str) -> dict[str, Any]:
    return _run_engine_once()["workbooks"][slug]


def _model_root(slug: str) -> Path:
    run_root = _run_engine_once()["root"]
    return next((run_root / "pbip" / slug).glob("*.SemanticModel"))


def _bound_model_root(slug: str) -> Path:
    """The model the report actually binds: a relative sibling `byPath`, with no glob fallback."""
    report = _run_engine_once()["root"] / "pbip" / slug / f"{slug}.Report"
    target = json.loads((report / "definition.pbir").read_text(encoding="utf-8"))["datasetReference"]["byPath"]["path"]
    assert re.fullmatch(r"\.\./[^/\\]+\.SemanticModel", target), f"expected a relative sibling byPath, got {target!r}"
    model = report.parent / target[3:]
    assert (model / "definition.pbism").is_file(), f"byPath {target!r} does not name an emitted model"
    return model


def _model_table_text(slug: str, table_name: str) -> str:
    return (_model_root(slug) / "definition" / "tables" / f"{table_name}.tmdl").read_text(encoding="utf-8")


def _semantic_text(slug: str) -> str:
    return "\n".join(
        path.read_text(encoding="utf-8") for path in sorted((_model_root(slug) / "definition").rglob("*.tmdl"))
    )


def _report_visual_json(slug: str) -> list[dict[str, Any]]:
    run_root = _run_engine_once()["root"]
    report_root = run_root / "pbip" / slug / f"{slug}.Report" / "definition" / "pages"
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(report_root.rglob("visual.json"))]


def _source_ref_entities(value: Any) -> list[str]:
    if isinstance(value, dict):
        entities = []
        if set(value) >= {"SourceRef"} and isinstance(value["SourceRef"], dict):
            entity = value["SourceRef"].get("Entity")
            if isinstance(entity, str):
                entities.append(entity)
        for child in value.values():
            entities.extend(_source_ref_entities(child))
        return entities
    if isinstance(value, list):
        return [entity for child in value for entity in _source_ref_entities(child)]
    return []


@requires_engine
def test_issue_168_pins_partial_dispatcher_with_disclosure() -> None:
    """Post-fix regression guard (#486): #168 shipped, so a return to the all-or-nothing stub is a REGRESSION."""
    slug = "issue-168-case-one-bad-branch"
    measures = _model_table_text(slug, "_Measures")
    handoff_requests = _workbook(slug)["model_translation_handoff"]["requests"]

    assert "measure 'Selected KPI' = BLANK()" not in measures, _pin_message(
        "#168",
        "the dispatcher regressed to the all-or-nothing BLANK() stub that #168 fixed",
        "this is a REGRESSION direction: 14 working branches were previously discarded with one bad one",
    )
    for branch in ("'Orders'[SALES]", "'Orders'[PROFIT]", "'Orders'[QUANTITY]"):
        assert branch in measures, _pin_message(
            "#168",
            f"the live dispatcher branch {branch} is no longer preserved",
            "this failing means partial emission stopped keeping the branches that DO translate",
        )
    assert "MISSING_METRIC" not in measures.split("annotation TableauFormula")[0], _pin_message(
        "#168",
        "the unresolvable branch leaked into the emitted DAX instead of being dropped",
        "the source formula is still recorded in the TableauFormula annotation; only the DAX drops it",
    )
    assert "3 of 4 branches live" in measures and 'dropped WHEN "Bad Branch"' in measures, _pin_message(
        "#168",
        "the partial dispatcher no longer DISCLOSES which branch it dropped",
        "silent partial emission is worse than the original stub: it reads as missing data, not a defect",
    )
    assert not handoff_requests, _pin_message(
        "#168",
        "a handoff request reappeared for a dispatcher that now translates",
        "this failing may mean the dispatcher stubbed again; read the TMDL before editing this test",
    )


@requires_engine
def test_issue_166_pins_negative_custom_sql_binding_shape() -> None:
    """Ordinary-direction pin: a future wrong base-table PBIR binding is a regression."""
    slug = "issue-166-custom-sql-disambiguation"
    upgraded = _model_table_text(slug, "Custom SQL Query (Upgrade Aircraft Installs)")
    workbook = _workbook(slug)
    entities = [entity for visual in _report_visual_json(slug) for entity in _source_ref_entities(visual)]

    assert "column TAIL" in upgraded and "column NEW_TECHNOLOGY" in upgraded, _pin_message(
        "#166/#164",
        "the disambiguated custom-SQL model table still carries TAIL and NEW_TECHNOLOGY",
        "this failing may mean the synthetic negative fixture stopped bounding the upstream issue",
    )
    assert "Custom SQL Query" not in entities, _pin_message(
        "#166/#164",
        "no PBIR visual binds the disambiguated worksheet to the base Custom SQL Query table",
        "this failing may mean a future engine introduced the wrong-binding regression this fixture guards",
    )
    first_warning = workbook["viz_fidelity"][0]
    assert "TAIL (Custom SQL Query (Upgrade Aircraft Installs))" in first_warning["reason"], _pin_message(
        "#166/#164",
        "the report layer still fails closed/skips the disambiguated TAIL field instead of binding it wrongly",
        "this failing may mean the engine now emits a visual; verify whether it is correct or a regression",
    )


@requires_engine
def test_issue_171_pins_static_measure_names_without_dimension_stays_deferred(tmp_path: Path) -> None:
    """Deferral pin: the fixture is a static Measure Names bar chart with no dimension.

    Its `Select Measure` parameter only feeds `Selected Measure Value`, which is not on the sheet, so
    this is not a parameter-driven swap. Upstream defers this shape by design and pins it with
    `test_171_static_measure_names_does_not_infer_a_parameter_link`. The pin asserts the outcome (the
    worksheet is recorded as unsupported, no chart is emitted, no field parameter is inferred); the
    engine's wording of the deferral changes between versions and is only shown for diagnosis.
    """
    slug = "issue-171-measure-names-parameter"
    authored = [
        ws.get("name") for ws in ElementTree.parse(next((FIXTURES / slug).glob("*.twb"))).getroot().iter("worksheet")
    ]
    assert len(authored) == 1, f"the #171 fixture must author exactly one worksheet, found {authored}"
    worksheet = authored[0]
    entries = [item for item in _workbook(slug)["viz_fidelity"] if item.get("worksheet") == worksheet]
    reasons = "; ".join(str(item.get("reason")) for item in entries) or "none"
    visuals = [visual["visual"] for visual in _report_visual_json(slug)]
    emitted = [(visual.get("visualType"), sorted(set(_source_ref_entities(visual.get("query"))))) for visual in visuals]

    assert len(entries) == 1 and entries[0].get("visual_type") == "unsupported", _pin_message(
        "#171",
        f"worksheet {worksheet!r} is recorded exactly once as unsupported (observed reasons: {reasons})",
        "this failing may mean upstream now rebuilds the sheet or no longer reports it; open the shipped pbip "
        "and compare it with Tableau",
    )
    assert emitted == [("slicer", ["Select Measure"])], _pin_message(
        "#171",
        f"the `Select Measure` parameter slicer is the only emitted visual (found {emitted}; reasons: {reasons})",
        "this failing may mean upstream now rebuilds the sheet; open the shipped pbip and compare it with Tableau",
    )
    assert "NAMEOF(" not in _semantic_text(slug) and "ParameterMetadata" not in _semantic_text(slug), _pin_message(
        "#171",
        "no field-parameter table is inferred for a parameter that drives nothing on the sheet",
        "this failing may mean upstream now infers a parameter link the sheet does not have; compare with Tableau",
    )
    fields = visuals[0]["query"]["queryState"]["Values"]["projections"]
    assert [projection["field"]["Column"] for projection in fields] == [
        {"Expression": {"SourceRef": {"Entity": "Select Measure"}}, "Property": "Select Measure"}
    ], _pin_message(
        "#171",
        "the surviving slicer is bound to the original parameter column",
        "inspect the shipped slicer's binding rather than assuming it still works",
    )
    # The field reader expects lowercase keywords and does not lex DAX comments.
    selector = _bound_model_root(slug) / "definition" / "tables" / "Select Measure.tmdl"
    table = strip_comments(selector.read_text(encoding="utf-8"))
    assert "/*" not in table, "unverified block comment in the generated selector table"
    table = re.sub(
        r"^([ \t]*)(table|column|measure|hierarchy|level)\b",
        lambda match: match[1] + match[2].lower(),
        table,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    (tmp_path / "parameter.tmdl").write_text(table, encoding="utf-8")
    column = fields[0]["field"]["Column"]
    reference = FieldRef("Column", column["Expression"]["SourceRef"]["Entity"], column["Property"], selector)
    finding = resolve_reference(parse_model(tmp_path), reference)
    assert finding["status"] == "resolved", _pin_message(
        "#171",
        f"the slicer's table and column resolve exactly in the report's bound model (got {finding['status']})",
        "inspect the model target rather than trusting the serialized report reference alone",
    )
