"""
purpose: capture Tableau view data and/or renders keyed by view LUID from a live Tableau Cloud/Server site.
usage:   python scripts/capture_tableau_oracle.py --out _oracle [--images | --images-only] [--reference-best]

Why this exists
---------------
Two sockets in the migration toolchain are empty, and only a live site can fill them:

1. **Tableau's own numbers.** The deterministic engine's ``fidelity_oracle.py`` has a value tier, but
   it reads *Power BI* values from a local Analysis Services instance -- there is no Tableau-side
   number anywhere in the pipeline. ``/views/{id}/data`` returns the aggregated, as-displayed values
   Tableau itself computed, which is strictly better evidence than re-deriving them ourselves: it is
   immune to the self-consistency trap where a shared assumption hides in both sides of a comparison.

2. **A durable view identity.** ``migrate_estate.py`` keys by workbook name and carries
   ``workbook_luid`` (its ``by_workbook_luid`` index maps to the emitted report folder), but nothing
   persists a **view** LUID -- reference images land as ``<worksheet name>.png``. View LUID is exactly
   the join key ``/views/{id}/data`` needs, so it has to survive capture or the oracle cannot bind a
   Tableau number back to the visual it came from.

Capture is deliberately **raw**: values are stored exactly as Tableau returned them. ``/data`` yields
*display-formatted* text (``"19.5%"``, ``"$12"``), not raw floats, and includes Tableau-generated
fields (``Latitude (generated)``) that have no counterpart in a migrated model. Normalising here would
bake a comparison decision into the evidence; instead the manifest records advisory format hints and
leaves normalisation to whoever compares.

Tableau Cloud session behaviour (measured, see repo memory + upstream issue #97)
-------------------------------------------------------------------------------
A single REST session can start returning ``401002 Unauthorized Access`` on view-export endpoints
after an unpredictable number of exports (observed after 1, 2, 3 and 6 in one sitting -- yet also 58
consecutive exports with none, so it is intermittent, not a fixed quota). Once it starts, even
metadata calls on that token fail. This script re-authenticates on ``401002``.

Failure handling is classified, because the right response differs completely:

============== ============================================== ==========================
class          example                                        response
============== ============================================== ==========================
session_lost   ``401002`` mid-loop                             re-authenticate, retry
transient      gateway ``502/503/504``, ``429``, conn. reset   exponential backoff + jitter
source_credent ``400081`` FederatedDataSourceException         **STOP** -- ask a human
failed         anything else                                   record and move on
============== ============================================== ==========================

A missing credential is **not** transient: no number of retries conjures one, so it fails fast with a
named host and remedy and sets exit code 2. Every recovery is **recorded** in the manifest
(``reauths``, ``retries``, ``retry_reasons``) -- a capture that silently healed itself looks identical
to one that never had a problem, which is exactly how a truncated result comes to be trusted.

Reference RENDERS: two routes, one endpoint (issue #403)
--------------------------------------------------------
``--images`` and ``--svg`` both call ``/views/{id}/image``; only the query differs. Measured across
all 52 capturable dashboards on the trial site, with no exception:

* ``?resolution=high`` returns **exactly 2x the dashboard's declared size** -- 1300x1600 for a 650x800
  dashboard, 2800x1600 for a 1400x800 one. There is no parameter that raises it: ``resolution`` accepts
  only ``high`` (``standard``, ``veryhigh`` and even ``HIGH`` are HTTP 400), and ``vizWidth``/
  ``vizHeight`` are silently ignored (byte-identical responses). **That is a hard raster ceiling**, and
  it is why a text-dense dashboard -- ``Superstore | Order Details`` carries 410 labels in 1600x1600 --
  can be structurally legible and content-illegible at the same time.
* ``?format=svg`` (REST **3.29+**) returns vector: resolution-independent, self-contained (raster
  sub-elements arrive as ``data:`` URIs, external refs measured 0), and its ``<text>`` elements hold
  the literal label strings, so a consumer can read the dashboard's CONTENT without rendering at all.
  Below 3.29 the server refuses with an explicit ``SVG export requires API version 3.29 or later``
  400 -- it never silently downgrades to PNG.

Neither survives a workbook whose data sources are not connected: ``image``, ``image?format=svg``,
``pdf`` and ``data`` all return the same HTTP 400 ``ExportViewException: Error: data sources not
connected``. That failure is upstream of the output format, and only a human can clear it.

The two legs are INDEPENDENT, and the timeout is yours to set (issue #423)
-------------------------------------------------------------------------
A failed ``/data`` no longer skips the renders. Field evidence, reported by a customer and reproduced
offline: *Daily Monitoring* failed ``/data`` twice with ``HTTP 0 / TimeoutError: read operation timed
out`` -- and because the render loop sat behind ``if data.status != "ok": return``, no image was ever
ATTEMPTED. On a third batch **both** succeeded, 905,098 bytes of PNG. Its neighbour *Availability
Summary by Tail* failed identically three times across two days and therefore has no ``image`` key in
any record at all, which is worse than a missing image: with no reference render, an equivalent
visual-fidelity defect on that page is not merely unverified, it is **unfalsifiable**.

Two knobs and one guard rail come out of that:

* **``--rest-timeout``** exposes what was a hardcoded 180s module constant. Three identical
  ``TimeoutError`` failures across two days is not a network blip; it is a view whose query cannot
  export server-side in the time allowed.
* **``--retry-budget`` now tracks ``--rest-timeout`` (2x) instead of being frozen at 360s.** WARNING: The
  budget is charged from BEFORE attempt 1, so ONE full-timeout failure spends half of it and TWO
  exhaust it -- the run gives up well short of ``--max-attempts 5``, **by design**. Freezing the
  budget while the timeout rose would have put it *below* one timeout, removing every retry from
  precisely the slow failure the operator raised the timeout to survive.
* A salvage render (one whose data leg already failed) gets **one attempt and no retry budget**, the
  first one that fails for a reason the view controls stops the rest, and every salvage leg shares
  ONE budget of ``2 x --rest-timeout``.

WARNING: the salvage bound is the shared admission budget plus a small settling margin, and the two
things that make that true are BOTH necessary. A per-request timeout bounds one socket OPERATION, not
a request: measured against a local server trickling one byte every 0.08s, ``timeout=0.1`` returned
**HTTP 200 after 0.479s** -- 4.8x nominal, no error at any layer. And trickling HEADERS are worse,
because they run before any body check exists: a 0.15s deadline returned after **1.378s**. So a
salvage leg carries an absolute deadline into the transport that covers the WHOLE request -- a
watchdog aborts the connection at that instant whatever phase it is in, and the body read checks the
same clock between chunks. Other legs carry no deadline on purpose: the data leg streams a real
export and must not be truncated for making slow progress. What is still NOT bounded is name
resolution, which happens before a socket exists.

WARNING: **A requested render leg now ALWAYS gets a record**, even when it is deliberately not attempted
(``not_attempted``, or the data leg's own ``source_credential``). An absent key therefore means "not
requested" and nothing else. The manifest additionally counts and NAMES the views for which no
requested render was obtained (``render_unestablished``), because an unassessable state that reads as
a clean one is the failure mode this whole capture exists to prevent.
"""

# This module went over the 1200-line cap at the merge of #475 (the SVG version gate) and #480 (CSV
# certification), not in either change alone: master sat at 1195 lines, five short of the cap, so the
# first branch to integrate pays for both. The cap is a proxy for "this module does too much" and
# that reading is fair here -- it carries a near-duplicate of the Tableau REST client
# `assess_estate.py` also carries, and extracting that shared transport is the real fix. It is a
# refactor of two files that four branches are editing concurrently, so it must not ride along with a
# customer-defect fix. Trimming the explanatory comments to squeeze back under would trade documented
# knowledge for a number, which is the wrong trade in this codebase. Suppressed deliberately.
# pylint: disable=too-many-lines

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import re
import stat
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tableau_render_capability as capability  # noqa: E402  # pylint: disable=wrong-import-position
import tableau_view_types  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_inventory import Inventory, inventory_object  # noqa: E402  # pylint: disable=wrong-import-position
from tableau_payload_facts import (  # noqa: E402  # pylint: disable=wrong-import-position
    CSV_CERTIFIED,
    CSV_REFUSAL_DETAIL,
    CSV_REFUSALS,
    CSV_TRANSPORT_UNSUPPORTED_CONTENT_ENCODING,
    certify_csv,
    payload_is_complete,
    pdf_facts,
    png_dimensions,
    summarise_csv,
    svg_facts,
)
from tableau_env import (  # noqa: E402  # pylint: disable=wrong-import-position
    pat_secret,
    redact,
    redacted_note,
    require,
    resolve_env,
    secret_forms,
)

# The verdict layer: records -> manifest -> exit code. It imports nothing from here, so the pair is
# acyclic; it takes the session duck-typed for its two counters and the redactor.
from tableau_oracle_manifest import (  # noqa: E402  # pylint: disable=wrong-import-position
    DEFAULT_REST_API_VERSION,
    FLAG_DATA_NOT_REQUESTED,
    LEG_TO_KIND,
    NOT_ATTEMPTED,
    RECOVERY_ELIGIBLE_STATUSES,
    SVG_MIN_API_VERSION,
    SVG_UNSUPPORTED_STATUS,
    SVG_VERSION_MARKER,
    CaptureRun,
    OracleRecoveryRefusal,
    RecoverySource,
    check_recovery_path,
    data_leg_fields,
    log_progress,
    read_recovery_sources,
    require_local_recovery_path,
    validated_render_capability,
    write_manifest,
)
from work_dirs import RUN_LOCATION_INTACT, check_run_location  # noqa: E402  # pylint: disable=wrong-import-position

# Every bound the run works under, re-exported so callers and tests keep reading them off this
# module. Split out when this file hit its line ceiling a third time -- see that module's docstring
# for why the three time-related words here mean three different things.
from tableau_capture_policy import (  # noqa: E402  # pylint: disable=wrong-import-position
    CREDENTIAL_REFLECTED,
    DEFAULT_MAX_AGE_MINUTES,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_RETRY_BUDGET_SEC,
    MAX_REAUTH_PER_VIEW,
    REST_TIMEOUT_SEC,
    SALVAGE_BUDGET_MULTIPLIER,
    SALVAGE_RETRY,
    SESSION_LOST_CODE,
    TRANSIENT_STATUSES,
    RetryPolicy,
    backoff_delay,
    build_retry_policy,
    validate_max_age,
)

# Re-exported, not used here: callers and tests read these off THIS module
# (`oracle.BACKOFF_BASE_SEC`, `oracle.retry_admission_floor`) -- nineteen references across three
# suites, which is a public surface whether or not it was ever declared one. `__all__` is what makes
# that surface explicit to BOTH linters and stops either one deleting a name that three files import
# at module load: ruff honours the redundant-alias form, pylint rejects it as a useless alias, and
# only `__all__` satisfies both.
__all__ = [
    "BACKOFF_BASE_SEC",
    "BACKOFF_CAP_SEC",
    "DEFAULT_MAX_AGE_MINUTES",
    "RETRY_ADMISSION_FLOOR_SEC",
    "default_retry_budget",
    "retry_admission_floor",
    "validate_max_age",
]

from tableau_capture_policy import (  # noqa: E402  # pylint: disable=wrong-import-position
    BACKOFF_BASE_SEC,
    BACKOFF_CAP_SEC,
    RETRY_ADMISSION_FLOOR_SEC,
    default_retry_budget,
    retry_admission_floor,
)

# ⚠️ Imported as plain NAMES, not reached through the module. `tableau_http._request(...)` is
# `protected-access` to pylint (W0212, measured), and any alias would rename the call away from
# `TAINTING_CALLS` in `tests/test_diagnostic_redaction.py`, silently un-tainting every call site.
# The module-level `_request` and this class's `_request` method are deliberately the same name: the
# method is now a thin adapter that builds the Request and delegates to the one hardened round trip.
from tableau_http import (  # noqa: E402  # pylint: disable=wrong-import-position
    CONTENT_ENCODING_UNSUPPORTED,
    FRAMING_CHUNKED,
    FRAMING_CONTENT_LENGTH,
    NETWORK_ERROR_STATUS,
    RESPONSE_CONTENT_ENCODING_HEADER,
    RESPONSE_FRAMING_HEADER,
    _request,
    header_value,
    response_content_encoding,
    response_framing,
)

