"""Focused tests for the explicit UI route's child protocol and engine completion authority."""

# The test module intentionally exercises private orchestration seams; assertions belong in tests,
# and the fake reader mirrors ADOMD.NET's PascalCase API rather than a Python naming convention.
# pylint: disable=missing-function-docstring,protected-access,too-many-lines

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import ctypes
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

import _desktop_actions as actions
import _desktop_details as details
import _verdict
import open_desktop
import probe_desktop_query as query_probe
import refresh_pbip_model
from _desktop_observer import (
    DesktopWindow,
    DialogFinding,
    Observation,
)
from _desktop_actions import (
    ActionResult,
    CompletionResult,
    DesktopActionError,
    PartitionSnapshot,
    SourcePartition,
    _read_action_output,
    _snapshot_from_connection,
    check_completion,
    invoke_desktop_action,
)
from refresh_pbip_model import UIRefreshContext, _ui_observer_state, _wait_for_engine_completion

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Desktop UIA qualification is Windows-only")


BASELINE = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def _ready_bridge() -> dict:
    return {
        "status": "ready",
        "instances": [
            {
                "pid": 123,
                "bridgeStatus": "connected",
                "currentFilePath": str(Path.cwd() / "model.pbip"),
                "hasUnsavedChanges": False,
            }
        ],
    }


def _busy_bridge(delay: object = 250) -> dict:
    return {
        "status": "error",
        "instances": [
            {
                "pid": 123,
                "bridgeStatus": "error",
                "error": {
                    "code": "BRIDGE_ERROR",
                    "message": "Another operation is already in progress",
                    "retryable": True,
                    "retryAfterMs": delay,
                },
            }
        ],
    }


@pytest.fixture(name="bridge_clock")
def _bridge_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    clock = [100.0]
    monkeypatch.setattr(refresh_pbip_model.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(refresh_pbip_model.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    monkeypatch.setattr(refresh_pbip_model, "_ui_desktop_alive", lambda _pid: True)
    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_command", lambda: ["controlled-bridge"])
    return clock


@pytest.mark.parametrize("pending", ["not_connected"])
def test_bridge_readiness_positive_controls_and_no_blind_sleep(
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float], pending: str | None
) -> None:
    payloads = [_ready_bridge()]
    if pending:
        payloads.insert(0, _busy_bridge() if pending == "busy" else {"status": "not_connected", "instances": []})
    calls = []

    def status(_command, pid, deadline):
        calls.append((pid, deadline))
        return payloads.pop(0)

    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_status", status)
    assert refresh_pbip_model._wait_ui_bridge(123, 160)["bridgeStatus"] == "connected"
    assert calls == [(123, 160)] * (2 if pending else 1)
    assert bridge_clock[0] == 100 + (0.25 if pending == "busy" else 0.5 if pending else 0)


@pytest.mark.parametrize("delay", [True, "250", float("inf")])
def test_bridge_readiness_refuses_invalid_busy_retry_metadata(delay: object) -> None:
    with pytest.raises(DesktopActionError):
        refresh_pbip_model._bridge_readiness_result(_busy_bridge(delay), 123)


@pytest.mark.parametrize(
    "change",
    ["top_error", "wrong_field", "path", "relative", "duplicate", "instance_error"],
)
def test_bridge_readiness_requires_both_positive_fields_and_exact_pid_file(change: str) -> None:
    payload = _ready_bridge()
    instance = payload["instances"][0]
    if change == "top_error":
        payload["status"] = "error"
    elif change == "wrong_pid":
        instance["pid"] = 456
    elif change == "bool_pid":
        instance["pid"] = True
    elif change == "wrong_field":
        instance["bridgeStatus"] = "ready"
    elif change in ("path", "relative"):
        instance["currentFilePath"] = "" if change == "path" else "relative.pbip"
    elif change == "duplicate":
        payload["instances"].append(dict(instance))
    else:
        instance["error"] = {"code": "BRIDGE_ERROR"}
    with pytest.raises(DesktopActionError):
        refresh_pbip_model._bridge_readiness_result(payload, 123)


@pytest.mark.parametrize(
    "field,value",
    [
        ("retryable", False),
        ("retryable", 1),
        ("code", "CREDENTIAL_REQUIRED"),
        ("message", "unknown error"),
    ],
)
def test_bridge_readiness_never_retries_terminal_or_unrecognized_errors(field: str, value: object) -> None:
    payload = _busy_bridge()
    payload["instances"][0]["error"][field] = value
    with pytest.raises(DesktopActionError):
        refresh_pbip_model._bridge_readiness_result(payload, 123)


@pytest.mark.parametrize("late_ready", [False, True])
def test_bridge_readiness_deadline_never_resets_or_accepts_late_ready(
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float], late_ready: bool
) -> None:
    calls = []

    def status(_command, pid, deadline):
        calls.append((pid, deadline))
        if late_ready:
            bridge_clock[0] = deadline
            return _ready_bridge()
        return _busy_bridge(100000)

    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_status", status)
    with pytest.raises(TimeoutError):
        refresh_pbip_model._wait_ui_bridge(123, 102.25)
    assert bridge_clock[0] == 102.25
    assert calls == [(123, 102.25)] * (1 if late_ready else 3)


def test_bridge_readiness_process_gone_never_calls_status(
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float]
) -> None:
    monkeypatch.setattr(refresh_pbip_model, "_ui_desktop_alive", lambda _pid: False)
    monkeypatch.setattr(
        refresh_pbip_model, "_ui_bridge_status", lambda *_args: pytest.fail("status after process gone")
    )
    with pytest.raises(DesktopActionError, match="gone"):
        refresh_pbip_model._wait_ui_bridge(123, bridge_clock[0] + 60)


@pytest.mark.parametrize("outcome", ["ready"])
def test_ui_main_readiness_gate_precedes_cache_and_never_uses_legacy_bridge(
    monkeypatch: pytest.MonkeyPatch, outcome: str, capsys: pytest.CaptureFixture[str]
) -> None:
    context, _args, calls = _wire_ui_route(monkeypatch, no_save=True)
    instance = _ready_bridge()["instances"][0]
    sequence = []

    def wait(pid, deadline):
        assert pid == 123 and deadline > 0
        sequence.append("readiness")
        if outcome == "timeout":
            raise TimeoutError
        if outcome == "terminal":
            raise DesktopActionError("private customer error must not print")
        return instance

    def cache(pid, **kwargs):
        assert pid == 123 and kwargs == {"instance": instance}
        assert sequence == ["readiness"]
        sequence.append("cache")
        return Path("missing-cache.abf")

    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", wait)
    monkeypatch.setattr(
        refresh_pbip_model,
        "_ui_bridge_status",
        lambda *_args: _ready_bridge(),
    )
    monkeypatch.setattr(refresh_pbip_model, "cache_file", cache)
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    monkeypatch.setattr(
        refresh_pbip_model,
        "_credential_state",
        lambda _pid, **_kwargs: Observation(pid="123", process_started_at="456", target_window=root),
    )
    monkeypatch.setattr(refresh_pbip_model, "discover_port", lambda _pid: 49157)
    monkeypatch.setattr(refresh_pbip_model, "bind_desktop", lambda *_args, **_kwargs: context.bound)
    # No mode flag: Desktop's own UI Refresh is the default route.
    result = refresh_pbip_model.main(["--pid", "123", "--no-save"])
    assert result == (0 if outcome == "ready" else 3)
    assert calls == (["Refresh", "canaries"] if outcome == "ready" else [])
    assert sequence == (["readiness", "cache"] if outcome == "ready" else ["readiness"])
    output = capsys.readouterr().out
    assert "private customer" not in output
    if outcome == "timeout":
        assert output.index("REFRESH: TIMEOUT") < output.index("bridge diagnostic")


def test_ui_refresh_requires_explicit_pid_before_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", lambda *_args: pytest.fail("bridge discovery"))
    with pytest.raises(SystemExit) as stopped:
        refresh_pbip_model.main(["--ui-refresh"])
    assert stopped.value.code == 2


@pytest.mark.parametrize("operation_seconds,expected", [(10, 110.0)])
def test_ui_main_caps_readiness_at_sixty_seconds_and_original_operation_deadline(
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float], operation_seconds: int, expected: float
) -> None:
    deadlines = []

    def wait(_pid, deadline):
        deadlines.append(deadline)
        raise TimeoutError

    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", wait)
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", lambda _pid: Observation())
    assert (
        refresh_pbip_model.main(
            ["--pid", "123", "--ui-refresh", "--refresh-absolute-timeout-seconds", str(operation_seconds)]
        )
        == 3
    )
    assert deadlines == [expected] and bridge_clock[0] == 100


@pytest.fixture(name="ui_refresh_route")
def _ui_refresh_route(  # pylint: disable=too-many-locals
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float]
):
    context, _args, actions_seen = _wire_ui_route(monkeypatch)
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    ready = Observation(pid="123", process_started_at="456", target_window=root)
    controls = {
        "initial": _ready_bridge()["instances"][0],
        "observer": ready,
        "late": None,
        "deadline": 160.0,
    }
    events = []
    bridge_operations = []

    def phase(name):
        events.append(name)
        if controls["late"] == name:
            bridge_clock[0] = controls["deadline"]

    def wait(pid, deadline):
        assert pid == 123 and deadline == controls["deadline"]
        phase("initial")
        return controls["initial"]

    def observe(pid, **kwargs):
        assert pid == 123 and 0 < kwargs["timeout_s"] <= 8
        assert "expected_process_start" not in kwargs
        phase("observer")
        return controls["observer"]

    def bridge(command, pid, deadline, **kwargs):
        assert pid == 123 and command == ["controlled-bridge"]
        operation = kwargs.get("operation", "status")
        bridge_operations.append(operation)
        if operation == "reload":
            phase("reload")
            return {"status": "ok", "pid": 123, "result": {"success": True}}
        assert operation == "status"
        if actions_seen and actions_seen[-1] == "Save":
            assert deadline > bridge_clock[0]
            phase("post_save_status")
        else:
            assert deadline == controls["deadline"]
            pytest.fail("unexpected bridge status before Save")
        return {"status": "ready", "instances": [controls["initial"]]}

    def cache(pid, *, instance):
        assert pid == 123 and instance is controls["initial"]
        phase("post_save_cache" if actions_seen and actions_seen[-1] == "Save" else "cache")
        return Path("missing-cache.abf")

    def port(pid):
        assert pid == 123
        phase("port")
        return 49157

    def bind(pid, *, supplied_port):
        assert pid == 123 and supplied_port == 49157
        phase("bind")
        return context.bound

    def identity(*_args):
        phase("identity")
        return True

    original_snapshot = refresh_pbip_model.read_partition_snapshot

    def snapshot(*args, **kwargs):
        phase("baseline")
        return original_snapshot(*args, **kwargs)

    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", wait)
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", observe)
    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_status", bridge)
    monkeypatch.setattr(refresh_pbip_model, "cache_file", cache)
    monkeypatch.setattr(refresh_pbip_model, "discover_port", port)
    monkeypatch.setattr(refresh_pbip_model, "bind_desktop", bind)
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", identity)
    monkeypatch.setattr(refresh_pbip_model, "read_partition_snapshot", snapshot)
    return controls, events, actions_seen, bridge_operations


@pytest.mark.parametrize("no_save", [False])
def test_ui_refresh_preflight_precedes_binding_baseline_and_refresh(
    ui_refresh_route, monkeypatch: pytest.MonkeyPatch, no_save: bool
) -> None:
    controls, events, actions_seen, bridge_operations = ui_refresh_route
    ready = controls["observer"]
    downstream = refresh_pbip_model._ui_refresh_and_save

    def run(*args, **kwargs):
        assert args[4] is ready, "the validated READY observer was not handed downstream"
        assert "reload" not in bridge_operations
        assert events == ["initial", "observer", "cache", "port", "identity"]
        return downstream(*args, **kwargs)

    invoke = refresh_pbip_model.invoke_desktop_action
    monkeypatch.setattr(refresh_pbip_model, "_ui_refresh_and_save", run)
    monkeypatch.setattr(refresh_pbip_model, "bound_call", lambda *_args, **_kwargs: events.append("bound"))
    monkeypatch.setattr(
        refresh_pbip_model,
        "_ui_observer_state",
        lambda *_args, **_kwargs: events.append("held_observer") or SimpleNamespace(state="READY"),
    )
    monkeypatch.setattr(
        refresh_pbip_model,
        "invoke_desktop_action",
        lambda action, **kwargs: events.append(action) or invoke(action, **kwargs),
    )
    assert refresh_pbip_model.main(["--pid", "123", "--ui-refresh", *(["--no-save"] if no_save else [])]) == 0
    # The baseline read is the only bound recheck between the model gate and Refresh (#793).
    assert events[: events.index("Refresh")] == [
        "initial",
        "observer",
        "cache",
        "port",
        "identity",
        "bind",
        "held_observer",
        "identity",
        "baseline",
    ]
    assert events.count("baseline") == 1
    assert "reload" not in bridge_operations
    assert bridge_operations == ([] if no_save else ["status"])
    assert actions_seen == ["Refresh", "canaries", *([] if no_save else ["Save"])]


@pytest.mark.parametrize("dirty", [True, 1, None])
def test_ui_refresh_requires_strict_false_initially(ui_refresh_route, dirty: object) -> None:
    controls, events, actions_seen, bridge_operations = ui_refresh_route
    instance = controls["initial"]
    if dirty == "missing":
        instance.pop("hasUnsavedChanges")
    else:
        instance["hasUnsavedChanges"] = dirty
    assert refresh_pbip_model.main(["--pid", "123"]) != 0, "dirty or unknown initial state was accepted"
    assert events == ["initial"], "dirty or unknown state must refuse before observation"
    assert bridge_operations == []
    assert actions_seen == [], "Refresh/Save must be withheld when clean state is not proven"


@pytest.mark.parametrize("path", ["model.pbip", None])
def test_ui_refresh_refuses_unestablished_initial_absolute_path(ui_refresh_route, path: object) -> None:
    controls, events, actions_seen, _bridge_operations = ui_refresh_route
    controls["initial"]["currentFilePath"] = path
    assert refresh_pbip_model.main(["--pid", "123", "--ui-refresh"]) != 0
    assert events == ["initial"] and not actions_seen


@pytest.mark.parametrize(
    "bad",
    [
        "untitled",
        "incomplete",
        "pid",
        "start",
        "bad_start",
    ],
)
def test_ui_refresh_observer_refuses_prompts_uncertainty_and_identity_changes(
    ui_refresh_route, bad: str, capsys: pytest.CaptureFixture[str]
) -> None:
    controls, events, actions_seen, bridge_operations = ui_refresh_route
    state = controls["observer"]
    if bad in {"prompt", "untitled"}:
        window = DesktopWindow("PRIVATE UI TEXT", "", 100, 100, hwnd=790, owner_hwnd=789)
        state = replace(state, dialog=DialogFinding(window, "Sign in" if bad == "prompt" else ""))
    elif bad == "incomplete":
        state = replace(state, complete=False)
    elif bad == "pid":
        state = replace(state, pid="456")
    elif bad in {"start", "missing_start", "bad_start"}:
        state = replace(state, process_started_at={"start": "457", "missing_start": None, "bad_start": "0"}[bad])
    else:
        state = replace(state, target_window=replace(state.target_window, process_started_at="457"))
    controls["observer"] = state
    result = refresh_pbip_model.main(["--pid", "123", "--ui-refresh"])
    assert result != 0, "unsafe observer was accepted"
    assert events == ["initial", "observer"], "observer refusal did not stop the next phase"
    assert bridge_operations == []
    assert not actions_seen, "observer refusal must withhold Refresh/Save"
    output = capsys.readouterr().out
    assert "PRIVATE" not in output
    if bad in {"prompt", "untitled"}:
        # Any dialog is a human stop at exit 3, named by its sanitized title (#831 D1).
        assert result == 3
        named = '"Sign in"' if bad == "prompt" else "(no title)"
        assert (
            f"REFRESH: DIALOG_NEEDS_HUMAN pid=123; a Power BI Desktop dialog is open{':' if bad == 'prompt' else ''}"
            in output
        )
        assert named in output


@pytest.mark.parametrize(
    "overall_seconds,stage",
    [
        (10, "observer"),
        (3600, "initial"),
    ],
)
def test_ui_refresh_startup_phases_share_original_clipped_deadline(
    ui_refresh_route, stage: str, overall_seconds: int, capsys: pytest.CaptureFixture[str]
) -> None:
    controls, events, actions_seen, bridge_operations = ui_refresh_route
    controls["late"] = stage
    controls["deadline"] = 110.0 if overall_seconds == 10 else 160.0
    result = refresh_pbip_model.main(
        ["--pid", "123", "--ui-refresh", "--refresh-absolute-timeout-seconds", str(overall_seconds)]
    )
    phases = ["initial", "observer"]
    assert result == 3
    assert events == phases[: phases.index(stage) + 1], "late result authorized the next startup phase"
    assert bridge_operations == []
    assert not actions_seen, "startup timeout must withhold Refresh/Save"
    assert "REFRESH: TIMEOUT" in capsys.readouterr().out


