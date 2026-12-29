"""Offline CLI controls for pre-action verification evidence and next steps (#859)."""

from dataclasses import replace
from pathlib import Path

import pytest

import _desktop_actions as actions
import probe_desktop_query as probe
import refresh_pbip_model as refresh
from test_desktop_actions import (
    _Connection,
    _SNOW_M,
    _expressions,
    _partition,
    _refusal,
    _scope_route,
    _sources,
    _wire_ui_route,
)


def _next_step(out: str) -> str:
    assert out.count("REFRESH:") == 1
    (hint,) = [line for line in out.splitlines() if line.startswith("  next   :")]
    assert "No Refresh, canaries or Save; data unvalidated" in hint
    return hint


@pytest.mark.parametrize(
    "query,field",
    [
        (_SNOW_M.replace("SfServer", "PrivateId"), "server"),
        (_SNOW_M.replace("SfWarehouse", "PrivateId"), "warehouse"),
        (_SNOW_M.replace("SfServer", "T"), "server"),
    ],
)
def test_unresolved_argument(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], query: str, field: str
) -> None:
    """T is also a local binding and cannot resolve to the shared literal."""
    route = _scope_route(
        monkeypatch,
        tmp_path,
        queries={"Flights": query},
        expressions=_expressions() | {"T": '"acct.example"'},
        sources=[_sources()[1]],
        canaries=("Flights",),
    )
    out = _refusal(*route, capsys)
    assert f"Flights: unresolved {field} argument)" in out
    assert not any(token in out for token in ("PrivateId", "SfServer", "SfWarehouse"))
    assert "literal" in _next_step(out) and "trusted" in out


@pytest.mark.parametrize("name", ["SfServer", "SfWarehouse", "unsupported partition mode: DirectQuery"])
def test_nonliteral_expression_gets_generic_hint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """A model-supplied name is not evidence about any connector or mode."""
    route = _scope_route(monkeypatch, tmp_path, expressions=_expressions() | {name: "false"})
    out = _refusal(*route, capsys)
    assert f"{name}: expression is not a literal parameter)" in out
    hint = _next_step(out)
    assert "model owner" in hint and "shared text literal" in hint
    assert not any(token in hint for token in ("Snowflake", "Sql.Database", "Databricks", "DirectQuery"))


@pytest.mark.parametrize(
    "options,fields",
    [
        ('[Role="PrivateRole", Implementation="PrivateVersion"]', "Role, Implementation"),
        ('[Role="PrivateRole"]', "Role"),
        ("[Implementation=PrivateId]", "Implementation"),
        ('[Role="PrivateRole", PrivateKey=true]', None),
        ('[Role=[Implementation="PrivateVersion"]]', None),
        ('[Role="PrivateRole"], false', None),
        ('[PrivateKey="Role"]', None),
    ],
)
def test_recognized_snowflake_options(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    options: str,
    fields: str | None,
) -> None:
    """Even a recognized record refuses; only its allowlisted field names may be disclosed."""
    query = _SNOW_M.replace("), Db", f", {options}), Db")
    route = _scope_route(
        monkeypatch, tmp_path, queries={"Flights": query}, sources=[_sources()[1]], canaries=("Flights",)
    )
    out = _refusal(*route, capsys)
    assert "Private" not in out
    if fields:
        assert f"Flights: unsupported Snowflake.Databases options: {fields})" in out
        hint = _next_step(out)
        assert "Keep" in hint and "escalate" in hint and "role unverified" in hint
    else:
        assert "Flights: not the connector template)" in out and "  next   :" not in out


@pytest.mark.parametrize(
    "modes,changed,evidence",
    [
        ((1, 0), False, "model default mode: DirectQuery"),
        ((0, 1), False, "partition mode: DirectQuery"),
        ((0, 1), True, "CATALOGUE_CHANGED"),
        ((0, 4), False, "TOOL_UNAVAILABLE"),
    ],
)
def test_mode_refusal_requires_a_still_bound_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    modes: tuple[int, int],
    changed: bool,
    evidence: str,
) -> None:
    """Keep real bound_call, error scrubbing and both identity checks around the metadata read."""
    context, args, calls = _wire_ui_route(monkeypatch)
    connection = _Connection([(10, "Orders", 0)], [_partition(mode=modes[1])], default_mode=modes[0])
    bound = probe.BoundDesktop(context.bound.identity, connection.Database)
    catalogues = iter([bound.catalogue, "changed" if changed else bound.catalogue])
    monkeypatch.setattr(connection, "Open", lambda: None, raising=False)
    monkeypatch.setattr(connection, "Close", lambda: None, raising=False)
    monkeypatch.setattr(probe, "_load_adomd", lambda _port: lambda _address: connection)
    monkeypatch.setattr(probe, "desktop_identity", lambda _pid: bound.identity)
    monkeypatch.setattr(probe, "catalogue_id", lambda *_args, **_kwargs: next(catalogues))
    monkeypatch.setattr(refresh, "read_partition_snapshot", actions.read_partition_snapshot)

    context = replace(context, bound=bound)
    assert refresh._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 2  # pylint: disable=protected-access
    out = capsys.readouterr().out
    assert not calls and out.count("REFRESH:") == 1 and "REFRESH: UI_PREFLIGHT_REFUSED" in out
    assert evidence in out and "Snowflake" not in out
    if "DirectQuery" in evidence:
        assert "separate DirectQuery verification" in _next_step(out) and "Import is not proof" in out
    else:
        assert "DirectQuery" not in out and "  next   :" not in out
