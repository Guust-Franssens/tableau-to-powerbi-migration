"""
purpose: ENTRY gate - before an agent starts building, prove there is legible, ATTRIBUTABLE reference
         evidence of the Tableau source object behind every page the engine emitted, and name the grade.
usage:   python scripts/check_reference_readiness.py <bundle-or-unit> [...]
                [--source <workbook.twb|.twbx>] [--reference <dir>] [--oracle <dir>]
                [--require-validation-grade] [--json -] [--quiet] [--verbose]

Every other gate in this toolkit is an EXIT gate. `check_unit.py`'s own header says it answers
"whether one migration unit is **done**", so the visual-evidence question was asked *after* the work
instead of before it (issue #421). Wherever a capture gap exists, an equivalent fidelity bug is
**structurally unfalsifiable**, not merely unverified - so this gate makes the gap visible up front,
per page, with its grade.

Three questions, in order: **completeness** (a page for every source object the engine's own rule says
should exist), **evidence** (a usable render provably OF that object, in THIS workbook, at THIS
revision), and **grade**.

Fail closed - the ONE design rule
----------------------------------
`blind`, `unverifiable` and `insufficient-grade` are all distinct from `ready`. Only normal package
entry can warn on a blind hidden tooltip worksheet without crediting it (#930).

The mechanism is that **unverified evidence is unrepresentable**. `Evidence` is only reachable
through `Evidence.build()`, which returns either a fully verified record or a `RejectedEvidence`
that can never be matched. Round-1 review of PR #428 found three fail-open paths (a zero-byte render,
an empty `capabilities` list, and evidence attributed to the wrong workbook) precisely because
validity was re-checked at three call sites instead of being a construction precondition. Rejections
are counted and printed, so a capture that does not count says why rather than vanishing.

Exit codes
----------
The 0/1/2/3 shape is `check_connection_fidelity.py:160-163`'s, adopted rather than invented; its
`:165` comment records issue #366, where nine unexamined workbooks read as a clean bill of health.

| 0 | START_READY for a complete current package-only cohort; ordinary targets retain READY/N/A. |
| 1 | FINDINGS: a page is blind, unverifiable, stale, dropped with no engine explanation, below the
      required grade, or its workbook shipped no report at all. |
| 2 | usage error (argparse) - a missing path never produces a verdict. |
| 3 | CANNOT_ESTABLISH: the expectation or the page mapping could not be derived, so this gate has no
      opinion and you must NOT read that as a pass. |

WARNING: **There is deliberately NO `--warn-only`.** Every sibling gate has one; this gate had one until
round-1 review measured it returning exit 0 on a bundle whose own output said "CANNOT_ESTABLISH is
NOT a pass". An entry gate that can be asked to say yes is not an entry gate. Advisory consumers read
`--json -`, whose `status` always carries the true verdict. File-valued `--json` is removed:
capture stdout instead. Explicit JSON is emitted even with `--quiet`; stdout is not atomic or durable.

WARNING: `NOT_APPLICABLE` is EARNED from the engine's own `report.json` - never inferred from "I found
no pages" and never from "some semantic model exists", both of which were measured granting a clean
exit to a workbook whose report generation had FAILED.

**Full rationale, with every measured defect and its citation: docs/reference-readiness.md.** That
covers why `check_unit.expected_pages()` cannot be reused, why candidates are not emitted pages, why a
drop explanation must match in KIND as well as name, the cryptographic page-identity join and its
collision limit, the evidence scope table, and the grade ceiling.
"""

# pylint: disable=too-many-lines,unidiomatic-typecheck
# ⚠️ Over the 1,400-line budget by design of the ENTRY gate's composition, not by accretion: this
# module folds existing package, source, data-access, reference and binding authorities into one
# verdict. Each authority stays with its existing owner. Splitting the
# fold itself would create a second place a verdict is decided, which is the defect the composition
# exists to remove.

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree
import bundle_corpus as corpus
from bundle_corpus import TargetClassification, classify_target, evidence_dirs, shipping_reports
import package_data_access as data_access
import object_identity as oid
import package_filesystem as pfs
import package_role_identity as pri
import package_unit as binding
import reference_evidence as evidence_reader
from object_identity import AMBIGUOUS
from package_filesystem import PackageFilesystemResult, verify_package
from package_role_identity import (
    PackageEvidence,
    Phase1RoleIdentityResult,
    VerifiedPackage,
    verify_phase1_role_identity,
    verified_root_binding,
)
from package_source import (
    CODE_HANDOFF_INVALID,
    CODE_ROOT_BINDING_INVALID,
    PackageSourceInput,
    PackageSourceResult,
    bind_root_results,
    exact_root_matches,
    resolve_verified_package_source,
    unique_root_identities,
    valid_source_codes,
)
from reference_evidence import (
    MANUAL_KIND_HINT,
    CAP_VALIDATION,
    GRADE_ORACLE,
    GRADE_UNKNOWN,
    GRADE_VALIDATION,
    KIND_DASHBOARD,
    KIND_UNKNOWN,
    KIND_WORKSHEET,
    MIN_RENDER_EDGE,
    PROVIDER_CEILING,
    REVISION_CONFIRMED,
    REVISION_MISMATCH,
    REVISION_UNCONFIRMED,
    Evidence,
    RejectedEvidence,
    UnitIdentity,
    json_object,
    oracle_evidence,
    provenance_origin,
    reference_evidence,
    sha256_of,
)

# Re-exported so this module stays the single vocabulary surface a consumer imports: a caller should
# never have to know which half of the split owns a constant. `__all__` keeps the linters honest
# about the ones this file does not itself reference.
__all__ = [
    "AMBIGUOUS",
    "CAP_VALIDATION",
    "GRADE_ORACLE",
    "GRADE_UNKNOWN",
    "GRADE_VALIDATION",
    "KIND_DASHBOARD",
    "KIND_UNKNOWN",
    "KIND_WORKSHEET",
    "MIN_RENDER_EDGE",
    "PROVIDER_CEILING",
    "REVISION_CONFIRMED",
    "REVISION_MISMATCH",
    "REVISION_UNCONFIRMED",
    "Evidence",
    "RejectedEvidence",
    "UnitIdentity",
    "main",
    "render",
    "scan",
]


REPORT_NAME = "reference-readiness-check.json"

STATUS_READY = "READY"
STATUS_START_READY = "START_READY"
STATUS_FINDINGS = "FINDINGS"
STATUS_NOT_APPLICABLE = "NOT_APPLICABLE"
STATUS_CANNOT_ESTABLISH = "CANNOT_ESTABLISH"

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_CANNOT_ESTABLISH = 3

CODE_CHANGED = "package_changed_since_integrity_check"
CODE_INPUT_INVALID = "package_readiness_input_invalid"
_REFERENCE_SUCCESS = (STATUS_READY, STATUS_NOT_APPLICABLE)
_REFERENCE_STATES = (*_REFERENCE_SUCCESS, STATUS_FINDINGS, STATUS_CANNOT_ESTABLISH)
_SHAPE_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, RuntimeError, RecursionError)


PAGE_EMITTED = "emitted"
PAGE_DROPPED_EXPLAINED = "dropped_explained"
PAGE_DROPPED_UNEXPLAINED = "dropped_unexplained"

READY = "ready"
BLIND = "blind"
UNVERIFIABLE = "unverifiable"
INSUFFICIENT_GRADE = "insufficient-grade"

_TOOLTIP_SHEET = re.compile(r'<Sheet\s+name="([^"]+)"(?:\s+(?:maxwidth|maxheight|filter)="[^"]*")*\s*>')
TOOLTIP_WARNING = "Hidden tooltip worksheet has no standalone reference; blind and unscored. Interaction not verified."

# Engine `viz_fidelity[]` reasons that mean "this page was dropped ON PURPOSE". Matched as substrings
# of the recorded reason, which carries the engine's "manual attention required: " prefix
# (`twb_to_pbir.py:6428-6430`).
DELIBERATE_DROP_MARKERS = (
    "no supported visuals on this dashboard",
    "unsupported visual type",
    "no usable field bindings",
)


@dataclass(frozen=True)
class SourceObject:
    """One Tableau object the engine's rule says should become a page."""

    name: str
    kind: str
    is_tooltip: bool = False

    @property
    def page_id(self) -> str:
        """The exact PBIR page id the engine would emit for this object."""
        prefix = "page-ws-" if self.kind == KIND_WORKSHEET else "page-"
        return engine_page_id(prefix + self.name)


@dataclass
class UnitResult:
    """Per-migration-unit readiness verdict."""

    unit: str
    status: str
    detail: str
    report_dir: str | None = None
    source: str | None = None
    pages: list[dict[str, Any]] = field(default_factory=list)
    #: How every candidate render was attributed to (or refused for) this unit, keyed by
    #: `object_identity`'s route vocabulary. A refusal that is not counted is indistinguishable from
    #: a render that was never captured, which is exactly how issue #450 stayed invisible: a fix that
    #: only makes `pages_ready` go up cannot be told apart from one that deleted the guard.
    attribution: dict[str, int] = field(default_factory=dict)


def engine_page_id(text: str) -> str:
    """Reproduce the engine's `twb_to_pbir._sanitize` (installed plugin, :748-761).

    Copied rather than imported on purpose: the engine plugin is resolved through `engine_source.py`
    and may legitimately be absent (a bundle can be audited on a machine with no engine installed),
    and this gate must still be able to name the page an object maps to. The md5 over the FULL
    prefixed string is what makes a dashboard and a same-named worksheet land on different page ids,
    which is the whole identity join - so it is pinned by its own test.
    """
    base = re.sub(r"[^0-9A-Za-z_-]+", "", (text or "").replace(" ", ""))
    digest = hashlib.md5((text or "").encode("utf-8")).hexdigest()[:8]  # noqa: S324
    name = (base[:16] + digest) if base else ("v" + digest)
    return name[:24]


def _workbook_xml(path: Path) -> str | None:
    """The `.twb` XML text, unpacking a `.twbx` archive when needed."""
    try:
        if path.suffix.lower() == ".twbx":
            with zipfile.ZipFile(path) as archive:
                members = [n for n in archive.namelist() if n.lower().endswith(".twb")]
                return archive.read(members[0]).decode("utf-8", "ignore") if members else None
        return path.read_text(encoding="utf-8", errors="ignore")
    except (OSError, zipfile.BadZipFile, KeyError):
        return None


def source_objects(path: Path) -> list[SourceObject] | None:
    """Every object the engine's rule makes a page candidate: dashboards + ORPHAN worksheets.

    Mirrors `twb_to_pbir.emit_pbir` (:14040-14041, :14557-14560): one page per dashboard, plus one
    per worksheet not placed on any dashboard. A worksheet is *placed* when any zone under any
    dashboard names it - including an author-HIDDEN zone, which the engine seeds into `placed`
    explicitly (:14116-14118) so a collapsed help panel does not reappear as its own page. Hidden
    zones are ordinary `<zone name=...>` elements in the XML (`hidden_skipped[].ref` is
    `zone.get("name")`, :6231), so scanning every named zone captures them without a second rule.

    Returns None - never an empty list - when the workbook cannot be read, so "no objects" and
    "could not look" stay distinct all the way to the exit code.
    """
    xml = _workbook_xml(path)
    if xml is None:
        return None
    try:
        root = ElementTree.fromstring(xml)  # noqa: S314 - local migration input, not hostile
    except ElementTree.ParseError:
        return None

    worksheets = [w for w in root.findall("./worksheets/worksheet") if w.get("name")]
    dashboards = [d for d in root.findall("./dashboards/dashboard") if d.get("name")]
    worksheet_names = {w.attrib["name"] for w in worksheets}
    # Viz-in-tooltip is escaped text, not a child element. A self-reference proves no supporting role.
    tooltips = {
        token[1]
        for owner in worksheets
        if owner.attrib["name"].strip()
        for run in owner.findall(".//customized-tooltip/formatted-text/run")
        if len(run) == 0
        and (token := _TOOLTIP_SHEET.fullmatch((run.text or "").strip()))
        and token[1] != owner.attrib["name"]
    }

    placed: set[str] = set()
    for dashboard in dashboards:
        for zone in dashboard.iter("zone"):
            if zone.get("name") in worksheet_names:
                placed.add(str(zone.get("name")))

    objects = [SourceObject(name=d.get("name", ""), kind=KIND_DASHBOARD) for d in dashboards]
    for worksheet in worksheets:
        name = worksheet.attrib["name"]
        if name not in placed:
            objects.append(SourceObject(name, KIND_WORKSHEET, is_tooltip=name in tooltips))
    return objects


def hidden_tooltip(obj: SourceObject, emitted: dict[str, str]) -> bool:
    """A tooltip-only worksheet emitted as a ``HiddenInViewMode`` page (#930); check_unit reuses it."""
    return obj.is_tooltip and emitted.get(obj.page_id) == "HiddenInViewMode"