@pytest.fixture(name="installed_bridge", params=["bridge & (x) %PATH% !bang! ^ caret", "bridge&(%PATH%)!bang!^"])
def _installed_bridge(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    if os.name != "nt":
        pytest.skip("real installed Windows batch launcher control")
    directory = tmp_path / request.param
    directory.mkdir()
    launcher = directory / "powerbi-desktop.cmd"
    launcher.write_text(f'@"{sys.executable}" "%~dp0bridge.py" %*\n', encoding="utf-8")
    script = directory / "bridge.py"
    script.write_text(
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(__file__).with_suffix('.calls').open('a', encoding='utf-8') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(os.environ['PBIP_TEST_BRIDGE_RESPONSE'])\n"
        "sys.exit(int(os.environ.get('PBIP_TEST_BRIDGE_EXIT', '0')))\n",
        encoding="utf-8",
    )
    fallback = directory / "fallback"
    (directory / "npx.cmd").write_text(f'@echo unexpected>"{fallback}"\n@exit /b 1\n', encoding="utf-8")
    monkeypatch.setenv("PATH", str(directory))
    monkeypatch.setenv("PBIP_TEST_BRIDGE_RESPONSE", json.dumps(_ready_bridge()))
    monkeypatch.setenv("PBIP_TEST_BRIDGE_EXIT", "0")
    monkeypatch.setattr(refresh_pbip_model, "_ui_desktop_alive", lambda _pid: True)
    return launcher, script.with_suffix(".calls"), fallback


def test_installed_launcher_refresh_preflight_never_reloads_without_npx(
    installed_bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    _launcher, calls_path, fallback = installed_bridge
    started = time.monotonic()
    deadline = started + 15
    instance = refresh_pbip_model._ui_bridge_preflight(123, deadline)
    assert instance is not None, "installed launcher failed exact-PID readiness"
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    state = Observation(pid="123", process_started_at="456", target_window=root)
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", lambda _pid, **_kwargs: state)
    assert refresh_pbip_model._ui_refresh_preflight(123, instance, deadline) == (instance, state)
    calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 1 and calls[0][:3] == ["status", "--pid", "123"]
    assert all(call[0] != "reload" for call in calls)
    assert calls[0][3] == "--wait-seconds" and 0 < float(calls[0][4]) <= deadline - started
    assert not fallback.exists(), "installed launcher must not use npx"


@pytest.mark.parametrize("refusal", ["exit", "semantic", "wrong_pid"])
def test_installed_launcher_refusal_does_not_retry_or_fall_back(
    installed_bridge, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    _launcher, calls_path, fallback = installed_bridge
    payload = _ready_bridge()
    if refusal == "exit":
        monkeypatch.setenv("PBIP_TEST_BRIDGE_EXIT", "1")
    elif refusal == "semantic":
        payload["error"] = {"code": "CREDENTIAL_REQUIRED"}
    else:
        payload["instances"][0]["pid"] = 456
    monkeypatch.setenv("PBIP_TEST_BRIDGE_RESPONSE", json.dumps(payload))
    with pytest.raises(DesktopActionError):
        refresh_pbip_model._wait_ui_bridge(123, time.monotonic() + 15)
    calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 1 and calls[0][:3] == ["status", "--pid", "123"], "refusal retried"
    assert not fallback.exists(), "refusal selected a different launcher"


def test_a_listing_without_a_pid_asks_the_bridge_not_to_wait_for_an_instance(installed_bridge) -> None:
    _launcher, calls_path, _fallback = installed_bridge
    refresh_pbip_model._ui_bridge_status(refresh_pbip_model._ui_bridge_command(), None, time.monotonic() + 15)
    calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
    assert calls == [["status", "--wait-seconds", "0"]]


def test_absent_installed_launcher_refuses_without_spawning_npm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(refresh_pbip_model, "_ui_desktop_alive", lambda _pid: True)
    monkeypatch.setattr(
        refresh_pbip_model.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("absent launcher spawned")
    )
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", lambda _pid: Observation())
    assert refresh_pbip_model._ui_bridge_preflight(123, time.monotonic() + 10) is None
    assert "UI_PREFLIGHT_REFUSED" in capsys.readouterr().out


@pytest.mark.parametrize("late_phase", ["launch", "output", pytest.param("cleanup", marks=WINDOWS_ONLY)])
def test_startup_transport_rejects_late_launch_output_and_cleanup(
    monkeypatch: pytest.MonkeyPatch, bridge_clock: list[float], late_phase: str
) -> None:
    def phase(name):
        if late_phase == name:
            bridge_clock[0] = 110

    def communicate(**_kwargs):
        phase("output")
        return json.dumps(_ready_bridge()), None

    child = SimpleNamespace(returncode=0, stdout=None, communicate=communicate, kill=lambda: None)

    def spawn(*_args, **_kwargs):
        phase("launch")
        return child

    monkeypatch.setattr(refresh_pbip_model.subprocess, "Popen", spawn)
    monkeypatch.setattr(
        refresh_pbip_model,
        "_BridgeStatusJob",
        lambda: SimpleNamespace(start=lambda _child: None, close=lambda: phase("cleanup")),
    )
    with pytest.raises(TimeoutError):
        refresh_pbip_model._ui_bridge_status(["controlled-child"], 123, 110)


@pytest.mark.parametrize("output,exit_code", [("not json", 0), ("[]", 0)])
def test_bridge_status_child_refuses_malformed_json_and_nonzero_exit(output: str, exit_code: int) -> None:
    script = f"import sys; print({output!r}); sys.exit({exit_code})"
    with pytest.raises(DesktopActionError):
        refresh_pbip_model._ui_bridge_status([sys.executable, "-c", script], 123, time.monotonic() + 10)


@WINDOWS_ONLY
@pytest.mark.parametrize("failure", ["AssignProcessToJobObject", "CreateToolhelp32Snapshot", "ResumeThread"])
def test_bridge_status_containment_start_failure_reaps_suspended_child_before_execution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: str
) -> None:
    job = refresh_pbip_model._BridgeStatusJob()
    original = subprocess.Popen
    children = []
    marker = tmp_path / "must-not-execute"

    def spawn(*args, **kwargs):
        assert kwargs["creationflags"] & 0x4
        child = original(*args, **kwargs)  # pylint: disable=consider-using-with
        children.append(child)
        return child

    def fail(*_args):
        ctypes.set_last_error(5)
        return (
            ctypes.c_void_p(-1).value
            if failure == "CreateToolhelp32Snapshot"
            else 0xFFFFFFFF
            if failure == "ResumeThread"
            else 0
        )

    monkeypatch.setattr(job.kernel, failure, fail)
    monkeypatch.setattr(refresh_pbip_model, "_BridgeStatusJob", lambda: job)
    monkeypatch.setattr(refresh_pbip_model.subprocess, "Popen", spawn)
    script = f"import pathlib; pathlib.Path({str(marker)!r}).write_text('executed')"
    try:
        with pytest.raises(OSError):
            refresh_pbip_model._ui_bridge_status([sys.executable, "-c", script], 123, time.monotonic() + 10)
        assert len(children) == 1 and children[0].poll() is not None
        assert children[0].stdout.closed
        assert not marker.exists(), "uncontained launcher executed before assignment/resume"
    finally:
        job.close()
        for child in children:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=2)


@WINDOWS_ONLY
@pytest.mark.parametrize("failure", ["TerminateJobObject", "QueryInformationJobObject"])
def test_bridge_status_never_accepts_ready_json_when_job_cleanup_is_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    job = refresh_pbip_model._BridgeStatusJob()

    def fail(*_args):
        ctypes.set_last_error(5)
        return 0

    monkeypatch.setattr(job.kernel, failure, fail)
    monkeypatch.setattr(refresh_pbip_model, "_BridgeStatusJob", lambda: job)
    script = f"print({json.dumps(_ready_bridge())!r})"
    with pytest.raises(DesktopActionError, match="cleanup"):
        refresh_pbip_model._ui_bridge_status([sys.executable, "-c", script], 123, time.monotonic() + 10)
    assert "cleanup unconfirmed" in capsys.readouterr().out


def test_bridge_status_cleanup_failure_refuses_without_unbounded_pipe_close(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def blocked(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("owned-test-child", 1)

    child = SimpleNamespace(
        pid=123,
        returncode=None,
        communicate=blocked,
        kill=lambda: None,
        stdout=SimpleNamespace(close=lambda: pytest.fail("unbounded close of blocked reader")),
    )
    monkeypatch.setattr(refresh_pbip_model.subprocess, "Popen", lambda *_args, **_kwargs: child)
    job = SimpleNamespace(start=lambda _child: None, close=blocked)
    monkeypatch.setattr(refresh_pbip_model, "_BridgeStatusJob", lambda: job)
    with pytest.raises(DesktopActionError, match="cleanup"):
        refresh_pbip_model._ui_bridge_status(["controlled-child"], 123, time.monotonic() + 10)
    assert "cleanup unconfirmed" in capsys.readouterr().out


@WINDOWS_ONLY
@pytest.mark.parametrize("launcher_exits", [False], ids=["living-launcher"])
def test_bridge_status_timeout_kills_owned_launcher_and_descendant_without_gui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, launcher_exits: bool
) -> None:
    # Independent held handles establish both the setup state and actual termination.
    # pylint: disable=too-many-statements,too-many-locals
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    marker = tmp_path / "owned-worker.pid"
    launcher_marker = tmp_path / "owned-launcher.pid"
    # Existence is the setup signal: publish the complete PID atomically, never an empty open file.
    worker_script = (
        f"import os,pathlib,time; marker=pathlib.Path({str(marker)!r});"
        "staged=marker.with_suffix('.ready'); staged.write_text(str(os.getpid()));"
        "staged.replace(marker); time.sleep(120)"
    )
    script = (
        "import os,pathlib,subprocess,sys,time;"
        f"pathlib.Path({str(launcher_marker)!r}).write_text(str(os.getpid()));"
        f"subprocess.Popen([sys.executable,'-c',{worker_script!r}]);"
        + ("sys.exit(0)" if launcher_exits else "time.sleep(120)")
    )
    original = subprocess.Popen
    launchers = []
    handles = []

    def spawn(arguments, **kwargs):
        # Ownership transfers to the product timeout handler, not this intercepting spy.
        child = original(arguments, **kwargs)  # pylint: disable=consider-using-with
        if arguments[0] != sys.executable:
            return child
        launchers.append(child)
        communicate = child.communicate

        def synchronized(timeout=None):
            if not handles:
                limit = time.monotonic() + 10
                while not marker.exists() and time.monotonic() < limit:
                    threading.Event().wait(0.01)
                assert marker.exists(), "controlled descendant did not start"
                worker = kernel.OpenProcess(0x00100001, False, int(marker.read_text(encoding="utf-8")))
                assert worker, "cannot hold controlled worker identity"
                handles.append(worker)
                assert kernel.WaitForSingleObject(worker, 0) == 258, "worker not alive at setup"
                launcher = kernel.OpenProcess(0x00100000, False, int(launcher_marker.read_text(encoding="utf-8")))
                if launcher:
                    try:
                        assert kernel.WaitForSingleObject(launcher, 2000 if launcher_exits else 0) == (
                            0 if launcher_exits else 258
                        ), "controlled launcher did not reach requested state"
                    finally:
                        kernel.CloseHandle(launcher)
                else:
                    assert launcher_exits and ctypes.get_last_error() == 87
                timeout = 0.5  # The worker is alive and the requested launcher state is now established.
            return communicate(timeout=timeout)

        child.communicate = synchronized
        return child

    monkeypatch.setattr(refresh_pbip_model.subprocess, "Popen", spawn)
    try:
        with pytest.raises((TimeoutError, DesktopActionError)) as caught:
            refresh_pbip_model._ui_bridge_status([sys.executable, "-c", script], 123, time.monotonic() + 15)
        assert len(launchers) == 1 and launchers[0].poll() is not None
        assert len(handles) == 1
        assert kernel.WaitForSingleObject(handles[0], 2000) == 0, "owned worker survived timeout cleanup"
        assert isinstance(caught.value, TimeoutError)
    finally:
        for handle in handles:
            if kernel.WaitForSingleObject(handle, 0) == 258:
                kernel.TerminateProcess(handle, 1)
                assert kernel.WaitForSingleObject(handle, 2000) == 0
            kernel.CloseHandle(handle)
        for child in launchers:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=2)


@pytest.mark.parametrize("value", [Decimal("1.5"), "1"])
def test_engine_integer_fields_refuse_nonintegral_or_display_values(value: object) -> None:
    with pytest.raises(DesktopActionError):
        actions._integer(value, "partition identity")


class _Reader:  # pylint: disable=invalid-name,too-few-public-methods
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.index = -1

    def Read(self) -> bool:
        self.index += 1
        return self.index < len(self.rows)

    def IsDBNull(self, index: int) -> bool:
        return self.rows[self.index][index] is None

    def GetValue(self, index: int) -> object:
        return self.rows[self.index][index]

    def Close(self) -> None:
        return None


class _Command:  # pylint: disable=invalid-name,too-few-public-methods
    def __init__(self, connection: "_Connection") -> None:
        self.connection = connection
        self.CommandText = ""

    def ExecuteReader(self) -> _Reader:
        if "TMSCHEMA_MODEL" in self.CommandText:
            return _Reader([(self.connection.default_mode,)])
        if "TMSCHEMA_TABLES" in self.CommandText:
            assert "[StorageMode]" not in self.CommandText, "StorageMode is not a TMSCHEMA_TABLES column"
            return _Reader([row[:2] for row in self.connection.tables])
        if "TMSCHEMA_PARTITIONS" in self.CommandText:
            return _Reader(self.connection.partitions)
        raise AssertionError(f"unexpected metadata query: {self.CommandText}")


class _Connection:  # pylint: disable=invalid-name,too-few-public-methods
    def __init__(
        self,
        tables: list[tuple[object, ...]],
        partitions: list[tuple[object, ...]],
        default_mode: object = 0,
    ) -> None:
        self.tables = tables
        self.partitions = partitions
        self.default_mode = default_mode
        self.Database = "00000000-0000-0000-0000-000000000001"

    def CreateCommand(self) -> _Command:
        return _Command(self)


def _partition(  # pylint: disable=too-many-arguments
    partition_id: int = 59,
    *,
    table_id: int = 10,
    state: int = 1,
    kind: int = 4,
    mode: object = 0,
    refreshed: object = BASELINE,
) -> tuple[object, ...]:
    return (partition_id, table_id, state, kind, mode, refreshed)


def _snapshot(
    *,
    partition_id: int = 59,
    table_id: int = 10,
    ticks: int = 1,
    state: int = 1,
) -> PartitionSnapshot:
    return PartitionSnapshot(
        (
            SourcePartition(
                catalogue="catalog-1",
                table_id=table_id,
                table_name="Orders",
                partition_id=partition_id,
                source_kind="M",
                effective_mode="Import",
                state=state,
                refreshed_ticks=ticks,
            ),
        )
    )


def _action_payload(**changes: object) -> str:
    payload: dict[str, object] = {
        "schema": "pbip.desktop-action.v2",
        "status": "invoked",
        "action": "Refresh",
        "desktop_pid": "123",
        "process_started_at": "456",
        "root_hwnd": "789",
        "invoked": True,
        "reason": "invoke_returned",
        "action_started_ticks": "638972496000000000",
    }
    payload.update(changes)
    return json.dumps(payload)


@pytest.mark.parametrize("final_state", ["READY", "UNKNOWN"])
def test_completion_awaits_real_bound_reader_progress_without_suppressing_refusals(
    monkeypatch: pytest.MonkeyPatch, final_state: str
) -> None:
    """T9: a dialog during the wait never stops it; completion comes only from typed RefreshedTime (#831 D2)."""
    identity = query_probe.DesktopIdentity(123, "456", 124, "457", 49157)
    bound = query_probe.BoundDesktop(identity, "00000000-0000-0000-0000-000000000001")
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    popup = DesktopWindow("Refresh", "", 100, 100, hwnd=790, owner_hwnd=789, pid="123")
    ready = Observation(pid="123", process_started_at="456", target_window=root)
    blocked = Observation(
        pid="123", process_started_at="456", target_window=root, dialog=DialogFinding(popup, "Refresh")
    )
    reads = []
    connection = _Connection([(10, "Orders", 0)], [_partition()])
    monkeypatch.setattr(connection, "Open", lambda: reads.append("open"), raising=False)
    monkeypatch.setattr(connection, "Close", lambda: None, raising=False)
    monkeypatch.setattr(query_probe, "desktop_identity", lambda *_args: identity)
    monkeypatch.setattr(query_probe, "catalogue_id", lambda *_args, **_kwargs: bound.catalogue)
    monkeypatch.setattr(query_probe, "_load_adomd", lambda _port=None: lambda *_args: connection)
    # Keep the real bound_call/_observation_call reader, preflight and error translation.
    # Only the OS observation transport and ADOMD connection are synthetic.
    observed = []

    def observe(*_args, **_kwargs):
        observed.append("poll")
        if len(observed) == 1 or final_state == "DIALOG":
            return blocked
        if final_state == "UNKNOWN":
            return Observation(complete=False, unknown_reason="incomplete")
        return ready

    outer = []

    def outer_observe(*_args, **_kwargs):
        outer.append("watch")
        return blocked if final_state == "DIALOG" or not observed else ready

    monkeypatch.setattr(query_probe, "_credential_state", observe)
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", outer_observe)
    monkeypatch.setattr(details.subprocess, "check_output", lambda *_a, **_k: b'["10 rows loaded. 0 errors."]')
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    monkeypatch.setattr(refresh_pbip_model, "REFRESH_CREDENTIAL_POLL_SECONDS", 0.01)
    context = UIRefreshContext(123, 49157, bound, 789)
    baseline = _snapshot_from_connection(connection, bound.catalogue)
    connection.partitions = [_partition(refreshed=datetime(2026, 10, 28, 12, 1, tzinfo=timezone.utc))]
    started = baseline.partitions[0].refreshed_ticks + 1
    if final_state == "DIALOG":
        begun = time.monotonic()
        with pytest.raises(refresh_pbip_model.DialogFoundError) as failure:
            refresh_pbip_model._wait_for_engine_completion(context, baseline, started, begun + 0.6)
        # The dialog was relayed, not obeyed: the wait ran to its backstop before judging it.
        assert time.monotonic() - begun >= 0.6
        assert failure.value.finding.title == "Refresh"
        assert len(outer) >= 2
        assert not reads
    elif final_state == "UNKNOWN":
        with pytest.raises(query_probe.ObservationUnavailable, match="CREDENTIAL_UNKNOWN"):
            refresh_pbip_model._wait_for_engine_completion(context, baseline, started, time.monotonic() + 2.5)
        assert not reads
    else:
        # The reader's DIALOG_NEEDS_HUMAN refusal retried; it never ran the query behind the dialog.
        complete, _ = refresh_pbip_model._wait_for_engine_completion(context, baseline, started, time.monotonic() + 2.5)
        assert complete
        assert reads and len(observed) >= 2


def _held_ui_context() -> UIRefreshContext:
    return UIRefreshContext(123, 49157, SimpleNamespace(identity=SimpleNamespace(process_start="456")), 789)


def _settle_observation(left: str) -> Observation:
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    window = DesktopWindow("", "", 100, 100, hwnd=888, owner_hwnd=789, complete=False, reason="patterns_incomplete")
    if left == "dialog":
        return Observation(
            pid="123",
            process_started_at="456",
            target_window=root,
            dialog=DialogFinding(window, "Refresh"),
        )
    if left == "unready":
        return Observation(pid="123", process_started_at="456", desktop_unready="no_main_window")
    if left == "incomplete":
        return Observation(pid="123", process_started_at="456", complete=False, unknown_reason="backend_failed")
    if left == "other_root":
        return Observation(pid="123", process_started_at="456", target_window=replace(root, hwnd=999))
    return Observation(pid="123", process_started_at="456", target_window=root)


@pytest.mark.parametrize("left", ["dialog"])
def test_completion_wait_judges_leftover_popup_inside_the_original_deadline(
    monkeypatch: pytest.MonkeyPatch, left: str
) -> None:
    """A dialog never ends the engine wait early, never extends it, and is judged at its end (#831 D2)."""
    leftover = _settle_observation(left)
    observer_budgets: list[float] = []
    read_budgets: list[float] = []

    def observe(*_args, timeout_s, **_kwargs) -> Observation:
        observer_budgets.append(timeout_s)
        return leftover

    def read(*_args, timeout_seconds) -> PartitionSnapshot:
        read_budgets.append(timeout_seconds)
        raise query_probe.ObservationUnavailable("DIALOG_NEEDS_HUMAN")

    monkeypatch.setattr(refresh_pbip_model, "_in_flight_credential_state", observe)
    monkeypatch.setattr(details.subprocess, "check_output", lambda *_a, **_k: b"")
    monkeypatch.setattr(refresh_pbip_model, "read_partition_snapshot", read)
    monkeypatch.setattr(refresh_pbip_model, "REFRESH_CREDENTIAL_POLL_SECONDS", 0.01)
    started = time.monotonic()
    deadline = started + 0.3
    # Production budgets are `deadline - now` with now >= started, so this represented span is
    # their exact ceiling; the literal 0.3 is not representable at large monotonic values.
    budget = deadline - started
    try:
        outcome: object = refresh_pbip_model._wait_for_engine_completion(
            _held_ui_context(), _snapshot(ticks=100), 200, deadline
        )
    except refresh_pbip_model.DialogFoundError as exc:
        outcome = exc
    ended = time.monotonic()

    if left == "ready":
        # The reader refused throughout but nothing is open now: an honest TIMEOUT.
        assert outcome == (False, None)
    else:
        # A dialog still up at the deadline is judged and named, never folded into TIMEOUT.
        assert isinstance(outcome, refresh_pbip_model.DialogFoundError), outcome
        assert outcome.finding.title == "Refresh"
    assert ended >= deadline, "the wait ended before its backstop"
    assert len(observer_budgets) >= 2
    assert read_budgets, "a dialog must not withhold the completion reader"
    assert max(observer_budgets + read_budgets) <= budget
    assert ended < deadline + 1.0


@pytest.mark.parametrize(
    "left,deadline_seconds,expected",
    [
        ("unready", 1000.0, "DesktopUnreadyError:no_main_window"),
        ("incomplete", 1000.0, "CredentialUnknownError:backend_failed"),
        ("other_root", 1000.0, "DesktopUnreadyError:window_identity_changed"),
    ],
)
def test_ui_settle_wait_is_capped_by_the_held_deadline_and_judges_what_remains(
    monkeypatch: pytest.MonkeyPatch, left: str, deadline_seconds: float, expected: str | None
) -> None:
    clock = [1000.0]
    budgets: list[float] = []
    leftover = _settle_observation(left)

    def observe(*_args, timeout_s, **_kwargs) -> Observation:
        budgets.append(timeout_s)
        return leftover

    monkeypatch.setattr(refresh_pbip_model.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(refresh_pbip_model.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(refresh_pbip_model, "_in_flight_credential_state", observe)
    deadline = clock[0] + deadline_seconds
    limit = min(deadline, clock[0] + refresh_pbip_model.UI_SETTLE_SECONDS)
    try:
        settled = refresh_pbip_model._ui_wait_ready(_held_ui_context(), deadline)
        outcome = None if settled is None else settled.state
    except (
        refresh_pbip_model.DialogFoundError,
        refresh_pbip_model.DesktopUnreadyError,
        refresh_pbip_model.CredentialUnknownError,
    ) as exc:
        detail = "DIALOG_NEEDS_HUMAN" if isinstance(exc, refresh_pbip_model.DialogFoundError) else exc.reason
        outcome = f"{type(exc).__name__}:{detail}"

    assert outcome == expected
    # The settle never reaches past the original deadline, nor past its own window.
    assert clock[0] <= limit
    assert max(budgets) <= limit - 1000.0
    if left in {"dialog", "incomplete"}:
        # A dialog gets the whole settle window to be closed before it is judged.
        assert clock[0] == limit


@pytest.mark.parametrize("change", ["identity", "none"])
@WINDOWS_ONLY
def test_final_action_acquisition_rechecks_identity_without_windows(change: str) -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    body = source[
        source.rindex("  $targetControl = Get-ActionControl $candidates") : source.index("  $invoked = $true")
    ]
    body = body.replace("[System.Windows.Automation.InvokePattern]::Pattern", "'Invoke'")
    comparison_start = body.index("  $comparison =")
    comparison_end = body.index("    $reason = 'selected_control_changed'", comparison_start)
    body = body[:comparison_start] + "  if (-not $true) {\n" + body[comparison_end:]
    script = r"""
$ErrorActionPreference = 'Stop'
$targetHwnd = 789
$script:identity = $true
$script:count = 0
$selectedOwnership = 'owned'
function Get-ControlOwnership { param($element) if ('CHANGE' -eq 'ownership') { return 'moved' } return 'owned' }
function Test-Occlusion { param($element) return $true }
function Test-Target {
  if (-not $script:identity) { $script:targetFailureReason = 'process_identity_changed'; return $false }
  return $true
}
function Get-ActionControl {
  param($root)
  $control = [pscustomobject]@{}
  $control | Add-Member ScriptMethod TryGetCurrentPattern {
    param($pattern, $output)
    if ('CHANGE' -eq 'identity') { $script:identity = $false }
    $invoke = [pscustomobject]@{}
    $invoke | Add-Member ScriptMethod Invoke { $script:count++ }
    $output.Value = $invoke
    return $true
  }
  return [pscustomobject]@{Element=$control;Ownership='owned'}
}
try {
BODY
} catch {}
Write-Output $script:count
""".replace("CHANGE", change).replace("BODY", body)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("1" if change == "none" else "0")


@WINDOWS_ONLY
def test_selected_control_comparison_uses_real_supported_uia_element_api() -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    start = source.index("  $comparison =")
    expression = source[start : source.index("    $reason = 'selected_control_changed'", start)]
    script = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
$signature = [type[]]@([System.Windows.Automation.AutomationElement],[System.Windows.Automation.AutomationElement])
$method = [System.Windows.Automation.Automation].GetMethod('Compare', $signature)
if ($null -eq $method) { throw 'element comparison overload absent' }
$selected = [System.Windows.Automation.AutomationElement]$null
$target = [System.Windows.Automation.AutomationElement]$null
try {
EXPRESSION
    throw 'unexpected null comparison result'
  }
} catch {
  if ($_.Exception.GetBaseException() -isnot [ArgumentNullException]) { throw }
  'real_element_api_executed'
}
""".replace("EXPRESSION", expression)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "real_element_api_executed"


@pytest.mark.parametrize(
    "case",
    [
        "child",
        "cached",
        "wrong_root",
        "provider_reused",
        "renderer_reparented",
        "visible_stale_below",
    ],
)
@WINDOWS_ONLY
def test_native_renderer_ownership_without_window_operations(case: str) -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    body = source[source.index("function Get-ProviderIdentity") : source.index("function Get-ProcessStart")]
    body = body.replace("[DesktopActionNative]", "[OwnershipFake]")
    body = body.replace("[DesktopActionNative+Rect]::new()", "[pscustomobject]@{}")
    body = body.replace("[DesktopActionNative+Point]", "[OwnershipFake+Point]")
    script = r"""
$ErrorActionPreference = 'Stop'
Add-Type @'
using System;
public static class OwnershipFake {
  public struct Point { public int X; public int Y; }
  public static string Case;
  public static bool WrongRoot, Stale, Parented=true, Reparented;
  public static int ProviderReads, RootReads, RectReads, HitReads;
  public static string GetProcessStart(uint p) {
    if (p==200) {
      ProviderReads++;
      return Case=="provider_reused" && ProviderReads>1 ? "21" : "20";
    }
    return p==100 ? "10" : null;
  }
  // 55 is the live renderer, 57 a stale duplicate, 56/59/1000+ live children, 58 a foreign window.
  static bool Owned(long h) { return h == 55 || h == 56 || h == 57 || h == 59 || h >= 1000; }
  public static bool BelongsTo(IntPtr h, uint p) { return p == 200 && Owned((long)h); }
  public static bool IsChild(IntPtr p, IntPtr h) {
    if (p == (IntPtr)789 && h == (IntPtr)55) {
      return Case != "wrong_root" && Case != "sibling_renderer" && Parented;
    }
    if (p == (IntPtr)789 && h == (IntPtr)57) return true;
    return p == (IntPtr)55 && (h == (IntPtr)56 || h == (IntPtr)59 || (long)h >= 1000);
  }
  public static bool IsWindow(IntPtr h) {
    return Owned((long)h) || h == (IntPtr)44 || h == (IntPtr)45 || h == (IntPtr)46 || h == (IntPtr)789;
  }
  public static IntPtr GetParent(IntPtr h) {
    if (h == (IntPtr)56) return (IntPtr)55;
    if (h == (IntPtr)57) return (IntPtr)44;
    if (h == (IntPtr)55) {
      return Case=="renderer_reparented_within_root" && Reparented ? (IntPtr)45 : (IntPtr)44;
    }
    if (h == (IntPtr)44 || h == (IntPtr)45 || h == (IntPtr)46) {
      return Parented ? (IntPtr)789 : (IntPtr)999;
    }
    return IntPtr.Zero;
  }
  public static bool GetWindowRect(IntPtr h, out object r) {
    RectReads++;
    int right = Case=="geometry_changed" && RectReads>1 ? 101 : 100;
    r = new { Left=0, Top=0, Right=right, Bottom=100 }; return true;
  }
  // Screen rect and a NON-ZERO client origin per window: an unconverted point lands elsewhere.
  static int[] Geometry(long h) {
    if (h == 789) return new int[] { -100, -100, 300, 300, -90, -60 };
    if (h == 44 || h == 45) return new int[] { 0, 0, 100, 100, 6, 9 };
    if (h == 55 || h == 57) return new int[] { 0, 0, 100, 100, 12, 7 };
    if (h == 58) return new int[] { 0, 0, 200, 200, 1, 1 };
    return new int[] { 15, 15, 25, 25, 16, 17 };
  }
  static bool Inside(int[] g, int x, int y) { return x >= g[0] && x < g[2] && y >= g[1] && y < g[3]; }
  // Child z-order, top first.
  static long[] Children(long h) {
    if (h == 789) return Stale ? new long[] { 58, 44 } : new long[] { 44 };
    if (h == 44) {
      if (Case == "hidden_stale_above" || Case == "disabled_stale") return new long[] { 57, 55 };
      if (Case == "visible_stale_below") return new long[] { 55, 57 };
      return new long[] { 55 };
    }
    if (h == 55) return Case == "hit_changed" && HitReads > 1 ? new long[] { 59, 56 } : new long[] { 56 };
    if (h == 56) return Case == "deep" ? new long[] { 1000 } : new long[0];
    if (h >= 1000 && h < 1035) return new long[] { h + 1 };
    return new long[0];
  }
  public static bool ScreenToClient(IntPtr h, ref Point p) {
    int[] g = Geometry((long)h);
    p.X -= g[4];
    p.Y -= g[5];
    return Case != "screen_to_client_false";
  }
  public static IntPtr ChildWindowFromPointEx(IntPtr parent, Point p, uint flags) {
    if (parent == (IntPtr)789) {
      HitReads++;
      if (Case=="renderer_reparented" && HitReads==1) Parented=false;
      if (Case=="renderer_reparented_within_root" && HitReads==1) Reparented=true;
    }
    int[] g = Geometry((long)parent);
    int x = p.X + g[4], y = p.Y + g[5];
    if (!Inside(g, x, y)) return IntPtr.Zero;
    foreach (long child in Children((long)parent)) {
      if ((flags & 1) != 0 && Case == "hidden_stale_above" && child == 57) continue;
      if ((flags & 2) != 0 && Case == "disabled_stale" && child == 57) continue;
      // The live renderer is WS_EX_TRANSPARENT, as measured on real Desktop.
      if ((flags & 4) != 0 && child == 55) continue;
      if (Inside(Geometry(child), x, y)) return (IntPtr)child;
    }
    return parent;
  }
}
'@
$Action = 'Refresh'; $DesktopPid='100'; $ExpectedProcessStart='10'; $RootHandle='789'
$targetHwnd = [IntPtr]789
$script:chainReads = 0
$script:targetReads = 0
function Test-Target {
  param([switch]$IdentityOnly)
  $script:targetReads++
  return 'CASE' -ne 'root_reused' -or $script:targetReads -eq 1
}
function Get-ProviderChain {
  param($provider)
  $script:chainReads++
  if ('CASE' -in @('shared','sibling_renderer','provider_reused','root_reused',
      'renderer_reparented','renderer_reparented_within_root','foreign_native_parent',
      'hit_changed','geometry_changed')) { return $null }
  if ('CASE' -eq 'changed_start' -and $script:chainReads -gt 1) { return 'changed' }
  return '200/20;100/10'
}
function Get-WindowIdentity {
  param($h)
  if ($h -eq 789) { return '100/10' }
  if ('CASE' -eq 'foreign_native_parent' -and $h -eq 44) { return '300/30' }
  if ($h -in @(55,56,57,59,44,45,46) -or $h -ge 1000) { return '200/20' }
  return $null
}
[OwnershipFake]::Case = 'CASE'
[OwnershipFake]::WrongRoot = 'CASE' -eq 'wrong_root'
[OwnershipFake]::Stale = 'CASE' -in @('stale_hit', 'prepared_occluded')
$bounds = [pscustomobject]@{IsEmpty=$false;Left=10;Top=10;Right=30;Bottom=30;Width=20;Height=20}
if ('CASE' -eq 'geometry') { $bounds.Right = 101 }
$element = [pscustomobject]@{Current=[pscustomobject]@{
  Name='Refresh';IsEnabled=$true;IsOffscreen=$false;ProcessId=200;NativeWindowHandle=55;BoundingRectangle=$bounds
}}
if ('CASE' -eq 'provider_pid_changed') {
  $script:providerPidReads=0
  $element.Current | Add-Member ScriptProperty ProcessId {
    $script:providerPidReads++
    if ($script:providerPidReads -eq 1) { return 200 }
    return 300
  } -Force
}
if ('CASE' -eq 'control_geometry_changed') {
$script:boundsReads=0
$element.Current | Add-Member ScriptProperty BoundingRectangle {
  $script:boundsReads++
  $right = if ($script:boundsReads -ge 2) { 31 } else { 30 }
  return [pscustomobject]@{IsEmpty=$false;Left=10;Top=10;Right=$right;Bottom=30;Width=$right-10;Height=20}
} -Force
}
BODY
if ('CASE' -eq 'prepared_occluded') {
  if (-not (Get-ControlOwnership $element @{} -Prepare)) { throw 'occluded background preparation refused' }
  $binding=$null
  if (Get-ControlOwnership $element -PreparedBinding ([ref]$binding)) { throw 'occluded foreground resolution admitted' }
  if ($binding -cne '100/10|789|200/20|ancestry:200/20;100/10|55/200/20>44/200/20>789/100/10|10,10,30,30|0,0,100,100') {
    throw 'structural binding lost on a native hit refusal'
  }
  'owned'
} elseif ('CASE' -eq 'cached') {
  $cache = @{}
  $first = Get-ControlOwnership $element $cache
  $second = Get-ControlOwnership $element $cache
  if (-not $first -or -not $second -or $script:chainReads -ne 1) { throw 'cache not scan-local' }
  [OwnershipFake]::Stale = $true
  if (Get-ControlOwnership $element $cache) { throw 'native ownership improperly cached' }
  if ($script:chainReads -ne 1) { throw 'provider chain not cached' }
  'owned'
} elseif ('CASE' -eq 'shared') {
  $binding = $null
  if (-not (Get-ControlOwnership $element -PreparedBinding ([ref]$binding)) -or
      $binding -notlike '*|shared:200/20|*') { throw 'shared provider was not attested narrowly' }
  'owned'
} elseif ('CASE' -in @('hidden_stale_above','visible_stale_below','disabled_stale')) {
  $stale = [pscustomobject]@{Current=[pscustomobject]@{
    Name='Refresh';IsEnabled=$true;IsOffscreen=$false;ProcessId=200;NativeWindowHandle=57;BoundingRectangle=$bounds
  }}
  $live = if (Get-ControlOwnership $element) { 'owned' } else { 'refused' }
  $old = if (Get-ControlOwnership $stale) { 'owned' } else { 'refused' }
  "$live/$old"
} elseif (Get-ControlOwnership $element) { 'owned' } else { 'refused' }
""".replace("CASE", case).replace("BODY", body)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    if case in {"hidden_stale_above", "visible_stale_below", "disabled_stale"}:
        expected = "owned/refused"
    elif case in {"child", "shared", "cached", "prepared_occluded"}:
        expected = "owned"
    else:
        expected = "refused"
    assert result.stdout.strip() == expected


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "wrong_start",
        "cycle",
        "reused_provider",
    ],
)
@WINDOWS_ONLY
def test_provider_process_start_ancestry_is_required(case: str) -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    body = source[source.index("function Get-ProviderChain") : source.index("function Get-ControlOwnership")]
    script = r"""
$ErrorActionPreference='Stop'
$DesktopPid='100'; $ExpectedProcessStart='10'
$script:processChains=@{}; $script:cimReads=0; $script:changed=$false; $script:nativeReads=@()
Add-Type @'
using System;
public static class ChainFake {
  public static string Case;
  public static bool Changed;
  public static string GetProcessStart(uint p) {
    if (Case=="native_mismatch") return "19";
    if (Changed && (Case=="exited" || Case=="denied")) return null;
    if (Changed && Case=="reused_provider" && p==200) return "21";
    if (Changed && Case=="reused_parent" && p==100) return "11";
    if (p==100) return Case=="wrong_start" ? "11" : Case=="newer_parent" ? "30" : "10";
    return "20";
  }
}
'@
[ChainFake]::Case='CASE'
function Get-CimInstance {
  param($Class, $Filter)
  $script:cimReads++
  $id = [int]($Filter.Split('=')[1])
  $start = if ($id -eq 100) { 10 } else { 20 }
  $parent = 100
  if ('CASE' -eq 'wrong_start' -and $id -eq 100) { $start=11 }
  if ('CASE' -eq 'newer_parent' -and $id -eq 100) { $start=30 }
  if ('CASE' -eq 'cycle') { $parent=200 }
  return [pscustomobject]@{CreationDate=[datetime]::new($start,[DateTimeKind]::Utc);ParentProcessId=$parent}
}
BODY
$first=Get-ProviderChain 200
if ('CASE' -in @('valid','reused_provider','reused_parent','exited','denied') -and
    $first -cne '200/20;100/10') { throw 'positive ancestry setup failed' }
[ChainFake]::Changed=$true
$second=Get-ProviderChain 200
if ('CASE' -eq 'valid' -and $script:cimReads -ne 2) { throw "ancestry re-queried: $script:cimReads" }
if ($second) { 'verified' } else { 'refused' }
""".replace("CASE", case).replace("BODY", body.replace("[DesktopActionNative]", "[ChainFake]"))
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("verified" if case == "valid" else "refused")


@pytest.mark.parametrize("case", ["valid", "denied", "exited_after"])
@WINDOWS_ONLY
def test_native_process_time_preserves_cim_precision_and_closes_limited_handle(case: str) -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    start = source.index("  public static string GetProcessStart(")
    method = source[start : source.index('  [DllImport("user32.dll")]', start)]
    script = r"""
$ErrorActionPreference='Stop'
Add-Type @'
using System;
public static class ProcessTimeFake {
  public static string Case;
  public static int Closed, Waits, Reads;
  public static IntPtr OpenProcess(uint access,bool inherit,uint pid) {
    if(access!=0x101000 || inherit || pid!=51552) throw new Exception("unexpected process rights/target");
    return Case=="denied" ? IntPtr.Zero : (IntPtr)1;
  }
  public static uint WaitForSingleObject(IntPtr h,uint milliseconds) {
    if(h!=(IntPtr)1 || milliseconds!=0) throw new Exception("blocking or wrong handle");
    Waits++;
    if(Case=="wait_failed") return 0xffffffff;
    if(Case=="exited_before" || (Case=="exited_after" && Waits==2)) return 0;
    return 258;
  }
  public static bool GetProcessTimes(IntPtr h,out long c,out long e,out long k,out long u) {
    Reads++; c=new DateTime(639288946506233534,DateTimeKind.Utc).ToFileTimeUtc(); e=k=u=0;
    return Case!="times_failed";
  }
  public static bool CloseHandle(IntPtr h) { Closed++; return true; }
METHOD
}
'@
[ProcessTimeFake]::Case='CASE'
$actual=[ProcessTimeFake]::GetProcessStart(51552)
[pscustomobject]@{value=$actual;closed=[ProcessTimeFake]::Closed;waits=[ProcessTimeFake]::Waits
  reads=[ProcessTimeFake]::Reads} | ConvertTo-Json -Compress
""".replace("CASE", case).replace("METHOD", method)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    facts = json.loads(result.stdout)
    # Independently measured retained PID: native 639288946506233534 -> CIM 639288946506233530.
    assert facts["value"] == ("639288946506233530" if case == "valid" else None), result.stdout
    assert facts["closed"] == (0 if case == "denied" else 1), result.stdout
    assert facts["reads"] == (0 if case in {"denied", "exited_before", "wait_failed"} else 1), result.stdout
    expected_waits = 0 if case == "denied" else 2 if case in {"valid", "exited_after"} else 1
    assert facts["waits"] == expected_waits, result.stdout


@pytest.mark.parametrize(
    "identity,count",
    [
        ("stable", 0),
        ("stable", 1),
        ("stable", 2),
        ("changed", 1),
    ],
)
@WINDOWS_ONLY
def test_selector_requires_one_owned_invoke_and_ignores_dropdowns(count: int, identity: str) -> None:
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    body = source[source.index("function Get-ActionCandidates") : source.index("$invoked = $false")]
    body = body.replace("[System.Windows.Automation.AutomationElement]$RootElement", "$RootElement")
    body = body.replace(
        "$membershipComparison.Invoke($null, [object[]]@($element, $candidate.Element))",
        "[object]::ReferenceEquals($element, $candidate.Element)",
    )
    body = body.replace("[System.Windows.Automation.InvokePattern]::Pattern", "'Invoke'")
    body = body.replace("[System.Windows.Automation.ExpandCollapsePattern]::Pattern", "'Expand'")
    script = (
        r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
$Action = 'Save'
function Get-ControlOwnership {
  param($e, $cache, $ScanProviders, [switch]$Prepare, $PreparedBinding=$null)
  if (-not $e.Owned) { return $null }
  $cache[[uint32]200] = '200/20;100/10'
  $ScanProviders[[uint32]200] = '200/20'
  if ($null -ne $PreparedBinding) { $PreparedBinding.Value='owned' }
  return 'owned'
}
function Get-ProviderIdentity {
  param($provider)
  if ('IDENTITY' -eq 'changed') { return '200/21' }
  if ('IDENTITY' -eq 'missing') { return $null }
  return '200/20'
}
function Get-ProviderChain {
  param($provider)
  if ('IDENTITY' -eq 'changed') { return '200/21;100/10' }
  if ('IDENTITY' -eq 'missing') { return $null }
  return '200/20;100/10'
}
function New-Control($owned, $dropdown) {
  $e = [pscustomobject]@{Owned=$owned;Dropdown=$dropdown;Current=[pscustomobject]@{
    Name='Save';IsEnabled=$true;IsOffscreen=$false;ProcessId=200
  }}
  $e | Add-Member ScriptMethod TryGetCurrentPattern {
    param($pattern, $out)
    return ($pattern -eq 'Invoke' -or ($pattern -eq 'Expand' -and $this.Dropdown))
  }
  return $e
}
$controls = @((New-Control $true $true), (New-Control $false $false))
for ($i=0; $i -lt COUNT; $i++) { $controls += New-Control $true $false }
$root = [pscustomobject]@{}
$root | Add-Member ScriptMethod FindAll { param($scope,$condition) return $controls }
BODY
$invokes = 0
try {
  $candidates = Get-ActionCandidates $root
  $null = Get-ActionControl $candidates
  $invokes++
  'selected'
} catch { $script:reason }
if ('IDENTITY' -ne 'stable' -and COUNT -gt 0 -and $invokes -ne 0) { throw 'identity change admitted Invoke' }
""".replace("COUNT", str(count))
        .replace("IDENTITY", identity)
        .replace("BODY", body)
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    expected = {0: "named_control_missing", 1: "selected", 2: "ambiguous_named_control"}[count]
    if identity != "stable":
        expected = "provider_identity_changed"
    assert result.stdout.strip() == expected


def _run_hot_path(case: str, snapshot: list[int] | None = None) -> tuple[dict, dict]:
    """Run the real target/occlusion/main bodies against fake native calls, never real windows."""
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    functions = source[source.index("function Get-ProcessStart") : source.index("function Get-ActionCandidates")]
    functions = functions.replace("[System.Windows.Automation.AutomationElement]::FromHandle($root)", "$script:root")
    main = source[source.index("$invoked = $false") :]
    main = main.replace(
        "$comparison.Invoke($null, [object[]]@($selected, $target))", "[object]::ReferenceEquals($selected, $target)"
    )
    windows = ",".join(f"(IntPtr){hwnd}" for hwnd in (snapshot or [789]))
    script = (
        r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type @'
using System;
using System.Collections.Generic;
public static class HotPathFake {
  public struct Rect { public int Left; public int Top; public int Right; public int Bottom; }
  public static string Case;
  public static bool Invoked, Enabled=true, Iconic, Walked;
  public static IntPtr[] Snapshot = new IntPtr[] { WINDOWS };
  public static List<string> Events = new List<string>();
  public static int NativeReads;
  public static string GetProcessStart(uint p) {
    NativeReads++;
    if (Invoked && Case=="target_reused" && p==100) return "11";
    if (Walked && Case=="walk_process_reused" && p==100) return "11";
    return "10";
  }
  // 789 is the root and 901/903/904 other Desktop windows; 905 is the provider's; the rest are foreign.
  static uint Owner(long h) {
    if (h==789 && Walked && Case=="walk_root_reused") return 300;
    if (h==789 || h==901 || h==903 || h==904) return 100;
    return h==905 ? 200u : 300u;
  }
  public static bool IsWindow(IntPtr h) { return true; }
  public static bool BelongsTo(IntPtr h,uint p) { return Owner((long)h)==p; }
  public static bool IsWindowVisible(IntPtr h) { return h!=(IntPtr)903; }
  public static bool IsWindowEnabled(IntPtr h) { Events.Add("target"); return Enabled; }
  public static bool IsIconic(IntPtr h) { return Iconic; }
  public static IntPtr GetWindow(IntPtr h,uint command) { return IntPtr.Zero; }
  public static bool GetWindowRect(IntPtr h, out Rect r) {
    r = new Rect();
    r.Left = r.Top = h==(IntPtr)904 ? 100 : 0;
    r.Right = r.Bottom = h==(IntPtr)904 ? 200 : 50;
    return true;
  }
  // The walk is unbounded, so a case may change the target while it runs.
  public static IntPtr[] TopLevelSnapshot() {
    Events.Add("walk"); Walked=true;
    if (Case=="walk_disabled") Enabled=false;
    return Snapshot;
  }
  public static IntPtr SetThreadDpiAwarenessContext(IntPtr c) { return (IntPtr)1; }
}
'@
[HotPathFake]::Case='CASE'
if ('CASE' -eq 'initial_disabled') { [HotPathFake]::Enabled=$false }
if ('CASE' -eq 'iconic') { [HotPathFake]::Iconic=$true }
$Action='Refresh'; $DesktopPid='100'; $ExpectedProcessStart='10'; $RootHandle='789'
$script:cimReads=0; $script:invokes=0
function Get-CimInstance {
  param($Class,$Filter)
  $script:cimReads++
  return [pscustomobject]@{CreationDate=[datetime]::new(10,[DateTimeKind]::Utc)}
}
$script:root=[pscustomobject]@{Current=[pscustomobject]@{ProcessId=100;NativeWindowHandle=789}}
$bounds=[pscustomobject]@{Left=10;Top=10;Width=20;Height=20}
$script:control=[pscustomobject]@{Current=[pscustomobject]@{ProcessId=200;BoundingRectangle=$bounds}}
$script:control | Add-Member ScriptMethod TryGetCurrentPattern {
  param($pattern,$output)
  $invoke=[pscustomobject]@{}
  $invoke | Add-Member ScriptMethod Invoke {
    $script:invokes++; [HotPathFake]::Invoked=$true; [HotPathFake]::Events.Add('invoke')
    if ('CASE' -eq 'disabled_root') { [HotPathFake]::Enabled=$false }
  }
  $output.Value=$invoke; return $true
}
function Get-ActionCandidates { param($root) return @{} }
function Get-ActionControl {
  param($candidates) return [pscustomobject]@{Element=$script:control;Ownership='owned'}
}
function Get-ControlOwnership {
  param($target)
  [HotPathFake]::Events.Add('ownership')
  if ('CASE' -eq 'disabled_before_invoke') { [HotPathFake]::Enabled=$false }
  if ('CASE' -eq 'walk_ownership' -and [HotPathFake]::Walked) { return 'moved' }
  return 'owned'
}
FUNCTIONS
MAIN
[pscustomobject]@{invokes=$script:invokes;cim=$script:cimReads;native=[HotPathFake]::NativeReads
  events=@([HotPathFake]::Events)
} | ConvertTo-Json -Compress
""".replace("CASE", case)
        .replace("WINDOWS", windows)
        .replace("FUNCTIONS", functions)
        .replace("MAIN", main)
    )
    script = script.replace("[DesktopActionNative+Rect]", "[HotPathFake+Rect]")
    script = script.replace("[DesktopActionNative]", "[HotPathFake]")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    action_result, facts = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    assert facts["cim"] == 0, result.stdout
    assert facts["native"] > 0, result.stdout
    return action_result, facts


@pytest.mark.parametrize(
    "case",
    [
        "normal",
        "iconic",
        "walk_process_reused",
        "walk_ownership",
    ],
)
@WINDOWS_ONLY
def test_native_identity_hot_path_without_windows(case: str) -> None:
    action_result, facts = _run_hot_path(case)
    refused = {
        "initial_disabled": "root_window_not_actionable",
        "iconic": "root_window_not_actionable",
        "disabled_before_invoke": "root_window_not_actionable",
        # The occlusion walk is unbounded: identity and ownership are re-proved after it.
        "walk_disabled": "root_window_not_actionable",
        "walk_process_reused": "process_identity_changed",
        "walk_root_reused": "root_process_identity_changed",
        "walk_ownership": "control_ownership_changed",
    }
    assert action_result["schema"] == "pbip.desktop-action.v2", action_result
    assert facts["invokes"] == (0 if case in refused else 1), facts
    assert action_result["invoked"] is (case not in refused), action_result
    assert action_result["reason"] == refused.get(case, "invoke_returned"), action_result
    if case not in refused:
        assert facts["events"][-5:] == ["target", "walk", "ownership", "target", "invoke"], facts
    elif case.startswith("walk_"):
        assert facts["events"].count("walk") == 1, facts
    elif case == "disabled_before_invoke":
        assert "walk" not in facts["events"], "a target refused before the walk must not walk"


@pytest.mark.parametrize(
    ("case", "snapshot", "reason"),
    [
        ("occluded", [901, 789], "occluded_by_desktop_window"),
        ("provider_occluded", [905, 789], "occluded_by_desktop_window"),
        ("not_over_centre", [904, 789], None),
        ("foreign", [902, 789], None),
        ("hidden", [903, 789], None),
        ("root_missing", [902], "occlusion_walk_incomplete"),
    ],
)
@WINDOWS_ONLY
def test_occlusion_walk_runs_once_after_target_and_before_invoke(
    case: str, snapshot: list[int], reason: str | None
) -> None:
    action_result, facts = _run_hot_path(case, snapshot)
    assert facts["invokes"] == (0 if reason else 1), facts
    assert action_result["invoked"] is (reason is None), action_result
    assert action_result["reason"] == (reason or "invoke_returned"), action_result
    assert facts["events"].count("walk") == 1, facts
    expected_tail = ["target", "walk"] if reason else ["target", "walk", "ownership", "target", "invoke"]
    assert facts["events"][-len(expected_tail) :] == expected_tail, facts


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "ambiguous",
        "provider_changed",
        "renamed_at_act",
        "replaced_at_act",
    ],
)
@WINDOWS_ONLY
def test_prepared_action_rediscovers_current_named_set_and_refuses_changed_candidates(case: str) -> None:
    """Execute the selection/action body with only fake controls, processes and native APIs."""
    source = actions.ACTION_SCRIPT.read_text(encoding="utf-8")
    selection = source[source.index("function New-Result") : source.index("$invoked = $false")]
    selection = selection.replace("[System.Windows.Automation.AutomationElement]$RootElement", "$RootElement")
    selection = selection.replace(
        "$membershipComparison.Invoke($null, [object[]]@($element, $candidate.Element))",
        "[object]::ReferenceEquals($element, $candidate.Element)",
    )
    selection = selection.replace("[DesktopActionNative]", "[PreparedActionFake]")
    main = source[source.index("$invoked = $false") :]
    main = main.replace("[DesktopActionNative]", "[PreparedActionFake]")
    main = main.replace(
        "$comparison.Invoke($null, [object[]]@($selected, $target))",
        "[object]::ReferenceEquals($selected, $target)",
    )
    script = (
        r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type @'
using System;
public static class PreparedActionFake {
  public static string Phase = "prepare";
  public static IntPtr[] TopLevelSnapshot() { return new IntPtr[] { (IntPtr)789 }; }
  public static IntPtr SetThreadDpiAwarenessContext(IntPtr c) { return (IntPtr)1; }
}
'@
$Action='Refresh'; $DesktopPid='100'; $ExpectedProcessStart='10'; $RootHandle='789'
$script:scans=0; $script:invokes=0; $script:providerReads=0; $script:events=@()
function Get-ProviderChain {
  param($provider)
  $script:providerReads++
  $script:events += "provider:$([PreparedActionFake]::Phase)"
  if ([PreparedActionFake]::Phase -eq 'act' -and 'CASE' -eq 'provider_changed') { return '200/21;100/10' }
  return '200/20;100/10'
}
function Get-ProviderIdentity {
  param($provider)
  if ([PreparedActionFake]::Phase -eq 'act' -and 'CASE' -eq 'provider_changed') { return '200/21' }
  return '200/20'
}
function Get-ControlOwnership {
  param($e, $cache=$null, $ScanProviders=$null, [switch]$Prepare, $PreparedBinding=$null)
  if (-not $e.Current.IsEnabled) { return $null }
  if ($null -eq $cache) { $chain=Get-ProviderChain 200 } else {
    if (-not $cache.ContainsKey([uint32]200)) { $cache[[uint32]200]=Get-ProviderChain 200 }
    $chain=$cache[[uint32]200]
  }
  if ($null -ne $ScanProviders) { $ScanProviders[[uint32]200]='200/20' }
  if ([PreparedActionFake]::Phase -eq 'act' -and 'CASE' -eq 'stale') { throw 'stale element' }
  $binding="$chain|$($e.Renderer)"
  if ($null -ne $PreparedBinding) { $PreparedBinding.Value=$binding }
  if ($Prepare) { return $binding }
  if ([PreparedActionFake]::Phase -ne 'act') { throw 'prepare-phase hit test' }
  $hit=$e.Hit
  if ([object]::ReferenceEquals($e,$script:second) -and 'CASE' -eq 'second_pass_changed') { $e.Hit=$true }
  if ([object]::ReferenceEquals($e,$script:first) -and -not $script:changedAfterSelection) {
    if ('CASE' -eq 'added_after_selection') { $script:controls += New-Control $true }
    if ('CASE' -eq 'renamed_after_selection') { $script:second.Current.Name='Refresh'; $script:second.Hit=$true }
    $script:changedAfterSelection=$true
  }
  if ($hit) { return "$binding|56" }
  return $null
}
function New-Control($hit) {
  $e=[pscustomobject]@{Hit=$hit;Renderer=55;Invoke=$true;Dropdown=$false;Current=[pscustomobject]@{
    Name='Refresh';IsEnabled=$true;IsOffscreen=$false;ProcessId=200
  }}
  $e | Add-Member ScriptMethod TryGetCurrentPattern {
    param($pattern,$output)
    if ($pattern -eq [System.Windows.Automation.InvokePattern]::Pattern) {
      $invoke=[pscustomobject]@{}
      $invoke | Add-Member ScriptMethod Invoke { $script:invokes++ }
      $output.Value=$invoke
      return $this.Invoke
    }
    return $this.Dropdown
  }
  return $e
}
$script:first=New-Control $true
$script:second=New-Control $false
$script:controls=@($script:first,$script:second)
if ('CASE' -in @('renamed_at_act','renamed_after_selection')) { $script:second.Current.Name='Other' }
if ('CASE' -eq 'newly_enabled') { $script:second.Current.IsEnabled=$false }
$script:root=[pscustomobject]@{}
$script:root | Add-Member ScriptMethod FindAll {
  param($scope,$condition)
  $script:scans++
  if ($script:scans -eq 2) {
    # The act phase starts with the first rediscovery; the world may change in between.
    $script:events += 'act'
    if ('CASE' -eq 'ambiguous') { $script:second.Hit=$true }
    if ('CASE' -eq 'disabled') { $script:first.Current.IsEnabled=$false }
    if ('CASE' -eq 'newly_enabled') { $script:second.Current.IsEnabled=$true; $script:second.Hit=$true }
    if ('CASE' -eq 'renderer_changed') { $script:first.Renderer=57 }
    if ('CASE' -eq 'no_invoke') { $script:first.Invoke=$false }
    if ('CASE' -eq 'dropdown') { $script:first.Dropdown=$true }
    if ('CASE' -eq 'added_at_act') { $script:controls += New-Control $true }
    if ('CASE' -eq 'renamed_at_act') { $script:second.Current.Name='Refresh'; $script:second.Hit=$true }
    if ('CASE' -eq 'replaced_at_act') { $script:controls=@((New-Control $true),$script:second) }
    [PreparedActionFake]::Phase='act'
  }
  $script:events += "scan:$([PreparedActionFake]::Phase)"
  if ($condition -is [System.Windows.Automation.AndCondition]) {
    $terms=$condition.GetConditions()
    if ($terms[0].Property -ne [System.Windows.Automation.AutomationElement]::NameProperty -or
        $terms[0].Value -cne 'Refresh' -or
        $terms[1] -isnot [System.Windows.Automation.OrCondition]) { throw 'query not narrow' }
    $types=$terms[1].GetConditions()
    if ($scope -ne [System.Windows.Automation.TreeScope]::Descendants -or $types.Count -ne 2 -or
        $types[0].Property -ne [System.Windows.Automation.AutomationElement]::ControlTypeProperty -or
        $types[1].Property -ne [System.Windows.Automation.AutomationElement]::ControlTypeProperty -or
        $types[0].Value -ne [System.Windows.Automation.ControlType]::Button.Id -or
        $types[1].Value -ne [System.Windows.Automation.ControlType]::SplitButton.Id) { throw 'wrong control types' }
    return @($script:controls | Where-Object { $_.Current.Name -ceq 'Refresh' })
  }
  if ($condition.Value -eq [System.Windows.Automation.ControlType]::Button.Id) {
    return $script:controls
  }
  return @()
}
function Test-Target { return $script:root }
SELECTION
MAIN
[pscustomobject]@{
  scans=$script:scans; invokes=$script:invokes; events=$script:events
  eligible=@($script:controls | Where-Object {
    $_.Current.Name -ceq 'Refresh' -and $_.Current.IsEnabled -and $_.Hit -and $_.Invoke -and -not $_.Dropdown
  }).Count
} | ConvertTo-Json -Compress
""".replace("CASE", case)
        .replace("SELECTION", selection)
        .replace("MAIN", main)
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    action_result, facts = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if case.startswith(("added_", "renamed_")):
        assert facts["eligible"] == 2, result.stdout
    elif case in {"valid", "replaced_at_act"}:
        assert facts["eligible"] == 1, result.stdout
    assert facts["invokes"] == (1 if case == "valid" else 0), result.stdout
    assert action_result["invoked"] is (case == "valid")
    assert facts["events"][:3] == ["scan:prepare", "provider:prepare", "act"], result.stdout
    assert facts["events"][3] == "scan:act", result.stdout
    if case == "valid":
        assert facts["scans"] == 3
        # Two reacquisition passes, then the final ownership check before and after the occlusion walk.
        assert facts["events"].count("provider:act") == 4
    elif case in {"ambiguous", "second_pass_changed"}:
        assert action_result["reason"] == "ambiguous_named_control"
    elif case == "provider_changed":
        assert action_result["reason"] == "provider_identity_changed"
    elif case not in {"valid", "stale"}:
        assert action_result["reason"] == "selected_control_changed"


@pytest.mark.parametrize(
    ("table_mode", "partition_mode", "kind", "refreshed"),
    [
        (0, 99, 4, BASELINE),
        (0, 5, 4, BASELINE),
        (0, 0, 1, BASELINE),
        (0, 0, 4, None),
        (0, 0, 4, datetime(2026, 10, 28, 12, 0)),
    ],
)
def test_snapshot_refuses_unresolved_or_unsupported_source_metadata(
    table_mode: object, partition_mode: object, kind: int, refreshed: object
) -> None:
    connection = _Connection(
        tables=[(10, "Orders", table_mode)],
        partitions=[_partition(kind=kind, mode=partition_mode, refreshed=refreshed)],
    )

    with pytest.raises(DesktopActionError):
        _snapshot_from_connection(connection, "catalog-1")


def test_snapshot_refuses_duplicate_source_identity_and_empty_source_set() -> None:
    duplicate = _Connection(
        tables=[(10, "Orders", 0)],
        partitions=[_partition(), _partition()],
    )
    empty = _Connection(tables=[(10, "Orders", 0)], partitions=[])

    with pytest.raises(DesktopActionError, match="duplicate source"):
        _snapshot_from_connection(duplicate, "catalog-1")
    with pytest.raises(DesktopActionError, match="no supported"):
        _snapshot_from_connection(empty, "catalog-1")


def test_snapshot_refuses_unresolved_or_directquery_model_default() -> None:
    for mode in (None, 1, 2, 3, 4, 5, 99):
        connection = _Connection(
            tables=[(10, "Orders", None)],
            partitions=[_partition(mode=None)],
            default_mode=mode,
        )
        with pytest.raises(DesktopActionError, match="model default"):
            _snapshot_from_connection(connection, "catalog-1")


def test_completion_requires_same_import_m_set_all_ready_and_strictly_newer_after_action() -> None:
    before = _snapshot(ticks=100)
    after = _snapshot(ticks=200)

    assert check_completion(before, after, 150).complete
    assert not check_completion(before, before, 100).complete
    assert not check_completion(before, _snapshot(ticks=100), 99).complete
    assert not check_completion(before, _snapshot(ticks=200, state=0), 150).complete
    assert not check_completion(before, _snapshot(ticks=149), 150).complete
    assert not check_completion(before, _snapshot(partition_id=60, ticks=200), 150).complete
    assert not check_completion(before, _snapshot(table_id=11, ticks=200), 150).complete
    assert not check_completion(before, after, 0).complete


_NEVER_PROCESSED_TICKS = 536151744000000000


def _mixed(*states: int, ticks: int = _NEVER_PROCESSED_TICKS) -> PartitionSnapshot:
    return PartitionSnapshot(
        tuple(
            partition
            for index, state in enumerate(states)
            for partition in _snapshot(partition_id=59 + index, ticks=ticks, state=state).partitions
        )
    )


@pytest.mark.parametrize("state", [0])
def test_baseline_refuses_every_other_state_naming_only_the_value(state: int) -> None:
    for snapshot in (_mixed(state), _mixed(1, state), _mixed(3, state, 1)):
        with pytest.raises(DesktopActionError) as refusal:
            actions.check_baseline(snapshot)
        assert str(refusal.value) == f"initial source partition state is not READY or never-processed (state {state})"


@pytest.mark.parametrize("state", [True, 3.0])
def test_baseline_refuses_untyped_states(state: object) -> None:
    with pytest.raises(DesktopActionError, match=r"\(state non-integer\)"):
        actions.check_baseline(_mixed(3, state))  # type: ignore[arg-type]


def test_baseline_refuses_an_empty_source_set() -> None:
    with pytest.raises(DesktopActionError, match="empty"):
        actions.check_baseline(PartitionSnapshot(()))


def test_count_refreshed_counts_partial_progress_and_never_processed_baselines() -> None:
    """T14: one of two advanced is 1; a never-processed baseline counts only READY, fresh partitions."""
    before = PartitionSnapshot((*_snapshot(ticks=100).partitions, *_snapshot(partition_id=60, ticks=100).partitions))
    after = PartitionSnapshot((*_snapshot(ticks=200).partitions, *_snapshot(partition_id=60, ticks=100).partitions))
    assert actions.count_refreshed(before, after, 150) == 1
    start = _NEVER_PROCESSED_TICKS + 1_000
    assert actions.count_refreshed(_mixed(3, 1), _mixed(3, 1, ticks=start), start) == 1
    assert actions.count_refreshed(_mixed(3, 1), _mixed(1, 1, ticks=start), start) == 2
    assert actions.count_refreshed(_snapshot(ticks=100), _snapshot(partition_id=60, ticks=200), 150) is None


@pytest.mark.parametrize("state", [8])
def test_operator_refresh_refuses_a_non_ready_baseline_before_any_action(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], state: int
) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)
    monkeypatch.setattr(refresh_pbip_model, "read_partition_snapshot", lambda *_args, **_kwargs: _mixed(3, state))

    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 2
    assert calls == []
    assert f"not READY or never-processed (state {state}))" in capsys.readouterr().out


def test_action_protocol_requires_exact_target() -> None:
    result = _read_action_output(
        _action_payload(),
        "Refresh",
        pid=123,
        expected_process_start="456",
        root_hwnd=789,
    )

    assert result.invoked and result.reason == "invoke_returned"
    with pytest.raises(DesktopActionError, match="did not match"):
        _read_action_output(
            _action_payload(root_hwnd="999"),
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
        )


def test_action_protocol_refuses_v1_schema() -> None:
    with pytest.raises(DesktopActionError, match="unsupported protocol"):
        _read_action_output(
            _action_payload(schema="pbip.desktop-action.v1"),
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
        )


@pytest.mark.parametrize(
    "focus_api",
    [
        "SetForegroundWindow",
        "AttachThreadInput",
        "WindowFromPoint",
    ],
)
def test_action_helper_source_names_no_focus_or_screen_hit_test_api(focus_api: str) -> None:
    # Word boundaries: ChildWindowFromPointEx is the in-root descent primitive and is allowed.
    assert not re.search(rf"\b{focus_api}\b", actions.ACTION_SCRIPT.read_text(encoding="utf-8"))


def test_action_protocol_refuses_invoke_without_typed_start_or_named_status() -> None:
    with pytest.raises(DesktopActionError, match="did not establish"):
        _read_action_output(
            _action_payload(action_started_ticks=None),
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
        )
    with pytest.raises(DesktopActionError, match="ambiguous"):
        _read_action_output(
            _action_payload(status="error", invoked=False),
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
        )


def test_action_child_timeout_is_killed_and_reaped(monkeypatch: pytest.MonkeyPatch) -> None:
    class _TimedOutChild:
        returncode = None
        stdout = SimpleNamespace(close=lambda: None)
        calls = 0
        killed = False
        waited = False

        def __enter__(self) -> "_TimedOutChild":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def communicate(self, timeout: float):  # pylint: disable=unused-argument
            self.calls += 1
            assert timeout > 0
            if self.calls == 1:
                raise subprocess.TimeoutExpired("powershell.exe", timeout)
            return ("", "")

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

        def wait(self, timeout: float) -> int:  # pylint: disable=unused-argument
            self.waited = True
            return self.returncode

    child = _TimedOutChild()
    monkeypatch.setattr(actions, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(actions.subprocess, "Popen", lambda *_args, **_kwargs: child)

    with pytest.raises(DesktopActionError, match="bounded deadline"):
        invoke_desktop_action(
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
            timeout_seconds=0.1,
        )
    assert child.killed and child.waited and child.calls == 1


def test_expired_action_deadline_refuses_before_starting_a_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(actions.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("child started"))

    with pytest.raises(DesktopActionError, match="deadline has already expired"):
        invoke_desktop_action(
            "Refresh",
            pid=123,
            expected_process_start="456",
            root_hwnd=789,
            timeout_seconds=0,
        )


@pytest.mark.parametrize(
    "arguments,refusal",
    [
        (["--save-only", "--canaries", "Orders", "--no-save"], "--save-only cannot be combined with --no-save"),
        (["--save-only", "--canaries", "Orders", "--verify-only"], "--save-only cannot be combined with --verify-only"),
        (["--save-only"], "--save-only requires --canaries"),
    ],
)
def test_incompatible_arguments_refuse_before_any_desktop_contact(
    arguments: list[str], refusal: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_preflight", lambda *_args: pytest.fail("Desktop contact"))

    assert refresh_pbip_model.main(["--pid", "123", *arguments]) == 2
    assert capsys.readouterr().out == f"REFRESH: ERROR {refusal}\n"


def _wire_ui_route(monkeypatch: pytest.MonkeyPatch, *, no_save: bool = False, rows: int = 1):
    baseline = _snapshot(ticks=100)
    identity = SimpleNamespace(pid=123, port=49157, process_start="456")
    context = UIRefreshContext(123, 49157, SimpleNamespace(identity=identity), 789)
    calls: list[str] = []
    refresh_action = ActionResult("Refresh", True, "invoke_returned", 200)
    save_action = ActionResult("Save", True, "invoke_returned", 300)

    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_command", lambda: ["controlled-bridge"])
    monkeypatch.setattr(
        refresh_pbip_model,
        "_ui_bridge_status",
        lambda *_args, **_kwargs: {
            "status": "ready",
            "instances": [
                {
                    "pid": 123,
                    "bridgeStatus": "connected",
                    "currentFilePath": str(Path("controlled.pbip").resolve()),
                    "hasUnsavedChanges": False,
                }
            ],
        },
    )
    monkeypatch.setattr(refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: Path("missing-cache.abf"))
    monkeypatch.setattr(
        refresh_pbip_model, "_ui_observer_state", lambda *_args, **_kwargs: SimpleNamespace(state="READY")
    )
    monkeypatch.setattr(refresh_pbip_model, "bound_call", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(refresh_pbip_model, "read_partition_snapshot", lambda *_args, **_kwargs: baseline)
    monkeypatch.setattr(
        refresh_pbip_model,
        "invoke_desktop_action",
        lambda action, **_kwargs: calls.append(action) or (refresh_action if action == "Refresh" else save_action),
    )
    monkeypatch.setattr(
        refresh_pbip_model,
        "_wait_for_engine_completion",
        lambda *_args, **_kwargs: (True, CompletionResult(True, "all partitions advanced")),
    )

    def probe(*_args, **_kwargs):
        calls.append("canaries")
        return [SimpleNamespace(table="Orders", returned_rows=rows)]

    monkeypatch.setattr(refresh_pbip_model, "probe_observations", probe)
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", lambda *_args, **_kwargs: 0)
    args = SimpleNamespace(
        refresh_absolute_timeout_seconds=10,
        no_save=no_save,
        canaries=["Orders"],
        verify_only=False,
    )
    return context, args, calls


def test_positive_bound_canaries_invoke_one_ui_save_without_a_dirty_flag_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)

    result = refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args)

    assert result == 0
    assert calls == ["Refresh", "canaries", "Save"]


def _scripted_progress(monkeypatch: pytest.MonkeyPatch, reads: list[object]) -> tuple[list[float], list[str]]:
    """Drive `_Progress._tick` by hand: a controlled clock and scripted job counts or read errors."""
    clock = [0.0]
    connections: list[str] = []
    values = iter(reads)

    class Connection:
        def __init__(self) -> None:
            connections.append("open")

        def Close(self) -> None:  # pylint: disable=invalid-name
            connections.append("close")

    def jobs(_connection) -> int:
        value = next(values)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(refresh_pbip_model, "_progress_clock", lambda: clock[0])
    monkeypatch.setattr(refresh_pbip_model, "_open_progress_connection", lambda _context: Connection())
    monkeypatch.setattr(refresh_pbip_model, "_process_jobs", jobs)
    return clock, connections


def test_progress_read_error_prints_unknown_then_reconnects_without_a_stale_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock, connections = _scripted_progress(monkeypatch, [3, OSError("popup"), 0])
    progress = refresh_pbip_model._Progress(_held_ui_context(), "refreshing")
    for _ in range(3):
        clock[0] += 5
        progress._tick()

    assert capsys.readouterr().out.splitlines() == [
        "REFRESH_STATUS elapsed=5s phase=refreshing process_jobs=3 dialog=none",
        "REFRESH_STATUS elapsed=10s phase=refreshing process_jobs=? dialog=none",
        "REFRESH_STATUS elapsed=15s phase=refreshing process_jobs=0 dialog=none",
    ]
    assert connections == ["open", "close", "open"]


def test_progress_prints_on_changes_and_every_ten_seconds_while_waiting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock, _connections = _scripted_progress(monkeypatch, [1, 1, 1, 2, 2, 2])
    progress = refresh_pbip_model._Progress(_held_ui_context(), "refreshing")
    for moment in (0, 9, 10, 11):
        clock[0] = moment
        progress._tick()
    monkeypatch.setattr(refresh_pbip_model, "_dialog_field", lambda _context: '"Sign in"')
    clock[0] = 12
    progress._tick()
    progress.phase("canaries")
    clock[0] = 13
    progress._tick()

    assert capsys.readouterr().out.splitlines() == [
        "REFRESH_STATUS elapsed=0s phase=refreshing process_jobs=1 dialog=none",
        "REFRESH_STATUS elapsed=10s phase=refreshing process_jobs=1 dialog=none",
        "REFRESH_STATUS elapsed=11s phase=refreshing process_jobs=2 dialog=none",
        'REFRESH_STATUS elapsed=12s phase=refreshing process_jobs=2 dialog="Sign in"',
        'REFRESH_STATUS elapsed=13s phase=canaries process_jobs=2 dialog="Sign in"',
    ]


@pytest.mark.parametrize(
    "jobs,dialog,phase",
    [
        (3, '""', "refreshing"),
        (OSError("unreadable"), '""', "refreshing"),
        (0, "none", "refreshing"),
        (0, "?", "refreshing"),
        (0, '""', "committed"),
    ],
    ids=["engine-busy", "jobs-unknown", "no-dialog", "dialog-unknown", "not-refreshing"],
)
def test_only_a_dialog_held_two_minutes_with_no_engine_work_is_announced(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], jobs: object, dialog: str, phase: str
) -> None:
    """Desktop's own popup is modal for most of a healthy load, so a dialog alone is never announced.

    Only 120 s of consecutive reads with a dialog and zero `Process` jobs while refreshing earn one
    `REFRESH_ATTENTION` line per episode; the read at 60 s restarts the count.
    """
    moments = (0, 60, 65, 180, 185, 190, 195, 200, 320)
    clock, _connections = _scripted_progress(monkeypatch, [0, jobs, 0, 0, 0, 0, 3, 0, 0])
    dialogs = iter(['""', dialog] + ['""'] * 7)
    monkeypatch.setattr(refresh_pbip_model, "_dialog_field", lambda _context: next(dialogs))
    progress = refresh_pbip_model._Progress(_held_ui_context(), "refreshing")
    for moment in moments:
        clock[0] = moment
        progress.phase(phase if moment == 60 else "refreshing")
        progress._tick()

    attention = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("REFRESH_STATUS")]
    assert attention == [
        f'REFRESH_ATTENTION elapsed={moment}s dialog="" open=120s process_jobs=0: ask a human to check Desktop; '
        "the refresh keeps waiting"
        for moment in (185, 320)
    ]


