"""Offline controls for selecting one published source without collecting its consumers."""

import json
from pathlib import Path
import sqlite3

import pytest
import test_start_migration as fixtures

import assess_estate
import engine_source
import harvest_estate_assets as harvest
import run_estate
import run_status
import start_migration as front

LUID = fixtures.DATASOURCE
VERSION = {"id": LUID, "name": "Ledger", "contentUrl": "Ledger", "updatedAt": "2026-01-02T10:00:00Z"}


@pytest.mark.parametrize(
    "extra",
    [
        ["--file", "a.twb"],
        ["--workbook-id", LUID],
        ["--datasource-id", LUID],
        ["--require-numeric-comparison"],
        ["--project", "P"],
        ["--assess-only"],
    ],
)
def test_model_rejects_mixed_scopes(extra: list[str]) -> None:
    """Never fall back to a workbook, project or site."""
    with pytest.raises(SystemExit) as refused:
        front.main(["--datasource-id", LUID, "--from-assessment", "snapshot", *extra])
    assert refused.value.code == 2


def test_source_harvest_is_exact_even_with_namesakes() -> None:
    """Unrelated sources and workbooks are not a substitute for the selected source."""
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE TABLE datasource (luid TEXT, name TEXT)")
        con.executemany("INSERT INTO datasource VALUES (?, 'Ledger')", [(LUID,), (fixtures.EXTRA_WORKBOOK,)])
        assert harvest.datasource_todo(con, LUID) == [("datasource", LUID, "Ledger")]
        with pytest.raises(ValueError, match="one matching datasource"):
            harvest.datasource_todo(con, fixtures.WORKBOOK)
    finally:
        con.close()


def _inventory(root: Path, case: str) -> None:
    inventory = root / "assessment" / "raw" / "datasources.json"
    inventory.parent.mkdir(exist_ok=True)
    row = dict(VERSION, updatedAt=None) if case == "missing_version" else VERSION
    rows = [row, dict(row, id=LUID.upper(), updatedAt="other")] if case == "duplicate" else [row]
    inventory.write_text(json.dumps(rows), encoding="utf-8")


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("current", 0),
        ("other_site", 3),
        ("missing_version", 3),
        ("duplicate", 3),
        ("changed", 3),
        ("changed_site", 3),
        ("changed_commission", 3),
        ("failed_engine", 1),
        ("missing_receipt", 3),
    ],
)
def test_standalone_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, case: str, expected: int
) -> None:
    """Bracket download with two independent metadata reads; never capture or survey workbooks."""
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys)  # pylint: disable=protected-access
    assert front.main(["--assess-only"]) == 0
    root = fixtures._assessment_run(pipeline)  # pylint: disable=protected-access
    _inventory(root, case)
    if case == "other_site":
        monkeypatch.setattr(front, "resolve_env", lambda _: dict(fixtures.ENV, TABLEAU_SITE="other"))
    pipeline.commands.clear()
    reads = []

    def metadata(_site: object, path: str, *, inventory: bool) -> dict:
        assert inventory
        reads.append(path)
        assert path.endswith(f"/datasources/{LUID}")
        later = case == "changed" and len(reads) == 2
        return {"datasource": dict(VERSION, updatedAt="2026-01-03T10:00:00Z") if later else VERSION}

    def sweep(folder: Path, **_kwargs: str) -> None:
        assert len(reads) == 1
        if case == "changed_commission":
            path = folder / "run.json"
            saved = json.loads(path.read_bytes())
            saved["scope"]["source_revision"]["updatedAt"] = "2026-01-03T10:00:00Z"
            path.write_text(json.dumps(saved), encoding="utf-8")
        (folder / "parse-sweep.json").write_text(json.dumps([{"kind": "datasource", "luid": LUID}]), encoding="utf-8")
        totals = {
            "total": 1,
            "both_ok": 1,
            "ours_only": 0,
            "theirs_only": 0,
            "both_fail": 0,
            "invalid": 0,
            "never_downloaded": 0,
        }
        (folder / "parse-sweep-totals.json").write_text(json.dumps(totals), encoding="utf-8")

    def sign_in(site: assess_estate.Site) -> None:
        site.site_id = "other-site" if reads and case == "changed_site" else "test-site"

    monkeypatch.setattr(assess_estate.Site, "sign_in", sign_in)
    monkeypatch.setattr(assess_estate.Site, "get", metadata)
    monkeypatch.setattr(fixtures, "_write_harvest", sweep)
    if case == "failed_engine":
        pipeline.exit_codes["run_estate.py"] = 11
    if case != "missing_receipt":
        monkeypatch.setattr(front, "verified_model", lambda _root, _luid: "Ledger")
    else:
        monkeypatch.setattr(engine_source, "resolve_engine", lambda: tmp_path)
        monkeypatch.setattr(run_estate, "provider_input", lambda *_: None)
        monkeypatch.setattr(run_estate, "provider_output_issue", lambda *_: None)
    assert front.main(["--datasource-id", LUID, "--from-assessment", str(root)]) == expected
    if case in {"other_site", "missing_version", "duplicate"}:
        assert not reads and not pipeline.commands
        return
    assert len(reads) == 2
    download = pipeline.commands[0]
    assert "--skip-download" not in download and "--env" not in download
    assert pipeline.options[-len(pipeline.commands)]["env"]["TABLEAU_SITE"] == "site"
    assert len(pipeline.commands) == (1 if case in {"changed", "changed_site", "changed_commission"} else 2)
    for command in pipeline.commands:
        assert command[command.index("--datasource-id") + 1] == LUID
        assert "--scope-survey" not in command and "--tableau-live-lookup" not in command
    run = Path(download[download.index("--out") + 1])
    manifest = json.loads((run / "run.json").read_bytes())
    assert str(root) not in manifest["front_door"].values()
    assert manifest["scope"]["selection"] == {"datasource_id": LUID}
    assert (manifest["scope"]["source_revision"] == VERSION) == (case != "changed_commission")
    assert run_status._rerun(run, manifest)["command"] is None  # pylint: disable=protected-access