def page_map(report_dir: Path) -> tuple[dict[str, str], list[str]]:
    """`({page id: visibility}, problems)` for a PBIR report.

    A page whose `page.json` cannot be read is a PROBLEM, not a page. The previous version fell back
    to the containing directory's name, so round-1 review measured forcing every read to fail and
    still getting three pages and a `READY` verdict - completeness passed with no readable mapping at
    all.

    WARNING: `pages.json` is REQUIRED and must declare a list `pageOrder`. Round-2 finding 4: the
    cross-check ran only when `pageOrder` happened to be a list, so an absent, unreadable,
    wrong-shaped or non-list `pages.json` reported no problem and every discovered `page.json` was
    trusted - measured, failing ONLY the `pages.json` reads still produced `READY 3/3`. It is the
    report's own statement of which pages exist; without it there is no mapping to check against.
    """
    pages_root = report_dir / "definition" / "pages"
    found: dict[str, str] = {}
    problems: list[str] = []
    if not pages_root.is_dir():
        return found, ["no definition/pages folder"]
    for page_json in sorted(pages_root.rglob("page.json")):
        payload = json_object(page_json)
        name = (payload or {}).get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append(f"unreadable or nameless page definition: {page_json.parent.name}/page.json")
            continue
        if name in found:
            problems.append(f"two page definitions both declare the id {name!r}")
        found[name] = str((payload or {}).get("visibility", "AlwaysVisible"))
    order = (json_object(pages_root / "pages.json") or {}).get("pageOrder")
    if not isinstance(order, list):
        problems.append(
            "pages.json is missing, unreadable, or declares no list pageOrder, so the report states "
            "no page set to check the page definitions against"
        )
        return found, problems
    declared = {str(item) for item in order}
    problems.extend(
        f"pages.json lists {missing!r} but no readable page definition exists for it"
        for missing in sorted(declared - set(found))
    )
    problems.extend(f"page {extra!r} exists but pages.json does not list it" for extra in sorted(set(found) - declared))
    return found, problems