@pytest.mark.parametrize("saved", [True, False])
def test_progress_summary_sums_each_phase(monkeypatch: pytest.MonkeyPatch, saved: bool) -> None:
    clock, _connections = _scripted_progress(monkeypatch, [])
    progress = refresh_pbip_model._Progress(_held_ui_context())
    for moment, phase in ((10, "refreshing"), (70, "committed"), (75, "canaries"), (80, "saving")):
        if phase != "saving" or saved:
            clock[0] = moment
            progress.phase(phase)
    clock[0] = 90

    assert progress.finish() == (
        "REFRESH_SUMMARY total=90s refresh=75s canaries=5s save=10s"
        if saved
        else "REFRESH_SUMMARY total=90s refresh=75s canaries=15s save=skipped"
    )


@pytest.mark.parametrize("completes_on_read", [3, None])
def test_zero_process_jobs_neither_ends_the_wait_nor_changes_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], completes_on_read: int | None
) -> None:
    """Only typed partition completion ends the wait: an idle job count is reported, never acted on."""
    wait = refresh_pbip_model._wait_for_engine_completion
    context, args, calls = _wire_ui_route(monkeypatch, no_save=True)
    args.refresh_absolute_timeout_seconds = 1.0
    reads: list[int] = []

    def completion(*_args, **_kwargs) -> CompletionResult:
        reads.append(len(reads) + 1)
        return CompletionResult(reads[-1] == completes_on_read, "controlled completion")

    monkeypatch.setattr(refresh_pbip_model, "_wait_for_engine_completion", wait)
    monkeypatch.setattr(refresh_pbip_model, "_read_completion_snapshot", lambda *_args: _snapshot(ticks=300))
    monkeypatch.setattr(refresh_pbip_model, "check_completion", completion)
    monkeypatch.setattr(
        refresh_pbip_model, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda _s: time.sleep(0.01))
    )
    monkeypatch.setattr(refresh_pbip_model, "_open_progress_connection", lambda _context: SimpleNamespace())
    monkeypatch.setattr(refresh_pbip_model, "_process_jobs", lambda _connection: 0)

    result = refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args)

    output = capsys.readouterr().out
    assert "process_jobs=0" in output
    if completes_on_read:
        assert result == 0, output
        assert reads == [1, 2, 3], "the wait ended before typed completion"
        assert calls == ["Refresh", "canaries"]
    else:
        assert result == 3, output
        assert len(reads) > 3
        assert "REFRESH: TIMEOUT - engine completion not established" in output
        assert calls == ["Refresh"]