def test_numbered_source_guard_precedes_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """A placeholder accepting output cannot authorize the real numbered path."""
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys)  # pylint: disable=protected-access
    assert front.main(["--assess-only"]) == 0
    root = fixtures._assessment_run(pipeline)  # pylint: disable=protected-access
    _inventory(root, "current")

    def refuse(folder: Path, _allow: object, *, artifacts: tuple, hint: str) -> bool:
        assert hint
        if folder.name.startswith("000-"):
            return False
        assert "run.json" in artifacts and f"assets/{LUID}_Ledger.tds" in artifacts
        return True

    monkeypatch.setattr(front.harvest, "refuse_unignored_output", refuse)
    monkeypatch.setattr(front, "_live_source", lambda *_: pytest.fail("Unexpected live lookup"))
    assert front.main(["--datasource-id", LUID, "--from-assessment", str(root)]) == 1
    assert list(root.parent.glob("*/run.json")) == [root / "run.json"]


@pytest.mark.parametrize("mismatch", [False, True])
def test_inconsistent_live_source_is_not_evidence(monkeypatch: pytest.MonkeyPatch, mismatch: bool) -> None:
    """Reject the wrong authenticated site and contradictory source fields."""

    def raw(_site: object, _method: str, path: str, *_args: object) -> tuple[int, bytes]:
        if path == "/auth/signin":
            identity = {"contentUrl": "wrong" if mismatch else "site", "id": "s1"}
            return 200, json.dumps({"credentials": {"token": "synthetic-test", "site": identity}}).encode()
        source = json.dumps(VERSION).replace("{", '{"updatedAt":"other",')
        return 200, ('{"datasource":' + source + "}").encode()

    monkeypatch.setattr(assess_estate.Site, "_raw", raw)
    with pytest.raises(ValueError):
        front._live_source(fixtures.ENV, VERSION)  # pylint: disable=protected-access
