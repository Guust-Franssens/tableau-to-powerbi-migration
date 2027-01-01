"""
purpose: open a .pbip in the installed Power BI Desktop, print its PID, and wait until the Desktop
         bridge reports exactly that PID ready on that .pbip. --refresh then refreshes it, Saves and
         closes it in one step. --check starts nothing: it finds Desktop and loads the ADOMD client
         that ships beside it.
usage:   python .github/skills/pbip-model-refresh/scripts/open_desktop.py <path-to.pbip>
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py <path-to.pbip-or-its-folder>
             --refresh [--canaries "A" "B"] [--no-save] [--verbose]
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py <path-to.pbip-or-its-folder>
             --screenshot DIR
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py --check
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py --observe PID
             [--process-start TOKEN] [--json]
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py --observe <path-to.pbip-or-its-folder>
             [--json]
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py --collect PID
             --process-start TOKEN --out FILE
         python .github/skills/pbip-model-refresh/scripts/open_desktop.py --collect <path-to.pbip-or-its-folder>
             --out FILE
         (ships inside the `pbip-model-refresh` skill; `scripts/open_desktop.py` in this repo is a
          forwarding shim. `t2p refresh` runs the --refresh form, `t2p screenshot` the --screenshot one,
          `t2p desktop observe` the --observe one and `t2p desktop collect` the --collect one.)

Desktop is looked up at every run, so an update needs no re-pin and no config change:
PBI_DESKTOP_PATH when that file exists (set but missing: ignored with a notice), else the Store
install (Get-AppxPackage), else the classic install under %ProgramFiles%.

The PID is printed on its own line as soon as Desktop starts, so a caller can always close exactly
that process, even when a later step fails; the next line is `OPEN_DESKTOP: process_start=<token>`
(or `unknown`). Readiness is bounded at 180 seconds; until then any bridge reply other than "ready on
this .pbip" means Desktop is still starting. Meanwhile the observer looks about every 2 seconds, and an
owned window whose owner is disabled (a real modal) held for 10 seconds ends the wait early with exit 2,
Desktop left open. Ready on a different file is
refused. A .pbip that another Desktop lists as open by the same resolved absolute path is refused too
(best effort, one listing; nothing is started). A dialog is a human stop: only Copy details is clicked,
automatically on a failed launch/refresh or explicitly with --collect. Automatic diagnostics print the
copied details to stderr without changing the operation's exit code or requiring an output file.

--refresh runs `refresh_pbip_model.py`'s refresh on the PID it just opened. That Desktop holds no
human work, so its unsaved-changes flag is ignored. Afterwards it closes that PID with its engine
child, so an idle Desktop does not stay in RAM, but only while the process holding the PID still has
the start time read at launch (compared just before the kill). A failed run that ends on a dialog
of that same process leaves it open for a human instead. An unreadable start time, a failed close
or Ctrl+C during the launch wait also leaves that Desktop running; its PID was already printed.
With --no-save the refreshed data is discarded on close.
--screenshot DIR requires a new or empty private folder for each capture. Use a fresh subfolder on
retry; a nonempty folder is refused before launch. A .pbip that any running Desktop has or may have
open (found as --observe finds one) or an unreadable listing is also refused. Otherwise it opens the
.pbip the same way, waits 20 seconds for the first page to draw, rechecks that the launched process
is the only holder and DIR is still empty, then runs
`powerbi-report-author preview <pbip> --host desktop --screenshot DIR --all-pages` (which attaches to
that one Desktop) in a kill-on-close job ended at 15 minutes, writes the preview's JSON to
DIR/preview.json and closes that PID as --refresh does, also on Ctrl+C during the launch wait. A held
modal or an unreadable final window check leaves it open even after a successful preview. Nothing is saved.
--observe PID takes one read-only look at a running Desktop through the existing observer and starts,
clicks and closes nothing. With --process-start the observation is bound to that exact process.
--json prints the observation (`desktop.observation.v2`) as the only stdout line.
--collect PID clicks Desktop's own "Copy details" link on the dialog the observer names (no mouse,
keyboard or focus) and writes the copied text to --out, which must be private run scratch: it holds
session and user IDs, machine paths and stack traces. The copy replaces the clipboard and enters its
history. It prints the title, the error code and the first message line.
--observe and --collect also take a .pbip, or the folder holding exactly one, instead of a PID (a value of
only digits is a PID; write .\\2024 for a folder named 2024). The one running Desktop that has that file open
is found: by the bridge's current file, else by its PBIDesktop.exe launch command line, which covers a
Desktop stuck on a load error. Its process-start token is read at once and binds the rest, as with a PID,
after `OPEN_DESKTOP: the .pbip is open in Desktop PID <pid> (process_start=<token>)`. Refused with exit 2,
nothing observed or collected, and a hint to give the PID instead: no such Desktop, several, a Desktop that
cannot be ruled out (no current file, and an unreadable command line or a relative .pbip argument), an
unreadable listing, or a holder whose start token cannot be read. --process-start with a path is a usage
error (exit 2). A Desktop that failed to load a file chosen through File > Open is not found this way.
Exit codes: 0 ready (or check passed, or refresh verdict OK); 2 refused or failed; with --refresh the
refresh verdict (1 data or persist failure, including DATA_ERRORS left open, 3 other human stops);
with --screenshot the preview's exit code (1 failed or partial), 2 when refused, not ready or not
closed, 3 left open on a dialog;
with --observe 0 only for READY, 3 for every other observed state; with --collect 0 collected, 3 no
dialog, 2 refused or not collected.
"""