@pytest.mark.parametrize("jobs", [0, OSError("unreadable")], ids=["zero", "unknown"])
def test_idle_or_unreadable_process_jobs_never_withhold_save(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], jobs: object
) -> None:
    """A Save path with progress reading `0` or `?`: Save still runs and the exit code is unchanged."""
    context, args, calls = _wire_ui_route(monkeypatch)

    def read_jobs(_connection) -> int:
        if isinstance(jobs, Exception):
            raise jobs
        return jobs

    monkeypatch.setattr(refresh_pbip_model, "_open_progress_connection", lambda _context: SimpleNamespace())
    monkeypatch.setattr(refresh_pbip_model, "_process_jobs", read_jobs)

    result = refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args)

    output = capsys.readouterr().out
    assert f"process_jobs={'?' if isinstance(jobs, Exception) else 0}" in output
    assert result == 0, output
    assert calls == ["Refresh", "canaries", "Save"]


def test_failure_exit_still_prints_the_timing_summary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)
    monkeypatch.setattr(refresh_pbip_model, "_wait_for_engine_completion", lambda *_args, **_kwargs: (False, None))

    result = refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args)

    lines = capsys.readouterr().out.splitlines()
    assert result == 3
    assert calls == ["Refresh"]
    refusal = lines.index("REFRESH: TIMEOUT - engine completion not established before the bounded deadline")
    summaries = [line for line in lines if line.startswith("REFRESH_SUMMARY ")]
    assert len(summaries) == 1, lines
    assert lines.index(summaries[0]) > refusal
    assert summaries[0].endswith("save=skipped")


