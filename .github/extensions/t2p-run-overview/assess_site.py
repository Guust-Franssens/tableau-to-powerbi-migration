"""
purpose: Save a Windows connection, preview its target or relay safe assessment events.
usage:   python -B assess_site.py preview | save | assess SESSION_UUID (private panel input on stdin)
"""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

import atlas_vault

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import start_migration  # noqa: E402  # pylint: disable=wrong-import-position
from atlas_library import site_identity  # noqa: E402  # pylint: disable=wrong-import-position
from package_data_access import _descriptor_lock  # noqa: E402  # pylint: disable=wrong-import-position,protected-access
from tableau_env import CANONICAL_ENV_KEYS, diagnose_env, pat_secret  # noqa: E402  # pylint: disable=wrong-import-position


def ignored(path: Path) -> bool:
    """Keep the Git output guard silent even when a panel read has no parent console."""
    return (
        subprocess.run(
            ["git", "check-ignore", "-q", "--", str(path)],
            cwd=ROOT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        ).returncode
        == 0
    )


def settings_status() -> str:
    """Do not open a tracked file, link, Windows reparse point or other special file."""
    path = ROOT / ".env"
    if not ignored(Path(".env")):
        return "unsafe"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.resolve() != path
    ):
        return "unsafe"
    return "present"


def valid_target(server: str, site: str) -> bool:
    """Accept only a single HTTPS origin and a separate site content URL segment."""
    match = re.fullmatch(r"https://([a-zA-Z0-9.-]{1,253})(?::([0-9]{1,5}))?", server)
    return bool(
        match
        and all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", p) for p in match[1].split("."))
        and 0 < int(match[2] or 443) <= 65535
        and site_identity(server, site) is not None
        and (site or not match[1].lower().endswith(".online.tableau.com"))
    )


def _validate(connection: dict) -> None:
    if not isinstance(connection, dict) or set(connection) != {"server", "site", "tokenName", "secret"}:
        raise ValueError("Invalid connection fields")
    if not all(isinstance(v, str) for v in connection.values()):
        raise ValueError("Invalid connection values")
    server, site = connection["server"], connection["site"]
    name, secret = connection["tokenName"], connection["secret"]
    if (
        not valid_target(server, site)
        or not re.fullmatch(r"[\w.][\w .-]{0,127}", name)
        or name != name.strip()
        or not re.fullmatch(r"[!-~]{1,2048}", secret)
        or any(secret in value for value in (server, site, name))
    ):
        raise ValueError("Invalid Tableau connection")


def _revision(connection: dict) -> str:
    return hashlib.sha256(json.dumps(connection, sort_keys=True).encode()).hexdigest()


def _target(connection: dict) -> dict:
    _validate(connection)
    server, site = connection["server"], connection["site"]
    return {
        "server": server,
        "site": site,
        "siteKey": site_identity(server, site),
        "revision": _revision(connection),
        "saved": True,
    }


@contextmanager
def operation_lock(name: str = ".atlas-operation.lock") -> Iterator[None]:
    """Lock only while the adapter is alive. The persistent file contains no credentials or settings."""
    directory = ROOT / "_runs"
    if directory.resolve() != directory:
        raise OSError("Unsafe runs location")
    directory.mkdir(exist_ok=True)
    path = directory / name
    if path.resolve() != path:
        raise OSError("Unsafe lock location")
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("Invalid lock file")
        try:
            _descriptor_lock(descriptor, True)
        except OSError as exc:
            raise BlockingIOError("Workspace busy") from exc
        yield
    finally:
        os.close(descriptor)


def save_connection(fields: dict, expected: str | None) -> dict:
    """Only a user-confirmed edit may replace the previously previewed vault entry."""
    try:
        target = _target(fields)
    except ValueError:
        return {"error": "invalid"}
    try:
        with operation_lock():
            current = atlas_vault.load()
            if (_revision(current) if current is not None else None) != expected:
                return {"error": "changed"}
            atlas_vault.store(fields)
            if atlas_vault.load() != fields:
                return {"error": "vault"}
    except BlockingIOError:
        return {"error": "locked"}
    except (OSError, ValueError):
        return {"error": "vault"}
    return target


def preview() -> dict:
    """Project the destination only. Never combine vault fields with legacy settings."""
    try:
        connection = atlas_vault.load()
        if connection is not None:
            try:
                return _target(connection)
            except ValueError:
                # A previously accepted record can be replaced, but never used to start work.
                return {"error": "target", "replacement": _revision(connection)}
    except (OSError, ValueError):
        return {"error": "vault"}
    return _legacy_preview()


def _legacy_preview() -> dict:
    status = settings_status()
    if status != "present":
        return {"error": status}
    path = ROOT / ".env"
    revision = hashlib.sha256(path.read_bytes()).hexdigest()
    env, diagnostic = diagnose_env(path, explicit=True, environ={})
    if diagnostic["status"] != "READY_TO_ATTEMPT":
        return {"error": "configuration"}
    server, site = env["TABLEAU_SERVER_URL"].removesuffix("/"), env["TABLEAU_SITE"]
    if not valid_target(server, site) or pat_secret(env) in server + site:
        return {"error": "target"}
    return {"server": server, "site": site, "siteKey": site_identity(server, site), "revision": revision}