from __future__ import annotations

import argparse
import ctypes
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from _desktop_actions import DesktopActionError
from _desktop_details import collect_command
from _desktop_frame import fit_launched_frame
from _desktop_observer import DialogFinding, Observation, dialog_stop_detail, observation_output, observe, process_start
from probe_desktop_query import ADOMD_CLIENT_DLL, AdomdUnavailable, _load_adomd_from
from refresh_pbip_model import (
    RefreshExit,
    _BridgeStatusJob,
    _bridge_readiness_result,
    _build_arg_parser,
    _credential_state,
    _launcher_arguments,
    _run,
    _ui_bridge_command,
    _ui_bridge_status,
    _ui_desktop_alive,
)

READY_TIMEOUT_SECONDS = 180
STARTUP_POLL_SECONDS = 2.0
# Launch-wait watch (#741): bounded bridge calls, a look every 2 s, an early stop on a held modal.
BRIDGE_SLICE_SECONDS = 5.0
LOOK_SECONDS = 2.0
DIALOG_STOP_SECONDS = 10.0
PREVIEW_TIMEOUT_SECONDS = 900
SETTLE_SECONDS = 20
NOT_FOUND = "OPEN_DESKTOP: ERROR Power BI Desktop not found (PBI_DESKTOP_PATH, Store install, classic install)"


def _store_location() -> Path | None:
    """InstallLocation of the Store (MSIX) Desktop package, or None."""
    try:
        out = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "(Get-AppxPackage Microsoft.MicrosoftPowerBIDesktop).InstallLocation",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return Path(lines[0]) if lines else None


def find_desktop() -> tuple[Path, str] | None:
    """The installed PBIDesktop.exe and which lookup found it (pin, appx or classic); nothing is stored."""
    pin = os.environ.get("PBI_DESKTOP_PATH")
    if pin:
        if Path(pin).is_file():
            return Path(pin), "pin"
        print("OPEN_DESKTOP: PBI_DESKTOP_PATH is set but its file does not exist; ignored", flush=True)
    location = _store_location()
    if location is not None and (location / "bin" / "PBIDesktop.exe").is_file():
        return location / "bin" / "PBIDesktop.exe", "appx"
    classic = Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "Microsoft Power BI Desktop", "bin")
    if (classic / "PBIDesktop.exe").is_file():
        return classic / "PBIDesktop.exe", "classic"
    return None


