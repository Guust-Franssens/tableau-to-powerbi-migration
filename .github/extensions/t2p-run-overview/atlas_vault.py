"""
purpose: Store one Migration Cockpit connection per Windows user and local checkout.
usage:   Imported only by assess_site.py. No credential CLI or general lookup surface.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
from ctypes import wintypes
from pathlib import Path

_GENERIC = 1
_LOCAL_MACHINE = 2
_NOT_FOUND = 1168
_MAX_BLOB = 2560
_ROOT = Path(__file__).resolve().parents[3]
_SUFFIX = hashlib.sha256(os.path.normcase(str(_ROOT)).encode("utf-8")).hexdigest()
# Keep the original target so saved connections survive the display-name change.
_TARGET = f"MigrationAtlas:Tableau:{_SUFFIX}"


class _Credential(ctypes.Structure):
    """WinCred CREDENTIALW layout. Generic credential blobs are opaque bytes."""

    _fields_ = [
        ("flags", wintypes.DWORD),
        ("kind", wintypes.DWORD),
        ("target", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR),
        ("written", wintypes.FILETIME),
        ("size", wintypes.DWORD),
        ("blob", ctypes.c_void_p),
        ("persist", wintypes.DWORD),
        ("count", wintypes.DWORD),
        ("attributes", ctypes.c_void_p),
        ("alias", wintypes.LPWSTR),
        ("username", wintypes.LPWSTR),
    ]


def _api() -> ctypes.WinDLL:
    if os.name != "nt":
        raise OSError("Windows Credential Manager is unavailable")
    api = ctypes.WinDLL("advapi32.dll", use_last_error=True)
    pointer = ctypes.POINTER(_Credential)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pointer)]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [pointer, wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def load() -> dict | None:
    """Read only this checkout's entry. Missing is distinct from an inaccessible vault."""
    if os.name != "nt":
        return None
    api = _api()
    pointer = ctypes.POINTER(_Credential)()
    if not api.CredReadW(_TARGET, _GENERIC, 0, ctypes.byref(pointer)):
        if ctypes.get_last_error() == _NOT_FOUND:
            return None
        raise OSError("Could not read the saved Tableau connection")
    try:
        record = pointer.contents
        if not record.blob or not 0 < record.size <= _MAX_BLOB:
            raise ValueError("Invalid connection")
        return json.loads(ctypes.string_at(record.blob, record.size).decode("utf-8"))
    finally:
        api.CredFree(pointer)


def store(connection: dict) -> None:
    """Bind the destination and PAT in the same entry. Never persist a plaintext fallback."""
    data = json.dumps(connection, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > _MAX_BLOB:
        raise ValueError("Connection is too long")
    buffer = ctypes.create_string_buffer(data)
    record = _Credential(
        kind=_GENERIC,
        target=_TARGET,
        username="Migration Cockpit",
        comment="Tableau connection for Migration Cockpit",
        persist=_LOCAL_MACHINE,
        size=len(data),
        blob=ctypes.addressof(buffer),
    )
    try:
        if not _api().CredWriteW(ctypes.byref(record), 0):
            raise OSError("Could not save the Tableau connection")
    finally:
        ctypes.memset(buffer, 0, len(data))