def test_no_save_and_failed_completion_never_invoke_ui_save(monkeypatch: pytest.MonkeyPatch) -> None:
    context, args, calls = _wire_ui_route(monkeypatch, no_save=True)
    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 0
    assert calls == ["Refresh", "canaries"]

    context, args, calls = _wire_ui_route(monkeypatch)
    monkeypatch.setattr(
        refresh_pbip_model,
        "_wait_for_engine_completion",
        lambda *_args, **_kwargs: (False, None),
    )
    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 3
    assert calls == ["Refresh"]


@pytest.mark.parametrize("late_stage", ["observer", "identity", "snapshot", "save_binding", "save_identity"])
def test_ui_deadline_rejects_late_preflight_and_save_rechecks(monkeypatch: pytest.MonkeyPatch, late_stage: str) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)
    clock = [100.0]
    monkeypatch.setattr(refresh_pbip_model.time, "monotonic", lambda: clock[0])
    stages = {"binding": 0, "identity": 0}
    # The pre-Save recheck is the first bound no-op read and the second model-identity gate:
    # no bound no-op read precedes Refresh (#793).
    save_ordinal = {"binding": 1, "identity": 2}
    original_snapshot = refresh_pbip_model.read_partition_snapshot

    def run_stage(stage):
        if stage in stages:
            stages[stage] += 1
        current = f"save_{stage}" if stage in stages and stages[stage] == save_ordinal[stage] else stage
        if current == late_stage:
            clock[0] = 111.0

    def observe(*_args, **_kwargs):
        run_stage("observer")
        return SimpleNamespace(state="READY")

    def bound_read(*_args, **_kwargs):
        run_stage("binding")

    def identity(*_args, **_kwargs):
        run_stage("identity")
        return True

    def snapshot(*_args, **_kwargs):
        run_stage("snapshot")
        return original_snapshot(context.bound)

    monkeypatch.setattr(refresh_pbip_model, "_ui_observer_state", observe)
    monkeypatch.setattr(refresh_pbip_model, "bound_call", bound_read)
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", identity)
    monkeypatch.setattr(refresh_pbip_model, "read_partition_snapshot", snapshot)

    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) != 0
    assert calls == (["Refresh", "canaries"] if late_stage.startswith("save_") else [])
    if late_stage == "observer":
        assert stages["identity"] == 0, "the model gate ran after the held observer exhausted the deadline"


def test_empty_data_or_failed_binding_never_authorizes_ui_save(monkeypatch: pytest.MonkeyPatch) -> None:
    context, args, calls = _wire_ui_route(monkeypatch, rows=0)
    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 0
    assert calls == ["Refresh", "canaries"]

    context, args, calls = _wire_ui_route(monkeypatch)
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", lambda *_args, **_kwargs: False)
    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 2
    assert not calls


