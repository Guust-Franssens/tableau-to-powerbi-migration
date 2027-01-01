"""Offline controls for selecting one published source without collecting its consumers."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import socket
import sqlite3
import sys
from types import SimpleNamespace
import urllib.request

import pytest
import test_start_migration as fixtures

import download_model_source as worker
import engine_source
import harvest_estate_assets as harvest
import run_estate
import run_status
import start_migration as front

LUID = fixtures.DATASOURCE
VERSION = {"id": LUID, "name": "Ledger", "contentUrl": "Ledger", "updatedAt": "2026-01-02T10:00:00Z"}
SITE_ID = "test-site"
DOWNLOAD = b"synthetic bytes\x00\xff"
IDENTITY = {"site_id": SITE_ID, "source_revision": VERSION}
OBSERVATION = dict(IDENTITY, sha256=hashlib.sha256(DOWNLOAD).hexdigest())


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Unexpected network or worker launch")

    monkeypatch.setattr(urllib.request, "urlopen", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(harvest, "run_watched", deny)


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


def _inventory(root: Path, case: str, site: str = "site") -> None:
    inventory = root / "assessment" / "raw" / "datasources.json"
    inventory.parent.mkdir(exist_ok=True)
    row = dict(VERSION, updatedAt=None) if case == "missing_version" else VERSION
    if case == "raw_substitution":
        row = dict(VERSION, contentUrl="Substitute", updatedAt="other")
    rows = [row, dict(row, id=LUID.upper(), updatedAt="other")] if case == "duplicate" else [row]
    inventory.write_text(json.dumps(rows), encoding="utf-8")
    path = root / "assessment" / "assessment.json"
    document = json.loads(path.read_bytes())
    if case != "legacy":
        document["standalone_sources"] = {
            "site_id": SITE_ID,
            "site": site,
            "assessed_at": "other" if case == "stale_date" else "2026-01-01T00:00:00Z",
            "datasources": [VERSION, VERSION] if case == "duplicate_projection" else [VERSION],
        }
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("current", 0),
        ("other_site", 3),
        ("missing_version", 3),
        ("duplicate", 3),
        ("duplicate_projection", 3),
        ("raw_substitution", 3),
        ("legacy", 3),
        ("stale_date", 3),
        ("changed", 3),
        ("changed_site", 3),
        ("changed_commission", 3),
        ("no_observation", 3),
        ("no_digest", 3),
        ("invalid_digest", 3),
        ("extra_field", 3),
        ("failed_engine", 1),
        ("missing_receipt", 3),
    ],
)
def test_standalone_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, case: str, expected: int
) -> None:
    """Only an exact observation of the frozen assessment can reach conversion."""
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys)  # pylint: disable=protected-access
    assert front.main(["--assess-only"]) == 0
    root = fixtures._assessment_run(pipeline)  # pylint: disable=protected-access
    _inventory(root, case)
    if case == "other_site":
        monkeypatch.setattr(front, "resolve_env", lambda _: dict(fixtures.ENV, TABLEAU_SITE="other"))
    pipeline.commands.clear()

    def sweep(folder: Path, **_kwargs: str) -> None:
        if case == "changed_commission":
            path = folder / "run.json"
            saved = json.loads(path.read_bytes())
            saved["scope"]["source_revision"]["updatedAt"] = "2026-01-03T10:00:00Z"
            path.write_text(json.dumps(saved), encoding="utf-8")
        observations = {
            "changed": dict(OBSERVATION, source_revision=dict(VERSION, updatedAt="other")),
            "changed_site": dict(OBSERVATION, site_id="another"),
            "no_digest": IDENTITY,
            "invalid_digest": dict(OBSERVATION, sha256="z" * 64),
            "extra_field": dict(OBSERVATION, other="unexpected"),
        }
        row = {"kind": "datasource", "luid": LUID}
        if case != "no_observation":
            row["observation"] = observations.get(case, OBSERVATION)
        (folder / "parse-sweep.json").write_text(json.dumps([row]), encoding="utf-8")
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
    if case in {
        "other_site",
        "missing_version",
        "duplicate",
        "duplicate_projection",
        "raw_substitution",
        "legacy",
        "stale_date",
    }:
        assert not pipeline.commands
        assert "Reassess this site" in capsys.readouterr().err
        return
    download = pipeline.commands[0]
    assert "--skip-download" not in download and "--env" not in download
    assert pipeline.options[-len(pipeline.commands)]["env"]["TABLEAU_SITE"] == "site"
    assert len(pipeline.commands) == (2 if case in {"current", "failed_engine", "missing_receipt"} else 1)
    for command in pipeline.commands:
        assert command[command.index("--datasource-id") + 1] == LUID
        assert "--scope-survey" not in command and "--tableau-live-lookup" not in command
    run = Path(download[download.index("--out") + 1])
    manifest = json.loads((run / "run.json").read_bytes())
    assert str(root) not in manifest["front_door"].values()
    assert manifest["scope"]["selection"] == {"datasource_id": LUID}
    assert manifest["scope"]["site_id"] == SITE_ID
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
        assert "scratch/model-download.part" in artifacts
        return True

    monkeypatch.setattr(front.harvest, "refuse_unignored_output", refuse)
    assert front.main(["--datasource-id", LUID, "--from-assessment", str(root)]) == 1
    assert list(root.parent.glob("*/run.json")) == [root / "run.json"]


def test_changed_scope_after_preflight_cannot_start_harvest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """The parent must use its admitted values instead of adopting the latest on-disk scope."""
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys)  # pylint: disable=protected-access
    assert front.main(["--assess-only"]) == 0
    source = fixtures._assessment_run(pipeline)  # pylint: disable=protected-access
    _inventory(source, "current")
    pipeline.commands.clear()

    def observe(event: dict) -> None:
        if event.get("stage") == "preflight":
            path = next(source.parent.glob("*-model-*/run.json"))
            manifest = json.loads(path.read_bytes())
            manifest["scope"]["site_id"] = "changed"
            path.write_text(json.dumps(manifest), encoding="utf-8")

    assert front.main(["--datasource-id", LUID, "--from-assessment", str(source)], observer=observe) == 3
    assert not pipeline.commands


@pytest.mark.parametrize(
    "case",
    ["default", "duplicate", "redacted", "missing", "missing_id", "wrong_url", "duplicate_id", "aba", "catalogue"],
)
def test_assessment_projection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    """Incomplete identity removes model capability, not ordinary full-site assessment."""
    assess = worker.assess_estate
    env = dict(fixtures.ENV, TABLEAU_SITE="")
    ids = iter([SITE_ID, "changed", SITE_ID])

    def raw(_site: object, _method: str, path: str, *_args: object) -> tuple[int, bytes]:
        if path == "/auth/signout":
            return 204, b""
        assert path == "/auth/signin"
        identity = {"contentUrl": "wrong" if case == "wrong_url" else "", "id": next(ids)}
        if case == "missing":
            identity.pop("contentUrl")
        if case == "missing_id":
            identity.pop("id")
        text = json.dumps({"credentials": {"token": "test-token", "site": identity}})
        if case == "duplicate_id":
            text = text.replace('"id":', '"id":"other","id":')
        return 200, text.encode()

    def collect(site: object, _survey: object, *, catalogue: bool, **_kwargs: object) -> dict:
        if case == "aba":
            site.sign_in()
            site.sign_in()
        sources = [dict(VERSION, name="test-token")] if case == "redacted" else [VERSION]
        if case == "duplicate":
            sources.append(dict(VERSION, id=LUID.upper()))
        return {
            "catalogue": catalogue,
            "workbooks": [{"id": "book", "name": "Book"}],
            "datasources": sources,
            "structure_by_name": {},
            **dict.fromkeys(
                ("views", "projects", "groups", "permissions", "subscriptions", "alerts", "custom_views", "flows"), []
            ),
        }

    monkeypatch.setattr(assess.Site, "_raw", raw)
    monkeypatch.setattr(assess, "resolve_env", lambda _path: env)
    monkeypatch.setattr(assess, "env_source", lambda *_: "test")
    monkeypatch.setattr(assess, "collect", collect)
    argv = ["assess_estate.py", "--out", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", argv + (["--catalogue-only"] if case == "catalogue" else []))
    assert assess.main() == 0
    text = (tmp_path / "assessment.json").read_text(encoding="utf-8")
    assert "test-token" not in text
    projection = json.loads(text).get("standalone_sources")
    if case in {"default", "duplicate", "redacted"}:
        con = sqlite3.connect(tmp_path / "estate.db")
        try:
            date = con.execute("SELECT assessed_at FROM assessment_run").fetchone()[0]
        finally:
            con.close()
        assert projection == {
            "site_id": SITE_ID,
            "site": "",
            "assessed_at": date,
            "datasources": [VERSION] if case == "default" else [],
        }
    else:
        assert projection is None


TOKEN = "synthetic-worker-session"


class _Transfer:
    """One fake authenticated transport plus the two native fetcher operations."""

    def __init__(self, case: str) -> None:
        self.case = case
        self.root: Path | None = None
        self.events: list[str] = []

    def watched(self, command: list[str], child: dict, **options: object) -> harvest.WatchedRun:
        """Intercept the actual watched child launch and run it with a synthetic transport."""
        assert Path(command[2]).name == "download_model_source.py" and self.root is None
        self.root = Path(command[4])
        assert command[3:] == ["--run", str(self.root), "--datasource-id", LUID]
        assert child["TABLEAU_SITE"] == ""
        assert options["timeout"] >= 30 + 4 * 120 + 4 * 300 + 3 * 60
        if self.case == "timeout":
            (self.root / harvest.MODEL_STAGE).write_bytes(b"partial")
            return harvest.WatchedRun(None, TOKEN, TOKEN, 1, "ceiling", TOKEN, False)
        if self.case == "oversized":
            return harvest.WatchedRun(0, json.dumps(OBSERVATION) + " " * 16384, TOKEN, 1, "", "", False)
        if self.case == "invalid_digest":
            return harvest.WatchedRun(0, json.dumps(dict(OBSERVATION, sha256="a" * 63)), TOKEN, 1, "", "", False)
        fake = SimpleNamespace(download_datasource=self.download, save_outputs=self.save)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(worker.assess_estate.urllib.request, "urlopen", self.urlopen)
            patch.setattr(worker, "_fetcher", lambda: fake)
            patch.setattr(sys, "argv", command[2:])
            if self.case == "changed_worker_id":
                patch.setattr(sys, "argv", [*command[2:-1], fixtures.EXTRA_WORKBOOK])
            if self.case == "worker_guard":
                patch.setattr(harvest, "refuse_unignored_output", lambda *_args, **_kwargs: True)
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = worker.main()
        assert not err.getvalue()
        assert out.getvalue() == "" if code else json.loads(out.getvalue()) == OBSERVATION
        return harvest.WatchedRun(code, out.getvalue(), TOKEN, 1, "", "", False)

    def urlopen(self, request: urllib.request.Request, timeout: float) -> BytesIO:
        """Exercise the worker's actual Site, independent of collection-time module replacement."""
        assert timeout == harvest.ENGINE_SIGNIN_TIMEOUT_SECONDS
        prefix = fixtures.ENV["TABLEAU_SERVER_URL"] + "/api/3.21"
        path = request.full_url.removeprefix(prefix)
        status = 200
        if path == "/auth/signin":
            self.events.append("signin")
            site = {"contentUrl": "" if self.case != "wrong_url" else "wrong", "id": SITE_ID}
            if self.case == "wrong_site" or self.events.count("signin") == 2:
                site["id"] = "another"
            text = json.dumps({"credentials": {"token": TOKEN, "site": site}})
        else:
            assert request.get_header("X-tableau-auth") == TOKEN
            if path == "/auth/signout":
                self.events.append("signout")
                text = ""
            else:
                assert path == f"/sites/{SITE_ID}/datasources/{LUID}"
                self.events.append("read")
                after = self.events.count("read") == 2
                text = json.dumps({"datasource": VERSION})
                if self.case == "expiry" and after:
                    status, text = 401, '{"error":{"code":"401002"}}'
                if self.case == "duplicate_field":
                    text = text.replace('"id":', '"id":"other","id":')
                if self.case == "before" or (after and self.case == "after"):
                    text = text.replace(VERSION["updatedAt"], "different")
        response = BytesIO(text.encode())
        response.status = status
        return response

    def download(self, *args: str, **kwargs: object) -> None:
        """Record the exact token handed to the canonical API, never a reauthentication callback."""
        self.events.append("download")
        assert args == (fixtures.ENV["TABLEAU_SERVER_URL"], "3.21", SITE_ID, TOKEN, LUID)
        stage = self.root / harvest.MODEL_STAGE
        assert stage.parent == self.root / "scratch"
        assert kwargs == {
            "include_extract": True,
            "reauth": None,
            "dest": stage,
            "timeout": harvest.ENGINE_READ_TIMEOUT_SECONDS,
        }
        assert not any((self.root / "assets").iterdir())
        stage.write_bytes(DOWNLOAD)
        if self.case == "native_failure":
            print(TOKEN)
            print(fixtures.ENV["TABLEAU_PAT_SECRET"], file=sys.stderr)
            raise RuntimeError(TOKEN)

    def save(self, raw: bytes, path: str, name: str, *, kind: str) -> None:
        """Materialization is allowed only after both metadata observations match."""
        self.events.append("save")
        assert raw == DOWNLOAD and name == "Ledger" and kind == "datasource"
        assert Path(path) == self.root / "assets" / f"{LUID}_Ledger.tdsx"
        Path(path).with_suffix(".tds").write_bytes(raw)
        if self.case == "partial_save":
            raise ValueError(TOKEN)