def _vault_environment(connection: dict) -> dict[str, str]:
    return {
        "TABLEAU_SERVER_URL": connection["server"],
        "TABLEAU_SITE": connection["site"],
        "TABLEAU_PAT_NAME": connection["tokenName"],
        "TABLEAU_PAT_SECRET": connection["secret"],
    }


@contextmanager
def _scan_environment(connection: dict | None) -> Iterator[Path]:
    """Only this short-lived adapter and its assessment children receive the saved configuration."""
    if connection is None:
        yield ROOT / ".env"
        return
    env = _vault_environment(connection)
    previous = {key: os.environ.get(key) for key in env}
    # The front door passes an explicit path to all collectors. An empty input keeps
    # unrelated checkout settings out of the vault workflow, even during rotation.
    with tempfile.TemporaryDirectory(prefix="atlas-") as directory:
        empty = Path(directory) / "empty.env"
        empty.touch(mode=0o600)
        try:
            os.environ.update(env)
            yield empty
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def emit(stream: TextIO, **event: object) -> None:
    """Send only structured, allowlisted fields on the private parent pipe."""
    print(json.dumps(event, ensure_ascii=True), file=stream, flush=True)


def assess(session: str, revision: str, stream: TextIO) -> int:
    """Hold the checkout lock across preflight and collection, including extension reloads."""
    try:
        with operation_lock():
            return _launch(session, revision, stream)
    except BlockingIOError:
        emit(stream, error="locked")
        return 1


def _launch(session: str, revision: str, stream: TextIO) -> int:
    def observe(record: dict) -> None:
        if record["event"] == "allocated":
            emit(stream, run=record["run"])
        elif record["event"] == "stage":
            emit(stream, stage=record["stage"], state=record["state"])

    try:
        return front_door(session, revision, ["--assess-only"], observe)
    except ConnectionChanged:
        emit(stream, error="changed")
        return 1


class ConnectionChanged(ValueError):
    """The connection no longer matches the confirmed target."""


def _confirmed_connection(revision: str) -> dict | None:
    target = preview()
    if target.get("revision") != revision:
        raise ConnectionChanged
    connection = atlas_vault.load() if target.get("saved") else None
    if target.get("saved") and (connection is None or _target(connection)["revision"] != revision):
        raise ConnectionChanged
    return connection


def recovery_connection(revision: str, site: str) -> dict[str, str]:
    """Recheck the approved target before each recovery group's native provenance check."""
    connection = _confirmed_connection(revision)
    if connection is not None:
        env = _vault_environment(connection)
    else:
        env, diagnostic = diagnose_env(ROOT / ".env", explicit=True, environ={})
        if diagnostic["status"] != "READY_TO_ATTEMPT" or preview().get("revision") != revision:
            raise ConnectionChanged
    if site_identity(env["TABLEAU_SERVER_URL"], env["TABLEAU_SITE"]) != site:
        raise ConnectionChanged
    return {key: env[key] for key in CANONICAL_ENV_KEYS if key in env}


def front_door(
    session: str,
    revision: str,
    scope: list[str],
    observe: Callable[[dict], None],
    *,
    retry: start_migration.RetryInputs | None = None,
) -> int:
    """Use the same connection and pre-allocation check for both Atlas operations."""
    connection = _confirmed_connection(revision)

    def checked(record: dict) -> None:
        if record["event"] == "configuration" and preview().get("revision") != revision:
            raise ConnectionChanged
        observe(record)

    with _scan_environment(connection) as path:
        return start_migration.main(
            [*scope, "--env", str(path), "--session-id", session],
            observer=checked,
            diagnostic_env=True,
            **({"retry": retry} if retry is not None else {}),
        )


def main() -> int:
    """Keep child output, including preflight, off the structured event channel."""
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("preview", "save", "assess"))
    parser.add_argument("session", nargs="?", type=uuid.UUID)
    args = parser.parse_args()
    with os.fdopen(os.dup(1), "w", encoding="ascii") as stream:
        os.dup2(2, 1)
        if args.operation == "preview":
            emit(stream, **preview())
            return 0
        if args.operation == "save":
            request = json.loads(sys.stdin.buffer.read(8192).decode("utf-8"))
            if not isinstance(request, dict) or set(request) != {"fields", "expected"}:
                return 2
            emit(stream, **save_connection(request["fields"], request["expected"]))
            return 0
        revision = sys.stdin.readline(66).strip()
        if not args.session or not re.fullmatch(r"[a-f0-9]{64}", revision):
            return 2
        return assess(str(args.session), revision, stream)


if __name__ == "__main__":
    sys.exit(main())