def test_unknown_observer_after_invoke_prevents_canary_and_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)
    observed = 0

    def observe(*_args, **_kwargs):
        nonlocal observed
        observed += 1
        if observed == 1:
            return SimpleNamespace(state="READY")
        raise refresh_pbip_model.CredentialUnknownError(123, "observer_incomplete")

    monkeypatch.setattr(refresh_pbip_model, "_ui_observer_state", observe)

    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 3
    assert calls == ["Refresh"]


def test_identity_recheck_refuses_save(monkeypatch: pytest.MonkeyPatch) -> None:
    context, args, calls = _wire_ui_route(monkeypatch)
    gates = iter((True, False))
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", lambda *_args, **_kwargs: next(gates))
    assert refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args) == 2
    assert calls == ["Refresh", "canaries"]


@pytest.mark.parametrize("left", ["unknown", "dialog"])
@pytest.mark.parametrize("phase", ["Refresh", "Save"])
def test_settle_refuses_when_desktop_never_returns_to_ready(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], phase: str, left: str
) -> None:
    """T9: whatever is left once the settle window ends refuses; canaries and Save stay withheld."""
    context, args, calls = _wire_ui_route(monkeypatch)
    monkeypatch.setattr(refresh_pbip_model, "UI_SETTLE_SECONDS", 0.3)
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    window = DesktopWindow("", "", 100, 100, hwnd=888, owner_hwnd=789, complete=False, reason="patterns_incomplete")
    after_action = (
        Observation(pid="123", process_started_at="456", target_window=root, complete=False, unknown_reason="ambiguous")
        if left == "unknown"
        else Observation(
            pid="123",
            process_started_at="456",
            target_window=root,
            dialog=DialogFinding(window, "Microsoft Power BI Desktop"),
        )
    )
    monkeypatch.setattr(
        refresh_pbip_model,
        "_ui_observer_state",
        lambda *_args, **_kwargs: after_action if calls[-1:] == [phase] else SimpleNamespace(state="READY"),
    )

    result = refresh_pbip_model._ui_refresh_locked(context, Path("missing-cache.abf"), args)

    output = capsys.readouterr().out
    assert calls == (["Refresh"] if phase == "Refresh" else ["Refresh", "canaries", "Save"])
    assert "DATA_OK" not in output
    assert result == 3, output
    if left == "unknown":
        stage = "Completion" if phase == "Refresh" else "Post-Save"
        assert f"REFRESH: CREDENTIAL_UNKNOWN pid=123; {stage} observation unavailable" in output
    else:
        assert (
            'REFRESH: DIALOG_NEEDS_HUMAN pid=123; a Power BI Desktop dialog is open: "Microsoft Power BI Desktop"'
            in output
        )


def test_safe_save_runs_after_ordered_safety_checks_and_persists_verified_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    emit_verdict = refresh_pbip_model._emit_data_verdict
    context, args, calls = _wire_ui_route(monkeypatch)
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"old synthetic cache")
    os.utime(cache, (100, 100))
    safety_checks: list[str] = []

    def invoke(action: str, **kwargs) -> ActionResult:
        assert kwargs["pid"] == 123
        assert kwargs["expected_process_start"] == "456"
        assert kwargs["root_hwnd"] == 789
        assert 0 < kwargs["timeout_seconds"] <= 20
        calls.append(action)
        if action == "Save":
            assert safety_checks == ["observer", "model", "observer", "observer", "binding", "model"]
            cache.write_bytes(b"synthetic cache updated by named Save")
            os.utime(cache, (200, 200))
        return ActionResult(action, True, "invoke_returned", 200)

    def observe(*_args, **_kwargs):
        safety_checks.append("observer")
        return SimpleNamespace(state="READY")

    def bind(*_args, **_kwargs):
        safety_checks.append("binding")

    monkeypatch.setattr(refresh_pbip_model, "_ui_observer_state", observe)
    monkeypatch.setattr(refresh_pbip_model, "bound_call", bind)
    monkeypatch.setattr(
        refresh_pbip_model, "_identity_gate", lambda *_args, **_kwargs: safety_checks.append("model") or True
    )
    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", invoke)
    monkeypatch.setattr(refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: cache)
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", emit_verdict)

    assert refresh_pbip_model._ui_refresh_locked(context, cache, args) == 0
    assert calls == ["Refresh", "canaries", "Save"]
    assert safety_checks == [
        "observer",
        "model",
        "observer",
        "observer",
        "binding",
        "model",
        "observer",
        "binding",
    ]
    output = capsys.readouterr().out
    assert "REFRESH: DATA_OK + PERSISTED" in output
    assert "NOT_PERSISTED" not in output
    assert output.count("REFRESH_SUMMARY ") == 1, output


@pytest.mark.parametrize("failure", ["action", "dirty", "binding", "deadline"])
def test_real_save_failures_are_not_cleared(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], failure: str
) -> None:
    emit_verdict = refresh_pbip_model._emit_data_verdict
    context, args, calls = _wire_ui_route(monkeypatch)
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"old synthetic cache")
    os.utime(cache, (100, 100))
    bridge_status = refresh_pbip_model._ui_bridge_status
    clock = [100.0]
    monkeypatch.setattr(refresh_pbip_model.time, "monotonic", lambda: clock[0])

    def invoke(action: str, **_kwargs) -> ActionResult:
        calls.append(action)
        if action == "Save" and failure != "cache":
            cache.write_bytes(b"synthetic updated cache")
            os.utime(cache, (200, 200))
        return ActionResult(action, failure != "action" or action == "Refresh", "controlled", 200)

    def status(*_args, **_kwargs):
        payload = bridge_status(["controlled-bridge"], 123, 110.0)
        if failure in {"dirty", "unknown_clean"}:
            payload["instances"][0]["hasUnsavedChanges"] = True if failure == "dirty" else None
        if failure == "deadline":
            clock[0] = 111.0
        return payload

    def observe(*_args, **_kwargs):
        if calls and calls[-1] == "Save" and failure == "observer":
            raise refresh_pbip_model.CredentialUnknownError(123, "observer_incomplete")
        return SimpleNamespace(state="READY")

    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", invoke)
    monkeypatch.setattr(refresh_pbip_model, "_ui_bridge_status", status)
    monkeypatch.setattr(refresh_pbip_model, "_ui_observer_state", observe)
    monkeypatch.setattr(
        refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: None if failure == "binding" else cache
    )
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", emit_verdict)

    assert refresh_pbip_model._ui_refresh_locked(context, cache, args) == (3 if failure == "observer" else 1)
    assert calls == ["Refresh", "canaries", "Save"]
    output = capsys.readouterr().out
    assert ("REFRESH: CREDENTIAL_UNKNOWN" if failure == "observer" else "REFRESH: NOT_PERSISTED") in output
    assert "REFRESH: DATA_OK" not in output
    assert "  data   : 'Orders' - data present" in output, "a failed Save must not hide the data check"


def _wire_main(monkeypatch: pytest.MonkeyPatch, context: UIRefreshContext, instance: dict, cache: Path) -> None:
    """Route `main` to the controlled Desktop of `_wire_ui_route`, with `instance` as its bridge entry."""
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", lambda *_args: instance)
    monkeypatch.setattr(
        refresh_pbip_model, "_ui_bridge_status", lambda *_args, **_kwargs: {"status": "ready", "instances": [instance]}
    )
    monkeypatch.setattr(
        refresh_pbip_model,
        "_credential_state",
        lambda _pid, **_kwargs: Observation(pid="123", process_started_at="456", target_window=root),
    )
    monkeypatch.setattr(refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: cache)
    monkeypatch.setattr(refresh_pbip_model, "discover_port", lambda _pid: 49157)
    monkeypatch.setattr(refresh_pbip_model, "bind_desktop", lambda *_args, **_kwargs: context.bound)


@pytest.mark.parametrize("dirty_after_save", [False, True])
def test_save_only_never_refreshes_and_earns_save_ok_only_on_a_clean_post_save_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], dirty_after_save: bool
) -> None:
    emit_verdict = refresh_pbip_model._emit_data_verdict
    context, _args, calls = _wire_ui_route(monkeypatch)
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"old synthetic cache")
    os.utime(cache, (100, 100))
    # MCP edits leave Desktop dirty; --save-only accepts that before its Save.
    instance = {**_ready_bridge()["instances"][0], "hasUnsavedChanges": True}
    wired_invoke = refresh_pbip_model.invoke_desktop_action

    def invoke(action: str, **kwargs) -> ActionResult:
        if action == "Save":
            cache.write_bytes(b"synthetic cache updated by named Save")
            os.utime(cache, (200, 200))
            instance["hasUnsavedChanges"] = dirty_after_save
        return wired_invoke(action, **kwargs)

    _wire_main(monkeypatch, context, instance, cache)
    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", invoke)
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", emit_verdict)

    result = refresh_pbip_model.main(["--pid", "123", "--save-only", "--canaries", "Orders"])

    output = capsys.readouterr().out
    assert "Refresh" not in calls
    assert "Save persists everything loaded in this Desktop" in output
    assert output.count("  data   : 'Orders' - data present") == 1, "canaries print once, even if Save fails"
    if dirty_after_save:
        assert result == 1, output
        assert calls == ["canaries", "Save"]
        assert "verification unavailable: DesktopActionError: post-Save bridge clean state unestablished)" in output
        assert "SAVE_OK" not in output
    else:
        assert result == 0, output
        assert calls == ["canaries", "Save"]
        assert "REFRESH: SAVE_OK" in output
        assert "DATA_OK" not in output
        assert output.count("REFRESH_SUMMARY ") == 1, output


def test_save_only_post_save_model_check_refuses_with_wrong_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The model check runs against the TMDL Save just wrote; a mismatch there exits 2, never SAVE_OK."""
    identity_gate = refresh_pbip_model._identity_gate
    context, _args, calls = _wire_ui_route(monkeypatch)
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"old synthetic cache")
    instance = {**_ready_bridge()["instances"][0], "hasUnsavedChanges": True}
    wired_invoke = refresh_pbip_model.invoke_desktop_action

    def invoke(action: str, **kwargs) -> ActionResult:
        if action == "Save":
            instance["hasUnsavedChanges"] = False
        return wired_invoke(action, **kwargs)

    def model_check(_port: int, _cache: Path) -> tuple[bool, str]:
        assert calls == ["canaries", "Save"], "the post-Save model check ran before Save"
        return False, "controlled mismatch"

    _wire_main(monkeypatch, context, instance, cache)
    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", invoke)
    monkeypatch.setattr(refresh_pbip_model, "_identity_gate", identity_gate)
    monkeypatch.setattr(refresh_pbip_model, "same_model", model_check)

    result = refresh_pbip_model.main(["--pid", "123", "--save-only", "--canaries", "Orders"])

    output = capsys.readouterr().out
    assert result == 2, output
    assert calls == ["canaries", "Save"]
    assert "REFRESH: WRONG_MODEL" in output
    assert "SAVE_OK" not in output


@pytest.mark.parametrize("refusal", ["binding", "no_data"])
def test_save_only_refuses_before_save_so_the_cache_is_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], refusal: str
) -> None:
    """A wrong binding (another catalogue on the port) or empty canaries refuse before Save, never after."""
    emit_verdict = refresh_pbip_model._emit_data_verdict
    context, _args, calls = _wire_ui_route(monkeypatch, rows=0 if refusal == "no_data" else 1)
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"old synthetic cache")
    instance = {**_ready_bridge()["instances"][0], "hasUnsavedChanges": True}
    wired_invoke = refresh_pbip_model.invoke_desktop_action

    def invoke(action: str, **kwargs) -> ActionResult:
        if action == "Save":
            cache.write_bytes(b"overwritten")
        return wired_invoke(action, **kwargs)

    def changed_catalogue(*_args, **_kwargs):
        raise refresh_pbip_model.ObservationUnavailable("CATALOGUE_CHANGED")

    _wire_main(monkeypatch, context, instance, cache)
    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", invoke)
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", emit_verdict)
    if refusal == "binding":
        monkeypatch.setattr(refresh_pbip_model, "bound_call", changed_catalogue)

    result = refresh_pbip_model.main(["--pid", "123", "--save-only", "--canaries", "Orders"])

    output = capsys.readouterr().out
    assert calls == ["canaries"]
    assert cache.read_bytes() == b"old synthetic cache"
    assert result == 1, output
    if refusal == "no_data":
        assert "REFRESH: NO_DATA (empty: Orders" in output
    else:
        assert "NOT_PERSISTED (UI Save was not established: ObservationUnavailable: CATALOGUE_CHANGED)" in output
    assert "REFRESH_SUMMARY " in output
    assert "SAVE_OK" not in output


@pytest.mark.parametrize(
    "mode", [[], ["--no-save"], ["--save-only", "--canaries", "Orders"], ["--verify-only"]], ids=str
)
def test_adomd_load_failure_prints_one_line_before_any_model_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: list[str]
) -> None:
    context, _args, calls = _wire_ui_route(monkeypatch)
    _wire_main(monkeypatch, context, _ready_bridge()["instances"][0], Path("missing-cache.abf"))

    def unavailable(_port):
        raise refresh_pbip_model.AdomdUnavailable("pythonnet is not installed")

    monkeypatch.setattr(refresh_pbip_model, "_load_adomd", unavailable)
    for reader in ("_identity_gate", "row_counts", "bind_desktop"):
        monkeypatch.setattr(refresh_pbip_model, reader, lambda *_args, **_kwargs: pytest.fail("model read"))
    try:
        result = refresh_pbip_model.main(["--pid", "123", *mode])
    except refresh_pbip_model.AdomdUnavailable:
        pytest.fail("the ADOMD failure escaped as a traceback")

    output = capsys.readouterr().out
    assert result == 2
    assert output.splitlines()[-1] == "REFRESH: ERROR ADOMD_UNAVAILABLE pythonnet is not installed"
    assert "Traceback" not in output
    assert not calls


def _wire_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: Observation | None = None):
    """The programmatic API over `_wire_ui_route`'s controlled Desktop; returns (bound, cache, calls)."""
    context, _args, calls = _wire_ui_route(monkeypatch)
    bound = SimpleNamespace(identity=context.bound.identity, catalogue="catalogue-guid")
    cache = tmp_path / "cache.abf"
    cache.write_bytes(b"synthetic cache")
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    state = state or Observation(pid="123", process_started_at="456", target_window=root)
    monkeypatch.setattr(refresh_pbip_model, "_credential_state", lambda _pid, **_kwargs: state)
    monkeypatch.setattr(refresh_pbip_model, "_wait_ui_bridge", lambda *_args: _ready_bridge()["instances"][0])
    monkeypatch.setattr(refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: cache)
    monkeypatch.setattr(refresh_pbip_model, "same_model", lambda *_args: (True, "controlled"))
    return bound, cache, calls


def test_api_refresh_then_save_return_their_observations_without_a_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bound, cache, calls = _wire_api(monkeypatch, tmp_path)

    refreshed = refresh_pbip_model.ui_refresh_observed(bound, cache)
    saved = refresh_pbip_model.ui_save_observed(bound, cache)

    assert refreshed == refresh_pbip_model.RefreshObservation("catalogue-guid", "full", "database", (), bound.identity)
    digest = refresh_pbip_model.hashlib.sha256(b"synthetic cache").hexdigest()
    assert saved == refresh_pbip_model.SaveObservation(
        "catalogue-guid", refresh_pbip_model.SavedCache(digest, len(b"synthetic cache")), bound.identity
    )
    assert calls == ["Refresh", "Save"]
    assert "REFRESH:" not in capsys.readouterr().out


@pytest.mark.parametrize("api", ["refresh", "save"])
@pytest.mark.parametrize("stop", ["dialog", "timeout"])
def test_api_refusals_map_onto_the_observation_vocabulary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, api: str, stop: str
) -> None:
    root = DesktopWindow("", "", 100, 100, hwnd=789, pid="123", process_started_at="456")
    dialog = DialogFinding(DesktopWindow("", "", 100, 100, hwnd=888, owner_hwnd=789), "Sign in")
    state = Observation(pid="123", process_started_at="456", target_window=root, dialog=dialog)
    bound, cache, calls = _wire_api(monkeypatch, tmp_path, state if stop == "dialog" else None)
    # The deadline expires while Desktop works: the engine never completes, or Desktop never settles after Save.
    monkeypatch.setattr(refresh_pbip_model, "_wait_for_engine_completion", lambda *_args: (False, None))
    monkeypatch.setattr(refresh_pbip_model, "_ui_wait_ready", lambda *_args: None)
    observed = refresh_pbip_model.ui_refresh_observed if api == "refresh" else refresh_pbip_model.ui_save_observed

    with pytest.raises(refresh_pbip_model.ObservationUnavailable) as refused:
        observed(bound, cache)

    assert refused.value.args == ("DIALOG_NEEDS_HUMAN" if stop == "dialog" else "TIMEOUT",)
    assert calls == ([] if stop == "dialog" else ["Refresh" if api == "refresh" else "Save"])


@pytest.mark.parametrize("reason", ["named_control_missing", "ambiguous_named_control"])
def test_ui_refusal_prints_the_observed_frame_and_hints_only_a_missing_control(
    ui_refresh_route, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    """#805: a small frame collapses the ribbon; the CLI names the size and never resizes."""
    controls, _events, actions_seen, _bridge_operations = ui_refresh_route
    root = DesktopWindow("", "", 636, 400, hwnd=789, pid="123", process_started_at="456")
    controls["observer"] = Observation(pid="123", process_started_at="456", target_window=root)
    monkeypatch.setattr(
        refresh_pbip_model,
        "invoke_desktop_action",
        lambda action, **_kwargs: actions_seen.append(action) or ActionResult(action, False, reason, None),
    )

    assert refresh_pbip_model.main(["--pid", "123", "--ui-refresh", "--no-save"]) == 2

    out = capsys.readouterr().out
    hint = "  hint   : a small frame collapses the Home ribbon; maximize the Desktop window\n"
    refusal = f"REFRESH: UI_ACTION_REFUSED ({reason})\n"
    assert out.count("  frame  : observed 636x400\n") == 1
    assert out.index("  frame  : observed") < out.index(refusal)
    assert actions_seen == ["Refresh"]
    if reason == "named_control_missing":
        assert out.count(hint) == 1 and out.index(refusal) < out.index(hint)
        assert "resize" not in hint and "--" not in hint
    else:
        assert "hint" not in out


def _pbip(folder: Path, name: str = "model.pbip") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pbip = folder / name
    pbip.write_text("{}", encoding="utf-8")
    return pbip


def _taskkill_recorder(monkeypatch: pytest.MonkeyPatch, returncode: int = 0) -> list[list[str]]:
    """Record taskkill calls instead of running them; any other subprocess call fails the test."""
    killed: list[list[str]] = []

    def run(command, **_kwargs):
        if command[0] != "taskkill":
            pytest.fail(f"unexpected subprocess: {command}")
        killed.append(command)
        return SimpleNamespace(returncode=returncode)

    monkeypatch.setattr(open_desktop.subprocess, "run", run)
    monkeypatch.setattr(open_desktop, "_ui_desktop_alive", lambda _pid: True)
    monkeypatch.setattr(open_desktop, "process_start", lambda pid: "tok" if pid == 123 else None)
    return killed


KILL_123 = [["taskkill", "/PID", "123", "/T", "/F"]]
UNPROVEN = "PID 123 not closed: its identity is unproven; check it before stopping it"


@pytest.mark.parametrize("copied", [True, False], ids=["details-collected", "no-copy-link"])
@pytest.mark.parametrize("save_only", [False, True], ids=["refresh", "save-only"])
def test_failed_refresh_reports_details_without_changing_its_verdict(
    ui_refresh_route, monkeypatch, capsys, copied, save_only
) -> None:
    controls, _events, actions_seen, _bridge_operations = ui_refresh_route
    window = DesktopWindow("Model error", "#32770", 400, 300, hwnd=77, pid="123")
    modal = Observation(pid="123", process_started_at="456", dialog=DialogFinding(window, window.title))
    controls["observer"] = modal
    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda _pid: "456")
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    observed = []

    def observe(pid, *, expected_process_start):
        observed.append((pid, expected_process_start))
        return modal

    monkeypatch.setattr(details, "observe", observe)
    calls = []
    result = (
        {
            "text": "PowerBINonFatalError_ErrorCode:\nModelSchemaValidationFailed\n",
            "message": "Model error",
            "sequence_changed": True,
            "owner_pid": 123,
        }
        if copied
        else {"error": "no Copy details link"}
    )

    def child(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(stdout=json.dumps(result), returncode=0)

    monkeypatch.setattr(details.subprocess, "run", child)
    argv = ["--pid", "123", *(["--save-only", "--canaries", "Orders"] if save_only else [])]
    assert refresh_pbip_model.main(argv) == 3
    output = capsys.readouterr()
    assert output.out.count("REFRESH:") == 1
    assert "REFRESH: DIALOG_NEEDS_HUMAN" in output.out
    assert "ModelSchemaValidationFailed" in output.err if copied else "no Copy details link" in output.err
    assert observed == [("123", "456")]
    assert len(calls) == 1 and calls[0][-2:] == ["123", "77"]
    assert actions_seen == []


@pytest.mark.parametrize(
    ("args", "result"),
    [([], 0), ([], 1), (["--verify-only"], 2), (["--save-only", "--canaries", "Orders"], 3)],
    ids=["success", "refresh-failed", "verify-only-failed", "save-failed"],
)
def test_diagnostic_wrapper_preserves_result_and_read_only_mode(monkeypatch, args, result) -> None:
    calls = []
    starts = []
    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda pid: starts.append(pid) or "456")

    def operation(_args, pid, *, require_clean):
        assert pid == 123
        assert require_clean is (not _args.save_only)
        return result

    monkeypatch.setattr(refresh_pbip_model, "_run_operation", operation)
    monkeypatch.setattr(refresh_pbip_model, "collect_command", lambda pid, token: calls.append((pid, token)) or 0)
    assert refresh_pbip_model.main(["--pid", "123", *args]) == result
    assert calls == ([("123", "456")] if result and "--verify-only" not in args else [])
    assert starts == ([] if "--verify-only" in args else [123])


