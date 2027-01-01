"""One commissioned datasource must survive the run, harvest, engine and model joins."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_estate as estate  # pylint: disable=wrong-import-position
import run_status  # pylint: disable=wrong-import-position
import work_dirs  # pylint: disable=wrong-import-position

LUID = "abcdefab-1234-4321-aaaa-111111111111"
OTHER = "abcdefab-1234-4321-aaaa-222222222222"
SITE_ID = "test-site"
VERSION = {"id": LUID, "name": "Orders", "contentUrl": "Orders", "updatedAt": "2026-01-02T10:00:00Z"}
XML = (Path(__file__).parent / "fixtures" / "Meridian_Custom_SQL_Snowflake.tds").read_bytes()
SQL_ROOT = 'let Source = Sql.Database(#"Server", #"Database"), '
SQL_TABLE = SQL_ROOT + 'Data = Source{[Schema="dbo", Item="Orders"]}[Data] in Data'
SQL_QUERY = SQL_ROOT + 'Result = Value.NativeQuery(Source, "select 1", null, [EnableFolding=true]) in Result'
SNOW_ROOT = 'let Source = Snowflake.Databases(#"Server", #"Warehouse"), '
SNOW_TABLE = (
    SNOW_ROOT + 'Db = Source{[Name="Sales", Kind="Database"]}[Data], '
    'Schema = Db{[Name="dbo", Kind="Schema"]}[Data], '
    'Data = Schema{[Name="Orders", Kind="Table"]}[Data] in Data'
)
SNOW_QUERY = (
    SNOW_ROOT + 'Catalog = Source{[Name="Sales", Kind="Database"]}[Data], '
    'Result = Value.NativeQuery(Catalog, "select 1", null, [EnableFolding=true]) in Result'
)
STARBURST_QUERY = SNOW_QUERY.replace(
    SNOW_ROOT, 'let Source = StarburstPresto.Contents(#"Server", #"Port", [Role=#"Role", Catalog="Sales"]), '
).replace("[Data]", "[NativeData]")


def _write(path: Path, value: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _archive(path: Path, extract: bytes = b"original") -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Source.tds", XML)
        archive.writestr("Data/Orders.hyper", extract)


def _land(run: work_dirs.RunPaths, suffix: str = ".tds", luid: str = LUID) -> Path:
    path = run.assets / f"{luid}_Orders{suffix}"
    if suffix == ".tdsx":
        _archive(path)
    else:
        path.write_bytes(XML)
    _sweep(run, path)
    return path


def _sweep(run: work_dirs.RunPaths, path: Path) -> None:
    entry = {
        "version": 1,
        "status": "established",
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    archive = path.with_suffix(".tdsx")
    raw = archive if archive.exists() else path
    observation = {
        "site_id": SITE_ID,
        "source_revision": VERSION,
        "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
    }
    row = {"kind": "datasource", "luid": LUID, "name": "Orders", "engine_input": entry, "observation": observation}
    _write(run.root / "parse-sweep.json", [row])


def _selection(_engine: Path, assets: Path) -> list[dict]:
    path = sorted(assets.iterdir())[0]
    return [{"name": "Orders", "kind": "datasource", "asset_path": str(path), "legacy_folder": "Orders"}]


def _emit(_engine: Path, assets: Path, bundle: Path, _dax: Path | None) -> tuple[int, str]:
    path = sorted(assets.iterdir())[0]
    asset = {
        "name": "Orders",
        "kind": "datasource",
        "staged_input_path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    manifest = {"source_kind": "LocalFilesSource", "assets": [asset]}
    row = {"name": "Orders", "source_id": str(path), "status": "migrated", "pbip_folder": "pbip/Orders/Orders.pbip"}
    row.update(
        tables=["Orders"],
        connector="sqlserver",
        m_connector="Sql.Database",
        storage_mode="DirectQuery",
        storage_decision={"mode": "DirectQuery", "connector": "Sql.Database"},
    )
    _write(bundle / "input_manifest.json", manifest)
    _write(bundle / "report.json", {"workbooks": [], "datasources": [row], "input_manifest": manifest})
    project = bundle / "pbip" / "Orders"
    _write(project / "Orders.pbip", {"artifacts": [{"report": {"path": "Orders.Report"}}]})
    _write(
        project / "Orders.Report" / "definition.pbir",
        {"datasetReference": {"byPath": {"path": "../Orders.SemanticModel"}}},
    )
    model = project / "Orders.SemanticModel"
    _write(model / "definition.pbism", {})
    tables = model / "definition" / "tables"
    tables.mkdir(parents=True)
    (tables.parent / "model.tmdl").write_text("model Model\nref table Orders\n", encoding="utf-8")
    (tables / "Orders.tmdl").write_text(
        f"table Orders\n\tpartition Orders = m\n\t\tmode: directQuery\n\t\tsource = {SQL_QUERY}\n",
        encoding="utf-8",
    )
    return 0, ""


@pytest.fixture(name="run")
def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> work_dirs.RunPaths:
    scope = {
        "kind": "datasource",
        "server": "https://example.invalid",
        "site": "",
        "site_id": SITE_ID,
        "source_revision": VERSION,
        "selection": {"datasource_id": LUID},
    }
    monkeypatch.setattr(estate, "resolve_run_engine", lambda _: (tmp_path, 0))
    monkeypatch.setattr(estate, "_engine_unit_records", _selection)
    monkeypatch.setattr(estate, "run_engine", _emit)
    monkeypatch.setattr(
        estate,
        "scan_pbir_validity",
        lambda *_a, **_kw: {"status": "OK", "reports_scanned": 1, "reports_invalid": 0, "findings": []},
    )
    return work_dirs.allocate_run("d", repo_root=tmp_path.resolve(), extra_manifest={"scope": scope})


def _args(run: work_dirs.RunPaths) -> list[str]:
    return ["--input", str(run.assets), "--output", str(run.bundle), "--datasource-id", LUID]


@pytest.mark.parametrize("change", ["missing", "receipt"])
def test_model_start_rechecks_the_working_partition(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """An unchanged receipt alone cannot vouch for the current working tree."""
    import engine_source  # pylint: disable=import-outside-toplevel
    import start_migration  # pylint: disable=import-outside-toplevel

    _land(run)
    assert estate.main(_args(run)) == 0
    monkeypatch.setattr(engine_source, "resolve_engine", lambda: run.root)
    assert start_migration.verified_model(run.root, LUID) == "Orders"
    partition = "pbip/Orders/Orders.SemanticModel/definition/tables/Orders.tmdl"
    if change == "missing":
        (run.bundle / partition).unlink()
    else:
        path = run.bundle / "engine-output-receipt.json"
        receipt = json.loads(path.read_bytes())
        next(row for row in receipt["artifacts"] if row["path"] == partition)["sha256"] = "0" * 64
        _write(path, receipt)
    with pytest.raises(start_migration.EvidenceError, match="baseline"):
        start_migration.verified_model(run.root, LUID)


@pytest.mark.parametrize("change", ["revision", "sweep", "companion", "removed_companion"])
def test_model_packaging_requires_the_original_commission(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The same engine-selected TDS cannot vouch for a changed commission or retained archive."""
    import engine_source  # pylint: disable=import-outside-toplevel
    import start_migration  # pylint: disable=import-outside-toplevel

    monkeypatch.setattr(engine_source, "resolve_engine", lambda: run.root)
    manifest = json.loads(run.manifest_path.read_bytes())
    twin = _land(run, ".tdsx")
    _land(run)
    assert estate.main(_args(run)) == 0
    assert start_migration.verified_model(run.root, LUID) == "Orders"
    if change == "revision":
        manifest["scope"]["source_revision"]["updatedAt"] = "2026-01-03T10:00:00Z"
        _write(run.manifest_path, manifest)
    elif change == "sweep":
        sweep = run.root / "parse-sweep.json"
        rows = json.loads(sweep.read_bytes())
        rows[0]["file"] = "other.tds"
        _write(sweep, rows)
    elif change == "companion":
        with zipfile.ZipFile(twin, "a") as archive:
            archive.comment = b"same document, different archive"
    else:
        twin.unlink()
    with pytest.raises(start_migration.EvidenceError):
        start_migration.verified_model(run.root, LUID)