LOG = logging.getLogger("tableau-oracle")

# A Tableau LUID is a UUID. Checkable in full, so a value matching it is provably not a credential --
# which is what lets `artifact_stem` be an allowlist rather than one more screen.
_LUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

MIN_WORKERS = 1
DEFAULT_WORKERS = 2
MAX_WORKERS = 4
_MANIFEST_NAME = "oracle-manifest.json"


@dataclass(frozen=True)
class SiteCredentials:
    """Everything needed to reach one Tableau site. The PAT secret is never logged or serialised."""

    base: str
    site: str
    pat_name: str
    pat_secret: str
    version: str


class ExportFailed(RuntimeError):
    """A view export did not return data. ``kind`` classifies what a caller should do about it."""

    def __init__(self, message: str, kind: str, detail: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.detail = detail


def classify_export_error(status: int, text: str, *, redactor=None) -> tuple[str, str]:
    """Map a Tableau failure to an actionable class. The distinction drives whether we retry.

    Order matters. ``401002`` is our session dying and is fixed by re-authenticating. A transient
    status (gateway 5xx, 429, or a network-level failure) is fixed by waiting. A
    ``FederatedDataSourceException`` naming an expired OAuth token or a connection that "needs
    attention" is Tableau itself being unable to query the underlying source -- **a missing credential
    is not transient**, so retrying burns time and still cannot succeed; only a human can fix it.
    Transient is checked *before* the credential markers so a 503 whose body happens to mention
    authentication is still retried rather than misfiled as a permanent credential block.

    ``redactor`` splits the two jobs this function does. **Classification reads ``text`` raw**, because
    redaction is handed the human-chosen PAT *name* and a short one rewrites Tableau's own error codes
    -- a ``401002`` mangled mid-string reads as a permanent credential failure instead of the
    recoverable session loss it is. **The reported detail is built from ``safe``**, the fully redacted
    copy, so every slice, regex and ``split`` below runs on text a secret has already left.

    That replaces the previous two-call dance (``classify(raw)[0]`` for the kind, ``classify(text)[1]``
    for the detail), which was correct only because the raw call's detail happened to be discarded --
    one keystroke from a leak, and unprovable from this function alone.
    """
    safe = redactor(text) if redactor is not None else text
    if SESSION_LOST_CODE in text:
        return "session_lost", ""
    if status in TRANSIENT_STATUSES:
        label = "network error" if status == NETWORK_ERROR_STATUS else f"HTTP {status}"
        return "transient", f"{label}: {safe[:150]}"
    credential_markers = (
        "FederatedDataSourceException",
        "OAuth refresh token",
        "need attention",
        "needs attention",
        "Invalid username or password",
        "authentication",
    )
    if any(marker.lower() in text.lower() for marker in credential_markers):
        match = re.search(r"([\w.-]+\.(?:com|net|io|azuredatabricks\.net)[^:\s]*):\s*(Tableau[^<\n]{0,180})", safe)
        detail = f"{match.group(1)}: {match.group(2).strip()}" if match else safe[:200]
        return "source_credential", detail.split("tableau_error_source=")[0].strip()
    return "failed", f"HTTP {status}: {safe[:200]}"


class TableauSession:  # pylint: disable=too-many-instance-attributes
    """Minimal stdlib Tableau REST client that survives mid-loop session loss and transient faults."""

    def __init__(
        self, creds: SiteCredentials, retry: RetryPolicy | None = None, timeout_sec: float | None = None
    ) -> None:
        self._creds = creds
        self.retry = retry or RetryPolicy()
        # Per-request socket timeout. An instance attribute rather than a module constant because
        # #423 measured a real view that cannot export within 180s: "Availability Summary by Tail"
        # returned `HTTP 0 / TimeoutError: read operation timed out` on three separate runs across two
        # days, and an operator had no way to grant it more time short of editing this file.
        self.timeout_sec = REST_TIMEOUT_SEC if timeout_sec is None else timeout_sec
        self._auth_lock = threading.RLock()
        self._counter_lock = threading.Lock()
        self._cooldown_lock = threading.Lock()
        self._request_context = threading.local()
        self._token_generation = 0
        self._known_tokens: set[str] = set()
        self._reauth_failure_generation: int | None = None
        self._reauth_failure: BaseException | None = None
        self._cooldown_until = 0.0
        self._cooldown_owner: object | None = None
        self._monotonic = time.monotonic
        self._sleep = time.sleep
        self._wall_time = getattr(time, "time", time.monotonic)
        self.token: str | None = None
        self.site_id: str | None = None
        self.reauth_count = 0
        self.retry_count = 0

    @property
    def version(self) -> str:
        """REST API version in use, for logging and the manifest."""
        return self._creds.version

    def _redact_response(self, text: str) -> str:
        """Scrub every Tableau credential known at this point before text leaves the HTTP layer."""
        request_token = getattr(self._request_context, "auth_token", None)
        with self._auth_lock:
            tokens = set(self._known_tokens)
            if self.token:
                tokens.add(self.token)
        if request_token:
            tokens.add(request_token)
        return redact(text, self._creds.pat_secret, self._creds.pat_name, *sorted(tokens))

    def _publish_auth(self, token: str, site_id: str) -> None:
        """Publish one newly authenticated token and advance its generation atomically."""
        with self._auth_lock:
            self.token = token
            self.site_id = site_id
            self._known_tokens.add(token)
            self._token_generation += 1

    def _increment_retry_count(self) -> None:
        with self._counter_lock:
            self.retry_count += 1

    def _increment_reauth_count(self) -> int:
        with self._counter_lock:
            self.reauth_count += 1
            return self.reauth_count

    def _wait_for_pool_cooldown(self, deadline: float | None = None, owner: object | None = None) -> float:
        """Wait for pool admission and return time attributable to another export's cooldown."""
        external_wait = 0.0
        while True:
            now = self._monotonic()
            with self._cooldown_lock:
                cooldown_until = self._cooldown_until
                cooldown_owner = self._cooldown_owner
            if now >= cooldown_until or (deadline is not None and now >= deadline):
                return external_wait
            wake_at = min(cooldown_until, deadline) if deadline is not None else cooldown_until
            self._sleep(max(wake_at - now, 0.0))
            waited = max(self._monotonic() - now, 0.0)
            if owner is not None and cooldown_owner is not owner:
                external_wait = sum((external_wait, waited))

    def _retry_after_delay(self, headers: dict[str, str]) -> float | None:
        """Parse Retry-After without converting an unbounded numeric token."""
        retry_after = header_value(headers, "Retry-After")
        if retry_after is None:
            return None
        value = retry_after.strip()
        delay = None
        if re.fullmatch(r"[0-9]+", value):
            significant = value.lstrip("0")
            if not significant:
                return 0.0
            cap = str(int(BACKOFF_CAP_SEC))
            if (len(significant), significant) >= (len(cap), cap):
                return BACKOFF_CAP_SEC
            return float(significant)
        if value[:1] not in "+-.0123456789":
            try:
                parsed = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                parsed = None
            if parsed is not None and parsed.tzinfo is not None:
                delay = parsed.timestamp() - self._wall_time()
        if delay is None or not math.isfinite(delay) or delay <= 0:
            return None
        return min(delay, BACKOFF_CAP_SEC)

    def _observe_rate_limit(self, status: int, headers: dict[str, str]) -> float | None:
        """Parse Retry-After once and, for HTTP 429, publish the shared admission deadline."""
        delay = self._retry_after_delay(headers)
        if status != 429 or delay is None:
            return delay
        cooldown_until = sum((self._monotonic(), delay))
        owner = getattr(self._request_context, "export_id", None)
        with self._cooldown_lock:
            if cooldown_until > self._cooldown_until:
                self._cooldown_until = cooldown_until
                self._cooldown_owner = owner
        return delay

    def _request_with_generation(
        self,
        path: str,
        *,
        api: str | None = None,
        deadline: float | None = None,
        export_id: object,
    ) -> tuple[int, bytes, dict[str, str], int, float, bool, float | None, bool]:
        """Issue one export against a token snapshot and return its generation plus external pool wait."""
        with self._auth_lock:
            generation = self._token_generation
            token = self.token
            if token:
                self._known_tokens.add(token)
        self._request_context.auth_token = token
        self._request_context.external_wait = 0.0
        self._request_context.export_id = export_id
        self._request_context.retry_after_delay = None
        self._request_context.retry_after_parsed = False
        try:
            status, payload, headers = self._request("GET", path, api=api, deadline=deadline)
            external_wait = self._request_context.external_wait
            retry_after_delay = self._request_context.retry_after_delay
            retry_after_parsed = self._request_context.retry_after_parsed
        finally:
            del self._request_context.auth_token
            del self._request_context.external_wait
            del self._request_context.export_id
            del self._request_context.retry_after_delay
            del self._request_context.retry_after_parsed
        with self._cooldown_lock:
            shared_retry_wait = (
                status == 429 and self._cooldown_owner is export_id and self._cooldown_until > self._monotonic()
            )
        return (
            status,
            payload,
            headers,
            generation,
            external_wait,
            shared_retry_wait,
            retry_after_delay,
            retry_after_parsed,
        )

    def _reauthenticate_if_current(self, observed_generation: int) -> bool:
        """Publish one replacement token or one terminal failure for the observed generation."""
        with self._auth_lock:
            if observed_generation == self._reauth_failure_generation:
                if self._reauth_failure is None:
                    raise RuntimeError("failed reauthentication generation has no recorded outcome")
                raise self._reauth_failure
            if observed_generation != self._token_generation:
                return False
            before = self._token_generation
            try:
                self.sign_in()
            except BaseException as exc:
                self._reauth_failure_generation = observed_generation
                self._reauth_failure = exc
                raise
            # Existing test doubles override sign_in() and assign token/site_id directly. Keep their
            # generation semantics aligned with the real implementation.
            if self._token_generation == before:
                if self.token:
                    self._known_tokens.add(self.token)
                self._token_generation += 1
            return True

    # A single HTTP round trip whose parameters map 1:1 to distinct HTTP concerns -- verb, path,
    # entity body, Accept header, auth header, API-version segment. Grouping any two of them would be
    # arbitrary, and every internal call site sets a different subset, so a shaping object would add
    # noise without removing a decision. Waived deliberately rather than restructured.
    def _request(  # pylint: disable=too-many-arguments
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        accept: str | None = None,
        authed: bool = True,
        api: str | None = None,
        deadline: float | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        """One HTTP round trip. Never raises for a network failure -- returns status 0 when no HTTP
        response arrived at all (reset/DNS/refused/timeout), so the retry loop can treat a reset
        connection and a gateway 503 the same way. When a response DID arrive but reading its body
        failed mid-stream, the real HTTP status is kept (a 503 is still usefully a 503) and the body
        read error is reported in the payload -- either way, this method does not raise.

        ``api`` overrides the client api-version for this one call. Only the capability probe uses it,
        to re-measure a version-gated feature at its documented floor rather than inferring support.

        ``deadline`` is an absolute ``time.monotonic`` instant and is the ONLY end-to-end bound
        available: ``timeout_sec`` bounds one socket operation, so a response that keeps trickling
        outlives it indefinitely (measured: HTTP 200 after 4.8x a 0.1s timeout). Opt-in, because a
        deadline belongs to a caller's policy -- the data leg streams a real export and must not be
        truncated for making slow progress.

        This is now a **thin adapter**: it shapes the outbound request and hands it to
        ``tableau_http._request``, the one hardened round trip in the repository. The exception
        handling that used to live here moved there wholesale -- unchanged, and now shared with
        ``tableau_render_capability``, whose three hand-rolled copies of it each leaked a reflected
        credential in a different review round. The bare ``_request`` below is that module-level
        import, not recursion into this method."""
        req = urllib.request.Request(
            f"{self._creds.base.rstrip('/')}/api/{api or self._creds.version}{path}",
            data=json.dumps(body).encode() if body else None,
            method=method,
        )
        if accept:
            req.add_header("Accept", accept)
        if body:
            req.add_header("Content-Type", "application/json")
        if hasattr(self._request_context, "auth_token"):
            token = self._request_context.auth_token
        else:
            with self._auth_lock:
                token = self.token
        if authed and token:
            req.add_header("X-Tableau-Auth", token)
        # Auth may block while another export publishes a cooldown. Admit only after the snapshot
        # and header construction, with no later auth-lock acquisition before transport.
        external_wait = self._wait_for_pool_cooldown(deadline, getattr(self._request_context, "export_id", None))
        if hasattr(self._request_context, "external_wait"):
            self._request_context.external_wait = external_wait
        status, payload, headers = _request(
            req,
            timeout=self.timeout_sec,
            redactor=self._redact_response,
            deadline=deadline,
        )
        retry_after_delay = self._observe_rate_limit(status, headers)
        if hasattr(self._request_context, "retry_after_parsed"):
            self._request_context.retry_after_delay = retry_after_delay
            self._request_context.retry_after_parsed = True
        return status, payload, headers

    def sign_in(self) -> None:
        """Exchange the PAT for a session token, retrying transient failures.

        Sign-in is retried too: a gateway blip here would otherwise abort an entire estate capture
        before it started, and re-authentication is also the recovery path for mid-loop session loss.
        """
        with self._auth_lock:
            last = ""
            for attempt in range(1, self.retry.max_attempts + 1):
                status, payload, _ = self._request(
                    "POST",
                    "/auth/signin",
                    accept="application/json",
                    authed=False,
                    body={
                        "credentials": {
                            "personalAccessTokenName": self._creds.pat_name,
                            "personalAccessTokenSecret": self._creds.pat_secret,
                            "site": {"contentUrl": self._creds.site},
                        }
                    },
                )
                if status == 200:
                    creds = json.loads(payload)["credentials"]
                    self._publish_auth(creds["token"], creds["site"]["id"])
                    return
                # Redact the response body before it becomes an exception message: this is a sign-in
                # POST whose request body CONTAINS the PAT, so any reflecting proxy, WAF or debug
                # endpoint echoes it straight back. Measured with a local echo server during review of
                # #97. `redacted_note` is what guarantees redaction precedes the 200-character cut --
                # slicing first can leave a secret's tail, or its head, in the retained window.
                last = redacted_note(payload, self._redact_response, limit=200)
                if status not in TRANSIENT_STATUSES or attempt == self.retry.max_attempts:
                    break
                self._increment_retry_count()
                delay = backoff_delay(attempt)
                LOG.warning("sign-in transient failure (HTTP %s); retrying in %.1fs", status, delay)
                time.sleep(delay)
            raise RuntimeError(
                f"Tableau sign-in failed: HTTP {status}. Check the PAT NAME and SECRET (two values). {last}"
            )

    def sign_out(self) -> None:
        """Release the session. Best-effort; a failed sign-out is not worth aborting a capture."""
        with self._auth_lock:
            if self.token:
                try:
                    self._request("POST", "/auth/signout")
                finally:
                    self.token = None
                    self._token_generation += 1

    def raw_get(self, path: str, *, api: str | None = None) -> tuple[int, bytes, str | None]:
        """ONE unretried GET, for capability probing. Returns ``(status, body, content_type)``.

        Separate from :meth:`export` on purpose. ``export`` exists to survive *transient* faults, and
        a capability probe is asking a question whose "no" is **permanent** -- a version gate is not
        fixed by waiting, and retrying it five times with backoff only burns a metered export budget
        to learn the same thing. It also must not re-authenticate: a probe that silently healed a dead
        session would report a capability the real capture then cannot use.

        ``api`` overrides the client api-version for one call, so a version-gated tier can be
        re-probed at its documented floor instead of having its support *inferred* from a version
        string. The body is returned RAW; :meth:`redact_text` is the caller's obligation before any of
        it is printed or serialised (classification must see the raw text -- see
        ``classify_export_error``).
        """
        status, payload, headers = self._request("GET", path, api=api)
        return status, payload, header_value(headers, "Content-Type")

    def redact_text(self, text: str) -> str:
        """Public scrubber for anything derived from a response body that will be persisted."""
        return self._redact_response(text)

    def reflected_credential(self, payload: bytes) -> str | None:
        """Which AUTHENTICATING credential a **successful** body echoed back, or ``None``.

        Searched as bytes, so it costs one substring scan and works for a CSV and a PNG alike, and
        covers the same wire spellings :func:`tableau_env.redact` knows about.

        ⚠️ **The PAT *name* is deliberately NOT grounds for refusal**, and that asymmetry is the whole
        design. The secret and the session token are machine-generated and high-entropy, so a match is
        a reflection rather than a coincidence, and their exposure is unrecoverable -- refusing costs
        one view, keeping it costs a credential in a file. The PAT name is human-chosen, visible in
        Tableau's own UI, does not authenticate on its own, and a name like ``Migration`` colliding
        with a real column heading would refuse a legitimate estate. It is handled one layer down
        instead, by the manifest-boundary scrub: a mangled label, not a refused capture.
        """
        request_token = getattr(self._request_context, "auth_token", None)
        with self._auth_lock:
            tokens = set(self._known_tokens)
            if self.token:
                tokens.add(self.token)
        if request_token:
            tokens.add(request_token)
        credentials = [("PAT secret", self._creds.pat_secret)]
        credentials.extend(("session token", token) for token in sorted(tokens))
        for label, secret in credentials:
            if secret and any(form.encode("utf-8") in payload for form in secret_forms(secret)):
                return label
        return None

    def get_json(self, path: str) -> dict[str, Any]:
        """GET a metadata endpoint as JSON, retrying transient failures."""
        for attempt in range(1, self.retry.max_attempts + 1):
            status, payload, _ = self._request("GET", path, accept="application/json")
            if status == 200:
                return json.loads(payload, object_pairs_hook=inventory_object)
            if status not in TRANSIENT_STATUSES or attempt == self.retry.max_attempts:
                raise RuntimeError(
                    f"GET {path} -> HTTP {status}: {redacted_note(payload, self._redact_response, limit=200)}"
                )
            self._increment_retry_count()
            time.sleep(backoff_delay(attempt))
        raise RuntimeError(f"GET {path} exhausted {self.retry.max_attempts} attempts")

    # One recovery ladder, and it now holds the raw body and its redacted copy side by side so
    # classification and reporting cannot be confused for each other.
    def export(  # pylint: disable=too-many-locals
        self,
        path: str,
        *,
        api: str | None = None,
        retry: RetryPolicy | None = None,
        hard_deadline: float | None = None,
    ) -> tuple[bytes, float, dict[str, Any]]:
        """GET a content-export endpoint, recovering from session loss and transient failures.

        ``api`` overrides the client api-version for this export. It exists because the capability
        probe can RECOVER a tier by re-probing at its documented floor: without honouring the version
        that actually answered, the run is told "svg is available" and then fetches at the configured
        version, where the same request is still refused (measured: floor 3.29 ``available``, the same
        request at the configured 3.21 ``unsupported``).

        ``hard_deadline`` is an absolute ``time.monotonic`` instant passed to the transport, and it is
        what makes a wall-clock claim about this export true rather than assumed: the per-request
        timeout bounds one socket operation only, so a trickling response outlives it (measured:
        HTTP 200 after 4.8x a 0.1s timeout). Only the salvage path supplies one. ⚠️ It is deliberately
        NOT called ``deadline``: the local of that name below is the retry-ADMISSION deadline, which
        an in-flight attempt may legitimately overrun. Two deadlines with opposite guarantees sharing
        one name is how the distinction got lost in the first place.

        ``retry`` overrides the session policy for THIS export only. The budget is therefore per-leg,
        never a pool the legs draw down: a salvage render after a failed data leg gets one attempt and
        no budget (:data:`SALVAGE_RETRY`), while the data leg that preceded it kept the full session
        policy. A shared admission wait created by ANOTHER export's ``Retry-After`` is measured and
        excluded from this deadline; this export's own request time, backoff and rate-limit wait remain
        charged. With one worker there is no other export to credit, so legacy serial arithmetic is
        unchanged.

        ⚠️ Re-authentication is bounded by ``MAX_REAUTH_PER_VIEW`` and by ``sign_in``'s own attempts
        rather than by the admission deadline -- deliberately, because abandoning a view mid-re-auth
        after a *recoverable* session loss throws away estate progress for no gain. But it is now ALSO
        refused on the policy's FINAL attempt, and that is a fix, not a tightening (review round 1,
        finding 3): the loop ``continue``s into an attempt that does not exist, so the re-auth could
        not possibly be used. Measured on a one-attempt salvage leg: one render request, one full
        ``sign_in`` -- which runs on the SESSION policy and can consume several more request timeouts
        -- and then the export failed anyway. That is unbounded work in service of nothing, and it is
        what made the stated "at most one timeout" salvage bound false.

        Returns ``(body, elapsed_sec, stats)`` where ``stats`` records how much recovery was needed --
        ``reauths``, ``retries`` and the reasons -- plus the response's declared ``content_type``,
        body framing and content coding.
        Recovery is deliberately **recorded, not silent**: a capture that quietly healed itself looks
        identical to one that never had a problem, which is exactly how a partially-truncated result
        comes to be trusted. ``content_type`` rides here because a CSV carries no signature, so the
        declaration is the only thing that can certify a ``/data`` body as data. ``response_framing``
        rides beside it because syntactically valid CSV has no terminator: Tableau Cloud was measured
        as the exact decoded chunked shape on 6/6 data/image exports, and that chunk terminator -- not
        a Content-Length Tableau does not send there -- is what makes early EOF detectable. The content
        coding is reduced to ``identity`` versus unsupported rather than decompressed in this PR.

        Raises :class:`ExportFailed` for anything not worth retrying, so a genuinely broken view is
        never recorded as an empty success.
        """
        policy = retry or self.retry
        reauths = 0
        retries: list[str] = []
        export_id = object()
        deadline = time.monotonic() + policy.budget_sec
        for attempt in range(1, policy.max_attempts + 1):
            started = time.perf_counter()
            (
                status,
                payload,
                headers,
                generation,
                external_wait,
                shared_retry_wait,
                parsed_retry_after,
                retry_after_parsed,
            ) = self._request_with_generation(
                path,
                api=api,
                deadline=hard_deadline,
                export_id=export_id,
            )
            deadline = sum((deadline, external_wait))
            elapsed = time.perf_counter() - started
            if status == 200:
                # A SUCCESSFUL body is the one thing this class hands back for PERSISTING -- to
                # `data/<view>.csv`, to `images/<view>.svg`, and to every field derived from it. It is
                # therefore the seam, and the only place a reflected credential can be stopped before
                # it becomes a file. Redacting here instead would be wrong twice over: it would
                # corrupt the customer's own data, and a manifest-boundary scrub (which we also do)
                # structurally cannot reach a `.csv` already written to disk.
                reflected = self.reflected_credential(payload)
                if reflected:
                    raise ExportFailed(
                        f"GET {path} -> HTTP 200, but the response body echoed our {reflected}",
                        CREDENTIAL_REFLECTED,
                        f"the {reflected} was found in a SUCCESSFUL response. Nothing was written: a "
                        f"payload carrying our own credential is not evidence worth keeping, and "
                        f"persisting it would put the credential in a .csv/.svg on disk. Something "
                        f"between this process and Tableau is reflecting request data -- investigate "
                        f"the proxy/WAF in front of the site, and rotate the credential.",
                    )
                stats = {"reauths": reauths, "retries": len(retries), "retry_reasons": retries}
                # Response data, so both callers POP it before merging the rest into a leg record.
                # It rides in `stats` so every caller keeps unpacking three values.
                stats["content_type"] = header_value(headers, "Content-Type")
                stats["response_framing"] = header_value(headers, RESPONSE_FRAMING_HEADER) or response_framing(headers)
                content_encoding = header_value(headers, RESPONSE_CONTENT_ENCODING_HEADER)
                stats["content_encoding"] = content_encoding or response_content_encoding(headers)
                return payload, elapsed, stats
            raw = payload.decode("utf-8", "replace")
            # ONE call, with the redactor inside. `classify_export_error` classifies on the raw text
            # -- redaction is handed the human-chosen PAT NAME, and a short one mangles `401002` into
            # something read as a permanent credential failure rather than the recoverable session
            # loss it is -- while building every reported detail from the redacted copy. The previous
            # shape called it twice and threw away the raw call's detail, which was safe only by
            # convention: one keystroke (`kind, detail = classify(status, raw)`) reinstated the leak.
            kind, detail = classify_export_error(status, raw, redactor=self._redact_response)
            if kind == "session_lost" and reauths < MAX_REAUTH_PER_VIEW and attempt < policy.max_attempts:
                # Re-auth is a SEPARATE recovery path from transient retry, and is deliberately NOT
                # gated by the admission deadline. It is bounded instead by MAX_REAUTH_PER_VIEW (and
                # sign_in's own max_attempts), because abandoning a view mid-re-auth after a
                # recoverable session loss throws away estate-capture progress for no gain. Since the
                # budget is a retry-admission deadline and not a hard wall-clock cap (see RetryPolicy),
                # a sign_in that blocks can push this view past the deadline -- consistent, not a
                # violation. The very next iteration's transient check charges any elapsed re-auth
                # time against the deadline, so a slow re-auth still curtails FURTHER transient retries.
                #
                # ⚠️ `attempt < policy.max_attempts` is the round-1 finding-3 fix, and it is a fix
                # rather than a tightening: re-authenticating on the FINAL attempt `continue`s into an
                # iteration the range does not contain, so the new token is never used by this export.
                # Measured on a one-attempt salvage leg -- one render request plus a full `sign_in`
                # (which runs on the SESSION policy, so several more request timeouts) and then the
                # export failed anyway. Unbounded work in service of nothing, and the reason the
                # "at most one timeout" salvage bound did not hold.
                reauths += 1
                retries.append("session_lost")
                if self._reauthenticate_if_current(generation):
                    count = self._increment_reauth_count()
                    LOG.debug("session lost (401002); re-authenticating (%d)", count)
                else:
                    LOG.debug("session lost (401002); reusing a token refreshed by another worker")
                continue
            if kind == "session_lost" and attempt >= policy.max_attempts:
                raise ExportFailed(
                    f"GET {path} -> HTTP {status}",
                    kind,
                    f"the session was lost on attempt {attempt} of {policy.max_attempts}, the last this "
                    f"policy allows, so re-authenticating could not have been used by this export and "
                    f"was skipped. The next export re-authenticates on its own first attempt.",
                )

            if kind == "transient" and attempt < policy.max_attempts and time.monotonic() < deadline:
                retry_after_delay = parsed_retry_after if retry_after_parsed else self._retry_after_delay(headers)
                delay = retry_after_delay if retry_after_delay is not None else backoff_delay(attempt)
                if time.monotonic() + delay > deadline:
                    raise ExportFailed(f"GET {path} -> retry budget exhausted", "transient", detail)
                self._increment_retry_count()
                retries.append(detail[:80])
                LOG.warning("  transient (%s); retry %d/%d in %.1fs", detail[:60], attempt, policy.max_attempts, delay)
                if not shared_retry_wait:
                    time.sleep(delay)
                continue

            raise ExportFailed(
                f"GET {path} -> HTTP {status}",
                kind,
                detail or redacted_note(payload, self._redact_response, limit=200),
            )
        raise ExportFailed(f"GET {path} -> exhausted {policy.max_attempts} attempts", "transient", "")


def list_views(session: TableauSession) -> list[dict[str, Any]]:
    """Every view on the site, with the identity fields the oracle needs to bind results back."""
    return Inventory(session.get_json, f"/sites/{session.site_id}/views", "views", "view").read()


def artifact_stem(view_luid: str) -> str:
    """The ONLY way an artifact filename is built, and it takes a LUID and nothing else.

    ⚠️ This is a **closed allowlist**, and it replaces ``safe_slug(view["name"])`` -- deleted rather
    than fixed. The name is response data: a reflected session token arriving as a view NAME was
    slugged and truncated into ``data/<60-char-token-prefix>__<luid>.csv``, and because the truncated
    prefix is no longer the literal the redactor searches for, no downstream scrub could recognise it.
    Redacting before slugging would have fixed that one site; six review rounds say the next site is
    the problem, not this one.

    So nothing is screened here. A filename is composed of a value whose shape we can VERIFY -- a
    Tableau LUID is a UUID, checkable in full, and cannot contain a credential -- plus our own
    constants. A response-derived string cannot reach a path because there is no longer any code that
    puts one there.

    The cost is real and is the right trade: ``_oracle/data/`` now lists LUIDs rather than view names.
    The manifest still maps ``view_name`` -> ``path`` for every view, so the readable index moved one
    file over instead of disappearing.
    """
    if not _LUID_RE.match(view_luid or ""):
        raise ValueError(
            f"refusing to build an artifact path from a non-LUID view identifier ({len(view_luid or '')} chars)"
        )
    return view_luid.lower()


def capture_view(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    session: TableauSession,
    view: dict[str, Any],
    out_dir: Path,
    wants: frozenset[str] = frozenset(),
    api_overrides: dict[str, str] | None = None,
    max_age: int = DEFAULT_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    """Capture one view's data plus every requested render, keyed by view LUID.

    ``wants`` is a set drawn from ``_RENDER_ROUTES`` ("png", "svg", "pdf") rather than a boolean per
    format: three parallel booleans made the call site unreadable at the third one, and every new
    route would have added another positional flag that some caller forgets to pass.

    ``api_overrides`` maps a kind to the api-version that tier was PROVED to answer at. The capability
    probe can recover a tier by re-probing at its documented floor, and a capture that ignores that
    version fetches at the configured one and fails on a tier the manifest already promised.
    """
    max_age = validate_max_age(max_age)
    view_luid = view["id"]
    record = _base_view_record(view, max_age)
    try:
        stem = artifact_stem(view_luid)
    except ValueError as exc:
        # A view whose identifier is not a LUID is not one we will invent a filename for. Every other
        # candidate string on this record came out of a Tableau response.
        record["data"] = {
            "status": "failed",
            "error": str(exc),
            "detail": "unusable view identifier",
            "max_age_minutes": max_age,
        }
        return record
    if session.reflected_credential(stem.encode("utf-8")):
        # Closes the ONE residual the LUID allowlist leaves: a credential that is itself UUID-shaped
        # AND returned as a view id. Measured against the live site, none of ours is close -- the PAT
        # secret, PAT name and session token are 57/20/92 characters and none is hex-and-dash-only --
        # so this is belt and braces. It is worth the two lines because it turns "no credential we
        # happen to hold can pass the allowlist" into "no credential can", which is the difference
        # between a claim that is true today and one that is true by construction.
        record["data"] = {
            "status": CREDENTIAL_REFLECTED,
            "error": "the view identifier IS one of our own credentials",
            "detail": "refusing to build an artifact path from it; investigate what is reflecting request data",
            "max_age_minutes": max_age,
        }
        return record

    record["data"] = _capture_data(session, view_luid, out_dir, stem, max_age=max_age)
    _capture_renders(
        session,
        record,
        wants,
        _RenderTargets(out_dir, stem, api_overrides or {}, max_age=max_age),
    )
    return record


def _base_view_record(view: dict[str, Any], max_age: int) -> dict[str, Any]:
    """The manifest identity fields for one Tableau view, without deciding which legs to attempt."""
    workbook = view.get("workbook", {}) or {}
    return {
        "view_luid": view["id"],
        "view_name": view.get("name"),
        "view_url_name": view.get("viewUrlName"),
        "content_url": view.get("contentUrl"),
        "workbook_luid": workbook.get("id"),
        "project": (view.get("project") or {}).get("name"),
        "updated_at": view.get("updatedAt"),
        # `dashboard` / `worksheet` / `unknown` (#402). REST cannot tell these apart, so this is
        # joined from the Metadata API BY LUID and stamped onto the view upstream. `unknown` is a
        # real, expected value - an older server or a disabled Metadata API produces it - and a
        # consumer must treat it as "cannot establish", never as either type.
        "view_type": view.get(tableau_view_types.VIEW_TYPE_KEY, tableau_view_types.UNKNOWN),
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "max_age_minutes": max_age,
    }


def capture_recovery_view(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    session: TableauSession,
    view: dict[str, Any],
    out_dir: Path,
    legs: frozenset[str],
    api_overrides: dict[str, str] | None = None,
    max_age: int = DEFAULT_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    """Capture only the legs selected for a visual-only run or grouped recovery."""
    max_age = validate_max_age(max_age)
    view_luid = view["id"]
    record = _base_view_record(view, max_age)
    try:
        stem = artifact_stem(view_luid)
    except ValueError as exc:
        for leg in legs:
            record[leg] = {
                "status": "failed",
                "error": str(exc),
                "detail": "unusable view identifier",
                "max_age_minutes": max_age,
            }
        return record
    if session.reflected_credential(stem.encode("utf-8")):
        for leg in legs:
            record[leg] = {
                "status": CREDENTIAL_REFLECTED,
                "error": "the view identifier IS one of our own credentials",
                "detail": "refusing to build an artifact path from it; investigate what is reflecting request data",
                "max_age_minutes": max_age,
            }
        return record
    if "data" in legs:
        record["data"] = _capture_data(session, view_luid, out_dir, stem, max_age=max_age)
    render_kinds = frozenset(LEG_TO_KIND[leg] for leg in legs if leg != "data")
    if render_kinds:
        _capture_renders(
            session,
            record,
            render_kinds,
            _RenderTargets(out_dir, stem, api_overrides or {}, max_age=max_age),
        )
    for leg, kind in LEG_TO_KIND.items():
        if leg in record:
            record[leg]["rest_api_version"] = (api_overrides or {}).get(kind, session.version)
    return record


@dataclass(frozen=True)
class _RenderTargets:
    """Where a view's renders are written, and at which api-version each tier was proved to answer.

    Three values that only ever travel together, bundled so ``_capture_renders`` keeps a signature a
    reader can hold: the output root, the LUID-derived filename stem, and the per-kind api override.
    """

    out_dir: Path
    stem: str
    api_overrides: dict[str, str]
    max_age: int = DEFAULT_MAX_AGE_MINUTES


def _capture_renders(
    session: TableauSession, record: dict[str, Any], wants: frozenset[str], targets: _RenderTargets
) -> None:
    """Attempt every REQUESTED render, and record a status for every one that is not attempted.

    ⚠️ **A failed ``/data`` no longer skips the renders** (#423). They are different endpoints, and a
    field capture proved the two can disagree: "Daily Monitoring" failed ``/data`` twice with
    ``HTTP 0 / TimeoutError: read operation timed out`` and never had its image attempted, then on a
    third batch produced BOTH -- 905,098 bytes of PNG. Its neighbour "Availability Summary by Tail"
    failed the same way three times across two days and therefore has no ``image`` key in any record
    at all. That is the expensive half: with no reference render, an equivalent visual-fidelity defect
    on that page is not merely unverified, it is **unfalsifiable**.

    Three things bound the cost, because a view whose ``/data`` is slow may well be slow to render too:

    * a salvage render gets **one attempt and no retry budget** (``RetryPolicy(max_attempts=1,
      budget_sec=0)``). Its job is to establish whether an image EXISTS, and re-asking a view that
      just spent a full budget failing is the same slow question again. The budget is per-leg, and
      the salvage leg's is zero -- the data leg's own behaviour is unchanged.
    * the first salvage leg that fails **for a reason the view controls** stops the remaining ones,
      recorded ``not_attempted``. All render routes come from the same VizQL render (measured:
      ``image``, ``image?format=svg``, ``pdf`` and ``data`` fail identically on ``data sources not
      connected``). ``unsupported_api_version`` and ``format_mismatch`` do NOT stop them: both are
      configuration faults answered instantly, not evidence the view is unwell.
    * ⚠️ **one deadline SHARED by every salvage leg** (:data:`SALVAGE_BUDGET_MULTIPLIER`), enforced
      twice over. The rules above bound *attempts*, not wall clock: three ``format_mismatch`` legs
      were each attempted with no cross-leg limit, **539.7 s against a stated 180 s bound**. A leg is
      now ADMITTED only while a whole request timeout still remains, AND carries that same instant
      into the transport as an **end-to-end deadline** covering the whole request -- because admission
      alone bounds nothing when one request is unbounded, and it is: a per-request timeout bounds one
      socket OPERATION, so neither a trickling body (**HTTP 200 after 0.479 s** on a 0.1 s timeout)
      nor trickling HEADERS (**1.378 s** against a 0.15 s deadline) ever trip it.

    So salvage costs at most ``SALVAGE_BUDGET_MULTIPLIER x`` the request timeout of admission plus a
    small settling margin, whatever the tier count -- one timeout in practice, since reaching the
    second admission needs the first leg to fail almost instantly. ⚠️ **What is ENFORCED is the
    admission budget; the transport deadline is hardening on top of it, not a wall-clock guarantee.**
    Everything from the first live socket onward is watchdogged; everything BEFORE it is not. That is
    name resolution *and* -- measured in round 5, and not the same thing -- ``socket.create_connection``
    walking every resolved address with the full timeout applied to each, **0.177s against a 0.110s
    ceiling with the timer not yet armed**. See :func:`tableau_http._request`'s phase table, which is
    the one place this is stated per phase.

    ⚠️ **FIVE earlier statements of this bound were wrong, differently, and all five are worth
    keeping.** A flat "one timeout" ignored that nothing capped the legs collectively and that a
    ``session_lost`` on a one-attempt leg triggered a full ``sign_in`` on the SESSION policy (now
    refused on the final attempt -- see :meth:`TableauSession.export`). A "hard 2x" rested on a
    ``urllib`` property that does not hold -- and the virtual-clock tests that "proved" it modelled
    every request as bounded by its nominal timeout, so the instrument shared the defect with the
    thing it measured and structurally could not fail. Then ``admission + one socket timeout`` was
    still wrong, because the deadline covered only the BODY: every real-socket test sent its headers
    instantly and trickled only the body, so the fixture could not reach the phase that was unbound.
    Then the watchdog was armed **after** the connection sequence, so a proxy trickling its
    ``CONNECT`` response ran for **1.241s against a 0.20s ceiling** with the timer not yet started --
    and no fixture tunnelled or negotiated TLS, so once again nothing could reach it. Then "DNS is
    the only residual" hid address iteration behind it, and every fixture connected to ONE localhost
    address so none could observe an all-address failure.

    ⚠️ **Five rounds, five findings, each one the phase immediately BEFORE wherever the watchdog was
    then armed. That is not five defects; it is one wrong shape of claim.** Guarding points in a
    connection sequence nobody can enumerate by reading will keep losing to the next point. The claim
    is therefore stated as what is enforced -- admission, plus a watchdog from the first live socket
    -- and the residual is pinned by an executable test rather than a sentence, because the sentence
    has now been wrong four times. The question that found every one of them is still the one to ask
    of any bound here: **what can the control not see?**

    ⚠️ ``source_credential`` and ``credential_reflected`` skip the renders ENTIRELY, and the skipped
    legs inherit the data leg's status rather than a failure of their own. A credential block is a
    shared root cause no render can get past, and inventing an independent failure for each leg put a
    purely credential-blocked view into ``blocked`` AND ``failed`` at once, where ``failed`` wins and
    the run exits 3 instead of the human-actionable 2 (see ``_render_statuses``). A reflected
    credential is a security refusal: more exports while something is echoing our request data is
    exactly the wrong move.

    ⚠️ Every requested leg gets a key **whichever branch it takes**. An absent leg therefore means
    "not requested" and nothing else -- before this, absent meant that OR "never attempted", and a
    view with no establishable image was indistinguishable from a data-only capture.
    """
    # Without a data attempt, renders get the normal retry policy, not salvage.
    data_status = (record.get("data") or {}).get("status", "ok")
    if not wants:
        return
    max_age = validate_max_age(targets.max_age)
    if data_status in _SHARED_ROOT_CAUSE:
        for kind in _RENDER_ROUTES:
            if kind in wants:
                record[_LEG_OF[kind]] = {
                    "status": data_status,
                    "attempted": False,
                    "reason": (
                        "the data leg was blocked at the source, and every render route comes from "
                        "the same VizQL render, so no render could have succeeded"
                    ),
                    "max_age_minutes": max_age,
                }
        return
    salvage = data_status != "ok"
    timeout = float(getattr(session, "timeout_sec", REST_TIMEOUT_SEC))
    deadline = time.monotonic() + SALVAGE_BUDGET_MULTIPLIER * timeout
    blocked_by = ""
    for kind in _RENDER_ROUTES:
        if kind not in wants:
            continue
        leg = _LEG_OF[kind]
        refusal = blocked_by or (_salvage_exhausted(deadline, timeout) if salvage else "")
        if refusal:
            record[leg] = {
                "status": NOT_ATTEMPTED,
                "attempted": False,
                "reason": refusal,
                "max_age_minutes": max_age,
            }
            continue
        record[leg] = _capture_render(
            session,
            record["view_luid"],
            targets.out_dir / "images" / f"{targets.stem}.{_RENDER_EXTENSIONS[kind]}",
            kind,
            _RenderOptions(
                targets.api_overrides.get(kind),
                SALVAGE_RETRY if salvage else None,
                deadline if salvage else None,
                max_age=max_age,
            ),
        )
        if salvage and record[leg]["status"] in _VIEW_HEALTH_FAILURES:
            blocked_by = (
                f"the {leg} render came from the same VizQL render and failed, so this tier was not asked for as well"
            )


def _salvage_exhausted(deadline: float, timeout: float) -> str:
    """``""`` while a whole request timeout still fits inside the shared salvage budget, else why not.

    ⚠️ The admission test is ``remaining >= timeout``, not ``now < deadline``, and that difference is
    what makes the bound HARD rather than advisory. Admitting a leg merely because the deadline has
    not passed lets a request start at ``deadline - epsilon`` and then block for a whole timeout, so
    the real ceiling would be budget + timeout and would creep with every tier added. Requiring a
    whole timeout to remain means the budget is never exceeded by more than the rounding on one
    ``monotonic()`` read.

    This is the OPPOSITE choice from ``RetryPolicy.budget_sec``, which is documented as an *admission*
    deadline that an in-flight attempt may legitimately overrun. That is right for retries of one
    request, where abandoning a nearly-finished recovery wastes what it already spent; it is wrong
    here, because the whole point of the salvage budget is a ceiling a caller can state.
    """
    remaining = deadline - time.monotonic()
    if remaining >= timeout:
        return ""
    return (
        f"the shared salvage budget ({SALVAGE_BUDGET_MULTIPLIER:.0f}x the {timeout:.0f}s request "
        f"timeout) has {max(remaining, 0.0):.0f}s left, which cannot fit another whole request. The "
        f"data leg already failed, so this tier was not attempted rather than letting one slow view "
        f"cost a timeout per tier."
    )


def _capture_data(  # pylint: disable=too-many-locals
    session: TableauSession,
    view_luid: str,
    out_dir: Path,
    stem: str,
    max_age: int = DEFAULT_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    """The numeric oracle for one view: Tableau's own aggregated, display-formatted values.

    ⚠️ **An HTTP 200 is not evidence until the body is certified as CSV** (:func:`certify_csv`): a
    refusal is ``format_mismatch``, with nothing written and no shape recorded. An uncertified but
    successful body keeps ``ok`` and its bytes, written to ``unassessable/<stem>.bin`` under
    :data:`RETAINED_PATH_KEY` -- never ``data/<stem>.csv``, never under ``path``, so no numeric
    consumer can read it as evidence. Why it is structural, not another flag:
    :func:`tableau_oracle_manifest.withhold_uncertified_evidence`.
    """
    max_age = validate_max_age(max_age)
    try:
        payload, elapsed, stats = session.export(f"/sites/{session.site_id}/views/{view_luid}/data?maxAge={max_age}")
    except ExportFailed as exc:
        return {"status": exc.kind, "error": str(exc), "detail": exc.detail, "max_age_minutes": max_age}
    framing = stats.get("response_framing")
    content_encoding = stats.get("content_encoding")
    content_type = stats.pop("content_type", None)
    if content_encoding == CONTENT_ENCODING_UNSUPPORTED:
        certification = CSV_TRANSPORT_UNSUPPORTED_CONTENT_ENCODING
    elif framing not in {FRAMING_CHUNKED, FRAMING_CONTENT_LENGTH}:
        certification = str(framing)
    else:
        certification = certify_csv(payload, content_type)
    if certification in CSV_REFUSALS:
        return {
            "status": "format_mismatch",
            "certification": certification,
            "detail": CSV_REFUSAL_DETAIL[certification],
            "bytes": len(payload),
            "elapsed_sec": round(elapsed, 2),
            "max_age_minutes": max_age,
            **stats,
        }
    path, naming = data_leg_fields(out_dir, stem, certification)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    record = {
        "status": "ok",
        "certification": certification,
        **naming,
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "elapsed_sec": round(elapsed, 2),
        "max_age_minutes": max_age,
        **stats,
    }
    if certification == CSV_CERTIFIED:
        record.update(summarise_csv(payload))
    return record


# Route per tier. `pdf` uses `type=Unspecified`, which sizes the page to the viz instead of a paper
# size -- MEASURED to work and to give `0.75 * declared_px + 72pt` on 52/52 dashboards, but NOT in
# Tableau's documented value list (`A3, A4, A5, B5, Executive, Folio, Ledger, Legal, Letter, Note,
# Quarto, Tabloid`), so it is an observed behaviour, not a contract. `pdf_facts` records the page it
# actually got, so a server that silently ignored the value is visible rather than assumed.
_RENDER_ROUTES = {
    "png": ("image", "?resolution=high"),
    "svg": ("image", "?format=svg"),
    "pdf": ("pdf", "?type=Unspecified"),
}
_RENDER_EXTENSIONS = {"png": "png", "svg": "svg", "pdf": "pdf"}
# The record key each tier is written under. `png` is spelled `image` for historical reasons: it was
# the only render there was, and renaming the key now would orphan every manifest already captured.
_LEG_OF = {"png": "image", "svg": "svg", "pdf": "pdf"}

# A data-leg status for which attempting a render is provably wasted, so the renders are skipped and
# INHERIT this status rather than inventing one. `source_credential` is a shared root cause -- all
# four routes come from the same VizQL render and fail identically on `data sources not connected` --
# and `credential_reflected` is a security refusal, where more exports is the wrong move.
_SHARED_ROOT_CAUSE = frozenset({"source_credential", CREDENTIAL_REFLECTED})

# A render-leg status that says the VIEW could not answer, as opposed to one that says our request
# was misconfigured. Only the former stops the remaining salvage legs: `unsupported_api_version` is a
# version gate refused instantly with a 400, and `format_mismatch` arrived as a 200, so neither is
# evidence that asking the next tier will be slow or futile.
_VIEW_HEALTH_FAILURES = frozenset({"transient", "failed", "session_lost", "source_credential", CREDENTIAL_REFLECTED})


@dataclass(frozen=True)
class _RenderOptions:
    """HOW one render leg is fetched: at which api-version, with how much recovery, until when, and with what maxAge.

    Bundled rather than passed loose because they only ever travel together, and because ``kind``
    -- the WHAT -- must stay a first-class parameter: the redaction gate taints a whole constructed
    object from any tainted field, and folding the (clean) tier name in beside a ``retry`` derived
    from the data leg's status would have marked the tier name response-derived, which it is not.

    ``hard_deadline`` is the SHARED salvage deadline, and it is what turns a bound that was assumed
    into one that is enforced -- see :func:`_capture_renders`.
    """

    api: str | None = None
    retry: RetryPolicy | None = None
    hard_deadline: float | None = None
    max_age: int = DEFAULT_MAX_AGE_MINUTES


def _capture_render(  # pylint: disable=too-many-locals
    session: TableauSession, view_luid: str, path: Path, kind: str, options: _RenderOptions
) -> dict[str, Any]:
    """Fetch one rendered form of a view and describe what was actually obtained.

    All three rungs come from the same VizQL render, so none survives a workbook whose data sources
    are not connected -- measured, ``image``, ``image?format=svg``, ``pdf`` and ``data`` all return the
    same HTTP 400 ``ExportViewException: Error: data sources not connected``. What differs is the
    CEILING and the REACH: PNG is capped at 2x a dashboard's declared size but works back to API 2.5;
    SVG is resolution-independent but needs 3.29; PDF is vector with embedded fonts from API 2.8.

    ``options.api`` is the version this tier was PROVED to answer at, when a floor re-probe recovered
    it. ``options.retry`` narrows the recovery for this leg alone -- :data:`SALVAGE_RETRY` when the
    data leg has already failed, so establishing whether an image exists costs one attempt rather
    than a second full retry budget on a view that has just proved it is slow.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    endpoint, query = _RENDER_ROUTES[kind]
    max_age = validate_max_age(options.max_age)
    sep = "&" if "?" in query else "?"
    query_str = f"{query}{sep}maxAge={max_age}"
    try:
        payload, elapsed, stats = session.export(
            f"/sites/{session.site_id}/views/{view_luid}/{endpoint}{query_str}",
            api=options.api,
            retry=options.retry,
            hard_deadline=options.hard_deadline,
        )
    except ExportFailed as exc:
        record = {
            "status": exc.kind,
            "error": str(exc),
            "detail": exc.detail,
            "max_age_minutes": max_age,
        }
        if kind == "svg" and SVG_VERSION_MARKER in exc.detail:
            # A version gate is a CONFIGURATION fault, not a broken view: retrying cannot fix it and
            # neither can a Tableau-side credential, so say which knob to turn rather than filing it
            # under the generic failure bucket a reader will chase into the data source.
            #
            # ⚠️ WHICH knob is not decidable here, and pretending otherwise is #474: the server's
            # advertised ceiling is a property of the SITE, not of this leg, and nothing in scope at
            # this call carries it. So this records the honest "ceiling not established" form; the
            # RUN knows better and `_stamp_svg_gate` upgrades every one of these before the manifest
            # is serialised. Both strings come from the same classifier, so they cannot disagree.
            record["status"] = SVG_UNSUPPORTED_STATUS
            advice = capability.svg_gate_advice(
                capability.SvgGate(configured=session.version), redactor=session.redact_text
            )
            record["cause"] = advice.cause
            record["remedy"] = advice.remedy
        return record
    # Dropped, not merged, and deliberately not consulted: for a RENDER the payload settles the
    # question by itself (`%PDF-`, the PNG signature, an `<svg>` root). The data leg is the opposite.
    stats.pop("content_type", None)
    # HTTP 200 is not proof the requested format came back. An older server that does not recognise
    # `format=svg` can ignore the unknown parameter and return its default PNG -- and writing those
    # bytes to a `.svg` labelled `vector: true` manufactures exactly the false evidence this capture
    # exists to prevent. Refuse to persist a mislabelled file at all.
    #
    # The redactor is NOT optional here: `why` quotes the response's own leading bytes, and this
    # record is serialised into `oracle-manifest.json`. A reflecting proxy, or a source whose export
    # simply begins with credential-shaped text, put those bytes on disk verbatim while this call
    # passed no redactor at all.
    matches, why = capability.format_matches(kind, payload, None, redactor=session.redact_text)
    if not matches:
        # `why` is FULLY redacted by `format_matches`' chokepoint, and a second `session.redact_text`
        # here was deleted rather than kept as defence in depth: it received only the already
        # TRANSFORMED 16-character fragment, so it could not match a secret that truncation or
        # stripping had already rewritten -- which is precisely how the round-4 leak survived a guard
        # that looked like one. A guard that cannot guard invites the confidence that hid it.
        return {
            "status": "format_mismatch",
            "requested_format": kind,
            "detail": why,
            "bytes": len(payload),
            "elapsed_sec": round(elapsed, 2),
            "max_age_minutes": max_age,
            **stats,
        }
    # ⚠️ And a payload that STARTS like the requested format is not a payload that IS one. A leading
    # signature is 8 bytes of evidence about a file that may be 900 KB short: measured against a
    # loopback server declaring `Content-Length: 1024` and sending only the PNG signature before
    # closing, those 8 bytes reached here, passed `format_matches`, were written to disk, and were
    # recorded `status: ok` with a SHA-256 -- while `render_unestablished` stayed 0. That is the
    # decoupling this whole change exists for, INVERTED: a render leg that fails loudly is the point,
    # and a truncated one credited as evidence is worse than the suppression it replaced, because the
    # entry gate then reports the view as covered.
    #
    # `truncated` is deliberately NOT in `_VIEW_HEALTH_FAILURES`, for the same reason
    # `format_mismatch` is not: it arrived as a 200, so it says nothing about whether the VIEW can
    # render, and the remaining salvage tiers are still worth asking.
    complete, why_incomplete = payload_is_complete(kind, payload)
    if not complete:
        return {
            "status": "truncated",
            "requested_format": kind,
            "detail": why_incomplete,
            "bytes": len(payload),
            "elapsed_sec": round(elapsed, 2),
            "max_age_minutes": max_age,
            **stats,
        }
    path.write_bytes(payload)
    record = {
        "status": "ok",
        "format": kind,
        "path": str(path.relative_to(path.parent.parent)).replace("\\", "/"),
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "elapsed_sec": round(elapsed, 2),
        "max_age_minutes": max_age,
        **stats,
    }
    if kind == "svg":
        record.update(svg_facts(payload))
        record["vector"] = True
    elif kind == "pdf":
        record.update(pdf_facts(payload))
    else:
        record["vector"] = False
        dimensions = png_dimensions(payload)
        if dimensions:
            record["dimensions_px"] = dimensions
    return record


def _arg_max_age(val: str) -> int:
    try:
        parsed = int(val)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--max-age must be an integer >= 1, got {val!r}") from exc
    try:
        return validate_max_age(parsed)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _arg_workers(val: str) -> int:
    try:
        parsed = int(val)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--workers must be an integer from {MIN_WORKERS} through {MAX_WORKERS}, got {val!r}"
        ) from exc
    if not MIN_WORKERS <= parsed <= MAX_WORKERS:
        raise argparse.ArgumentTypeError(f"--workers must be from {MIN_WORKERS} through {MAX_WORKERS}, got {parsed}")
    return parsed


@dataclass(frozen=True)
class _CaptureContext:
    """Immutable inputs shared by serial and parallel per-view capture."""

    session: TableauSession
    out_dir: Path
    wants: frozenset[str]
    api_overrides: dict[str, str]
    max_age: int
    selected_legs: dict[str, frozenset[str]] | None = None

    def capture(self, view: dict[str, Any]) -> dict[str, Any]:
        """Capture one view without changing capture_view's per-leg ordering or semantics."""
        if self.selected_legs is not None:
            return capture_recovery_view(
                self.session,
                view,
                self.out_dir,
                self.selected_legs[view["id"]],
                self.api_overrides,
                max_age=self.max_age,
            )
        return capture_view(
            self.session,
            view,
            self.out_dir,
            self.wants,
            self.api_overrides,
            max_age=self.max_age,
        )


def _selected_output_identities(view: dict[str, Any]) -> tuple[str | None, str | None]:
    """Raw selected LUID identity plus the derived artifact stem, without exposing either."""
    view_luid = view.get("id")
    if not isinstance(view_luid, str):
        return None, None
    selected_identity = view_luid.casefold()
    try:
        output_identity = artifact_stem(view_luid)
    except ValueError:
        output_identity = None
    return selected_identity, output_identity


def _ensure_unique_output_identities(views: list[dict[str, Any]]) -> None:
    """Reject duplicate selected and derived identities before capture requests or artifact writes."""
    identities = tuple(_selected_output_identities(view) for view in views)
    selected = tuple(identity[0] for identity in identities if identity[0] is not None)
    outputs = tuple(identity[1] for identity in identities if identity[1] is not None)
    if len(selected) != len(set(selected)):
        raise RuntimeError("duplicate selected view LUIDs; refusing before artifact writes")
    if len(outputs) != len(set(outputs)):
        raise RuntimeError("duplicate derived output identities; refusing before artifact writes")


def _capture_worker(
    context: _CaptureContext,
    tasks: Queue[tuple[int, dict[str, Any]]],
    results: Queue[tuple[int, dict[str, Any], threading.Event | None]],
    failure: threading.Event,
    result_lock: threading.Lock,
) -> None:
    """Pull selected views until the queue is empty or another worker reports an unexpected failure."""
    while True:
        with result_lock:
            if failure.is_set():
                return
        try:
            index, view = tasks.get_nowait()
        except Empty:
            return
        with result_lock:
            if failure.is_set():
                return
        try:
            record = context.capture(view)
        except BaseException as exc:
            with result_lock:
                if not failure.is_set():
                    failure.set()
                    results.put((-1, {"_exception": exc}, None))
            raise
        ack = threading.Event()
        with result_lock:
            if failure.is_set():
                return
            results.put((index, record, ack))
        while not ack.wait(0.05):
            if failure.is_set():
                return


def _capture_selected_views(  # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
    session: TableauSession,
    views: list[dict[str, Any]],
    *,
    out_dir: Path,
    wants: frozenset[str],
    api_overrides: dict[str, str],
    max_age: int,
    workers: int,
    selected_legs: dict[str, frozenset[str]] | None = None,
) -> Generator[dict[str, Any], None, None]:
    """Yield completion-order progress; callers sort final records if selected-order output matters."""
    if not MIN_WORKERS <= workers <= MAX_WORKERS:
        raise ValueError(f"workers must be from {MIN_WORKERS} through {MAX_WORKERS}, got {workers}")
    context = _CaptureContext(session, out_dir, wants, api_overrides, max_age, selected_legs)
    if not views:
        return
    if workers == 1:
        for view in views:
            yield context.capture(view)
        return

    tasks: Queue[tuple[int, dict[str, Any]]] = Queue()
    for task in enumerate(views):
        tasks.put(task)
    results: Queue[tuple[int, dict[str, Any], threading.Event | None]] = Queue()
    failure = threading.Event()
    result_lock = threading.Lock()

    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tableau-oracle")
    worker_futures: tuple[Future[None], ...] = ()
    completed_normally = False
    try:
        for _ in range(min(workers, len(views))):
            worker_futures = (
                *worker_futures,
                executor.submit(_capture_worker, context, tasks, results, failure, result_lock),
            )
        for _ in views:
            _index, record, ack = results.get()
            if "_exception" in record:
                raise record["_exception"]
            try:
                yield record
            except BaseException:
                failure.set()
                if ack is not None:
                    ack.set()
                raise
            if ack is not None:
                ack.set()
        for future in worker_futures:
            future.result()
        completed_normally = True
    finally:
        if not completed_normally:
            failure.set()
            for future in worker_futures:
                future.cancel()
        executor.shutdown(wait=True, cancel_futures=not completed_normally)


def build_parser() -> argparse.ArgumentParser:
    """CLI surface."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path, help="output directory (should be git-ignored)")
    parser.add_argument(
        "--run",
        type=Path,
        help="absolute allocated _runs/<NNN>-<slug> directory required by --retry-failed-from recovery",
    )
    parser.add_argument(
        "--retry-failed-from",
        action="append",
        type=Path,
        default=[],
        metavar="GROUPED-MANIFEST-OR-REFERENCE-DIR",
        help=(
            "recover only retry-eligible failed legs from completed grouped workbook oracle manifests "
            "(schema tableau-oracle-workbook/1). Repeatable; output is a new ordinary capture batch "
            "containing only attempted legs"
        ),
    )
    parser.add_argument("--env", type=Path, default=Path(".env"), help="git-ignored KEY=VALUE credentials file")
    parser.add_argument(
        "--workbook",
        action="append",
        default=None,
        help=(
            "published Tableau workbook caption filter; exact, case-insensitive match, not the migration slug "
            "(repeatable)"
        ),
    )
    parser.add_argument(
        "--workbook-id",
        action="append",
        default=None,
        help="exact published workbook LUID filter (repeatable; never matched as a caption)",
    )
    images = parser.add_mutually_exclusive_group()
    images.add_argument("--images", action="store_true", help="also capture /image?resolution=high per view")
    images.add_argument(
        "--images-only",
        action="store_true",
        help="capture high-resolution PNGs and any other requested renders without exporting view data (CSV)",
    )
    parser.add_argument(
        "--svg",
        action="store_true",
        help=(
            f"also capture /image?format=svg per view -- resolution-independent, and its <text> "
            f"elements carry the dashboard's literal labels. Requires REST API >= "
            f"{SVG_MIN_API_VERSION} ON THE SERVER (Cloud June 2026 / Server 2026.2) as well as in "
            f"TABLEAU_REST_API_VERSION: an on-prem site below that floor cannot export SVG at any "
            f"client setting, and this run says so rather than naming an .env knob that cannot help"
        ),
    )
    parser.add_argument(
        "--pdf",
        action="store_true",
        help="also capture /pdf?type=Unspecified per view -- vector with EMBEDDED fonts, and available "
        "back to REST API 2.8 (Tableau Server 10.5), so it is the portable choice for on-prem sites",
    )
    parser.add_argument(
        "--reference-best",
        action="store_true",
        help="PROBE the site and capture the best render tier it actually supports (svg > pdf > "
        "png_high), instead of assuming one from a version string. Records the tier and why in the "
        "manifest. Combines with the explicit flags above, which are always honoured as well",
    )
    parser.add_argument("--limit", type=int, default=0, help="stop after N views (0 = all)")
    parser.add_argument(
        "--workers",
        type=_arg_workers,
        default=DEFAULT_WORKERS,
        metavar="N",
        help=(
            f"selected-view capture workers (default {DEFAULT_WORKERS}, maximum {MAX_WORKERS}). "
            "One process and one PAT session are shared; each view keeps data and render legs serial"
        ),
    )
    parser.add_argument(
        "--max-age",
        type=_arg_max_age,
        default=DEFAULT_MAX_AGE_MINUTES,
        metavar="MIN",
        help=(
            f"maximum cache age in minutes for Tableau server-side query cache (default {DEFAULT_MAX_AGE_MINUTES}, "
            f"minimum 1). Passed as maxAge=<MIN> on /data, /image, and /pdf requests to ensure the captured baseline "
            f"reflects fresh server computations rather than a stale cache."
        ),
    )
    parser.add_argument(
        "--rest-timeout",
        type=float,
        default=REST_TIMEOUT_SEC,
        metavar="SEC",
        help=(
            f"per-request socket timeout in seconds (default {REST_TIMEOUT_SEC}). Raise it for a view "
            f"whose export genuinely cannot finish in time -- the signature is 'HTTP 0' with "
            f"'TimeoutError: read operation timed out', repeatable across runs. WARNING: --retry-budget "
            f"tracks this by default (2x), and it MUST: the budget is charged from BEFORE attempt 1, "
            f"so a budget left at {DEFAULT_RETRY_BUDGET_SEC:.0f}s while this rises above "
            f"{DEFAULT_RETRY_BUDGET_SEC:.0f}s is already spent when the first timeout returns and "
            f"grants ZERO retries -- at any --max-attempts"
        ),
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=DEFAULT_MAX_ATTEMPTS,
        help=f"attempts per export before giving up (default {DEFAULT_MAX_ATTEMPTS})",
    )
    parser.add_argument(
        "--retry-budget",
        type=float,
        default=None,
        metavar="SEC",
        help=(
            f"seconds to admit retries for ONE export -- a deadline for admitting the NEXT retry, "
            f"charged from before attempt 1, NOT a hard wall-clock cap (default: 2x --rest-timeout, "
            f"so {DEFAULT_RETRY_BUDGET_SEC:.0f}s unless you raise the timeout). WARNING: Two consequences "
            f"operators are surprised by, both by design: at or below ONE request timeout a failure "
            f"that blocks for the full timeout cannot be retried at all, and even at 2x only ONE such "
            f"failure fits -- a second exhausts the budget, so the run gives up well short of "
            f"--max-attempts. Faster transient failures still retry until it is spent. A shared "
            f"Retry-After admission wait caused by another view is excluded; this view's own request "
            f"time and backoff are still charged"
        ),
    )
    return parser


def select_views(
    session: TableauSession, workbooks: list[str] | None, limit: int, workbook_ids: list[str] | None = None
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Resolve the views to capture, plus a workbook-LUID -> name index for the manifest."""
    views = list_views(session)
    inventory = Inventory(session.get_json, f"/sites/{session.site_id}/workbooks", "workbooks", "workbook")
    names = {wb["id"]: wb["name"] for wb in inventory.read()}
    for view in views:
        workbook = view.get("workbook")
        luid = workbook.get("id") if isinstance(workbook, dict) else None
        if not isinstance(luid, str) or luid not in names:
            raise ValueError("view inventory cannot be matched to the workbook inventory")
    if workbook_ids:
        missing = [luid for luid in dict.fromkeys(workbook_ids) if luid not in names]
        if missing:
            raise ValueError("unknown --workbook-id LUID(s); refusing caption fallback")
        wanted_ids = set(workbook_ids)
        views = [v for v in views if v["workbook"]["id"] in wanted_ids]
    if workbooks:
        wanted = {w.lower() for w in workbooks}
        views = [v for v in views if names[v["workbook"]["id"]].lower() in wanted]
    if limit:
        views = views[:limit]
    return views, names


def _advertised_ceiling(session, env: dict[str, str], capability_report: dict[str, Any] | None, wants: set[str]):
    """The site's ADVERTISED REST ceiling -- the number that decides WHY a refused SVG was refused.

    ``--reference-best`` already has it: its probe report carries the same ``/serverinfo`` answer. A
    plain ``--svg`` run had NOTHING, so the only honest verdict available to it was "cause not
    established" (#474). This closes that, and the call is free rather than merely cheap:
    ``/serverinfo`` is unauthenticated and costs no metered export call. It also fails soft, so a site
    that will not answer leaves the run exactly where it was -- reporting the cause as unestablished
    rather than guessing at one.

    Not asked for at all when no SVG was requested: free is not weightless, and no other leg has a
    version floor a customer can miss.
    """
    server = (capability_report or {}).get("server")
    if server is not None or "svg" not in wants:
        return server
    return capability.server_info(env["TABLEAU_SERVER_URL"], redactor=session.redact_text)


@dataclass(frozen=True)
class _RecoveryPlan:
    """The closed set of failed legs recovery is allowed to attempt."""

    views: list[dict[str, Any]]
    legs: dict[str, frozenset[str]]
    wants: set[str]
    api_overrides: dict[str, str]
    max_age: int
    metadata: dict[str, Any]


def _read_run_manifest(run_dir: Path) -> dict[str, Any]:
    path = check_recovery_path(run_dir / "run.json")
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise OracleRecoveryRefusal("--run run.json is not a regular file")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        raise OracleRecoveryRefusal("--run does not have a readable run.json; inspect the selected run") from None
    check = check_run_location(payload, run_dir)
    if check.state != RUN_LOCATION_INTACT:
        raise OracleRecoveryRefusal("--run is not an intact allocated run; inspect its run.json location fields")
    return payload


def _same_or_beneath(child: Path, parent: Path) -> bool:
    try:
        child.absolute().relative_to(parent.absolute())
    except ValueError:
        return False
    return True


def _validate_recovery_paths(run_dir: Path, out_dir: Path, sources: list[Path]) -> None:
    for path in (run_dir, out_dir, *sources):
        require_local_recovery_path(path)
    if not run_dir.is_absolute():
        raise OracleRecoveryRefusal("--run is required in recovery and must be an absolute path")
    check_recovery_path(run_dir)
    resolved_out = check_recovery_path(out_dir)
    source_roots = [
        check_recovery_path(path).parent if path.name == _MANIFEST_NAME else check_recovery_path(path)
        for path in sources
    ]
    _read_run_manifest(run_dir)
    if resolved_out == run_dir.absolute() or not _same_or_beneath(resolved_out, run_dir):
        raise OracleRecoveryRefusal("--out must be below the selected --run")
    if resolved_out in source_roots or any(
        root in resolved_out.parents or resolved_out in root.parents for root in source_roots
    ):
        raise OracleRecoveryRefusal("--out must be distinct from every grouped evidence directory")
    try:
        if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
            raise OracleRecoveryRefusal("--out already exists and is not empty; recovery never deletes evidence")
    except OSError:
        raise OracleRecoveryRefusal("--out cannot be inspected; recovery never replaces existing evidence") from None


def _source_matches_env(source: RecoverySource, env: dict[str, str]) -> bool:
    manifest = source.manifest
    return (
        str(manifest["server"]).strip().rstrip("/").casefold()
        == env["TABLEAU_SERVER_URL"].strip().rstrip("/").casefold()
        and str(manifest["site"]).strip().casefold() == env["TABLEAU_SITE"].strip().casefold()
    )


def _eligible_legs(source: RecoverySource, view: dict[str, Any]) -> frozenset[str]:
    requested = source.manifest["requested_renders"]
    selected: set[str] = set()
    for leg, kind in LEG_TO_KIND.items():
        entry = view.get(leg)
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status not in RECOVERY_ELIGIBLE_STATUSES:
            continue
        if leg == "data" and status == "truncated":
            continue
        if leg != "data" and kind not in requested:
            raise OracleRecoveryRefusal(
                "a retry-eligible render has no recorded request intent; inspect requested_renders and re-merge"
            )
        selected.add(leg)
    return frozenset(selected)


def _recovery_api_overrides(
    sources: list[RecoverySource], selected: dict[str, frozenset[str]], configured: str
) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for source in sources:
        for view in source.manifest["views"]:
            for leg in selected.get(view["view_luid"], frozenset()):
                api = view[leg].get("rest_api_version")
                if not api:
                    raise OracleRecoveryRefusal(
                        "selected leg REST API policy is unestablished; re-merge the original capture batches"
                    )
                api = api.strip()
                if leg == "data":
                    if api != configured:
                        raise OracleRecoveryRefusal(
                            "selected data leg API differs from trusted configuration; restore its recorded API"
                        )
                elif overrides.setdefault(LEG_TO_KIND[leg], api) != api:
                    raise OracleRecoveryRefusal("selected legs carry incompatible REST API policies")
    return overrides


def _recovery_targets(sources: list[RecoverySource]) -> tuple[dict[str, frozenset[str]], set[str], int]:
    by_luid: dict[str, frozenset[str]] = {}
    wants: set[str] = set()
    max_ages: set[int] = set()
    for source in sources:
        for view in source.manifest["views"]:
            legs = _eligible_legs(source, view)
            if not legs:
                continue
            for leg in legs:
                max_age = view[leg].get("max_age_minutes")
                if max_age is None:
                    raise OracleRecoveryRefusal(
                        "selected leg max_age_minutes is unestablished; re-merge the original capture batches"
                    )
                max_ages.add(max_age)
            by_luid[view["view_luid"]] = legs
            wants.update(LEG_TO_KIND[leg] for leg in legs if leg != "data")
    if len(max_ages) > 1:
        raise OracleRecoveryRefusal("selected legs carry incompatible max_age_minutes policies")
    return by_luid, wants, next(iter(max_ages), DEFAULT_MAX_AGE_MINUTES)


def _build_recovery_plan(  # pylint: disable=too-many-locals
    session: TableauSession,
    sources: list[RecoverySource],
    targets: tuple[dict[str, frozenset[str]], set[str], int],
    api_overrides: dict[str, str],
) -> _RecoveryPlan:
    legs_by_luid, wants, max_age = targets
    if not legs_by_luid:
        return _RecoveryPlan([], {}, wants, {}, max_age, {"sources": _recovery_source_metadata(sources)})
    views, workbook_names = select_views(session, None, 0)
    by_luid = {view.get("id"): view for view in views if isinstance(view.get("id"), str)}
    selected = []
    problems = 0
    expected = {
        view["view_luid"]: (view["workbook_luid"], view["updated_at"])
        for source in sources
        for view in source.manifest["views"]
        if view["view_luid"] in legs_by_luid
    }
    for luid, (workbook_luid, updated_at) in expected.items():
        current = by_luid.get(luid)
        current_workbook = (current.get("workbook") or {}).get("id") if current else None
        if current is None or current_workbook != workbook_luid or current.get("updatedAt") != updated_at:
            problems += 1
            continue
        selected.append(current)
    if problems:
        raise OracleRecoveryRefusal(
            "recovery target(s) do not match current Tableau metadata by view LUID, workbook LUID and published "
            f"updatedAt; refusing before metered exports ({problems} mismatches). Inspect the selected grouped views."
        )
    _ensure_unique_output_identities(selected)
    metadata = {
        "sources": _recovery_source_metadata(sources),
        "max_age_minutes": max_age,
        "requested_renders": sorted(wants),
        "eligible_views": len(selected),
        "eligible_legs": sum(len(legs_by_luid[view["id"]]) for view in selected),
        "selected_legs_by_view": {view["id"]: sorted(legs_by_luid[view["id"]]) for view in selected},
        "workbook_names": {
            key: value
            for key, value in workbook_names.items()
            if key in {v.get("workbook", {}).get("id") for v in selected}
        },
    }
    return _RecoveryPlan(selected, legs_by_luid, wants, api_overrides, max_age, metadata)


def _recovery_source_metadata(sources: list[RecoverySource]) -> dict[str, Any]:
    return {
        "mode": "retry-failed-from-grouped",
        "inputs": [
            {
                "path": str(source.path),
                "sha256": source.digest,
                "schema": source.manifest.get("schema"),
                "workbook_luid": source.manifest.get("workbook_luid"),
                "view_count": source.manifest.get("view_count"),
            }
            for source in sources
        ],
    }


def _reused_capability(sources: list[RecoverySource]) -> dict[str, Any] | None:
    reports = [
        report
        for source in sources
        if (report := validated_render_capability(source.manifest.get("render_capability"))) is not None
    ]
    if not reports:
        return None
    if any(
        (report.get("selected_tier"), report.get("selected_api_version"), report.get("configured_api_version"))
        != (
            reports[0].get("selected_tier"),
            reports[0].get("selected_api_version"),
            reports[0].get("configured_api_version"),
        )
        for report in reports[1:]
    ):
        return None
    return {
        **reports[0],
        "probe_performed": False,
        "reused_from_grouped": _recovery_source_metadata(sources),
    }


# pylint: disable-next=too-many-locals,too-many-branches,too-many-statements
def main(
    *,
    on_progress: Callable[[int, int], None] | None = None,
    argv: list[str] | None = None,
    reuse: Callable[[list[dict], Path, dict], tuple[list[dict], dict | None]] | None = None,
    confirmed_env: dict[str, str] | None = None,
) -> int:
    """Capture the oracle for every selected view.

    Exit codes: ``0`` all selected views captured, ``1`` partial non-credential failure,
    ``2`` some selected view needs a credential on the Tableau side (actionable only by a human --
    never by a retry), ``3`` total non-credential failure, ``4`` no views selected, ``5`` a reference
    render was required (``--reference-best``) but none was obtained.
    """
    args = build_parser().parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    env = resolve_env(args.env) if confirmed_env is None else confirmed_env
    require(env)
    recovery_sources: list[RecoverySource] = []
    recovery_targets: tuple[dict[str, frozenset[str]], set[str], int] | None = None
    api_overrides: dict[str, str] = {}
    wants: set[str] = set()
    capability_report = None
    recovery_mode = bool(args.retry_failed_from)
    if args.run and not recovery_mode:
        raise OracleRecoveryRefusal("--run is only valid with --retry-failed-from recovery")
    if recovery_mode:
        conflicts = []
        if args.workbook:
            conflicts.append("--workbook")
        if args.workbook_id:
            conflicts.append("--workbook-id")
        if args.limit:
            conflicts.append("--limit")
        for flag, active in (
            ("--images", args.images),
            ("--images-only", args.images_only),
            ("--svg", args.svg),
            ("--pdf", args.pdf),
            ("--reference-best", args.reference_best),
        ):
            if active:
                conflicts.append(flag)
        if conflicts:
            raise OracleRecoveryRefusal("--retry-failed-from conflicts with " + ", ".join(conflicts))
        if args.run is None or not args.run.is_absolute():
            raise OracleRecoveryRefusal("--run is required in recovery and must be an absolute path")
        _validate_recovery_paths(args.run, args.out, args.retry_failed_from)
        recovery_sources = read_recovery_sources(args.retry_failed_from)
        if any(not _source_matches_env(source, env) for source in recovery_sources):
            raise OracleRecoveryRefusal(
                "recovery evidence does not match the configured Tableau server/site; refusing before sign-in or "
                "exports. Inspect the selected grouped manifests."
            )
        recovery_targets = _recovery_targets(recovery_sources)
        api_overrides = _recovery_api_overrides(
            recovery_sources, recovery_targets[0], env.get("TABLEAU_REST_API_VERSION", DEFAULT_REST_API_VERSION)
        )
        preliminary_legs = recovery_targets[0]
        if not preliminary_legs:
            LOG.info(
                "recovery no-work: 0 retry-eligible leg(s) in %d grouped manifest(s); no sign-in, export "
                "or batch created",
                len(recovery_sources),
            )
            return 0
        capability_report = _reused_capability(
            [
                source
                for source in recovery_sources
                if any(view["view_luid"] in preliminary_legs for view in source.manifest["views"])
            ]
        )
    session = TableauSession(
        SiteCredentials(
            base=env["TABLEAU_SERVER_URL"],
            site=env["TABLEAU_SITE"],
            pat_name=env["TABLEAU_PAT_NAME"],
            pat_secret=pat_secret(env),
            version=env.get("TABLEAU_REST_API_VERSION", DEFAULT_REST_API_VERSION),
        ),
        build_retry_policy(args.max_attempts, args.retry_budget, args.rest_timeout),
        timeout_sec=args.rest_timeout,
    )
    try:
        session.sign_in()
        LOG.info("signed in to site %r (api %s)", env["TABLEAU_SITE"], session.version)

        recovery_metadata = None
        if recovery_mode:
            if recovery_targets is None:
                raise RuntimeError("recovery targets were not computed before sign-in")
            plan = _build_recovery_plan(session, recovery_sources, recovery_targets, api_overrides)
            views = plan.views
            workbook_names = {
                (view.get("workbook") or {}).get("id"): (view.get("workbook") or {}).get("name")
                for view in views
                if isinstance(view.get("workbook"), dict)
            }
            wants = plan.wants
            api_overrides = plan.api_overrides
            max_age = plan.max_age
            selected_legs = plan.legs
            recovery_metadata = plan.metadata
        else:
            views, workbook_names = select_views(session, args.workbook, args.limit, args.workbook_id)
            ordinary_max_age = validate_max_age(args.max_age)
            max_age = ordinary_max_age
            selected_legs = None
        _ensure_unique_output_identities(views)
        out_dir: Path = args.out
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = out_dir / _MANIFEST_NAME
        # A failed new run must not leave an older success-shaped manifest beside partial new files.
        manifest_path.unlink(missing_ok=True)
        LOG.info("capturing %d view(s) with %d worker(s) -> %s", len(views), args.workers, out_dir)
        if on_progress:
            on_progress(0, len(views))

        named_records = []
        pending = views
        if not recovery_mode:
            ordinary_wants = {kind for kind, on in (("png", args.images), ("svg", args.svg), ("pdf", args.pdf)) if on}
            ordinary_overrides: dict[str, str] = {}
            if args.reference_best and views:
                if reuse is not None:
                    named_records, capability_report = reuse(views, out_dir, env)
                    retained = {row["view_luid"] for row in named_records}
                    pending = [view for view in views if view["id"] not in retained]
                    if len(pending) + len(named_records) != len(views):
                        raise OracleRecoveryRefusal("Reused views do not match the selected scope")
                    if on_progress and retained:
                        on_progress(len(retained), len(views))
                if capability_report is None:
                    capability_report = capability.probe_render_capability(
                        session, env, views, max_age=ordinary_max_age
                    )
                capability.apply_selected_tier(capability_report, ordinary_wants, ordinary_overrides, env)
            if args.images_only:
                ordinary_wants.add("png")
                legs = frozenset(_LEG_OF[kind] for kind in ordinary_wants)
                selected_legs = {view["id"]: legs for view in views}
            wants, api_overrides = ordinary_wants, ordinary_overrides

        started = time.perf_counter()
        # Only CLI-controlled provenance enters CaptureRun. Recovery's validated policy travels with
        # its separately seeded metadata, rather than tainting the session/redactor/output-root bundle.
        capture_run = CaptureRun(session, env, out_dir, started)
        if not recovery_mode:
            capture_run = CaptureRun(
                session,
                env,
                out_dir,
                started,
                frozenset(ordinary_wants),
                bool(args.reference_best),
                max_age_minutes=ordinary_max_age,
            )
        # Resolved ONCE for the whole run - one Metadata API call for the site, not one per view - and
        # stamped onto each view so `capture_view` needs no extra argument. A failure is not fatal: every
        # record then reads `unknown`, and the reason is warned at the seam rather than carried as a
        # variable somebody has to remember to check (#402).
        if pending:
            tableau_view_types.resolve_and_stamp(session, pending, LOG)
        records = _capture_selected_views(
            session,
            pending,
            out_dir=out_dir,
            wants=frozenset(wants),
            api_overrides=api_overrides,
            max_age=max_age,
            workers=args.workers,
            selected_legs=selected_legs,
        )
        selected_order = {view["id"]: index for index, view in enumerate(views)}
        try:
            for index, record in enumerate(records, len(named_records) + 1):
                record["workbook_name"] = workbook_names.get(record["workbook_luid"])
                if args.images_only:
                    record["flags"] = [FLAG_DATA_NOT_REQUESTED]
                named_records.append(record)
                if on_progress:
                    on_progress(index, len(views))
                if selected_legs is None:
                    log_progress(index, len(views), record, session.redact_text)
                else:
                    log_progress(
                        index, len(views), record, session.redact_text, selected_legs=selected_legs[record["view_luid"]]
                    )
        finally:
            records.close()
        named_records.sort(key=lambda record: selected_order.get(record.get("view_luid"), len(selected_order)))

        try:
            server_info = None if recovery_mode else _advertised_ceiling(session, env, capability_report, wants)
            return write_manifest(
                named_records,
                capture_run,
                capability_report,
                server_info,
                recovery=recovery_metadata,
            )
        except BaseException:
            manifest_path.unlink(missing_ok=True)
            raise
    finally:
        session.sign_out()


if __name__ == "__main__":
    raise SystemExit(main())