def test_failed_refresh_without_diagnostic_identity_keeps_its_verdict(monkeypatch, capsys) -> None:
    def unavailable(_pid):
        raise OSError("identity unavailable")

    monkeypatch.setattr(refresh_pbip_model, "process_start", unavailable)
    monkeypatch.setattr(refresh_pbip_model, "_run_operation", lambda *_a, **_k: 1)
    monkeypatch.setattr(details, "observe", lambda *_a, **_k: pytest.fail("observed without held identity"))
    assert refresh_pbip_model.main(["--pid", "123"]) == 1
    assert "process-start identity unavailable" in capsys.readouterr().err


def test_failed_refresh_escapes_unencodable_details_to_ascii_stderr(ui_refresh_route, monkeypatch, capsys) -> None:
    controls, _events, actions_seen, _bridge_operations = ui_refresh_route
    window = DesktopWindow("Model error", "#32770", 400, 300, hwnd=77, pid="123")
    modal = Observation(pid="123", process_started_at="456", dialog=DialogFinding(window, window.title))
    controls["observer"] = modal
    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda _pid: "456")
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    monkeypatch.setattr(details, "observe", lambda *_args, **_kwargs: modal)
    monkeypatch.setattr(
        details,
        "_read_details",
        lambda *_args, **_kwargs: {
            "text": "Copied details: 😀\n",
            "message": "Model error",
            "sequence_changed": True,
            "owner_pid": 123,
        },
    )
    stderr = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stderr", stderr)

    assert refresh_pbip_model.main(["--pid", "123"]) == 3

    stderr.flush()
    diagnostics = stderr.buffer.getvalue().decode("ascii")
    assert r"\U0001f600" in diagnostics
    assert "REFRESH: DIALOG_NEEDS_HUMAN" in capsys.readouterr().out
    assert actions_seen == []


@pytest.mark.parametrize(
    "args",
    [[], ["--save-only", "--canaries", "Orders"]],
    ids=["refresh", "save-only"],
)
def test_unexpected_collector_exception_is_reported_without_replacing_result(monkeypatch, capsys, args) -> None:
    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda _pid: "456")
    monkeypatch.setattr(refresh_pbip_model, "_run_operation", lambda *_args, **_kwargs: 3)

    def fail_collection(*_args, **_kwargs):
        raise RuntimeError("unexpected diagnostic failure")

    monkeypatch.setattr(refresh_pbip_model, "collect_command", fail_collection)
    assert refresh_pbip_model.main(["--pid", "123", *args]) == 3
    assert "DESKTOP_DETAILS: ERROR automatic collection failed (RuntimeError)" in capsys.readouterr().err


def test_manual_collect_message_uses_encoding_safe_line_emitter(monkeypatch) -> None:
    window = DesktopWindow("Model error", "#32770", 400, 300, hwnd=77, pid="123")
    modal = Observation(pid="123", process_started_at="456", dialog=DialogFinding(window, window.title))
    monkeypatch.setattr(details, "observe", lambda *_args, **_kwargs: modal)
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    monkeypatch.setattr(
        details,
        "_read_details",
        lambda *_args, **_kwargs: {
            "text": "Copied details: 😀\n",
            "message": "Model 😀",
            "sequence_changed": True,
            "owner_pid": 123,
        },
    )
    destination = Path.cwd() / f".pytest-collect-details-{os.getpid()}.txt"
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stdout", stdout)

    try:
        assert details.collect_command("123", "456", destination) == 0
        stdout.flush()
        output = stdout.buffer.getvalue().decode("ascii")
        assert "message: Model \\U0001f600" in output
        assert destination.read_text(encoding="utf-8") == "Copied details: 😀\n"
    finally:
        destination.unlink(missing_ok=True)


def test_failed_collection_report_does_not_replace_result_when_stderr_fails(monkeypatch) -> None:
    class BrokenStderr:
        encoding = "ascii"

        def write(self, _text: str) -> None:
            raise OSError("stderr unavailable")

        def flush(self) -> None:
            raise OSError("stderr unavailable")

    def fail_collection(*_args, **_kwargs):
        raise RuntimeError("unexpected diagnostic failure")

    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda _pid: "456")
    monkeypatch.setattr(refresh_pbip_model, "_run_operation", lambda *_args, **_kwargs: 3)
    monkeypatch.setattr(refresh_pbip_model, "collect_command", fail_collection)
    monkeypatch.setattr(sys, "stderr", BrokenStderr())
    assert refresh_pbip_model.main(["--pid", "123"]) == 3


@pytest.mark.parametrize("dirty", [True, None], ids=["unsaved", "unknown"])
def test_refresh_ignores_the_unsaved_flag_of_the_desktop_it_opened_then_closes_it(
    ui_refresh_route, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], dirty
) -> None:
    """#863: a Desktop this run just opened holds no human work, so its dirty flag never blocks Refresh.

    `--pid` on an already-open Desktop still refuses a dirty one
    (`test_ui_refresh_requires_strict_false_initially`).
    """
    controls, _events, actions_seen, _bridge_operations = ui_refresh_route
    controls["initial"]["hasUnsavedChanges"] = dirty
    pbip = _pbip(tmp_path / "package")
    opened = []
    monkeypatch.setattr(open_desktop, "open_pbip", lambda path: opened.append(path) or (123, {"pid": 123}, "tok"))
    invoke = refresh_pbip_model.invoke_desktop_action

    def save_clears_the_flag(action, **kwargs):
        if action == "Save":
            controls["initial"]["hasUnsavedChanges"] = False
        return invoke(action, **kwargs)

    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", save_clears_the_flag)
    monkeypatch.setattr(refresh_pbip_model, "bound_call", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        refresh_pbip_model, "_ui_observer_state", lambda *_args, **_kwargs: SimpleNamespace(state="READY")
    )
    killed = _taskkill_recorder(monkeypatch)

    assert open_desktop.main([str(pbip.parent), "--refresh"]) == 0
    out = capsys.readouterr().out
    assert opened == [pbip]
    assert actions_seen == ["Refresh", "canaries", "Save"]
    assert killed == KILL_123
    assert out.rstrip().endswith("OPEN_DESKTOP: closed PID 123")


@pytest.fixture(name="operator_model")
def _operator_model(ui_refresh_route, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    """Keep the real one-step, snapshot, verification and Save decisions, without a Desktop."""
    controls, _, calls, _ = ui_refresh_route
    connection = _Connection(
        [
            (1, "Parameters"),
            (2, "LocalDateTable_12345678-1234-1234-1234-123456789abc"),
            (10, "Orders"),
            (11, "Returns"),
        ],
        [
            _partition(1, table_id=1, kind=2),
            _partition(2, table_id=2),
            _partition(3, table_id=11),
            _partition(4),
            _partition(5),
        ],
    )
    cache = tmp_path / "cache.abf"
    model = SimpleNamespace(pbip=_pbip(tmp_path), calls=calls, targets=[], rows=[1, 1], persist=True, controls=controls)
    invoke = refresh_pbip_model.invoke_desktop_action

    def action(name: str, **kwargs) -> ActionResult:
        if name == "Save" and model.persist:
            cache.write_bytes(b"synthetic cache")
        return invoke(name, **kwargs)

    def probe(_bound, targets: list[str], **_kwargs) -> list[SimpleNamespace]:
        model.targets.extend(targets)
        if isinstance(model.rows, Exception):
            raise model.rows
        return [SimpleNamespace(table=name, returned_rows=rows) for name, rows in zip(targets, model.rows)]

    monkeypatch.setattr(open_desktop, "open_pbip", lambda _path: (123, {"pid": 123}, "tok"))
    monkeypatch.setattr(open_desktop, "_release", lambda *_args: False)
    monkeypatch.setattr(refresh_pbip_model, "process_start", lambda _pid: "456")
    monkeypatch.setattr(refresh_pbip_model, "collect_command", lambda *_args: None)
    monkeypatch.setattr(refresh_pbip_model, "cache_file", lambda *_args, **_kwargs: cache)
    monkeypatch.setattr(
        refresh_pbip_model,
        "read_partition_snapshot",
        lambda *_a, **_kw: _snapshot_from_connection(connection, "catalog-1"),
    )
    monkeypatch.setattr(refresh_pbip_model, "invoke_desktop_action", action)
    monkeypatch.setattr(refresh_pbip_model, "probe_observations", probe)
    monkeypatch.setattr(refresh_pbip_model, "_emit_data_verdict", _verdict._emit_data_verdict)
    return model


@pytest.mark.parametrize(
    "options,rows,expected",
    [
        ([], [1, 1], "DATA_OK + PERSISTED"),
        (["--canaries"], [1, 1], "DATA_OK + PERSISTED"),
        (["--no-save"], [1, 1], "DATA_OK"),
        ([], [1, 0], "DATA_WARNING (empty: Returns) + PERSISTED"),
        (["--no-save"], [0, 1], "DATA_WARNING (empty: Orders)"),
    ],
)
def test_one_step_checks_each_import_table_once(operator_model, capsys, options, rows, expected) -> None:
    operator_model.rows = rows
    assert open_desktop.main([str(operator_model.pbip), "--refresh", *options]) == 0
    assert operator_model.targets == ["Orders", "Returns"]
    assert operator_model.calls == (["Refresh"] if "--no-save" in options else ["Refresh", "Save"])
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("REFRESH:")] == [f"REFRESH: {expected}"]


@pytest.mark.parametrize(
    "rows,code,expected",
    [
        ([0, 0], 1, "NO_DATA (empty: Orders, Returns"),
        ([1], 2, "DATA_CHECK_FAILED"),
        ([1, -1], 2, "DATA_CHECK_FAILED"),
        (RuntimeError("probe failed"), 2, "DATA_CHECK_FAILED"),
    ],
)
def test_one_step_empty_or_unverified_sources_block_save(operator_model, capsys, rows, code, expected) -> None:
    operator_model.rows = rows
    assert open_desktop.main([str(operator_model.pbip), "--refresh"]) == code
    assert operator_model.targets == ["Orders", "Returns"]
    assert operator_model.calls == ["Refresh"]
    output = capsys.readouterr().out
    assert f"REFRESH: {expected}" in output
    assert "DATA_WARNING" not in output and "DATA_OK" not in output


@pytest.mark.parametrize("dirty", [True, False])
def test_one_step_warning_never_masks_unconfirmed_save(operator_model, capsys, dirty: bool) -> None:
    operator_model.rows = [1, 0]
    operator_model.controls["initial"]["hasUnsavedChanges"] = dirty
    operator_model.persist = dirty  # Either a dirty post-Save bridge or no new cache.
    assert open_desktop.main([str(operator_model.pbip), "--refresh"]) == 1
    assert operator_model.calls == ["Refresh", "Save"]
    output = capsys.readouterr().out
    assert "REFRESH: NOT_PERSISTED" in output
    assert "DATA_WARNING" not in output and "DATA_OK" not in output


def test_one_step_named_subset_replaces_only_verification(operator_model, capsys) -> None:
    assert open_desktop.main([str(operator_model.pbip), "--refresh", "--canaries", "Returns"]) == 0
    assert operator_model.targets == ["Returns"]
    assert operator_model.calls == ["Refresh", "Save"]
    assert "REFRESH: DATA_OK + PERSISTED" in capsys.readouterr().out


@pytest.mark.parametrize("during_wait", [True, False], ids=["refreshing", "settling"])
def test_observed_load_errors_stop_before_canaries_save_and_close(
    operator_model, monkeypatch, capsys, during_wait
) -> None:
    ready = operator_model.controls["observer"]
    popup = DialogFinding(DesktopWindow("", "", 400, 300, hwnd=888, owner_hwnd=789))
    states = iter([ready, replace(ready, dialog=popup)])  # The human closes it after this observation.
    lines = ["Orders", "1.234 rows loaded.", "Other", "41 rows loaded. 2 errors."]
    if during_wait:
        lines = ["1 of the loaded queries contained errors."]
        monkeypatch.setattr(refresh_pbip_model, "_wait_for_engine_completion", _wait_for_engine_completion)
        monkeypatch.setattr(refresh_pbip_model, "check_completion", lambda *_a: CompletionResult(True, "advanced"))
    monkeypatch.setattr(refresh_pbip_model, "_ui_observer_state", _ui_observer_state)
    monkeypatch.setattr(refresh_pbip_model, "_in_flight_credential_state", lambda *_a, **_k: next(states, ready))
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    monkeypatch.setattr(details.subprocess, "check_output", lambda *_a, **_k: json.dumps(lines))
    monkeypatch.setattr(refresh_pbip_model, "collect_command", lambda *_a: pytest.fail("Copy details"))
    monkeypatch.setattr(open_desktop, "_release", lambda *_a: pytest.fail("Desktop close"))

    assert open_desktop.main([str(operator_model.pbip), "--refresh", "--canaries", "Orders"]) == 1
    assert operator_model.calls == ["Refresh"] and not operator_model.targets
    output = capsys.readouterr()
    assert "REFRESH: DATA_ERRORS" in output.out and "PID 123 left open" in output.out
    assert output.err.splitlines() == [f"DESKTOP_DETAILS: {line}" for line in lines]


@pytest.mark.parametrize(
    "header",
    [
        "3 queries are blocked by the following error:",
        "12 queries are blocked by the following errors:",
        "1 query is blocked by the following error:",
        "1 query is blocked by the following errors:",
    ],
)
def test_a_blocked_refresh_is_a_load_error(monkeypatch, header: str) -> None:
    """Desktop's Refresh window after a cancelled native-query approval (Store Desktop, en-US)."""
    reason = "EvaluateNativeQueryUnpermitted failure: the query 'SELECT 1 AS x' isn't approved for execution."
    lines = [
        "NQ",
        header,
        reason,
        "Orders",
        "Waiting for other queries...",
        "Loading blocked by failures with other queries.",
    ]
    monkeypatch.setattr(details, "process_start", lambda _pid: "456")
    monkeypatch.setattr(details.subprocess, "check_output", lambda *_a, **_k: json.dumps(lines))
    assert details.refresh_errors(123, "456", 789, 1.0) == lines
    lines.remove(header)
    assert not details.refresh_errors(123, "456", 789, 1.0)


@pytest.mark.parametrize("mode", ["one-step", "direct", "save-only", "verify-only"])
def test_named_checks_stay_strict_on_mixed_rows(operator_model, monkeypatch, capsys, mode: str) -> None:
    operator_model.rows = [1, 0]
    names = ["Returns", "Orders"]
    options = ["--canaries", *names]
    if mode == "one-step":
        code = open_desktop.main([str(operator_model.pbip), "--refresh", *options])
    else:
        if mode == "verify-only":
            monkeypatch.setattr(
                refresh_pbip_model, "_credential_state", lambda _pid: operator_model.controls["observer"]
            )
            monkeypatch.setattr(
                refresh_pbip_model, "row_counts", lambda _port, tables: (list(zip(tables, [1, 0])), False)
            )
        flags = [] if mode == "direct" else [f"--{mode}"]
        code = refresh_pbip_model.main(["--pid", "123", *flags, *options])
    assert code == 1
    assert operator_model.calls == (["Refresh"] if mode in {"direct", "one-step"} else [])
    if mode != "verify-only":
        assert operator_model.targets == names
    assert "REFRESH: NO_DATA (empty: Orders" in capsys.readouterr().out


def test_direct_pid_without_names_keeps_single_table_probe(operator_model, monkeypatch, capsys) -> None:
    monkeypatch.setattr(refresh_pbip_model, "bound_call", lambda *_a, **_kw: "Parameters")
    assert refresh_pbip_model.main(["--pid", "123", "--no-save"]) == 0
    assert operator_model.targets == ["Parameters"]
    assert "REFRESH: TABLE_OK 'Parameters'" in capsys.readouterr().out