def drop_explanations(handover: dict[str, Any] | None) -> dict[tuple[str, str], str]:
    """`{(kind, EXACT name): engine reason}` for pages the engine dropped ON PURPOSE.

    Read from the handover's `workbook.viz_fidelity[]`, the engine's structured per-object disclosure
    channel, which covers BOTH scopes: worksheet rows carry the worksheet name, while dashboard-scope
    warnings are appended as rows whose `worksheet` holds the dashboard name and whose `visual_type`
    holds the scope string (`migrate_estate.py:1201-1204`).

    WARNING: keyed by kind AND by the EXACT name, and that pair is the third and final form of one
    recurring defect - one object's excuse covering another's drop. It was fixed at the ROUTING level
    (`viz_fidelity[]` over `pbip_warnings[]`), then at the MATCHING level (`name` -> `(kind, name)`),
    and round-2 review found it again at the NORMALIZATION level: `_norm` collapses case and repeated
    whitespace, so `Ops  Summary` and `Ops Summary` - which the engine gives DIFFERENT page ids -
    shared a key, and one drop warning marked the other page accounted-for.

    Both sides of this join are engine/source artifacts and are byte-exact: `viz_fidelity[].worksheet`
    is the IR's own object name and `SourceObject.name` comes from the same workbook XML. So there is
    no normalization to do here, and adding a third key component would just move the boundary again.
    """
    explained: dict[tuple[str, str], str] = {}
    workbook = (handover or {}).get("workbook")
    rows = workbook.get("viz_fidelity") if isinstance(workbook, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("status") != "warned":
            continue
        name = row.get("worksheet")
        if not isinstance(name, str):
            continue
        kind = KIND_DASHBOARD if row.get("visual_type") == KIND_DASHBOARD else KIND_WORKSHEET
        for reason in [row.get("reason"), *(row.get("additional_reasons") or [])]:
            if isinstance(reason, str) and any(marker in reason for marker in DELIBERATE_DROP_MARKERS):
                explained.setdefault((kind, name), reason)
                break
    return explained


def match_evidence(obj: SourceObject, evidence: list[Evidence]) -> tuple[Evidence | str | None, list[Any]]:
    """(match, lookalikes) for one object, against evidence ALREADY scoped to its unit.

    The join runs through object_identity.CandidateIndex, which is what makes ambiguity
    unrepresentable rather than checked here: Resolution.value() RAISES unless exactly one match
    exists, ool(resolution) ALWAYS raises so a resolution can never be used as a condition, and
    the matches are private so "take the first candidate" has nothing to index. Round 4 measured why
    each of those has to RAISE rather than merely be absent - an object with no __bool__ is truthy,
    and a public tuple is indexable.

    Evidence names come from external producers whose spelling this repo does not control, so they go
    in a CandidateIndex, which refuses an ObjectIdentity BY TYPE - keeping engine names out of
    the lossy key table.

    A record whose producer declared no object type is indexed under KIND_UNKNOWN and resolves
    against nothing: "I cannot tell what this depicts" must not satisfy a page of either kind. The
    returned lookalikes carry descriptions only, never evidence objects, so a caller cannot quietly
    promote one into a match.
    """
    key = oid.ObjectIdentity.from_engine(obj.kind, obj.name)
    if key is None:
        return None, []
    index: oid.CandidateIndex[Evidence] = oid.CandidateIndex()
    for item in evidence:
        index.add(item.candidate(), item)
    resolution = index.resolve(key)
    if resolution.outcome == oid.UNIQUE:
        return resolution.value(), []
    lookalikes = oid.name_lookalikes(key, [item.candidate() for item in evidence])
    return (AMBIGUOUS if resolution.outcome == oid.AMBIGUOUS else None), lookalikes


def _render_key(match: Evidence) -> str:
    """A canonical identity for a render, so exclusivity compares CONTENT and not strings.

    Round 5: the previous version keyed on filesystem identity (`st_dev`/`st_ino`) and **fell back
    to a resolved, case-folded path** when `stat()` failed or `st_ino` was zero. That fallback
    reopened the very defect round 4 closed - it cannot identify hard links, mapped-drive vs UNC
    aliases, or any other distinct path to one physical file. Measured on this machine:
    `C:\\Windows\\System32\\notepad.exe` and `C:\\Windows\\notepad.exe` are hard links whose resolved
    case-folded paths differ, so on any filesystem without stable inodes one render would satisfy
    several pages again. Worse, the hard-link test SKIPS on exactly those filesystems, so the
    fallback was not merely unproven - it was untestable where it mattered.

    The digest is the conservative answer and needs no fallback: it is already VERIFIED against the
    bytes on disk by `Evidence.build`, which refuses a record whose recorded `sha256` does not match
    what the file actually contains. Two paths to one physical file always agree. Two genuinely
    different files that happen to be byte-identical also agree - and that direction is safe, because
    it makes exclusivity fire and the pages fail closed.
    """
    return match.render_digest


def _enforce_exclusivity(rows: list[dict[str, Any]]) -> None:
    """Invalidate every claim on a render credited to more than one page, ACROSS ALL UNITS.

    Identity is not enough on its own - evidence must also be EXCLUSIVE. Round 3 measured one image
    making two worksheets ready; round 4 measured the same render satisfying one page in EACH of two
    units, because the check ran independently inside each. It is applied once, over every row.
    """
    keys = [row["render_key"] for row in rows if row.get("render_key")]
    contested = {key for key in keys if keys.count(key) > 1}
    for row in rows:
        if row.get("render_key") in contested:
            row.update(
                {
                    "evidence": "unverifiable",
                    "readiness": UNVERIFIABLE,
                    "grade": GRADE_UNKNOWN,
                    "matched_by": (
                        f"one render ({row.get('evidence_path')}) is claimed by more than one page, "
                        "so no page can own it"
                    ),
                }
            )


def _page_row(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    obj: SourceObject,
    page_status: str,
    scoped: ScopedEvidence,
    reason: str | None,
    require_validation_grade: bool,
) -> dict[str, Any]:
    """One page's readiness row: what it came from, whether it exists, and what proves it."""
    row: dict[str, Any] = {
        "source_object": obj.name,
        "source_type": obj.kind,
        "page_id": obj.page_id,
        "page_status": page_status,
        "grade": GRADE_UNKNOWN,
        "matched_by": "none",
        "evidence": "absent",
    }
    if reason:
        row["engine_reason"] = reason
    if page_status != PAGE_EMITTED:
        # A page that does not exist cannot be judged on evidence. An explained drop is accounted
        # for; an unexplained one is the conversion gap the agent must know about before starting.
        row["readiness"] = READY if page_status == PAGE_DROPPED_EXPLAINED else BLIND
        return row
    match, name_only = match_evidence(obj, scoped.admitted)
    if match is AMBIGUOUS:
        row.update(
            {
                "evidence": "unverifiable",
                "matched_by": (
                    f"{len(name_only)} records share this name once normalized "
                    f"({', '.join(sorted({item.name for item in name_only}))}) - "
                    "picking one would be a guess"
                ),
                "readiness": UNVERIFIABLE,
            }
        )
        return row
    if isinstance(match, Evidence):
        insufficient = require_validation_grade and match.grade != GRADE_VALIDATION
        row.update(
            {
                "evidence": "present",
                "grade": match.grade,
                "matched_by": f"{match.origin}:{match.provider or 'unknown'} (scope={match.kind})",
                "evidence_path": match.path,
                "render_key": _render_key(match),
                # ⚠️ Round-1 review of PR #454, blocker 2: a page certified through a LUID or name
                # join says WHICH workbook, never WHICH BUILD of it, and used to read as a clean
                # READY with nothing disclosing that. Never silently claimed - stated, counted
                # (`pages_revision_unconfirmed`) and rendered.
                "revision": match.revision_for(scoped.identity),
                "readiness": INSUFFICIENT_GRADE if insufficient else READY,
            }
        )
        return row
    refusal = _refusal_note(obj, scoped)
    if refusal is not None:
        # ⚠️ No `render_key`: a refused render certifies nothing, so it must not contest a legitimate
        # render of the same bytes in another unit and drag that page down with it.
        row.update({"evidence": "unverifiable", "matched_by": refusal[1], "readiness": UNVERIFIABLE})
        row["revision"] = REVISION_UNCONFIRMED if refusal[0] == oid.WB_UNCONFIRMED else row.get("revision")
        return row
    if name_only:
        scopes = sorted({item.kind for item in name_only})
        row.update(
            {
                "evidence": "unverifiable",
                "matched_by": f"name only; scope {'/'.join(scopes)} cannot satisfy a {obj.kind} page",
                "readiness": UNVERIFIABLE,
            }
        )
        return row
    row["readiness"] = BLIND
    return row


#: What to say when a refused render is the only one this page has, per route. Ordered strongest
#: statement first: a record we could compare and reject says more than one we could not compare.
REFUSAL_NOTES = {
    oid.WB_FOREIGN: "a render of ANOTHER workbook carries this name - refused, not credited",
    oid.WB_CONFLICT: (
        "CONTRADICTORY IDENTITY: the render's own metadata disagrees with itself about which "
        "workbook it is of - one machine axis matches this unit and another names a different "
        "workbook, so neither claim may be believed"
    ),
    oid.WB_STALE: (
        "STALE: the render is of the same workbook at a DIFFERENT build - the local source bytes "
        "differ from a reproducible content digest of the site copy, so it cannot certify the "
        "migrated revision"
    ),
    oid.WB_UNCONFIRMED: (
        "REVISION NOT ESTABLISHED: the render is tied to this workbook by LUID, which says WHICH "
        "workbook a picture is of and never WHICH BUILD, and this unit's provenance carries no "
        "comparable revision key - re-stamp with scripts/stamp_tableau_provenance.py"
    ),
    oid.WB_NAME: (
        "NAME ONLY: the render declares no machine identity at all, and a display name is not unique "
        "across projects - it may inform discovery, never certification"
    ),
    oid.WB_UNKNOWN: "the render declares an identity this unit cannot answer - refused, not credited",
}


def _refusal_note(obj: SourceObject, scoped: ScopedEvidence) -> tuple[str, str] | None:
    """``(route, note)`` when a refused render of THIS unit's workbook matches this object, else None.

    ⚠️ Only :data:`WB_STALE` and :data:`WB_UNCONFIRMED` are consulted, and the restriction is
    load-bearing. Those two are records whose LUID matched this unit - unambiguously a render of this
    page, of this workbook, at a build we cannot vouch for - so reporting UNVERIFIABLE rather than
    BLIND tells the operator something true and actionable.

    A ``foreign``, ``name``-only or ``unknown`` record is NOT known to be a render of this page.
    Letting one turn a page from BLIND to UNVERIFIABLE would credit another workbook's capture with
    partial coverage here, which is the cross-workbook leak this whole change exists to close, and it
    would quietly erode the blind count that the estate's 46-render floor is measured against.
    """
    for route in (oid.WB_STALE, oid.WB_UNCONFIRMED):
        candidates = scoped.refused.get(route) or []
        if not candidates:
            continue
        match, _ = match_evidence(obj, candidates)
        if isinstance(match, Evidence):
            return route, REFUSAL_NOTES[route]
    return None


def _engine_report(root: Path) -> dict[str, Any] | None:
    """The engine's own `report.json`, which is what classifies a unit as workbook vs datasource."""
    payload = json_object(root / "report.json")
    return payload if isinstance((payload or {}).get("workbooks"), list) else None


def _unit_names(engine_report: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """`(workbook names, datasource names)` the engine says this bundle produced - EXACT, as LISTS.

    Round-3 finding 2: these were normalized `set`s, so two genuinely distinct workbooks
    (`Ops  Summary` and `Ops Summary`) collapsed to one key and the collision was permanently
    discarded. `_units_without_reports` then reported no missing workbook, and a bundle that shipped
    NOTHING for the second one read READY.

    Both sides of every join built on this are engine artifacts written by the same run - the names
    in `report.json` and the `<name>.Report` folder names - so they are byte-exact and there is
    nothing to normalize. Lists rather than sets because multiplicity is itself a finding.
    """
    report = engine_report or {}
    workbooks = [
        str(item["name"]) for item in report.get("workbooks") or [] if isinstance(item, dict) and item.get("name")
    ]
    datasources = [
        str(item["name"]) for item in report.get("datasources") or [] if isinstance(item, dict) and item.get("name")
    ]
    return workbooks, datasources


def _handover(root: Path, unit: str) -> dict[str, Any] | None:
    return json_object(root / "handover" / f"{unit}.json")


def resolve_source(root: Path, unit: str, handover: dict[str, Any] | None, explicit: Path | None) -> Path | None:
    """Locate the Tableau workbook this unit was built from.

    Order: an explicit `--source`; the handover's `workbook.source_id` (a run-root-relative path such
    as `_runs\\406-...\\assets\\Book.twb`, so it is tried against the bundle, its parent and its
    grandparent); then `input_manifest.json`'s staged asset whose stem matches the unit name. Returns
    None rather than guessing, which becomes CANNOT_ESTABLISH.
    """
    if explicit is not None:
        return explicit if explicit.is_file() else None
    workbook = (handover or {}).get("workbook")
    source_id = workbook.get("source_id") if isinstance(workbook, dict) else None
    if isinstance(source_id, str) and source_id.strip():
        raw = Path(source_id)
        candidates = [raw, *(base / raw for base in (root, root.parent, root.parent.parent))]
        # A run-root-relative id also resolves once its leading `_runs/<run>/` segment is consumed by
        # the base we join it to, so try the bare filename against the sibling assets folder too.
        candidates.extend(base / "assets" / raw.name for base in (root, root.parent))
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    manifest = json_object(root / "input_manifest.json")
    for asset in (manifest or {}).get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if Path(name).stem == unit:
            staged = asset.get("staged_input_path")
            for candidate in (Path(str(staged)) if staged else None, root.parent / "assets" / name):
                if candidate is not None and candidate.is_file():
                    return candidate
    return None


def _default_dirs(root: Path, name: str) -> list[Path]:
    """Conventional evidence locations. The whole rule - walk and stop - is
    :func:`bundle_corpus.evidence_dirs`, shared with `check_unit._oracle_dirs`."""
    return evidence_dirs(root, [name])


def _cannot(unit: str, detail: str, report_dir: Path | None = None, source: Path | None = None) -> UnitResult:
    """A unit this gate could not form an opinion about. Never a pass."""
    return UnitResult(
        unit=unit,
        status=STATUS_CANNOT_ESTABLISH,
        detail=detail,
        report_dir=str(report_dir) if report_dir else None,
        source=str(source) if source else None,
    )


def _identify(root: Path, unit: str, source: Path) -> UnitIdentity | str | None:
    """Unit identity, the refusal REASON when provenance is ambiguous, or None when unhashable.

    Three outcomes rather than two, because "I could not read the bytes" and "the bytes are stamped
    twice, for two different workbooks" are different operator actions - re-run the harvest, versus
    re-stamp provenance. Both are ``CANNOT_ESTABLISH``; neither is a pass.
    """
    digest = sha256_of(source)
    if digest is None:
        return None
    try:
        luid, revision = provenance_origin(root, digest, source)
    except oid.AmbiguousIdentity as ambiguous:
        return str(ambiguous)
    return UnitIdentity(name=unit, source_path=source, source_sha256=digest, workbook_luid=luid, revision=revision)


def _page_rows(  # pylint: disable=too-many-arguments
    objects: list[SourceObject],
    emitted: dict[str, str],
    explained: dict[tuple[str, str], str],
    scoped: ScopedEvidence,
    require_validation_grade: bool,
    *,
    package: bool,
) -> list[dict[str, Any]]:
    """One readiness row per expected page, splitting explained from unexplained drops."""
    rows = []
    for obj in objects:
        key = (obj.kind, obj.name)
        if obj.page_id in emitted:
            status, reason = PAGE_EMITTED, None
        elif key in explained:
            status, reason = PAGE_DROPPED_EXPLAINED, explained[key]
        else:
            status, reason = PAGE_DROPPED_UNEXPLAINED, None
        row = _page_row(obj, status, scoped, reason, require_validation_grade)
        if package and status == PAGE_EMITTED:
            row["_visible"] = emitted[obj.page_id] == "AlwaysVisible"
            row["_hidden_tooltip"] = hidden_tooltip(obj, emitted)
        rows.append(row)
    return rows


def _expectation(unit: str, report_dir: Path, source: Path) -> list[SourceObject] | UnitResult:
    """The expected page set for a unit, or the `CANNOT_ESTABLISH` result explaining why not."""
    objects = source_objects(source)
    if not objects:
        return _cannot(
            unit,
            f"source workbook could not be parsed: {source}"
            if objects is None
            else f"{source.name} declares no dashboards and no worksheets, so no page expectation exists "
            "- this gate has no opinion and that is NOT a pass",
            report_dir,
            source,
        )
    ids = [obj.page_id for obj in objects]
    duplicates = sorted({page_id for page_id in ids if ids.count(page_id) > 1})
    if duplicates:
        return _cannot(
            unit,
            f"{len(duplicates)} page id(s) are claimed by more than one source object "
            f"({', '.join(duplicates)}) - the engine keeps only 8 md5 digits, so one physical page "
            "would satisfy two expectations and neither could be attributed",
            report_dir,
            source,
        )
    # Round-2 finding 5: `Ops  Summary` and `Ops Summary` get DIFFERENT page ids but collapse to one
    # normalized key, so a single evidence record marked both ready. External providers spell names
    # in ways this repo does not control, so a normalized fallback is unavoidable there - which makes
    # a collision among the EXPECTED objects unresolvable by construction. Refuse the unit rather
    # than resolve it. `object_oid.collisions` preserves multiplicity throughout.
    identities = [oid.ObjectIdentity.from_engine(obj.kind, obj.name) for obj in objects]
    if any(key is None for key in identities):
        return _cannot(unit, "a source object has no usable identity, so no page can be attributed", report_dir, source)
    merged = oid.collisions([key for key in identities if key is not None])
    if merged:
        shown = "; ".join(", ".join(repr(name) for name in group) for group in merged)
        return _cannot(
            unit,
            f"{len(merged)} source object name(s) differ only by case or repeated whitespace "
            f"({shown}) - they take different page ids but one evidence record would match both, so "
            "no capture could be attributed to either",
            report_dir,
            source,
        )
    return objects


def _datasource_only(unit: str, report_dir: Path, engine_report: dict[str, Any] | None) -> UnitResult | None:
    """`NOT_APPLICABLE` when the engine itself classifies this unit as datasource-only, else None.

    EARNED from the engine's own `report.json`. Round-1 review measured the fail-open alternatives:
    inferring it from an empty page list, or from the mere existence of a semantic model, both gave a
    clean exit 0 to a workbook whose report generation had FAILED.
    """
    workbooks, datasources = _unit_names(engine_report)
    if engine_report is None or unit not in datasources or unit in workbooks:
        return None
    return UnitResult(
        unit=unit,
        status=STATUS_NOT_APPLICABLE,
        detail="datasource-only unit: the engine lists it under datasources[], so it has no Tableau views",
        report_dir=str(report_dir),
    )


def _readiness_result(
    unit: str, report_dir: Path, source: Path, rows: list[dict[str, Any]], attribution: dict[str, int]
) -> UnitResult:
    """Fold per-page rows into the unit verdict."""
    findings = [row for row in rows if row["readiness"] != READY]
    return UnitResult(
        unit=unit,
        status=STATUS_FINDINGS if findings else STATUS_READY,
        detail=f"{len(rows) - len(findings)}/{len(rows)} expected page(s) ready",
        report_dir=str(report_dir),
        source=str(source),
        pages=rows,
        attribution=attribution,
    )


def _emitted_pages(unit: str, report_dir: Path, source: Path) -> dict[str, str] | UnitResult:
    """The report's readable page ids, or the `CANNOT_ESTABLISH` result explaining why not."""
    emitted, problems = page_map(report_dir)
    if problems:
        return _cannot(
            unit,
            f"the report's page mapping is not readable, so completeness cannot be judged: {'; '.join(problems[:4])}",
            report_dir,
            source,
        )
    return emitted


def assess_unit(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-return-statements
    root: Path,
    report_dir: Path,
    engine_report: dict[str, Any] | None,
    evidence: list[Evidence],
    explicit_source: Path | None,
    require_validation_grade: bool,
    *,
    package_identity: UnitIdentity | None = None,
) -> UnitResult:
    """Readiness for one shipping report."""
    unit = package_identity.name if package_identity is not None else report_dir.name[: -len(".Report")]
    exempt = _datasource_only(unit, report_dir, engine_report)
    if exempt is not None:
        return exempt

    handover = _handover(root, unit)
    if package_identity is not None:
        source, identity = package_identity.source_path, package_identity
    else:
        source = resolve_source(root, unit, handover, explicit_source)
        if source is None:
            return _cannot(
                unit,
                "no Tableau source workbook could be resolved, so the expected page set cannot be derived "
                "- pass --source, or run this against the bundle whose assets/ holds it",
                report_dir,
            )
        identity = _identify(root, unit, source)
        if identity is None:
            return _cannot(unit, f"source workbook could not be hashed, so evidence cannot be attributed: {source}")
        if isinstance(identity, str):
            return _cannot(unit, f"this unit's workbook identity is ambiguous: {identity}", report_dir, source)

    objects = _expectation(unit, report_dir, source)
    if isinstance(objects, UnitResult):
        return objects
    emitted = _emitted_pages(unit, report_dir, source)
    if isinstance(emitted, UnitResult):
        return emitted

    scoped = _scope_evidence(evidence, identity)
    return _readiness_result(
        unit,
        report_dir,
        source,
        _page_rows(
            objects,
            emitted,
            drop_explanations(handover),
            scoped,
            require_validation_grade,
            package=package_identity is not None,
        ),
        scoped.census,
    )


@dataclass(frozen=True)
class ScopedEvidence:
    """One unit's share of the candidate renders, WITH what was refused and why.

    ``admitted`` may certify a page. ``refused`` holds every record this unit could not certify with,
    keyed by route, so a page that has a render but cannot use it reports UNVERIFIABLE with the
    reason rather than BLIND - "nobody captured this" and "the capture cannot certify this" call for
    different operator actions. Nothing in ``refused`` is ever searched for a match that could reach
    READY. ``census`` counts every verdict, because a refusal that is dropped instead of counted is
    indistinguishable from a render nobody ever captured.
    """

    admitted: list[Evidence]
    refused: dict[str, list[Evidence]]
    census: dict[str, int]
    identity: UnitIdentity


def _scope_evidence(evidence: list[Evidence], identity: UnitIdentity) -> ScopedEvidence:
    """Attribute every candidate render to ``identity``, keeping the ones it may certify.

    Every render is attributed, admitted or not, and the census records which axis decided - so the
    negative controls ("a foreign, name-only or unconfirmed record is refused, AND counted") are
    assertable and a change here cannot pass as a fix while actually deleting the guard.
    """
    census = dict.fromkeys((*oid.WB_ROUTES, *oid.WB_REFUSALS), 0)
    admitted: list[Evidence] = []
    refused: dict[str, list[Evidence]] = {route: [] for route in oid.WB_REFUSALS}
    for item in evidence:
        verdict = item.attribution(identity)
        census[verdict.route] = census.get(verdict.route, 0) + 1
        if verdict.admitted:
            admitted.append(item)
        else:
            refused[verdict.route].append(item)
    return ScopedEvidence(admitted=admitted, refused=refused, census=census, identity=identity)


def _units_without_reports(engine_report: dict[str, Any] | None, reports: list[Path]) -> list[UnitResult]:
    """A workbook the engine says it produced, with no shipping report, is a FINDING.

    Round-1 review measured the fail-open shape this replaces: any semantic model anywhere granted
    `NOT_APPLICABLE` and exit 0, so a workbook whose report generation FAILED read as legitimately
    reference-free. `NOT_APPLICABLE` must be earned from the datasource classification, never from
    the mere absence of a report.

    Round-3 finding 2: the comparison was normalized and set-based, so `Ops  Summary` and
    `Ops Summary` collapsed to one key and one shipping report covered both - the second workbook
    shipped nothing and the bundle read READY. Exact names, and a duplicate in the engine's own list
    is reported rather than deduplicated away.
    """
    shipped = [path.name[: -len(".Report")] for path in reports]
    workbooks, _ = _unit_names(engine_report)
    missing = [
        UnitResult(
            unit=name,
            status=STATUS_FINDINGS,
            detail=(
                "the engine lists this workbook but no report ships for it - conversion did not "
                "produce a report, so there is nothing to reference and nothing to build on"
            ),
        )
        for name in sorted(set(workbooks) - set(shipped))
    ]
    missing.extend(
        _cannot(
            name,
            f"the engine's report.json lists the workbook name {name!r} more than once, so a "
            "shipping report cannot be attributed to either entry",
        )
        for name in oid.duplicates(workbooks)
    )
    return missing


def _empty_bundle_unit(root: Path, engine_report: dict[str, Any] | None) -> UnitResult:
    """The verdict for a bundle that shipped no report at all."""
    _, datasources = _unit_names(engine_report)
    if datasources:
        return UnitResult(
            unit=root.name,
            status=STATUS_NOT_APPLICABLE,
            detail="the engine produced datasource migrations only, so there are no Tableau views to reference",
        )
    return _cannot(root.name, "the engine report lists neither workbooks nor datasources - nothing was measured")


def _collect_evidence(
    root: Path, reference_dir: Path | None, oracle_dir: Path | None
) -> tuple[list[Evidence], list[RejectedEvidence]]:
    """Every candidate render under ``root``, split into verified evidence and rejections."""
    reference_dirs = [reference_dir] if reference_dir else _default_dirs(root, "reference")
    oracle_dirs = [oracle_dir] if oracle_dir else _default_dirs(root, "_oracle") + _default_dirs(root, "oracle")
    ref_ok, ref_bad = reference_evidence(reference_dirs)
    orc_ok, orc_bad = oracle_evidence(oracle_dirs)
    return ref_ok + orc_ok, ref_bad + orc_bad


def _collect_package_evidence(records: tuple[PackageEvidence, ...]) -> tuple[list[Evidence], list[RejectedEvidence]]:
    """Grade S2's assessed records using only the render Paths its no-follow walk produced.

    The ordinary collectors rediscover directories and join untrusted record paths. Packages instead
    pass assessed metadata straight to the same Evidence builder; no package or external manifest is
    reopened, and --reference/--oracle cannot override the declared package roles.
    """
    built: list[Evidence | RejectedEvidence] = []
    for record in records:
        entry, state, manifest = record.entry, record.state, record.manifest
        reference = record.origin == "reference"
        name = (
            str(entry.get("name") or "")
            if reference
            else str(entry.get("view_name") or entry.get("view_url_name") or "")
        )
        if record.render_path is None:
            built.append(RejectedEvidence(name, record.origin, None, "no render leg reported status ok"))
            continue
        dimensions = state.get("dimensions" if reference else "dimensions_px", {})
        dimensions = dimensions if isinstance(dimensions, dict) else {}
        # Reuse the evidence reader's metadata rules, without invoking its path-joining collectors.
        kind = (
            evidence_reader._entry_scope({**entry, **state}, state.get("provider"))  # pylint: disable=protected-access
            if reference
            else evidence_reader._oracle_view_kind(entry)  # pylint: disable=protected-access
        )
        luid = (
            evidence_reader._reference_workbook_luid(entry, state, manifest)  # pylint: disable=protected-access
            if reference
            else oid.agreed_luid(entry.get("workbook_luid"), manifest.get("workbook_luid"))
        )
        built.append(
            Evidence.build(
                name=name,
                kind=kind,
                capabilities=state.get("capabilities")
                if reference
                else [evidence_reader.CAP_LAYOUT, evidence_reader.CAP_TEXT],
                origin=record.origin,
                provider=str(state.get("provider") or "") if reference else "oracle_capture",
                render_path=record.render_path,
                recorded=evidence_reader.RecordedFacts(
                    sha256=state.get("sha256"),
                    byte_size=state.get("bytes"),
                    width=dimensions.get("w"),
                    height=dimensions.get("h"),
                ),
                workbook_sha=manifest.get("source_workbook_sha256") if reference else None,
                workbook_luid=luid,
                workbook_name=None if reference else entry.get("workbook_name"),
            )
        )
    return (
        [item for item in built if isinstance(item, Evidence)],
        [item for item in built if isinstance(item, RejectedEvidence)],
    )


def _unsafe_target(root: Path, classification: TargetClassification) -> dict[str, Any]:
    """The verdict for a target whose boundary could not be established without following a link.

    ⚠️ The wording is the classifier's stable code plus its generic detail, and NOTHING else. The
    supplied target can itself be a secret-bearing absolute path and the marker can hold customer
    content; both would end up pasted into an issue. The unit label is the normalized final path
    component, which every other verdict in this gate already prints.
    """
    unit = classification.unit_name or root.name or "target"
    detail = (
        f"{classification.code}: {classification.detail} - this gate refuses to fall back to "
        "ordinary bundle handling and forms NO opinion, which is NOT a pass"
    )
    return _package_verdict(
        _merge(root, [_cannot(unit, detail)], [], []), STATUS_CANNOT_ESTABLISH, "boundary", (classification.code,)
    )


def _integrity_block(classification: TargetClassification, integrity: PackageFilesystemResult) -> dict[str, Any]:
    """One target's typed package-integrity result, addressed so a merge cannot lose whose it is.

    ⚠️ **The schema is a LIST of these, always present, one entry per target whose package integrity
    was actually assessed** - clean or not. Two properties are the reason, and both were review
    findings against the first shape (a bare dict written only on refusal, which
    :func:`_merge_scans` then inherited from ``reports[0]`` and silently dropped for every later
    target):

    * a **damaged second target keeps its evidence**, and two damaged targets keep BOTH sets of
      codes rather than one overwriting the other;
    * absence is unambiguous. A bare "written only when damaged" field made "this is not a package"
      and "this is a package and it verified clean" share one representation - the exact
      "I could not tell" / "I checked" conflation this slice exists to remove.

    ``ordinal`` is the target's position in the invocation and ``unit`` is the classifier's
    normalized final path component - the same value every verdict in this gate already prints, and
    never an absolute or customer path. There are no released consumers of this field, so it is
    shaped for the question rather than for compatibility.
    """
    return {
        "ordinal": 0,
        "unit": classification.unit_name or "target",
        **integrity.as_dict(),
    }


def _damaged_package(
    root: Path, classification: TargetClassification, integrity: PackageFilesystemResult
) -> dict[str, Any]:
    """The verdict for a declared package whose manifest no longer describes the bytes on disk.

    ⚠️ Same privacy rule as :func:`_unsafe_target`, and one addition: the integrity result's own rows
    may carry a package-RELATIVE path or a bare ordinal, never a host path, never an unsafe key
    spelling and never an exception message. Only the stable codes are rendered here; the full typed
    rows travel in the JSON verdict, where a consumer can read them without a human pasting them.
    """
    unit = classification.unit_name or root.name or "target"
    codes = ", ".join(integrity.codes()) or integrity.status
    detail = (
        f"package-integrity {integrity.status}: {codes} - the package manifest does not describe "
        "the files in this package, so no evidence here can be attributed and this gate forms NO "
        "opinion, which is NOT a pass"
    )
    report = _merge(root, [_cannot(unit, detail)], [], [])
    report["package_integrity"] = [_integrity_block(classification, integrity)]
    return _package_verdict(report, STATUS_CANNOT_ESTABLISH, "integrity", integrity.codes())


def _role_identity_block(
    classification: TargetClassification, roles: Phase1RoleIdentityResult, ordinal: int = 0
) -> dict[str, Any]:
    """One target's typed role/identity result, addressed exactly as the integrity block is.

    ⚠️ Same schema shape and same reason: a LIST, always present, one entry per target whose roles
    were actually assessed. A field written only on refusal makes "this is not a package" and "this
    package's roles all resolved" share one representation, and a merge across several targets then
    silently keeps the first.
    """
    return {"ordinal": ordinal, "unit": roles.unit or classification.unit_name or "target", **roles.as_dict()}


def _role_blocked(
    root: Path,
    classification: TargetClassification,
    integrity: PackageFilesystemResult | None,
    roles: Phase1RoleIdentityResult,
) -> dict[str, Any]:
    """The verdict for a package whose required roles or identity claims do not hold (#562 S2).

    Missing/unestablished acquired dependency authority alone cannot establish identity. Any
    established S2 role, authority or provider defect outranks that uncertainty as FINDINGS.
    Neither refusal permits source, data, reference or binding helpers. Stable codes only.
    """
    unit = roles.unit or classification.unit_name or root.name or "target"
    uncertain = (
        any(row.state == pri.STATE_CANNOT_ESTABLISH for row in roles.dependencies)
        and not any(row.blocks for row in roles.roles)
        and set(roles.codes()) <= {pri.CODE_AUTHORITY_MISSING, pri.CODE_AUTHORITY_UNESTABLISHED}
    )
    status = STATUS_CANNOT_ESTABLISH if uncertain else STATUS_FINDINGS
    codes = ", ".join(roles.codes()) or roles.verdict
    detail = (
        f"role/identity BLOCKED: {codes} - this package's required roles or identity claims do not "
        "hold, so nothing found in it can be attributed to the unit it names and this gate forms NO "
        "opinion about its pages, which is NOT a pass"
    )
    report = _merge(root, [UnitResult(unit=unit, status=status, detail=detail)], [], [])
    if integrity is not None:
        report["package_integrity"] = [_integrity_block(classification, integrity)]
    report["role_identity"] = [_role_identity_block(classification, roles)]
    report = _package_verdict(report, status, "role_identity", roles.codes())
    if any(row.role == pri.ROLE_MIGRATION_BRIEF and row.blocks for row in roles.roles):
        report["package_readiness"][0]["guidance"] = pri.REPACKAGE_GUIDANCE
    return report


@dataclass(frozen=True)
class _Prechecked:
    """The boundary/integrity/role answers for ONE target, computed before any target is scanned.

    ⚠️ ``root`` is carried so :func:`scan` can prove the answers are about the path it was handed.
    The cohort is assembled in :func:`main`, and a positional mix-up there would otherwise apply one
    package's clearance to another - the exact substitution `VerifiedPackage` exists to prevent one
    layer down.
    """

    root: Path
    root_identity: str = field(repr=False)
    classification: TargetClassification
    integrity: PackageFilesystemResult | None
    roles: Phase1RoleIdentityResult | None
    binding_valid: bool = True
    cohort: tuple[Phase1RoleIdentityResult, ...] = field(default=(), repr=False)


def _package_verdict(
    report: dict[str, Any], status: str, stage: str | None, codes: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Keep the dispatch verdict separate from the unmodified reference rows and counters."""
    report["status"] = status
    report["package_readiness"] = [{"ordinal": 0, "status": status, "failed_stage": stage, "codes": list(codes)}]
    if stage == "brief" or "projection-invalid" in codes:
        report["package_readiness"][0]["guidance"] = pri.REPACKAGE_GUIDANCE
    report["packages_scanned"] = 1
    report["packages_start_ready"] = int(status == STATUS_START_READY)
    report["packages_cannot_establish"] = int(status == STATUS_CANNOT_ESTABLISH)
    return report


def _package_refusal(
    root: Path, stage: str, codes: tuple[str, ...], status: str = STATUS_CANNOT_ESTABLISH
) -> dict[str, Any]:
    report = _merge(root, [UnitResult(root.name, status, f"{stage}: {', '.join(codes)}")], [], [])
    return _package_verdict(report, status, stage, codes)


def _root_binding_refused(root: Path) -> dict[str, Any]:
    """A malformed authority association cannot license even one source/evidence read."""
    source = PackageSourceResult("cannot_establish", codes=(CODE_ROOT_BINDING_INVALID,))
    report = _merge(root, [_cannot(root.name, f"{CODE_ROOT_BINDING_INVALID} - no source or evidence was read")], [], [])
    report["package_source"] = [{"ordinal": 0, "unit": root.name, **source.as_dict()}]
    return _package_verdict(report, STATUS_CANNOT_ESTABLISH, "root_binding", (CODE_ROOT_BINDING_INVALID,))


def _classify(root: Path) -> TargetClassification:
    try:
        result = classify_target(root)
        if type(result) is TargetClassification and result.kind in (
            corpus.TARGET_ORDINARY,
            corpus.TARGET_PACKAGE,
            corpus.TARGET_PACKAGE_DAMAGED,
            corpus.TARGET_UNSAFE_ROOT,
        ):
            return result
    except _SHAPE_ERRORS:
        pass
    return TargetClassification(
        corpus.TARGET_UNSAFE_ROOT, CODE_INPUT_INVALID, "boundary unassessable", "none", "target"
    )


def _typed_roles(role: Phase1RoleIdentityResult) -> bool:
    states = (pri.STATE_RESOLVED, pri.STATE_NOT_APPLICABLE, pri.STATE_MISSING, pri.STATE_AMBIGUOUS, pri.STATE_MISMATCH)
    return (
        type(role.verdict) is str
        and role.verdict in (pri.VERDICT_START_READY, pri.VERDICT_BLOCKED)
        and type(role.roles) is tuple
        and all(type(row) is pri.RoleResult and row.state in states for row in role.roles)
        and type(role.dependencies) is tuple
        and all(
            type(row) is pri.DependencyResult and row.state in (*states, pri.STATE_CANNOT_ESTABLISH)
            for row in role.dependencies
        )
        and (role.source_identity is None or type(role.source_identity) is pri.SourceIdentity)
        and valid_source_codes(role.blockers)
    )


def scan(  # pylint: disable=too-many-arguments
    root: Path,
    *,
    explicit_source: Path | None = None,
    reference_dir: Path | None = None,
    oracle_dir: Path | None = None,
    require_validation_grade: bool = False,
    prechecked: _Prechecked | None = None,
) -> dict[str, Any]:
    """Public read-only verdict; package diagnostics are ordinal-addressed, including library calls."""
    report = _scan_target(
        root,
        explicit_source=explicit_source,
        reference_dir=reference_dir,
        oracle_dir=oracle_dir,
        require_validation_grade=require_validation_grade,
        prechecked=prechecked,
    )
    return _public_package_report(report) if report["package_readiness"] else report


def _scan_target(  # pylint: disable=too-many-arguments,too-many-return-statements,too-many-branches
    root: Path,
    *,
    explicit_source: Path | None = None,
    reference_dir: Path | None = None,
    oracle_dir: Path | None = None,
    require_validation_grade: bool = False,
    prechecked: _Prechecked | None = None,
) -> dict[str, Any]:
    """Assess every shipping report under ``root``.

    ⚠️ **Classification comes first, before ``resolve()`` and before any discovery.** The order is
    the point (issue #562): ``resolve()`` follows a junction, so a caller-supplied alias would have
    decided the package question about a directory the caller never named, and evidence/source
    discovery would already have run against it. A package-shaped or explicitly-marked target whose
    boundary is missing, reparse, non-regular or unassessable - and any root that is itself a
    link/junction or cannot be ``lstat``-assessed - stops here as ``CANNOT_ESTABLISH``.

    ⚠️ **A SAFE package is then verified against its own manifest, still before any discovery.** A
    package whose `package-manifest.json` is unparseable, or which has gained, lost or changed a
    file, is refused as ``CANNOT_ESTABLISH``: evidence found inside it cannot be attributed to a
    composition nobody can describe, and source resolution would otherwise rescue a damaged package
    by finding an asset the manifest never accounted for. The classification is CONSUMED here, not
    recomputed - a damaged boundary was already refused above and is never reinterpreted.

    ⚠️ **Then its ROLES and IDENTITY, still before any discovery** (S2). Intact bytes are not a
    unit: a package can hash perfectly while declaring no source role, carrying a LUID that
    contradicts its own provenance, or naming a published datasource no supplied package provides.
    Such a package is refused as ``FINDINGS`` before evidence is collected, because a render
    attributed to a unit whose identity does not hold is worse than no render at all.

    ``prechecked`` carries the cohort answer :func:`main` computed for THIS root - roles are a
    property of the SET of packages, so a published consumer cannot be judged one target at a time.
    It is used only when it is bound to this exact lexical root; a mismatch is a typed refusal,
    never a request to recompute or search. A single-target invocation is a cohort of one.

    A role-resolved package projects its own source from the root-bound S1/S2 result before any
    source parsing, report discovery or reference grading. It never reaches legacy source discovery.
    """
    if prechecked is None:
        classification = _classify(root)
        # Classify the caller's spelling first. Joining CWD is lexical; ".." remains for the binder to refuse.
        if classification.declares_self_contained and not root.is_absolute():
            root = Path.cwd() / root
        checked = _precheck(root, classification)
    else:
        checked = prechecked
    if (
        not checked.binding_valid
        or not exact_root_matches(root, checked.root_identity)
        or not exact_root_matches(checked.root, checked.root_identity)
    ):
        return _root_binding_refused(root)
    classification = checked.classification
    if type(classification) is not TargetClassification:  # pylint: disable=unidiomatic-typecheck
        return _package_refusal(root, "boundary", (CODE_INPUT_INVALID,))
    if not classification.is_safe:
        return _unsafe_target(root, classification)
    integrity = checked.integrity
    roles = checked.roles
    if roles is not None:
        if type(roles) is not Phase1RoleIdentityResult:  # pylint: disable=unidiomatic-typecheck
            return _package_refusal(root, "role_identity", (CODE_INPUT_INVALID,))
        if type(roles.verified) is not VerifiedPackage or not roles.verified.is_bound_to(checked.root_identity):
            return _root_binding_refused(root)
        # S2 rechecks S1 at its read seam; its bound observation supersedes the earlier one.
        integrity = roles.verified.integrity
    if classification.declares_self_contained:
        if type(integrity) is not PackageFilesystemResult:  # pylint: disable=unidiomatic-typecheck
            return _package_refusal(root, "integrity", (CODE_INPUT_INVALID,))
        if integrity.status not in (pfs.STATUS_CLEAN, pfs.STATUS_FINDINGS, pfs.STATUS_UNASSESSABLE):
            return _package_refusal(root, "integrity", (CODE_INPUT_INVALID,))
        if not integrity.is_clean:
            return _damaged_package(root, classification, integrity)
        if roles is None or not _typed_roles(roles):
            return _package_refusal(root, "role_identity", (CODE_INPUT_INVALID,))
    if roles is not None and not roles.is_start_ready:
        return _role_blocked(root, classification, integrity, roles)
    if classification.declares_self_contained and _brief_code(roles) is not None:
        report = _package_refusal(root, "brief", (_brief_code(roles),))
        report["package_integrity"] = [_integrity_block(classification, integrity)]
        report["role_identity"] = [_role_identity_block(classification, roles)]
        return report
    report = (
        _scan_verified_package(root, checked.root_identity, roles, require_validation_grade, cohort=checked.cohort)
        if classification.declares_self_contained
        else _scan_safe_target(
            root,
            explicit_source=explicit_source,
            reference_dir=reference_dir,
            oracle_dir=oracle_dir,
            require_validation_grade=require_validation_grade,
        )
    )
    if integrity is not None:
        report["package_integrity"] = [_integrity_block(classification, integrity)]
    if roles is not None:
        report["role_identity"] = [_role_identity_block(classification, roles)]
    return report


def _precheck(root: Path, classification: TargetClassification | None = None) -> _Prechecked:
    """Boundary, then bytes, then roles - for one target, as a cohort of one."""
    classification = _classify(root) if classification is None else classification
    return _precheck_cohort([root], [classification])[0]


def _entry_integrity(root: Path, classification: TargetClassification) -> PackageFilesystemResult:
    try:
        result = verify_package(root, classification)
        if (
            type(result) is PackageFilesystemResult
            and type(result.status) is str
            and result.status in (pfs.STATUS_CLEAN, pfs.STATUS_FINDINGS, pfs.STATUS_UNASSESSABLE)
            and not (result.is_clean and (result.findings or result.unassessable))
        ):
            return result
    except _SHAPE_ERRORS:
        pass
    return PackageFilesystemResult(
        pfs.STATUS_UNASSESSABLE, unassessable=(pfs.Finding(CODE_INPUT_INVALID, "integrity unassessable"),)
    )


def _precheck_cohort(paths: list[Path], classifications: list[TargetClassification] | None = None) -> list[_Prechecked]:
    """Boundary, then bytes, then roles across EVERY supplied target, in that order.

    ⚠️ The role verifier is invoked **once**, over the whole cohort, and only for the packages S1
    passed. That is what lets a published consumer and its provider be judged in one command:
    ``check_reference_readiness.py <provider> <consumer>`` is still one operator action, and a
    consumer supplied alone is refused rather than assumed to have a provider somewhere.
    """
    classifications = [_classify(path) for path in paths] if classifications is None else classifications
    checked = [
        _Prechecked(path, str(path), classification, None, None)
        for path, classification in zip(paths, classifications, strict=True)
    ]
    if not unique_root_identities([entry.root_identity for entry in checked]):
        return [replace(entry, binding_valid=False) for entry in checked]
    checked = [
        replace(entry, integrity=_entry_integrity(entry.root, entry.classification))
        if type(entry.classification) is TargetClassification
        and entry.classification.is_safe
        and entry.classification.declares_self_contained
        else entry
        for entry in checked
    ]
    cohort = [
        VerifiedPackage(entry.root, entry.classification, entry.integrity, entry.root_identity)
        for entry in checked
        if type(entry.integrity) is PackageFilesystemResult and entry.integrity.is_clean
    ]
    try:
        results = verify_phase1_role_identity([entry.root for entry in cohort], verified=cohort) if cohort else ()
    except _SHAPE_ERRORS:
        results = ()
    if not isinstance(results, (tuple, list)):
        results = ()
    verdicts = bind_root_results(
        [entry.root_identity for entry in cohort],
        results,
        lambda result: (
            verified_root_binding(result.verified)
            if type(result) is Phase1RoleIdentityResult  # pylint: disable=unidiomatic-typecheck
            else None
        ),
    )
    if verdicts is None:
        return [replace(entry, binding_valid=False) for entry in checked]
    ordered = tuple(verdicts[entry.root_identity] for entry in cohort)
    return [replace(entry, roles=verdicts.get(entry.root_identity), cohort=ordered) for entry in checked]


@dataclass(frozen=True)
class _PackageData:
    """Only already-issued inputs and the canonical answer, not a second data-access authority."""

    status: str
    stage: str | None
    codes: tuple[str, ...]
    handoff: pri.PackageDataAccessHandoff | None = field(default=None, repr=False)
    stored: data_access.DataAccessAssessment | None = None
    assessment: data_access.DataAccessAssessment | None = None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Closed data projection; never the held spec, source values or provider display name."""
        return {
            "ordinal": 0,
            "status": self.status,
            "failed_stage": self.stage,
            "codes": list(self.codes),
            "reason": self.reason,
            "stored": self.stored.to_json() if self.stored is not None else None,
            "assessment": self.assessment.to_json() if self.assessment is not None else None,
        }


def _brief_code(role: Phase1RoleIdentityResult) -> str | None:
    policy = role.brief_policy
    if (
        type(policy) is not pri.BriefPolicy
        or type(policy.numeric_obligation) is not str
        or policy.numeric_obligation not in ("none", "required")
    ):
        return pri.CODE_BRIEF_REPACKAGE
    return None


def _read_package_data(
    role: Phase1RoleIdentityResult, provider: tuple[str, data_access.DataAccessAssessment] | None = None
) -> _PackageData:
    """Consume S2's held facts and strict v3 policy; never reopen/reclassify a spec or earn proof."""
    policy = role.brief_policy
    if _brief_code(role) is not None:
        return _PackageData(STATUS_CANNOT_ESTABLISH, "brief", (pri.CODE_BRIEF_REPACKAGE,))
    handoff = role.data_access_handoff(role.verified.root)
    if type(handoff) is PackageFilesystemResult:
        return _PackageData(STATUS_CANNOT_ESTABLISH, "data_access", handoff.codes() or (CODE_INPUT_INVALID,))
    if type(handoff) is not pri.PackageDataAccessHandoff:
        return _PackageData(STATUS_CANNOT_ESTABLISH, "data_access", (CODE_INPUT_INVALID,))
    stored = None
    try:
        stored = data_access.parse_data_access(handoff.data_access.content.decode("utf-8"))
        if type(stored) is not data_access.DataAccessAssessment:
            raise data_access.DataAccessProjectionError("bad-type")
        assessment = data_access.reconcile_package_data_access(
            stored,
            handoff.facts,
            requested_scope=policy.requested_scope,
            provider=provider,
        )
        if type(assessment) is not data_access.DataAccessAssessment or not data_access._is_data_access_assessment(  # pylint: disable=protected-access
            assessment
        ):  # pylint: disable=protected-access
            raise data_access.DataAccessProjectionError("bad-type")
    except UnicodeError:
        return _PackageData(STATUS_CANNOT_ESTABLISH, "data_access", ("projection-invalid",), reason="unreadable")
    except data_access.DataAccessProjectionError as error:
        reason = error.reason if error.reason in data_access.DATA_ACCESS_REJECTIONS else "unknown-value"
        return _PackageData(
            STATUS_CANNOT_ESTABLISH, "data_access", ("projection-invalid",), stored=stored, reason=reason
        )
    status = {
        **dict.fromkeys((*data_access.DIRECT_ACCEPTED_STATES, "provider_inherited"), STATUS_READY),
        "snapshot_ready": STATUS_READY,
        "blocked": STATUS_FINDINGS,
        "cannot_establish": STATUS_CANNOT_ESTABLISH,
    }[assessment.state]
    return _PackageData(
        status, None if status == STATUS_READY else "data_access", assessment.codes, handoff, stored, assessment
    )


def _data_for_cohort(
    role: Phase1RoleIdentityResult, cohort: tuple[Phase1RoleIdentityResult, ...]
) -> dict[str, _PackageData]:
    """Transport S2's exact ordinal-selected direct provider; no name join or recursive discovery."""
    reads: dict[str, _PackageData] = {}
    provider = None
    if role.dependencies:
        ordinals = [row.provider_ordinal for row in role.dependencies]
        if any(type(index) is not int or not 0 <= index < len(cohort) for index in ordinals) or len(set(ordinals)) != 1:
            return {
                role.verified.root_identity: _PackageData(
                    STATUS_CANNOT_ESTABLISH, "root_binding", (CODE_ROOT_BINDING_INVALID,)
                )
            }
        selected = cohort[ordinals[0]]
        if selected.kind != pri.KIND_DATASOURCE or selected.dependencies or not selected.is_start_ready:
            return {
                role.verified.root_identity: _PackageData(
                    STATUS_CANNOT_ESTABLISH, "root_binding", (CODE_ROOT_BINDING_INVALID,)
                )
            }
        source = resolve_verified_package_source(selected.source_handoff())
        if type(source) is not PackageSourceResult or source.state != "resolved":
            return {
                role.verified.root_identity: _PackageData(
                    STATUS_CANNOT_ESTABLISH, "source", (CODE_ROOT_BINDING_INVALID,)
                )
            }
        read = _read_package_data(selected)
        reads[selected.verified.root_identity] = read
        if read.status == STATUS_READY:
            provider = (data_access.provider_reference(selected.unit), read.assessment)
    reads[role.verified.root_identity] = _read_package_data(role, provider)
    return reads


def _dependency_roots(role: Phase1RoleIdentityResult, roots: tuple[str, ...]) -> tuple[str, ...] | None:
    ordinals = [row.provider_ordinal for row in role.dependencies]
    if any(type(index) is not int or not 0 <= index < len(roots) for index in ordinals):
        return None
    return tuple(roots[index] for index in ordinals)


def _same_integrity(before: PackageFilesystemResult, after: PackageFilesystemResult) -> bool:
    """Compare the existing held authority fields that dataclass equality deliberately omits."""
    return (
        type(after) is PackageFilesystemResult
        and before.has_read_authority()
        and after.has_read_authority()
        and before == after
        and before.root_identity == after.root_identity
        and before.boundary_identity == after.boundary_identity
        and before.manifest == after.manifest
        and before.verified_files == after.verified_files
    )


def _binding_association(  # pylint: disable=too-many-locals,too-many-return-statements
    inspection: binding.PackageBindingInspection,
    roots: tuple[Path, ...],
    cohort: tuple[Phase1RoleIdentityResult, ...],
    reads: dict[str, _PackageData],
) -> str | None:
    """A fresh BOUND of different bytes/roots cannot validate the earlier reference observation."""
    held = inspection.authority
    identities = tuple(str(root) for root in roots)
    original_roots = tuple(role.verified.root_identity for role in cohort)
    if (
        type(held) is not binding._BindingInputs  # pylint: disable=protected-access
        or tuple(str(root) for root in held.roots) != identities
        or len(held.packages) != len(roots)
    ):
        return CODE_ROOT_BINDING_INVALID
    fresh = bind_root_results(identities, held.roles, lambda role: verified_root_binding(role.verified))
    original = bind_root_results(original_roots, cohort, lambda role: verified_root_binding(role.verified))
    if fresh is None or original is None or any(identity not in original for identity in identities):
        return CODE_ROOT_BINDING_INVALID
    for identity, package in zip(identities, held.packages, strict=True):
        before, after = original[identity], fresh[identity]
        snapshot = package.snapshot
        if not snapshot.verified.is_bound_to(identity):
            return CODE_ROOT_BINDING_INVALID
        if not all(
            (
                _same_integrity(before.verified.integrity, after.verified.integrity),
                _same_integrity(before.verified.integrity, snapshot.verified.integrity),
                before == after,
                before.brief_policy == after.brief_policy,
                before.evidence == after.evidence,
                _dependency_roots(before, original_roots) == _dependency_roots(after, identities),
                snapshot.manifest == before.verified.integrity.manifest.content,
            )
        ):
            return CODE_CHANGED
        read = reads.get(identity)
        if read is not None and (
            read.handoff is None
            or read.handoff.migration_spec.content != snapshot.spec
            or read.handoff.data_access.content != package.members.get(pri.DATA_ACCESS_NAME)
            or read.stored != snapshot.projection
        ):
            return CODE_CHANGED
    return None


def _binding_roots(root: Path, cohort: tuple[Phase1RoleIdentityResult, ...]) -> tuple[Path, ...]:
    """Transport only this exact target's typed S2 provider ordinal, never the whole datasource set."""
    if type(cohort) is not tuple or any(
        type(role) is not Phase1RoleIdentityResult or type(role.verified) is not VerifiedPackage for role in cohort
    ):
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    identities = tuple(role.verified.root_identity for role in cohort)
    bound = bind_root_results(identities, cohort, lambda role: verified_root_binding(role.verified))
    role = bound.get(str(root)) if bound is not None else None
    if role is None or not _typed_roles(role) or not role.is_start_ready or type(role.topology) is not str:
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    if role.topology in (pri.TOPOLOGY_STANDALONE_DATASOURCE, pri.TOPOLOGY_PUBLISHED_PROVIDER):
        if role.kind != pri.KIND_DATASOURCE or role.dependencies:
            raise ValueError(CODE_ROOT_BINDING_INVALID)
        return (root,)
    if role.kind != pri.KIND_WORKBOOK:
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    if role.topology == pri.TOPOLOGY_OWNED_MODEL:
        if role.dependencies:
            raise ValueError(CODE_ROOT_BINDING_INVALID)
        return (root,)
    if role.topology != pri.TOPOLOGY_PUBLISHED_CONSUMER or not role.dependencies:
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    ordinals = [row.provider_ordinal for row in role.dependencies]
    if (
        any(row.state != pri.STATE_RESOLVED for row in role.dependencies)
        or any(
            type(index) is not int or not 0 <= index < len(cohort) or identities[index] == str(root)
            for index in ordinals
        )
        or len(set(ordinals)) != 1
    ):
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    provider = cohort[ordinals[0]]
    if (
        not _typed_roles(provider)
        or not provider.is_start_ready
        or provider.kind != pri.KIND_DATASOURCE
        or provider.topology != pri.TOPOLOGY_PUBLISHED_PROVIDER
        or provider.dependencies
    ):
        raise ValueError(CODE_ROOT_BINDING_INVALID)
    return provider.verified.root, root


def _binding_baseline(
    root: Path, cohort: tuple[Phase1RoleIdentityResult, ...]
) -> tuple[Phase1RoleIdentityResult, ...] | None:
    """Ask S2 for the inspector's reduced cohort, while retaining the original bytes and edge choices.

    S2 contextualizes a datasource as published_provider only when a consumer is present. The
    inspector must not receive workbook consumers as providers, so copying that topology comparison
    here would be a second S2 policy. Reuse S2, then bind its observation to the original snapshot.
    """
    roots = _binding_roots(root, cohort)
    identities = tuple(map(str, roots))
    originals = {role.verified.root_identity: role for role in cohort}
    results = pri.verify_phase1_role_identity(roots, verified=[originals[key].verified for key in identities])
    mapped = bind_root_results(identities, results, lambda role: verified_root_binding(role.verified))
    if mapped is None:
        return None
    original_roots = tuple(role.verified.root_identity for role in cohort)
    for identity, current in mapped.items():
        before = originals[identity]
        if not all(
            (
                _same_integrity(before.verified.integrity, current.verified.integrity),
                before.roles == current.roles,
                before.source_identity == current.source_identity,
                before.brief_policy == current.brief_policy,
                before.authorized_limitations == current.authorized_limitations,
                _dependency_roots(before, original_roots) == _dependency_roots(current, identities),
            )
        ):
            return None
    return tuple(mapped[key] for key in identities)


def _inspect_package(
    root: Path, cohort: tuple[Phase1RoleIdentityResult, ...], reads: dict[str, _PackageData]
) -> tuple[str, tuple[str, ...], dict[str, Any]]:
    """Inspect only: never bind, sanitize, rewrite, publish or trust a stored successful inspection."""
    providers = _binding_roots(root, cohort)[:-1]
    result = binding.bind_package(str(root), inspect=True, sanitize=False, provider_packages=tuple(map(str, providers)))
    if (
        type(result) is not binding.PackageBindingResult
        or type(result.exit_code) is not int
        or result.exit_code not in (0, 1, 3, 130)
        or not valid_source_codes(result.codes)
    ):
        return STATUS_CANNOT_ESTABLISH, (CODE_INPUT_INVALID,), {"ordinal": 0, "codes": [CODE_INPUT_INVALID]}
    row = {"ordinal": 0, "exit_code": result.exit_code, "codes": list(result.codes), "inspection": None}
    inspection = result.inspection
    if type(inspection) is binding.PackageBindingInspection and inspection.state in (
        "BOUND",
        "UNBOUND",
        "NOT_APPLICABLE",
    ):
        row["inspection"] = inspection.as_dict()
    if result.exit_code:
        status = STATUS_FINDINGS if result.exit_code == 1 else STATUS_CANNOT_ESTABLISH
        return status, result.codes, row
    if (
        type(inspection) is not binding.PackageBindingInspection
        or inspection.state not in ("BOUND", "NOT_APPLICABLE")
        or result.outcome != "unchanged"
        or inspection.codes != (f"binding_{inspection.state.lower()}",)
    ):
        return STATUS_CANNOT_ESTABLISH, (CODE_INPUT_INVALID,), row
    code = _binding_association(inspection, (*providers, root), cohort, reads)
    return (STATUS_CANNOT_ESTABLISH, (code,), row) if code else (STATUS_READY, (), row)


def _source_associated(root: Path, handoff: PackageSourceInput, source: PackageSourceResult) -> bool:
    """The returned source must still be the issued raw role, not just carry a resolved label."""
    return all(
        (
            type(source.relative_path) is PurePosixPath,
            not source.codes and valid_source_codes(source.codes),
            source.kind == handoff.kind,
            source.sha256 == handoff.asset_sha256,
        )
    ) and (
        source.relative_path.as_posix() == handoff.asset_path
        and exact_root_matches(source.path, str(root.joinpath(*source.relative_path.parts)))
    )


def _scan_verified_package(
    root: Path,
    root_identity: str,
    roles: Phase1RoleIdentityResult | None,
    require_validation_grade: bool,
    *,
    cohort: tuple[Phase1RoleIdentityResult, ...] = (),
) -> dict[str, Any]:
    """Project the bound source before entering any source, report or evidence reader."""
    try:
        handoff = roles.source_handoff() if roles is not None else None
        if (
            not exact_root_matches(root, root_identity)
            or handoff is not None
            and handoff.root_identity != root_identity
        ):
            return _root_binding_refused(root)
        source = resolve_verified_package_source(handoff)
    except _SHAPE_ERRORS:
        return _package_refusal(root, "source", (CODE_INPUT_INVALID,))
    unit = roles.unit if roles is not None and roles.unit is not None else root.name
    if type(source) is not PackageSourceResult or source.state not in ("resolved", "blocked", "cannot_establish"):
        return _package_refusal(root, "source", (CODE_INPUT_INVALID,))
    if source.state == "resolved" and not _source_associated(root, handoff, source):
        source = PackageSourceResult("cannot_establish", codes=(CODE_HANDOFF_INVALID,))
    if source.state != "resolved":
        status = STATUS_FINDINGS if source.state == "blocked" else STATUS_CANNOT_ESTABLISH
        detail = f"package source {source.state}: {', '.join(source.codes)} - no source or evidence was read"
        report = _merge(root, [UnitResult(unit=unit, status=status, detail=detail)], [], [])
        _package_verdict(report, status, "source", source.codes)
    else:
        report = _scan_package_source(root, roles, source, cohort or (roles,), require_validation_grade)
    report["package_source"] = [{"ordinal": 0, "unit": unit, **source.as_dict()}]
    return report


def _typed_reference(report: dict[str, Any]) -> bool:
    """Validate the existing result vocabulary, never substitute another evidence/grade policy."""
    if type(report) is not dict or report.get("status") not in _REFERENCE_STATES:
        return False
    units = report.get("units")
    if type(units) is not list or not units:
        return False
    return all(
        type(unit) is dict
        and unit.get("status") in _REFERENCE_STATES
        and type(unit.get("pages")) is list
        and all(
            type(page) is dict and page.get("readiness") in (READY, BLIND, UNVERIFIABLE, INSUFFICIENT_GRADE)
            for page in unit["pages"]
        )
        for unit in units
    )


def _scan_package_source(
    root: Path,
    roles: Phase1RoleIdentityResult,
    source: PackageSourceResult,
    cohort: tuple[Phase1RoleIdentityResult, ...],
    require_validation_grade: bool,
) -> dict[str, Any]:
    try:
        reads = _data_for_cohort(roles, cohort)
        read = reads[str(root)]
        projection = read.as_dict()
    except _SHAPE_ERRORS:
        return _package_refusal(root, "data_access", (CODE_INPUT_INVALID,))
    if read.status != STATUS_READY:
        report = _package_refusal(root, read.stage, read.codes, read.status)
    else:
        report = _reference_then_binding(root, roles, source, cohort, reads, require_validation_grade)
    report["package_data_access"] = [projection]
    return report


def _warn_hidden_tooltips(report: dict[str, Any], records: tuple[PackageEvidence, ...]) -> bool:
    """Only missing standalone captures may warn; even refused or rejected names veto absence."""
    units = report["units"]
    if len(units) != 1 or units[0]["status"] != STATUS_FINDINGS:
        return False
    pages = units[0]["pages"]
    gaps = [page for page in pages if page["readiness"] != READY]
    if not gaps or not any(p.get("_visible") and p["readiness"] == READY and p["evidence"] == "present" for p in pages):
        return False
    candidates = [
        evidence_reader.reference_candidate(record.entry, record.state)
        if record.origin == "reference"
        else oid.Candidate(names=(record.entry.get("view_name") or record.entry.get("view_url_name") or "",))
        for record in records
    ]
    if not all(
        page.get("_hidden_tooltip")
        and page["readiness"] == BLIND
        and page["evidence"] == "absent"
        and not oid.name_lookalikes(oid.ObjectIdentity(KIND_WORKSHEET, page["source_object"]), candidates)
        for page in gaps
    ):
        return False
    for page in gaps:
        page["warning"] = TOOLTIP_WARNING
    return True


def _reference_then_binding(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    root: Path,
    roles: Phase1RoleIdentityResult,
    source: PackageSourceResult,
    cohort: tuple[Phase1RoleIdentityResult, ...],
    reads: dict[str, _PackageData],
    require_validation_grade: bool,
) -> dict[str, Any]:
    try:
        baseline = _binding_baseline(root, cohort)
        if baseline is None:
            return _package_refusal(root, "binding", (CODE_CHANGED,))
    except _SHAPE_ERRORS:
        return _package_refusal(root, "binding", (CODE_ROOT_BINDING_INVALID,))
    try:
        report = _scan_safe_target(
            root,
            explicit_source=None,
            reference_dir=None,
            oracle_dir=None,
            require_validation_grade=require_validation_grade,
            package_roles=roles,
            package_source=source,
        )
        if not _typed_reference(report):
            return _package_refusal(root, "reference", (CODE_INPUT_INVALID,))
        if report["status"] not in _REFERENCE_SUCCESS and not (
            report["status"] == STATUS_FINDINGS
            and not require_validation_grade
            and source.kind == "workbook"
            and _warn_hidden_tooltips(report, roles.evidence)
        ):
            return _package_verdict(report, report["status"], "reference", (f"reference_{report['status'].lower()}",))
    except _SHAPE_ERRORS:
        return _package_refusal(root, "reference", (CODE_INPUT_INVALID,))
    try:
        status, codes, inspection = _inspect_package(root, baseline, reads)
    except _SHAPE_ERRORS:
        status, codes, inspection = STATUS_CANNOT_ESTABLISH, (CODE_INPUT_INVALID,), {"ordinal": 0, "inspection": None}
    report["package_binding"] = [inspection]
    return _package_verdict(
        report,
        STATUS_START_READY if status == STATUS_READY else status,
        None if status == STATUS_READY else "binding",
        codes,
    )


def _scan_safe_target(  # pylint: disable=too-many-arguments
    root: Path,
    *,
    explicit_source: Path | None,
    reference_dir: Path | None,
    oracle_dir: Path | None,
    require_validation_grade: bool,
    package_roles: Phase1RoleIdentityResult | None = None,
    package_source: PackageSourceResult | None = None,
) -> dict[str, Any]:
    """Assess a cleared target; package source and identity come only from the preceding handoff.

    The ordinary branch retains its explicit-source, handover and ancestor compatibility. Packages
    reuse the same page/evidence grading with an S2 identity, never the legacy resolver or rehasher.
    """
    package_identity = None
    if package_roles is not None and package_source is not None:
        assert package_roles.source_identity is not None  # Required by the resolved handoff.
        package_identity = UnitIdentity(
            name=package_roles.unit,
            source_path=package_source.path,
            source_sha256=package_source.sha256,
            workbook_luid=package_roles.source_identity.tableau_luid if package_source.kind == "workbook" else None,
            revision=package_roles.source_identity.revision,
        )
    else:
        root = root.resolve()
    evidence, rejected = (
        _collect_package_evidence(package_roles.evidence)
        if package_roles is not None
        else _collect_evidence(root, reference_dir, oracle_dir)
    )
    engine_report = _engine_report(root)
    reports = shipping_reports(root)

    if not reports and engine_report is None:
        return _merge(
            root,
            [_cannot(root.name, "no shipping report and no engine report.json found - nothing was measured")],
            evidence,
            rejected,
        )
    units = [
        assess_unit(
            root,
            report,
            engine_report,
            evidence,
            explicit_source,
            require_validation_grade,
            package_identity=package_identity,
        )
        for report in reports
    ]
    units.extend(_units_without_reports(engine_report, reports))
    if not units:
        unit = _empty_bundle_unit(root, engine_report)
        if package_identity is not None:
            unit.unit = package_identity.name
        units = [unit]
    if package_source is not None:
        for unit in units:
            unit.source = package_source.relative_path.as_posix()
            unit.detail = unit.detail.replace(str(package_source.path), unit.source)
    # Exclusivity is enforced ONCE, across every unit's rows. Round-4 finding: running it inside each
    # unit let the same render satisfy one page in each of two units and report READY 2/2.
    _enforce_exclusivity([row for unit in units for row in unit.pages])
    for unit in units:
        if unit.status == STATUS_READY and any(row["readiness"] != READY for row in unit.pages):
            unit.status = STATUS_FINDINGS
            ready = sum(1 for row in unit.pages if row["readiness"] == READY)
            unit.detail = f"{ready}/{len(unit.pages)} expected page(s) ready"
    return _merge(root, units, evidence, rejected)


def _merge(
    root: Path, units: list[UnitResult], evidence: list[Evidence], rejected: list[RejectedEvidence]
) -> dict[str, Any]:
    """Roll per-unit verdicts into one report, keeping every count visible."""
    pages = [page for unit in units for page in unit.pages]
    findings = [page for page in pages if page["readiness"] != READY]
    evidenced = [page for page in pages if page["evidence"] == "present"]
    graded = {page["grade"] for page in evidenced}
    if any(unit.status == STATUS_FINDINGS for unit in units):
        status = STATUS_FINDINGS
    elif any(unit.status == STATUS_CANNOT_ESTABLISH for unit in units):
        status = STATUS_CANNOT_ESTABLISH
    elif units and all(unit.status == STATUS_NOT_APPLICABLE for unit in units):
        status = STATUS_NOT_APPLICABLE
    else:
        status = STATUS_READY
    return {
        "id": "reference-readiness",
        "status": status,
        "target": str(root),
        # One block per target whose package integrity was ASSESSED (#562 S1). Always a list, and
        # empty for an ordinary target or an unsafe root, so "not a package" and "a package that
        # verified clean" are distinguishable rather than both being an absent key. `scan` fills it;
        # `_merge_scans` concatenates every target's, which is what a first-report-wins merge lost.
        "package_integrity": [],
        # One block per target whose ROLES and identity were assessed (#562 S2). Same shape and same
        # reason as the field above: it says "assessed, and this is what was found", so an absent
        # entry means "not a package" rather than "a package with nothing wrong".
        "role_identity": [],
        "package_source": [],
        "package_data_access": [],
        "package_binding": [],
        "package_readiness": [],
        "packages_scanned": 0,
        "packages_start_ready": 0,
        "packages_cannot_establish": 0,
        "units_scanned": len(units),
        "units_ready": sum(1 for unit in units if unit.status == STATUS_READY),
        "units_not_applicable": sum(1 for unit in units if unit.status == STATUS_NOT_APPLICABLE),
        "units_cannot_establish": sum(1 for unit in units if unit.status == STATUS_CANNOT_ESTABLISH),
        "pages_expected": len(pages),
        "pages_ready": len(pages) - len(findings),
        "pages_blind": sum(1 for page in pages if page["readiness"] == BLIND),
        "pages_unverifiable": sum(1 for page in pages if page["readiness"] == UNVERIFIABLE),
        "pages_insufficient_grade": sum(1 for page in pages if page["readiness"] == INSUFFICIENT_GRADE),
        "pages_emitted": sum(1 for page in pages if page["page_status"] == PAGE_EMITTED),
        "pages_dropped_explained": sum(1 for page in pages if page["page_status"] == PAGE_DROPPED_EXPLAINED),
        "pages_dropped_unexplained": sum(1 for page in pages if page["page_status"] == PAGE_DROPPED_UNEXPLAINED),
        # Pages that HAVE a render and cannot use it because its revision was never established.
        # ⚠️ Counted from the rows that end UNVERIFIABLE for that reason, not from every row carrying
        # a `revision` field: the earlier version counted four pages that exclusivity had already
        # turned unverifiable, so a counter describing one population reported another.
        "pages_revision_unconfirmed": sum(
            1 for page in pages if page["readiness"] == UNVERIFIABLE and page.get("revision") == REVISION_UNCONFIRMED
        ),
        "evidence_records": len(evidence),
        "evidence_untyped": sum(1 for item in evidence if item.kind == KIND_UNKNOWN),
        "evidence_untyped_names": sorted({item.name for item in evidence if item.kind == KIND_UNKNOWN}),
        # The route census, summed over units. Admissions are per-route so "admitted because a LUID
        # matched" is never confused with "admitted because two display names happened to agree", and
        # refusals are counted so a foreign render is visibly refused rather than silently absent.
        "evidence_attributed": _census(units),
        "evidence_rejected": [
            {"name": item.name, "origin": item.origin, "path": item.path, "reason": item.reason} for item in rejected
        ],
        "grades_present": sorted(graded),
        # True only when EVERY evidenced page is validation-grade. `any` would let one good capture
        # silence the ceiling warning for every other page - round-1 finding 7.
        "all_evidence_validation_grade": bool(evidenced) and graded == {GRADE_VALIDATION},
        "units": [
            {
                "unit": unit.unit,
                "status": unit.status,
                "detail": unit.detail,
                "report": unit.report_dir,
                "source": unit.source,
                "pages": unit.pages,
                "attribution": unit.attribution,
            }
            for unit in units
        ],
    }


def _census(units: list[UnitResult]) -> dict[str, int]:
    """Every unit's attribution census, summed. Keys are always present, so a zero is visible."""
    total = dict.fromkeys((*oid.WB_ROUTES, oid.WB_CONFLICT, oid.WB_FOREIGN, oid.WB_UNKNOWN), 0)
    for unit in units:
        for route, count in unit.attribution.items():
            total[route] = total.get(route, 0) + count
    return total


GRADE_CEILING_NOTE = (
    "  GRADE CEILING: not every page carries validation_grade. Thumbnails support layout only; "
    "manual bundle screenshots and default-state renders support layout and text. "
    "READY is not fidelity sign-off."
)


def render(report: dict[str, Any], *, verbose: bool = False) -> str:
    """Human-readable verdict, matching the sibling offline gates."""
    if report.get("package_readiness"):
        lines = [f"PHASE-1 PACKAGE READINESS: {report['status']}"]
        for row in report["package_readiness"]:
            lines.append(
                f"  target {row['ordinal']}: {row['status']}; stage={row['failed_stage'] or 'complete'}; "
                f"codes={','.join(row['codes']) or 'none'}"
            )
            if row.get("guidance"):
                lines.append(f"    {row['guidance']}")
        lines.append(
            f"  Reference: {report['pages_ready']}/{report['pages_expected']} pages; "
            f"cannot-establish packages={report['packages_cannot_establish']}. "
            "START_READY is input readiness, not COMPLETE or fidelity sign-off. BOUND remains UNVALIDATED."
        )
        for unit in report["units"]:
            for page in unit["pages"]:
                if "warning" in page:
                    lines.append(f"  WARNING {unit['unit']} {page['page_id']}: {page['warning']}")
        if report["pages_expected"] and not report["all_evidence_validation_grade"]:
            lines.append(GRADE_CEILING_NOTE)
        return "\n".join(lines)
    lines = [
        f"REFERENCE READINESS: {report['status']} - {report['pages_ready']}/{report['pages_expected']} "
        f"expected page(s) ready across {report['units_scanned']} unit(s); "
        f"{report['pages_blind']} blind, {report['pages_unverifiable']} unverifiable, "
        f"{report['pages_insufficient_grade']} below the required grade, "
        f"{report['pages_dropped_unexplained']} dropped with no engine explanation "
        f"({report['pages_dropped_explained']} explained)."
    ]
    for unit in report["units"]:
        lines.append(f"  [{unit['status']}] {unit['unit']}: {unit['detail']}")
        lines.extend(_render_page(page) for page in unit["pages"] if verbose or page["readiness"] != READY)
    lines.extend(
        f"  [REJECTED EVIDENCE] {item['name']!r} ({item['origin']}): {item['reason']}"
        for item in report["evidence_rejected"]
    )
    if report["evidence_untyped"]:
        # Round-3 finding 1: rather than let a grade flag stand in for an object type, say plainly
        # that these records were read and why they cannot count. A route that works by guessing is
        # worse than one that is honestly unavailable and says how to make it available.
        lines.append(
            f"  [UNTYPED EVIDENCE] {report['evidence_untyped']} render(s) carry no object type "
            f"({', '.join(report['evidence_untyped_names'][:4])}) - {MANUAL_KIND_HINT}"
        )
    lines.extend(_render_attribution(report))
    if report["status"] == STATUS_CANNOT_ESTABLISH:
        lines.append(
            "  CANNOT_ESTABLISH is NOT a pass: this gate formed no opinion, so an agent starting "
            "here would be building blind with nothing to compare against."
        )
    if report["pages_expected"] and not report["all_evidence_validation_grade"]:
        lines.append(GRADE_CEILING_NOTE)
    if not verbose and report["pages_ready"]:
        lines.append("  Run with --verbose to list the pages that ARE ready and their grades.")
    return "\n".join(lines)


def _render_attribution(report: dict[str, Any]) -> list[str]:
    """Say how evidence was attributed, INCLUDING the refusals.

    Reported unconditionally when any candidate render was seen: a silent refusal is
    indistinguishable from a render that was never captured, and that ambiguity is what let issue
    #450's inert guard look like a working one for six review rounds.
    """
    census = report.get("evidence_attributed") or {}
    lines: list[str] = []
    if sum(census.values()):
        admitted = ", ".join(f"{route}={census.get(route, 0)}" for route in oid.WB_ROUTES)
        lines.append(
            f"  [ATTRIBUTION] admitted by {admitted}; refused {census.get(oid.WB_FOREIGN, 0)} as another "
            f"workbook's, {census.get(oid.WB_CONFLICT, 0)} whose own machine identities contradict each "
            f"other, {census.get(oid.WB_STALE, 0)} as a different build and "
            f"{census.get(oid.WB_UNKNOWN, 0)} with no identity this unit can answer "
            "(counts are per unit-and-record, so one shared capture is weighed against every unit)."
        )
    unconfirmed = report.get("pages_revision_unconfirmed") or 0
    if unconfirmed:
        lines.append(
            f"  [REVISION NOT ESTABLISHED] {unconfirmed} ready page(s) rest on a render tied to this "
            "workbook by LUID or name, which says WHICH workbook a picture is of and never WHICH "
            'BUILD. Only a source-sha match, or `source-provenance.json` reporting `match: "sha256"`, '
            "proves the capture depicts the revision you are migrating."
        )
    return lines


def _render_page(page: dict[str, Any]) -> str:
    """One page line: source object, its type, and what is (or is not) known about it."""
    label = f"    - {page['source_type']} {page['source_object']!r} -> {page['page_id']}"
    if page["page_status"] == PAGE_DROPPED_UNEXPLAINED:
        return f"{label}: NO PAGE EMITTED and the engine gave no reason - conversion gap"
    if page["page_status"] == PAGE_DROPPED_EXPLAINED:
        return f"{label}: no page, accounted for ({page.get('engine_reason', '')})"
    if page["readiness"] == BLIND:
        return f"{label}: BLIND - no reference render, so a fidelity bug here is unfalsifiable"
    if page["readiness"] == UNVERIFIABLE:
        return f"{label}: UNVERIFIABLE - {page['matched_by']}"
    if page["readiness"] == INSUFFICIENT_GRADE:
        return f"{label}: INSUFFICIENT GRADE - [{page['grade']}] below the required validation-grade bar"
    return f"{label}: ready [{page['grade']}] via {page['matched_by']}"


def _public_package_report(report: dict[str, Any]) -> dict[str, Any]:
    """Retain reference rows/grades/counts, but never publish package/customer names or host locations."""
    public = dict(report, target="package", identities_redacted=True)
    public["units"] = [
        {
            **unit,
            "unit": f"unit-{index}",
            "detail": ", ".join(report["package_readiness"][0]["codes"])
            if len(report["package_readiness"]) == 1 and report["package_readiness"][0]["codes"]
            else f"reference_{unit['status'].lower()}",
            "report": None,
            "source": None,
            "pages": [
                {
                    **{
                        key: page[key]
                        for key in (
                            "readiness",
                            "grade",
                            "evidence",
                            "page_status",
                            "source_type",
                            "revision",
                            "render_key",
                            "warning",
                        )
                        if key in page
                    },
                    "page_id": f"page-{ordinal}",
                    "source_object": f"object-{ordinal}",
                }
                for ordinal, page in enumerate(unit["pages"])
            ],
        }
        for index, unit in enumerate(report["units"])
    ]
    public["evidence_untyped_names"] = [f"record-{index}" for index, _ in enumerate(report["evidence_untyped_names"])]
    public["evidence_rejected"] = [
        {"name": f"record-{index}", "origin": row["origin"], "path": None, "reason": "reference_evidence_rejected"}
        for index, row in enumerate(report["evidence_rejected"])
    ]
    public["package_source"] = [
        {**row, "unit": f"package-{row['ordinal']}", "path": None} for row in report["package_source"]
    ]
    public["package_integrity"] = [
        {
            **row,
            "unit": f"package-{row['ordinal']}",
            **{
                key: [
                    {field: finding[field] for field in ("code", "ordinal") if field in finding} for finding in row[key]
                ]
                for key in ("findings", "unassessable")
            },
        }
        for row in report["package_integrity"]
    ]
    public["role_identity"] = [
        {
            **row,
            "unit": f"package-{row['ordinal']}",
            "roles": [
                {**role, "paths": [f"member-{index}" for index, _ in enumerate(role["paths"])]} for role in row["roles"]
            ],
            "source_identity": {key: row["source_identity"][key] for key in ("kind", "sha256")}
            if row["source_identity"] is not None
            else None,
            "dependencies": [
                {"state": dependency["state"], "code": dependency["code"]} for dependency in row["dependencies"]
            ],
        }
        for row in report["role_identity"]
    ]
    public["package_binding"] = [
        {
            **row,
            "inspection": {
                **row["inspection"],
                "parameters": [
                    {
                        key: parameter[key]
                        for key in (
                            "parameter_ordinal",
                            "parameter_identity",
                            "trailing_separator",
                            "current_root_match",
                            "placeholder",
                            "target_exists",
                            "codes",
                        )
                        if key in parameter
                    }
                    for parameter in row["inspection"]["parameters"]
                ],
            }
            if row.get("inspection") is not None
            else None,
        }
        for row in report["package_binding"]
    ]
    return public


def _emit_json_stdout(report: dict[str, Any]) -> bool:
    """Serialize before emission; failures disclose only a fixed code and never open a file."""
    emitting = False
    try:
        document = json.dumps(report, indent=2) + "\n"
        emitting = True
        if sys.stdout is None or sys.stdout.write(document) != len(document):
            raise OSError("incomplete stdout write")
        sys.stdout.flush()
    except (TypeError, ValueError, OverflowError, RecursionError, OSError):
        # A shutdown retry of the failed buffered stream must not replace exit 3 or leak native errors.
        if emitting:
            sys.stdout = None
        try:
            if sys.stderr is not None:
                sys.stderr.write("readiness_output_unwritable\n")
                sys.stderr.flush()
        except (OSError, ValueError):
            sys.stderr = None
        return False
    return True


def _model_expectation(checked: _Prechecked) -> bytes:
    """Describe this verified post-bind instance, never the in-process read authority itself."""
    role = checked.roles
    if not checked.binding_valid or role is None or not _typed_roles(role) or not role.is_start_ready:
        raise ValueError("Package role not established")
    if role.kind != pri.KIND_DATASOURCE or role.topology != pri.TOPOLOGY_STANDALONE_DATASOURCE or role.dependencies:
        raise ValueError("Not a standalone datasource")
    if not role.verified or not role.verified.is_bound_to(checked.root_identity) or not role.unit:
        raise ValueError("Model root not established")
    if not role.brief_policy or role.brief_policy.requested_scope != "model_only":
        raise ValueError("Expected a model-only brief")
    if not role.source_identity or not role.source_identity.tableau_luid or not role.source_identity.sha256:
        raise ValueError("Standalone model identity not established")
    integrity = role.verified.integrity
    if not integrity.has_read_authority() or not integrity.manifest or not integrity.boundary_identity:
        raise ValueError("Package identity not established")
    return json.dumps(
        {
            "unit": role.unit,
            "luid": role.source_identity.tableau_luid,
            "sha256": role.source_identity.sha256,
            "boundary": integrity.boundary_identity,
            "manifest": integrity.manifest.sha256,
            "members": sorted((m.relative_path, m.sha256, m.file_identity) for m in integrity.verified_files),
        },
        separators=(",", ":"),
    ).encode("ascii")


def model_expectation(root: Path, unit: str, luid: str, digest: str) -> bytes:
    """Capture the issued model only while the caller holds the publication transaction."""
    checked = _precheck(root)
    expected = _model_expectation(checked)
    role = checked.roles
    if role.unit != unit or role.source_identity.tableau_luid != luid or role.source_identity.sha256 != digest:
        raise ValueError("Package does not match the commissioned source")
    return expected


def _check_commissioned_model(root: Path) -> int:
    """Compare private expectations inside the checker, before disclosing a redacted verdict."""
    try:
        with data_access.gate_transaction(root, timeout=data_access.TX_READER_TIMEOUT):
            before = _precheck(root)
            current = _model_expectation(before)
            # Compare exact canonical bytes. No extra fields, duplicate keys or unbounded stdin.
            if sys.stdin.buffer.read(len(current) + 1) != current:
                raise ValueError("Package replaced")
            report = scan(root, prechecked=before)
            after = _precheck(root)
            if _model_expectation(after) != current or not _same_integrity(
                before.roles.verified.integrity, after.roles.verified.integrity
            ):
                raise ValueError("Package changed")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
        report = _public_package_report(_package_refusal(root, "role_identity", (CODE_CHANGED,)))
    if not _emit_json_stdout(report):
        return EXIT_CANNOT_ESTABLISH
    if report["status"] == STATUS_FINDINGS:
        return EXIT_FINDINGS
    return EXIT_OK if report["status"] == STATUS_START_READY else EXIT_CANNOT_ESTABLISH


def main(argv: list[str] | None = None) -> int:  # pylint: disable=too-many-branches
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", type=Path, help="engine bundle folder(s) or migration unit(s)")
    parser.add_argument("--source", type=Path, help="the Tableau .twb/.twbx for an ordinary non-package target only")
    parser.add_argument("--reference", type=Path, help="reference/ folder holding manifest.json")
    parser.add_argument("--oracle", type=Path, help="oracle folder holding oracle-manifest.json")
    parser.add_argument(
        "--require-validation-grade",
        action="store_true",
        help="treat anything below validation_grade as a finding (default: layout/text grade is enough to start)",
    )
    parser.add_argument("--json", metavar="-", help="emit JSON on stdout; only '-' is accepted (no file output)")
    parser.add_argument("--quiet", action="store_true", help="suppress default rendering, not explicit --json -")
    parser.add_argument("--verbose", action="store_true", help="also list the pages that are ready")
    parser.add_argument("--commissioned-model", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.json is not None and args.json != "-":
        parser.error("readiness_json_file_output_removed: use --json -")
    if not args.paths:
        parser.error("give a bundle or migration-unit path")
    if args.commissioned_model:
        piped = sys.stdin is not None and not sys.stdin.isatty()
        if (
            len(args.paths) != 1
            or not args.paths[0].is_absolute()
            or args.json != "-"
            or any((args.source, args.reference, args.oracle, args.require_validation_grade, args.verbose))
            or not piped
        ):
            parser.error("expected a single commissioned package and private input")
        return _check_commissioned_model(args.paths[0])

    classifications = [_classify(path) for path in args.paths]
    if args.source is not None and any(classification.is_package for classification in classifications):
        parser.error("--source is supported only for ordinary non-package targets")
    package_roots = [
        path for path, classification in zip(args.paths, classifications, strict=True) if classification.is_package
    ]
    # Keep original classifications and caller order, expanding plain relative package paths without resolving aliases.
    paths = [
        Path.cwd() / path if classification.declares_self_contained and not path.is_absolute() else path
        for path, classification in zip(args.paths, classifications, strict=True)
    ]
    refusals = {
        index: _unsafe_target(path, classification)
        for index, (path, classification) in enumerate(zip(args.paths, classifications, strict=True))
        if not classification.is_safe
    }
    if not refusals:
        # ⚠️ Only reached once EVERY target classified safe. These are following checks - `is_dir()`
        # and `is_file()` both dereference - and `parser.error` echoes the supplied path, so running
        # them ahead of classification is what let a package-shaped target with no boundary exit 2
        # with its own (possibly customer-bearing) path in the message instead of a typed exit 3.
        for path, classification in zip(args.paths, classifications, strict=True):
            if classification.inherits_ancestor_evidence and not path.is_dir():
                parser.error(f"{path} is not a directory")
        if args.source is not None and not args.source.is_file():
            parser.error(f"--source {args.source} is not a file")

    # ⚠️ The whole cohort is pre-checked HERE, in one pass, before any target is scanned: roles and
    # published-provider closure are properties of the SET, so judging them one target at a time
    # would make `<provider> <consumer>` mean something different from two separate commands.
    prechecked = _precheck_cohort(paths, classifications)
    reports = [
        refusals.get(index)
        or scan(
            path,
            explicit_source=args.source,
            reference_dir=args.reference,
            oracle_dir=args.oracle,
            require_validation_grade=args.require_validation_grade,
            prechecked=prechecked[index],
        )
        for index, path in enumerate(paths)
    ]
    merged = reports[0] if len(reports) == 1 else _merge_scans(reports)
    if package_roots:
        merged = _public_package_report(merged)
    if args.json == "-" or (package_roots and len(package_roots) == len(paths) and not args.quiet):
        if not _emit_json_stdout(merged):
            return EXIT_CANNOT_ESTABLISH
    elif not args.quiet:
        print(render(merged, verbose=args.verbose))
    # There is deliberately no --warn-only: see the module docstring. An entry gate that can be asked
    # to say yes is not an entry gate, and the flag was measured returning 0 on CANNOT_ESTABLISH.
    if merged["status"] == STATUS_FINDINGS:
        return EXIT_FINDINGS
    if merged["status"] == STATUS_CANNOT_ESTABLISH:
        return EXIT_CANNOT_ESTABLISH
    return EXIT_OK if merged["status"] in (*_REFERENCE_SUCCESS, STATUS_START_READY) else EXIT_CANNOT_ESTABLISH


def _merge_scans(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine several bundle scans, preserving the per-unit rows and the status precedence.

    ⚠️ **Every integer counter is summed BY CONSTRUCTION.** This is the third instance of one class in
    this PR - `evidence_attributed` zeroed on merge (round-1 MEDIUM 2), then
    `pages_revision_unconfirmed` did the same because it was added after the hand-written key list
    (round-3 B-C). Patching a third key by name would guarantee a fourth, so the list is gone: any
    ``int`` value in a single-scan report is summed, which means a counter added tomorrow is summed
    tomorrow. ``bool`` is excluded explicitly because it is an ``int`` subclass and
    ``all_evidence_validation_grade`` must stay a conjunction, not a tally.
    """
    merged = dict(reports[0])
    merged["target"] = ", ".join(report["target"] for report in reports)
    merged["units"] = [unit for report in reports for unit in report["units"]]
    merged["evidence_rejected"] = [item for report in reports for item in report["evidence_rejected"]]
    merged["evidence_untyped_names"] = sorted({n for r in reports for n in r["evidence_untyped_names"]})
    # ⚠️ **Structured package-integrity evidence is CONCATENATED, not inherited.** `dict(reports[0])`
    # is the defect this line exists to close (round-1 review of this slice): with a single-block
    # field, a clean first target hid a damaged second one entirely, and two damaged targets kept
    # only the first's codes - so the typed rows said the opposite of the merged verdict. The
    # `ordinal` is rewritten to the TARGET's position rather than kept from the single scan, where it
    # is always 0; each scan verifies at most one package, its own root, so target position and block
    # position agree by construction and the result is deterministic.
    merged["package_integrity"] = [
        {**block, "ordinal": index}
        for index, report in enumerate(reports)
        for block in report.get("package_integrity", [])
    ]
    # Same concatenation, same reason (#562 S2): a clean first package must not hide a second one
    # whose roles do not hold, and two blocked packages must keep BOTH sets of codes.
    merged["role_identity"] = [
        {**block, "ordinal": index} for index, report in enumerate(reports) for block in report.get("role_identity", [])
    ]
    for key in ("package_source", "package_data_access", "package_binding", "package_readiness"):
        merged[key] = [
            {**block, "ordinal": index} for index, report in enumerate(reports) for block in report.get(key, [])
        ]
    for key, value in reports[0].items():
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        merged[key] = sum(report.get(key, 0) for report in reports)
    merged["grades_present"] = sorted({grade for report in reports for grade in report["grades_present"]})
    merged["evidence_attributed"] = {
        route: sum((report.get("evidence_attributed") or {}).get(route, 0) for report in reports)
        for route in (*oid.WB_ROUTES, *oid.WB_REFUSALS)
    }
    merged["all_evidence_validation_grade"] = all(report["all_evidence_validation_grade"] for report in reports)
    statuses = {report["status"] for report in reports}
    if STATUS_FINDINGS in statuses:
        merged["status"] = STATUS_FINDINGS
    elif STATUS_CANNOT_ESTABLISH in statuses or not statuses <= {*_REFERENCE_STATES, STATUS_START_READY}:
        merged["status"] = STATUS_CANNOT_ESTABLISH
    elif statuses == {STATUS_START_READY}:
        merged["status"] = STATUS_START_READY
    elif statuses == {STATUS_NOT_APPLICABLE}:
        merged["status"] = STATUS_NOT_APPLICABLE
    else:
        merged["status"] = STATUS_READY
    return merged


if __name__ == "__main__":
    sys.exit(main())