@pytest.mark.parametrize(
    "case",
    [
        "current",
        "wrong_site",
        "wrong_url",
        "before",
        "after",
        "expiry",
        "duplicate_field",
        "native_failure",
        "partial_save",
        "timeout",
        "oversized",
        "invalid_digest",
        "changed_worker_id",
        "changed_harvest_id",
        "worker_guard",
    ],
)
def test_watched_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, case: str
) -> None:
    """Run both child entry points in process; no external sign-in, parser or engine."""
    env = dict(fixtures.ENV, TABLEAU_SITE="")
    pipeline = fixtures._Pipeline(monkeypatch, tmp_path, capsys, env_values=env)  # pylint: disable=protected-access
    assert front.main(["--assess-only"]) == 0
    source = fixtures._assessment_run(pipeline)  # pylint: disable=protected-access
    _inventory(source, case, "")
    stages = []
    transfer = _Transfer(case)
    monkeypatch.setattr(harvest, "resolve_env", lambda: env)
    monkeypatch.setattr(worker, "resolve_env", lambda: env)
    monkeypatch.setattr(harvest, "engine_scripts_dir", lambda: tmp_path)
    monkeypatch.setattr(harvest, "record_engine_inputs", lambda *_: None)
    monkeypatch.setattr(harvest, "parse_asset", lambda *_: ({"ok": True}, {"ok": True}))
    monkeypatch.setattr(front, "verified_model", lambda *_: "Ledger")

    def child(
        name: str, _index: int, command: list[str], _env: dict, output: Path, **_kwargs: object
    ) -> front.StageResult:
        stages.append(name)
        code = 0
        if name == "harvest":
            args = command[3:]
            if case == "changed_harvest_id":
                args[-1] = fixtures.EXTRA_WORKBOOK
            with monkeypatch.context() as patch:
                patch.setattr(sys, "argv", args)
                code = harvest.main()
        return front.StageResult(name, code, output)

    monkeypatch.setattr(front, "_run_child", child)
    monkeypatch.setattr(harvest, "run_watched", transfer.watched)
    result = front.main(["--datasource-id", LUID, "--from-assessment", str(source)])
    assert result == (0 if case == "current" else 1)
    assert stages == (["harvest", "bundle"] if case == "current" else ["harvest"])
    if case == "changed_harvest_id":
        assert transfer.root is None
        return
    root, events = transfer.root, transfer.events
    assert root is not None
    assert not (root / harvest.MODEL_STAGE).exists()
    if case == "current":
        assert events == ["signin", "read", "download", "read", "signout", "save"]
        assert json.loads((root / "parse-sweep.json").read_bytes())[0]["observation"] == OBSERVATION
    else:
        assert not any((root / "assets").iterdir())
        assert not (root / "parse-sweep.json").exists()
        assert events.count("save") == int(case == "partial_save")
        if case in {"changed_worker_id", "timeout", "oversized", "invalid_digest", "worker_guard"}:
            assert not events
        else:
            assert events.count("signin") == events.count("signout") == 1
            assert events.count("download") == int(case in {"after", "expiry", "native_failure", "partial_save"})
    captured = capsys.readouterr()
    logs = captured.out + captured.err + (root / "run.json").read_text(encoding="utf-8")
    assert TOKEN not in logs and env["TABLEAU_PAT_SECRET"] not in logs