@pytest.fixture(name="self_open")
def _self_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Keep the real launch checks; fake Desktop, refresh and termination."""
    log: dict = {"opened": [], "run": [], "ready": True, "result": 0}

    def wait_ready(*_args):
        if not log["ready"]:
            raise TimeoutError

    def run(args, pid, *, require_clean):
        log["run"].append((pid, require_clean, args.pid, args.canaries, args.no_save))
        if isinstance(log["result"], Exception):
            raise log["result"]
        return log["result"]

    monkeypatch.setattr(open_desktop, "find_desktop", lambda: (tmp_path / "PBIDesktop.exe", "appx"))
    monkeypatch.setattr(open_desktop, "_open_elsewhere", lambda _model: None)
    monkeypatch.setattr(open_desktop, "_start", lambda _exe, path: log["opened"].append(path) or 123)
    monkeypatch.setattr(open_desktop, "_launch_record", lambda _pid: "")
    monkeypatch.setattr(open_desktop, "_wait_ready", wait_ready)
    monkeypatch.setattr(open_desktop, "fit_launched_frame", lambda *_a: SimpleNamespace(describe=lambda: "fitted"))
    monkeypatch.setattr(open_desktop, "_run", run)
    monkeypatch.setattr(open_desktop, "_credential_state", lambda _pid, **_kw: Observation())
    monkeypatch.setattr(open_desktop, "observe", lambda *_a, **_k: pytest.fail("refresh looked for a held modal"))
    log["killed"] = _taskkill_recorder(monkeypatch)
    return SimpleNamespace(pbip=_pbip(tmp_path / "package"), log=log)


@pytest.mark.parametrize("result", [0, 1, 2, 3])
def test_the_desktop_refresh_opened_is_closed_whatever_the_verdict_without_a_dialog(
    capsys: pytest.CaptureFixture[str], self_open, result: int
) -> None:
    self_open.log["result"] = result

    argv = [str(self_open.pbip), "--refresh", "--canaries", "Orders", "Sales", "--no-save"]
    assert open_desktop.main(argv) == result
    assert self_open.log["run"] == [(123, False, 123, ["Orders", "Sales"], True)]
    assert self_open.log["killed"] == KILL_123
    assert capsys.readouterr().out.rstrip().endswith("OPEN_DESKTOP: closed PID 123")


def test_refresh_without_options_runs_the_skill_defaults(self_open) -> None:
    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 0
    assert self_open.log["run"] == [(123, False, 123, None, False)]


@pytest.mark.parametrize("flags", [[], ["--verbose"]])
def test_refresh_raw_observations_are_opt_in_but_failure_details_always_print(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], self_open, flags: list[str]
) -> None:
    ready = _settle_observation("ready")

    def fail(*_args, **_kwargs) -> int:
        refresh_pbip_model.emit_observation(ready)
        with pytest.raises(ValueError):
            refresh_pbip_model.emit_observation(replace(ready, pid="invalid"))
        worker = threading.Thread(target=query_probe.emit_observation, args=(ready,))
        worker.start()
        worker.join()
        print("REFRESH: DATA_CHECK_FAILED")
        print("DESKTOP_DETAILS: failed read", file=sys.stderr)
        return 2

    monkeypatch.setattr(open_desktop, "_run", fail)
    assert open_desktop.main([str(self_open.pbip), "--refresh", *flags]) == 2
    captured = capsys.readouterr()
    assert captured.err.count("DESKTOP_OBSERVATION ") == (2 if flags else 0)
    assert "DESKTOP_DETAILS: failed read" in captured.err
    assert "REFRESH: DATA_CHECK_FAILED" in captured.out and "closed PID 123" in captured.out
    refresh_pbip_model.emit_observation(ready)
    assert capsys.readouterr().err.startswith("DESKTOP_OBSERVATION ")


def test_a_dialog_after_a_failed_refresh_leaves_the_desktop_open_for_a_human(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], self_open
) -> None:
    self_open.log["result"] = 1
    monkeypatch.setattr(open_desktop, "_credential_state", lambda _pid, **_kw: _modal_look(owner_hwnd=0))
    monkeypatch.setattr(open_desktop, "dialog_stop_detail", lambda _dialog: "Sign in. A human must act.")

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 3
    out = capsys.readouterr().out
    assert self_open.log["killed"] == []
    assert "OPEN_DESKTOP: PID 123 left open for a human: Sign in. A human must act." in out
    assert "OPEN_DESKTOP: close it afterwards with Stop-Process -Id 123 -Force" in out


def test_a_desktop_that_never_got_ready_is_closed_without_a_refresh(
    capsys: pytest.CaptureFixture[str], self_open
) -> None:
    self_open.log["ready"] = None

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 2
    assert self_open.log["run"] == []
    assert self_open.log["killed"] == KILL_123
    assert "OPEN_DESKTOP: closed PID 123" in capsys.readouterr().out


def test_the_desktop_is_closed_even_when_the_refresh_raises(self_open) -> None:
    self_open.log["result"] = RuntimeError("controlled")

    with pytest.raises(RuntimeError, match="controlled"):
        open_desktop.main([str(self_open.pbip), "--refresh"])
    assert self_open.log["killed"] == KILL_123


def test_a_desktop_that_already_exited_is_not_killed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], self_open
) -> None:
    monkeypatch.setattr(open_desktop, "_ui_desktop_alive", lambda _pid: False)

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 0
    assert self_open.log["killed"] == []
    assert "OPEN_DESKTOP: PID 123 already exited" in capsys.readouterr().out


def test_a_failed_close_names_the_pid_to_stop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], self_open
) -> None:
    _taskkill_recorder(monkeypatch, returncode=128)

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 0
    expected = "OPEN_DESKTOP: could not close PID 123; close it with Stop-Process -Id 123 -Force"
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize(
    ("live", "launched", "said"),
    [
        ("other", "tok", "PID 123 is now a different process; nothing closed"),
        ("tok", None, UNPROVEN),
        (OSError("unreadable"), "tok", UNPROVEN),
    ],
    ids=["reused", "launch-unread", "live-unreadable"],
)
def test_a_pid_that_is_not_proven_to_be_our_desktop_is_never_killed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], self_open, live, launched, said
) -> None:
    def process_start(_pid):
        if isinstance(live, OSError):
            raise live
        return live

    monkeypatch.setattr(open_desktop, "process_start", process_start)
    monkeypatch.setattr(open_desktop, "open_pbip", lambda _path: (123, {"pid": 123}, launched))

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 0
    out = capsys.readouterr().out
    assert self_open.log["killed"] == []
    assert f"OPEN_DESKTOP: {said}" in out
    assert "Stop-Process" not in out


@pytest.mark.parametrize("pbips", [[], ["a.pbip", "b.pbip"]], ids=["none", "two"])
def test_a_folder_without_exactly_one_pbip_starts_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, self_open, pbips: list[str]
) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    for name in pbips:
        _pbip(folder, name)

    assert open_desktop.main([str(folder), "--refresh"]) == 2
    assert self_open.log["opened"] == []
    assert "nothing started" in capsys.readouterr().out


def test_a_launch_that_started_nothing_is_not_released(monkeypatch: pytest.MonkeyPatch, self_open) -> None:
    monkeypatch.setattr(open_desktop, "open_pbip", lambda _path: (None, None, None))
    monkeypatch.setattr(open_desktop, "_release", lambda *_args: pytest.fail("_release called without a PID"))

    assert open_desktop.main([str(self_open.pbip), "--refresh"]) == 2
    assert self_open.log["run"] == [] and self_open.log["killed"] == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["{pbip}", "--canaries", "Orders"], "need --refresh"),
        (["{pbip}", "--no-save"], "need --refresh"),
        (["{pbip}", "--verbose"], "--verbose need --refresh"),
        (["--check", "--refresh"], "need --refresh"),
        (["--refresh"], "give either a .pbip path or --check"),
    ],
    ids=["canaries", "no-save", "verbose", "check", "no-path"],
)
def test_refresh_options_without_a_refresh_or_a_path_start_nothing(
    capsys: pytest.CaptureFixture[str], self_open, argv: list[str], message: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        open_desktop.main([arg.format(pbip=self_open.pbip) for arg in argv])
    assert stopped.value.code == 2
    assert self_open.log["opened"] == []
    assert message in capsys.readouterr().err


@pytest.fixture(name="shoot")
def _shoot(monkeypatch: pytest.MonkeyPatch, self_open) -> SimpleNamespace:
    """The launched Desktop becomes the sole holder during settle unless the test changes that listing."""
    state = SimpleNamespace(pbip=self_open.pbip, log=self_open.log, preview=[], preview_code=0, kill_code=0)
    state.waited, state.job, state.bridge, state.processes, state.close_error = [], [], [], [], None
    state.out = self_open.pbip.parent / "renders"
    state.after = ([{"pid": 123, "currentFilePath": str(state.pbip)}], [])

    def settle(seconds):
        state.slept.append(seconds)
        state.bridge, state.processes = state.after

    def run(command, **_kwargs):
        if command[0] != "taskkill":
            pytest.fail(f"unexpected subprocess: {command}")
        self_open.log["killed"].append(command)
        return SimpleNamespace(returncode=state.kill_code)

    class Preview:  # pylint: disable=too-few-public-methods
        def __init__(self, command, *, stdout, creationflags, env=None):
            state.preview.append(command)
            state.env = env
            state.creationflags = creationflags
            stdout.write(b'{"ok": true}')

        def wait(self, timeout):
            state.waited.append(timeout)
            if isinstance(state.preview_code, BaseException):
                raise state.preview_code
            return state.preview_code

    class Job:
        def start(self, child):
            state.job.append(("start", type(child).__name__))

        def close(self):
            state.job.append("close")
            if state.close_error is not None:
                raise state.close_error

    state.slept = []
    monkeypatch.setattr(open_desktop.time, "sleep", settle)
    monkeypatch.setattr(open_desktop.subprocess, "run", run)
    monkeypatch.setattr(open_desktop.subprocess, "Popen", Preview)
    monkeypatch.setattr(open_desktop, "_BridgeStatusJob", Job)
    monkeypatch.setattr(open_desktop.shutil, "which", lambda name: f"C:\\npm\\{name}.exe")
    monkeypatch.setattr(open_desktop, "_ui_bridge_command", lambda: ["powerbi-desktop"])
    monkeypatch.setattr(open_desktop, "_ui_bridge_status", lambda *_a: {"instances": state.bridge})
    monkeypatch.setattr(open_desktop, "_processes", lambda: state.processes)
    monkeypatch.setattr(open_desktop, "observe", lambda *_a, **_k: Observation())
    return state


@pytest.mark.parametrize(("preview_code", "existing"), [(0, False), (0, True), (1, False)])
def test_screenshot_captures_every_page_of_the_desktop_it_opened_then_closes_it(
    capsys: pytest.CaptureFixture[str], shoot, preview_code: int, existing: bool
) -> None:
    shoot.preview_code = preview_code
    if existing:
        shoot.out.mkdir()

    assert open_desktop.main([str(shoot.pbip.parent), "--screenshot", str(shoot.out)]) == preview_code
    assert shoot.log["opened"] == [shoot.pbip]
    assert shoot.slept == [20]
    (command,) = shoot.preview
    assert command[1:] == [
        "preview",
        str(shoot.pbip),
        "--host",
        "desktop",
        "--screenshot",
        str(shoot.out),
        "--all-pages",
    ]
    assert (shoot.out / "preview.json").read_text(encoding="utf-8") == '{"ok": true}'
    assert (shoot.creationflags, shoot.waited) == (0x4, [open_desktop.PREVIEW_TIMEOUT_SECONDS])
    assert shoot.job == [("start", "Preview"), "close"]
    assert shoot.log["killed"] == KILL_123
    assert capsys.readouterr().out.rstrip().endswith("OPEN_DESKTOP: closed PID 123")


@pytest.mark.parametrize(
    "retained", [{"preview.json": b"prior manifest", "prior.png": b"prior page"}, {"notes": b"keep"}]
)
def test_screenshot_refuses_a_nonempty_folder_before_launch(capsys, shoot, retained: dict[str, bytes]) -> None:
    shoot.out.mkdir()
    for name, data in retained.items():
        (shoot.out / name).write_bytes(data)

    code = open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)])
    assert {path.name: path.read_bytes() for path in shoot.out.iterdir()} == retained
    assert code == 2 and not shoot.log["opened"] and not shoot.preview and not shoot.log["killed"]
    message = capsys.readouterr().out
    assert "not empty" in message and "nothing started" in message


def test_screenshot_refuses_a_file_as_the_output_folder_before_launch(capsys, shoot) -> None:
    shoot.out.write_bytes(b"keep")

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert shoot.out.read_bytes() == b"keep" and not shoot.log["opened"] and not shoot.preview
    assert "nothing started" in capsys.readouterr().out


def test_screenshot_refuses_a_page_that_arrived_during_startup(monkeypatch, shoot) -> None:
    page = shoot.out / "page.png"
    settle = open_desktop.time.sleep

    def during_settle(seconds: float) -> None:
        settle(seconds)
        page.write_bytes(b"prior page")

    monkeypatch.setattr(open_desktop.time, "sleep", during_settle)
    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert page.read_bytes() == b"prior page" and not (shoot.out / "preview.json").exists()
    assert not shoot.preview and shoot.log["killed"] == KILL_123


def test_screenshot_never_truncates_a_manifest_created_as_the_preview_job_starts(monkeypatch, shoot) -> None:
    manifest = shoot.out / "preview.json"
    job = open_desktop._BridgeStatusJob

    def start_job():
        manifest.write_bytes(b"prior manifest")
        return job()

    monkeypatch.setattr(open_desktop, "_BridgeStatusJob", start_job)
    code = open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)])
    assert manifest.read_bytes() == b"prior manifest"
    assert code == 2 and not shoot.preview and shoot.job == ["close"] and shoot.log["killed"] == KILL_123


def test_screenshot_of_a_desktop_that_never_got_ready_captures_nothing_and_still_closes_it(shoot) -> None:
    shoot.log["ready"] = None

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert shoot.preview == [] and shoot.log["killed"] == KILL_123
    assert not (shoot.out / "preview.json").exists()


@pytest.mark.parametrize(
    ("stop", "close_error"),
    [(subprocess.TimeoutExpired("preview", 1), None), (None, TimeoutError("owned status job did not empty"))],
    ids=["timeout", "job-not-emptied"],
)
def test_screenshot_that_times_out_or_cannot_end_its_worker_still_closes_the_desktop(shoot, stop, close_error) -> None:
    shoot.preview_code = stop if stop is not None else 0
    shoot.close_error = close_error

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert shoot.waited == [open_desktop.PREVIEW_TIMEOUT_SECONDS]
    assert shoot.job == [("start", "Preview"), "close"]
    assert shoot.log["killed"] == KILL_123


def test_ctrl_c_during_the_capture_ends_the_preview_job_and_closes_the_desktop(shoot) -> None:
    shoot.preview_code = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)])
    assert shoot.job == [("start", "Preview"), "close"]
    assert shoot.log["killed"] == KILL_123


def test_failed_close_does_not_suggest_stopping_a_replacement_pid(monkeypatch, capsys, shoot) -> None:
    shoot.kill_code = 1
    monkeypatch.setattr(open_desktop, "process_start", lambda _pid: "replacement" if shoot.log["killed"] else "tok")

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert shoot.log["killed"] == KILL_123
    assert "Stop-Process" not in capsys.readouterr().out


def test_screenshot_is_not_ok_when_its_desktop_identity_is_unproven(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], shoot
) -> None:
    monkeypatch.setattr(open_desktop, "process_start", lambda _pid: None)

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert not shoot.preview and not shoot.log["killed"]
    assert UNPROVEN in capsys.readouterr().out


@WINDOWS_ONLY
def test_screenshot_passes_literal_paths_to_the_batch_launcher(monkeypatch, shoot) -> None:
    launcher = r"C:\R&D\powerbi-report-author.CMD"
    monkeypatch.setattr(open_desktop.shutil, "which", lambda _name: launcher)
    out = shoot.out / "R&D" / "%PATH%!^"

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(out)]) == 0
    (command,) = shoot.preview
    assert isinstance(command, str)
    for path in (launcher, str(shoot.pbip), str(out)):
        assert path not in command and path in shoot.env.values()


def _modal_look(owner_hwnd: int = 9, owner_enabled: bool | None = False) -> Observation:
    window = DesktopWindow(
        "Unable to open document", "#32770", 400, 300, hwnd=77, owner_hwnd=owner_hwnd, owner_enabled=owner_enabled
    )
    return Observation(dialog=DialogFinding(window, window.title))


@pytest.mark.parametrize("result", [0, 1, 2], ids=["success", "partial", "not-ready"])
@pytest.mark.parametrize(
    ("look", "modal"),
    [(_modal_look(), True), (_modal_look(owner_hwnd=0), False), (_modal_look(owner_enabled=True), False)],
    ids=["held-modal", "unowned-banner", "owner-enabled"],
)
def test_screenshot_leaves_only_a_held_modal_open(monkeypatch, capsys, shoot, look, modal, result) -> None:
    shoot.log["ready"] = result != 2
    shoot.preview_code = result
    looks, collected = [], []
    monkeypatch.setattr(open_desktop, "_credential_state", lambda *_a, **_k: look)
    monkeypatch.setattr(open_desktop, "collect_command", lambda *args: collected.append(args))
    monkeypatch.setattr(open_desktop, "observe", lambda pid, **kw: looks.append((pid, kw)) or look)

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == (3 if modal else result)
    assert looks == [(123, {"expected_process_start": "tok"})]
    assert collected == ([("123", "tok")] if modal and result == 2 else [])
    assert shoot.log["killed"] == ([] if modal else KILL_123)
    assert ("PID 123 left open for a human" in capsys.readouterr().out) == modal


@pytest.mark.parametrize(("screenshot", "result"), [(True, 0), (True, 1), (False, 1)])
@pytest.mark.parametrize(
    ("look", "live"),
    [
        (None, "replacement"),
        (None, None),
        (Observation(process_gone="identity_changed"), "tok"),
        (Observation(), "replacement"),
        (_modal_look(), "replacement"),
        (_modal_look(), None),
    ],
    ids=[
        "reused-before",
        "unknown-before",
        "observer-lost-process",
        "reused",
        "reused-with-dialog",
        "unknown-with-dialog",
    ],
)
def test_release_loses_identity_before_or_during_the_dialog_check(
    monkeypatch, capsys, shoot, screenshot: bool, result: int, look: Observation | None, live: str | None
) -> None:
    shoot.preview_code = shoot.log["result"] = result
    looks = []

    def start(_pid):
        if not (shoot.preview or shoot.log["run"]):
            return "tok"
        return live if look is None or looks else "tok"

    def observe(pid, *, expected_process_start=None):
        looks.append((pid, expected_process_start))
        return look or _modal_look()

    monkeypatch.setattr(open_desktop, "process_start", start)
    monkeypatch.setattr(open_desktop, "observe", observe)
    monkeypatch.setattr(open_desktop, "_credential_state", observe)

    options = ["--screenshot", str(shoot.out)] if screenshot else ["--refresh"]
    code = open_desktop.main([str(shoot.pbip), *options])
    out = capsys.readouterr().out
    assert shoot.log["killed"] == []
    assert "left open" not in out and "Stop-Process" not in out
    assert looks == ([] if look is None else [(123, "tok")])
    assert code == (2 if screenshot and live is None else result)
    if live is None:
        assert UNPROVEN in out


@pytest.mark.parametrize("change", ["replacement", "reused", "unknown", "second-holder"])
def test_screenshot_rechecks_the_sole_holder_and_launch_token_after_settle(monkeypatch, shoot, change: str) -> None:
    holders, processes = shoot.after
    if change == "replacement":
        holders[0]["pid"] = 88
    elif change == "reused":
        monkeypatch.setattr(open_desktop, "process_start", lambda _pid: "replacement" if shoot.slept else "tok")
    elif change == "unknown":
        processes.append((88, None))
    else:
        holders.append({"pid": 88, "currentFilePath": str(shoot.pbip)})

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    assert shoot.slept == [20] and not shoot.preview and not (shoot.out / "preview.json").exists()
    assert shoot.log["killed"] == ([] if change == "reused" else KILL_123)


@pytest.mark.parametrize(
    ("listing", "said"),
    [
        (lambda pbip: ([{"pid": 88}], [(88, ["PBIDesktop.exe", str(pbip.resolve())])]), "Desktop PID 88 has or may"),
        (lambda pbip: ([{"pid": 88, "currentFilePath": str(pbip)}], []), "Desktop PID 88 has or may"),
        (lambda pbip: ([], [(88, None)]), "Desktop PID 88 has or may"),
        (lambda pbip: ([], [(88, ["PBIDesktop.exe", "model.pbip"])]), "Desktop PID 88 has or may"),
        (lambda pbip: ("malformed", []), "cannot list the open Desktops"),
    ],
    ids=["command-line", "current-file", "unreadable-command-line", "relative-argument", "listing-fails"],
)
def test_screenshot_refuses_a_pbip_another_desktop_has_or_may_have_open(
    capsys: pytest.CaptureFixture[str], shoot, listing, said: str
) -> None:
    shoot.bridge, shoot.processes = listing(shoot.pbip)

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 2
    out = capsys.readouterr().out
    assert said in out and out.rstrip().endswith("nothing started")
    assert shoot.log["opened"] == [] and shoot.preview == [] and shoot.log["killed"] == []


def test_screenshot_lets_a_current_file_elsewhere_outrank_a_stale_command_line(shoot) -> None:
    other = _pbip(shoot.pbip.parent / "other")
    shoot.bridge = [{"pid": 88, "currentFilePath": str(other)}]
    shoot.processes = [(88, ["PBIDesktop.exe", str(shoot.pbip.resolve())])]

    assert open_desktop.main([str(shoot.pbip), "--screenshot", str(shoot.out)]) == 0
    assert shoot.log["opened"] == [shoot.pbip]


@pytest.mark.parametrize("argv", [["{pbip}", "--refresh", "--screenshot", "x"], ["--screenshot", "x"]])
def test_screenshot_without_a_path_or_with_refresh_starts_nothing(self_open, argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        open_desktop.main([arg.format(pbip=self_open.pbip) for arg in argv])
    assert self_open.log["opened"] == []