def _start(exe: Path, pbip: Path) -> int:
    """Start Desktop detached on `pbip` and return the PID to hold.

    Observed on the Store build 2.160.579.0: a run reached readiness with the PID this returns, and
    readiness requires the bridge to report exactly that PID, so it is the Desktop process itself, not
    a short-lived stub. If a build ever changes that, only this function changes.
    """
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    process = subprocess.Popen(  # pylint: disable=consider-using-with
        [str(exe), str(pbip)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    return process.pid


def _launch_record(pid: int) -> str:
    """CIM CreationDate of `pid` as Windows PowerShell renders it (``/Date(<ms>)/``); "" when unread."""
    script = (
        f"Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'"
        " | Select-Object CreationDate | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        ).stdout
        return str(json.loads(out)["CreationDate"])
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return ""


def _held_modal(observation: Observation) -> DialogFinding | None:
    """The finding of an OWNED window with a DISABLED owner that the observer names as the blocker, else None.

    Only a real modal counts: the observer's unowned-root fallback (the startup splash or frame) never does.
    """
    window = observation.dialog.window if observation.state == "HUMAN_ACTION_REQUIRED" else None
    if window is None or not window.owner_hwnd or window.owner_enabled is not False:
        return None
    return observation.dialog


@dataclass
class _ScreenshotLaunch:
    """Keep the launch identity for Ctrl+C cleanup and the last confirmed modal if the final look fails."""

    identity: tuple[int, str | None] | None = None
    modal: DialogFinding | None = None


def _wait_ready(
    pid: int, pbip: Path, deadline: float, token: str | None = None, launched: _ScreenshotLaunch | None = None
) -> None:
    """Return once the bridge reports exactly `pid` ready on `pbip`; raise TimeoutError, DesktopActionError, OSError.

    Desktop 2.160.579.0 was measured passing through several startup replies before binding the file
    (an untitled canvas, "Host is not ready", "The task was cancelled."), and they vary by version. This
    script takes no action on the model, so it waits through any of them until the deadline instead of
    listing them; refresh keeps the strict shared check. A failing status command still stops at once.
    Each status call is bounded to a short slice so the observer can look about every 2 s in between;
    the same modal held for DIALOG_STOP_SECONDS ends the wait early (measured: a popup about 15 s in).
    """
    command = _ui_bridge_command()
    next_look_at = time.monotonic()
    held, held_since = None, 0.0
    while time.monotonic() < deadline:
        if not _ui_desktop_alive(pid):
            raise DesktopActionError("Desktop process gone")
        delay = 0.0
        try:
            payload = _ui_bridge_status(command, pid, min(deadline, time.monotonic() + BRIDGE_SLICE_SECONDS))
        except TimeoutError:
            payload = None  # the slice ran out; the bridge helper already stopped its own child
        if payload is not None:
            try:
                instance, delay = _bridge_readiness_result(payload, pid)
            except DesktopActionError:
                instance, delay = None, STARTUP_POLL_SECONDS
            if instance is not None:
                if os.path.normcase(Path(instance["currentFilePath"]).resolve()) != os.path.normcase(pbip.resolve()):
                    raise DesktopActionError("bridge bound to a different file")
                return
        now = time.monotonic()
        if now >= next_look_at:
            next_look_at = now + LOOK_SECONDS
            try:
                finding = _held_modal(observe(pid, expected_process_start=token))
            except (OSError, ValueError):
                finding = None
            handle = finding.window.hwnd if finding else None
            if handle != held:
                held, held_since = handle, now
            elif handle is not None and now - held_since >= DIALOG_STOP_SECONDS:
                if launched is not None:
                    launched.modal = finding
                raise DesktopActionError("a dialog stayed open")
        time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
    raise TimeoutError


def _diagnose(pid: int, token: str | None, *, launched: _ScreenshotLaunch | None = None) -> None:
    """Report a launch failure and copy its dialog's details; leave the dialog open for a human."""
    try:
        state = _credential_state(pid, expected_process_start=token)
        if launched is not None and state.state != "UNKNOWN":
            launched.modal = _held_modal(state)
        if state.dialog is not None:
            if launched is not None and launched.modal is None:
                return
            print(f"OPEN_DESKTOP: diagnostic: {dialog_stop_detail(state.dialog)}", flush=True)
            collect_command(str(pid), token)
        else:
            print(f"OPEN_DESKTOP: diagnostic: {state.state}; inspect that Desktop locally", flush=True)
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        print("OPEN_DESKTOP: diagnostic: CANNOT_READ; inspect that Desktop locally", flush=True)


def _open_elsewhere(model: Path) -> dict | None:
    """The bridge listing entry of a running Desktop that already has `model` open (one listing), else None."""
    payload = _ui_bridge_status(_ui_bridge_command(), None, time.monotonic() + 30)
    instances = payload.get("instances")
    if not isinstance(instances, list):
        raise DesktopActionError("malformed bridge instances")
    for instance in instances:
        path = instance.get("currentFilePath") if isinstance(instance, dict) else None
        if isinstance(path, str) and path and os.path.normcase(Path(path).resolve()) == os.path.normcase(model):
            return instance
    return None


def _check_available(model: Path, *, screenshot: bool) -> None:
    """Path-based preview needs a stricter check than PID-based refresh."""
    if screenshot:
        holders, unknown = _holders(model)
        if holders or unknown:
            raise DesktopActionError(f"Desktop PID {_pid_list(holders | unknown)} has or may have it open")
        return
    try:
        holder = _open_elsewhere(model)
    except (TimeoutError, DesktopActionError, OSError) as exc:
        detail = str(exc) if isinstance(exc, DesktopActionError) else type(exc).__name__
        raise DesktopActionError(f"cannot list the open Desktops ({detail})") from exc
    if holder is not None:
        raise DesktopActionError(f"this .pbip is already open in Desktop PID {holder.get('pid')}")


def _start_token(pid: int) -> str | None:
    """The process-start token of `pid` while it is certainly ours; None when unreadable."""
    try:
        return process_start(pid)
    except OSError:
        return None


def open_pbip(  # pylint: disable=too-many-return-statements
    pbip: Path, launched: _ScreenshotLaunch | None = None
) -> tuple[int | None, dict | None, str | None]:
    """Open `pbip`, print the PID at once, wait for readiness, fit the frame.

    Returns (pid, ready record, start token); pid is None when nothing was started, the record is None
    when not ready, the token is what `_release` compares before it closes that PID. The screenshot caller
    supplies `launched` for strict holder checks and receives (pid, token) early for cleanup on Ctrl+C.
    A .pbip another Desktop lists as open by the same resolved absolute path is refused (best effort).
    """
    if pbip.suffix.lower() != ".pbip" or not pbip.is_file():
        print("OPEN_DESKTOP: ERROR the argument is not an existing .pbip file; nothing started")
        return None, None, None
    found = find_desktop()
    if found is None:
        print(NOT_FOUND)
        return None, None, None
    exe, source = found
    model = pbip.resolve()
    try:
        _check_available(model, screenshot=launched is not None)
        pid = _start(exe, model)
    except DesktopActionError as exc:
        print(f"OPEN_DESKTOP: ERROR {exc}; nothing started")
        return None, None, None
    except OSError as exc:
        print(f"OPEN_DESKTOP: ERROR Power BI Desktop could not be started ({type(exc).__name__})")
        return None, None, None
    token = _start_token(pid)
    if launched is not None:
        launched.identity = pid, token
    print(pid, flush=True)
    print(f"OPEN_DESKTOP: process_start={token or 'unknown'}", flush=True)
    record = _launch_record(pid)
    print(
        f"OPEN_DESKTOP: waiting for bridge readiness of PID {pid} (at most {READY_TIMEOUT_SECONDS} seconds)", flush=True
    )
    started = time.monotonic()
    try:
        _wait_ready(pid, model, started + READY_TIMEOUT_SECONDS, token, launched)
    except TimeoutError:
        failure = "timed out"
    except DesktopActionError as exc:
        failure = str(exc)
    except OSError as exc:
        failure = type(exc).__name__
    else:
        seconds = round(time.monotonic() - started)
        print(f"OPEN_DESKTOP: ready after {seconds} seconds", flush=True)
        try:
            print(fit_launched_frame(pid, record).describe(), flush=True)
        except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            print(f"frame: not fitted ({type(exc).__name__})", flush=True)
        return pid, {"pid": pid, "exe_source": source, "ready_seconds": seconds}, token
    seconds = round(time.monotonic() - started)
    _diagnose(pid, token, launched=launched)
    print(f"OPEN_DESKTOP: ERROR PID {pid} not ready after {seconds} seconds ({failure})", flush=True)
    return pid, None, token


def launch(pbip: Path) -> int:
    """The CLI: open `pbip` and leave Desktop open for the caller; 0 ready, 2 otherwise."""
    pid, ready, _token = open_pbip(pbip)
    if ready is not None:
        print(json.dumps(ready))
        return 0
    if pid is not None:
        print(f"OPEN_DESKTOP: Desktop PID {pid} left open")
    return 2


def _resolve_pbip(path: Path) -> Path | None:
    """`path` when it is a .pbip file, or the only .pbip directly inside the folder `path`; else None."""
    if path.is_dir():
        found = sorted(path.glob("*.pbip"))
        return found[0] if len(found) == 1 else None
    return path if path.suffix.lower() == ".pbip" and path.is_file() else None


DESKTOP_IMAGE = "PBIDesktop.exe"


def _is_pid(value: str) -> bool:
    """A value of only ASCII digits names a PID; anything else names a path."""
    return re.fullmatch(r"[0-9]+", value) is not None


def _argv(command_line: str) -> list[str]:
    """`command_line` split exactly as Windows splits it for the program (CommandLineToArgvW)."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    count = ctypes.c_int()
    array = shell32.CommandLineToArgvW(command_line, ctypes.byref(count))
    if not array:
        raise OSError("command line unparsable")
    try:
        return [array[index] for index in range(count.value)]
    finally:
        kernel32.LocalFree(array)


def _processes(image: str = DESKTOP_IMAGE) -> list[tuple[int, list[str] | None]]:
    """Every running process of that image: its PID and argv, or None when the command line is unreadable.

    One CIM listing; raises OSError when the listing itself fails. An elevated or other user's process
    reports no command line, and an empty one would make CommandLineToArgvW return this process's own path.
    """
    script = (
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
        f"ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_Process -Filter \"Name='{image}'\""
        " | Select-Object ProcessId, CommandLine)"
    )
    try:
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=60,
        )
        rows = json.loads(done.stdout) if done.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError) as exc:
        raise OSError("process listing unreadable") from exc
    if not isinstance(rows, list):
        raise OSError("process listing unreadable")
    found = []
    for row in rows:
        pid = row.get("ProcessId") if isinstance(row, dict) else None
        if type(pid) is not int or pid <= 0:  # pylint: disable=unidiomatic-typecheck
            raise OSError("process listing unreadable")
        line = row.get("CommandLine")
        found.append((pid, _argv(line) if isinstance(line, str) and line.strip() else None))
    return found


def _same_file(path: str, model: Path) -> bool:
    """`path` is absolute and resolves to `model`; anything unusable never matches."""
    try:
        return Path(path).is_absolute() and os.path.normcase(Path(path).resolve()) == os.path.normcase(model)
    except (OSError, ValueError):
        return False


def _holders(model: Path) -> tuple[set[int], set[int]]:
    """The PIDs of running Desktops that have the resolved `model` open, and those that cannot be ruled out.

    The bridge's current file decides for every PID it names one for, so a stale launch command line never
    overrides it. A PID with no current file is decided by its launch command line, and cannot be ruled out
    when that is unreadable or names a relative .pbip. DesktopActionError when the listing fails.
    """
    try:
        payload = _ui_bridge_status(_ui_bridge_command(), None, time.monotonic() + 30)
        processes = _processes()
    except (TimeoutError, DesktopActionError, OSError) as exc:
        raise DesktopActionError(f"cannot list the open Desktops ({str(exc) or type(exc).__name__})") from exc
    instances = payload.get("instances")
    if not isinstance(instances, list):
        raise DesktopActionError("cannot list the open Desktops (malformed bridge instances)")
    current = {
        instance["pid"]: instance["currentFilePath"]
        for instance in instances
        if isinstance(instance, dict)
        and type(instance.get("pid")) is int  # pylint: disable=unidiomatic-typecheck
        and isinstance(instance.get("currentFilePath"), str)
        and instance["currentFilePath"].strip()
    }
    holders = {pid for pid, path in current.items() if _same_file(path, model)}
    unknown = set()
    for pid, argv in processes:
        if pid in current:
            continue
        if argv is None or any(arg.lower().endswith(".pbip") and not Path(arg).is_absolute() for arg in argv[1:]):
            unknown.add(pid)
        elif any(_same_file(arg, model) for arg in argv[1:]):
            holders.add(pid)
    return holders, unknown


def _holder(model: Path) -> int:
    """The PID of the one running Desktop that has the resolved `model` open; DesktopActionError says why not."""
    holders, unknown = _holders(model)
    if unknown:
        raise DesktopActionError(f"cannot tell whether Desktop PID {_pid_list(unknown)} has this .pbip open")
    if not holders:
        raise DesktopActionError("no running Desktop has this .pbip open")
    if len(holders) > 1:
        raise DesktopActionError(f"this .pbip is open in several Desktops (PIDs {_pid_list(holders)})")
    return holders.pop()


def _pid_list(pids: set[int]) -> str:
    return ", ".join(map(str, sorted(pids)))


def by_path(path: Path, verb: str, act, stream) -> int:
    """Find the one Desktop that has the .pbip `path` names open, bind its start token, then `act(pid, token)`.

    Exit 2 with `nothing <verb>` when there is not exactly one or its process is gone before its token is read.
    """

    def refuse(message: str) -> int:
        print(f"OPEN_DESKTOP: ERROR {message}; nothing {verb}", file=stream, flush=True)
        return 2

    pbip = _resolve_pbip(path)
    if pbip is None:
        return refuse("the path is not a .pbip file or a folder holding exactly one")
    try:
        pid = _holder(pbip.resolve())
    except DesktopActionError as exc:
        return refuse(f"{exc}; give the PID instead")
    token = _start_token(pid)
    if token is None:
        return refuse(f"Desktop PID {pid} exited or its start time is unreadable; give the PID instead")
    print(f"OPEN_DESKTOP: the .pbip is open in Desktop PID {pid} (process_start={token})", file=stream, flush=True)
    return act(str(pid), token)


def _release(
    pid: int, token: str | None, result: int, modal: bool = False, prior: DialogFinding | None = None
) -> bool | None:
    """Close the Desktop this run opened, by PID with its engine child.

    True when left open for a dialog, False when closed or already gone, None when it may still run.
    Only while the PID still has the start `token` read at launch: a reused PID is never killed and is never
    reported as left open. An UNKNOWN screenshot check cannot clear a prior held modal or prove a new
    one. Failed refreshes stop on any dialog.
    """
    try:
        if not _ui_desktop_alive(pid):
            print(f"OPEN_DESKTOP: PID {pid} already exited", flush=True)
            return False
    except DesktopActionError:
        pass
    live = _start_token(pid)
    dialog = None
    unreadable = None
    if token is not None and live == token and (result != 0 or modal):
        read = observe if modal else _credential_state
        try:
            state = read(pid, expected_process_start=token)
        except (OSError, ValueError) as exc:
            unreadable = type(exc).__name__
        else:
            if state.state == "PROCESS_GONE":
                print(f"OPEN_DESKTOP: PID {pid} exited or changed during observation; nothing closed", flush=True)
                return False
            if modal and state.state == "UNKNOWN":
                unreadable = state.state
            dialog = _held_modal(state) if modal else state.dialog
        # Recheck before acting on a snapshot or retaining a previous modal.
        if modal or not unreadable:
            live = _start_token(pid)
    if token is None or live is None:
        print(f"OPEN_DESKTOP: PID {pid} not closed: its identity is unproven; check it before stopping it", flush=True)
        return None
    if live != token:
        print(f"OPEN_DESKTOP: PID {pid} is now a different process; nothing closed", flush=True)
        return False
    if unreadable:
        if prior is None:
            print(f"OPEN_DESKTOP: PID {pid} not closed: cannot check dialogs ({unreadable})", flush=True)
            return None
        dialog = prior
    return _release_owned(pid, token, dialog)


def _release_owned(pid: int, token: str, dialog: DialogFinding | None) -> bool | None:
    """Leave the verified Desktop on a dialog, otherwise close it with its engine child."""
    if dialog is not None:
        print(
            f"OPEN_DESKTOP: PID {pid} left open for a human: {dialog_stop_detail(dialog)}\n"
            f"OPEN_DESKTOP: close it afterwards with Stop-Process -Id {pid} -Force",
            flush=True,
        )
        return True
    try:
        command = ["taskkill", "/PID", str(pid), "/T", "/F"]
        closed = subprocess.run(command, capture_output=True, check=False, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        closed = False
    if closed:
        print(f"OPEN_DESKTOP: closed PID {pid}", flush=True)
        return False
    advice = f"; close it with Stop-Process -Id {pid} -Force" if _start_token(pid) == token else ""
    print(f"OPEN_DESKTOP: could not close PID {pid}{advice}", flush=True)
    return None


def refresh_and_close(path: Path, canaries: list[str] | None, no_save: bool) -> int:
    """Open the .pbip in a new Desktop, refresh and Save that PID, then close it (see `_release`)."""
    pbip = _resolve_pbip(path)
    if pbip is None:
        print("OPEN_DESKTOP: ERROR the path is not a .pbip file or a folder holding exactly one; nothing started")
        return 2
    pid, ready, token = open_pbip(pbip)
    if pid is None:
        return 2
    result = 2
    try:
        if ready is not None:
            argv = ["--pid", str(pid)]
            if canaries is not None:
                argv += ["--canaries", *canaries]
            if no_save:
                argv.append("--no-save")
            # This run started this Desktop moments ago, so an unsaved-changes flag (or Desktop's
            # "files have changed" banner) cannot be a human's work: refresh and Save regardless.
            args = _build_arg_parser().parse_args(argv)
            args.one_step = True
            result = _run(args, pid, require_clean=False)
    finally:
        left_for_human = result is not RefreshExit.DATA_ERRORS and _release(pid, token, result)
    if result is RefreshExit.DATA_ERRORS:
        print(f"OPEN_DESKTOP: PID {pid} left open for a human to inspect the Refresh errors", flush=True)
    return 3 if left_for_human else result


def _preview(author: str, pbip: Path, out: Path) -> int:
    """Run the preview CLI and its Node worker in the same bounded job."""
    command, env = _launcher_arguments(
        [author, "preview", str(pbip), "--host", "desktop", "--screenshot", str(out), "--all-pages"]
    )
    job = _BridgeStatusJob()
    try:
        with (out / "preview.json").open("xb") as stdout:
            # pylint: disable-next=consider-using-with
            preview = subprocess.Popen(command, stdout=stdout, env=env, creationflags=0x4)  # CREATE_SUSPENDED
        job.start(preview)
        return preview.wait(timeout=PREVIEW_TIMEOUT_SECONDS)
    finally:
        job.close()


def screenshot_and_close(path: Path, out: Path) -> int:
    """Open the .pbip in a new Desktop, capture every page with the preview CLI, then close that PID.

    The preview's JSON stdout goes to `<out>/preview.json`, its PNGs beside it. Like --refresh, the
    Desktop this run just opened holds no human work, so its unsaved-changes flag or banners are ignored.
    A .pbip any running Desktop has or may have open is refused, since the preview could attach to it.
    """
    pbip = _resolve_pbip(path)
    author = shutil.which("powerbi-report-author")
    if pbip is None or author is None:
        print("OPEN_DESKTOP: ERROR need a .pbip (or a folder holding one) and powerbi-report-author; nothing started")
        return 2
    try:
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            print("OPEN_DESKTOP: ERROR screenshot folder is not empty; choose a new folder; nothing started")
            return 2
    except OSError as exc:
        print(f"OPEN_DESKTOP: ERROR cannot prepare screenshot folder ({type(exc).__name__}); nothing started")
        return 2
    result = out / "preview.json"
    launched = _ScreenshotLaunch()
    code = 2
    try:
        pid, ready, token = open_pbip(pbip, launched)
        if pid is not None and ready is not None:
            time.sleep(SETTLE_SECONDS)  # bridge readiness is not paint; the first page needs time to draw
            # Preview attaches by path, not PID. Recheck after the wait, not just before launch.
            if token is None or _holder(pbip.resolve()) != pid or _start_token(pid) != token:
                raise DesktopActionError("cannot confirm the launched Desktop is the sole holder")
            if any(out.iterdir()):
                raise DesktopActionError("screenshot folder is no longer empty")
            code = _preview(author, pbip, out)
            print(f"OPEN_DESKTOP: preview exit {code}; its JSON is {result}", flush=True)
    except DesktopActionError as exc:
        print(f"OPEN_DESKTOP: ERROR preview refused: {exc}", flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"OPEN_DESKTOP: ERROR preview did not finish ({type(exc).__name__})", flush=True)
    finally:
        released = _release(*launched.identity, code, modal=True, prior=launched.modal) if launched.identity else False
    if not launched.identity or released is None:
        return 2
    return 3 if released else code


def observe_command(pid: str, process_start_token: str | None, as_json: bool) -> int:
    """One read-only observation of `pid`; 0 only for READY, 3 for any other state, 2 for a bad identity."""
    try:
        observation = observe(pid, expected_process_start=process_start_token)
    except ValueError:
        print(
            "OPEN_DESKTOP: ERROR invalid --observe or --process-start identity; nothing observed",
            file=sys.stderr if as_json else sys.stdout,
        )
        return 2
    state = observation.state
    head = (
        f"OPEN_DESKTOP: observe pid={pid} state={state} reason={observation.reason}"
        f" process_started_at={observation.process_started_at or 'unknown'}"
    )
    if state == "PROCESS_GONE":
        # The shared JSON carries no process_gone field, so only this line tells an exit from a changed identity.
        head += f" gone={observation.process_gone}"
        detail = "the process exited or its identity changed; nothing was observed"
    elif state == "HUMAN_ACTION_REQUIRED":
        detail = dialog_stop_detail(observation.dialog)
    elif state == "READY":
        detail = (
            "no blocking window observed for this PID (not verified as Power BI Desktop); this does not show"
            " sign-in, source reachability, model validity or that the model opened"
        )
    elif state == "NO_WINDOW":
        detail = (
            "no Desktop window found for this PID yet; it may still be starting or be hung, or the PID is not Desktop"
        )
    else:
        detail = "the windows could not be read completely; inspect that Desktop locally"
    if as_json:
        print(observation.to_json())
    print(f"{head}\n{detail}", file=sys.stderr if as_json else sys.stdout, flush=True)
    return 0 if state == "READY" else 3


def check() -> int:
    """Find Desktop and load its bundled ADOMD client; print versions; start nothing."""
    found = find_desktop()
    if found is None:
        print(NOT_FOUND)
        return 2
    exe, source = found
    try:
        _load_adomd_from(exe.parent)
    except AdomdUnavailable as exc:
        print(f"OPEN_DESKTOP: ERROR ADOMD_UNAVAILABLE {exc.detail}")
        return 2
    # .NET Framework is loaded now, so its FileVersionInfo reads both versions.
    from System.Diagnostics import FileVersionInfo  # pylint: disable=import-outside-toplevel,import-error

    versions = {
        "exe_source": source,
        "desktop_version": FileVersionInfo.GetVersionInfo(str(exe)).FileVersion,
        "adomd_version": FileVersionInfo.GetVersionInfo(str(exe.parent / ADOMD_CLIENT_DLL)).FileVersion,
    }
    print(json.dumps(versions))
    return 0


def _targeted(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """--observe or --collect, by decimal PID or by the .pbip that one running Desktop has open."""
    if args.collect is not None:
        if args.out is None or args.json or (args.process_start is None) == _is_pid(args.collect):
            parser.error("--collect PID needs --process-start, --collect PATH takes none; both need --out, no --json")
        target, verb, stream = args.collect, "collected", sys.stdout
        act = functools.partial(collect_command, out=args.out)
    else:
        if args.out is not None:
            parser.error("--out needs --collect")
        if args.process_start is not None and not _is_pid(args.observe):
            parser.error("--process-start needs --observe PID; with a path the token is read")
        target, verb = args.observe, "observed"
        stream = sys.stderr if args.json else sys.stdout
        act = functools.partial(observe_command, as_json=args.json)
    if _is_pid(target):
        return act(target, args.process_start)
    return by_path(Path(target), verb, act, stream)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pbip", nargs="?", help="the .pbip file to open (with --refresh: or its folder)")
    parser.add_argument("--check", action="store_true", help="load the bundled ADOMD client and print versions")
    parser.add_argument("--refresh", action="store_true", help="then refresh it, Save and close it")
    parser.add_argument(
        "--screenshot",
        metavar="DIR",
        type=Path,
        help="capture every page in a new or empty private DIR and close Desktop",
    )
    parser.add_argument("--canaries", nargs="*", help="with --refresh: tables to verify (see refresh_pbip_model.py)")
    parser.add_argument("--no-save", action="store_true", help="with --refresh: no Save; data discarded on close")
    parser.add_argument("--verbose", action="store_true", help="with --refresh: raw Desktop observations on stderr")
    parser.add_argument(
        "--observe", metavar="PID|PATH", help="one read-only observation of that Desktop, or of the one with that .pbip"
    )
    parser.add_argument(
        "--collect", metavar="PID|PATH", help="click Copy details on that Desktop's dialog (or that .pbip's); see --out"
    )
    parser.add_argument("--process-start", help="with --observe PID or --collect PID: the exact process-start token")
    parser.add_argument("--out", type=Path, help="with --collect: private file for the copied details text")
    parser.add_argument("--json", action="store_true", help="with --observe: print the observation JSON on stdout")
    args = parser.parse_args(argv)
    modes = [bool(args.pbip), args.check, args.observe is not None, args.collect is not None]
    if modes.count(True) != 1:
        parser.error("give either a .pbip path or --check, or --observe PID|PATH, or --collect PID|PATH")
    refresh_options = args.canaries is not None or args.no_save or args.verbose
    if (refresh_options and not args.refresh) or (args.refresh and not args.pbip):
        parser.error("--canaries, --no-save and --verbose need --refresh, which needs a .pbip path")
    if args.screenshot is not None and (args.refresh or not args.pbip):
        parser.error("--screenshot needs a .pbip path and no --refresh")
    if args.observe is not None or args.collect is not None:
        return _targeted(args, parser)
    if args.process_start is not None or args.json:
        parser.error("--process-start and --json need --observe")
    if args.out is not None:
        parser.error("--out needs --collect")
    if args.check:
        return check()
    if args.refresh:
        with observation_output(verbose=args.verbose):
            return refresh_and_close(Path(args.pbip), args.canaries, args.no_save)
    if args.screenshot is not None:
        return screenshot_and_close(Path(args.pbip), args.screenshot)
    return launch(Path(args.pbip))


if __name__ == "__main__":
    sys.exit(main())