def test_unflagged_datasource_does_not_gain_provenance(run: work_dirs.RunPaths) -> None:
    """The normal workbook worker must not authorize provider delivery implicitly."""
    _land(run)
    assert estate.main(_args(run)[:-2]) == estate.EXIT_PROVENANCE_FAILED
    stamp = json.loads((run.bundle / "source-provenance.json").read_bytes())
    assert stamp["phase"]["status"] == "empty" and not stamp["inputs"]


@pytest.mark.parametrize("shape", ["bare", "archive", "harvested_twins"])
def test_commissioned_bytes_reach_the_native_phase_and_receipt(run: work_dirs.RunPaths, shape: str) -> None:
    """The bare twin wins only when it really is the extracted datasource."""
    if shape == "harvested_twins":
        _land(run, ".tdsx")
    path = _land(run, ".tdsx" if shape == "archive" else ".tds")
    assert estate.main(_args(run)) == 0
    stamp = json.loads((run.bundle / "source-provenance.json").read_bytes())
    assert stamp["phase"] == {"status": "local_only", "errors": []}
    assert stamp["input_count"] == 1
    assert stamp["inputs"] == [
        {
            "input": {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
            "origin": {"match": "packaged_bytes", "datasource_luid": LUID},
        }
    ]
    receipt = json.loads((run.bundle / "engine-output-receipt.json").read_bytes())
    assert (
        receipt["input_manifest_sha256"]
        == hashlib.sha256((run.bundle / "input_manifest.json").read_bytes()).hexdigest()
    )
    phases = json.loads((run.bundle / "phase-timings.json").read_bytes())["phases"]
    assert [p["phase"] for p in phases] == [
        "engine_run",
        "engine_receipt",
        "path_ceiling",
        "provenance",
        "adjudicate",
        "slice_handovers",
    ]
    assert phases[3]["status"] == "local_only" and phases[-1]["count"] == 0
    assert not (run.root / "engine-input").exists()


@pytest.mark.parametrize("change", ["replace_extract", "remove_archive", "add_archive", "wrong_digest"])
def test_download_bytes_must_survive_until_conversion(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Neither a matching extracted TDS nor a freshly pinned archive proves what was downloaded."""
    if change in {"replace_extract", "remove_archive"}:
        _land(run, ".tdsx")
    path = _land(run)
    archive = path.with_suffix(".tdsx")
    if change == "replace_extract":
        _archive(archive, b"replaced")
    elif change == "remove_archive":
        archive.unlink()
    elif change == "add_archive":
        _archive(archive)
    else:
        sweep = run.root / "parse-sweep.json"
        rows = json.loads(sweep.read_bytes())
        rows[0]["observation"]["sha256"] = "0" * 64
        _write(sweep, rows)
    monkeypatch.setattr(estate, "_engine_unit_records", lambda *_: pytest.fail("unverified engine selection"))
    assert estate.main(_args(run)) == estate.EXIT_USAGE


@pytest.mark.parametrize(
    "fault",
    ["missing_site", "missing_revision", "invalid_site", "incomplete_revision", "no_observation", "site", "revision"],
)
def test_provider_independently_requires_assessed_identity(run: work_dirs.RunPaths, fault: str) -> None:
    """Even matching partial records cannot substitute for an exact assessment and observation."""
    _land(run)
    manifest = json.loads(run.manifest_path.read_bytes())
    scope = manifest["scope"]
    sweep = run.root / "parse-sweep.json"
    rows = json.loads(sweep.read_bytes())
    observed = rows[0]["observation"]
    if fault == "missing_site":
        del scope["site_id"]
    elif fault == "missing_revision":
        del scope["source_revision"]
    elif fault == "invalid_site":
        scope["site_id"] = observed["site_id"] = ""
    elif fault == "incomplete_revision":
        del scope["source_revision"]["updatedAt"]
        del observed["source_revision"]["updatedAt"]
    elif fault == "no_observation":
        del rows[0]["observation"]
    elif fault == "site":
        observed["site_id"] = "another"
    else:
        observed["source_revision"]["updatedAt"] = "other"
    _write(run.manifest_path, manifest)
    _write(sweep, rows)
    assert estate.main(_args(run)) == estate.EXIT_USAGE


@pytest.mark.parametrize(
    "extra",
    [
        ["--tableau-live-lookup"],
        ["--scope-survey", "other.json"],
        ["--slice-only"],
        ["--datasource-id", OTHER],
        ["--output", "other"],
    ],
)
def test_illegal_provider_combination(run: work_dirs.RunPaths, extra: list[str]) -> None:
    """No lookup, ambiguous selection or unowned bundle."""
    _land(run)
    if extra[0] == "--output":
        extra = ["--output", str(run.root / "other")]
    assert estate.main([*_args(run), *extra]) == estate.EXIT_USAGE
    assert not (run.bundle / "report.json").exists()


@pytest.mark.parametrize(
    "fault",
    [
        "empty",
        "non_uuid",
        "scope",
        "revision_id",
        "sweep",
        "duplicate",
        "filename",
        "changed",
        "mixed",
        "two_sources",
        "different_twin",
    ],
)
def test_reject_unproven_input_before_engine(run: work_dirs.RunPaths, fault: str) -> None:
    """Names, valid XML and even identical file bytes cannot replace exact inventory."""
    argv = _args(run)
    path = _land(run, luid=OTHER if fault == "filename" else LUID)
    sweep = run.root / "parse-sweep.json"
    rows = json.loads(sweep.read_bytes())
    if fault == "empty":
        path.unlink()
    elif fault == "non_uuid":
        argv[-1] = LUID.replace("-", "")
    elif fault == "scope":
        manifest = json.loads(run.manifest_path.read_bytes())
        manifest["scope"]["selection"] = {"datasource_id": OTHER}
        _write(run.manifest_path, manifest)
    elif fault == "revision_id":
        manifest = json.loads(run.manifest_path.read_bytes())
        manifest["scope"]["source_revision"] = dict(VERSION, id=OTHER)
        rows[0]["observation"]["source_revision"] = dict(VERSION, id=OTHER)
        _write(sweep, rows)
        _write(run.manifest_path, manifest)
    elif fault == "sweep":
        rows[0]["luid"] = OTHER
        _write(sweep, rows)
    elif fault == "duplicate":
        _write(sweep, rows * 2)
    elif fault == "changed":
        path.write_bytes(XML.replace(b"MERIDIAN", b"REPLACED"))
    elif fault == "mixed":
        (run.assets / "Extra.twb").write_bytes(b"<workbook/>")
    elif fault == "two_sources":
        (run.assets / f"{OTHER}_Orders.tds").write_bytes(XML)
    elif fault == "different_twin":
        with zipfile.ZipFile(path.with_suffix(".tdsx"), "w") as archive:
            archive.writestr("Other.tds", XML + b"<!-- different -->")
        _sweep(run, path)
    assert estate.main(argv) == estate.EXIT_USAGE
    assert not (run.bundle / "report.json").exists()


@pytest.mark.parametrize(
    "suffix,content", [(".tds", b"<datasource>"), (".tds", b"<workbook/>"), (".tdsx", XML), (".tdsx", b"not a zip")]
)
def test_wrong_document_even_with_matching_hash(run: work_dirs.RunPaths, suffix: str, content: bytes) -> None:
    """The standalone datasource path cannot process workbooks or malformed exports."""
    path = _land(run, suffix)
    path.write_bytes(content)
    _sweep(run, path)
    assert estate.main(_args(run)) == estate.EXIT_USAGE


@pytest.mark.parametrize("extra", ["Other.tds", "Other.twb"])
def test_archive_cannot_conceal_a_second_document(run: work_dirs.RunPaths, extra: str) -> None:
    """The engine takes the first TDS member, which does not prove uniqueness."""
    path = _land(run, ".tdsx")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(extra, XML)
    _sweep(run, path)
    assert estate.main(_args(run)) == estate.EXIT_USAGE


@pytest.mark.parametrize("rules, ignored", [("/_runs/\n", True), ("!/_runs/\n", False), ("*.json\n*.tds\n", False)])
def test_provider_run_privacy(run: work_dirs.RunPaths, rules: str, ignored: bool) -> None:
    """An intact allocation does not prove the checkout ignores the run."""
    repo = run.root.parent.parent
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(rules, encoding="utf-8")
    _land(run)
    assert estate.main(_args(run)) == (estate.EXIT_OK if ignored else estate.EXIT_USAGE)
    assert (run.bundle / "report.json").exists() == ignored


@pytest.mark.parametrize("fault", ["empty_project", "wrong_report", "workbook_twin", "changed_archive"])
def test_native_project_and_companion_evidence(run: work_dirs.RunPaths, fault: str) -> None:
    """An adjacent PBIR or unchanged bare document cannot substitute for pinned evidence."""
    twin = _land(run, ".tdsx")
    _land(run)
    provider = estate.provider_input(run.assets, run.bundle, LUID, run.root)
    assert estate.main(_args(run)) == 0
    report = json.loads((run.bundle / "report.json").read_bytes())
    assert estate.provider_output_issue(provider, run.bundle, report) is None
    project = run.bundle / "pbip" / "Orders" / "Orders.pbip"
    if fault == "empty_project":
        project.write_bytes(b"")
    elif fault == "wrong_report":
        _write(project, {"artifacts": [{"report": {"path": "Missing.Report"}}]})
    elif fault == "workbook_twin":
        with zipfile.ZipFile(twin, "w") as archive:
            archive.writestr("Other.twb", b"<workbook/>")
    else:
        with zipfile.ZipFile(twin, "a") as archive:
            archive.comment = b"same document, different archive"
    assert estate.provider_output_issue(provider, run.bundle, report) is not None


@pytest.mark.parametrize("mode", ["import", "directQuery", "dual"])
@pytest.mark.parametrize(
    "source, accepted",
    [
        ("#table(type table [], {})", False),
        ('#table({"Id"}, {})', False),
        (SQL_TABLE, True),
        ('let S = Sql.Database("host","db"), T = S{[Item="Orders"]}[Data] in T', False),
        ('let S = Sql.NoSuchFunction("host"), T = S{[Item="Orders"]}[Data] in T', False),
        ('let S = Sql.Database("host","db"), T = #table({"Id"}, {}) in T', False),
        ('#table({"Label"}, {{"StarburstPresto.Contents("}})', False),
        ('#table({"Id"}, {}) // Sql.Database("host","db")', False),
        ('Csv.Document(File.Contents("orders.csv"))', False),
    ],
)
def test_provider_source_evidence(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, mode: str, source: str, accepted: bool
) -> None:
    """Changing storage mode cannot turn a literal into a connector or hide a real source."""
    _land(run)

    def emit(engine: Path, assets: Path, bundle: Path, dax: Path | None) -> tuple[int, str]:
        result = _emit(engine, assets, bundle, dax)
        report = json.loads((bundle / "report.json").read_bytes())
        row = report["datasources"][0]
        row["storage_mode"] = row["storage_decision"]["mode"] = mode[0].upper() + mode[1:]
        _write(bundle / "report.json", report)
        model = bundle / "pbip" / "Orders" / "Orders.SemanticModel"
        (model / "orders.csv").write_text("Id\n1\n", encoding="utf-8")
        (model / "definition" / "tables" / "Orders.tmdl").write_text(
            f"table Orders\n\tpartition Orders = m\n\t\tmode: {mode}\n\t\tsource = {source}\n", encoding="utf-8"
        )
        return result

    monkeypatch.setattr(estate, "run_engine", emit)
    assert estate.main(_args(run)) == (
        estate.EXIT_OK if accepted and mode != "dual" else estate.EXIT_VALIDATION_UNAVAILABLE
    )


@pytest.fixture(name="database")
def _database(run: work_dirs.RunPaths) -> tuple[Path, dict]:
    _land(run)
    _emit(run.root, run.assets, run.bundle, None)
    row = json.loads((run.bundle / "report.json").read_bytes())["datasources"][0]
    return run.bundle / "pbip" / "Orders" / "Orders.SemanticModel", row


@pytest.mark.parametrize(
    "source, before, after",
    [
        (SQL_TABLE, '#"Server"', '"server"'),
        (SQL_TABLE, '#"Database"', '#"Warehouse"'),
        (SQL_TABLE, '#"Database"', '#"Database", [Query="select 1"]'),
        (SQL_TABLE, 'Schema="dbo", Item="Orders"', 'Item="Orders", Schema="dbo"'),
        (SQL_TABLE, "[Data]", "[Name]"),
        (SQL_TABLE, "Source", "Other"),
        (SQL_TABLE, "in Data", "in Source"),
        (SQL_QUERY, "null, ", ""),
        (SQL_QUERY, "true", "false"),
        (SQL_QUERY, '"select 1"', '#"Sql"'),
        (SQL_QUERY, "in Result", ', Data = Result{[Item="Orders"]}[Data] in Data'),
        (SNOW_TABLE, '#"Warehouse"', '#"Database"'),
        (SNOW_TABLE, 'Kind="Schema"', 'Kind="Table"'),
        (SNOW_TABLE, "Schema = Db", "Schema = Source"),
        (SNOW_TABLE, SNOW_TABLE, SNOW_ROOT + 'Db = Source{[Name="Sales", Kind="Database"]}[Data] in Db'),
        (SNOW_QUERY, "NativeQuery(Catalog", "NativeQuery(Source"),
        (SNOW_QUERY, "[Data]", "[NativeData]"),
        (SNOW_QUERY, 'Kind="Database"', 'Kind="Schema"'),
        (
            SNOW_QUERY,
            SNOW_QUERY,
            SNOW_ROOT + 'Result = Value.NativeQuery(Source, "select 1", null, [EnableFolding=true]), '
            'Data = Result{[Name="Sales", Kind="Database"]}[Data] in Data',
        ),
        (STARBURST_QUERY, 'Catalog="Sales"', 'Catalog="Other"'),
        (STARBURST_QUERY, '#"Role"', '"reader"'),
        (STARBURST_QUERY, "[NativeData]", "[Data]"),
    ],
)
def test_provider_rejects_non_native_database_chains(
    database: tuple[Path, dict], source: str, before: str, after: str
) -> None:
    """A known connector and a reachable navigation do not establish a native source."""
    model, row = database
    if source in (SNOW_TABLE, SNOW_QUERY):
        row.update(connector="snowflake", m_connector="Snowflake.Databases")
    elif source == STARBURST_QUERY:
        row.update(connector="starburst", m_connector="StarburstPresto.Contents")
    row["storage_decision"]["connector"] = row["m_connector"]
    path = model / "definition" / "tables" / "Orders.tmdl"
    partition = f"table Orders\n\tpartition Orders = m\n\t\tmode: directQuery\n\t\tsource = {source}\n"
    path.write_text(partition, encoding="utf-8")
    assert estate.standalone_source_issue(model, row) is None
    path.write_text(partition.replace(before, after), encoding="utf-8")
    assert estate.standalone_source_issue(model, row) == "unverified returned database source"


@pytest.mark.parametrize(
    "change",
    [
        {"storage_mode": "Import"},
        {"storage_decision": None},
        {"storage_decision": {"mode": "Import", "connector": "Sql.Database"}},
        {"storage_decision": {"mode": "DirectQuery", "connector": "Snowflake.Databases"}},
        {"storage_mode": "Import", "storage_decision": {"mode": "Import", "connector": "Sql.Database"}},
    ],
)
def test_database_mode_requires_matching_native_evidence(database: tuple[Path, dict], change: dict) -> None:
    """Neither the partition, the native row nor its storage decision may overrule a disagreement."""
    model, row = database
    assert estate.standalone_source_issue(model, row) is None
    assert estate.standalone_source_issue(model, row | change) == "unverified returned database source"


@pytest.mark.parametrize("keep_source", [False, True])
def test_provider_needs_a_source_partition(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, keep_source: bool
) -> None:
    """A real sibling cannot certify an unfinished source table."""
    _land(run)

    def emit(engine: Path, assets: Path, bundle: Path, dax: Path | None) -> tuple[int, str]:
        result = _emit(engine, assets, bundle, dax)
        tables = bundle / "pbip" / "Orders" / "Orders.SemanticModel" / "definition" / "tables"
        if not keep_source:
            (tables / "Orders.tmdl").unlink()
        (tables / "Stub.tmdl").write_text(
            "table Stub\n\tpartition Stub = m\n\t\tsource = #table(type table [], {})\n", encoding="utf-8"
        )
        return result

    monkeypatch.setattr(estate, "run_engine", emit)
    assert estate.main(_args(run)) == estate.EXIT_VALIDATION_UNAVAILABLE
    snapshot, _ = run_status.build_status(run.root, workspace=True)
    assert snapshot["units"][0]["stage"] == "failed"
    assert snapshot["recorded_failures"][0]["last_observed"]["exit_code"] == 13
    assert "Dispatch" not in snapshot["next_action"]["headline"]


def test_interrupted_model_rerun_invalidates_success(run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    """A previous adjudication cannot authorize a replacement engine output."""
    _land(run)
    assert estate.main(_args(run)) == 0
    assert run_status.model_conversion_passed(run.root)
    snapshot, _ = run_status.build_status(run.root)
    assert "Dispatch" not in snapshot["next_action"]["headline"]

    def stop(*_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(estate, "run_engine", stop)
    with pytest.raises(KeyboardInterrupt):
        estate.main([*_args(run), "--accept-engine-version-change"])
    assert not run_status.model_conversion_passed(run.root)
    snapshot, _ = run_status.build_status(run.root)
    assert snapshot["units"][0]["stage"] == "unknown"
    assert "Dispatch" not in snapshot["next_action"]["headline"]


@pytest.mark.parametrize("native_exit", [17, 0])
def test_failed_engine_replaces_stale_model_history(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, native_exit: int
) -> None:
    """A rerun that fails or yields unreadable evidence cannot inherit the first verdict."""
    _land(run)
    assert estate.main(_args(run)) == 0
    assert run_status.model_conversion_passed(run.root)

    def fail(*_args: object) -> tuple[int, str]:
        if not native_exit:
            (run.bundle / "input_manifest.json").write_bytes(b"{")
        return native_exit, ""

    monkeypatch.setattr(estate, "run_engine", fail)
    assert estate.main([*_args(run), "--accept-engine-version-change"]) == estate.EXIT_ENGINE_FAILED
    assert not run_status.model_conversion_passed(run.root)
    phases = json.loads((run.bundle / "phase-timings.json").read_bytes())["phases"]
    assert [p["phase"] for p in phases] == ["engine_run"]
    snapshot, _ = run_status.build_status(run.root, workspace=True)
    assert snapshot["units"][0]["stage"] == "failed"
    (failure,) = snapshot["recorded_failures"]
    assert failure["phase"] == "engine_run" and failure["last_observed"]["exit_code"] == native_exit
    assert snapshot["next_action"]["gate"] == "engine_run"


def test_failed_provider_engine_outranks_timing_failure(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A timing write refusal leaves the native engine failure in control."""
    _land(run)

    def refuse(*_args: object) -> None:
        raise OSError("private path")

    monkeypatch.setattr(estate, "run_engine", lambda *_args: (17, ""))
    monkeypatch.setattr(estate, "write_phase_record", refuse)
    assert estate.main(_args(run)) == estate.EXIT_ENGINE_FAILED
    assert "ENGINE: phase timings not persisted" in caplog.text and "private path" not in caplog.text
    assert not run_status.model_conversion_passed(run.root)


def test_empty_shipping_model_cannot_ride_on_pristine_model(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The assessed partitions must be in the actual bound model."""
    _land(run)

    def emit(engine: Path, assets: Path, bundle: Path, dax: Path | None) -> tuple[int, str]:
        result = _emit(engine, assets, bundle, dax)
        definition = Path("Orders.SemanticModel") / "definition" / "tables"
        baseline = bundle / "semantic_models" / definition
        baseline.mkdir(parents=True)
        (bundle / "pbip" / "Orders" / definition / "Orders.tmdl").rename(baseline / "Orders.tmdl")
        return result

    monkeypatch.setattr(estate, "run_engine", emit)
    assert estate.main(_args(run)) == estate.EXIT_VALIDATION_UNAVAILABLE


@pytest.mark.parametrize(
    "fault", ["sha256", "size_bytes", "duplicate", "workbook", "source_id", "changed", "fallback", "unit", "no_model"]
)
def test_engine_exit_zero_is_not_provider_proof(
    run: work_dirs.RunPaths, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """Do not publish a success record or advance to adjudication for wrong or missing output."""
    path = _land(run)

    def emit(engine: Path, source: Path, bundle: Path, dax: Path | None) -> tuple[int, str]:
        result = _emit(engine, source, bundle, dax)
        report = json.loads((run.bundle / "report.json").read_bytes())
        row = report["datasources"][0]
        assets = report["input_manifest"]["assets"]
        if fault in ("sha256", "size_bytes"):
            assets[0][fault] = "0" * 64 if fault == "sha256" else len(XML) + 1
        elif fault == "duplicate":
            assets.append(assets[0])
        elif fault == "workbook":
            report["workbooks"].append({"name": "Orders"})
        elif fault == "source_id":
            row["source_id"] = str(path.with_name(f"{OTHER}_Orders.tds"))
        elif fault == "changed":
            path.write_bytes(XML + b"\n")
        elif fault == "fallback":
            row["status"] = "fallback"
        elif fault == "unit":
            row["pbip_folder"] = "pbip/u0001/u0001.pbip"
        elif fault == "no_model":
            (run.bundle / "pbip" / "Orders" / "Orders.SemanticModel" / "definition" / "model.tmdl").unlink()
        _write(run.bundle / "input_manifest.json", report["input_manifest"])
        _write(run.bundle / "report.json", report)
        return result

    monkeypatch.setattr(estate, "run_engine", emit)
    assert estate.main(_args(run)) == estate.EXIT_PROVENANCE_FAILED
    stamp = json.loads((run.bundle / "source-provenance.json").read_bytes())
    assert stamp["phase"]["status"] == "failed" and stamp["inputs"] == []
    phases = json.loads((run.bundle / "phase-timings.json").read_bytes())["phases"]
    assert phases[-1]["phase"] == "provenance" and phases[-1]["status"] == "failed"
