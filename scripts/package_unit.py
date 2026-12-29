"""
purpose: assemble ONE diagnostic, no-flags handover package per migration unit (report or datasource).
usage:   python scripts/package_unit.py --bundle <bundle> --out <dir> [--unit NAME ...]
                                        [--oracle <dir>] [--assets <dir>] [--brief <file>]
                                        [--provider-package <root> ...]
                                        [--assemble-only] [--json <file>] [--quiet]

Issue #446: the three things an agent needs to start one report all exist and NOTHING assembles them.
They live in four naming schemes across two trees - the engine keys `pbip/`, `reports/` and
`handover/` by sanitized workbook name, the oracle keys renders and numbers by bare view LUID in a
flat directory outside the bundle, and the source asset is a LUID-prefixed filename in a third place.
So `check_reference_readiness.py` and `check_unit.py` both need `--source`/`--oracle` arguments that
cannot be derived from the unit path, and getting one wrong reads as "this unit is broken" rather
than "you did not tell me where the workbook is".

This script emits a diagnostic folder both gates accept with NO flags. Entries below are conditional;
`package-manifest.json` records what was present and every omission:

    <out>/<Unit>/
        migration-spec.json          <- parse_tableau.py; check_unit.py's expected page set (#443)
        report.json                  <- the engine's own classification, SCOPED to this unit
        source-provenance.json       <- SCOPED; the only trusted route to a workbook LUID
        engine-output-receipt.json   <- what built this (version drift stays checkable)
        assets/<luid>_<Name>.twb(x)  <- the source, under the name resolve_source() already looks for
        fabric/<Name>.Report/        <- the engine WORKING COPY (`pbip/`), never the `reports/` baseline
        fabric/<Model>.SemanticModel/
        handover/<Unit>.json         <- the engine's per-workbook slice, verbatim
        handover.md                  <- flat, one-finding-per-line, emptied visuals FIRST
        oracle/
            oracle-manifest.json     <- THIS unit's views only, paths rewritten
            dashboard/{images,data}/<Object>.<ext>   <- SINGULAR: the directory is object_identity's
            worksheet/{images,data}/<Object>.<ext>      KIND_* value verbatim, never a pluralised copy
            unknown/{images,data}/<Object>.<ext>     <- carried but MARKED, never filed as either kind
        package-manifest.json        <- what was assembled, and every omission with its reason
        data-access.json             <- strict S1-covered authority projection, never a gate clear
        README.md

Why `assets/` and not the `source/` the issue sketched: `check_reference_readiness.resolve_source`
already tries `<root>/assets/<basename>` (:544-545), and the handover slice's `workbook.source_id`
already carries that basename. Reusing the existing convention means this packaging needs ZERO
changes to either gate - the whole feature is arrangement, which is the only kind of fix that cannot
regress a verdict.

Attribution is FAIL-CLOSED, and by IDENTITY only - the one design rule
----------------------------------------------------------------------
A render this script cannot tie to a specific workbook **by LUID** is OMITTED and the reason recorded
in `package-manifest.json`; it is never copied in "because it was in the same capture" (issue #438 in
a new place), and never adopted because a display NAME happened to match.

There is exactly ONE admissible route: `oracle-manifest.json`'s `workbook_luid`, matched against the
LUID `source-provenance.json` records for the sha256 of the copied asset, cross-checked against the
asset filename's LUID prefix. A disagreement fails closed.

⚠️ **A display name is not an identity, and a name route was DELETED rather than guarded.** Two
projects can hold workbooks with the same name - the exact ambiguity `_runs/<NNN>-<slug>/` numbering
exists to avoid elsewhere in this repo. Issue #450 measured the consequence in a sibling gate:
`check_unit`'s workbook-attribution guard reads a field the capture does not write, is inert on
**360 of 360** real records, and therefore admits a foreign workbook's render as this unit's
evidence. This packager will not inherit that class. Measured cost of the deletion on the reference
estate: **zero** - the name route fired 0 times in 67 units.

Copying a render is NOT a claim that it is byte-faithful. `stamp_tableau_provenance.py` records
`origin.match: "name_only"` when the local and server bytes DIFFER, and the readiness gate refuses to
trust a LUID in that case unless `origin.revision_match` is `"same"`
(`check_reference_readiness._provenance_luid`). Such a unit still gets its
renders - an agent can look at them - and the gate still reports its pages BLIND. `handover.md`
carries `ORACLE_ATTRIBUTION ... match=name_only` so the difference is visible rather than inferred.

`view_type` is the ONLY type discriminator. `content_url` is `<wb>/sheets/<view>` for dashboards AND
worksheets, and `capture_tableau_oracle.py`'s type resolver is non-fatal by design, so `unknown` is a
legitimate value. An untyped render is filed under `unknown/` and named on its own `UNTYPED_RENDER`
line - never defaulted into either kind, because `reference_evidence._oracle_view_kind` treats absent
and `unknown` alike as "cannot satisfy any page".

Review contract
---------------
**Invariant.** Packaging RELOCATES and SCOPES; it never changes a page verdict. For every unit, the
entry gate run on the package must yield the same per-page readiness as the bundle-level run with
`--oracle`. Measured across the 67-unit reference estate: `pages_expected 220 / pages_ready 42 /
pages_blind 178`, identical both ways.

**Direction.** *Fail-open* (blocks merge): a render attributed to the wrong unit, crediting coverage
that does not exist. *Fail-closed* (residual, becomes an issue): a render that could have been
attributed is omitted, so a page reads BLIND - costs work, credits nothing false.

**Closed surface, N = 17 joins/transformations that can move the invariant**, plus 4 named residuals:

| # | join or transformation | key | how it is closed |
|---|---|---|---|
| 1 | `pbip/<Unit>/` -> `fabric/` | folder name | copied whole |
| 2 | report <-> model pairing | containment, NOT name | folder copied whole (a) |
| 3 | unit -> handover slice | file stem | exact |
| 4 | unit -> asset (handover) | `workbook.source_id` basename | run-root-relative, so basename only |
| 5 | unit -> asset (input manifest) | `Path(name).stem == unit` | exact, fallback only |
| 6 | asset -> workbook LUID | `input.sha256` | content-keyed; >1 LUID refuses |
| 7 | asset filename LUID | `<uuid>_` prefix | cross-check only, never a source (b) |
| 8 | workbook LUID -> oracle views | `workbook_luid` | the only route (#450) |
| 9 | view -> object kind | `view_type` | `unknown/`, marked, never defaulted |
| 10 | view -> filename | sanitized `view_name` | LUID-suffix disambiguation |
| 11 | leg -> bytes | recorded sha256/bytes/dims | verbatim copy, only `path` rewritten |
| 12 | leg claiming ok, file absent | — | status -> `omitted_by_packager` |
| 13 | unit -> engine classification | `report.json` name | exact; LISTS not sets, so duplicates show |
| 14 | unit universe | `report.json` U `pbip/` | neither side is a superset (c) |
| 15 | receipt artifacts | `pbip/<unit>/` prefix | re-rooted to `fabric/` |
| 16 | emptied visual -> page | visual id -> PBIR dir | directory lookup |
| 17 | package location -> gate discovery | `_default_dirs` scans the GRANDPARENT | shadowing refused, exit 2 |

(a) `byPath ../<Model>.SemanticModel` survives the copy, and 27 of 62 model names differ from their
unit's, so the pair is never re-established by name. (b) on a `.tds` the prefix is a DATASOURCE LUID,
a different identity namespace. (c) 4 workbooks ship no working copy, and 2 working copies are
unlisted because the engine disambiguated two same-named workbooks on disk.

**Residuals, named not guarded.** (R1) `<bundle>/reports/` is the engine BASELINE and is deliberately
never packaged - no model sits beside it, so a copy would not resolve `byPath`. (R2) issue #450 lives
in `check_unit._declared_workbook`, not here: the packaged manifest preserves `workbook_name`
verbatim and deliberately does **not** add the `workbook` key that would make that guard live, since
doing so would change a gate's verdict as a side effect of packaging - which is the invariant this
script exists to hold. (R3) `parse_tableau.py` can refuse a valid workbook (measured:
`World_Indicators`, a `quantiles` reference line outside its schema enum), so a unit may ship without
`migration-spec.json`; recorded as a `PACKAGE_NOTE`, never swallowed. (R4) an oracle capture is
default-view-state with no `?vf_` pinning, so `oracle/` is **layout/text grade only** regardless of
render leg.

Exit codes
----------
| 0 | every requested unit was ASSEMBLED: a diagnostic package directory was constructed. This says
      nothing about self-containment, binding, reference coverage or START_READY. |
| 1 | legacy `EXIT_NO_WORKING_COPY`, retained for import compatibility but no longer emitted: a
      successfully constructed diagnostic package is ASSEMBLED even when it has no working copy. |
| 2 | usage error (argparse), including an `--out` too deep for the paths this bundle would produce.
      Every unit is measured against `check_path_ceiling.py`'s ceilings BEFORE any is assembled, and
      the refusal names the path, its length, the ceiling and how many characters `--out` must lose. |
| 3 | at least one requested unit already has a package carrying EDITS, and this packager replaces a
      package whole. Those units were left untouched; every other requested unit was still attempted.
      `--discard-package-edits` overwrites them deliberately. |
| 4 | legacy `EXIT_NOT_SELF_CONTAINED`, retained for import compatibility but no longer emitted: a
      successfully constructed diagnostic package remains ASSEMBLED and carries this limitation. |
| 5 | at least one unit hit a CONTRADICTION this packager refuses to ship past, or RAISED while it
      was being assembled, and NOTHING was written for it: a source whose bytes do not match the
      digest `input_manifest.json` declares, a unit name that would write outside `--out`, a host
      path that could not be contained in the model, or any other exception (issue #478's field
      failure was `shutil.Error: [WinError 3]`). Every OTHER requested unit was still attempted. |
| 6 | at least one unit - or the bundle itself - CANNOT BE ASSESSED: an input that had to be read
      exists and is unreadable, a report declares pages while its source asset cannot be resolved,
      the bundle names no units at all, or a requested unit reached NO outcome bucket at all.
      Nothing was written for those units. Ranked ABOVE every other outcome because every other code
      is a verdict about content, and "I could not read the input" is not a verdict - collapsing it
      into 0 is the defect class this repository keeps re-finding (measured on this branch: a
      truncated `report.json`, a truncated handover slice, a deleted source asset and a zero-unit
      bundle all exited 0). |

The batch contract (#478)
-------------------------
Packaging a 47-unit estate is ONE command, so one unit's crash must cost that unit and nothing else.
Measured on the SES estate (47 assets, 2026-09-03): 29 units packaged, then
`IA_Operation_Health_Summary_Dashboard` raised `shutil.Error: [WinError 3]` out of a plain
comprehension over `sorted(units)`, and every alphabetically later unit was **never attempted and
never reported** - the operator could not tell *"not packaged"* from *"packaged and fine"* without
diffing directories by hand. Every requested unit is now attempted deterministically (datasources
first, then workbooks; sorted within each phase),
a raise is caught per unit and carried in the compatibility `failed[]` bucket with a stable
reason code and code-owned traceback frames; `construction.blocked[]` projects its status, and the
run still exits 5.

Once the bundle and selected cohort are established, one terminal slot per requested occurrence
owns construction status. The ordered compatibility
buckets `units[]`, `failed[]`, `refused[]` and `unaccounted[]`, console and JSON are views of those
slots, never separately appended outcomes. ASSEMBLED requires the candidate's native directory ID,
actual spelling, held manifest and final integrity, with no competing transaction marker. Scratch
that is proven nondiscoverable may leave an ASSEMBLED candidate plus a cleanup finding; the finding
keeps the command nonzero and never creates a second failure row. Native identity is invocation-local,
not a Unicode casefold or resolved path string. No concurrent-writer or hard-kill recovery is claimed.
An explicitly supplied brief that cannot serve the cohort is a modeled BLOCKED refusal (exit 5),
not an argparse escape. A shared brief never broadcasts bytes; earlier identity reasons survive.
Brief refusals create no package output, including the output root. An admitted --json still
replaces the report; beneath --out, only an ordinary non-package reporting path may be created.
Report aliases of the brief, output root, prospective package/transaction roots or existing package
trees are usage errors before writes. Unassessable identities and reparses are refused, not followed.
Damaged marker entries still protect their package. Report paths beneath --out cannot contain a
package-marker or reserved scratch segment, whether or not its unit is selected.
Ordinary syntax, missing mandatory switches, invalid bundles and unknown units remain usage exit 2.

An oracle omission INSIDE a package does not BLOCK assembly: a unit whose oracle genuinely has no
render for a page is the negative control, and it must still produce a diagnostic package whose page
is BLIND. A missing, absent or truncated oracle is therefore explicitly NOT an unassessable
construction input; the later entry gate owns that evidence verdict.
"""

# Packaging, the evidence walk, path containment and the CLI deliberately live together: this module
# IS the per-unit handover boundary, and splitting it would put the containment predicates a hop away
# from the copy that must obey them - which is exactly how `retained_path` escaped the `path` guard.
# Nine sibling scripts carry the same waiver (`check_unit.py`, `run_estate.py`, `parse_tableau.py`, ...).
# ⚠️ Revisit when issue #497 restructures staging; that work reopens this file anyway.
# pylint: disable=too-many-lines
from __future__ import annotations

# The assembler, its scoping helpers and the CLI intentionally live together: the module IS the
# packaging contract, and the numbered join table above only reads as one document while the code it
# describes is one file. Extracting the data-source localizer (#461) into a sibling module was
# considered and rejected on the same grounds - it is a step of the assembly, not a separate concern
# like `manifest_scope.py`'s allowlists.
# pylint: disable=too-many-lines

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
from contextlib import ExitStack
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Literal, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import read_handover  # noqa: E402  # pylint: disable=wrong-import-position
import tableau_oracle_manifest  # noqa: E402  # pylint: disable=wrong-import-position
import tableau_env  # noqa: E402  # pylint: disable=wrong-import-position
import tableau_view_types  # noqa: E402  # pylint: disable=wrong-import-position
import reference_evidence  # noqa: E402  # pylint: disable=wrong-import-position
import package_filesystem as pfs  # noqa: E402  # pylint: disable=wrong-import-position
import package_role_identity as pri  # noqa: E402  # pylint: disable=wrong-import-position
import package_data_access as data_access  # noqa: E402  # pylint: disable=wrong-import-position
import check_datamodel as m_syntax  # noqa: E402  # pylint: disable=wrong-import-position
from bundle_corpus import is_reparse_entry  # noqa: E402  # pylint: disable=wrong-import-position
from migration_bundle import _receipt_artifacts, load_bundle  # noqa: E402  # pylint: disable=wrong-import-position

# The path budget is measured by `check_path_ceiling.py` and NOWHERE else (#476). Its ceilings were
# taken end to end against Power BI Desktop 2.157.828.0, and its `utf16_len` counts the UTF-16 code
# units .NET counts rather than the code points `len()` counts - a distinction a second, local copy
# of "260" would lose on its first edit.
from check_path_ceiling import (  # noqa: E402  # pylint: disable=wrong-import-position
    DEFAULT_LIMITS,
    KIND_DIR,
    KIND_FILE,
    SHIPPING_ROOT_BUDGET_ADVISORY,
    WINDOWS_LIMITS,
    Limits,
    platform_limits,
    utf16_len,
)
from host_paths import discloses_host_location  # noqa: E402  # pylint: disable=wrong-import-position
from manifest_scope import (  # noqa: E402  # pylint: disable=wrong-import-position
    ORACLE_MANIFEST_ALLOW,
    project,
    project_data_access,
    scope_handover,
    scope_receipt,
    scope_report,
    shippable_provenance,
    stamp_scope,
)
from object_identity import (  # noqa: E402  # pylint: disable=wrong-import-position
    KIND_DASHBOARD,
    KIND_UNKNOWN,
    KIND_WORKSHEET,
)
from path_flavour import (  # noqa: E402  # pylint: disable=wrong-import-position
    flavour,
    is_host_native,
    leaf,
)
from path_flavour import separator as flavour_separator  # noqa: E402  # pylint: disable=wrong-import-position
from path_flavour import inside as inside_lexically  # noqa: E402  # pylint: disable=wrong-import-position
from path_flavour import join as flavour_join  # noqa: E402  # pylint: disable=wrong-import-position
from stamp_tableau_provenance import NO_ORIGIN_NOTE  # noqa: E402  # pylint: disable=wrong-import-position
from tmdl_checks import _QUOTED_NAME_RE  # noqa: E402  # pylint: disable=wrong-import-position

SCRIPT_DIR = Path(__file__).resolve().parent

#: The migration-spec CONTRACT, shipped INTO each package rather than described in its README.
#: Measured on the 2026-09-03 cold run: an agent given nothing but a package invented a plausible
#: `limitations_encountered` shape (`{id, category, objects, detail, owner, status}`) and
#: `validate_spec.py` rejected all six entries, because the real item is exactly
#: `item`/`issue`/`severity`/`stage` under `additionalProperties: false`. Learning that cost a trip
#: outside the package. Prose restating a schema is a copy that drifts; the schema itself cannot.
SPEC_SCHEMA = SCRIPT_DIR.parent / "docs" / "migration-spec.schema.json"

#: Every quoted ABSOLUTE path literal in a `.tmdl`, and the two enclosing shapes that carry one.
#: Scanning for `File.Contents` alone closed less than half of issue #461: re-measured across the 67
#: packaged units of estate run 408, `File.Contents` accounts for 22 of the 31 Windows/UNC literals,
#: and the other 9 are a FOLDER PARAMETER - `expression SourceFolder = "<bundle>\pbip\<Unit>\
#: <Unit>.Data"` with partitions doing `File.Contents(#"SourceFolder" & "\Sample - Superstore.xlsx")`.
#: Those 9 are every datasource-only unit in the estate, which the narrower scan missed entirely
#: (17 units -> 25). The defect is "an absolute path escaping the package", not "a `File.Contents`
#: call", so the general shape is what is targeted.
ABSOLUTE_LITERAL_RE = re.compile(r'"((?:[A-Za-z]:[\\/]|\\\\|/)[^"]*)"')
FILE_CONTENTS_RE = re.compile(r'File\.Contents\(\s*"([^"]*)"\s*\)')
_EXPRESSION_NAME = rf"""{_QUOTED_NAME_RE.pattern}|#"(?:[^"]|"")*"|[^\s='"#]+"""
EXPRESSION_NAME_RE = re.compile(rf"(?m)^[ \t]*expression[ \t]+({_EXPRESSION_NAME})[ \t]*=")
_PARTITION_HEADER_RE = re.compile(rf"^[ \t]*partition[ \t]+(?:{_EXPRESSION_NAME})[ \t]*=[ \t]*(\w+)[ \t]*$")
_FOLDER_READERS = frozenset({"File.Contents", "Folder.Files", "Folder.Contents"})
WINDOWS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
UNC_PATH_RE = re.compile(r"^\\\\")

#: M record fields whose value is a SERVICE ROUTE and can never be a file-system path, so a literal
#: found in one is definitively a non-path rather than something this packager cannot classify.
#:
#: Only `HttpPath` is listed, because it is the only such field MEASURED in the estate: run 408's
#: `"/sql/1.0/warehouses/<id>"` in three units is a Databricks SQL-warehouse endpoint, passed as
#: `Databricks.Catalogs(server, httpPath, ...)` / `[HttpPath="..."]`. Shape alone cannot tell it from
#: `/mnt/lake/warehouse`, and that is the point of the distinction: the ROLE can. Adding a field here
#: on speculation would widen the silent bucket, which is the defect class this module is built
#: against - so a new entry needs a literal that was actually observed in a packaged model.
SERVICE_ROUTE_RE = re.compile(r'\bHttpPath\s*=\s*"([^"]*)"', re.IGNORECASE)

#: The three verdicts :func:`_path_verdict` may return. The third one is the point: a literal this
#: packager cannot classify is neither shipped nor cleared, and collapsing it into "not a path" is
#: how `SourceFolder = "/Users/<person>/Data/"` survived packaging unchanged with NO omission
#: recorded at all (blind-review finding 5). Unassessable input gets its own bucket and its own
#: recorded reason; it never joins the clean one.
PATH_LITERAL = "path"
NOT_A_PATH = "not-a-path"
UNCLASSIFIED = "unclassified"
UNCLASSIFIED_REASON = (
    "could not be classified as a file-system path or as a non-path, so it was neither shipped "
    "nor cleared - check it by hand"
)

#: How a folder PARAMETER is read by the model, which decides what may be copied out of the folder
#: it names. Selection and refusal direction belong to :func:`interpret_folder_parameter`.
NAMED_FILES = "named-files"
WHOLE_FOLDER = "whole-folder"

#: Where a shipped source lands inside the package, and the M parameter a rewritten `File.Contents`
#: literal reads its folder from. Both the parameter's `meta [...]` tail and the trailing-separator
#: value shape are copied from this repo's OWN committed, Desktop-verified models
#: (`examples/*/fabric/*.SemanticModel/definition/expressions.tmdl`) rather than invented.
#:
#: The name matters twice over. `File.Contents` does **not** accept a relative path - Power Query
#: rejects it outright, so "rewrite it to a relative path" would produce a model that refreshes
#: NOWHERE, which is worse than one that refreshes on a single machine. A parameter is the
#: documented workaround. And `DataFolder` is one of the two names `scripts/set_data_folder.py`
#: already localizes, sanitizes and CI-gates, so a unit promoted to `migrations/<slug>/fabric/` is
#: covered by the existing privacy gate with no new code and no new script.
DATA_DIR = "data"
DATA_FOLDER_PARAM = "DataFolder"
FALLBACK_DATA_FOLDER_PARAM = "PackageDataFolder"
EXPRESSIONS_TMDL = "expressions.tmdl"

#: What a data-folder parameter names in the SHIPPED artifact, instead of wherever this packager
#: happened to be run. Blind-review round-2 finding 1: the value used to be the package's absolute
#: build-time location, so a handover folder that anybody moved - which is the entire point of a
#: handover folder - kept its rows on disk and unreachable, and the deliverable carried a real
#: `C:\\Users\\<name>\\...` into a customer's hands.
#:
#: ⚠️ **This is a DESIGN DECISION, not a workaround, and it costs something: the package does not
#: refresh until it is BOUND.** Power Query rejects a relative `File.Contents` argument outright, so
#: there is no portable literal that refreshes anywhere; the three available designs were (a) embed
#: the builder's path - rejected, that is the defect, (b) embed the DESTINATION's path, which the
#: builder does not know, or (c) ship a placeholder and make binding a step of CONSUMING the
#: package. (c) is chosen, and it is this repo's own committed convention already - `<REPO_ROOT>` in
#: `set_data_folder.py`, localized after clone, CI-gated by `--check`. The binder is the same script
#: (`--package`), the README leads with it, and `package-manifest.json` records `binding.state`, so
#: an unbound package is a LOUD, machine-checkable state rather than a plausible-looking path that
#: silently resolves to nothing on the recipient's machine.
PACKAGE_ROOT_TOKEN = "<PACKAGE_ROOT>"

#: What replaces a source literal this packager could not ship. A handover package is handed to a
#: customer, so leaving `C:\\Users\\<builder>\\...` in the shipped TMDL is both a privacy leak and a
#: lie - those bytes are not in the package and that path names nobody's machine but the builder's.
#: The token cannot resolve anywhere, which is the honest state, and it is greppable.
#:
#: ⚠️ **A UNC literal is deliberately NOT neutralized** (:func:`_host_local`). It names a share on a
#: network, not a directory on the packaging host, so the recipient may well be able to read it -
#: and this packager never probed it (see :func:`_classify_source`), so it has no evidence that it is
#: unavailable. Destroying a configuration that works at the customer is not an improvement on
#: shipping one that does not. Those are recorded as `data_sources.retained_network` instead.
UNAVAILABLE_TOKEN = "<UNAVAILABLE_SOURCE>"

#: The command that binds a package to wherever it now lives. Written into the README and into
#: `package-manifest.json` so the state and its remedy travel with the artifact.
BIND_COMMAND = "python scripts/set_data_folder.py --package <path-to-this-folder>"

#: This script's exit codes, named so a caller never has to read a bare integer. The table in the
#: module docstring is the contract; these are the same numbers.
#:
#: ⚠️ **5 and 6 are allocated to two DIFFERENT refusals, and the difference is the whole point.**
#: 5 is "a unit raised and nothing was written for it" - a definite contradiction this packager
#: measured (a declared digest that does not match the bytes, a unit name that escapes `--out`, a
#: host path that could not be contained), or any other exception the unit raised (#478). 6 is "an
#: input that had to be read could not be assessed", which is not a verdict about the package at
#: all - and it also covers a requested unit that reached no outcome bucket, because "I do not know
#: what happened to this unit" is the same third state. Collapsing them re-creates the defect class
#: this repo keeps re-finding: unassessable input reaching a clean - or a merely-incomplete -
#: verdict.
EXIT_OK = 0
EXIT_NO_WORKING_COPY = 1
EXIT_USAGE = 2
EXIT_EDITS_REFUSED = 3
EXIT_NOT_SELF_CONTAINED = 4
EXIT_UNIT_FAILED = 5
EXIT_CANNOT_ASSESS = 6

#: The name of the manifest that records what a package contains, INCLUDING the per-file digest that
#: makes an agent's edit to the canonical `fabric/` tree detectable on the next run. Excluded from
#: its own digest, because it is written last and would otherwise never match itself.
MANIFEST_NAME = "package-manifest.json"

#: The one package-relative name the dispatcher's migration brief is copied to (#562 S2). A fixed
#: role name, never a discovered `*.md`: "the brief is present" must not be satisfiable by any other
#: Markdown file a package happens to carry.
BRIEF_NAME = "migration-brief.md"
DATA_ACCESS_NAME = "data-access.json"
ASSEMBLY_MODE = "ASSEMBLE_ONLY"
STATUS_ASSEMBLED = "ASSEMBLED"
STATUS_BLOCKED = "BLOCKED"
DISPATCH_READINESS_NOT_EVALUATED = "NOT_EVALUATED"
NOT_START_READY_NOTICE = (
    "NOT START_READY: dispatch readiness is unavailable and was not evaluated; #622 and the final "
    "#562 consumer own that decision. Package construction and reference READY do not authorize "
    "Phase-2 dispatch or prove source access."
)
DATA_ACCESS_PENDING = NOT_START_READY_NOTICE

#: Refuse to copy a single source larger than this, rather than silently turning a handover folder
#: into a data lake. Measured on estate run 408 the largest referenced extract is 1.33 MB and the
#: whole estate is 11.2 MB, so nothing observed comes close - the ceiling exists so that an
#: unbounded case becomes a LOUD, recorded omission instead of an unnoticed multi-GB copy.
MAX_DATA_BYTES = 256 * 1024 * 1024

#: The render legs an oracle view may claim, in the order `reference_evidence._oracle_leg` reads them.
RENDER_LEGS = ("image", "svg", "pdf")
#: Marks a leg the packager refused to copy. Anything other than "ok" makes the gate skip it.
OMITTED_STATUS = "omitted_by_packager"
#: What replaces a refused leg's `path`. The declared string is attacker-controlled - the oracle
#: manifest is written by a separate tool against a live server - so it is never echoed back into the
#: packaged manifest or into `handover.md`, which would re-open the exfiltration channel one level
#: down: the bytes would not be copied, but the absolute path would still ship.
REFUSED_PATH = "<refused-by-packager>"
KIND_DIRS = (KIND_DASHBOARD, KIND_WORKSHEET, KIND_UNKNOWN)
_LUID_PREFIX = re.compile(r"^([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})_")
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
#: Well short of any filesystem limit: `check_path_ceiling.py` gates the WHOLE path, and these names
#: sit under `<out>/<Unit>/oracle/<kind>/images/`, which is already five segments deep.
_MAX_OBJECT_NAME = 60

#: Cap for one FAIL line in the rendered summary. The full message and the traceback stay in
#: `--json`; `shutil.Error` in particular carries one line per file it could not copy, and a 47-unit
#: batch whose summary is unreadable is only marginally better than one that reported nothing.
_MAX_ERROR_LINE = 200

KIND_WORKBOOK = "workbook"
KIND_DATASOURCE = "datasource"
KIND_UNCLASSIFIED = "unclassified"
IDENTITY_ENGINE_KIND_COLLISION = "engine_kind_collision"
IDENTITY_ENGINE_DUPLICATE = "duplicate_engine_identity"
IDENTITY_REQUEST_DUPLICATE = "duplicate_requested_identity"
IDENTITY_DESTINATION_ALIAS = "destination_alias"
_IDENTITY_REASON_ORDER = (
    IDENTITY_ENGINE_KIND_COLLISION,
    IDENTITY_ENGINE_DUPLICATE,
    IDENTITY_REQUEST_DUPLICATE,
    IDENTITY_DESTINATION_ALIAS,
)
_REASON_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class _InputDetail(NamedTuple):
    """A producer-selected input role, not a parsed exception message."""

    role: Literal["report", "handover", "provenance", "receipt", "input_manifest", "source", "brief"]
    basename: str


class PackagingError(RuntimeError):
    """An invariant this packager holds was violated, so nothing is shipped rather than something wrong.

    Every use is a TRIPWIRE behind a rule that already prevents the condition - two sources landing
    on one packaged path, or a parameter declared twice. Prevention is the fix; this exists so that
    a future edit which re-opens one fails loudly at packaging time instead of shipping a package
    whose partitions read another table's rows or whose model AMO refuses to load.

    ``unit`` is declared here, and defaults to None, because the BATCH has to attribute every failure
    to exactly one requested unit (#478): several of these are raised from helpers that never learned
    which unit they were serving, and an unattributable failure is what makes a bucket stop
    partitioning the request. :func:`_package_each` fills it in from the loop it caught the failure
    in, which is the one place that always knows.
    """

    unit: str | None = None
    reason_code = "construction_failed"

    def __init__(
        self, message: str = "", *, reason_code: str | None = None, inputs: Sequence[_InputDetail] = ()
    ) -> None:
        default = type(self).reason_code
        self.reason_code = reason_code or (message if _REASON_CODE_RE.fullmatch(message) else default)
        self.inputs = tuple(inputs)
        super().__init__(message)


class PackageEditsRefused(PackagingError):
    """Repackaging would discard edits made in the package - the tree this packager calls canonical.

    Carries the changed paths (or the reason they could not be established) so the CLI can name them
    rather than saying "something changed".
    """

    reason_code = "package_edits_refused"

    def __init__(self, unit: str, package: Path, changed: list[str], reason: str | None) -> None:
        self.unit, self.package, self.changed, self.reason = unit, package, changed, reason
        detail = reason or (
            f"{len(changed)} file(s) differ from what packaging wrote: {', '.join(changed[:5])}"
            + (" ..." if len(changed) > 5 else "")
        )
        super().__init__(
            f"refusing to repackage {unit}: {package} is the canonical place to edit, and {detail}. "
            "Re-run with --discard-package-edits to overwrite it, or move the package aside first."
        )


class PackagePathTooLong(PackagingError):
    """Assembling this unit here would produce a path Power BI Desktop refuses to open (#476).

    Raised BEFORE anything is written. The failure it replaces was `[WinError 206] The filename or
    extension is too long`, thrown mid-assembly 29 units into a 47-unit estate, naming no path, no
    limit and no remedy. Carries the measured :class:`PathBudget` so the message can name all three.
    """

    reason_code = "path_budget_exceeded"

    def __init__(self, budget: PathBudget) -> None:
        self.budget = budget
        self.unit = budget.unit
        super().__init__(render_path_budget(budget))


class UnassessableInput(PackagingError):
    """An input this packager HAD to read to package a unit exists but could not be assessed.

    ⚠️ **Distinct from every other refusal on purpose.** "I could not read it" is not "it is fine"
    and it is not "it is broken" - it is the third state this repository keeps losing. Measured on
    this branch before the fix: a truncated `report.json` produced `exit 0  OK Book [unclassified]`
    with no notes at all, a truncated handover slice produced `exit 0` with the slice simply absent
    from the package, and a workbook whose source asset had been deleted produced `exit 0  OK Book`
    - three different unreadable inputs, one clean verdict.

    Nothing is written for the unit: assembly happens in a staging directory that is removed on the
    way out, so a previously-good package at the same path survives untouched rather than being
    replaced by one built from input nobody could read.
    """

    reason_code = "unassessable_input"

    def __init__(
        self,
        unit: str,
        reasons: list[str],
        error: BaseException | None = None,
        *,
        inputs: Sequence[_InputDetail] = (),
    ) -> None:
        self.unit, self.reasons = unit, reasons
        self.exception_class = _error_label(error) if error is not None else None
        self.traceback = _safe_traceback(error) if error is not None else None
        safe_reasons = [_sanitize_diagnostic(reason) for reason in reasons]
        super().__init__(
            f"cannot assess {unit}: " + "; ".join(safe_reasons) + ". No package was produced for it - a package "
            "built from input that could not be read would carry a verdict nobody can stand behind.",
            inputs=inputs,
        )


class UnsafeUnitName(PackagingError):
    """A unit name that would write outside ``--out``, so it is refused before anything is created.

    ⚠️ **A unit name is SOURCE-CONTROLLED input, not a label we chose.** :func:`bundle_units` takes
    it from the engine's `report.json` (`workbooks[].name`) and from `pbip/` directory names, both
    of which come from the customer's Tableau estate. Measured on this branch before the fix: a
    workbook named `..\\escaped-package` wrote a full package to `<out>/../escaped-package` - outside
    the directory the operator named, with `written_is_inside_out = false` and a zero stderr.

    Refused rather than sanitized: silently rewriting `..\\x` to `_x` would package a unit under a
    name that matches nothing in the bundle, and every later join - handover slice, oracle
    attribution, `promote_unit.py`'s manifest kind - is keyed by that name.
    """

    reason_code = "unsafe_unit_name"

    def __init__(self, unit: str, reason: str) -> None:
        self.unit, self.reason = unit, reason
        super().__init__(
            f"refusing to package {unit!r}: {reason}. A unit name must be a single path component, so "
            "that a name taken from the customer's own workbook titles cannot choose where this "
            "packager writes."
        )


def _error_label(error: BaseException) -> str:
    """`shutil.Error` / `OSError` - MODULE-QUALIFIED, because several exception types are bare `Error`.

    `type(shutil.Error).__name__` is just `Error`, which names nothing an operator can act on and
    nothing a defect report can be filed against - the customer's failure was `shutil.Error:
    [WinError 3]`, and the module is the half that says where to look. Builtins are qualified too,
    so an unassessable `ValueError` retains the same diagnostic shape.
    """
    module = type(error).__module__
    return type(error).__qualname__ if module is None else f"{module}.{type(error).__qualname__}"


def _one_line(text: object) -> str:
    """One greppable line for a message that may carry newlines - `shutil.Error` carries several."""
    flattened = " ".join(str(text).split())
    safe = _sanitize_diagnostic(flattened)
    return safe if len(safe) <= _MAX_ERROR_LINE else safe[: _MAX_ERROR_LINE - 1] + "…"


def _sanitize_diagnostic(text: str) -> str:
    """Redact the whole diagnostic when it contains an absolute host location."""
    return "[host location redacted]" if discloses_host_location(text) else text


def _safe_frame_name(filename: str) -> str:
    """Keep traceback frame identity without carrying the machine path that led to it."""
    return re.split(r"[\\/]", filename.rstrip("/\\"))[-1] or "<frame>"


def _safe_traceback(error: BaseException) -> str:
    """Render code-owned frame identities, never exception text, URLs, queries or credentials."""
    lines = ["Traceback (most recent call last):"]
    for frame in traceback.extract_tb(error.__traceback__):
        lines.append(f'  File "{_safe_frame_name(frame.filename)}", line {frame.lineno}, in {frame.name}')
    lines.append(f"exception_class={_error_label(error)}")
    notes = getattr(error, "__notes__", ())
    if notes:
        lines.append(f"diagnostic_notes_withheld={len(notes)}")
    return "\n".join(lines) + "\n"


class UnitCrashed(PackagingError):
    """One unit raised something this packager does not model, recorded so the BATCH survives it (#478).

    ⚠️ **The clause that produces this is deliberately broad.** The blast radius of ANY failure - a
    locked file, a malformed visual, a missing model, `shutil.Error: [WinError 3]` - must be the one
    unit; a narrower clause would let the next unforeseen exception type abort the batch again, which
    is the defect itself. `BaseException` (`KeyboardInterrupt`, `SystemExit`) still passes through,
    because those are the operator ending the run rather than a unit failing.

    It is a :class:`PackagingError` so it travels the path every other per-unit refusal already
    travels - `failed[]`, `construction.blocked[]`, `EXIT_UNIT_FAILED` - rather than opening a second one.
    Only its stable class and code-owned frame identities are persisted. Exception messages can carry
    endpoint URLs, query strings or credentials, so they are never copied into JSON or console text.
    """

    reason_code = "unit_exception"

    def __init__(self, unit: str, error: BaseException) -> None:
        self.unit, self.error = unit, error
        self.exception_class = _error_label(error)
        self.label = self.exception_class
        self.traceback = _safe_traceback(error)
        super().__init__(
            f"assembly of {unit} failed (reason_code={self.reason_code}, "
            f"exception_class={self.exception_class}). "
            "Every other requested unit was still attempted; see the stable traceback in --json under failed[]."
        )


class IdentityBlocked(PackagingError):
    """A requested identity cannot select one unique package destination."""

    reason_code = "identity_collision"

    def __init__(self, unit: str, reason_codes: Sequence[str]) -> None:
        self.unit = unit
        self.reason_codes = tuple(reason_codes)
        super().__init__(
            f"construction identity blocked (reason_codes={','.join(self.reason_codes)})",
            reason_code=self.reason_codes[0],
        )


class InterruptedUnit(PackagingError):
    """The operator interrupted this unit before its package was published."""

    reason_code = "assembly_interrupted_before_publish"

    def __init__(self, unit: str, *, rollback_failed: bool) -> None:
        self.unit = unit
        self.rollback_failed = rollback_failed
        self.exception_class = "builtins.KeyboardInterrupt"
        self.traceback = None
        super().__init__(f"assembly of {unit} was interrupted before publication (reason_code={self.reason_code})")


class AssemblyInterrupted(KeyboardInterrupt):
    """A handled operator interruption carrying only observed swap state."""

    def __init__(
        self,
        *,
        published: bool,
        rollback_failed: bool = False,
        secondary_code: str | None = None,
    ) -> None:
        super().__init__()
        self.published = published
        self.rollback_failed = rollback_failed
        self.secondary_code = secondary_code
        self.unit: str | None = None
        self.result: dict[str, Any] | None = None
        self.reason_code = "assembly_interrupted_after_publish" if published else "assembly_interrupted_before_publish"


class _ConstructionOutcome(NamedTuple):
    result: dict[str, Any] | None
    failure: PackagingError | None
    findings: tuple[str, ...] = ()


@dataclass(eq=False)
class _ConstructionSlot:
    """One requested occurrence; its terminal transition is a single idempotent assignment."""

    unit: str
    outcome: _ConstructionOutcome | None = None

    def complete(self, outcome: _ConstructionOutcome) -> None:
        """Keep a completed constructor authoritative across caller-side interruptions."""
        if self.outcome is None:
            self.outcome = outcome


class _NativeDirectory(NamedTuple):
    identity: tuple[int, int]
    spelling: str


@dataclass
class _ConstructionAttempt:  # pylint: disable=too-many-instance-attributes
    """Only invocation-local facts for the ordinary construction swap."""

    slot: _ConstructionSlot
    owners: dict[tuple[int, int], _ConstructionSlot]
    final: Path | None = None
    staging: Path | None = None
    prior: _NativeDirectory | None = None
    candidate: _NativeDirectory | None = None
    manifest_sha256: str | None = None
    result: dict[str, Any] | None = None
    fresh_target_only: bool = False
    findings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------------------------
# reading the bundle
# --------------------------------------------------------------------------------------------


def read_json(path: Path) -> Any:
    """Parse a JSON file, or return None when it is absent or unreadable.

    ⚠️ **This collapses ABSENT and UNREADABLE, which is the right answer for a caller that treats
    both as "no data" and the wrong one for a caller that must refuse.** Use :func:`read_json_checked`
    wherever a missing file is a legitimate shape but a corrupt one is not - which is every input
    named in :func:`_unassessable_inputs`.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def read_json_checked(path: Path) -> tuple[Any, str | None]:
    """`(payload, reason it could not be assessed)` - absence and corruption told apart.

    A file that is not there returns `(None, None)`: the caller decides whether an absence is
    legitimate, and for most of these inputs it is (a datasource unit has no oracle, four workbooks
    in the reference estate have no `pbip/` working copy). A file that IS there and cannot be parsed
    returns a reason, and every caller that reads one of these must treat that as blocking - the
    packager cannot know what the file said, so it cannot honestly report on what it packaged.
    """
    if not path.exists():
        return None, None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"{path.name} is present but is not readable JSON ({type(exc).__name__})"
    except OSError as exc:
        return None, f"{path.name} is present but could not be read ({type(exc).__name__})"


def write_json(path: Path, payload: Any, *, atomic: bool = False) -> None:
    """Write pretty JSON, optionally replacing a batch report only after serialization completes."""
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not atomic:
        path.write_text(text, encoding="utf-8")
        return
    replacement = path.with_name(f".{uuid.uuid4().hex}.json")
    stream = replacement.open("x", encoding="utf-8")
    try:
        with stream:
            stream.write(text)
        replacement.replace(path)
    finally:
        replacement.unlink(missing_ok=True)


def sha256_of(path: Path | None) -> str | None:
    """sha256 of a file, or None when it is absent or cannot be read."""
    if path is None:
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def discover_dir(bundle: Path, names: tuple[str, ...]) -> Path | None:
    """First existing directory named in ``names``, looked for beside and inside the bundle."""
    for base in (bundle, bundle.parent):
        for name in names:
            candidate = base / name
            if candidate.is_dir():
                return candidate.resolve()
    return None


def engine_unit_names(engine_report: Any) -> tuple[list[str], list[str]]:
    """`(workbook names, datasource names)` EXACTLY as the engine wrote them, as lists.

    Lists rather than sets because multiplicity is itself a finding: two genuinely distinct workbooks
    whose names differ only by whitespace must not collapse into one key
    (`check_reference_readiness._unit_names`).
    """
    report = engine_report if isinstance(engine_report, dict) else {}
    return (
        [str(x["name"]) for x in report.get("workbooks") or [] if isinstance(x, dict) and x.get("name")],
        [str(x["name"]) for x in report.get("datasources") or [] if isinstance(x, dict) and x.get("name")],
    )


def unit_kind(unit: str, workbooks: list[str], datasources: list[str]) -> str:
    """How the ENGINE classifies this unit. Never inferred from the filesystem.

    Every `pbip/<Unit>/` folder in a real 2.339.0 estate run carries BOTH a `.Report` and a
    `.SemanticModel` - measured on all 62, datasource-only units included - so the filesystem cannot
    answer this question and only `report.json` can. `check_reference_readiness._datasource_only`
    makes the same call for the same reason.
    """
    if unit in workbooks:
        return KIND_WORKBOOK
    if unit in datasources:
        return KIND_DATASOURCE
    return KIND_UNCLASSIFIED


def bundle_units(bundle: Path) -> list[str]:
    """Every unit this bundle is ACCOUNTABLE for - the engine's own lists PLUS its working copies.

    Deliberately NOT just `pbip/`. Measured on a real 2.339.0 estate run: `report.json` lists 48
    workbooks but only 44 have a `pbip/<Unit>/` working copy, and `check_reference_readiness` reports
    each of the other four as a FINDING - "the engine lists this workbook but no report ships for it".
    Deriving the unit list from the filesystem alone dropped all four silently, which is the same
    class of defect this packaging exists to remove. They still package usefully: all four have a
    handover slice, a source asset and oracle renders; what they lack is the engine output, and
    `packaged: false` says so.

    Conversely `pbip/` holds units `report.json` does not name at all (the engine disambiguated two
    workbooks that share a name onto `Seed_-_R_D_2` / `_3`), so neither source is a superset.
    """
    engine_report = read_json(bundle / "report.json")
    workbooks, datasources = engine_unit_names(engine_report)
    pbip = bundle / "pbip"
    folders = [path.name for path in pbip.iterdir() if path.is_dir()] if pbip.is_dir() else []
    return sorted(set(folders) | set(workbooks) | set(datasources))


def bundle_unit_occurrences(bundle: Path) -> list[str]:
    """Every engine identity occurrence plus one row for each working-copy-only unit."""
    engine_report = read_json(bundle / "report.json")
    workbooks, datasources = engine_unit_names(engine_report)
    named = set(workbooks) | set(datasources)
    pbip = bundle / "pbip"
    extras = (
        sorted(path.name for path in pbip.iterdir() if path.is_dir() and path.name not in named)
        if pbip.is_dir()
        else []
    )
    return [*workbooks, *datasources, *extras]


def _windows_directory(path: Path) -> _NativeDirectory:
    """Read the open directory's native ID and normalized on-disk leaf, including 8.3 expansion."""
    import ctypes  # pylint: disable=import-outside-toplevel
    from ctypes import wintypes  # pylint: disable=import-outside-toplevel

    class FileIdInfo(ctypes.Structure):  # pylint: disable=too-few-public-methods
        """FILE_ID_INFO: volume identity plus the complete 128-bit file identifier."""

        _fields_ = [("volume", ctypes.c_ulonglong), ("file_id", ctypes.c_ubyte * 16)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # Share all access; inspection must not itself prevent the ordinary rename.
    handle = kernel.CreateFileW(str(path), 0, 7, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileIdInfo()
        if not kernel.GetFileInformationByHandleEx(handle, 18, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        size = kernel.GetFinalPathNameByHandleW(handle, None, 0, 0)
        if not size:
            raise ctypes.WinError(ctypes.get_last_error())
        name = ctypes.create_unicode_buffer(size)
        written = kernel.GetFinalPathNameByHandleW(handle, name, size, 0)
        if not 0 < written < size:
            raise OSError("directory spelling unavailable")
        return _NativeDirectory((info.volume, int.from_bytes(info.file_id, "little")), PureWindowsPath(name.value).name)
    finally:
        kernel.CloseHandle(handle)


def _construction_directory(path: Path) -> _NativeDirectory | None:
    """Native identity and actual spelling, known absence, or refusal; no lexical fallback."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise PackagingError("construction_identity_unavailable") from error
    try:
        if is_reparse_entry(info) or not stat.S_ISDIR(info.st_mode):
            raise PackagingError("construction_identity_unavailable")
        if os.name == "nt":
            observed = _windows_directory(path)
        else:
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # pylint: disable=no-member
            try:
                held = os.fstat(descriptor)
                identity = held.st_dev, held.st_ino
                names = [
                    entry.name
                    for entry in path.parent.iterdir()
                    if (entry.lstat().st_dev, entry.lstat().st_ino) == identity
                ]
                if len(names) != 1:
                    raise PackagingError("construction_identity_unavailable")
                observed = _NativeDirectory(identity, names[0])
            finally:
                os.close(descriptor)
        if not observed.identity[1] or not observed.spelling:
            raise PackagingError("construction_identity_unavailable")
        return observed
    except OSError as error:
        raise PackagingError("construction_identity_unavailable") from error


def _claim_construction_directory(
    attempt: _ConstructionAttempt, path: Path, expected: _NativeDirectory | None = None
) -> _NativeDirectory | None:
    observed = _construction_directory(path)
    if expected is not None and (observed is None or observed.identity != expected.identity):
        raise PackagingError("construction_identity_changed")
    if observed is not None:
        owner = attempt.owners.get(observed.identity)
        if (owner is not None and owner is not attempt.slot) or observed.spelling != path.name:
            raise IdentityBlocked(attempt.slot.unit, [IDENTITY_DESTINATION_ALIAS])
        attempt.owners[observed.identity] = attempt.slot
    return observed


def _identity_preflight(
    slots: Sequence[_ConstructionSlot],
    workbooks: list[str],
    datasources: list[str],
    out_root: Path,
) -> None:
    """Freeze exact multiplicity; native aliases are admitted again at each attempted destination."""
    requested = [slot.unit for slot in slots]
    request_counts = Counter(requested)
    workbook_counts = Counter(workbooks)
    datasource_counts = Counter(datasources)
    for slot in slots:
        unit = slot.unit
        reason_codes = set()
        if workbook_counts[unit] and datasource_counts[unit]:
            reason_codes.add(IDENTITY_ENGINE_KIND_COLLISION)
        if workbook_counts[unit] > 1 or datasource_counts[unit] > 1:
            reason_codes.add(IDENTITY_ENGINE_DUPLICATE)
        if request_counts[unit] > 1:
            reason_codes.add(IDENTITY_REQUEST_DUPLICATE)
        try:
            assert_package_destination(out_root, unit)
        except PackagingError as failure:
            failure.unit = unit
            slot.complete(_ConstructionOutcome(None, failure))
        if reason_codes:
            ordered = [code for code in _IDENTITY_REASON_ORDER if code in reason_codes]
            slot.complete(_ConstructionOutcome(None, IdentityBlocked(unit, ordered)))


# --------------------------------------------------------------------------------------------
# the source asset, and the workbook identity that attributes renders to it
# --------------------------------------------------------------------------------------------


class AssetResolution(NamedTuple):
    """A unique walked source candidate and the exact input-manifest row selecting it."""

    path: Path | None
    route: str
    row: dict[str, Any] | None


def _input_asset_rows(bundle: Path, unit: str) -> list[dict[str, Any]]:
    """Strict input rows; malformed rows cannot disappear from the candidate denominator."""
    try:
        payload = pfs.parse_manifest_text((bundle / "input_manifest.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, pfs._ManifestError) as exc:  # pylint: disable=protected-access
        raise UnassessableInput(
            unit, ["input_manifest_invalid"], inputs=[_InputDetail("input_manifest", "input_manifest.json")]
        ) from exc
    rows = payload.get("assets", [])
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip() for row in rows
    ):
        raise UnassessableInput(
            unit, ["input_manifest_row_invalid"], inputs=[_InputDetail("input_manifest", "input_manifest.json")]
        )
    return rows


def _walk_asset_candidates(bases: list[Path | None], name: str) -> list[Path]:
    """Distinct exact-basename candidates from no-follow walks, never from a reconstructed open."""
    found: dict[str, Path] = {}
    seen: set[str] = set()
    for base in bases:
        if base is None:
            continue
        address = os.path.normcase(os.path.abspath(base))
        if address in seen:
            continue
        seen.add(address)
        try:
            info = os.lstat(base)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PackagingError("source_asset_walk_unassessable") from exc
        if is_reparse_entry(info) or not stat.S_ISDIR(info.st_mode):
            raise PackagingError("source_asset_walk_unsafe")
        walked, findings, _empty = pfs.walk_package(base)
        if findings:
            raise PackagingError("source_asset_walk_unsafe")
        if name in walked:
            candidate = walked[name]
            found[os.path.normcase(os.path.abspath(candidate))] = candidate
    return list(found.values())


def _same_source_copies(candidates: list[Path], row: dict[str, Any] | None) -> Path | None:
    """The row's staged path when it is a candidate, the row carries a digest and every candidate has the same bytes.

    The digest format is not judged here: ``assert_declared_digest`` later proves the named file against it.
    An unreadable candidate never counts as a match, not even for another unreadable one.
    """
    if row is None or "staged_input_path" not in row or row.get("sha256") is None:
        return None
    anchor = os.path.normcase(os.path.abspath(row["staged_input_path"]))
    named = next((path for path in candidates if os.path.normcase(os.path.abspath(path)) == anchor), None)
    if named is None:
        return None
    digests = {sha256_of(path) for path in candidates}
    return named if None not in digests and len(digests) == 1 else None


def resolve_asset(  # pylint: disable=too-many-branches
    bundle: Path, unit: str, handover: Any, assets_dir: Path | None
) -> AssetResolution:
    """Select exactly one source and retain its selecting row through digest validation.

    The logical unit selects the row; its native staged path supplies the physical basename. A raw
    handover's portable source leaf must agree with both. Filename-only legacy rows remain supported;
    neither route chooses the first of several rows or candidates or interprets a foreign staged path.
    An absent optional manifest retains the legacy handover-only diagnostic route.
    """
    workbook = handover.get("workbook") if isinstance(handover, dict) else None
    source_id = workbook.get("source_id") if isinstance(workbook, dict) else None
    if (
        isinstance(workbook, dict)
        and "source_id" in workbook
        and (not isinstance(source_id, str) or not source_id.strip())
    ):
        raise PackagingError("input_manifest_name_invalid")
    name = leaf(source_id) if source_id is not None else None
    if name is not None and (not pfs.is_canonical_key(name) or "/" in name):
        raise PackagingError("input_manifest_name_invalid")
    rows = _input_asset_rows(bundle, unit)
    matches = [row for row in rows if _names_unit(row["name"], unit)]
    if len(matches) > 1:
        raise PackagingError("source_asset_row_ambiguous")
    row = matches[0] if matches else None
    if rows and row is None:
        raise PackagingError("input_manifest_name_mismatch")
    if name is None and row is None:
        return AssetResolution(None, "unresolved", None)
    route = "handover.workbook.source_id" if name is not None else "input_manifest.staged_input_path"
    if row is not None and (not pfs.is_canonical_key(row["name"]) or "/" in row["name"]):
        raise PackagingError("input_manifest_name_invalid")
    bases = [assets_dir, bundle / "assets", bundle.parent / "assets"]
    if row is not None and "staged_input_path" in row:
        staged = row["staged_input_path"]
        if not isinstance(staged, str) or flavour(staged) is None or not pfs.is_canonical_key(leaf(staged)):
            raise PackagingError("input_manifest_path_invalid")
        if not _names_unit(leaf(staged), unit) or (name is not None and leaf(staged) != name):
            raise PackagingError("input_manifest_path_mismatch")
        if not is_host_native(staged):
            return AssetResolution(None, "unresolved", row)
        name = leaf(staged)
        bases.append(Path(staged).parent)
    else:
        if row is not None and name is not None and name != row["name"]:
            raise PackagingError("input_manifest_name_mismatch")
        name = name or leaf(row["name"])
    if not pfs.is_canonical_key(name) or "/" in name:
        raise PackagingError("input_manifest_name_invalid")
    if row is not None and not _names_unit(name, unit):
        raise PackagingError("input_manifest_name_mismatch")
    candidates = _walk_asset_candidates(bases, name)
    if len(candidates) > 1:
        named = _same_source_copies(candidates, row)
        if named is None:
            raise PackagingError("source_asset_candidate_ambiguous")
        candidates = [named]
    return AssetResolution(candidates[0], route, row) if candidates else AssetResolution(None, "unresolved", row)


def _names_unit(declared: str, unit: str) -> bool:
    """Whether a logical name or physical filename identifies the engine's exact ``unit``.

    Besides the logical name itself, two filename spellings are the engine's own: the raw stem and
    the stem with a leading canonical-UUID transfer prefix removed (`harvest_estate_assets.asset_path`
    writes it; the engine's
    `strip_transfer_uuid` removes it). Nothing else - a partial, fuzzy or case-insensitive name match
    would be a display-name join, and this repository does not admit one as an identity anywhere.
    """
    stem = PurePosixPath(leaf(declared)).stem
    return unit in (declared, stem, _LUID_PREFIX.sub("", stem, count=1))


def assert_declared_digest(unit: str, resolved: AssetResolution) -> None:
    """Validate the selecting row directly; never look it up again by the candidate's basename."""
    row, asset = resolved.row, resolved.path
    if row is None or asset is None:
        return
    if not _names_unit(row["name"], unit) or leaf(row.get("staged_input_path", row["name"])) != asset.name:
        raise PackagingError("input_manifest_name_mismatch")
    declared = row.get("sha256")
    if declared is None:
        return
    if not isinstance(declared, str) or re.fullmatch(r"[0-9a-fA-F]{64}", declared) is None:
        raise PackagingError("input_manifest_digest_invalid")
    actual = sha256_of(asset)
    if actual is not None and actual.lower() == declared.lower():
        return
    raise PackagingError("input_manifest_digest_mismatch")


def scope_provenance(provenance: Any, asset_sha: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """`(unit-scoped source-provenance.json, matching entries)` for one asset's sha256.

    Scoped by CONTENT, not by filename: `source-provenance.json` is keyed by `input.sha256` and
    `check_reference_readiness._provenance_luid` looks the unit up the same way, so a scoped copy that
    kept the wrong entry would hand the gate a LUID for a different workbook.

    ⚠️ **Round-3 finding: this was still a denylist**, copying every top-level key except `inputs`
    and every field inside a retained entry - so `future_scan_root` and
    `inputs[].origin.future_source_path` both shipped. It now goes through the same `project()` as
    every other manifest, against a spec that is exactly the three fields the gate reads
    (`input.sha256`, `origin.match`, `origin.workbook_luid`). `workbook_name` and `project` are
    deliberately NOT carried: on a foreign entry they are the identity channel itself.

    The RETURNED entries are the unprojected ones, because `workbook_identity` adjudicates on
    `origin.workbook_name` before deciding whether anything may be attributed. What ships is the
    projected, adjudicated subset - see `shippable_provenance`.
    """
    payload = provenance if isinstance(provenance, dict) else {}
    # A SHA-256 digest is hex, so case is not identity. Selecting case-insensitively means a
    # differently-cased duplicate row counts toward the cardinality check instead of hiding from it.
    wanted = asset_sha.lower() if asset_sha is not None else None
    entries = [
        entry
        for entry in payload.get("inputs") or []
        if isinstance(entry, dict)
        and isinstance(entry.get("input"), dict)
        and isinstance(entry["input"].get("sha256"), str)
        and entry["input"]["sha256"].lower() == wanted
    ]
    return payload, entries


def filename_luid(asset: Path | None) -> str | None:
    """The LUID `harvest_estate_assets.py` prefixes onto a downloaded asset filename.

    ⚠️ **This is NOT usable as a workbook identity on its own, and is never used as one here.** The
    harvester prefixes a `.tds`/`.tdsx` with its **datasource** LUID, which lives in a different
    identity namespace from `oracle-manifest.json`'s `workbook_luid`. Measured on the 67-unit
    reference estate: **all 19** units that carry a filename LUID with no provenance entry are
    datasources. Promoting it would feed a datasource LUID into a workbook-LUID comparison - a
    category error that buys nothing (those 19 have no views) and fails OPEN if the namespaces ever
    collide.

    It is therefore only a CROSS-CHECK against a provenance LUID, and that comparison is structurally
    scoped to workbooks already: `stamp_tableau_provenance.py` stamps workbooks only, so a datasource
    never reaches it.
    """
    if asset is None:
        return None
    found = _LUID_PREFIX.match(asset.name)
    return found.group(1) if found else None


#: What `workbook_identity` reports for a workbook that is established as LOCAL (#933): no LUID, and
#: that absence is the finding rather than a failure.
LOCAL_WORKBOOK_REASON = "local workbook: no Tableau Server LUID is recorded for these bytes"

#: `stamp_tableau_provenance` phase statuses under which a sha-only row can mean "this workbook is
#: not on the server": `local_only` (no lookup was requested) and `success` (a lookup completed).
_PHASE_LOCAL_ONLY = "local_only"
_PHASE_SUCCESS = "success"


def _local_workbook_refusal(  # pylint: disable=too-many-return-statements
    entries: list[dict[str, Any]], asset: Path | None, phase: Any
) -> str | None:
    """Why a workbook with no recorded LUID is NOT established as local, or None when it is (#933).

    ⚠️ **Absence of a LUID is only evidence of a local workbook when the record says no lookup went
    wrong.** A row with no origin is also what a failed or incomplete Server lookup, a redaction
    withhold, and a stale or foreign document leave behind, and shipping it as "local" would turn a
    contradiction into a clean S2. So this accepts exactly two shapes and refuses everything else:

    * `phase.status == "local_only"`: no lookup was requested, and the row carries nothing but the
      local fingerprint; or
    * `phase.status == "success"`: a lookup completed and the row says it found no workbook
      (`NO_ORIGIN_NOTE`).

    Either way the phase block must carry `errors` as an EMPTY LIST: the stamper always writes it, so
    a block without it, or with it malformed or non-empty, is a contradictory or partial record.

    The refusal reasons are constants on purpose: they land in `scope.suppressed_reason` and in
    `handover.md`, and nothing the document says is interpolated into them. The caller has already
    refused more than one matching row, so exactly one is read here.
    """
    if filename_luid(asset) is not None:
        return (
            "asset filename declares a LUID but source-provenance.json records none for these bytes - "
            "a filename prefix is not an identity"
        )
    row = entries[0]
    origin = row.get("origin")
    if isinstance(origin, dict) and origin.get("datasource_luid"):
        return "the provenance row carries a datasource LUID, a different identity namespace from a workbook's"
    if origin is not None:
        return "the provenance row records an origin but no workbook LUID"
    if row.get("lookup_error") is not None:
        return "a Tableau Server lookup for these bytes did not complete"
    errors = phase.get("errors") if isinstance(phase, dict) else None
    if isinstance(errors, list) and errors:
        return "source-provenance.json records errors for this provenance run"
    status = phase.get("status") if isinstance(phase, dict) else None
    note = row.get("origin_note")
    complete = errors == [] and (
        (status == _PHASE_LOCAL_ONLY and note is None) or (status == _PHASE_SUCCESS and note == NO_ORIGIN_NOTE)
    )
    return (
        None
        if complete
        else "source-provenance.json does not record a completed lookup that found no workbook for these bytes"
    )


def workbook_identity(entries: list[dict[str, Any]], asset: Path | None, phase: Any = None) -> dict[str, Any]:
    """The workbook LUID this unit's renders may be attributed to, or a refusal naming why.

    Returns `{"luid", "match", "workbook_name", "reason", "local"}`. `luid` is None whenever the
    identity is not established, and `reason` then says which precondition failed - which is the
    whole verdict, because a unit with no workbook LUID attributes nothing at all (see
    :func:`select_views`).

    ``local`` is True only for the one case where a missing LUID is the FINDING: a workbook whose single
    sha-matching provenance row says it is not on the server (:func:`_local_workbook_refusal`). Its
    row is then shipped, and attribution is still refused - there is no LUID to attribute to.

    One source, one cross-check: `source-provenance.json` keyed by the asset's **sha256**, checked
    against the asset filename's LUID prefix when there is one. A disagreement fails closed rather
    than picking whichever was read first. ``phase`` is the provenance document's own `phase` block.
    """
    stamped = filename_luid(asset)
    luids = {
        str(entry["origin"]["workbook_luid"])
        for entry in entries
        if isinstance(entry.get("origin"), dict) and entry["origin"].get("workbook_luid")
    }
    if len(luids) > 1:
        return _no_identity(f"source-provenance.json maps this asset's bytes onto {len(luids)} workbook LUIDs")
    if len(entries) > 1:
        return _no_identity(f"source-provenance.json holds {len(entries)} rows for this asset's bytes")
    if not luids:
        return _unrecorded_workbook_identity(entries, asset, phase)

    luid = next(iter(luids))
    if stamped and stamped.casefold() != luid.casefold():
        return _no_identity(
            f"asset filename declares LUID {stamped} but source-provenance.json records {luid} "
            "for these bytes - two identities that disagree are LESS evidence than none"
        )
    origin = next((entry["origin"] for entry in entries if isinstance(entry.get("origin"), dict)), {})
    return {
        "luid": luid,
        "match": origin.get("match"),
        "workbook_name": origin.get("workbook_name"),
        "reason": None,
        "local": False,
    }


def _no_identity(reason: str) -> dict[str, Any]:
    """No usable workbook identity, carrying the precondition that failed."""
    return {"luid": None, "match": None, "workbook_name": None, "reason": reason, "local": False}


def _unrecorded_workbook_identity(entries: list[dict[str, Any]], asset: Path | None, phase: Any) -> dict[str, Any]:
    """The identity of a workbook whose (at most one) matching row records no workbook LUID (#933).

    No row at all is plain absence and is never synthesized into a local finding.
    """
    if not entries:
        return _no_identity("no source-provenance.json entry for this asset's bytes")
    refusal = _local_workbook_refusal(entries, asset, phase)
    if refusal is not None:
        return _no_identity(refusal)
    return {"luid": None, "match": None, "workbook_name": None, "reason": LOCAL_WORKBOOK_REASON, "local": True}


#: What a synthesized datasource provenance row records as its ``origin.match``: the packager hashed
#: the bytes it copied, and that hash is the whole of the claim. Deliberately NOT `sha256`, which in
#: `stamp_tableau_provenance.py`'s vocabulary means "the SERVER's copy hashed the same" - a stronger
#: statement this packager is in no position to make.
PACKAGED_BYTES_MATCH = "packaged_bytes"


def datasource_identity(entries: list[dict[str, Any]], asset: Path | None) -> dict[str, Any]:
    """The DATASOURCE LUID this package's bytes belong to, or a refusal naming why (#562 S2).

    ⚠️ **A different namespace from :func:`workbook_identity`, and it must stay different.** A
    datasource LUID and a workbook LUID are both canonical UUIDs and mean different objects; the
    harvester prefixes a `.tds`/`.tdsx` with the DATASOURCE LUID (see :func:`filename_luid`), so this
    is the one place that prefix is an identity rather than a cross-check. Feeding it into a
    workbook-LUID comparison is a category error that fails OPEN if the namespaces ever collide,
    which is why `package_role_identity` refuses a row carrying the other kind's field.

    Two sources, in order: an upstream `source-provenance.json` row for these exact bytes, and the
    filename prefix. They must agree; a disagreement is refused rather than resolved by whichever was
    read first. A genuinely LOCAL `.tds` has neither, which is an absence, not a failure - the row is
    still written, keyed by sha256 alone, and the server LUID is `not_applicable` downstream.
    """
    stamped = filename_luid(asset)
    luids = {
        str(entry["origin"]["datasource_luid"])
        for entry in entries
        if isinstance(entry.get("origin"), dict) and entry["origin"].get("datasource_luid")
    }
    if len(luids) > 1:
        return _no_datasource_identity(f"source-provenance.json maps these bytes onto {len(luids)} datasource LUIDs")
    recorded = next(iter(luids), None)
    if recorded and stamped and stamped.casefold() != recorded.casefold():
        return _no_datasource_identity(
            "the asset filename declares one datasource LUID and source-provenance.json records "
            "another for these bytes - two identities that disagree are LESS evidence than none"
        )
    luid = recorded or stamped
    origin = next((entry["origin"] for entry in entries if isinstance(entry.get("origin"), dict)), {})
    return {
        "luid": luid,
        "match": origin.get("match") or (PACKAGED_BYTES_MATCH if luid or asset else None),
        "workbook_name": None,
        "reason": None,
    }


def _no_datasource_identity(reason: str) -> dict[str, Any]:
    """A refused datasource identity. Its provenance is SUPPRESSED, exactly as a workbook's is."""
    return {"luid": None, "match": None, "workbook_name": None, "reason": reason}


def datasource_provenance_rows(
    entries: list[dict[str, Any]], asset: Path | None, identity: dict[str, Any]
) -> list[dict[str, Any]]:
    """The one SHA-matching provenance row a datasource package ships.

    ⚠️ **Synthesized only when nothing upstream stamped one, and only from bytes THIS packager
    copied.** `stamp_tableau_provenance.py` walks workbooks, so a datasource unit reached packaging
    with an empty `inputs` list and therefore no record at all of which bytes it was built from - the
    identity every later gate joins on. What is recorded here is exactly what the packager can
    establish first-hand: the packaged basename, the digest of the packaged file, and the datasource
    LUID the harvester wrote into that filename. Nothing is inferred from a display name, and an
    upstream row always wins.
    """
    if entries or asset is None or identity.get("reason"):
        return entries
    digest = sha256_of(asset)
    if digest is None:
        return []
    origin: dict[str, Any] = {"match": identity.get("match") or PACKAGED_BYTES_MATCH}
    if identity.get("luid"):
        origin["datasource_luid"] = identity["luid"]
    return [{"input": {"file": asset.name, "sha256": digest}, "origin": origin}]


# --------------------------------------------------------------------------------------------
# the oracle subset
# --------------------------------------------------------------------------------------------


def select_views(manifest: Any, identity: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """`(this unit's views, route)` from a flat oracle manifest - or `([], reason)`.

    **ONE route: `workbook_luid`.** A display name is not an identity - two projects can hold
    workbooks with the same name, which is the exact ambiguity `_runs/<NNN>-<slug>/` numbering exists
    to avoid elsewhere in this repo (issue #450).

    ⚠️ There WAS a second route here - an exact `workbook_name == <unit>` match guarded by a
    single-owner check - added because `reference_evidence.Evidence.is_for` has the same fallback.
    It is deleted rather than further guarded. Two measurements decided it:

    * it fired **0 times in 67 units** on the reference estate (46 resolve by `workbook_luid`, 21
      attribute nothing), so it was untested-in-production surface with no measured benefit; and
    * a name route is the same class as #450, where `check_unit`'s workbook guard reads a field the
      capture does not write and is inert on **360 of 360** real records - failing OPEN, admitting a
      foreign workbook's render as this unit's evidence.

    Mirroring a fallback that a sibling gate is being fixed to distrust is not a reason to keep it.
    """
    views = [view for view in (manifest or {}).get("views") or [] if isinstance(view, dict)]
    if not views:
        return [], "no views in oracle manifest"

    luid = identity.get("luid")
    if not luid:
        return [], (
            f"no workbook LUID for this unit ({identity.get('reason')}), so no render can be "
            "attributed - a display name is not an identity (#450)"
        )
    picked = [view for view in views if str(view.get("workbook_luid") or "").casefold() == luid.casefold()]
    if not picked:
        return [], f"no oracle view carries workbook_luid {luid}"
    return picked, "workbook_luid"


def view_kind(view: dict[str, Any]) -> str:
    """`dashboard`/`worksheet` when the capture RESOLVED the type, else `unknown`.

    `content_url` is `<wb>/sheets/<view>` for both kinds and is not a discriminator;
    `capture_tableau_oracle.py`'s type resolver is non-fatal, so `unknown` is a real value that must
    be carried and marked rather than defaulted.
    """
    declared = view.get("view_type")
    if isinstance(declared, str) and declared.strip().casefold() in (KIND_DASHBOARD, KIND_WORKSHEET):
        return declared.strip().casefold()
    return KIND_UNKNOWN


def object_filename(name: str, luid: str, taken: set[str]) -> str:
    """A filesystem-safe, collision-free stem for one captured object."""
    cleaned = _UNSAFE.sub("_", str(name or "")).strip(" ._") or "view"
    cleaned = cleaned[:_MAX_OBJECT_NAME].strip(" ._") or "view"
    stem = cleaned
    if stem.casefold() in taken:
        stem = f"{cleaned}__{str(luid)[:8]}"
    suffix = 2
    while stem.casefold() in taken:
        stem = f"{cleaned}__{str(luid)[:8]}_{suffix}"
        suffix += 1
    taken.add(stem.casefold())
    return stem


def _declares_non_relative(declared: str) -> bool:
    """True when a DECLARED string names an absolute, drive-relative or UNC location.

    Extracted so the containment rule has exactly ONE definition. It was inline in
    :func:`_resolve_capture_file`, keyed to the `path` field, and that is precisely how round-4
    review walked around it: `withhold_uncertified_evidence` renames `path` to `retained_path`
    BEFORE the packager looks, so a legacy record's absolute host path met no check at all.

    ⚠️ **Judged on `PureWindowsPath`, never on `Path`, and that is the whole point** (round 7). A
    capture is taken on the operator's Windows host and may be packaged anywhere - this repo's own CI
    is Linux - so the string is Windows-shaped whatever OS reads it. `Path` is the RUNNING platform's
    flavour, and `PurePosixPath` sees `<drive>:\\Users\\<account>\\x` as an ordinary relative filename
    that merely contains backslashes: measured, `is_absolute()`/`.drive` both answer False there and
    the guard silently stopped containing on Linux while passing every assertion on Windows. A guard
    whose protection depends on the OS running it is not a guard. `PureWindowsPath` recognises both
    conventions - `C:\\…`, `C:/…`, `\\\\server\\share\\…` and, with the explicit prefix test beside it,
    POSIX `/home/<user>` and `/Users/<user>` - identically on either host. Same idiom, same reason, as
    `promote_unit.slug_problem`.

    ⚠️ **Round 9 masked this branch a SECOND time, and it is re-anchored again rather than deleted.**
    Round 7 gave the packager a containment question and round 8 isolated this parse with a build
    drive, because containment was silent on one. Round 9's containment covers every absolute
    location, so a build drive no longer isolates anything. What remains ONLY this branch's is a
    **drive-relative** path - `<drive>:secret.png`, a drive with no root separator, which Windows
    resolves against that drive's current directory. It is a real and dangerous shape for
    :func:`_resolve_capture_file` and the containment predicate is silent on it by construction
    (nothing is *rooted*), so it is what
    :func:`test_a_DRIVE_RELATIVE_path_is_refused_by_the_PARSE_half_alone` drives and where the
    mutation is anchored. The pattern to keep noticing: **each time a wider layer lands above this
    one, the proof that this one still runs has to be re-isolated, or the branch quietly becomes
    unfalsifiable.**

    ⚠️ **Issue #516: a single-rooted Windows path (`\\Users\\<account>\\x`, one leading backslash, no
    drive letter) is host-rooted with no `..` involved, and neither `is_absolute()` nor `.drive` sees
    it.** `PureWindowsPath` calls this shape rooted-but-relative-to-the-current-drive - `.root` is
    `'\\'` while `.drive` is `''` - because Windows itself resolves it against whatever drive is
    current, not a fixed one. That is still a host location, never something a customer package may
    contain, so `.root` is checked directly rather than folded into `is_absolute()`, which stays
    `False` for exactly this shape by design.
    """
    candidate = PureWindowsPath(declared)
    return (
        candidate.is_absolute() or bool(candidate.drive) or bool(candidate.root) or declared.startswith(("\\\\", "/"))
    )


def _declares_unsafe_path(declared: str) -> bool:
    """True when a declared string may not ship in the packaged manifest under ANY field name.

    Three disqualifications, and the third is a CONTAINMENT test rather than a parse:

    * **non-relative** - a host path, which names the customer's server, project and operator;
    * **a `..` component** - which claims a location outside the capture;
    * **an absolute location disclosed ANYWHERE INSIDE the string** -
      :func:`host_paths.discloses_host_location`.

    Deliberately a predicate over a VALUE, not a list of blessed field names: a second field name was
    the round-4 defect, and a third one must not reopen it.

    ⚠️ **Round-7 blind-review finding B1: the first two questions are both parses, and a parse is the
    wrong tool for prose.** They ask *"is this string a path?"*, so any prefix hides the answer.
    `classify_export_error` prepends the HTTP status to a server diagnostic and persists it in
    `retry_reasons[]` (`capture_tableau_oracle.py:278,597`), which is precisely where a real customer
    path arrives wrapped in a sentence. Measured on the round-7 tip, one host path, four spellings::

        <profile>\\private\\retry.log                       -> refused
        "HTTP 503: " + it + " could not be opened"         -> SHIPPED into oracle/oracle-manifest.json
        '"' + it + '"'                                     -> SHIPPED
        file:///<drive>/Users/<account>/private/retry.log  -> SHIPPED

    So the question the artifact has to answer is *"does this text DISCLOSE a host path?"*, and it is
    asked with :mod:`host_paths` - imported rather than re-spelled. A package must not be able to ship
    what a commit could not, and three competing definitions of one question is how this class
    survived six rounds.

    ⚠️ **Round-9 blind-review finding: the containment half matched a SPELLING, not the property.**
    It recognised a *profile* root only, so every other absolute location shipped the moment it was
    wrapped in prose - including a real profile path with a real account name, re-spelled as an
    administrative-share UNC or percent-encoded. It now asks
    :func:`host_paths.discloses_host_location`, which normalises the spelling away and then asks one
    question about every rooted form. Measured on the round-8 tip, one wrapper over five locations::

        HTTP 503: <drive>:\\builds\\out\\secret.log ...                      -> SHIPPED
        HTTP 503: \\\\customer-server\\finance-share\\secret.log ...            -> SHIPPED
        HTTP 503: /var/lib/tableau/secret.log ...                          -> SHIPPED
        HTTP 503: \\\\server\\C$\\Users\\<account>\\private\\secret.log ...        -> SHIPPED
        HTTP 503: C%3A%5CUsers%5C<account>%5Cprivate%5Csecret.log ...      -> SHIPPED

    ⚠️ The `..` split is `PureWindowsPath` for the reason in :func:`_declares_non_relative`:
    `PurePosixPath` does not treat `\\` as a separator, so a Windows-shaped `sub\\..\\x` presents as
    ONE component on Linux and the traversal test answers False there while answering True on
    Windows.
    """
    return (
        _declares_non_relative(declared) or discloses_host_location(declared) or ".." in PureWindowsPath(declared).parts
    )


def _contain_unsafe_key(key: Any, taken: dict[str, Any]) -> tuple[Any, bool]:
    """`(key safe to ship, was it refused)` - one dictionary key, collision-disambiguated.

    ⚠️ **Round-7 blind-review finding B2.** :func:`_contain_unsafe_strings` cleaned dictionary VALUES
    and preserved raw KEYS, and `manifest_scope.project` then turns an unenumerated key into a
    diagnostic path that ships in `scope.dropped_fields`. Injected as a view field, measured::

        "<drive>:\\Users\\<account>\\private\\secret": "safe scalar"
          -> "scope": {"dropped_fields": ["views[].<drive>:\\Users\\<account>\\private\\secret"]}

    A key is untrusted input exactly as a value is; the manifest is written by a separate tool against
    a live Tableau server.

    Two properties are copied from :func:`tableau_env._scrub_key`, which already solved this for the
    credential sink and documents why (`tableau_env.py:461-478`):

    * **a collision is disambiguated, never silently dropped** - two distinct unsafe keys both contain
      to the sentinel, and `dict` would keep the last and lose the rest, turning containment into data
      loss;
    * the caller builds its reported path from the CONTAINED key, so the guard cannot re-emit what it
      just caught.

    Non-string keys (JSON has none, but a Python payload may) pass through untouched. An
    already-contained key reports refused, so the walk stays idempotent - including its `#2` collision
    spelling, which a second pass must not re-count as a fresh, safe key.
    """
    if not isinstance(key, str):
        return key, False
    if key == REFUSED_PATH or key.startswith(f"{REFUSED_PATH}#"):
        return key, True
    if not _declares_unsafe_path(key):
        return key, False
    unique, suffix = REFUSED_PATH, 2
    while unique in taken:
        unique, suffix = f"{REFUSED_PATH}#{suffix}", suffix + 1
    return unique, True


def _contain_unsafe_strings(value: Any, prefix: str = "") -> tuple[Any, list[str]]:
    """`(value with EVERY unsafe declared string refused, the JSON paths refused)` - recursive.

    ⚠️ **Round-5 finding.** Rounds 3 and 4 each moved the boundary instead of removing it: round 3
    guarded the `path` NAME, so `retained_path` walked around it; round 4 made the check a predicate
    over a VALUE but iterated `leg.items()` only, so a string inside a retained CONTAINER walked
    around that. Measured on the tip, one absolute host path per shape::

        image.retry_reasons[0]   -> shipped verbatim   (allowlisted SCALAR_LIST)
        image.dimensions_px[0]   -> shipped verbatim   (allowlisted SCALAR_LIST)
        views[].flags[0]         -> shipped verbatim   (view level, never reached the leg guard)
        views[].view_name        -> shipped verbatim   (view level, plain scalar)

    So the invariant is neither a field name nor a top-level value: **no string reachable from a
    shipped document may declare a non-relative or escaping path, wherever it sits.** This walks
    strings in dicts, lists, tuples and any nesting of them, which is why a fourth allowlisted
    container, a nested dict, or a list of dicts cannot reopen it - there is no level left that is
    not visited. Non-string scalars are returned untouched, so counts, verdicts and flags survive.

    ⚠️ **An ALREADY-refused string reports its path too** (round 6). Containment now happens once at
    the source, so by the time a later reader walks the same value the sentinel is all that is left -
    and a walk that reported nothing would silently retire two things this package needs: the leg's
    `ORACLE_OMISSION` diagnosis, and `scope.refused_fields`. Reporting the sentinel makes the walk
    idempotent: running it twice refuses the same set, so containment can move earlier without any
    downstream reader losing what it could previously see.

    ⚠️ **KEYS are contained too, and the reported path is built from the CONTAINED key** (round 7,
    finding B2). A values-only walk left a dictionary key raw, and `manifest_scope.project` re-emitted
    it as a diagnostic `dropped_fields` entry - the guard shipping what it was walking over. This is
    the rule `tableau_env.scrub_tree` already states for the credential sink and for the same reason:
    the field nobody thought about is the one that leaks, and a path built from the RAW key puts the
    secret straight back into the record of having caught it. Collisions are disambiguated by
    :func:`_contain_unsafe_key` rather than letting `dict` drop a field.
    """
    if isinstance(value, str):
        if value == REFUSED_PATH:
            return value, [prefix or "."]
        return (REFUSED_PATH, [prefix or "."]) if _declares_unsafe_path(value) else (value, [])
    if isinstance(value, dict):
        kept: dict[str, Any] = {}
        refused: list[str] = []
        for key, item in value.items():
            safe_key, key_refused = _contain_unsafe_key(key, kept)
            here = f"{prefix}.{safe_key}" if prefix else str(safe_key)
            if key_refused:
                refused.append(f"{here} (key)")
            cleaned, hit = _contain_unsafe_strings(item, here)
            kept[safe_key] = cleaned
            refused.extend(hit)
        return kept, refused
    if isinstance(value, (list, tuple)):
        rows: list[Any] = []
        refused = []
        for index, item in enumerate(value):
            cleaned, hit = _contain_unsafe_strings(item, f"{prefix}[{index}]")
            rows.append(cleaned)
            refused.extend(hit)
        return (tuple(rows) if isinstance(value, tuple) else rows), refused
    return value, []


def _contain_declared_paths(leg: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """`(leg with every unsafe declared string refused, diagnosis)` - the field-AGNOSTIC guard.

    ⚠️ **Round-4 finding 1.** `_resolve_capture_file` protects the `path` field only, so it is a
    guard on one NAME rather than on the manifest. `withhold_uncertified_evidence` demotes an
    uncertified data leg's `path` to `retained_path` before packaging (correctly - the bytes are not
    evidence), and the packager then shipped that value verbatim, allowlisted by `manifest_scope`.
    The measured differential, one certified and one legacy record declaring the SAME absolute path:

        certified_data.path=<refused-by-packager>      # guarded
        legacy_data.retained_path=C:\\Users\\...\\oracle.csv   # shipped

    That is #461's class - a customer package carrying an absolute host path - and this repo is
    public. So the check runs over every string the manifest declared, whatever it called the field.
    Values this packager writes itself (`path`, `packaged_from`) are already normalised and
    capture-relative, so re-checking them is free and keeps the rule unconditional.
    """
    contained, refused = _contain_unsafe_strings(leg)
    if not refused:
        return leg, None
    fields = ", ".join(f"'{name}'" for name in sorted(refused))
    return contained, f"capture declares a non-relative or escaping path in {fields} ({REFUSED_PATH}) - refused"


def _resolve_capture_file(oracle_root: Path, declared: str) -> tuple[Path | None, str | None]:
    """`(resolved file, refusal reason)` for a capture-relative path the MANIFEST asked us to copy.

    ⚠️ **The oracle manifest is UNTRUSTED INPUT.** It is written by a separate tool against a live
    Tableau server, and this function is the boundary where that matters. Round-3 review measured
    both exploits against the previous `source_dir / leg["path"]`:

    * `"../outside-secret.png"` - copied byte-identically into `oracle/worksheet/images/Sales.png`;
    * an absolute path - copied, AND written verbatim into the packaged manifest.

    So the check is containment, not sanitisation of the string: reject an absolute or drive-relative
    path outright, resolve (which follows symlinks and normalises `..`), and require the result to
    stay under the resolved capture root. Resolving both sides is what closes the symlink route - a
    link inside the capture pointing outside it normalises to an outside path, and comparing
    unresolved strings would not see that.

    ⚠️ **The candidate resolves NON-strictly, and the strictness lives in `is_file()` below**
    (round 7). `resolve(strict=True)` is platform-dependent in exactly the case this guard exists
    for: POSIX `realpath` `lstat`s every component, so `sub/../../outside-secret.png` raises
    `FileNotFoundError` on the missing `sub` and was diagnosed as *"does not resolve to a file"* on
    Linux, while Windows normalises `..` textually first, resolves, and correctly reports *"escapes
    the capture root"*. Measured by driving `posixpath.realpath` directly: strict raises, non-strict
    returns the escaping path both times. The traversal was refused either way - `resolved` is `None`
    in both branches - but the DIAGNOSIS flipped, and a refusal that cannot say it refused a
    traversal is one nobody can tell from a missing file. Non-strict resolution still follows every
    symlink that exists, so the containment claim is unchanged; `resolved.is_file()` is what a
    non-existent path now fails, and it fails it identically on both hosts.
    """
    if not declared:
        return None, "capture declares an empty path"
    candidate = Path(declared)
    if _declares_non_relative(declared) or declared == REFUSED_PATH:
        # The sentinel means source containment (round 6) already refused this string, so the
        # declared form no longer exists here. It is diagnosed as the refusal it is, rather than
        # left to `resolve(strict=True)` to report as a missing file - which would read to an
        # operator as a capture defect instead of a refusal this packager made deliberately.
        return None, f"capture declares a non-relative path ({REFUSED_PATH}) - refused"
    try:
        root = oracle_root.resolve(strict=True)
        resolved = (root / candidate).resolve()
    except OSError:
        return None, "capture path does not resolve to a file"
    if not resolved.is_relative_to(root):
        return None, f"capture path escapes the capture root ({REFUSED_PATH}) - refused"
    if not resolved.is_file():
        return None, "capture path does not resolve to a file"
    return resolved, None


def _copy_leg(
    source_dir: Path, dest_dir: Path, leg: Any, target: Path, rel_prefix: str
) -> tuple[dict[str, Any] | None, str | None]:
    """`(rewritten leg, omission reason)` for one render or data leg.

    ⚠️ Every branch returns through :func:`_contain_declared_paths`, including the ones that copy
    nothing. A leg the packager declines to copy is not a leg it may echo verbatim - that was
    round-4 finding 1, where an uncertified data leg's `retained_path` reached the packaged manifest
    without meeting any check.
    """
    if not isinstance(leg, dict):
        return None, None
    if leg.get("status") != "ok" or not isinstance(leg.get("path"), str):
        return _contain_declared_paths(_state_withheld_bytes(dict(leg)))
    origin, refusal = _resolve_capture_file(source_dir, leg["path"])
    if origin is None:
        rewritten = dict(leg)
        rewritten["status"] = OMITTED_STATUS
        rewritten["packaging_reason"] = refusal or "capture path unusable"
        rewritten["path"] = REFUSED_PATH
        contained, _ = _contain_declared_paths(rewritten)
        return contained, rewritten["packaging_reason"]
    destination = dest_dir / target
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origin, destination)
    rewritten = dict(leg)
    rewritten["path"] = f"{rel_prefix}/{target.name}"
    # Normalised and capture-RELATIVE, never the declared string: the declared form is attacker-
    # controlled and was how an absolute host path reached the packaged manifest.
    rewritten["packaged_from"] = origin.resolve().relative_to(source_dir.resolve()).as_posix()
    return _contain_declared_paths(rewritten)


def _state_withheld_bytes(leg: dict[str, Any]) -> dict[str, Any]:
    """Say, in the packaged leg itself, that withheld bytes are NOT in this package.

    ⚠️ Round-4 finding 1, second half: `retained_path` survives packaging while the bytes it names
    deliberately do not, so read against the package the reference dangles. The bytes cannot be
    copied - they are uncertified, and shipping them under `<kind>/data/` is the fail-open #480
    exists to close - and dropping the pointer would lose the operator's only route back to them in
    the capture they still hold. So the reference is KEPT and disambiguated: it is capture-relative,
    and the leg says so rather than leaving a consumer to discover it by a failed open.

    Keyed on `tableau_oracle_manifest`'s own constant, not on a name this module invents, so the
    vocabulary stays owned by the module that writes it.
    """
    if not isinstance(leg.get(tableau_oracle_manifest.RETAINED_PATH_KEY), str):
        return leg
    return {
        **leg,
        "packaging_reason": (
            "uncertified bytes are retained in the CAPTURE and are deliberately not packaged; "
            f"'{tableau_oracle_manifest.RETAINED_PATH_KEY}' is relative to that capture, not to this package"
        ),
    }


def package_oracle(  # pylint: disable=too-many-locals
    views: list[dict[str, Any]], manifest: Any, oracle_dir: Path, dest: Path, unit: str = ""
) -> dict[str, Any]:
    """Copy this unit's renders and numbers into `<dest>`, type-separated, and rewrite the manifest.

    Bytes are copied verbatim, so every `sha256`/`bytes` the capture recorded still verifies -
    `reference_evidence.render_facts` checks exactly those, and a re-encoded copy would be rejected.
    Only `path` changes.

    ⚠️ An UNASSESSABLE data leg is normalised BEFORE anything is copied (#480). `_copy_leg` keys on
    `path`, so a leg that still names uncertified bytes there - which is every such leg in a capture
    written before the rule - would be copied into `<kind>/data/<stem>.csv` and shipped to the
    consumer as numbers. Demoting first means those bytes simply have no `path` to copy, and the
    packaged manifest carries `retained_path` plus the reason instead.
    ⚠️ **Round 6 contains the view at the SOURCE, not at each consumer.** Rounds 3, 4 and 5 each
    contained a value at the reader that had just leaked - a field name, a top-level value, then the
    scoped `oracle-manifest.json` document - and each was followed by a reader nobody had enumerated.
    Measured on the tip of round 5, with `view_luid` and `view_type` declaring host paths::

        oracle-manifest view_luid:                     <refused-by-packager>   # swept
        package-manifest oracle.objects[0].view_luid:  <drive>:\\Users\\...    # built beside it
        handover.md: UNTYPED_RENDER ... luid=<drive>:\\Users\\...              # rendered from it

    So the view is contained ONCE here, before any field of it is read, and `objects`, `omissions`,
    the packaged record, the filename stem and every artifact derived from them are contained BY
    CONSTRUCTION. A consumer added later inherits that rather than needing a sixth guard. Legs keep
    their own diagnosis because :func:`_contain_unsafe_strings` reports an already-refused string as
    refused, so the walk is idempotent and `_copy_leg` still says WHICH field it refused and why.
    """
    views = tableau_oracle_manifest.withhold_uncertified_evidence(views)
    taken: set[str] = set()
    packaged: list[dict[str, Any]] = []
    objects: list[dict[str, Any]] = []
    omissions: list[dict[str, Any]] = []

    for raw_view in views:
        view = _contain_unsafe_strings(raw_view)[0]
        kind = view_kind(view)
        luid = str(view.get("view_luid") or "")
        stem = object_filename(str(view.get("view_name") or view.get("view_url_name") or ""), luid, taken)
        record = dict(view)
        images: list[str] = []

        for leg_name in RENDER_LEGS:
            suffix = Path(str((view.get(leg_name) or {}).get("path") or "")).suffix or f".{leg_name}"
            rewritten, reason = _copy_leg(
                oracle_dir, dest, view.get(leg_name), Path(kind) / "images" / f"{stem}{suffix}", f"{kind}/images"
            )
            if rewritten is not None:
                record[leg_name] = rewritten
            if reason:
                omissions.append({"view_luid": luid, "leg": leg_name, "reason": reason})
            elif rewritten is not None and rewritten.get("status") == "ok":
                images.append(str(rewritten["path"]))

        rewritten, reason = _copy_leg(
            oracle_dir, dest, view.get("data"), Path(kind) / "data" / f"{stem}.csv", f"{kind}/data"
        )
        if rewritten is not None:
            record["data"] = rewritten
        if reason:
            omissions.append({"view_luid": luid, "leg": "data", "reason": reason})
        # `.get`, not `[...]`: an UNASSESSABLE leg is `status: ok` with NO `path` (#480), and that is
        # exactly the record that must ship no numbers. Subscripting it raised `KeyError` here, which
        # is fail-closed but crashes the packager on a capture it is meant to handle.
        numbers = (
            str(rewritten.get("path"))
            if rewritten is not None and rewritten.get("status") == "ok" and rewritten.get("path") and not reason
            else None
        )

        record["packaged_object_stem"] = stem
        packaged.append(record)
        objects.append(
            {
                "name": view.get("view_name"),
                "view_luid": luid,
                "view_type": kind,
                "declared_view_type": view.get("view_type"),
                # Visual and numeric are kept APART, not merged into one file list. The operator asked
                # for both and they answer different questions - and merging them mislabels a
                # data-only view as a render, which `grep -c ^ORACLE_RENDER` would then over-report.
                "images": images,
                "data": numbers,
            }
        )

    scoped = _scope_oracle_manifest(manifest, packaged, objects, unit)
    write_json(dest / "oracle-manifest.json", scoped)
    return {"objects": objects, "omissions": omissions}


def _scope_oracle_manifest(
    manifest: Any, packaged: list[dict[str, Any]], objects: list[dict[str, Any]], unit: str
) -> dict[str, Any]:
    """The capture manifest rebuilt for ONE unit: allowlisted, and every count RECOMPUTED.

    ⚠️ **Round-2 finding: this was a denylist too** - it copied every manifest key except `views`,
    so a package holding 23 views shipped **22 fields byte-identical to the 360-view estate
    manifest**. `view_count` was rewritten to 23 while `view_types` still totalled 360
    (`dashboard: 60, worksheet: 300`), beside `captured_complete: 312` and `failed: 47`. A consumer
    reading those numbers is reading the estate and being told it is this unit.

    Two different remedies, because the fields fail differently:

    * **counts are RECOMPUTED from the packaged views**, not dropped - `view_count`, `view_types` and
      the per-leg `*_ok` tallies all describe what actually shipped, and the leg tallies are taken
      AFTER copying, so a leg the packager refused is not counted as present.
    * **estate-run and foreign-identity fields are DROPPED** - `elapsed_sec`, `total_retries`,
      `total_reauths` describe the whole capture run; `captured_complete`, `failed`, `data_empty`,
      `credential_blocked`, `reference_missing`, `reference_required` and
      `credential_scrubbed_at_sink` encode capture-time semantics this packager cannot reconstruct
      faithfully, and inventing a per-unit definition under an existing name would be worse than
      omitting it.
    """
    narrowed = dict(manifest if isinstance(manifest, dict) else {})
    # ⚠️ DERIVED here, not merely carried (#480). A capture written by a current run already flags
    # its own views, but an OLDER `oracle-manifest.json` predates the flag entirely -- and that is
    # exactly the input the review's reproduction used: a `status: ok` data leg with no `row_count`,
    # shipped with `flags` absent, which is what a clean capture looks like. The estate-wide COUNTS
    # stay dropped because this packager cannot reconstruct them, but the per-view rule needs no
    # estate context, so it is applied from the SHARED predicate rather than re-implemented.
    narrowed["views"] = tableau_oracle_manifest.flag_empty(packaged)
    scoped, dropped = project(narrowed, ORACLE_MANIFEST_ALLOW)

    shipped = scoped.get("views") or []
    counts = dict.fromkeys(KIND_DIRS, 0)
    for obj in objects:
        counts[obj["view_type"]] = counts.get(obj["view_type"], 0) + 1
    scoped["view_count"] = len(shipped)
    scoped["view_types"] = counts
    for leg in (*RENDER_LEGS, "data"):
        scoped[f"{leg}_ok"] = sum(
            1 for view in shipped if isinstance(view.get(leg), dict) and view[leg].get("status") == "ok"
        )
    stamped = stamp_scope(scoped, unit, dropped, "oracle-manifest.json views filtered to this unit, counts recomputed")
    # ⚠️ #480 round 5. Containment is a property of the DOCUMENT, not of a leg. `_copy_leg` guards
    # the four legs it copies, so a string the allowlist retains anywhere ELSE - `views[].flags[]`
    # and `views[].view_name` both measured shipping an absolute host path - never met a check at
    # all. Sweeping the document closes every level at once, including any field a future allowlist
    # entry adds, and the refusals are RECORDED rather than silently scrubbed.
    #
    # ⚠️ **Round-7 finding B2, second half: this sweep runs LAST, after `stamp_scope`, and nothing
    # may be appended to the document after it.** It used to run on `scoped` and `stamp_scope` then
    # appended `scope.dropped_fields` - field PATHS built by `project()` from the untrusted
    # manifest's own key names - so a key nobody enumerated shipped verbatim inside the record of
    # having dropped it. Sweeping `scoped` and then adding to it means "contained by construction"
    # was false for every later stage; sweeping the STAMPED document makes it true for `scope.unit`,
    # `scope.kept_fields` and `scope.dropped_fields` alike, and for whatever a future `stamp_scope`
    # adds. `refused_fields` is the ONE thing written afterwards and it is safe BY CONSTRUCTION, not
    # by inspection: every entry is a JSON path this walk built from CONTAINED keys and integer
    # indexes, which is exactly the `tableau_env.scrub_tree` rule - the report of a catch must not
    # re-emit what was caught.
    stamped, refused = _contain_unsafe_strings(stamped)
    if refused:
        stamped["scope"]["refused_fields"] = sorted(refused)
    return stamped


# --------------------------------------------------------------------------------------------
# the greppable handover
# --------------------------------------------------------------------------------------------


def visual_pages(report_dir: Path | None) -> dict[str, str]:
    """`{visual id: page id}` from the PBIR tree, so an emptied visual can name its page.

    The engine's `pbip_ref_drops[]` rows carry only `visual` - measured, the three keys are
    `dropped`, `emptied`, `visual` across all 28 rows of a real estate run - and a bare
    `v-page-Dashboard06ca9874` is not something an operator can act on.
    """
    if report_dir is None or not report_dir.is_dir():
        return {}
    pages = report_dir / "definition" / "pages"
    return {
        visual.name: page.name
        for page in sorted(pages.iterdir() if pages.is_dir() else [])
        if (page / "visuals").is_dir()
        for visual in sorted((page / "visuals").iterdir())
        if visual.is_dir()
    }


def _field(value: Any) -> str:
    """One `key=value` field's value: single-line, never empty, so a line always has all its fields."""
    text = " ".join(str(value).split()) if value not in (None, "") else "-"
    return text.replace("|", "/")


def handover_lines(workbook: dict[str, Any], pages: dict[str, str]) -> list[str]:
    """The flat, one-finding-per-line body, EMPTIED VISUALS FIRST.

    `read_handover.py` documents why they lead: an emptied visual renders blank on a report that
    validates clean, and nothing else in the toolkit surfaces them - 15 sat unremarked beside a
    170-item worklist. Every line is `PREFIX key=value ...` so `grep '^EMPTIED_VISUAL'` is the whole
    interface.
    """
    lines: list[str] = []
    for drop in read_handover._emptied_visuals(workbook):  # pylint: disable=protected-access
        visual = str(drop.get("visual") or "")
        dropped = "; ".join(str(item) for item in drop.get("dropped") or []) or "-"
        lines.append(
            f"EMPTIED_VISUAL page={_field(pages.get(visual, 'unknown'))} visual={_field(visual)} "
            f"dropped={_field(dropped)}"
        )

    for request in read_handover.requests_of(workbook):
        lines.append(
            f"STUB_MEASURE table={_field(request.get('target_table'))} name={_field(request.get('name'))} "
            f"role={_field(request.get('role'))} category={_field(request.get('category'))} "
            f"blocked_by={_field(', '.join(str(x) for x in request.get('blocked_by') or []) or '-')} "
            f"formula={_field(request.get('formula'))}"
        )

    for item in read_handover.report_items_of(workbook):
        lines.append(
            f"WORKLIST severity={_field(item.get('severity'))} category={_field(item.get('category'))} "
            f"page={_field(item.get('page_display') or item.get('page'))} visual={_field(item.get('visual'))} "
            f"worksheet={_field(item.get('worksheet'))} reason={_field(item.get('reason'))} "
            f"remediation={_field(item.get('remediation'))}"
        )

    for row in workbook.get("visuals_projecting_stub_measures") or []:
        if isinstance(row, dict):
            lines.append(
                f"STUB_PROJECTED page={_field(row.get('page'))} visual={_field(row.get('visual'))} "
                f"measure={_field(row.get('measure'))}"
            )

    status, warnings = read_handover.pbip_warning_status(workbook)
    for warning in warnings:
        lines.append(f"PBIP_WARNING text={_field(warning)}")
    if status not in (read_handover.PBIP_WARNING_PRESENT, read_handover.PBIP_WARNING_NONE):
        lines.append(f"PBIP_WARNING_UNRECORDED status={_field(status)}")

    for row in workbook.get("viz_fidelity") or []:
        if isinstance(row, dict) and row.get("evidence") != "emitted+linted":
            lines.append(
                f"FIDELITY evidence={_field(row.get('evidence'))} tier={_field(row.get('tier'))} "
                f"worksheet={_field(row.get('worksheet'))} visual_type={_field(row.get('visual_type'))} "
                f"reason={_field(row.get('reason'))}"
            )
    return lines


def render_handover(result: dict[str, Any], workbook: dict[str, Any] | None, pages: dict[str, str]) -> str:
    """The whole `handover.md`: a header an agent can read, then one finding per line."""
    identity = result["workbook_identity"]
    head = [
        f"# handover: {result['unit']}",
        "#",
        "# One finding per line, `PREFIX key=value ...`. Grep a prefix; do not parse this as prose.",
        "# Prefixes, in the order they appear: EMPTIED_VISUAL (blank on a report that validates "
        "clean - fix first), STUB_MEASURE, WORKLIST, STUB_PROJECTED, PBIP_WARNING, FIDELITY,",
        "#   then the reference inventory: ORACLE_ATTRIBUTION, ORACLE_RENDER, ORACLE_NO_RENDER, "
        "UNTYPED_RENDER, ORACLE_OMISSION, PACKAGE_NOTE.",
        "#",
        f"UNIT name={_field(result['unit'])} kind={_field(result['kind'])} engine={_field(result.get('engine'))}",
        f"PACKAGE spec={_field(result['artifacts'].get('migration_spec'))} "
        f"source={_field(result['artifacts'].get('asset'))} "
        f"brief={_field(result['artifacts'].get('migration_brief'))} "
        f"report={_field(result['artifacts'].get('report'))} model={_field(result['artifacts'].get('model'))}",
    ]
    body = handover_lines(workbook, pages) if workbook else ["PACKAGE_NOTE text=no handover slice for this unit"]

    oracle = result["oracle"]
    tail = [
        f"ORACLE_ATTRIBUTION route={_field(oracle.get('route'))} luid={_field(identity.get('luid'))} "
        f"match={_field(identity.get('match'))} views={_field(len(oracle.get('objects') or []))} "
        f"reason={_field(identity.get('reason') or oracle.get('reason'))}"
    ]
    for obj in oracle.get("objects") or []:
        # Three prefixes, not one, and keyed on the IMAGE legs alone: a selected view with no usable
        # render must not be greppable as a render. `grep -c ^ORACLE_RENDER` is the inventory an agent
        # will trust, and counting a data-only view into it over-reports the reference they think they
        # have. `unknown` wins over both, because "I cannot tell what this is a picture of" is the
        # louder fact.
        if obj["view_type"] == KIND_UNKNOWN:
            prefix = "UNTYPED_RENDER"
        else:
            prefix = "ORACLE_RENDER" if obj["images"] else "ORACLE_NO_RENDER"
        tail.append(
            f"{prefix} type={_field(obj['view_type'])} object={_field(obj['name'])} "
            f"luid={_field(obj['view_luid'])} images={_field(', '.join(obj['images']) or 'none')} "
            f"data={_field(obj['data'] or 'none')}"
        )
    for omission in oracle.get("omissions") or []:
        tail.append(
            f"ORACLE_OMISSION view={_field(omission.get('view_luid'))} leg={_field(omission.get('leg'))} "
            f"reason={_field(omission.get('reason'))}"
        )
    for note in result.get("notes") or []:
        tail.append(f"PACKAGE_NOTE text={_field(note)}")
    return "\n".join(head + [""] + body + [""] + tail) + "\n"


README = """# {unit}

## Data access (not the final START_READY verdict)

{data_access}

{data_access_pending}

Diagnostic handover package for one migration unit ({kind}). It may carry imported rows, reference
evidence, source bytes and engine output; `package-manifest.json` names what is present and every
omission. If it carries a location placeholder it is **not bound to a location**, so do this FIRST,
wherever this folder now is, before opening the model. Use THIS FOLDER'S PATH, never a bare unit name.
The order is bind, public stdout-only START_READY, diagnostic work, caller-pinned final check, then
identical-token promotion:

    python scripts/set_data_folder.py --package <path-to-this-folder>
    python scripts/check_reference_readiness.py <path-to-this-folder> --json -
    python scripts/check_unit.py <path-to-this-folder>
    python scripts/check_unit.py <path-to-this-folder> --scope all --receipt-sha256 <caller-held-final-sha256>
    python scripts/promote_unit.py --package <path-to-this-folder> --slug <delivery-slug> --receipt-sha256 <caller-held-final-sha256>

Run the last two commands only AFTER the commissioned work and final-v3 evidence are ready, using
the identical final token supplied by the caller: exactly 64 lowercase hex characters, no prefix.
Do not compute, discover or recover a token from package files, history, environment or a promotion
record. Tokenless all-scope is diagnostic CANNOT_ESTABLISH/nonzero; layer scopes never COMPLETE.
Only the pinned all-scope checker can establish COMPLETE for that current package snapshot.
It does not authenticate the token's producer, prove original commissioning or identify latest-ever
history. Required/unknown numeric comparison remains CANNOT_ESTABLISH(NUMERIC); current strict v2
numeric `none` waives only that comparison and the checker discloses it explicitly.
`--force` conflicts with the token before any effects. A forced shipment records exactly:
**PROMOTED unchecked; Phase-2 COMPLETE was not established.**
Shipment containment/content/data/host-path/transaction guards still apply. Public evidence contract:
`scripts/README.md` (Phase-2 COMPLETE); promotion is not deployment or receiving-machine proof.

Why binding is a step rather than something already done for you: Power Query rejects a relative
`File.Contents` argument outright, so a folder parameter has to name an ABSOLUTE directory, and the
machine that built this package cannot know where you will put it. Baking in the builder's own path
is what made a moved package silently unable to reach rows that were sitting right beside it. So the
model reads `{package_root}` and the command above resolves it here; `package-manifest.json`'s
`data_sources.binding` records the state, and re-run it after every move.

A page counts as REBUILT only when its `displayName` EXACTLY equals an expected object's name AND it
ships at least one visual; one that pairs by name with no visual is reported `blank` and FAILS. The
expected set is every dashboard PLUS every worksheet not placed on one.

| path | what it is |
|---|---|
| `handover.md` | every engine finding, one per line, emptied visuals first. **Start here.** |
| `handover/{unit}.json` | the engine's slice for THIS workbook; `python scripts/read_handover.py handover/{unit}.json --viz`. Estate-wide sections are not shipped; absolute host paths are redacted. |
| `fabric/` | the engine WORKING COPY - **edit here**, and when you work from a package THIS tree is canonical; `<bundle>/pbip/` never promotes over it. Re-running `package_unit.py` into this folder REFUSES (exit 3) rather than discarding what you changed - `--discard-package-edits` overrides. Declared-edit tooling (`declare_generated_edit.py`, `--tamper`) is bundle-only. |
| `assets/` | the Tableau source this was built from |
| `data/` | the rows the model imports, shipped with it (#461), reached through a `{package_root}` folder parameter in `expressions.tmdl` - see the binding command above. Absent when nothing was shipped - either the model imports nothing, or a source it names was unavailable when this was packaged, in which case that literal now reads `{unavailable}` rather than a path on the builder's machine and `package-manifest.json`'s `data_sources` says which, one line per source, repeated in `handover.md` as a `PACKAGE_NOTE`. |
| `migration-spec.json` | the parsed source; the expected page set both gates grade against |
| `migration-brief.md` | **what this migration is FOR**, copied from the dispatcher: scope, fidelity bar, autonomy, refresh strategy, and what was pre-authorized if we hit a wall. A copy, so it travels with the package; the dispatcher's own file stays authoritative and its path is deliberately not recorded here. Absent only when the packager was given none - `package-manifest.json`'s notes then say so. |
| `data-access.json` | The strict nine-field authority projection, declared as `artifacts.data_access` and hashed in `contents.files`. Blocked/cannot-establish never mean ready; authorized model-only remains **UNVALIDATED**, with a structural-only ceiling. A live source ships as `live_unproven`: dispatchable but **UNVALIDATED** until `check_unit.py`'s `data-evidence` row proves real rows at sign-off. |
| `migration-spec.schema.json` | the CONTRACT `validate_spec.py` enforces. Read it before appending a `limitations_encountered` entry: exactly `item`/`issue`/`severity`/`stage`, `additionalProperties: false`, so one invented field rejects every entry. |
| `reference/` | explicitly supplied original Tableau screenshots plus their existing `manifest.json`; only manifest-declared image bytes are copied. The manifest's source/image hashes, provider, kind and capability ceiling are preserved rather than restamped. |
| `oracle/` | this unit's Tableau reference, split `dashboard/` vs `worksheet/` vs `unknown/` (**singular** - the directory is the object kind, not a plural). `oracle/*/data/*.csv` is the NUMERIC oracle - exact labels and figures, no OCR and no judgement. |
| `report.json` | **gate input, and readable.** The engine's classification of THIS unit - workbook vs datasource - which is what earns a datasource-only unit `NOT_APPLICABLE` instead of a finding. Scoped to this unit. |
| `source-provenance.json` | **gate input.** The only trusted route from this package's asset to a Tableau workbook LUID, keyed by the asset's sha256; `origin.revision_match` (else `origin.match`) decides whether a render can be trusted - see UNFIXABLE below. An entry ships only when attribution was NOT refused (`scope.suppressed_reason`). |
| `engine-output-receipt.json` | **read `engine.version` when a result looks wrong** - it establishes which engine built this, so version drift stays checkable months later. Install paths are not shipped. |
| `package-manifest.json` | what was assembled, and every omission with its reason. Its `contents.files` digest is how a re-run knows this package has been edited and refuses to overwrite it. |

`oracle/` images are **layout/text grade only**: a capture is taken in the view's default state with
no `?vf_` filter pinning, so a visual PASS signed off on one alone is overstated, and it is no claim
of byte-faithfulness - see `ORACLE_ATTRIBUTION ... match=` in `handover.md`, and log the ceiling in
`limitations_encountered`. The `.png` is the only leg you can LOOK at; the `.svg` carries labels and
values as greppable `<text>` elements, except where labels render as paths - zero text is not zero
content.

{numeric_guidance}

## UNFIXABLE FROM THIS PACKAGE

`source-provenance.json` can report `origin.match: "name_only"` with no `origin.revision_match` verdict -
local and server bytes may DIFFER, so an oracle render may depict a different build than `assets/`. Re-stamping needs
`stamp_tableau_provenance.py`, Tableau Server credentials AND the fields `scope.dropped_fields`
strips here: `origin.remote_sha256`, `origin.server`, `origin.site`. Measured consequence: every
emitted page then reads `UNVERIFIABLE - REVISION NOT ESTABLISHED`, so `check_reference_readiness.py`
can NEVER exit 0 from this package alone. Log it; this does not waive the data-access credential stop.
"""


# --------------------------------------------------------------------------------------------
# packaging one unit
# --------------------------------------------------------------------------------------------


def _require_reference_local(path: Path) -> None:
    try:
        tableau_oracle_manifest.require_local_recovery_path(path)
    except tableau_oracle_manifest.OracleRecoveryRefusal as error:
        raise PackagingError("reference_path_unsafe") from error


def _reference_location(path: Path) -> Path:
    _require_reference_local(path)
    try:
        return _report_location(path)
    except (OSError, RuntimeError, ValueError) as error:
        raise PackagingError("reference_path_unsafe") from error


def _admit_reference_root(reference_dir: Path, out_root: Path, unit: str) -> Path:
    """Reject links and lexical/native overlap before opening a reference or touching working trees."""
    reference = _reference_location(reference_dir)
    locations = tuple(_reference_location(root) for root in (out_root, *package_roots(out_root, unit)))
    try:
        if _construction_directory(reference) is None:
            raise PackagingError("reference_path_unsafe")
        source_identity = _report_entry_identity(reference)
        source_ancestors = {_report_entry_identity(parent) for parent in reference.parents}
        observations = [
            (
                location,
                _report_entry_identity(location),
                {_report_entry_identity(parent) for parent in location.parents},
            )
            for location in locations
        ]
    except (OSError, RuntimeError, ValueError) as error:
        raise PackagingError("reference_path_unsafe") from error
    for location, identity, ancestors in observations:
        if (
            reference.is_relative_to(location)
            or location.is_relative_to(reference)
            or (identity is not None and identity in {source_identity, *source_ancestors})
            or source_identity in ancestors
        ):
            raise PackagingError("reference_source_overlap")
    return reference


def _reference_image(reference_dir: Path, image: Any) -> Path:
    if not isinstance(image, str) or not pfs.is_canonical_key(image) or pfs.alias_key(image) == "manifest.json":
        raise PackagingError("reference_image_path_unsafe")
    origin = _reference_location(reference_dir / PurePosixPath(image))
    if not origin.is_relative_to(reference_dir):
        raise PackagingError("reference_path_unsafe")
    try:
        regular = stat.S_ISREG(origin.lstat().st_mode)
    except OSError:
        regular = False
    if not regular:
        raise PackagingError(f"reference_image_missing_or_unsafe: {image}: capture path does not resolve to a file")
    return origin


_REFERENCE_LUID_FIELDS = frozenset({"workbook_luid", "source_workbook_luid"})
_REFERENCE_KIND_FIELDS = frozenset({"view_type", "object_type"})


def _reference_contract_fields(record: dict[str, Any], required: set[str], optional: frozenset[str]) -> None:
    if not required <= set(record) <= required | optional:
        raise PackagingError("reference_manifest_contract")
    for key in _REFERENCE_LUID_FIELDS & record.keys():
        value = record[key]
        if value is not None and not (
            isinstance(value, str) and value == value.strip().lower() and tableau_view_types.is_luid(value)
        ):
            raise PackagingError("reference_manifest_contract")
    for key in _REFERENCE_KIND_FIELDS & record.keys():
        if record[key] not in (KIND_DASHBOARD, KIND_WORKSHEET):
            raise PackagingError("reference_manifest_contract")


def _reference_strings_safe(value: Any) -> bool:
    """Use the shipping privacy authorities, rejecting rather than redacting held original bytes."""
    if isinstance(value, str):
        return (
            len(value) <= 1024
            and value.isprintable()
            and not discloses_host_location(value)
            and not tableau_env.contains_credential(value)
        )
    if isinstance(value, dict):
        return all(_reference_strings_safe(key) and _reference_strings_safe(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_reference_strings_safe(item) for item in value)
    return True


def _reference_state_contract(state: dict[str, Any]) -> None:
    _reference_contract_fields(
        state,
        {"state_slug", "state", "image", "provider", "capabilities", "dimensions", "sha256", "numeric_oracle"},
        _REFERENCE_LUID_FIELDS | _REFERENCE_KIND_FIELDS | {"bytes"},
    )
    capabilities = state["capabilities"]
    if (
        state["state_slug"] != "default"
        or state["state"] != {}
        or state["numeric_oracle"] is not None
        or state["provider"] not in ("manual", "public_playwright", "embedded_thumbnail")
    ):
        raise PackagingError("reference_manifest_contract")
    if (
        not isinstance(capabilities, list)
        or not capabilities
        or any(cap not in (reference_evidence.CAP_LAYOUT, reference_evidence.CAP_TEXT) for cap in capabilities)
        or len(set(capabilities)) != len(capabilities)
        or reference_evidence.provider_grade(state["provider"], capabilities).startswith("!")
    ):
        raise PackagingError("reference_manifest_contract")
    if (
        not isinstance(state["image"], str)
        or PurePosixPath(state["image"]).suffix.lower() != ".png"
        or not isinstance(state["sha256"], str)
        or re.fullmatch(r"[0-9a-f]{64}", state["sha256"]) is None
    ):
        raise PackagingError("reference_manifest_contract")
    dimensions = state["dimensions"]
    if not isinstance(dimensions, dict) or not {"w", "h"} <= set(dimensions) <= {"w", "h", "dpr"}:
        raise PackagingError("reference_manifest_contract")
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value <= 0
        for value in (dimensions["w"], dimensions["h"], *([state["bytes"]] if "bytes" in state else []))
    ):
        raise PackagingError("reference_manifest_contract")
    if "dpr" in dimensions:
        dpr = dimensions["dpr"]
        if not isinstance(dpr, (int, float)) or isinstance(dpr, bool) or dpr <= 0:
            raise PackagingError("reference_manifest_contract")


def _validate_reference_contract(payload: dict[str, Any]) -> None:
    """Closed capture format plus known identity enrichment; no numeric or filter-state authority."""
    _reference_contract_fields(payload, {"captured_at", "source_workbook_sha256", "dashboards"}, _REFERENCE_LUID_FIELDS)
    digest = payload["source_workbook_sha256"]
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise PackagingError("reference_manifest_contract")
    timestamp = payload["captured_at"]
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if isinstance(timestamp, str) else None
    except ValueError:
        parsed = None
    if (
        parsed is None
        or parsed.tzinfo != timezone.utc
        or parsed.isoformat().replace("+00:00", "Z") != timestamp
        or not _reference_strings_safe(payload)
    ):
        raise PackagingError("reference_manifest_contract")
    for entry in payload["dashboards"]:
        _reference_contract_fields(entry, {"name", "states"}, _REFERENCE_LUID_FIELDS | _REFERENCE_KIND_FIELDS)
        if not isinstance(entry["name"], str) or not entry["name"].strip():
            raise PackagingError("reference_manifest_contract")
        for state in entry["states"]:
            _reference_state_contract(state)
            kinds = {record[key] for record in (entry, state) for key in _REFERENCE_KIND_FIELDS & record.keys()}
            if len(kinds) > 1:
                raise PackagingError("reference_manifest_contract")


def _read_reference(reference_dir: Path) -> dict[str, bytes]:  # pylint: disable=too-many-locals
    """Admit the manifest before reading it, then all declared regular members before construction."""
    manifest_path = _reference_location(reference_dir / "manifest.json")
    if not manifest_path.is_relative_to(reference_dir):
        raise PackagingError("reference_path_unsafe")
    try:
        if not stat.S_ISREG(manifest_path.lstat().st_mode):
            raise PackagingError("reference_path_unsafe")
        raw = manifest_path.read_bytes()
        payload = pfs.parse_manifest_text(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, pfs._ManifestError) as error:  # pylint: disable=protected-access
        raise PackagingError("reference_manifest_unreadable") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("dashboards"), list):
        raise PackagingError("reference_manifest_malformed")
    dashboards = payload["dashboards"]
    if not dashboards:
        raise PackagingError("reference_manifest_empty")
    records: list[dict[str, Any]] = []
    for dashboard in dashboards:
        if not isinstance(dashboard, dict) or not isinstance(dashboard.get("states"), list):
            raise PackagingError("reference_manifest_malformed")
        states = dashboard["states"]
        if not states:
            raise PackagingError("reference_manifest_empty")
        if any(not isinstance(state, dict) for state in states):
            raise PackagingError("reference_manifest_malformed")
        records.extend(states)
    _validate_reference_contract(payload)
    members: dict[str, Path] = {}
    for state in records:
        image = state["image"]
        origin = _reference_image(reference_dir, image)
        if any(pfs.alias_key(image) == pfs.alias_key(other) and image != other for other in members):
            raise PackagingError("reference_image_path_unsafe")
        members[image] = origin
    try:
        content = {relative: origin.read_bytes() for relative, origin in members.items()}
    except OSError as error:
        raise PackagingError("reference_image_unreadable") from error
    return {"manifest.json": raw, **content}


def _stage_reference(reference: dict[str, bytes] | None, dest: Path) -> None:
    """Copy only the admitted original bytes, never re-open an input after scratch cleanup."""
    if reference is None:
        return
    target = dest / "reference"
    target.mkdir(parents=True, exist_ok=True)
    for relative, content in reference.items():
        landing = target / PurePosixPath(relative)
        landing.parent.mkdir(parents=True, exist_ok=True)
        landing.write_bytes(content)


def _copy_fabric(bundle: Path, unit: str, dest: Path) -> tuple[str | None, str | None]:
    """Copy the engine WORKING COPY into `<dest>/fabric/`; `(report name, model name)`.

    `pbip/<Unit>/` is copied whole so `definition.pbir`'s `byPath` - measured as
    `../<Model>.SemanticModel`, and a model name that differs from the unit name in 27 of 62 units -
    keeps resolving. `reports/` is the engine BASELINE and is never shipped: no model sits beside it.
    """
    source = bundle / "pbip" / unit
    if not source.is_dir():
        return None, None
    shutil.copytree(source, dest / "fabric", dirs_exist_ok=True)
    report = next((path.name for path in sorted((dest / "fabric").iterdir()) if path.name.endswith(".Report")), None)
    model = next(
        (path.name for path in sorted((dest / "fabric").iterdir()) if path.name.endswith(".SemanticModel")), None
    )
    return report, model


def _model_tmdl(dest: Path, model_name: str | None) -> list[Path]:
    """Every `.tmdl` document of the packaged model, or an empty list when there is no model."""
    if not model_name:
        return []
    definition = dest / "fabric" / model_name / "definition"
    return sorted(definition.rglob("*.tmdl")) if definition.is_dir() else []


def _packaged_data_target(source: str, taken: dict[str, str], *, keep_leaf_only: bool = False) -> str:
    """A stable, package-relative home for one referenced source, unique within this package.

    Readable first - `data/<parent folder>/<file name>` keeps a handover folder browsable - but two
    different sources can share both, and the engine's extract paths are exactly that shape
    (`.../<table>/federated_<hash>/Extract_Extract.csv`). A collision is therefore resolved by
    digesting the FULL original path, never by overwriting: two sources landing on one file would
    silently repoint one partition at the other's rows.

    ``keep_leaf_only`` is the folder-parameter case, where the literal already names a directory and
    its own leaf is the meaningful name (`<Unit>.Data`).

    ⚠️ **Uniqueness is judged over the DESTINATION TREE, not over the reservation string** - a
    folder claims everything beneath it. Blind-review finding 1: a folder source containing
    `same/x.csv` reserved `same`, a bare file whose readable home was `same/x.csv` reserved
    `same/x.csv`, the two strings differed so neither looked taken, and the second copy overwrote
    the first on disk. The package then exited 0 with TWO manifest entries for one path and one
    partition reading another table's rows - which `check_datamodel.py` cannot see, because the
    model is structurally perfect. Comparing whole strings closed the same-shape case only; the
    ancestor test closes every combination of the two shapes.
    """
    original = PurePosixPath(source.replace("\\", "/").rstrip("/"))
    name = _UNSAFE.sub("_", original.name)[:_MAX_OBJECT_NAME] or "data"
    if keep_leaf_only:
        candidate = name
    else:
        parent = _UNSAFE.sub("_", original.parent.name)[:_MAX_OBJECT_NAME] or "source"
        candidate = f"{parent}/{name}"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    width = 8
    while _destination_taken(candidate, source, taken):
        if width > len(digest):
            raise PackagingError(f"no free packaged destination for {_leaf(source)}")
        candidate = f"{digest[:width]}/{name}"
        width += 8
    taken[candidate] = source
    return candidate


def _destination_taken(candidate: str, source: str, taken: dict[str, str]) -> bool:
    """Whether ``candidate`` collides with a destination another source already claimed.

    A collision is not only an equal path: a FOLDER destination owns its whole subtree, so
    `same/x.csv` collides with `same` in both directions. Compared case-insensitively because the
    package is routinely assembled and opened on Windows, where `Same/X.csv` and `same/x.csv` are
    one file - a case-sensitive dict would have called them distinct and let one overwrite the other.
    """
    key = candidate.casefold()
    for existing, owner in taken.items():
        if owner == source:
            continue
        claimed = existing.casefold()
        if key == claimed or key.startswith(f"{claimed}/") or claimed.startswith(f"{key}/"):
            return True
    return False


def _assert_distinct_destinations(record: dict[str, Any]) -> None:
    """Tripwire: two shipped entries naming one path means a partition reads another table's rows.

    :func:`_packaged_data_target` makes this unreachable. It is asserted anyway because the failure
    it guards is invisible downstream - the model loads, `check_datamodel.py` exits 0, and only the
    NUMBERS are wrong - so a regression must stop packaging rather than be discovered by a customer.
    """
    seen: list[str] = [row["path"].casefold() for row in record["shipped"]]
    duplicates = sorted({row["path"] for row in record["shipped"] if seen.count(row["path"].casefold()) > 1})
    if duplicates:
        raise PackagingError(
            "two sources were packaged onto the same destination, so a partition would read another "
            f"table's rows: {', '.join(duplicates)}"
        )


def _path_verdict(value: str) -> str:
    """`PATH_LITERAL` / `NOT_A_PATH` / `UNCLASSIFIED` for one absolute quoted literal.

    A Windows drive or UNC prefix is unambiguous. A POSIX-absolute literal mostly is NOT: measured on
    estate run 408, 9 POSIX-absolute literals appear and 8 are false positives - a Databricks
    `HttpPath = "/sql/1.0/warehouses/<id>"` in three units, and a bare `"/"` inside a
    `TableauFormula` annotation in two more. A file suffix keeps the one genuine hit (a macOS `.xlsx`
    baked into a source workbook); a TRAILING SEPARATOR is the directory convention and keeps the
    other genuine shape, a folder parameter such as `"/Users/<person>/Data/"`.

    ⚠️ **What is left over is UNCLASSIFIED, never clean.** Requiring a suffix and calling everything
    else "not a path" is what let `SourceFolder = "/Users/<person>/Data/"` through packaging
    unchanged, with no folder shipped and NO omission recorded (blind-review finding 5). The
    remaining shape - POSIX-absolute, no suffix, no trailing separator - genuinely cannot be told
    from a service path without probing, so it gets its own verdict and its own recorded reason.

    ⚠️ **This answers the question from the STRING ALONE, so it can only ever return UNCLASSIFIED
    for the Databricks shape above.** The role a literal plays in the surrounding M is a second,
    stronger source of evidence, and callers that have the document text consult it first - see
    :data:`SERVICE_ROUTE_RE` and :func:`_service_routes`. Do not fold that into this function by
    pattern-matching `/sql/`: what makes the endpoint a non-path is the field it is assigned to,
    not the letters in it.
    """
    if WINDOWS_PATH_RE.match(value) or UNC_PATH_RE.match(value):
        return PATH_LITERAL
    if not value.startswith("/"):
        return NOT_A_PATH
    if value.strip() == "/":
        return NOT_A_PATH
    if PurePosixPath(value.rstrip("/")).suffix or value.endswith("/"):
        return PATH_LITERAL
    return UNCLASSIFIED


def _is_path_literal(value: str) -> bool:
    """Whether an absolute literal is a FILE SYSTEM path this packager should ACT on.

    ⚠️ **False here means "do not act on it", NOT "definitely not a path".** It collapses
    :data:`NOT_A_PATH` and :data:`UNCLASSIFIED` into one answer because the two callers that use it
    both ask the same narrow question - "should I ship this?" - and the answer is no either way. A
    caller that has to distinguish *reported* from *silent* must call :func:`_path_verdict`; reading
    a False here as a clean bill of health is exactly how the unassessable bucket gets emptied.
    """
    return _path_verdict(value) == PATH_LITERAL


def _service_routes(text: str) -> set[str]:
    """Literals in ``text`` whose ROLE proves they are not file-system paths.

    Shape-only classification cannot separate a Databricks warehouse endpoint from a mount point:
    `"/sql/1.0/warehouses/<id>"` and `"/mnt/lake/warehouse"` are the same string shape, so
    :func:`_path_verdict` returns UNCLASSIFIED for both, and the packager would ask a human to check
    an endpoint by hand in three of estate run 408's units. The field it is assigned to settles it -
    `HttpPath` takes a route and cannot take a path - so this is evidence, not a guess, and it is
    read from the document the literal actually lives in.
    """
    return {match.group(1) for match in SERVICE_ROUTE_RE.finditer(text)}


def _inside(root: Path, value: str) -> bool:
    """Whether an absolute literal points INSIDE ``root``, judged LEXICALLY and PER FLAVOUR.

    ⚠️ **Never `Path.resolve()` one of these literals.** A UNC literal naming a host that does not
    exist blocks on SMB name resolution: measured by PR #462, that took one test module from 30
    seconds to **52 minutes** and starved a subprocess into its 600 s timeout. Containment is a
    question about the STRING, not about what happens to be mounted.

    ⚠️ **It is also a question about the literal's OWN flavour, not the host's.** This used to
    answer through `PureWindowsPath` unconditionally, whose comparison is case-INSENSITIVE, so on
    Linux an external `/data/Extract.csv` was judged to be inside a package at `/DATA`: skipped by
    localization AND by the post-rewrite scan, it reached the clean bucket with no shipment, no
    omission and no rewrite (blind-review round-2 finding 2). :func:`path_flavour.inside` decides
    flavour lexically first and then compares with that flavour's case rules.
    """
    return inside_lexically(root, value)


def _ceiling_refusal(size: int) -> str | None:
    """The refusal for a source over the package ceiling, or None. ONE comparison site on purpose.

    Both shapes - a bare file and the selected members of a folder - are measured against it here, so
    the ceiling cannot be enforced for one and forgotten for the other.
    """
    if size > MAX_DATA_BYTES:
        return f"{size / 1048576:.1f} MB exceeds the {MAX_DATA_BYTES / 1048576:.0f} MB package ceiling"
    return None


def _classify_source(value: str, *, expect_dir: bool = False) -> tuple[Path | None, str | None]:
    """`(readable path, refusal)` for one absolute literal, WITHOUT ever probing a UNC host.

    The UNC carve-out is the same hazard as :func:`_inside`: `Path.is_file()` on `\\\\nowhere\\share`
    blocks on SMB name resolution for minutes, and packaging must not be able to hang. A UNC source
    is therefore refused unprobed and recorded, which is loud and instant; the promotion gate
    (`promote_unit.py`, exit 5) refuses such a model anyway.

    ⚠️ **A FOREIGN-flavour literal is refused unprobed too, and for a worse reason than hanging.**
    `Path` is the host's, so on Windows `Path("/Users/<person>/Data/x.xlsx").is_file()` is resolved
    against the CURRENT DRIVE: a macOS literal matched `C:\\Users\\<person>\\Data\\x.xlsx` and
    unrelated local bytes were packaged as the customer's source, silently and with a clean exit
    (blind-review round-2 finding 2). Letting the host reinterpret a path it cannot own is not a
    fallback, it is a wrong answer, so the flavour is checked before anything is probed.

    A directory is only checked for EXISTENCE here. Its size is measured over the members a
    partition actually names (:func:`_relocate_folder`), because those are the only bytes the
    package ships - weighing the whole tree would refuse a 300 MB folder for one 4 KB CSV.
    """
    if UNC_PATH_RE.match(value):
        return None, "a UNC path is not probed, because resolving an absent host can block for minutes"
    if not is_host_native(value):
        return None, (
            f"names a {flavour(value) or 'relative'} path, which this machine cannot resolve without "
            "reinterpreting it as a local one"
        )
    path = Path(value)
    if expect_dir:
        if not path.is_dir():
            return None, "the folder it names is not present on the packaging machine"
        return path, None
    if not path.is_file():
        return None, "not present on the packaging machine, so its bytes could not be shipped"
    refusal = _ceiling_refusal(path.stat().st_size)
    return (None, refusal) if refusal else (path, None)


def _declared_expressions(documents: list[Path]) -> set[str]:
    """Every M expression name the model already declares, case-folded and unquoted."""
    return {
        _bare_name(match.group(1))
        for document in documents
        for match in EXPRESSION_NAME_RE.finditer(document.read_text(encoding="utf-8"))
    }


def _bare_name(token: str) -> str:
    """Decode TMDL names and the legacy M-quoted declaration spelling without folding case."""
    token = token.strip()
    if token.startswith("'") and token.endswith("'"):
        return token[1:-1].replace("''", "'")
    if token.startswith('#"') and token.endswith('"'):
        return token[2:-1].replace('""', '"')
    return token


@dataclass(frozen=True, repr=False)
class FolderRoot:  # pylint: disable=too-many-instance-attributes
    """Private selected identity and byte span; never a diagnostic or serialization payload."""

    member: str
    symbol: str
    name_token: str
    value_span: tuple[int, int]
    value: str
    ordinal: int
    mode: str = NAMED_FILES
    tails: tuple[str, ...] = ()
    tail_spans: tuple[tuple[str, int, int], ...] = ()


@dataclass(frozen=True)
class FolderParameterDecision:
    """The interpreter owns direction; consumers only map the four states to their exits."""

    state: Literal["zero", "selected", "refused", "unassessable"]
    root: FolderRoot | None = field(repr=False)
    code: str


def _folder_blocks(text: str) -> list[tuple[str, int, int]] | None:
    """Reject carriers the existing extractor cannot account for, rather than call them absent."""
    blocks = m_syntax.iter_m_blocks_text(text)
    starts = {start for _body, start, _col in blocks}
    covered = {line for body, start, _col in blocks for line in range(start, start + body.count("\n") + 1)}
    kind, pending = None, False
    non_m_indent = None
    for number, line in enumerate(text.splitlines(), 1):
        if (number in covered and number not in starts) or (
            non_m_indent is not None and (not line.strip() or len(line) - len(line.lstrip()) > non_m_indent)
        ):
            continue
        non_m_indent = None
        header = re.match(r"^[ \t]*(expression|partition|source|table)\b", line)
        if header is None:
            continue
        if header[1] in ("partition", "table"):
            match = _PARTITION_HEADER_RE.fullmatch(line) if header[1] == "partition" else None
            if pending or (header[1] == "partition" and match is None):
                return None
            kind = match[1].lower() if match is not None else None
            pending = kind == "m"
        elif header[1] == "expression":
            if number not in starts or EXPRESSION_NAME_RE.match(line) is None:
                return None
        elif kind in (None, "m"):
            if not pending or number not in starts:
                return None
            pending = False
        else:
            non_m_indent = len(line) - len(line.lstrip())
    for body, _start, _col in blocks:
        lines = body.split("\n")
        if (lines[0].strip() and any(line.strip() for line in lines[1:])) or body.lstrip().startswith("```"):
            return None
    return None if pending else blocks


def _m_symbol(token: m_syntax.Token) -> str | None:
    if token.kind == "ident":
        return token.text
    if token.kind == "string" and token.text.startswith('#"'):
        return _bare_name(token.text) if "#(" not in token.text else None
    return None


def _m_literal(token: m_syntax.Token) -> str | None:
    if token.kind != "string" or not token.text.startswith('"') or "#(" in token.text:
        return None
    return token.text[1:-1].replace('""', '"')


def _folder_literal_value(tokens: list[m_syntax.Token]) -> str | None:
    """Only a complete text literal, optionally followed by one metadata record, is a value span."""
    value = _m_literal(tokens[0]) if tokens else None
    if value is None or len(tokens) == 1:
        return value
    if len(tokens) < 4 or tokens[1].text != "meta" or tokens[2].text != "[":
        return None
    depth = 0
    for index, token in enumerate(tokens[2:], 2):
        if token.kind == "punct":
            if token.text in m_syntax.PAIRS:
                depth += 1
            elif token.text in m_syntax.CLOSERS:
                depth -= 1
        if depth == 0:
            return value if index == len(tokens) - 1 else None
    return None


def _m_token_span(raw: bytes, start: int, first_col: int, token: m_syntax.Token) -> tuple[int, int]:
    """The interior of a string token in original UTF-8 bytes, not normalized extracted text."""
    text = raw.decode("utf-8")
    unmarked = text.lstrip("\ufeff")
    lines = unmarked.splitlines(keepends=True)
    offset = len(text) - len(unmarked) + sum(len(line) for line in lines[: start + token.line - 2])
    offset += token.col - 1 + (first_col if token.line == 1 else 0)
    return (
        len(text[: offset + 1].encode("utf-8")),
        len(text[: offset + len(token.text) - 1].encode("utf-8")),
    )


def _folder_declaration(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    member: str, raw: bytes, start: int, first_col: int, tokens: list[m_syntax.Token], ordinal: int
) -> tuple[str, FolderRoot | None] | None:
    declaration = EXPRESSION_NAME_RE.match(raw.decode("utf-8").lstrip("\ufeff").splitlines()[start - 1])
    if declaration is None:
        return None
    symbol = _bare_name(declaration[1])
    value = _folder_literal_value(tokens)
    if value is None:
        return symbol, None
    return symbol, FolderRoot(
        member, symbol, declaration[1], _m_token_span(raw, start, first_col, tokens[0]), value, ordinal
    )


def _folder_tail_key(tail: str) -> str | None:
    key = "/".join(re.split(r"[\\/]+", tail.lstrip("\\/")))
    return key if pfs.is_canonical_key(key) else None


def _folder_first_argument(  # pylint: disable=too-many-return-statements
    reader: str, argument: list[m_syntax.Token], declarations: dict[str, FolderRoot | None]
) -> tuple[FolderRoot | None, str | None, str | None]:
    """A bounded leading-symbol/literal-tail grammar, never prefix matching or alias expansion."""
    if len(argument) == 1 and _m_literal(argument[0]) is not None:
        return None, None, None
    symbol = _m_symbol(argument[0]) if argument else None
    if symbol is None:
        return None, None, "folder_parameter_reader_unsupported"
    if symbol not in declarations:
        return None, None, "folder_parameter_unknown_symbol"
    root = declarations[symbol]
    if root is None or not root.value or any(ord(char) < 32 for char in root.value):
        return None, None, "folder_parameter_value_unsupported"
    if reader != "File.Contents":
        return (root, None, None) if len(argument) == 1 else (None, None, "folder_parameter_reader_unsupported")
    if len(argument) < 3 or len(argument) % 2 != 1:
        return None, None, "folder_parameter_tail_unsupported"
    pieces = []
    for index in range(1, len(argument), 2):
        literal = _m_literal(argument[index + 1])
        if argument[index].text != "&" or literal is None:
            return None, None, "folder_parameter_tail_unsupported"
        pieces.append(literal)
    tail = "".join(pieces)
    if _folder_tail_key(tail) is None or not (root.value.endswith(("\\", "/")) or tail.startswith(("\\", "/"))):
        return None, None, "folder_parameter_tail_unsafe"
    return root, tail, None


def _folder_field_names(tokens: list[m_syntax.Token]) -> set[int]:
    """Mark only bracket field-name slots; record values remain executable tokens."""
    names: set[int] = set()
    frames: list[tuple[str, bool, int]] = []
    for token in tokens:
        if token.kind == "punct" and token.text in m_syntax.PAIRS:
            frames.append((token.text, token.text == "[", 0))
            continue
        if token.kind == "punct" and token.text in m_syntax.CLOSERS:
            frames.pop()
            continue
        if not frames or frames[-1][0] != "[":
            continue
        opener, in_name, lets = frames[-1]
        if token.kind == "punct" and token.text == "=":
            in_name = False
        elif token.kind == "punct" and token.text == "," and not lets:
            in_name = True
        elif in_name:
            names.add(id(token))
        elif token.kind == "keyword":
            # A comma inside a record's let value starts a binding, not another field.
            if token.text == "let":
                lets += 1
            elif token.text == "in" and lets:
                lets -= 1
        frames[-1] = (opener, in_name, lets)
    return names


def _folder_selection(  # pylint: disable=too-many-locals,too-many-branches,too-many-return-statements,protected-access
    blocks: list[list[m_syntax.Token]],
    declarations: dict[str, FolderRoot | None],
    locations: dict[int, tuple[str, int, int]],
) -> FolderParameterDecision:
    candidates: dict[str, FolderRoot] = {}
    tails: dict[str, set[str]] = {}
    whole, allowed = set(), set()
    tail_spans: dict[str, set[tuple[str, int, int]]] = {}
    literal_root = False
    for tokens in blocks:
        field_names = _folder_field_names(tokens)
        allowed.update(field_names)
        for index, token in enumerate(tokens):
            reader = _m_symbol(token)
            if reader not in _FOLDER_READERS or id(token) in field_names:
                continue
            if index + 1 == len(tokens) or tokens[index + 1].text != "(":
                return FolderParameterDecision("refused", None, "folder_parameter_reader_unsupported")
            arguments = m_syntax._function_arguments(tokens, index + 1)
            if not arguments or not arguments[0]:
                return FolderParameterDecision("unassessable", None, "folder_parameter_malformed_m")
            root, tail, code = _folder_first_argument(reader, arguments[0], declarations)
            if code is not None:
                return FolderParameterDecision("refused", None, code)
            if root is None:
                literal = _m_literal(arguments[0][0]) or ""
                literal_root |= (
                    reader == "File.Contents" and _is_path_literal(literal) and not UNC_PATH_RE.match(literal)
                )
                continue
            candidates[root.symbol] = root
            allowed.add(id(arguments[0][0]))
            tails.setdefault(root.symbol, set())
            tail_spans.setdefault(root.symbol, set()).update(locations[id(piece)] for piece in arguments[0][2::2])
            if tail is None:
                whole.add(root.symbol)
            else:
                tails[root.symbol].add(tail)
    if not candidates:
        return FolderParameterDecision("zero", None, "folder_parameter_zero")
    if len(candidates) != 1:
        return FolderParameterDecision("refused", None, "folder_parameter_multiple")
    root = next(iter(candidates.values()))
    if any(_m_symbol(token) == root.symbol and id(token) not in allowed for tokens in blocks for token in tokens):
        return FolderParameterDecision("refused", None, "folder_parameter_role_conflict")
    if literal_root:
        return FolderParameterDecision("refused", None, "folder_parameter_generated_root")
    return FolderParameterDecision(
        "selected",
        replace(
            root,
            mode=WHOLE_FOLDER if root.symbol in whole else NAMED_FILES,
            tails=tuple(sorted(tails[root.symbol])),
            tail_spans=tuple(sorted(tail_spans[root.symbol])),
        ),
        "folder_parameter_selected",
    )


def _folder_unassessed_comments(body: str, tokens: list[m_syntax.Token]) -> bool:
    """The reused lexer stops at the first block terminator; refuse nesting in its trivia gaps."""
    starts = [0, *(index + 1 for index, char in enumerate(body) if char == "\n")]
    gap_start = 0
    for token in [*tokens, None]:
        end = starts[token.line - 1] + token.col - 1 if token is not None else len(body)
        for comment in re.finditer(r"//[^\n]*|/\*.*?(?:\*/|\Z)", body[gap_start:end], re.DOTALL):
            text = comment[0]
            if text.startswith("/*") and "/*" in text[2:]:
                return True
        gap_start = end + (len(token.text) if token is not None else 0)
    return False


def _folder_syntax_code(body: str, tokens: list[m_syntax.Token]) -> str | None:
    # pylint: disable=protected-access
    if _folder_unassessed_comments(body, tokens):
        return "folder_parameter_unextractable_m"
    unfinished = tokens and (
        (tokens[-1].kind == "punct" and tokens[-1].text in {",", "&", "+", "-", "*", "/", "=", "<", ">", "|", "@", ":"})
        or (tokens[-1].kind == "keyword" and tokens[-1].text in {"and", "or", "as", "is", "meta", "otherwise"})
    )
    stray_close = any(
        left.kind == right.kind == "punct" and left.text == "*" and right.text == "/"
        for left, right in zip(tokens, tokens[1:], strict=False)
    )
    if not tokens or unfinished or stray_close or m_syntax._check_expression(Path("held.tmdl"), body):
        return "folder_parameter_malformed_m"
    return None


def interpret_folder_parameter(  # pylint: disable=too-many-locals,protected-access
    documents: Sequence[tuple[str, bytes]],
) -> FolderParameterDecision:
    """Pure, model-wide role selection from held bytes; unsupported M never silently becomes zero.

    Identity joins are case-sensitive; duplicate TMDL identities also refuse case-folded aliases.
    The bounded M grammar reuses the model gate's tokenizer/structural checks and held-text extractor.
    No filesystem, manifest, logging, or consumer-specific failure direction lives here.
    """
    if len({member for member, _raw in documents}) != len(documents):
        return FolderParameterDecision("refused", None, "folder_parameter_identity_ambiguous")
    declarations, names, blocks, locations = {}, [], [], {}
    for member, raw in documents:
        try:
            text = raw.decode("utf-8").lstrip("\ufeff")
        except UnicodeDecodeError:
            return FolderParameterDecision("unassessable", None, "folder_parameter_decode")
        extracted = _folder_blocks(text)
        if extracted is None:
            return FolderParameterDecision("unassessable", None, "folder_parameter_unextractable_m")
        ordinal = 0
        for body, start, first_col in extracted:
            tokens, _errors = m_syntax._tokenize(body)
            code = _folder_syntax_code(body, tokens)
            if code is not None:
                return FolderParameterDecision("unassessable", None, code)
            locations.update(
                (id(token), (member, *_m_token_span(raw, start, first_col, token)))
                for token in tokens
                if _m_literal(token) is not None
            )
            declaration = _folder_declaration(member, raw, start, first_col, tokens, ordinal)
            if declaration is not None:
                symbol, root = declaration
                names.append(symbol.casefold())
                declarations[symbol] = root
                ordinal += 1
            blocks.append(tokens)
    if len(set(names)) != len(names):
        return FolderParameterDecision("refused", None, "folder_parameter_identity_ambiguous")
    return _folder_selection(blocks, declarations, locations)


def _held_folder_documents(documents: list[Path], dest: Path) -> dict[str, tuple[Path, bytes]]:
    """Read one owned model once; keys passed to the interpreter are model-relative."""
    try:
        return {
            PurePosixPath(*document.relative_to(dest / "fabric").parts[1:]).as_posix(): (
                document,
                document.read_bytes(),
            )
            for document in documents
        }
    except OSError as error:
        raise UnassessableInput("", ["folder_parameter_model_unreadable"], error) from error


def _assembly_folder_root(decision: FolderParameterDecision) -> FolderRoot | None:
    if decision.state == "refused":
        raise PackagingError(decision.code, reason_code=decision.code)
    if decision.state == "unassessable":
        failure = UnassessableInput("", [decision.code])
        failure.reason_code = decision.code
        raise failure
    if decision.state == "zero":
        return None
    assert decision.state == "selected" and decision.root is not None
    return decision.root


def _folder_cleanup_spans(documents: list[Path], dest: Path) -> dict[Path, list[tuple[int, int]]]:
    """A leading slash inside a proven concatenated tail is not a second absolute source."""
    held = _held_folder_documents(documents, dest)
    root = _assembly_folder_root(interpret_folder_parameter([(key, raw) for key, (_path, raw) in held.items()]))
    spans: dict[Path, list[tuple[int, int]]] = {}
    for member, start, end in root.tail_spans if root is not None else ():
        path, raw = held[member]
        spans.setdefault(path, []).append((len(raw[:start].decode("utf-8")), len(raw[:end].decode("utf-8"))))
    return spans


def _path_scan_text(document: Path, tails: dict[Path, list[tuple[int, int]]] | None) -> tuple[str, str]:
    text = document.read_bytes().decode("utf-8")
    masked = text
    for start, end in reversed((tails or {}).get(document, [])):
        masked = masked[:start] + " " * (end - start) + masked[end:]
    return text, masked


def _literal_file_uses(raw: bytes) -> list[tuple[str, tuple[int, int]]]:
    """Existing literal materialization, restricted to executable first arguments and exact spans."""
    # pylint: disable=protected-access
    uses = []
    for body, start, first_col in _folder_blocks(raw.decode("utf-8").lstrip("\ufeff")) or ():
        tokens, _errors = m_syntax._tokenize(body)
        for index, token in enumerate(tokens[:-1]):
            if _m_symbol(token) != "File.Contents" or tokens[index + 1].text != "(":
                continue
            arguments = m_syntax._function_arguments(tokens, index + 1)
            if not arguments or len(arguments[0]) != 1:
                continue
            literal = _m_literal(arguments[0][0])
            if literal is not None:
                uses.append((literal, _m_token_span(raw, start, first_col, arguments[0][0])))
    return uses


def _data_folder_param(documents: list[Path]) -> str:
    """A parameter name the model does NOT already declare.

    ⚠️ **Both preferred names can be taken, and the old check could not even see one of them.**
    Blind-review finding 4: a model already declaring `DataFolder` AND `PackageDataFolder` loads
    fine (`check_datamodel.py` exit 0), packaging appended a SECOND `PackageDataFolder`, exited 0,
    and AMO then refused the model - packaging turned a loadable model into an unloadable one. The
    substring test made it worse than it looks: `"DataFolder" in text` is TRUE for a model that
    declares only `PackageDataFolder`, so that model got a duplicate too. Names are now read as
    DECLARATIONS and the fallback is numbered, so a free name always exists.
    """
    declared = {name.casefold() for name in _declared_expressions(documents)}
    for candidate in (DATA_FOLDER_PARAM, FALLBACK_DATA_FOLDER_PARAM):
        if candidate.casefold() not in declared:
            return candidate
    suffix = 2
    while f"{FALLBACK_DATA_FOLDER_PARAM}{suffix}".casefold() in declared:
        suffix += 1
    return f"{FALLBACK_DATA_FOLDER_PARAM}{suffix}"


def _path_separator(base: str) -> str:
    """The separator ``base`` already uses, so a path EXTENDED from it stays internally consistent.

    ⚠️ **This is the fix for a Linux-only defect that Windows structurally cannot see.** Every one of
    these values was composed with a literal ``\\``, which on Windows is right and on Linux produces
    ``/tmp/.../out/Book\\data\\`` - one path segment with backslashes inside it, naming a directory
    that does not exist. Both separators resolve on Windows, so the bug was invisible in every local
    run and only ubuntu CI failed (PR #463).

    Derived from the VALUE rather than from ``os.sep`` on purpose. What matters is not the platform
    doing the composing, it is that the finished literal - which Power Query parses as ONE path - is
    not half Windows and half POSIX. Taking it from the base also makes the rule testable on either
    platform: pass a POSIX base on Windows and the answer must still be ``/``, which is what lets a
    Windows-only run demonstrate this failing.

    ⚠️ It reads the base's FLAVOUR first (:func:`path_flavour.separator`), so `C:/runs/out` - a
    Windows path written with forward slashes - still answers ``\\``. "Does the string contain a
    backslash" was only ever a proxy for the question, and `set_data_folder.py` shares this one
    composer rather than re-deriving it (round-2 finding 4).
    """
    return flavour_separator(base)


def _package_data_folder(final: PurePath) -> str:
    """The folder parameter's value: the package's own `data/`, PLACEHOLDER-rooted, trailing separator.

    ⚠️ **``final`` supplies the SEPARATOR only - never the path.** Writing the package's absolute
    build-time location here is blind-review round-2 finding 1: the rows then have exactly one
    reachable address, the one the builder's machine had, and moving the handover folder leaves them
    present and unreachable. See :data:`PACKAGE_ROOT_TOKEN` for the design and what it costs.

    The trailing separator is load-bearing - :func:`_rewrite_partitions` concatenates a relative tail
    straight onto it - so it is produced here, once, in the same flavour as the rest of the value.
    """
    sep = _path_separator(str(final))
    return f"{PACKAGE_ROOT_TOKEN}{sep}{DATA_DIR}{sep}"


def _host_local(value: str) -> bool:
    """Whether a literal is rooted in ONE MACHINE's own filesystem, so it means nothing anywhere else.

    A drive letter and a POSIX root are machine-bound; `C:\\Users\\<builder>\\...` names the
    packaging host and nothing else, which is why an unshippable one is neutralized rather than
    shipped (:data:`UNAVAILABLE_TOKEN`). A UNC literal is not: it names a share on a network that the
    recipient may share, and this packager deliberately never probed it, so it has no evidence to
    destroy a working configuration with.
    """
    return flavour(value) is not None and not UNC_PATH_RE.match(value)


def _neutralized(value: str, final: Path) -> str:
    """What replaces an unshippable host-rooted literal: a token that resolves nowhere, plus its leaf."""
    return f"{UNAVAILABLE_TOKEN}{_path_separator(str(final))}{_leaf(value)}"


def _write_data_folder_expression(dest: Path, final: Path, model_name: str, parameter: str) -> None:
    """Declare the folder parameter, in the exact shape this repo's committed models already use.

    ⚠️ The value is the FINAL package's own separator flavour, and a PLACEHOLDER root - never
    ``dest``, and since round-2 finding 1 never ``final`` either. Assembly runs in the hidden staging
    directory :func:`staging_dir` names, which `replace_dir` renames afterwards, so writing ``dest``
    here bakes a path that stops existing the moment packaging succeeds - and it would still LOOK
    right in the file. Writing ``final`` bakes the builder's own location into a deliverable that
    exists to be moved. See :data:`PACKAGE_ROOT_TOKEN`.

    Appended rather than overwritten: `expressions.tmdl` is a list of expression objects, and an
    engine model that grows one later must not have it silently replaced. The `lineageTag` is a
    uuid5 of the model and parameter names so repackaging the same unit is byte-stable.
    """
    path = dest / "fabric" / model_name / "definition" / EXPRESSIONS_TMDL
    lineage = uuid.uuid5(uuid.NAMESPACE_URL, f"package_unit:{model_name}:{parameter}")
    block = (
        f'expression {parameter} = "{_package_data_folder(final)}" '
        'meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n'
        f"\tlineageTag: {lineage}\n\n"
        "\tannotation PBI_ResultType = Text\n\n"
    )
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    separator = "\n" if existing and not existing.endswith("\n\n") else ""
    path.write_text(existing + separator + block, encoding="utf-8")


def _localize_data_sources(dest: Path, final: Path, model_name: str | None) -> dict[str, Any]:
    """Ship every externally-referenced source INTO the package and repoint the model at it (#461).

    The defect: `_copy_fabric` copies the engine's working copy verbatim, and the engine writes
    absolute machine-local paths into the model, pointing back into the originating bundle. So a
    "self-contained" package (#446) carried none of its own rows, opened empty in Desktop with no
    `.pbi/cache.abf` to fall back on, could not refresh on any other machine, and embedded a real
    username in a public repo's deliverable-to-be.

    TWO shapes, because one of them is every datasource-only unit in the estate (see
    :data:`ABSOLUTE_LITERAL_RE`): a bare `File.Contents("<file>")`, and a folder PARAMETER whose
    value is a directory the partitions concatenate a file name onto. They are repaired
    differently - the first is repointed at a new parameter, the second keeps its own parameter and
    has only its VALUE moved - but both end with every literal resolving inside the package.

    What this does NOT do, deliberately: rewrite a literal to a relative path. Power Query rejects a
    relative `File.Contents` argument outright, so that would produce a model refreshing NOWHERE -
    strictly worse than one refreshing on a single machine. A folder PARAMETER is the documented
    workaround and is already this repo's committed convention; see :data:`DATA_FOLDER_PARAM`. What
    it also does not do, since round-2 finding 1, is name the BUILDER's location in that parameter:
    the value is placeholder-rooted and the package is BOUND on consumption
    (:data:`PACKAGE_ROOT_TOKEN`).

    Every reference ends in exactly one of three recorded states - shipped, an omission naming its
    reason, or (for a network share this packager may not probe) retained and recorded. There is no
    silent fourth one: that rule covers the literals this packager cannot even CLASSIFY
    (:data:`UNCLASSIFIED_REASON`), which used to be the silent state. A host-rooted literal that
    could not be shipped is NEUTRALIZED rather than left in place: it named the builder's machine,
    so leaving it ships a username to a customer and promises rows the package does not carry.
    Findings carry the LEAF name only, never the absolute path (convention adopted from #462).
    """
    record: dict[str, Any] = {
        "parameter": None,
        "shipped": [],
        "omissions": [],
        "bytes": 0,
        "neutralized": [],
        "retained_network": [],
        "binding": None,
        "self_contained": True,
    }
    documents = _model_tmdl(dest, model_name)
    if not documents:
        return record
    taken: dict[str, str] = {}
    accounted: set[str] = set()
    _localize_folder_parameters(documents, dest, final, record, taken, accounted)
    _localize_file_literals(documents, dest, final, record, taken, model_name, accounted)
    written = _model_tmdl(dest, model_name)
    tails = _folder_cleanup_spans(written, dest)
    record["omissions"].extend(_external_after_rewrite(written, final, accounted, tails))
    neutralized, retained = _neutralize_unshipped(written, final, tails)
    record["neutralized"] = sorted(set(record["neutralized"]) | set(neutralized))
    record["retained_network"] = sorted(set(record["retained_network"]) | set(retained))
    _assert_no_host_path_survives(written, final, _folder_cleanup_spans(written, dest))
    _assert_distinct_destinations(record)
    record["binding"] = _binding_state(written)
    record["self_contained"] = not (record["omissions"] or record["neutralized"] or record["retained_network"])
    return record


def _binding_state(documents: list[Path]) -> dict[str, str] | None:
    """How the shipped model finds its rows, or None when it reads no packaged folder at all.

    Recorded in `package-manifest.json` so "this package has not been bound to where it now lives" is
    a machine-readable state travelling WITH the artifact, rather than something a recipient learns
    from a refresh error.
    """
    if not any(PACKAGE_ROOT_TOKEN in document.read_text(encoding="utf-8") for document in documents):
        return None
    return {
        "state": "unbound",
        "token": PACKAGE_ROOT_TOKEN,
        "command": BIND_COMMAND,
        "reason": (
            "Power Query rejects a relative File.Contents argument, so a folder parameter must name an "
            "absolute directory; this package names a placeholder instead of the machine that built it, "
            "and binding resolves it wherever the package now lives"
        ),
    }


def _neutralize_unshipped(
    documents: list[Path], final: Path, tails: dict[Path, list[tuple[int, int]]] | None = None
) -> tuple[list[str], list[str]]:
    """Rewrite every HOST-ROOTED literal still escaping the package to :data:`UNAVAILABLE_TOKEN`.

    `(neutralized leaves, retained network leaves)`.

    Blind-review round-2 finding 1, second half: a source that could not be copied used to keep its
    original literal, on the argument that it "still resolves wherever it did before". For a
    deliverable that is exactly wrong twice over - the path names the BUILDER's machine, so it
    resolves for nobody the package is handed to, and it carries a user-profile directory into a
    customer's artifact. The honest shipped state is a token that resolves nowhere and says why.

    A UNC literal is retained instead (:func:`_host_local`), and recorded, because it names a network
    share rather than this host - refusing to probe it is a hang-avoidance measure, not evidence that
    it is unreachable, so destroying it would break a configuration that may work at the customer.

    ⚠️ **A literal is contained when its SHAPE proves it is a path, or when its ROLE does.** Shape
    alone (:data:`PATH_LITERAL`) left a hole the size of the whole POSIX user-profile convention:
    `File.Contents("/Users/<person>/private-data")` has no suffix and no trailing separator, so
    :func:`_path_verdict` returns UNCLASSIFIED, nothing rewrote it, and the customer's - or the
    builder's - home directory shipped verbatim inside `Imported0.tmdl` at exit 4. The package was
    written anyway, because exit 4 means "incomplete", and a leaked host path is not merely
    incomplete.

    The role evidence is exactly the one :func:`_service_routes` already uses in the opposite
    direction, read from the same document: `File.Contents` takes a file path and takes nothing else,
    so a literal in that position is a path however it is spelled. A service route in an uncatalogued
    field is still left alone - it is never a `File.Contents` argument, which is what makes this
    additive rather than a reversal of the UNCLASSIFIED rule.
    """
    neutralized: list[str] = []
    retained: list[str] = []
    for document in documents:
        text, masked = _path_scan_text(document, tails)
        routes = _service_routes(masked)
        contained = _contained_literals(masked)
        rewritten = text
        for match in reversed(list(ABSOLUTE_LITERAL_RE.finditer(masked))):
            value = match[1]
            if value in routes or _inside(final, value) or value not in contained:
                continue
            if not _host_local(value):
                retained.append(_leaf(value))
                continue
            rewritten = rewritten[: match.start(1)] + _neutralized(value, final) + rewritten[match.end(1) :]
            neutralized.append(_leaf(value))
        if rewritten != text:
            document.write_bytes(rewritten.encode("utf-8"))
    return sorted(set(neutralized)), sorted(set(retained))


def _contained_literals(text: str) -> set[str]:
    """Every literal in ``text`` this packager must not let ship verbatim: path by SHAPE or by ROLE.

    One site, so the neutralizer and its tripwire (:func:`_assert_no_host_path_survives`) can never
    disagree about which literals are in scope - a tripwire narrower than the rule it guards is
    decorative, and one that is wider fires on literals nothing was ever going to rewrite.
    """
    by_shape = {
        match.group(1) for match in ABSOLUTE_LITERAL_RE.finditer(text) if _path_verdict(match.group(1)) == PATH_LITERAL
    }
    by_role = {value for value, _span in _literal_file_uses(text.encode("utf-8")) if value.strip()}
    return by_shape | by_role


def _assert_no_host_path_survives(
    documents: list[Path], final: Path, tails: dict[Path, list[tuple[int, int]]] | None = None
) -> None:
    """Tripwire: no shipped `.tmdl` may name a directory on the machine that built the package.

    :func:`_neutralize_unshipped` makes this unreachable, and it is asserted anyway for the same
    reason as :func:`_assert_distinct_destinations`: the consequence is invisible here and lands on
    someone else. A leaked absolute path is what `set_data_folder.py --check` fails the repo for, and
    a package is handed to a customer where no CI gate runs at all.

    ⚠️ **When it DOES fire, nothing is written.** It raises before the staging tree is renamed into
    place, so the unit is reported as failed (exit 5) with no package on disk - "a package that
    cannot be made safe must not be written". Previously it escaped as an uncaught traceback, whose
    interpreter exit 1 is indistinguishable from `EXIT_NO_WORKING_COPY`.
    """
    for document in documents:
        _raw, text = _path_scan_text(document, tails)
        routes = _service_routes(text)
        contained = _contained_literals(text)
        for match in ABSOLUTE_LITERAL_RE.finditer(text):
            value = match.group(1)
            if value in routes or _inside(final, value) or not _host_local(value):
                continue
            if value in contained:
                raise PackagingError(
                    f"the packaged model still names a path on this machine ({_leaf(value)}), which "
                    "resolves for nobody the package is handed to; nothing is shipped"
                )


def _localize_folder_parameters(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    documents: list[Path],
    dest: Path,
    final: Path,
    record: dict[str, Any],
    taken: dict[str, str],
    accounted: set[str],
) -> None:
    """Move a folder parameter's VALUE into the package, carrying the files a partition NAMES.

    Measured shape, 9 of the estate's 31 external literals and every datasource-only unit::

        expression SourceFolder = "<bundle>\\pbip\\<Unit>\\<Unit>.Data" meta [IsParameterQuery=...]
        ... File.Contents(#"SourceFolder" & "\\Sample - Superstore.xlsx")

    The parameter is reused rather than replaced, and the value keeps the original's separator shape,
    because the partitions' concatenation was written against it.

    ⚠️ **Only the members the model reads are copied.** Blind-review finding 2: this used to
    `copytree` the source folder, so an `unreferenced-secret.txt` sitting beside the extract was
    copied, listed in the manifest and shipped, exit 0. A package exists to be handed to someone
    else, so that is a data-leak shape rather than untidiness - and the folder is very often a
    customer's own working directory. The set of members is derived from the M that reads the
    parameter (:func:`interpret_folder_parameter`), so it is evidence, not a guess; a refused or
    unassessable interpretation stops before source enumeration, copying or localization writes.
    """
    held = _held_folder_documents(documents, dest)
    decision = interpret_folder_parameter([(key, raw) for key, (_path, raw) in held.items()])
    folder = _assembly_folder_root(decision)
    if folder is None or _inside(final, folder.value):
        return
    accounted.add(folder.value)
    moved = _relocate_folder(folder, dest, final, record, taken)
    if moved is None and _host_local(folder.value):
        # A proven folder can lack both a suffix and a trailing separator. The shape-only cleanup
        # cannot see that POSIX case, so contain this selected value using its exact held span.
        moved = _neutralized(folder.value, final)
        if folder.value.endswith(("\\", "/")):
            moved += _path_separator(str(final))
        record["neutralized"].append(_leaf(folder.value))
    if moved is not None:
        document, raw = held[folder.member]
        start, end = folder.value_span
        document.write_bytes(raw[:start] + moved.replace('"', '""').encode("utf-8") + raw[end:])


def _relocate_folder(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    folder: FolderRoot,
    dest: Path,
    final: Path,
    record: dict[str, Any],
    taken: dict[str, str],
) -> str | None:
    """`the parameter's new value`, or None when nothing could be shipped for it (reason recorded)."""
    value = folder.value
    readable, refusal = _classify_source(value, expect_dir=True)
    if readable is None:
        record["omissions"].append({"file": _leaf(value), "reason": refusal})
        return None
    members = _shippable_members(readable, folder.mode, set(folder.tails), value, record)
    if members is None:
        return None
    relative = _packaged_data_target(value, taken, keep_leaf_only=True)
    _ship_folder(readable, dest / DATA_DIR / relative, relative, record, members)
    return _moved_folder_value(final, relative, value)


def _shippable_members(
    readable: Path, mode: str, tails: set[str], value: str, record: dict[str, Any]
) -> list[Path] | None:
    """The files to ship out of a referenced folder, or None when none may be (reason recorded).

    Both refusals live here rather than at the call site so that the ceiling is measured over the
    SAME list that is copied - a folder whose members are selected in one place and weighed in
    another is how a size gate stops covering what it was written for.
    """
    if mode == WHOLE_FOLDER:
        members, problems = sorted(path for path in readable.rglob("*") if path.is_file()), []
    else:
        members, problems = _folder_members(readable, tails)
    record["omissions"].extend(problems)
    if not members:
        record["omissions"].append(
            {"file": _leaf(value), "reason": "no file this parameter names could be shipped from it"}
        )
        return None
    ceiling = _ceiling_refusal(sum(member.stat().st_size for member in members))
    if ceiling is not None:
        record["omissions"].append({"file": _leaf(value), "reason": ceiling})
        return None
    return members


def _folder_members(readable: Path, tails: set[str]) -> tuple[list[Path], list[dict[str, str]]]:
    """`(files a partition names, omissions)` for the literal tails read through a folder parameter."""
    members: list[Path] = []
    problems: list[dict[str, str]] = []
    for tail in sorted(tails):
        parts = [part for part in re.split(r"[\\/]+", tail) if part not in ("", ".")]
        if not parts or ".." in parts:
            problems.append(
                {"file": _leaf(tail) or tail, "reason": "the name a partition builds escapes the folder it reads from"}
            )
            continue
        candidate = readable.joinpath(*parts)
        if candidate.is_file():
            members.append(candidate)
        else:
            problems.append({"file": parts[-1], "reason": "named by a partition but absent from the folder it reads"})
    return members, problems


def _moved_folder_value(final: Path, relative: str, original: str) -> str:
    """The parameter's new value, keeping the ORIGINAL's trailing-separator convention.

    Partitions concatenate onto this value - `File.Contents(#"SourceFolder" & "\\Sample -
    Superstore.xlsx")` - so adding or dropping a separator here silently breaks every path built
    from it, in a way no structural check can see.

    The separator itself comes from the destination (:func:`_path_separator`), not from a literal
    backslash: only whether a trailing one is present is copied from the original.
    """
    separator = _path_separator(str(final))
    trailing = separator if original.endswith(("\\", "/")) else ""
    return f"{_package_data_folder(final)}{relative.replace('/', separator)}{trailing}"


def _ship_folder(readable: Path, target: Path, relative: str, record: dict[str, Any], members: list[Path]) -> None:
    """Copy the NAMED members of a referenced folder into the package and record each one."""
    for member in members:
        sub = member.relative_to(readable)
        landing = target / sub
        landing.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(member, landing)
        record["shipped"].append({"path": f"{DATA_DIR}/{relative}/{sub.as_posix()}", "bytes": landing.stat().st_size})
        record["bytes"] += landing.stat().st_size


def _localize_file_literals(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    documents: list[Path],
    dest: Path,
    final: Path,
    record: dict[str, Any],
    taken: dict[str, str],
    model_name: str | None,
    accounted: set[str],
) -> None:
    """Ship each bare `File.Contents("<absolute file>")` source and repoint it at a new parameter."""
    parameter = _data_folder_param(documents)
    shipped: dict[str, str] = {}
    unavailable: dict[str, str] = {}
    for document in documents:
        for source in sorted({value for value, _span in _literal_file_uses(document.read_bytes())}):
            if not _is_path_literal(source) or _inside(final, source) or source in shipped:
                continue
            readable, refusal = _classify_source(source)
            accounted.add(source)
            if readable is None:
                record["omissions"].append({"file": _leaf(source), "reason": refusal})
                if _host_local(source):
                    unavailable[source] = _neutralized(source, final)
                continue
            relative = _packaged_data_target(source, taken)
            _ship_file(readable, dest / DATA_DIR / relative, relative, record)
            shipped[source] = relative

    # Literal-only models may mix available and unavailable reads. Contain the failed held values
    # before interpreting the newly generated root; an unavailable file cannot create a second root.
    _replace_file_arguments(
        documents, {source: '"' + value.replace('"', '""') + '"' for source, value in unavailable.items()}
    )
    record["neutralized"].extend(_leaf(source) for source in unavailable)
    if not shipped:
        return
    _rewrite_partitions(documents, shipped, parameter, _path_separator(str(final)))
    _write_data_folder_expression(dest, final, str(model_name), parameter)
    _assert_declared_once(_model_tmdl(dest, model_name), parameter)
    record["parameter"] = parameter


def _assert_declared_once(documents: list[Path], parameter: str) -> None:
    """Tripwire: the parameter this packager introduced must be declared exactly once.

    :func:`_data_folder_param` makes a duplicate unreachable. It is asserted anyway because the
    consequence is invisible here and fatal later: a model with two `expression <name> =` blocks is
    written happily, packaging exits 0, and AMO refuses to load it (`check_datamodel.py` exit 1) on
    someone else's machine.
    """
    declared = sum(
        1
        for document in documents
        for match in EXPRESSION_NAME_RE.finditer(document.read_text(encoding="utf-8"))
        if _bare_name(match.group(1)).casefold() == parameter.casefold()
    )
    if declared != 1:
        raise PackagingError(
            f"the packaged model declares `expression {parameter}` {declared} times; a duplicate makes "
            "the model unloadable, so nothing is shipped"
        )


def _ship_file(readable: Path, target: Path, relative: str, record: dict[str, Any]) -> None:
    """Copy one referenced file into the package and record it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(readable, target)
    record["shipped"].append({"path": f"{DATA_DIR}/{relative}", "bytes": target.stat().st_size})
    record["bytes"] += target.stat().st_size


def _leaf(value: str) -> str:
    """The last segment of a path literal - all a finding may carry.

    An absolute path embeds a real username and this repo is public, so artifacts get the leaf and
    nothing else. Split lexically, with BOTH separators, for the same reason :func:`_inside` is
    lexical: no probing, and no host semantics (:func:`path_flavour.leaf`).
    """
    return leaf(value)


def _rewrite_partitions(documents: list[Path], shipped: dict[str, str], parameter: str, separator: str) -> None:
    """Point each shipped reference at the package's own copy, through the folder parameter.

    ``separator`` is the parameter value's own, not a literal backslash: the tail written here is
    concatenated straight onto that value, so the two halves of one path must agree.
    """
    replacements = {}
    for source, relative in shipped.items():
        tail = relative.replace("/", separator).replace('"', '""')
        replacements[source] = f'{parameter} & "{tail}"'
    _replace_file_arguments(documents, replacements)


def _replace_file_arguments(documents: list[Path], replacements: dict[str, str]) -> None:
    """Replace only executable literal first arguments using spans in each held document."""
    for document in documents:
        raw = document.read_bytes()
        rewritten = raw
        for source, (start, end) in reversed(_literal_file_uses(raw)):
            replacement = replacements.get(source)
            if replacement is None:
                continue
            rewritten = rewritten[: start - 1] + replacement.encode("utf-8") + rewritten[end + 1 :]
        if rewritten != raw:
            document.write_bytes(rewritten)


def _external_after_rewrite(
    documents: list[Path], final: Path, accounted: set[str], tails: dict[Path, list[tuple[int, int]]] | None = None
) -> list[dict[str, str]]:
    """Read the WRITTEN files back and report every literal still pointing outside the package.

    This is the verification step, and it is deliberately the general question - "is any absolute
    path escaping the package?" - rather than "did my rewrite fire?". Scoping it to the constructs
    the rewriter understands is exactly how the first version of this fix closed less than half of
    #461: it could not see what it did not already look for. ``accounted`` holds the literals the
    repairs already reported with a SPECIFIC reason, so a known-unshippable source is named once
    rather than twice.

    ⚠️ An absolute path UNDER the package is legitimate and must not be reported. That is
    `set_data_folder.py`'s existing convention and it is what both repairs above produce; the rule is
    "absolute AND not under the destination", never "absolute" (finding from PR #462).

    ⚠️ **A literal this cannot classify is reported too, in its own words.** Silence was reserved
    for "definitely not a path", and an unclassifiable literal fell into it - so the escaping
    `"/Users/<person>/Data/"` of blind-review finding 5 left no trace anywhere. Each distinct
    literal is reported once however many documents carry it.

    ⚠️ **A literal whose ROLE proves it is not a path is silent, and only that.** A Databricks
    `HttpPath` endpoint is definitively a non-path (:func:`_service_routes`), so reporting it would
    put three of estate run 408's units into "check it by hand" for something no hand-check can
    change. That is the narrow carve-out: role-proven non-paths leave, shape-unassessable literals
    stay reported.
    """
    findings: list[dict[str, str]] = []
    seen: set[str] = set()
    for document in documents:
        _raw, text = _path_scan_text(document, tails)
        routes = _service_routes(text)
        for match in ABSOLUTE_LITERAL_RE.finditer(text):
            value = match.group(1)
            if value in accounted or value in seen or value in routes or _inside(final, value):
                continue
            verdict = _path_verdict(value)
            if verdict == PATH_LITERAL:
                seen.add(value)
                findings.append({"file": _leaf(value), "reason": "still points outside the package after packaging"})
            elif verdict == UNCLASSIFIED:
                seen.add(value)
                findings.append({"file": _leaf(value), "reason": UNCLASSIFIED_REASON})
    return findings


def _write_spec(asset: Path | None, dest: Path) -> tuple[str | None, str | None]:
    """`(relative spec path, failure note)` - `check_unit.py` cannot grade a unit without one (#443)."""
    if asset is None:
        return None, "no migration-spec.json: the source asset could not be resolved"
    # Packaging needs only the pure parser/schema validator, not the CLI's source-classification
    # output. Keep that parsing in the existing bounded subprocess; source access is assessed
    # separately from the packaged facts and brief.
    parse_only = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from parse_tableau import parse_workbook, validate_spec\n"
        "spec = parse_workbook(Path(sys.argv[2]))\n"
        "validate_spec(spec, Path(sys.argv[3]))\n"
        "Path(sys.argv[4]).write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding='utf-8')\n"
    )
    proc = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-c",
            parse_only,
            str(SCRIPT_DIR),
            str(asset),
            str(SPEC_SCHEMA),
            str(dest / "migration-spec.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if proc.returncode != 0 or not (dest / "migration-spec.json").is_file():
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, f"parse_tableau.py failed (exit {proc.returncode}): {detail[-1] if detail else 'no output'}"
    return "migration-spec.json", None


def _write_spec_schema(dest: Path) -> tuple[str | None, str | None]:
    """`(relative schema path, failure note)` - the spec CONTRACT, shipped rather than described.

    Copied verbatim from `docs/migration-spec.schema.json` so it can never drift from the schema
    `validate_spec.py` actually enforces; see :data:`SPEC_SCHEMA` for what an extract cost.
    """
    if not SPEC_SCHEMA.is_file():
        return None, f"no {SPEC_SCHEMA.name}: the spec contract could not be shipped from {SPEC_SCHEMA.parent.name}/"
    shutil.copy2(SPEC_SCHEMA, dest / SPEC_SCHEMA.name)
    return SPEC_SCHEMA.name, None


def _brief_scope(bundle: Path, unit: str, assets_dir: Path | None) -> str:
    """Derive the brief's unit scope from engine kind and the existing source parser."""
    workbooks, datasources = engine_unit_names(read_json(bundle / "report.json"))
    kind = unit_kind(unit, workbooks, datasources)
    if kind == KIND_DATASOURCE:
        scope = "model_only"
    elif kind == KIND_WORKBOOK:
        from parse_tableau import parse_workbook  # pylint: disable=import-outside-toplevel

        resolved = resolve_asset(bundle, unit, read_json(bundle / "handover" / f"{unit}.json"), assets_dir)
        assert_declared_digest(unit, resolved)
        if resolved.path is None:
            raise PackagingError("brief_scope_unassessable")
        try:
            spec = parse_workbook(resolved.path)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise PackagingError("brief_scope_unassessable") from exc
        scope = pri.workbook_brief_scope(spec)
        if scope is None:
            raise PackagingError("brief_scope_unassessable")
    else:
        raise PackagingError("brief_scope_unassessable")
    return scope


def _prepare_brief(bundle: Path, unit: str, assets_dir: Path | None, brief: Path | None) -> bytes | None:
    """Read and validate the exact brief bytes before assembly; never return or echo its host path."""
    if brief is None:
        return None
    try:
        if not brief.is_file():
            raise OSError("the supplied brief is not a regular file")
        raw = brief.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, ValueError) as exc:
        raise PackagingError("brief_unreadable", inputs=[_InputDetail("brief", brief.name)]) from exc
    code, _policy = pri.parse_brief_policy(text, unit, _brief_scope(bundle, unit, assets_dir))
    if code is not None:
        raise PackagingError(code, inputs=[_InputDetail("brief", brief.name)])
    return raw


def _write_brief(brief: bytes | None, dest: Path) -> tuple[str | None, str | None]:
    """Copy only the immutable bytes validated before assembly, never reread the caller's file."""
    if brief is None:
        return None, (
            f"no {BRIEF_NAME}: none was supplied, so this package does not carry the brief an agent "
            "is expected to start from (pass --brief)"
        )
    (dest / BRIEF_NAME).write_bytes(brief)
    return BRIEF_NAME, None


def _attach_oracle(oracle_dir: Path | None, identity: dict[str, Any], dest: Path, unit: str = "") -> dict[str, Any]:
    """This unit's slice of the flat capture, or an empty slice carrying the refusal reason."""
    oracle: dict[str, Any] = {"objects": [], "omissions": [], "route": None, "reason": None}
    manifest = read_json(oracle_dir / "oracle-manifest.json") if oracle_dir else None
    if manifest is None:
        oracle["reason"] = "no oracle-manifest.json found" if oracle_dir else "no oracle capture supplied"
        return oracle
    views, route = select_views(manifest, identity)
    if not views:
        oracle["reason"] = route
        return oracle
    oracle.update(package_oracle(views, manifest, oracle_dir, dest / "oracle", unit))
    oracle["route"] = route
    return oracle


def _handover_workbook(handover: Any, unit: str, dest: Path) -> dict[str, Any] | None:
    """The workbook payload inside a handover slice, via read_handover's own resolver."""
    if not isinstance(handover, dict):
        return None
    found = read_handover._workbooks_from_payload(handover, dest)  # pylint: disable=protected-access
    return next((wb for name, wb, _ in found if name == unit), found[0][1] if found else None)


# --------------------------------------------------------------------------------------------
# the path budget - measured BEFORE anything is written (#476)
# --------------------------------------------------------------------------------------------

#: The package-relative paths this packager writes that are neither the copied `fabric/` tree nor
#: the handover slice. Enumerated rather than walked because they do not exist yet, and listed at
#: all because a unit with NO engine working copy ships only these - `fabric/` is then empty and
#: something still has to be the deepest thing measured. Every one is a single short segment, so
#: none of them is ever the binding constraint when a `fabric/` tree is present.
_SCAFFOLD_FILES = (
    "README.md",
    "handover.md",
    MANIFEST_NAME,
    "report.json",
    "source-provenance.json",
    "engine-output-receipt.json",
    "migration-spec.json",
    DATA_ACCESS_NAME,
    BRIEF_NAME,
    SPEC_SCHEMA.name,
)

#: Hex characters of the unit digest that name its staging directory. The staging segment sits at the
#: DEEPEST point of every path assembly touches, so its length is pure overhead paid by every file in
#: the tree; making it a constant 9 characters (`.` + 8 hex) instead of `.{unit}.staging` reclaims
#: `len(unit)` characters for a 37-character unit name and never costs more than 8. Long enough that
#: two units in one `--out` do not collide (2**32 pairs), short enough to stop mattering.
_STAGING_STEM_CHARS = 8

#: How many offending units a batch refusal names before summarising. Matching
#: `check_path_ceiling.WORST_N`'s reasoning: naming the unit is the whole point, but an `--out` that
#: is too deep is usually too deep for many units at once, and they all share one remedy.
WORST_UNITS = 5


class ProjectedPath(NamedTuple):
    """One path packaging WILL produce, measured before it exists.

    ``tail`` is package-relative and therefore survives relocation, which is the number that answers
    "will this fit somewhere else"; ``length`` is UTF-16 code units, the unit Power BI Desktop counts.
    """

    kind: str
    tail: str
    path: str
    length: int
    ceiling: int


class PathBudget(NamedTuple):
    """What one unit's paths measure against the ceilings, and how much `--out` may spend.

    ``out_root_budget`` is the longest `--out` this unit tolerates under the ceilings that judged
    ``overruns`` - the HOST's (:func:`platform_limits`). ``shipping`` is the separate, relocation-
    invariant question: entries whose package-relative cost alone exceeds what Power BI Desktop
    accepts, so no `--out` on any machine can rescue them.

    ⚠️ **The two are different questions and the split is blind-review finding B3.** The Windows
    ceilings were measured against Desktop; applying them to an absolute POSIX path refused a
    297-character `--out` whose package was valid at 332 characters. What travels with a package is
    its tails, so that is what Desktop's ceiling is asked about; the host's own limits decide only
    whether this machine may write the tree at all.
    """

    unit: str
    out_root: Path
    out_root_length: int
    out_root_budget: int
    overruns: list[ProjectedPath]
    shipping: list[ProjectedPath]
    shipping_budget: int

    @property
    def refused(self) -> bool:
        """Whether this unit may not be assembled here - on EITHER question."""
        return bool(self.overruns or self.shipping)

    @property
    def hard_budget(self) -> int:
        """The tightest of the two budgets: negative means no `--out` anywhere can fit this unit."""
        return min(self.out_root_budget, self.shipping_budget)

    @property
    def worst(self) -> ProjectedPath:
        """The deepest offender, whichever question found it. Only meaningful when :attr:`refused`."""
        return (self.overruns or self.shipping)[0]


def _short_stem(name: str) -> str:
    """A fixed-width, collision-resistant stem for `name` - see :data:`_STAGING_STEM_CHARS`.

    ⚠️ **Resistant, not collision-PROOF, and it does not need to be.** `Unit_17592` and `Unit_58987`
    both stem to `aff484f3` - found after 58,988 generated names, so the birthday bound behaves as
    an 8-hex digest should. Packaging is serialized and every staging directory is removed in
    :func:`package_unit`'s `finally` before the next unit starts, so a colliding pair would have to
    be assembled CONCURRENTLY into one `--out`, which this CLI never does. Widening the stem would
    cost every path in the tree the characters #476 exists to reclaim.
    """
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:_STAGING_STEM_CHARS]


#: The suffix that distinguishes a package being RETIRED mid-swap from a unit being STAGED.
_RETIRED_SUFFIX = "~"

#: Bounded budget for VERIFYING that a scratch directory is gone. Windows denies a delete while
#: anything still holds a handle inside the tree, and a scanner routinely does for a moment after a
#: large write - so a first failure is a race, not a verdict. It is bounded because "could not clear
#: it" is a verdict this packager acts on rather than something to wait on forever.
_SCRATCH_CLEAR_ATTEMPTS = 3
_SCRATCH_CLEAR_BACKOFF_SEC = 0.1

#: The one shape every scratch directory this packager creates inside `--out` has: a dot, the digest
#: of a name, and optionally the retired marker. Written as a pattern because BOTH directions are
#: enforced from it - see :func:`is_reserved_packaging_name`.
_RESERVED_NAME_RE = re.compile(rf"^\.[0-9a-f]{{{_STAGING_STEM_CHARS}}}{re.escape(_RETIRED_SUFFIX)}?$")


def is_reserved_packaging_name(name: str) -> bool:
    """Whether ``name`` is one this packager creates for its own SCRATCH, never for a package.

    ⚠️ **This is what stops `shutil.rmtree` deleting a finished package** (blind-review B2, silent
    data loss, reproduced end to end). A unit name comes from the customer's Tableau estate and a
    leading dot is legal there, so a unit could be named exactly `.d72cee2e` - which is the staging
    directory of a unit called `Victim`. Packaging both into one `--out` reported **both packaged at
    exit 0** and left only `Victim` on disk: `rmtree(staging)` had deleted a completed package that
    happened to occupy the path. Reporting success while destroying a finished package is the worst
    outcome this file can produce.

    Closed in BOTH directions from this one predicate, so the halves cannot drift:

    * :func:`unit_name_problem` refuses a unit name that matches, so nothing a customer can name
      ever occupies a scratch path; and
    * :func:`_discard_scratch` refuses to delete a directory whose name does NOT match, so a future
      change to the naming scheme fails loudly instead of deleting a package.
    """
    return bool(_RESERVED_NAME_RE.match(name))


def staging_dir(out_root: Path, unit: str) -> Path:
    """Where `unit` is assembled before `replace_dir` swaps it into `<out_root>/<unit>`.

    ⚠️ **A SIBLING of the final package, never a child, and never longer than it in any measured
    estate.** Assembly used to happen in `<out>/.{unit}.staging/`, so every one of the hundreds of
    files in a PBIR tree was written 9 characters deeper than its final home - and the crash in
    issue #476 (`[WinError 206]`, 29 units into 47) landed in exactly that margin. The name is
    hidden, and derived from the unit rather than fixed, so two units packaged into one `--out`
    cannot collide the way a shared `.staging` would.

    Kept INSIDE `out_root` deliberately, against the issue's own suggestion of `tempfile.mkdtemp()`:
    the swap is `Path.rename`, which is atomic only within one volume and fails outright across
    two.

    ⚠️ The name it returns is always :func:`is_reserved_packaging_name`, which is what makes the
    path un-nameable by a unit and therefore safe to `rmtree`.
    """
    return out_root / f".{_short_stem(unit)}"


def retired_dir(final: Path) -> Path:
    """Where the package at ``final`` is renamed to while its replacement lands.

    One site, so the name `replace_dir` creates and the name :func:`projected_paths` measures cannot
    disagree - the retired tree is walked by `shutil.rmtree`, so its paths have to be openable too.
    """
    return final.with_name(f".{_short_stem(final.name)}{_RETIRED_SUFFIX}")


def _discard_scratch(path: Path) -> str | None:
    """`rmtree` a directory this packager NAMED, and refuse to touch anything else.

    Returns the REASON the directory survived, or ``None`` once it is gone.

    The tripwire behind :func:`is_reserved_packaging_name`'s first half. Prevention is the fix - a
    unit may not be named like a scratch directory - and this is asserted anyway for the reason every
    tripwire in this file exists: the consequence is invisible here and lands on someone else, as a
    package that was reported shipped and is not on disk.

    ⚠️ **Removal is VERIFIED rather than assumed, and that is a consequence of #478.**
    `shutil.rmtree(..., ignore_errors=True)` turns *"I could not remove this"* into *"everything is
    fine"*. While the first raise killed the process, a surviving staging tree was academic; once the
    batch continues past a failure, the run goes on to assemble MORE units, and a build landing on a
    stale staging path assembles *into* it and swaps the combined contents into its own package -
    reported as a success while carrying files the current input never produced. So the removal is
    retried on a bounded budget (Windows denies a delete while anything still holds a handle inside
    the tree - the same race :data:`_SWAP_ATTEMPTS` exists for), judged by ``exists()``, and the
    `OSError` text is carried out as the reason instead of being discarded.
    """
    if not is_reserved_packaging_name(path.name):
        raise PackagingError(
            f"refusing to delete {path}: {path.name!r} is not a name this packager gives its own "
            "scratch directories, so removing it could destroy a finished package. Staging and "
            "retired trees are named `.<digest>` and `.<digest>~`; nothing else may be swept."
        )
    reason: str | None = None
    for attempt in range(_SCRATCH_CLEAR_ATTEMPTS):
        if not path.exists():
            return None
        try:
            shutil.rmtree(path)
        except OSError as error:
            reason = f"{_error_label(error)}: {error}"
        if not path.exists():
            return None
        time.sleep(_SCRATCH_CLEAR_BACKOFF_SEC * (attempt + 1))
    return reason or f"it still exists after {_SCRATCH_CLEAR_ATTEMPTS} removal attempts"


def _predicted_asset(bundle: Path, unit: str, assets_dir: Path | None) -> Path | None:
    """The asset :func:`_stage_asset` will copy in, resolved through the SAME two calls it makes.

    Both use the raw operational handover. Shipping redaction belongs only to :func:`_stage_handover`;
    feeding its lossy output back into resolution would turn an absolute source locator into a marker.
    """
    handover = read_json(bundle / "handover" / f"{unit}.json")
    return resolve_asset(bundle, unit, handover, assets_dir)[0]


def _generated_tails(bundle: Path, unit: str, assets_dir: Path | None) -> list[tuple[str, str]]:
    """The package-relative paths assembly creates that are NOT copies of the engine working copy.

    Three groups, and each is here because it was missing when blind review measured this (B1):

    * `assets/<name>` - the harvested `.twb`/`.twbx`/`.tds`, whose filename is the CUSTOMER's. A
      valid 204-character name projected a maximum of 102 and packaged a 279-character path at exit
      0. This is the one that is genuinely long, and it is resolved rather than bounded.
    * `expressions.tmdl` - written into the packaged model when the data-source localizer introduces
      a folder parameter and the engine copy has no such document yet.
    * the `data/` and `oracle/` CONTAINERS. Their leaf names are bounded (an oracle stem is capped at
      :data:`_MAX_OBJECT_NAME`) but their MEMBERS are not - a folder parameter ships nested member
      paths verbatim - so the containers are projected here and the members are measured for real by
      :func:`assert_assembled_fits` once they exist. Each container is a single short segment, so
      projecting one that a given unit never creates cannot bind before the `fabric/` tree does.
    """
    tails: list[tuple[str, str]] = [(KIND_DIR, DATA_DIR), (KIND_DIR, "assets"), (KIND_DIR, "oracle")]
    tails.append((KIND_FILE, "oracle/oracle-manifest.json"))
    for kind in KIND_DIRS:
        tails.append((KIND_DIR, f"oracle/{kind}"))
        tails.extend((KIND_DIR, f"oracle/{kind}/{leg}") for leg in ("images", "data"))
    asset = _predicted_asset(bundle, unit, assets_dir)
    if asset is not None:
        tails.append((KIND_FILE, f"assets/{asset.name}"))
    model = next(
        (path.name for path in sorted((bundle / "pbip" / unit).glob("*.SemanticModel")) if path.is_dir()), None
    )
    if model:
        tails.append((KIND_DIR, f"fabric/{model}/definition"))
        tails.append((KIND_FILE, f"fabric/{model}/definition/{EXPRESSIONS_TMDL}"))
    return tails


def _package_tails(bundle: Path, unit: str, assets_dir: Path | None = None) -> list[tuple[str, str]]:
    """`(kind, package-relative path)` for every path packaging can predict before writing one.

    ⚠️ **This is the PRE-FLIGHT half of a two-part guarantee - it is no longer the guarantee.** It
    used to say it was "not exhaustive, and deliberately so in the safe direction", which was wrong
    in the only direction that matters: a budget that measures a SUBSET and then reports exit 0 is
    fail-open. Blind review measured it - `assets/`, `data/`, `oracle/` and a freshly generated
    `expressions.tmdl` were all unmeasured, and a valid 204-character workbook filename shipped a
    279-character path at exit 0.

    What holds now:

    * everything derivable from the bundle is projected here, BEFORE any work is done, so an
      unfittable estate costs one message instead of 29 written packages; and
    * everything else - oracle renders, shipped data members, and any output a future edit adds - is
      measured by :func:`assert_assembled_fits` against the tree assembly ACTUALLY produced, before
      it is swapped into place. That walk is derived from the writer's own output rather than from a
      model of it, which is what makes an incomplete projection impossible to ship rather than
      merely discouraged.
    """
    tails: list[tuple[str, str]] = [(KIND_DIR, "")]
    source = bundle / "pbip" / unit
    if source.is_dir():
        tails.append((KIND_DIR, "fabric"))
        tails.extend(
            (KIND_DIR if path.is_dir() else KIND_FILE, f"fabric/{path.relative_to(source).as_posix()}")
            for path in sorted(source.rglob("*"))
        )
    tails.append((KIND_DIR, "handover"))
    tails.append((KIND_FILE, f"handover/{unit}.json"))
    tails.extend((KIND_FILE, name) for name in _SCAFFOLD_FILES)
    tails.extend(_generated_tails(bundle, unit, assets_dir))
    return sorted(set(tails))


def _measure(roots: tuple[Path, ...], tails: list[tuple[str, str]], limits: Limits) -> list[ProjectedPath]:
    """Every `(root, tail)` pair as a measured :class:`ProjectedPath`."""
    projected: list[ProjectedPath] = []
    for kind, tail in tails:
        ceiling = limits.dir_ceiling if kind == KIND_DIR else limits.file_ceiling
        for root in roots:
            full = str(root / tail) if tail else str(root)
            projected.append(ProjectedPath(kind, tail, full, utf16_len(full), ceiling))
    return projected


def package_roots(out_root: Path, unit: str) -> tuple[Path, ...]:
    """Every root one unit's tree occupies while packaging, in the order it occupies them.

    THREE, not two. The staged tree is written, the final tree ships - and on a re-run the package
    is renamed to :func:`retired_dir` and `shutil.rmtree` WALKS it, so those paths have to be
    openable as well. Taking the longest of the three is what makes the answer independent of which
    happens to be deeper for a given unit name: staging costs a constant 9 characters and retirement
    10, so for a unit named `B` both scratch roots are deeper than the package itself.
    """
    final = out_root / unit
    return (final, staging_dir(out_root, unit), retired_dir(final))


def projected_paths(
    bundle: Path,
    unit: str,
    out_root: Path,
    *,
    limits: Limits = DEFAULT_LIMITS,
    assets_dir: Path | None = None,
) -> list[ProjectedPath]:
    """Measure every predictable path at every root the unit passes through."""
    return _measure(package_roots(out_root, unit), _package_tails(bundle, unit, assets_dir), limits)


def _budget(
    unit: str,
    out_root: Path,
    projected: list[ProjectedPath],
    limits: Limits,
    shipping_projected: list[ProjectedPath] | None = None,
) -> PathBudget:
    """Turn a measured set into the two verdicts and the two budgets - see :class:`PathBudget`.

    ``cost`` is what a path spends ABOVE `--out`, which is the relocation-invariant number: every
    root measured is a child of `--out`, so subtracting its length leaves the package-relative shape.
    """
    root_length = utf16_len(str(out_root))

    def cost(path: ProjectedPath) -> int:
        return path.length - root_length

    def windows_ceiling(path: ProjectedPath) -> int:
        return WINDOWS_LIMITS.dir_ceiling if path.kind == KIND_DIR else WINDOWS_LIMITS.file_ceiling

    shipping_projected = projected if shipping_projected is None else shipping_projected
    overruns = sorted(
        (path for path in projected if path.length > path.ceiling),
        key=lambda path: path.length - path.ceiling,
        reverse=True,
    )
    shipping = sorted(
        (path for path in shipping_projected if cost(path) > windows_ceiling(path)),
        key=lambda path: cost(path) - windows_ceiling(path),
        reverse=True,
    )
    return PathBudget(
        unit,
        out_root,
        root_length,
        min((path.ceiling - cost(path) for path in projected), default=limits.file_ceiling),
        overruns,
        shipping,
        min(
            (windows_ceiling(path) - cost(path) for path in shipping_projected),
            default=WINDOWS_LIMITS.file_ceiling,
        ),
    )


def path_budget(
    bundle: Path,
    unit: str,
    out_root: Path,
    *,
    limits: Limits | None = None,
    assets_dir: Path | None = None,
) -> PathBudget:
    """What `unit` would measure under `out_root`, and how long an `--out` it can tolerate.

    ``limits`` defaults to the HOST's (:func:`platform_limits`), not to Windows'. Desktop's ceiling
    is still applied - to the package-relative tails, through :attr:`PathBudget.shipping` - because
    that is the part of a path that travels with the package (blind-review B3).
    """
    limits = platform_limits() if limits is None else limits
    tails = _package_tails(bundle, unit, assets_dir)
    return _budget(
        unit,
        out_root,
        _measure(package_roots(out_root, unit), tails, limits),
        limits,
        _measure((out_root / unit,), tails, limits),
    )


def assembled_budget(unit: str, staging: Path, final: Path, out_root: Path, limits: Limits) -> PathBudget:
    """Measure what assembly ACTUALLY wrote, at all three roots the tree passes through.

    Walking the staged tree is what makes the measurement exhaustive: it is derived from the writer's
    own output, so an output a future edit adds appears here without anyone remembering to declare
    it. :func:`_package_tails` is the cheap pre-flight; this is the guarantee.
    """
    tails = [(KIND_DIR, "")]
    tails += [
        (KIND_DIR if path.is_dir() else KIND_FILE, path.relative_to(staging).as_posix())
        for path in sorted(staging.rglob("*"))
    ]
    return _budget(
        unit,
        out_root,
        _measure(package_roots(out_root, final.name), tails, limits),
        limits,
        _measure((out_root / final.name,), tails, limits),
    )


def assert_assembled_fits(unit: str, staging: Path, final: Path, out_root: Path, limits: Limits) -> None:
    """Refuse a tree that would not survive its own swap, BEFORE anything is published.

    Nothing has been shipped when this raises: the staged tree is removed by :func:`package_unit`'s
    `finally` and a previously-good package at ``final`` is untouched, because the swap has not
    happened yet.
    """
    budget = assembled_budget(unit, staging, final, out_root, limits)
    if budget.refused:
        raise PackagePathTooLong(budget)


#: The two ways a filesystem says "that name is too long". Checked rather than assumed because the
#: platforms disagree: Windows raises `[WinError 206]` (`ERROR_FILENAME_EXCED_RANGE`) with an errno
#: Python maps to `EINVAL`, POSIX raises `ENAMETOOLONG`.
_TOO_LONG_WINERROR = 206


def _assembly_refusal(unit: str, error: OSError) -> PackagingError | None:
    """A length failure the OS itself raised mid-assembly, restated so it names path and remedy.

    The backstop under :func:`assert_assembled_fits`, for the machine that cannot even WRITE the
    tree: on stock Windows the write throws before there is a tree to measure. `[WinError 206] The
    filename or extension is too long` named no path, no limit and no remedy, and escaped as an
    uncaught traceback whose exit 1 is indistinguishable from `EXIT_NO_WORKING_COPY`. Anything else
    is somebody else's error and is re-raised untouched.
    """
    if getattr(error, "winerror", None) != _TOO_LONG_WINERROR and error.errno != errno.ENAMETOOLONG:
        return None
    return PackagingError(
        f"refusing {unit}: the filesystem rejected a path as too long while assembling it "
        f"({error.filename or 'path not reported by the OS'}). Nothing was packaged for this unit. "
        "Shorten --out, or the name the engine repeats in <Unit>/<Unit>.Report/; ceilings are "
        "measured in scripts/check_path_ceiling.py, background in docs/windows-path-limits.md."
    )


def render_path_budget(budget: PathBudget) -> str:
    """The actionable refusal for ONE unit: which path, how long, against what, and what fixes it."""
    worst = budget.worst
    kind = "directory" if worst.kind == KIND_DIR else "file"
    remedy = (
        f"--out is {budget.out_root_length} character(s) long; it must be at most "
        f"{budget.hard_budget} ({budget.out_root_length - budget.hard_budget} shorter) for this unit to fit."
        if budget.hard_budget >= 0
        else (
            f"NO --out can fit this unit: its package-relative shape is already "
            f"{-budget.hard_budget} character(s) over on its own. The lever is the name the engine "
            f"repeats in <Unit>/<Unit>.Report/, not the output directory."
        )
    )
    return (
        f"{budget.unit}: packaging it under {budget.out_root} would produce {len(budget.overruns or budget.shipping)} "
        f"path(s) Power BI Desktop refuses to open, so it was not assembled at all.\n"
        f"  deepest: {worst.length} UTF-16 units, {worst.length - worst.ceiling} over the "
        f"{worst.ceiling}-character {kind} ceiling\n"
        f"    {worst.path}\n"
        f"{remedy}\n"
        f"Ceilings are measured in scripts/check_path_ceiling.py; background in docs/windows-path-limits.md."
    )


def render_out_too_deep(budgets: list[PathBudget], total: int) -> str:
    """The actionable refusal for a BATCH, raised before any unit is assembled.

    Every unit is named with its own overage rather than only the first, because they all share one
    remedy - a shorter `--out` - and the operator needs the single number that satisfies all of them.
    Packaging the units that DO fit was considered and rejected: the estate would have to be
    repackaged wholesale under the shorter `--out` anyway, and a half-packaged estate is exactly the
    state issue #476 was reported from.
    """
    lines = [
        f"--out {budgets[0].out_root} is too deep: {len(budgets)} of {total} unit(s) would be assembled at paths "
        "Power BI Desktop refuses to open, so NOTHING was packaged."
    ]
    for budget in budgets[:WORST_UNITS]:
        worst = budget.worst
        kind = "directory" if worst.kind == KIND_DIR else "file"
        lines.append(
            f"  {budget.unit}: {worst.length} UTF-16 units, {worst.length - worst.ceiling} over the "
            f"{worst.ceiling}-character {kind} ceiling"
        )
        lines.append(f"    {worst.path}")
    if len(budgets) > WORST_UNITS:
        lines.append(f"  ... and {len(budgets) - WORST_UNITS} more")
    fits = min(budget.hard_budget for budget in budgets)
    root_length = budgets[0].out_root_length
    lines.append(
        f"--out is {root_length} character(s) long; it must be at most {fits} ({root_length - fits} shorter) "
        "for every unit to fit."
        if fits >= 0
        else (
            f"No --out can fit every unit: the worst is {-fits} character(s) over on its "
            "package-relative shape alone, so shortening the output directory cannot rescue it - the "
            "lever is the name the engine repeats in <Unit>/<Unit>.Report/. Package the units that fit "
            "with --unit."
        )
    )
    lines.append("Ceilings are measured in scripts/check_path_ceiling.py; background in docs/windows-path-limits.md.")
    return "\n".join(lines)


def render_shipping_advisory(budgets: list[PathBudget]) -> str | None:
    """A WARNING, never a refusal: these packages fit HERE and barely fit a Windows machine.

    The other half of the B3 split. A package built under a long POSIX `--out` is not a defect - it
    relocates - but a package whose TAILS leave less than :data:`SHIPPING_ROOT_BUDGET_ADVISORY`
    characters for the root it lands under is a shipping hazard wherever it was built, and nothing
    downstream measures it again. Advisory because the evidence supports "tight", not "broken":
    `C:\\Users\\<name>\\Documents\\` is already ~28 characters before a customer makes one folder.
    """
    tight = sorted(
        (budget for budget in budgets if 0 <= budget.shipping_budget < SHIPPING_ROOT_BUDGET_ADVISORY),
        key=lambda budget: budget.shipping_budget,
    )
    if not tight:
        return None
    named = ", ".join(f"{budget.unit} ({budget.shipping_budget})" for budget in tight[:WORST_UNITS])
    more = f", and {len(tight) - WORST_UNITS} more" if len(tight) > WORST_UNITS else ""
    return (
        f"WARN: {len(tight)} package(s) tolerate a Windows root of fewer than "
        f"{SHIPPING_ROOT_BUDGET_ADVISORY} characters, so they may not open where a customer unpacks "
        f"them even though they are valid here: {named}{more}. The lever is the name the engine "
        "repeats in <Unit>/<Unit>.Report/, not this --out."
    )


def _gate_authority_root(path: Path) -> Path:
    """Select the coordination address without parsing unrelated per-unit input evidence."""
    resolved = path.resolve()
    return resolved.parent if resolved.is_file() else resolved


def package_unit(  # pylint: disable=too-many-arguments,too-many-locals,too-many-branches,too-many-statements
    bundle: Path,
    unit: str,
    out_root: Path,
    *,
    oracle_dir: Path | None,
    assets_dir: Path | None,
    brief: Path | None = None,
    gate_root: Path | None = None,
    provider_packages: Sequence[Path] = (),
    reference_dir: Path | None = None,
    discard_edits: bool = False,
    limits: Limits | None = None,
    completion: _ConstructionSlot | None = None,
    identities: dict[tuple[int, int], _ConstructionSlot] | None = None,
) -> dict[str, Any]:
    """Assemble one unit's package. Returns the record written to `package-manifest.json`.

    ⚠️ **Refuses rather than overwriting a package that has been edited.** This packager declares
    `<package>/fabric/` the canonical place to work, and `replace_dir` replaces the package whole -
    so re-running the same command silently deleted an agent's TMDL (blind-review finding 6). Silent
    loss is the one unacceptable outcome; refusing costs a flag and names the files. ``discard_edits``
    (`--discard-package-edits`) is the deliberate override.

    ⚠️ **The digest is checked TWICE, and the second time is the one that matters.** Checking only
    before assembly leaves the whole assembly window - copying a 51 MB render tree, running
    `parse_tableau.py` on the source - during which an edit to the canonical package is accepted by
    the filesystem and then destroyed by the swap: exactly the loss #460 exists to prevent, with the
    guard already "passed" (blind-review round-2 finding 3, reproduced: `edit_survived_repackage=False`).
    The re-check runs INSIDE `replace_dir`, after the existing package has been renamed out of the
    way, which is what makes it a check under the lock rather than one more racing read: once the
    directory is retired, nothing can reach it by the path a writer would use, and if it changed it
    is renamed straight back.
    ⚠️ **The unit name is checked BEFORE anything is created.** It comes from the engine's
    `report.json` or from a `pbip/` directory name, both of which originate in the customer's Tableau
    estate - so it is source-controlled input, and `..\\escaped-package` used to write a whole
    package outside `--out` (see :class:`UnsafeUnitName`).

    ⚠️ **Refuses BEFORE assembling anything that would not fit, and again once it HAS been
    assembled** (#476). The pre-flight budget is measured on the destination the name check just
    cleared, so an overlong `--out` costs one message instead of a `[WinError 206]` thrown 29 units
    into a 47-unit estate with a half-written staging tree behind it. Order is load-bearing: the name
    decides WHERE we write, so it is settled first, and only then is that destination measured.

    The second measurement is the one that closes the class. A projection is a MODEL of the output
    and blind review measured it missing four real ones (B1); :func:`assert_assembled_fits` walks the
    tree assembly actually produced, before the swap, so nothing can be added to this packager
    without appearing in the budget. Both refusals leave nothing behind: the staged tree is removed
    in `finally` and the package at ``final`` is never touched until the swap.

    ``limits`` defaults to the HOST's ceilings (:func:`platform_limits`); it is a parameter so that a
    caller - or a test on either CI runner - can state which platform's arithmetic it means rather
    than inheriting the one it happens to run on.

    ⚠️ **A staging directory that SURVIVED cleanup fails this unit rather than being assembled
    into** (#478). Per-unit continuation is what made that reachable: the batch now goes on to build
    more units after a failure, and a build landing on a stale staging path used to assemble into it
    and swap the combined contents into its own package - a success carrying another build's files.
    """
    transaction = ExitStack()
    attempt = _ConstructionAttempt(
        completion if completion is not None else _ConstructionSlot(unit),
        identities if identities is not None else {},
    )
    error: BaseException | None = None
    try:
        try:
            if reference_dir is not None:
                _require_reference_local(reference_dir)
            limits = platform_limits() if limits is None else limits
            reference = None
            if reference_dir is not None:
                if discard_edits:
                    raise PackagingError("reference_conflicts_with_discard_package_edits")
                reference_dir = _admit_reference_root(reference_dir, out_root, unit)
            final = assert_package_destination(out_root, unit)
            attempt.final = final
            if reference_dir is not None:
                attempt.fresh_target_only = True
                if os.path.lexists(final):
                    raise PackagingError("reference_requires_fresh_target")
                engine_report = read_json(bundle / "report.json")
                if not isinstance(engine_report, dict):
                    raise PackagingError("reference_report_unreadable")
                workbooks, datasources = engine_unit_names(engine_report)
                identity = _ConstructionSlot(unit)
                _identity_preflight((identity,), workbooks, datasources, out_root)
                if identity.outcome is not None and identity.outcome.failure is not None:
                    raise identity.outcome.failure
                if unit not in workbooks:
                    raise PackagingError("reference_requires_one_workbook_unit")
                reference = _read_reference(reference_dir)
            prepared_brief = _prepare_brief(bundle, unit, assets_dir, brief)
            budget = path_budget(bundle, unit, out_root, limits=limits, assets_dir=assets_dir)
            if budget.refused:
                raise PackagePathTooLong(budget)
            out_root.mkdir(parents=True, exist_ok=True)
            original_root = _gate_authority_root(bundle if gate_root is None else gate_root)
            try:
                transaction.enter_context(
                    data_access.gate_transactions(
                        [original_root, final, *provider_packages],
                        aliases={staging_dir(out_root, unit): final, retired_dir(final): final},
                    )
                )
            except data_access.GateTransactionError:
                # A proven native destination alias retains its existing policy diagnostic.
                _claim_construction_directory(attempt, final)
                raise
            attempt.prior = _claim_construction_directory(attempt, final)
            if attempt.prior is not None and not discard_edits:
                _refuse_if_edited(unit, final)
            staging = staging_dir(out_root, unit)
            _claim_construction_directory(attempt, staging)
            attempt.staging = staging
            residue = _discard_scratch(staging)
            if residue or _construction_directory(staging) is not None:
                raise PackagingError("construction_failed")
            staging.mkdir(parents=True, exist_ok=False)
            attempt.candidate = _claim_construction_directory(attempt, staging)
            if attempt.candidate is None:
                raise PackagingError("construction_identity_unavailable")
            attempt.result, verify_staged = _assemble_unit(
                bundle,
                unit,
                staging,
                final=final,
                oracle_dir=oracle_dir,
                assets_dir=assets_dir,
                reference=reference,
                brief=prepared_brief,
                gate_root=gate_root,
                provider_packages=_external_providers(provider_packages, out_root, [unit]),
            )
            assert_assembled_fits(unit, staging, final, out_root, limits)
            attempt.manifest_sha256 = sha256_of(staging / MANIFEST_NAME)
            if attempt.manifest_sha256 is None:
                raise PackagingError("candidate_manifest_unreadable")
            replace_dir(
                staging,
                final,
                verify=None if discard_edits else partial(_refuse_if_edited, unit),
                verify_staged=partial(_verify_construction_staged, attempt, verify_staged),
                verify_destination=partial(_verify_construction_destination, attempt),
                verify_published=partial(_verify_construction_published, attempt),
            )
        except (Exception, KeyboardInterrupt) as failure:  # pylint: disable=broad-exception-caught
            error = (_assembly_refusal(unit, failure) or failure) if isinstance(failure, OSError) else failure
        _complete_construction(attempt, error)
        outcome = attempt.slot.outcome
        if any("interrupted" in code for code in attempt.findings):
            raise KeyboardInterrupt
        if error is not None:
            raise error
        if outcome is None or outcome.result is None:
            raise (outcome.failure if outcome is not None else None) or PackagingError("assembly_result_missing")
        if outcome.findings:
            raise PackagingError("construction_cleanup_incomplete")
        return outcome.result
    except KeyboardInterrupt as interrupted:
        if attempt.slot.outcome is None:
            _complete_construction(attempt, interrupted)
        outcome = attempt.slot.outcome
        result = outcome.result if outcome is not None else None
        rollback_failed = isinstance(interrupted, AssemblyInterrupted) and interrupted.rollback_failed
        interruption = AssemblyInterrupted(
            published=result is not None,
            rollback_failed=rollback_failed,
            secondary_code=next(iter(attempt.findings), None),
        )
        interruption.unit = unit
        interruption.result = result
        cause = interrupted.__cause__ if isinstance(interrupted, AssemblyInterrupted) else interrupted
        raise interruption from cause
    finally:
        transaction.close()


def _verify_construction_destination(attempt: _ConstructionAttempt) -> None:
    if attempt.fresh_target_only and attempt.final is not None and os.path.lexists(attempt.final):
        raise PackagingError("reference_requires_fresh_target")
    current = _claim_construction_directory(attempt, attempt.final, attempt.prior)
    if attempt.prior is None and current is not None:
        raise PackagingError("construction_destination_changed")


def _verify_construction_staged(attempt: _ConstructionAttempt, verify: Callable[[], None]) -> None:
    _claim_construction_directory(attempt, attempt.staging, attempt.candidate)
    verify()


def _construction_published(attempt: _ConstructionAttempt) -> bool:
    if attempt.final is None or attempt.candidate is None or attempt.result is None:
        return False
    observed = _construction_directory(attempt.final)
    return (
        observed is not None
        and observed.identity == attempt.candidate.identity
        and observed.spelling == attempt.slot.unit
        and attempt.owners.get(observed.identity) is attempt.slot
        and _valid_published_package(attempt.final, attempt.manifest_sha256)
    )


def _verify_construction_published(attempt: _ConstructionAttempt) -> None:
    if not _construction_published(attempt):
        raise PackagingError("publication_state_unverified")


def _close_construction_scratch(attempt: _ConstructionAttempt, root: Path, role: str, *, preserve_tree: bool) -> bool:
    """Use the shared hiding primitive, then independently observe marker absence."""
    try:
        before = _construction_directory(root)
        if before is not None:
            owner = attempt.owners.get(before.identity)
            if (owner is not None and owner is not attempt.slot) or before.spelling != root.name:
                attempt.findings.append(f"{role}_identity_conflict")
                return False
        code = _make_scratch_nondiscoverable(root, role, preserve_tree=preserve_tree)
        if code:
            attempt.findings.append(code)
        entry, error = _discovery_entry(root / MANIFEST_NAME)
        if entry is not None or error is not None:
            attempt.findings.append(f"{role}_discovery_unverified")
            if isinstance(error, KeyboardInterrupt):
                attempt.findings.append("construction_interrupted")
            return False
        return True
    except (Exception, KeyboardInterrupt) as error:  # pylint: disable=broad-exception-caught
        attempt.findings.append(
            "construction_interrupted" if isinstance(error, KeyboardInterrupt) else f"{role}_identity_unavailable"
        )
        return False


def _release_construction_claims(attempt: _ConstructionAttempt) -> bool:
    """Keep claims across rename; release them only after all possible locations were observed."""
    if attempt.final is None or attempt.staging is None:
        return True
    try:
        present = {
            observed.identity
            for path in (attempt.final, attempt.staging, retired_dir(attempt.final))
            if (observed := _construction_directory(path)) is not None
        }
    except (PackagingError, KeyboardInterrupt) as error:
        attempt.findings.append(
            "construction_interrupted" if isinstance(error, KeyboardInterrupt) else "construction_identity_unavailable"
        )
        return False
    for identity, owner in tuple(attempt.owners.items()):
        if owner is attempt.slot and identity not in present:
            del attempt.owners[identity]
    return True


def _complete_construction(  # pylint: disable=too-many-branches
    attempt: _ConstructionAttempt, error: BaseException | None
) -> None:
    """Reconcile ordinary swap facts once, without promoting prior or retired-only output."""
    if attempt.slot.outcome is not None:
        return
    certain = True
    published = False
    try:
        published = _construction_published(attempt) and not isinstance(error, PackagingError)
    except (PackagingError, KeyboardInterrupt) as observation:
        certain = False
        attempt.findings.append(
            "construction_interrupted"
            if isinstance(observation, KeyboardInterrupt)
            else "construction_identity_unavailable"
        )
    if getattr(error, "rollback_failed", False):
        attempt.findings.append("rollback_failed")
    if attempt.staging is not None:
        certain &= _close_construction_scratch(attempt, attempt.staging, "staging", preserve_tree=False)
        if attempt.candidate is not None:
            certain &= _close_construction_scratch(
                attempt, retired_dir(attempt.final), "retired", preserve_tree=not published
            )
    certain &= _release_construction_claims(attempt)
    try:
        published = _construction_published(attempt) and certain and not isinstance(error, PackagingError)
    except (PackagingError, KeyboardInterrupt) as observation:
        published = False
        attempt.findings.append(
            "construction_interrupted"
            if isinstance(observation, KeyboardInterrupt)
            else "construction_identity_unavailable"
        )
    if not published and attempt.final is not None and attempt.candidate is not None:
        # Never touch the unchanged prior or an earlier sibling when the candidate cannot be credited.
        try:
            current = _construction_directory(attempt.final)
            if current is not None and current.identity == attempt.candidate.identity:
                _close_construction_scratch(attempt, attempt.final, "candidate", preserve_tree=True)
        except (PackagingError, KeyboardInterrupt) as observation:
            attempt.findings.append(
                "construction_interrupted"
                if isinstance(observation, KeyboardInterrupt)
                else "publication_state_unverified"
            )
    if error is not None and attempt.findings:
        error.add_note("construction cleanup or recovery could not complete")
    failure = None
    if not published:
        if isinstance(error, PackageEditsRefused) and getattr(error, "rollback_failed", False):
            failure = PackagingError("construction_rollback_failed")
        elif isinstance(error, PackagingError):
            failure = error
        elif isinstance(error, KeyboardInterrupt):
            failure = InterruptedUnit(
                attempt.slot.unit, rollback_failed=isinstance(error, AssemblyInterrupted) and error.rollback_failed
            )
        else:
            failure = (
                UnitCrashed(attempt.slot.unit, error)
                if error is not None
                else PackagingError("publication_state_unverified")
            )
        failure.unit = attempt.slot.unit
    elif error is not None and not isinstance(error, KeyboardInterrupt):
        attempt.findings.append("construction_exception_after_publish")
    outcome = _ConstructionOutcome(
        attempt.result if published else None, failure, tuple(dict.fromkeys(attempt.findings))
    )
    attempt.slot.complete(outcome)


def _refuse_if_edited(unit: str, package: Path) -> None:
    """Raise :class:`PackageEditsRefused` unless ``package`` still matches the digest it recorded.

    One site, called from both ends of the assembly window, so the two checks can never drift into
    asking different questions - which is how a "guard" ends up protecting only the cheap half of an
    operation.
    """
    changed, reason = package_edits(package)
    if reason is not None or changed:
        raise PackageEditsRefused(unit, package, changed, reason)


def package_contents(root: Path) -> dict[str, str]:
    """`{package-relative path: sha256}` for every file in a package except the manifest itself.

    The manifest is excluded because it is written last and CARRIES this map - including it would
    make every package differ from its own record.
    """
    return {
        path.relative_to(root).as_posix(): sha256_of(path) or ""
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.relative_to(root).as_posix() != MANIFEST_NAME
    }


def package_edits(root: Path) -> tuple[list[str], str | None]:
    """`(paths that differ from what packaging wrote, reason it could not be established)`.

    Whole-package, not just `fabric/`: the package README also tells an agent to append
    `limitations_encountered` entries to `migration-spec.json`, and losing those silently is the same
    defect wearing different clothes.

    A package with no recorded digest returns a REASON, never an empty change list. "I cannot tell
    whether this was edited" is not "it was not edited" - collapsing the two is how unassessable
    input ends up in the clean bucket, which is the defect class this whole review round is about.
    """
    manifest = read_json(root / MANIFEST_NAME)
    recorded = ((manifest or {}).get("contents") or {}).get("files") if isinstance(manifest, dict) else None
    if not isinstance(recorded, dict):
        return [], (
            f"it carries no {MANIFEST_NAME} content digest, so whether anything was edited in it cannot be established"
        )

    current = package_contents(root)
    changed = set(recorded) ^ set(current)
    changed |= {path for path in set(recorded) & set(current) if recorded[path] != current[path]}
    return sorted(changed), None


#: Every separator either flavour recognises, checked REGARDLESS of the host. A packaging host is not
#: necessarily the harvest host, and `..\\x` is a traversal on Windows while `PurePosixPath` reads it
#: as one innocent-looking filename - so asking `Path` (which is the host's) answers the wrong
#: question on exactly the platform pairing that matters.
_NAME_SEPARATORS = ("/", "\\")


def unit_name_problem(unit: str) -> str | None:
    """Why ``unit`` may not be used as a directory name under ``--out``, or None when it is safe.

    ⚠️ **Both separators, on both platforms.** `..\\escaped` reaching a POSIX packaging host is one
    filename to `pathlib` and a traversal to the Windows machine that will later read the estate, and
    `../escaped` is a traversal on both. Neither is a name any real Tableau workbook has, so refusing
    the whole class costs nothing and closes it for good.

    Rejects, in order: an empty or whitespace-only name; a name containing either separator; `.` and
    `..`; a name this packager reserves for its own scratch directories; a drive-qualified name
    (`C:` / `C:\\x`, which `os.path.join` on Windows resolves against the *current directory of that
    drive*); and a name that is otherwise not a single component.

    Written as an ordered table rather than a ladder of returns so a new rule is one row: the order
    is the message an operator sees, and every predicate is total on any string, so evaluating them
    all costs nothing and cannot raise on input an earlier rule would have caught.
    """
    refusals: tuple[tuple[bool, str], ...] = (
        (not unit or not unit.strip(), "it is empty"),
        (
            any(separator in unit for separator in _NAME_SEPARATORS),
            "it contains a path separator, so it names a location rather than a unit",
        ),
        (unit in {".", ".."}, "it is a relative directory reference, not a name"),
        (
            is_reserved_packaging_name(unit),
            "it is the shape this packager gives its own staging and retired directories "
            "(`.<digest>` / `.<digest>~`), so packaging another unit into the same --out would delete it",
        ),
        (
            bool(re.match(r"^[A-Za-z]:", unit)),
            "it is drive-qualified, which resolves against that drive rather than under --out",
        ),
        (PurePath(unit).name != unit or PureWindowsPath(unit).name != unit, "it is not a single path component"),
    )
    return next((reason for refused, reason in refusals if refused), None)


def assert_package_destination(out_root: Path, unit: str) -> Path:
    """`<out_root>/<unit>`, having proved BOTH that the name is safe and that the result is inside.

    Two checks rather than one, because they fail differently and only the pair is closed. The name
    check refuses the traversal that source-controlled input can express (:class:`UnsafeUnitName`);
    the containment check is the tripwire behind it, and it resolves both sides - a lexical
    comparison passes a directory junction pointing out of the tree, which is the same defect
    `promote_unit._refuse_aliased_root` exists for one hop later.

    Resolving is safe here in a way it is NOT for a data-source literal: both operands are local
    paths this process chose, never a UNC literal out of a customer's M query, so there is no SMB
    host to block on (compare :func:`_inside`).
    """
    problem = unit_name_problem(unit)
    if problem is not None:
        raise UnsafeUnitName(unit, problem)
    root = out_root.resolve()
    destination = (out_root / unit).resolve()
    if destination.parent != root:
        raise UnsafeUnitName(unit, f"it resolves to {destination.name} outside --out")
    return out_root / unit


def replace_dir(  # pylint: disable=too-many-arguments,too-many-branches
    staged: Path,
    final: Path,
    verify: Callable[[Path], None] | None = None,
    *,
    verify_staged: Callable[[], None],
    verify_final: Callable[[], None] | None = None,
    verify_destination: Callable[[], None] | None = None,
    verify_published: Callable[[], None] | None = None,
) -> tuple[str, int, str] | None:
    """Publish under the immutable final-root companion, including rollback and final checks."""
    final.parent.mkdir(parents=True, exist_ok=True)
    with data_access.gate_transactions([final], aliases={staged: final, retired_dir(final): final}):
        return _replace_dir_locked(
            staged,
            final,
            verify,
            verify_staged=verify_staged,
            verify_final=verify_final,
            verify_destination=verify_destination,
            verify_published=verify_published,
        )


def _replace_dir_locked(  # pylint: disable=too-many-arguments,too-many-branches
    staged: Path,
    final: Path,
    verify: Callable[[Path], None] | None = None,
    *,
    verify_staged: Callable[[], None],
    verify_final: Callable[[], None] | None = None,
    verify_destination: Callable[[], None] | None = None,
    verify_published: Callable[[], None] | None = None,
) -> tuple[str, int, str] | None:
    """Put ``staged`` at ``final``, REPLACING whatever was there - never merging into it.

    ⚠️ **Round-2 blocker: packaging used to merge into an existing `<out>/<unit>`**, because every
    write was `mkdir(exist_ok=True)` / `copytree(dirs_exist_ok=True)` and nothing ever removed a file
    the new input no longer produced. Reproduced end to end: package a unit with a 4-view oracle
    (entry gate READY, 4 ready / 0 blind), then re-run the documented CLI into the SAME `--out` with
    an EMPTY oracle directory. Both runs exit 0, the new `package-manifest.json` correctly reports
    zero oracle objects and `"no oracle-manifest.json found"` - and the PREVIOUS
    `oracle/oracle-manifest.json` survives, so the entry gate still returns **READY, 4 ready / 0
    blind**. An agent then builds against evidence that no longer exists, with a gate agreeing.
    Stale `assets/` and `fabric/` files persisted the same way.

    Replace-not-merge is the fix, staged so a crash mid-build cannot leave a half-package in place of
    a good one. The retired directory is moved aside before the swap and only deleted once the new
    one has landed, and it is restored if the rename fails - on Windows a directory rename onto an
    existing target fails outright, so the move-aside is required rather than defensive.

    ⚠️ The retired name is **shorter than the package it retires**, for the same reason
    :func:`staging_dir` is (#476): `.{name}.replaced` made every path in a package that is being
    REPLACED 10 characters longer than the one being measured, and `shutil.rmtree` then walks it -
    so a package that fits could still fail its second run, in a tree nothing had measured.

    ``verify`` is called with the RETIRED directory after it has been renamed aside and before the
    new one lands. Raising from it restores the retired directory and aborts the swap. That ordering
    is the whole point: the check happens when nothing can still be written to the package through
    its own path, so "unchanged since I looked" is established rather than assumed (round-2 finding
    3). It is also why the deletion of the retired tree is the LAST thing that happens.

    ``verify_staged`` is required and bound to the exact staged snapshot by assembly. After retiring
    and checking any prior package, it validates the candidate immediately before publication. All
    path-budget and other producer reads precede this callback; only the atomic rename and existing
    prior-package cleanup follow. A failed check restores the prior directory without ever exposing
    the candidate. The callback also runs for a new package and when prior edits are discarded.

    Binding supplies ``verify_final`` as well: its separate outcome-bearing extension checks the
    final address after rename and before cleanup, and can roll back that candidate on refusal.
    """
    if verify_final is not None:
        return _replace_binding_dir(staged, final, verify, verify_staged, verify_final)
    if not callable(verify_staged):
        raise TypeError("a staged candidate validator is required")
    final.parent.mkdir(parents=True, exist_ok=True)
    candidate = _construction_directory(staged)
    retired = retired_dir(final) if _construction_directory(final) is not None else None
    cleanup = None
    try:
        if retired is not None:
            cleanup = _discard_scratch(retired)
            if cleanup or _construction_directory(retired) is not None:
                raise PackagingError("retired_cleanup_incomplete")
        if verify_destination is not None:
            verify_destination()
        if retired is not None:
            _rename_retrying(final, retired)
        if retired is not None and verify is not None:
            verify(retired)
        verify_staged()
        _rename_retrying(staged, final)
        if verify_published is not None:
            verify_published()
        if retired is not None:
            cleanup = _discard_scratch(retired)
    except BaseException as error:  # pylint: disable=broad-exception-caught
        published = False
        rollback_failed = False
        try:
            current = _construction_directory(final)
            published = (
                candidate is not None
                and current is not None
                and candidate.identity == current.identity
                and current.spelling == final.name
            )
            if (
                not published
                and retired is not None
                and _construction_directory(retired) is not None
                and current is None
            ):
                _rename_retrying(retired, final)
        except BaseException as recovery:  # pylint: disable=broad-exception-caught
            rollback_failed = True
            error.add_note("package rollback failed during swap recovery")
            if isinstance(recovery, KeyboardInterrupt) and not isinstance(error, KeyboardInterrupt):
                error = AssemblyInterrupted(published=published, rollback_failed=True, secondary_code="rollback_failed")
        if rollback_failed:
            error.rollback_failed = True
        if isinstance(error, KeyboardInterrupt):
            raise AssemblyInterrupted(
                published=published,
                rollback_failed=rollback_failed,
                secondary_code="rollback_failed" if rollback_failed else None,
            ) from error
        raise
    return ("published-with-residue", EXIT_UNIT_FAILED, "retired_cleanup_incomplete") if cleanup else None


def _valid_published_package(final: Path, candidate_manifest_sha256: str | None) -> bool:
    """Whether ``final`` is the exact assembled candidate and its manifest still verifies."""
    if candidate_manifest_sha256 is None:
        return False
    if sha256_of(final / MANIFEST_NAME) != candidate_manifest_sha256:
        return False
    try:
        return final.is_dir() and pri.verify_s1(final).integrity.is_clean
    except Exception:  # pylint: disable=broad-exception-caught
        return False


def _discovery_entry(path: Path) -> tuple[os.stat_result | None, OSError | KeyboardInterrupt | None]:
    """Hold presence, known absence, or uncertainty; lexists silently treats I/O errors as absence."""
    try:
        return path.lstat(), None
    except FileNotFoundError:
        return None, None
    except (OSError, KeyboardInterrupt) as error:
        return None, error


def _binding_discovery_assessment(
    inputs: _BindingInputs, *, require_empty_scratch: bool = False
) -> _BindingRefusal | None:
    """Read-only common gate: exact held roots and no competing or unassessable discovery markers."""
    failed, interrupted = False, False
    for root, package in zip(inputs.roots, inputs.packages, strict=True):
        failed |= str(package.snapshot.verified.root) != str(root)
        entry, error = _discovery_entry(root / MANIFEST_NAME)
        failed |= entry is None or error is not None
        interrupted |= isinstance(error, KeyboardInterrupt)
        for scratch in (staging_dir(root.parent, root.name), retired_dir(root)):
            entry, error = _discovery_entry(scratch)
            unsafe = entry is not None and (is_reparse_entry(entry) or not stat.S_ISDIR(entry.st_mode))
            failed |= error is not None or unsafe
            interrupted |= isinstance(error, KeyboardInterrupt)
            failed |= require_empty_scratch and root == inputs.roots[-1] and entry is not None
            if error is not None or unsafe:
                continue
            marker, error = _discovery_entry(scratch / MANIFEST_NAME)
            failed |= marker is not None or error is not None
            interrupted |= isinstance(error, KeyboardInterrupt)
        try:
            failed |= not _binding_matches(
                root, package.members, package.directories, package.snapshot.directory_id, strict=True
            )
        except (OSError, ValueError, PackagingError, _BindingRefusal, KeyboardInterrupt) as error:
            failed = True
            interrupted |= isinstance(error, KeyboardInterrupt)
    return _BindingRefusal("binding_discovery_unassessable", 130 if interrupted else 3) if failed else None


def _make_scratch_nondiscoverable(root: Path, role: str, *, preserve_tree: bool = False) -> str | None:
    """Remove reserved scratch or its discovery marker; preserve uncertain recovery evidence on request."""
    interrupted = False
    if not preserve_tree:
        try:
            _discard_scratch(root)
        except BaseException as error:  # pylint: disable=broad-exception-caught
            interrupted = isinstance(error, KeyboardInterrupt)
    entry, error = _discovery_entry(root)
    interrupted |= isinstance(error, KeyboardInterrupt)
    if error is not None or (entry is not None and (is_reparse_entry(entry) or not stat.S_ISDIR(entry.st_mode))):
        return f"{role}_manifest_unassessable{'_interrupted' if interrupted else ''}"
    if entry is None:
        return f"{role}_cleanup_interrupted" if interrupted else None
    manifest = root / MANIFEST_NAME
    entry, error = _discovery_entry(manifest)
    interrupted |= isinstance(error, KeyboardInterrupt)
    if entry is None and error is None:
        return f"{role}_cleanup_{'interrupted' if interrupted else 'incomplete'}"
    action = "removed"
    try:
        manifest.unlink()
    except FileNotFoundError:
        action = "absent"
    except (OSError, KeyboardInterrupt) as removal:
        interrupted |= isinstance(removal, KeyboardInterrupt)
        hidden = manifest.with_name(f".{MANIFEST_NAME}.retired")
        try:
            _rename_retrying(manifest, hidden)
            action = "hidden"
        except FileNotFoundError:
            action = "absent"
        except (OSError, KeyboardInterrupt) as recovery:
            interrupted |= isinstance(recovery, KeyboardInterrupt)
            action = "still_discoverable"
    if error is not None:
        return f"{role}_manifest_unassessable{'_interrupted' if interrupted else ''}"
    return f"{role}_cleanup_{'interrupted' if interrupted else 'incomplete'}_manifest_{action}"


def _binding_revoke_discovery(locations: tuple[tuple[Path, str], ...], interrupted: bool) -> tuple[str, int, str]:
    """An uncertain selection/query revokes every transaction marker, not just the proposed authority."""
    for location, role in locations:
        code = _make_scratch_nondiscoverable(location, role, preserve_tree=True)
        interrupted |= code is not None and "interrupted" in code
    return "cannot-establish", 130 if interrupted else 3, "binding_discovery_unassessable"


def _binding_close_discovery(  # pylint: disable=too-many-locals
    inputs: _BindingInputs,
    expected: dict[str, bytes],
    inspection: PackageBindingInspection | None,
    outcome: tuple[str, int, str],
    *,
    discard_staged: bool = True,
) -> tuple[str, int, str]:
    """Leave one held authority discoverable, hiding all other transaction-owned markers."""
    root, package = inputs.roots[-1], inputs.packages[-1]
    staged, retired = staging_dir(root.parent, root.name), retired_dir(root)
    locations = ((root, "candidate"), (staged, "staging"), (retired, "retired"))
    markers = [_discovery_entry(location / MANIFEST_NAME) for location, _role in locations]
    uncertain = any(error is not None for _entry, error in markers)
    interrupted = outcome[1] == 130 or any(isinstance(error, KeyboardInterrupt) for _entry, error in markers)
    members = expected if inspection is not None else package.members
    identity = (
        inspection.authority.packages[-1].snapshot.directory_id
        if inspection is not None
        else package.snapshot.directory_id
    )
    authority = None
    try:
        if not uncertain:
            authority = next(
                (
                    location
                    for location in ((root,) if inspection is not None else (root, retired))
                    if _binding_matches(location, members, package.directories, identity, strict=True)
                ),
                None,
            )
            if (
                inspection is not None
                and authority == root
                and outcome[0] not in ("published", "published-with-residue")
            ):
                outcome = ("published", outcome[1], outcome[2])
    except (OSError, ValueError, PackagingError, _BindingRefusal, KeyboardInterrupt) as error:
        uncertain = True
        interrupted |= isinstance(error, KeyboardInterrupt)
    try:
        residue = discard_staged and _discard_scratch(staged) is not None
    except BaseException as error:  # pylint: disable=broad-exception-caught
        residue = True
        interrupted |= isinstance(error, KeyboardInterrupt)
    for location, role in locations:
        if location != authority:
            code = _make_scratch_nondiscoverable(location, role, preserve_tree=True)
            residue |= code is not None
            interrupted |= code is not None and "interrupted" in code
            uncertain |= code is not None and "unassessable" in code
        entry, error = _discovery_entry(location / MANIFEST_NAME)
        uncertain |= error is not None or ((entry is not None) != (location == authority))
        interrupted |= isinstance(error, KeyboardInterrupt)
    try:
        if authority is not None:
            uncertain |= not _binding_matches(authority, members, package.directories, identity, strict=True)
    except (OSError, ValueError, PackagingError, _BindingRefusal, KeyboardInterrupt) as error:
        uncertain = True
        interrupted |= isinstance(error, KeyboardInterrupt)
    if uncertain or authority is None:
        return _binding_revoke_discovery(locations, interrupted)
    if outcome[2] == "binding_discovery_unassessable" or authority == retired:
        return "cannot-establish", 130 if interrupted else 3, outcome[2]
    if residue:
        state = "published-with-residue" if inspection is not None else outcome[0]
        return (
            state,
            130 if interrupted else (1 if inspection is not None else 3),
            "binding_interrupted" if interrupted else "binding_cleanup_incomplete",
        )
    if interrupted:
        return outcome[0], 130, "binding_interrupted"
    return outcome


#: Windows denies a directory rename while anything still holds a handle inside it, and a scanner
#: routinely does for a moment after a large write. Measured: renaming a freshly-assembled
#: `HR_Dashboard` staging tree (337 entries, 51 MB of renders) failed `WinError 5` once and succeeded
#: on the first attempt when retried. So this is a race, not a defect - but it is one a user would
#: hit, so it is retried on a BOUNDED budget (2 s) rather than either ignored or waited on forever.
_SWAP_ATTEMPTS = 10
_SWAP_BACKOFF_SEC = 0.2


def _rename_retrying(src: Path, dst: Path) -> None:
    """Rename, retrying a transient Windows lock on a bounded budget before giving up."""
    for attempt in range(1, _SWAP_ATTEMPTS + 1):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if attempt == _SWAP_ATTEMPTS:
                raise
            time.sleep(_SWAP_BACKOFF_SEC)


#: The bundle inputs whose CORRUPTION makes a unit unassessable. Absence is legitimate for every one
#: of them (a datasource unit has no handover slice; four workbooks in the reference estate have no
#: engine output at all), so the entry is a path and the caller distinguishes the two states through
#: :func:`read_json_checked`.
#:
#: ⚠️ **`oracle-manifest.json` is deliberately NOT here, and the omission is load-bearing.** An
#: oracle that is missing, absent or truncated must still PACKAGE, so that the entry gate can report
#: the pages it covers as BLIND - that is the negative control the whole packaging contract is
#: written around ("an oracle omission INSIDE a package is not exit 1 or 4", module docstring), and
#: it is verified working. The oracle is evidence ABOUT the unit; these four files are what the unit
#: IS.
def _unassessable_inputs(bundle: Path, unit: str) -> list[_InputDetail]:
    """Keep the input identity at the read site; never recover it by parsing a diagnostic."""
    inputs = []
    for role, path in (
        ("report", bundle / "report.json"),
        ("handover", bundle / "handover" / f"{unit}.json"),
        ("provenance", bundle / "source-provenance.json"),
        ("receipt", bundle / "engine-output-receipt.json"),
        ("input_manifest", bundle / "input_manifest.json"),
    ):
        _payload, reason = read_json_checked(path)
        if reason is not None:
            inputs.append(_InputDetail(role, path.name))
    return inputs


def _report_pages(dest: Path, report_name: str | None) -> int:
    """How many pages the packaged report declares, or 0 when there is no report to declare any."""
    if not report_name:
        return 0
    pages = read_json(dest / "fabric" / report_name / "definition" / "pages" / "pages.json")
    order = pages.get("pageOrder") if isinstance(pages, dict) else None
    return len(order) if isinstance(order, list) else 0


def _model_binding(dest: Path, report_name: str | None) -> dict[str, Any]:
    """How the packaged report finds its semantic model, and whether that model is IN the package.

    ⚠️ **A `byPath` that does not resolve inside the package is not self-contained**, and nothing
    used to say so. Measured on this branch: a report whose `definition.pbir` reads
    `byPath: ../../Shared/Shared.SemanticModel` - the ordinary shared/published-datasource shape,
    which has fixtures in this repository - packaged at **exit 0** with `manifest_model: null` and
    `self_contained: true`, while the model it names existed nowhere in the folder. The consequence
    is silent by construction: `powerbi-report-author validate` returns `errorCount: 0` for a
    `byPath` naming a model that exists nowhere (it checks reference SHAPE, not target), and the
    report then opens in Desktop with no model at all.

    `byConnection` makes no containment claim - the report is bound to a published model and the
    package was never supposed to carry one - so it is recorded and passed. An absent
    `definition.pbir` is recorded as `absent` and also passed: the report declares no binding, which
    is a different (engine-side) problem from one that declares a binding it cannot honour.
    """
    if not report_name:
        return {"kind": "no_report", "path": None, "resolves_in_package": True}
    pbir_path = dest / "fabric" / report_name / "definition.pbir"
    payload, reason = read_json_checked(pbir_path)
    if reason is not None:
        return {"kind": "unreadable", "path": None, "resolves_in_package": False, "detail": reason}
    if not isinstance(payload, dict):
        return {"kind": "absent", "path": None, "resolves_in_package": True}
    reference = payload.get("datasetReference") if isinstance(payload.get("datasetReference"), dict) else {}
    by_path = reference.get("byPath") if isinstance(reference.get("byPath"), dict) else None
    if by_path is None:
        kind = "byConnection" if reference.get("byConnection") else "absent"
        return {"kind": kind, "path": None, "resolves_in_package": True}
    declared = str(by_path.get("path") or "")
    target = (pbir_path.parent / declared).resolve() if declared else None
    inside = target is not None and dest.resolve() in target.parents
    return {
        "kind": "byPath",
        "path": declared or None,
        "resolves_in_package": bool(target is not None and target.is_dir() and inside),
    }


def _data_source_notes(data_sources: dict[str, Any]) -> list[str]:
    """One `PACKAGE_NOTE` line per way a source did not end up in the package, plus the bind reminder.

    `handover.md` renders these, so every state `_localize_data_sources` records is readable by an
    agent that never opens `package-manifest.json` - which is the file it is told to start from.
    """
    notes = [f"data source {row['file']} not shipped: {row['reason']}" for row in data_sources["omissions"]]
    notes += [
        f"data source {name} could not be shipped, so the model no longer names it: its literal was "
        f"replaced with {UNAVAILABLE_TOKEN} because the original named the packaging machine only"
        for name in data_sources["neutralized"]
    ]
    notes += [
        f"data source {name} is a network share this packager does not probe, so it was left in the "
        "model verbatim and its bytes are NOT in this package"
        for name in data_sources["retained_network"]
    ]
    if data_sources["binding"]:
        notes.append(
            f"this package is UNBOUND: its folder parameter reads {PACKAGE_ROOT_TOKEN}, so run "
            f"`{BIND_COMMAND}` before opening the model"
        )
    return notes


def _stage_asset(
    bundle: Path, unit: str, dest: Path, assets_dir: Path | None, report_name: str | None
) -> tuple[Path | None, str, str | None]:
    """`(packaged asset, route, note)` - copy the source in, or refuse when its absence blinds a gate.

    ⚠️ **A report with pages and no source is UNASSESSABLE, not merely incomplete.** `check_unit`
    cannot derive an expected page set without it (#443) and the entry gate returns
    CANNOT_ESTABLISH, so every per-page verdict such a package would produce is "I do not know" -
    and this used to report `exit 0  OK Book`. A report-free unit with no declared source retains the
    legacy absence note; a declared source that cannot be resolved always refuses.
    """
    handover = read_json(bundle / "handover" / f"{unit}.json")
    resolved = resolve_asset(bundle, unit, handover, assets_dir)
    asset, route = resolved.path, resolved.route
    if asset is not None:
        assert_declared_digest(unit, resolved)
        (dest / "assets").mkdir(parents=True, exist_ok=True)
        shutil.copy2(asset, dest / "assets" / asset.name)
        return dest / "assets" / asset.name, route, None
    if resolved.row is not None:
        raise UnassessableInput(unit, ["source_asset_unresolved"])
    pages = _report_pages(dest, report_name)
    if pages:
        raise UnassessableInput(
            unit,
            [
                f"its source asset could not be resolved ({route}) while its report declares {pages} "
                "page(s), so neither gate can establish a page verdict"
            ],
        )
    return None, route, f"source asset unresolved ({route}); both gates will report CANNOT_ESTABLISH"


def _stage_handover(bundle: Path, unit: str, dest: Path) -> tuple[Any, list[str], str | None]:
    """`(scoped handover slice, redacted paths, note)` written into the package."""
    handover = read_json(bundle / "handover" / f"{unit}.json")
    (dest / "handover").mkdir(parents=True, exist_ok=True)
    if not isinstance(handover, dict):
        return handover, [], f"no handover slice at handover/{unit}.json"
    cleaned, redactions = scope_handover(handover, unit)
    write_json(dest / "handover" / f"{unit}.json", cleaned)
    return cleaned, redactions, None


def _cannot_data_access(code: str = "projection-invalid") -> data_access.DataAccessAssessment:
    """A closed, non-accepted placeholder when producer prerequisites cannot be established."""
    return data_access.DataAccessAssessment(
        "cannot_establish", (), None, None, "not_established", None, "none", (code,)
    )


def _snapshot_engine_files(bundle: Path, unit: str, asset_digest: str) -> dict[str, str]:
    """Intersect the original receipt and engine tree, never the scoped path-only package receipt."""
    manifest = (bundle / "input_manifest.json").read_bytes()
    report = (bundle / "report.json").read_bytes()
    inputs = pfs.parse_manifest_text(manifest.decode("utf-8"))
    receipt = pfs.parse_manifest_text((bundle / "engine-output-receipt.json").read_text(encoding="utf-8"))
    (asset,) = inputs["assets"]
    tree = inputs["engine_output_tree"]
    records = _receipt_artifacts(receipt["artifacts"])
    if (
        asset["sha256"] != asset_digest
        or not _names_unit(asset["name"], unit)
        or engine_unit_names(pfs.parse_manifest_text(report.decode("utf-8"))) != ([unit], [])
    ):
        return {}
    if (
        receipt["engine"]["canonical"] is not True
        or receipt["engine"]["source"] != "plugin"
        or receipt["version"] != 1
        or receipt["report_sha256"] != hashlib.sha256(report).hexdigest()
        or receipt["input_manifest_sha256"] != hashlib.sha256(manifest).hexdigest()
    ):
        return {}
    if tree["version"] != 1 or not records or len(records) != len(receipt["artifacts"]):
        return {}
    csvs = [key for key in records if key.lower().endswith(".csv")]
    if len(csvs) != 1 or csvs != [key for key in tree["files"] if key.lower().endswith(".csv")]:
        return {}
    return {key: row["sha256"] for key, row in records.items() if tree["files"].get(key) == row["sha256"]}


def _record_snapshot_csv(bundle: Path, dest: Path, result: dict, files: dict[str, str]) -> None:  # pylint: disable=too-many-locals
    """Only the engine's exact Import literal and its normal localization may carry the original CSV hash."""
    asset = result["artifacts"]["asset"]
    localized = result["data_sources"]
    if (
        result["kind"] != KIND_WORKBOOK
        or not asset
        or not asset.lower().endswith(".twbx")
        or len(localized["shipped"]) != 1
        or data_access.package_spec_facts(read_json(dest / pri.SPEC_NAME)).refusal_code != "source-key-invalid"
    ):
        return
    try:
        unit = result["unit"]
        originals = _snapshot_engine_files(bundle, unit, files[asset])
        if not originals:
            return
        prefix = f"{result['artifacts']['model']}/definition/tables/"
        uses = []
        for table in files:
            if table.startswith(prefix) and table.endswith(".tmdl"):
                key = f"pbip/{unit}/{table.removeprefix('fabric/')}"
                raw = (bundle / key).read_bytes()
                if originals.get(key) != hashlib.sha256(raw).hexdigest():
                    return
                uses.extend((table, raw, use) for use in _literal_file_uses(raw))
        if len(uses) != 1:
            return
        table, raw, (source, (start, end)) = uses[0]
        csv = Path(source).relative_to(bundle.absolute()).as_posix()
        # The engine names the data folder after the datasource, not necessarily the workbook.
        if not pfs.is_canonical_key(csv) or not csv.startswith("data/") or not csv.lower().endswith(".csv"):
            return
        shipped = localized["shipped"][0]
        relative = _packaged_data_target(source, {})
        tail = relative.replace("/", os.sep)
        rewritten = raw[: start - 1] + f'{localized["parameter"]} & "{tail}"'.encode() + raw[end + 1 :]
        if (
            originals[csv] == files[shipped["path"]]
            and shipped["path"] == f"data/{relative}"
            and files[table] == hashlib.sha256(rewritten).hexdigest()
        ):
            shipped["engine_sha256"] = originals[csv]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, pfs._ManifestError):  # pylint: disable=protected-access
        return


def _snapshot_shape(body: str) -> str:
    """Ignore trivia and text values, never identifiers or executable metadata."""
    tokens, _ = m_syntax._tokenize(body)  # pylint: disable=protected-access
    return " ".join('""' if token.text.startswith('"') else token.text for token in tokens)


def _snapshot_csv_query(body: str, folder: FolderRoot) -> bool:
    """Match the engine's complete result chain, not a File.Contents in an unused let binding."""
    query = _snapshot_shape(body)
    read = f'Csv.Document ( File.Contents ( {folder.name_token} & "" )'
    if query in (read + " )", f"let Source = {read} ) in Source"):
        return True
    promoted = (
        f'let Source = {read} , [ Delimiter = "" , Encoding = 1252 , QuoteStyle = QuoteStyle.Csv ] ) , '
        "Promoted = Table.PromoteHeaders ( Source , [ PromoteAllScalars = true ] )"
    )
    if query == promoted + " in Promoted":
        return True
    typed = promoted + " , Typed = Table.TransformColumnTypes ( Promoted , "
    pair = r'\{ "" , (?:Int64\.Type|type (?:number|text|datetime|logical)) \}'
    return query.startswith(typed) and bool(
        re.fullmatch(rf'\{{ {pair}(?: , {pair})* \}}(?: , "")? \) in Typed', query[len(typed) :])
    )


def _snapshot_import(documents: list[tuple[str, bytes]], folder: FolderRoot) -> bool:
    """The only M besides the Import must be inert generated text parameters."""
    member = folder.tail_spans[0][0]
    if not member.startswith("definition/tables/") or folder.member != "definition/expressions.tmdl":
        return False
    for key, raw in documents:
        text = raw.decode("utf-8-sig")
        blocks = m_syntax.iter_m_blocks_text(text)
        kinds = [match[1] for line in text.splitlines() if (match := _PARTITION_HEADER_RE.fullmatch(line))]
        if key == member:
            if kinds != ["m"] or len(blocks) != 1 or not _snapshot_csv_query(blocks[0][0], folder):
                return False
            if not re.search(r"(?m)^[ \t]*partition .+ = m\s+mode: import\s+source\s*=", text):
                return False
        elif any(kind != "calculated" for kind in kinds) or (blocks and key != folder.member):
            return False
        elif key == folder.member:
            parameter = '"" meta [ IsParameterQuery = true , Type = "" , IsParameterQueryRequired = true ]'
            if any(_snapshot_shape(body) != parameter for body, _, _ in blocks):
                return False
    return True


def verified_snapshot_digest(facts: pri._Facts) -> str | None:  # pylint: disable=protected-access,too-many-return-statements
    """Context for S2's owned workbook only. All inputs are held or read against this S1."""
    localized = facts.manifest.get("data_sources")
    sources = facts.spec_document["data_sources"]
    if (
        len(sources) != 1
        or not facts.source_key.lower().endswith(".twbx")
        or data_access._package_local_facts(localized) != (True, None)  # pylint: disable=protected-access
        or len(localized.get("shipped", [])) != 1
    ):
        return None
    row = localized["shipped"][0]
    digest = row.get("engine_sha256")
    if not digest or not isinstance(row.get("path"), str) or facts.digests.get(row["path"]) != digest:
        return None
    asset = facts.verified.read_verified_member(facts.root, facts.source_key)
    if not isinstance(asset, pfs.HeldVerifiedMember) or not data_access.matches_embedded_extract(
        asset.content, sources[0].get("connection", {})
    ):
        return None
    documents = []
    for key in facts.under(facts.model_role):
        if key.endswith(".tmdl"):
            held = facts.verified.read_verified_member(facts.root, key)
            if not isinstance(held, pfs.HeldVerifiedMember):
                return None
            documents.append((key.removeprefix(f"{facts.model_role}/"), held.content))
    folder = interpret_folder_parameter(documents).root
    if not folder or folder.mode != NAMED_FILES or len(folder.tail_spans) != 1:
        return None
    directory = folder.value.replace("\\", "/")
    if directory not in (f"{PACKAGE_ROOT_TOKEN}/data/", f"{facts.root.as_posix()}/data/"):
        return None
    tail = folder.tails[0].replace("\\", "/")
    if row["path"] != f"data/{tail}" or not tail.lower().endswith(".csv"):
        return None
    return digest if _snapshot_import(documents, folder) else None


def _checked_data_access(assessment: data_access.DataAccessAssessment) -> data_access.DataAccessAssessment:
    """Validate before shipment, refuse every dropped field, and strictly round-trip the wire bytes."""
    checked = data_access.parse_data_access(assessment.dumps())
    projected = project_data_access(checked.to_json())
    if projected != checked.to_json() or data_access.parse_data_access(checked.dumps()) != checked:
        raise data_access.DataAccessProjectionError("illegal-combination")
    return checked


class _PackageSnapshot(NamedTuple):
    """Producer-held S1 bytes, bound to the same physical and lexical package root."""

    verified: pri.VerifiedPackage
    directory_id: tuple[int, int]
    manifest: bytes
    digests: tuple[tuple[str, str], ...]
    spec: bytes | None
    projection: data_access.DataAccessAssessment | None
    projection_refusal: str | None


class _DataAccessInputs(NamedTuple):
    """One fixed provider cohort and the candidate facts used for its assessment."""

    roots: tuple[Path, ...]
    snapshots: tuple[_PackageSnapshot | None, ...]
    roles: tuple[pri.Phase1RoleIdentityResult, ...]
    localized: dict[str, Any]
    spec: dict[str, Any] | None


_DATA_ACCESS_FINAL_FILES = frozenset({DATA_ACCESS_NAME, "handover.md", "README.md", MANIFEST_NAME})


def _package_directory_id(root: Path) -> tuple[int, int]:
    info = root.lstat()
    if is_reparse_entry(info) or not stat.S_ISDIR(info.st_mode):
        raise PackagingError("data_access_package_root_changed")
    return info.st_dev, info.st_ino


def _snapshot_matches(snapshot: _PackageSnapshot, generated: dict[str, bytes] | None = None) -> bool:
    """Compare against HELD digests, never against a subsequently resealed manifest."""
    generated = {} if generated is None else generated
    root = snapshot.verified.root
    try:
        if (
            set(generated) - _DATA_ACCESS_FINAL_FILES
            or not snapshot.verified.is_bound_to(str(root))
            or _package_directory_id(root) != snapshot.directory_id
            or pfs._recheck_boundary(root)  # pylint: disable=protected-access
        ):
            return False
        walked, findings, _empty = pfs.walk_package(root)
        expected = dict(snapshot.digests)
        expected[MANIFEST_NAME] = hashlib.sha256(snapshot.manifest).hexdigest()
        expected.update({key: hashlib.sha256(raw).hexdigest() for key, raw in generated.items()})
        return (
            not findings
            and set(walked) == set(expected)
            and all(pfs._hash_file(walked[key]) == digest for key, digest in expected.items())  # pylint: disable=protected-access
            and _package_directory_id(root) == snapshot.directory_id
        )
    except (OSError, ValueError, PackagingError):
        return False


def _held_projection(
    manifest: dict[str, Any], held: dict[str, bytes]
) -> tuple[data_access.DataAccessAssessment | None, str | None]:
    artifacts = manifest.get("artifacts")
    if (
        not isinstance(artifacts, dict)
        or artifacts.get("data_access") != DATA_ACCESS_NAME
        or DATA_ACCESS_NAME not in held
    ):
        return None, "provider-missing"
    try:
        return data_access.parse_data_access(held[DATA_ACCESS_NAME].decode("utf-8")), None
    except (ValueError, TypeError):
        return None, "projection-invalid"


def _package_snapshot(root: Path) -> _PackageSnapshot | None:
    """Hold the manifest BEFORE S1; read selected walk-produced bytes against its declared hashes."""
    try:
        directory_id = _package_directory_id(root)
        if pfs._recheck_boundary(root):  # pylint: disable=protected-access
            return None
        walked, findings, _empty = pfs.walk_package(root)
        if findings or MANIFEST_NAME not in walked:
            return None
        raw_manifest = walked[MANIFEST_NAME].read_bytes()
        manifest = pfs.parse_manifest_text(raw_manifest.decode("utf-8"))
        digests = pfs.declared_files(manifest)
        verified = pri.verify_s1(root)
        if not verified.is_bound_to(str(root)) or not verified.integrity.is_clean:
            return None
        held = {}
        for key in ("migration-spec.json", pri.BRIEF_NAME, DATA_ACCESS_NAME):
            if key in digests and key in walked:
                raw = walked[key].read_bytes()
                if hashlib.sha256(raw).hexdigest() != digests[key]:
                    return None
                held[key] = raw
        projection, refusal = _held_projection(manifest, held)
        snapshot = _PackageSnapshot(
            verified,
            directory_id,
            raw_manifest,
            tuple(digests.items()),
            held.get("migration-spec.json"),
            projection,
            refusal,
        )
        return snapshot if _snapshot_matches(snapshot) else None
    except (OSError, ValueError, TypeError, PackagingError, pfs._ManifestError):  # pylint: disable=protected-access
        return None


def _require_candidate_snapshot(
    inputs: _DataAccessInputs, *, generated: dict[str, bytes] | None = None
) -> _PackageSnapshot:
    snapshot = inputs.snapshots[-1]
    if snapshot is None or not _snapshot_matches(snapshot, generated):
        raise PackagingError("data_access_candidate_changed")
    shipped = inputs.localized.get("shipped")
    declared = dict(snapshot.digests)
    if not isinstance(shipped, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("path"), str) or row["path"] not in declared
        for row in shipped
    ):
        raise PackagingError("data_access_shipped_role_missing")
    return snapshot


def _data_access_inputs(dest: Path, localized: dict[str, Any], provider_packages: Sequence[Path]) -> _DataAccessInputs:
    roots = (*provider_packages, dest)
    snapshots = tuple(_package_snapshot(root) for root in roots)
    snapshot = snapshots[-1]
    spec = None
    if snapshot is not None and snapshot.spec is not None:
        try:
            spec = pfs.parse_manifest_text(snapshot.spec.decode("utf-8"))
        except (ValueError, pfs._ManifestError):  # pylint: disable=protected-access
            pass
    inputs = _DataAccessInputs(roots, snapshots, (), deepcopy(localized), spec)
    _require_candidate_snapshot(inputs)
    roles = pri.verify_phase1_role_identity(roots)
    inputs = inputs._replace(roles=roles)
    _require_candidate_snapshot(inputs)
    return inputs


def _provider_projection(
    snapshot: _PackageSnapshot | None, provider: pri.Phase1RoleIdentityResult
) -> tuple[data_access.DataAccessAssessment | None, str | None]:
    """Select the assessment held BEFORE S2, never reopen or parse a provider projection here."""
    verified = provider.verified
    bound = (
        snapshot is not None
        and verified is not None
        and verified.is_bound_to(snapshot.verified.root_identity)
        and verified.integrity.is_clean
    )
    if not provider.is_start_ready or provider.kind != pri.KIND_DATASOURCE or not bound:
        return None, "provider-missing"
    if not _snapshot_matches(snapshot):
        return None, "projection-invalid"
    assessment = snapshot.projection
    if assessment is None:
        return None, snapshot.projection_refusal or "projection-invalid"
    handoff = provider.data_access_handoff(snapshot.verified.root)
    if (
        not isinstance(handoff, pri.PackageDataAccessHandoff)
        or handoff.migration_spec.content != snapshot.spec
        or handoff.data_access.sha256 != dict(snapshot.digests).get(DATA_ACCESS_NAME)
    ):
        return None, "projection-invalid"
    policy = provider.brief_policy
    checked = data_access.reconcile_package_data_access(
        assessment,
        handoff.facts,
        requested_scope=policy.requested_scope if policy else None,
        fallback_authorization=policy.fallback_authorization if policy else None,
    )
    if checked is not assessment:
        return None, "provider-ambiguous" if checked.codes == ("provider-ambiguous",) else "provider-foreign"
    return checked, None


def _selected_data_provider(  # pylint: disable=too-many-return-statements
    inputs: _DataAccessInputs,
) -> tuple[tuple[str, data_access.DataAccessAssessment] | None, str | None]:
    """Use every S2 dependency row and its input ordinal, never the provider's display name."""
    consumer = inputs.roles[-1]
    dependencies = consumer.dependencies
    if not dependencies:
        return None, "provider-missing"
    if any(row.state == pri.STATE_AMBIGUOUS for row in dependencies):
        return None, "provider-ambiguous"
    unresolved = [row for row in dependencies if row.state != pri.STATE_RESOLVED]
    if unresolved:
        if any(row.code in (pri.CODE_DEPENDENCY_INVALID, pri.CODE_DEPENDENCY_IDENTITY) for row in unresolved):
            return None, "projection-invalid"
        missing = {pri.CODE_PROVIDER_MISSING, pri.CODE_PROVIDER_MODEL, pri.CODE_PROVIDER_BLOCKED}
        return None, "provider-missing" if all(row.code in missing for row in unresolved) else "provider-foreign"
    ordinals = [row.provider_ordinal for row in dependencies]
    if any(
        not isinstance(ordinal, int) or isinstance(ordinal, bool) or not 0 <= ordinal < len(inputs.roots) - 1
        for ordinal in ordinals
    ):
        return None, "provider-foreign"
    if len(set(ordinals)) != 1:
        return None, "provider-ambiguous"
    if not consumer.is_start_ready:
        return None, "projection-invalid"
    provider = inputs.roles[ordinals[0]]
    assessment, refusal = _provider_projection(inputs.snapshots[ordinals[0]], provider)
    if refusal:
        return None, refusal
    return (data_access.provider_reference(provider.unit), assessment), None


def _assess_package_data_access(  # pylint: disable=too-many-arguments,too-many-locals,too-many-return-statements,too-many-branches
    bundle: Path,
    dest: Path,
    localized: dict[str, Any],
    *,
    gate_root: Path | None,
    provider_packages: Sequence[Path],
    inputs: _DataAccessInputs | None = None,
) -> tuple[data_access.DataAccessAssessment, list[str]]:
    """Fresh S1/S2 over the sealed candidate, then the one read-only authority; paths stay in memory."""
    if inputs is None:
        try:
            inputs = _data_access_inputs(dest, localized, provider_packages)
        except PackagingError:
            return _cannot_data_access(), []
    current = inputs.roles[-1]
    notes = [f"DATA_ACCESS S2={','.join(current.codes())}"] if current.codes() else []
    policy = current.brief_policy
    if policy is None:
        notes.append(f"DATA_ACCESS limitation={pri.LIMITATION_BRIEF_POLICY_UNPARSED}")
        return _cannot_data_access(), notes
    if current.verified is None or not current.verified.integrity.is_clean:
        return _cannot_data_access(), notes
    spec = inputs.spec
    if spec is None:
        return _cannot_data_access("spec-unreadable"), notes
    provider = None
    try:
        if current.topology == pri.TOPOLOGY_PUBLISHED_CONSUMER:
            provider, refusal = _selected_data_provider(inputs)
            if refusal:
                return _cannot_data_access(refusal), notes
        elif not current.is_start_ready:
            return _cannot_data_access(), notes
        original_root = load_bundle(bundle if gate_root is None else gate_root).migration_dir
        assessment = data_access.assess_data_access(
            original_root,
            package_spec=deepcopy(spec),
            package_data_sources=deepcopy(inputs.localized),
            fallback_authorization=policy.fallback_authorization,
            requested_scope=policy.requested_scope,
            provider=provider,
        )
        if (
            assessment == _cannot_data_access("source-key-invalid")
            and current.topology == pri.TOPOLOGY_OWNED_MODEL
            and inputs.snapshots[-1].projection is not None
            and any(row.get("engine_sha256") for row in inputs.localized["shipped"])
        ):
            handoff = current.data_access_handoff(dest)
            if (
                not isinstance(handoff, pri.PackageDataAccessHandoff)
                or handoff.migration_spec.content != inputs.snapshots[-1].spec
            ):
                return _cannot_data_access(), notes
            facts = handoff.facts
            if isinstance(facts, data_access._SnapshotFacts):  # pylint: disable=protected-access
                assessment = data_access.EMBEDDED_SNAPSHOT
        else:
            facts = data_access.package_spec_facts(spec)
        return _checked_data_access(
            data_access.reconcile_package_data_access(
                assessment,
                facts,
                requested_scope=policy.requested_scope,
                fallback_authorization=policy.fallback_authorization,
                provider=provider,
            )
        ), notes
    except data_access.GateTransactionError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, pfs._ManifestError):  # pylint: disable=protected-access
        # Readers and authority inputs may contain private text. Only this closed code escapes.
        return _cannot_data_access(), notes


def _data_access_notice(assessment: data_access.DataAccessAssessment) -> str:
    """Only strictly checked, closed fields enter the visible handover/README/CLI summary."""
    notice = (
        f"DATA_ACCESS state={assessment.state} validation={assessment.validation} "
        f"scope={assessment.effective_scope or 'none'} ceiling={assessment.max_phase2_claim} "
        f"codes={','.join(assessment.codes)}"
    )
    if assessment.state == "snapshot_ready":
        notice += (
            " Frozen snapshot for local review only; no original source verification or production readiness."
            " Stop if a live source is required."
        )
    return notice


def _seal_package(
    dest: Path, result: dict[str, Any], *, files: dict[str, str] | None = None, verify: bool = False
) -> bytes:
    """Final seals extend the held map, never rebaseline whatever happens to remain on disk."""
    result["contents"] = {"files": package_contents(dest) if files is None else files}
    raw = (json.dumps(result, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
    write_json(dest / MANIFEST_NAME, result)
    if verify and not pri.verify_s1(dest).integrity.is_clean:
        raise PackagingError("data_access_final_integrity_failed")
    return raw


def _final_data_access_check(inputs: _DataAccessInputs, generated: dict[str, bytes]) -> None:
    """Verify the final candidate and the SAME cohort; a different provider selection is a refusal."""
    _require_candidate_snapshot(inputs, generated=generated)
    final_roles = pri.verify_phase1_role_identity(inputs.roots)
    for before, after in zip(inputs.roles, final_roles, strict=True):
        if (
            before != after
            or before.brief_policy != after.brief_policy
            or tuple(row.provider_ordinal for row in before.dependencies)
            != tuple(row.provider_ordinal for row in after.dependencies)
        ):
            raise PackagingError("data_access_final_roles_changed")
    _require_candidate_snapshot(inputs, generated=generated)
    if any(snapshot is not None and not _snapshot_matches(snapshot) for snapshot in inputs.snapshots[:-1]):
        raise PackagingError("data_access_provider_changed")


def _write_data_access_final(
    dest: Path, result: dict[str, Any], snapshot: _PackageSnapshot, generated: dict[str, bytes]
) -> None:
    """Write only producer-generated final roles and extend the provisional content map."""
    for key, raw in generated.items():
        (dest / key).write_bytes(raw)
    files = dict(snapshot.digests)
    files.update({key: hashlib.sha256(raw).hexdigest() for key, raw in generated.items()})
    generated[MANIFEST_NAME] = _seal_package(dest, result, files=files, verify=True)


def _assemble_unit(  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,too-many-statements
    bundle: Path,
    unit: str,
    dest: Path,
    *,
    final: Path,
    oracle_dir: Path | None,
    assets_dir: Path | None,
    reference: dict[str, bytes] | None = None,
    brief: bytes | None = None,
    gate_root: Path | None = None,
    provider_packages: Sequence[Path] = (),
) -> tuple[dict[str, Any], Callable[[], None]]:
    """Build one unit's package into ``dest``, which is always a fresh, empty directory.

    Return its manifest record and bound candidate validator for the guarded swap, after budgeting.

    ``final`` is where ``dest`` will be renamed to. Anything that must record its OWN separator
    flavour - only the data-folder parameter today - has to use it, because ``dest`` stops existing
    the moment packaging succeeds. Neither path is written INTO the package (round-2 finding 1).

    ⚠️ **The assessability check runs FIRST, before a single byte is copied.** An input that exists
    and cannot be read is refused here rather than absorbed into a note, so nothing is written and a
    previously-good package at ``final`` survives untouched.
    """
    unassessable = _unassessable_inputs(bundle, unit)
    if unassessable:
        raise UnassessableInput(unit, ["required input unreadable"], inputs=unassessable)
    engine_report = read_json(bundle / "report.json")
    workbooks, datasources = engine_unit_names(engine_report)
    dest.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []

    report_name, model_name = _copy_fabric(bundle, unit, dest)
    if report_name is None and model_name is None:
        notes.append(f"no engine working copy at pbip/{unit} - nothing to build on")
    data_sources = _localize_data_sources(dest, final, model_name)
    notes.extend(_data_source_notes(data_sources))

    asset, asset_route, asset_note = _stage_asset(bundle, unit, dest, assets_dir, report_name)
    if asset_note:
        notes.append(asset_note)
    handover, redactions, handover_note = _stage_handover(bundle, unit, dest)
    if handover_note:
        notes.append(handover_note)

    provenance_payload, entries = scope_provenance(read_json(bundle / "source-provenance.json"), sha256_of(asset))
    # #480 round 6, the SECOND untrusted document, contained at its own intake for the same reason as
    # the oracle capture. Its `origin.workbook_luid` is server-supplied, and three consumers read it
    # before anything sweeps it: `shippable_provenance` ships it, `render_handover` interpolates it
    # into `ORACLE_ATTRIBUTION luid=`, and `workbook_identity`'s conflict diagnosis quotes it INTO a
    # sentence - which `absolute_host_paths` cannot see, because the value is no longer a value.
    # Measured before this line existed: `scope.suppressed_reason` and `handover.md` both carried
    # `<drive>:\Users\<account>\private\leak.log`. Containing at intake means every one of them is
    # fed a contained value, exactly as `package_oracle` is.
    entries = _contain_unsafe_strings(entries)[0]
    kind = unit_kind(unit, workbooks, datasources)
    # ⚠️ **Two identity namespaces, chosen by the engine's own classification of this unit** (#562
    # S2). A workbook's server identity is its workbook LUID and a datasource's is its datasource
    # LUID; they are both canonical UUIDs and they mean different objects, so the branch is on kind
    # rather than on whichever field happens to be populated. `oracle_identity` stays the WORKBOOK
    # one - Tableau view renders are workbook evidence, and handing `select_views` a datasource LUID
    # would compare across namespaces.
    if kind == KIND_DATASOURCE:
        identity = datasource_identity(entries, asset)
        entries = datasource_provenance_rows(entries, asset, identity)
        provenance = shippable_provenance(entries, identity, unit, suppress=bool(identity.get("reason")))
        oracle_identity = _no_identity("a datasource unit has no Tableau views, so nothing is attributed to it")
    else:
        identity = workbook_identity(entries, asset, provenance_payload.get("phase"))
        # A LOCAL workbook ships its one sha-only row: suppressing it deletes the only record of which
        # bytes were packaged. Every other missing LUID keeps the default, which suppresses (#933).
        provenance = shippable_provenance(entries, identity, unit, suppress=False if identity["local"] else None)
        oracle_identity = identity
    write_json(dest / "source-provenance.json", provenance)
    write_json(dest / "report.json", scope_report(engine_report, unit))
    receipt = scope_receipt(read_json(bundle / "engine-output-receipt.json"), unit)
    if receipt is not None:
        write_json(dest / "engine-output-receipt.json", receipt)

    oracle = _attach_oracle(oracle_dir, oracle_identity, dest, unit)
    _stage_reference(reference, dest)
    spec, spec_note = _write_spec(asset, dest)
    if spec_note:
        notes.append(spec_note)
    schema, schema_note = _write_spec_schema(dest)
    if schema_note:
        notes.append(schema_note)
    packaged_brief, brief_note = _write_brief(brief, dest)
    if brief_note:
        notes.append(brief_note)
    if redactions:
        notes.append(
            f"redacted {len(redactions)} absolute host path(s) from the handover slice: {', '.join(redactions[:5])}"
        )

    binding = _model_binding(dest, report_name)
    if binding["kind"] == "byPath" and not binding["resolves_in_package"]:
        notes.append(
            f"the report's definition.pbir names a semantic model at {binding['path']} that is NOT in "
            "this package, so it opens with no model; promote the model this report shares and rewrite "
            "byPath, or repackage the unit that owns it"
        )
    has_engine_working_copy = report_name is not None or model_name is not None
    result = {
        "unit": unit,
        "kind": kind,
        "engine": ((receipt or {}).get("engine") or {}).get("version"),
        "mode": ASSEMBLY_MODE,
        "construction_status": STATUS_ASSEMBLED,
        "packaged": has_engine_working_copy,
        "packaged_semantics": "legacy engine-working-copy indicator; not construction or dispatch readiness",
        "has_engine_working_copy": has_engine_working_copy,
        "dispatch_readiness": _dispatch_readiness(),
        "self_contained": bool(data_sources["self_contained"] and binding["resolves_in_package"]),
        "artifacts": {
            "migration_spec": spec,
            "migration_spec_schema": schema,
            "migration_brief": packaged_brief,
            "data_access": DATA_ACCESS_NAME,
            "asset": f"assets/{asset.name}" if asset else None,
            "asset_route": asset_route,
            "report": f"fabric/{report_name}" if report_name else None,
            "model": f"fabric/{model_name}" if model_name else None,
            "handover": f"handover/{unit}.json" if isinstance(handover, dict) else None,
            "reference": "reference" if reference is not None else None,
        },
        "model_binding": binding,
        "workbook_identity": identity,
        "data_sources": data_sources,
        "oracle": oracle,
        "notes": notes,
    }
    provisional = _checked_data_access(_cannot_data_access())
    (dest / DATA_ACCESS_NAME).write_bytes(provisional.dumps().encode("utf-8"))
    files = package_contents(dest)
    _record_snapshot_csv(bundle, dest, result, files)
    _seal_package(dest, result, files=files)
    inputs = _data_access_inputs(dest, result["data_sources"], provider_packages)
    assessment, data_notes = _assess_package_data_access(
        bundle, dest, result["data_sources"], gate_root=gate_root, provider_packages=provider_packages, inputs=inputs
    )
    assessment = _checked_data_access(assessment)
    snapshot = _require_candidate_snapshot(inputs)
    result = pfs.parse_manifest_text(snapshot.manifest.decode("utf-8"))
    notice = _data_access_notice(assessment)
    result["notes"].extend([notice, *data_notes, DATA_ACCESS_PENDING])
    report_dir = dest / "fabric" / report_name if report_name else None
    workbook = _handover_workbook(handover, unit, dest)
    policy = inputs.roles[-1].brief_policy if inputs.roles else None
    obligation = policy.numeric_obligation if policy is not None else None
    numeric_guidance = {
        "none": (
            "Numeric obligation: **none** in the explicit commissioned brief. Numeric comparison is optional "
            "and does not block otherwise permitted layout/text work; this does not waive any other gate."
        ),
        "required": (
            "Numeric obligation: **required** in the explicit commissioned brief. Compare the applicable "
            "numeric oracle before claiming completion; missing CSV evidence does not waive this obligation."
        ),
    }.get(
        obligation,
        "Numeric obligation: **unknown**. Do not infer `none` from missing CSV or screenshots; "
        "the numeric gate remains unresolved.",
    )
    generated = {
        DATA_ACCESS_NAME: assessment.dumps().encode("utf-8"),
        "handover.md": render_handover(result, workbook, visual_pages(report_dir)).encode("utf-8"),
        "README.md": README.format(
            unit=unit,
            kind=result["kind"],
            package_root=PACKAGE_ROOT_TOKEN,
            unavailable=UNAVAILABLE_TOKEN,
            data_access=notice,
            data_access_pending=DATA_ACCESS_PENDING,
            numeric_guidance=numeric_guidance,
        ).encode("utf-8"),
    }
    _write_data_access_final(dest, result, snapshot, generated)
    return result, partial(_final_data_access_check, inputs, generated)


# Location binding is a narrow producer over an existing seal, never another assembly.
_UNBOUND_NOTE = (
    f"this package is UNBOUND: its folder parameter reads {PACKAGE_ROOT_TOKEN}, so run "
    f"`{BIND_COMMAND}` before opening the model"
)
_BOUND_NOTE = (
    "this package is BOUND for local work; sanitize before transfer, then bind at the recipient; "
    "location binding does not establish readiness"
)
_UNBOUND_PARAGRAPH = (
    "Why binding is a step rather than something already done for you: Power Query rejects a relative\n"
    "`File.Contents` argument outright, so a folder parameter has to name an ABSOLUTE directory, and the\n"
    "machine that built this package cannot know where you will put it. Baking in the builder's own path\n"
    "is what made a moved package silently unable to reach rows that were sitting right beside it. So the\n"
    f"model reads `{PACKAGE_ROOT_TOKEN}` and the command above resolves it here; `package-manifest.json`'s\n"
    "`data_sources.binding` records the state, and re-run it after every move."
)
_BOUND_PARAGRAPH = (
    "This is a local working package. Its folder parameters contain an absolute local path, possibly\n"
    "including a profile or home name. Before transferring it, run\n"
    f"`{BIND_COMMAND} --sanitize`, then bind at the recipient with the command above.\n"
    f"`{BIND_COMMAND} --inspect` checks the current location, not shareability or readiness.\n"
    "Manual copying is not prevented. Moving a bound package requires rebind and fresh inspection."
)
_BINDING_REASON = (
    "Power Query rejects a relative File.Contents argument, so a folder parameter must name an "
    "absolute directory; this package names a placeholder instead of the machine that built it, "
    "and binding resolves it wherever the package now lives"
)


class _BindingRefusal(Exception):
    """A closed diagnostic, with no artifact-controlled text or host path."""

    def __init__(self, code: str, exit_code: int = 3) -> None:
        super().__init__(code)
        self.code = code
        self.exit_code = exit_code


class _BindingPackage(NamedTuple):
    """Original S1 authority, every byte and the complete directory namespace held in memory."""

    snapshot: _PackageSnapshot
    members: dict[str, bytes]
    directories: tuple[str, ...]


class _BindingInputs(NamedTuple):
    """An ordered cohort; never rediscovered or recursively bound."""

    roots: tuple[Path, ...]
    packages: tuple[_BindingPackage, ...]
    roles: tuple[pri.Phase1RoleIdentityResult, ...]


@dataclass(frozen=True)
class PackageBindingInspection:
    """Current location evidence attached to the held S1/S2 cohort, never a readiness receipt."""

    state: Literal["BOUND", "UNBOUND", "NOT_APPLICABLE"]
    codes: tuple[str, ...]
    parameters: tuple[dict[str, Any], ...] = field(repr=False)
    authority: _BindingInputs = field(repr=False, compare=False)

    @property
    def validation(self) -> Literal["UNVALIDATED", "NOT_APPLICABLE"]:
        """Binding never upgrades the existing data-access or validation authority."""
        return "NOT_APPLICABLE" if self.state == "NOT_APPLICABLE" else "UNVALIDATED"

    def as_dict(self) -> dict[str, Any]:
        """Path-free wire projection; the held authorities stay in process."""
        return {
            "state": self.state,
            "validation": self.validation,
            "applicability": "not_applicable" if self.state == "NOT_APPLICABLE" else "applicable",
            "codes": list(self.codes),
            "parameters": deepcopy(list(self.parameters)),
            "provider_ordinals": [row.provider_ordinal for row in self.authority.roles[-1].dependencies]
            if self.authority.roles
            else [],
        }


@dataclass(frozen=True)
class PackageBindingResult:
    """One transaction outcome and, only when established, its current typed inspection."""

    outcome: str
    exit_code: int
    codes: tuple[str, ...]
    inspection: PackageBindingInspection | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize diagnostics without serializing the in-process authority or host root."""
        return {
            "exit_code": self.exit_code,
            "outcome": self.outcome,
            "codes": list(self.codes),
            "inspection": self.inspection.as_dict() if self.inspection is not None else {},
        }


def _binding_admit(value: str) -> Path:
    if not is_host_native(value) or value.startswith(("\\\\", "//")) or not Path(value).is_absolute():
        raise _BindingRefusal("binding_root_not_local_absolute", 1)
    root = Path(value)
    if ".." in re.split(r"[\\/]", value) or unit_name_problem(root.name):
        raise _BindingRefusal("binding_root_unsafe", 1)
    try:
        for parent in (root, *root.parents):
            info = parent.lstat()
            if is_reparse_entry(info) or not stat.S_ISDIR(info.st_mode):
                raise _BindingRefusal("binding_root_unsafe", 1)
        if str(root.resolve(strict=True)) != str(root):
            raise _BindingRefusal("binding_root_alias", 1)
        if root.lstat().st_dev != root.parent.lstat().st_dev:
            raise _BindingRefusal("binding_volume_mismatch", 1)
    except FileNotFoundError as error:
        raise _BindingRefusal("binding_root_missing", 1) from error
    except (OSError, RuntimeError, ValueError) as error:
        raise _BindingRefusal("binding_root_unassessable") from error
    return root


def _binding_tree(root: Path) -> tuple[dict[str, bytes], tuple[str, ...]]:
    for parent in (root, *root.parents):
        info = parent.lstat()
        if is_reparse_entry(info) or not stat.S_ISDIR(info.st_mode):
            raise _BindingRefusal("binding_namespace_unsafe")
    walked, findings, empty = pfs.walk_package(root)
    if findings or pfs._recheck_boundary(root):  # pylint: disable=protected-access
        raise _BindingRefusal("binding_namespace_unsafe")
    directories = set(empty)
    for key in (*walked, *empty):
        if not pfs.is_canonical_key(key):
            raise _BindingRefusal("binding_namespace_unsafe")
        directories.update(str(parent) for parent in PurePosixPath(key).parents if str(parent) != ".")
    return {key: path.read_bytes() for key, path in walked.items()}, tuple(sorted(directories))


def _binding_matches(
    root: Path,
    members: dict[str, bytes],
    directories: tuple[str, ...],
    identity: tuple[int, int],
    *,
    strict: bool = False,
) -> bool:
    try:
        return (
            _package_directory_id(root) == identity
            and _binding_tree(root) == (members, directories)
            and _package_directory_id(root) == identity
        )
    except FileNotFoundError:
        return False
    except (OSError, ValueError, PackagingError, _BindingRefusal):
        if strict:
            raise
        return False


def _binding_hold(root: Path) -> _BindingPackage:
    integrity = pri.verify_s1(root).integrity
    if not integrity.is_clean:
        mismatch = {pfs.CODE_DIGEST_MISMATCH, pfs.CODE_FILE_MISSING, pfs.CODE_FILE_UNDECLARED}
        raise _BindingRefusal("binding_s1_not_clean", 1 if set(integrity.codes()) & mismatch else 3)
    snapshot = _package_snapshot(root)
    if snapshot is None:
        raise _BindingRefusal("binding_snapshot_changed")
    members, directories = _binding_tree(root)
    expected = dict(snapshot.digests)
    expected[MANIFEST_NAME] = hashlib.sha256(snapshot.manifest).hexdigest()
    if {key: hashlib.sha256(raw).hexdigest() for key, raw in members.items()} != expected:
        raise _BindingRefusal("binding_snapshot_changed")
    if not _binding_matches(root, members, directories, snapshot.directory_id):
        raise _BindingRefusal("binding_snapshot_changed")
    return _BindingPackage(snapshot, members, directories)


def _binding_metadata(state: str) -> dict[str, str]:
    return {
        "state": state,
        "token": PACKAGE_ROOT_TOKEN,
        "command": BIND_COMMAND,
        "reason": _BINDING_REASON if state == "unbound" else _BOUND_NOTE,
    }


def _binding_relative(package: _BindingPackage, root: Path, folder: FolderRoot) -> str:
    """Use the portable/current root boundary, or an unambiguous held-manifest boundary after a move."""
    value = folder.value
    portable = value.replace("\\", "/").rstrip("/")
    if portable.startswith(f"{PACKAGE_ROOT_TOKEN}/"):
        return portable[len(PACKAGE_ROOT_TOKEN) + 1 :]
    if not is_host_native(value) or value.startswith(("\\\\", "//")) or "<" in value:
        raise _BindingRefusal("binding_parameter_unclassified")
    boundary = flavour_join(str(root), DATA_DIR)
    value = value.rstrip("\\/")
    if value == boundary or value.startswith(boundary + flavour_separator(str(root))):
        return DATA_DIR + value[len(boundary) :].replace("\\", "/")
    manifest = pfs.parse_manifest_text(package.snapshot.manifest.decode("utf-8"))
    sources = manifest.get("data_sources", {})
    shipped = {row["path"] for row in sources.get("shipped", [])}
    candidates = {
        str(parent)
        for key in shipped
        for parent in PurePosixPath(key).parents
        if (str(parent) == DATA_DIR or str(parent).startswith(f"{DATA_DIR}/")) and portable.endswith(f"/{parent}")
    }
    # A moved value cannot borrow a suffix merely because it contains the word "data".
    # The held unit boundary or the model's named files must identify that suffix uniquely.
    anchored = {
        relative
        for relative in candidates
        if any(portable.endswith(f"/{unit}/{relative}") for unit in (root.name, manifest.get("unit")))
    }
    if len(anchored) == 1:
        return anchored.pop()
    if folder.mode != NAMED_FILES:
        raise _BindingRefusal("binding_parameter_unclassified")
    candidates = {
        relative
        for relative in candidates
        if all(f"{relative}/{_folder_tail_key(tail)}" in shipped for tail in folder.tails)
    }
    if len(candidates) != 1:
        raise _BindingRefusal("binding_parameter_unclassified")
    return candidates.pop()


def _binding_expressions(  # pylint: disable=too-many-locals
    package: _BindingPackage, root: Path
) -> tuple[list[dict[str, Any]], dict[str, list[tuple[int, int, str]]]]:
    """Consume the same model-wide decision as assembly; spans are offsets in the held BYTES."""
    manifest = pfs.parse_manifest_text(package.snapshot.manifest.decode("utf-8"))
    model = manifest.get("artifacts", {}).get("model")
    prefix = f"{model}/" if model else ""
    documents = [
        (key[len(prefix) :], raw)
        for key, raw in sorted(package.members.items())
        if prefix and key.startswith(prefix) and key.endswith(".tmdl")
    ]
    decision = interpret_folder_parameter(documents)
    if decision.state == "refused":
        raise _BindingRefusal(decision.code, 1)
    if decision.state == "unassessable":
        raise _BindingRefusal(decision.code, 3)
    assert decision.state in ("zero", "selected")
    folder = decision.root
    key = f"{prefix}{folder.member}" if folder is not None else None
    for member, raw in package.members.items():
        if member == key:
            start, end = folder.value_span
            raw = raw[:start] + raw[end:]
        if member.endswith(".tmdl") and PACKAGE_ROOT_TOKEN.encode("utf-8") in raw:
            raise _BindingRefusal("binding_parameter_unclassified")
    if decision.state == "zero":
        return [], {}
    assert folder is not None
    value = folder.value
    relative = _binding_relative(package, root, folder)
    if not pfs.is_canonical_key(relative) or not (relative == DATA_DIR or relative.startswith(f"{DATA_DIR}/")):
        raise _BindingRefusal("binding_tail_unsafe")
    trailing = value.endswith(("\\", "/"))
    portable = flavour_join(PACKAGE_ROOT_TOKEN, relative, trailing=trailing)
    # Both producer flavours are portable; a published local value must have this root's flavour.
    placeholder = value in (portable.replace("\\", "/"), portable.replace("/", "\\"))
    if not placeholder and (not is_host_native(value) or value.startswith(("\\\\", "//")) or "<" in value):
        raise _BindingRefusal("binding_parameter_unclassified")
    exists = relative in package.directories
    row = {
        "member": key,
        "parameter_ordinal": folder.ordinal,
        "parameter_identity": hashlib.sha256(folder.name_token.encode("utf-8")).hexdigest(),
        "data_tail": relative,
        "trailing_separator": trailing,
        "current_root_match": value == flavour_join(str(root), relative, trailing=trailing),
        "placeholder": placeholder,
        "target_exists": exists,
        "codes": [] if exists else ["binding_target_missing"],
    }
    return [row], {key: [(*folder.value_span, relative)]}


def _binding_observation(package: _BindingPackage, root: Path) -> dict[str, Any]:
    rows, _spans = _binding_expressions(package, root)
    manifest = pfs.parse_manifest_text(package.snapshot.manifest.decode("utf-8"))
    sources = manifest.get("data_sources")
    if not isinstance(sources, dict) or not isinstance(sources.get("shipped"), list):
        raise _BindingRefusal("binding_metadata_invalid")
    if any(
        not isinstance(row, dict) or not isinstance(row.get("path"), str) or row["path"] not in package.members
        for row in sources["shipped"]
    ):
        raise _BindingRefusal("binding_shipped_member_missing", 1)
    binding = sources.get("binding")
    if not rows:
        if binding is not None or sources["shipped"]:
            raise _BindingRefusal("binding_applicability_unknown")
        return {"applicability": "not_applicable", "parameters": [], "codes": []}
    if binding not in (_binding_metadata("unbound"), _binding_metadata("bound")):
        raise _BindingRefusal("binding_metadata_invalid")
    codes = []
    if any(not row["target_exists"] for row in rows):
        codes.append("binding_target_missing")
    if any(not row["current_root_match"] for row in rows):
        codes.append("binding_not_current")
    if binding["state"] != "bound":
        codes.append("binding_unbound")
    return {"applicability": "applicable", "parameters": rows, "codes": codes}


def _binding_access(
    package: _BindingPackage,
    role: pri.Phase1RoleIdentityResult,
    root: Path,
    *,
    provider: tuple[str, data_access.DataAccessAssessment] | None = None,
) -> None:
    """Consume the authentic S2 handoff and existing projection, never earn or repair evidence."""
    handoff = role.data_access_handoff(root)
    if not isinstance(handoff, pri.PackageDataAccessHandoff):
        raise _BindingRefusal("binding_s2_not_clean")
    if handoff.migration_spec.content != package.members.get(
        "migration-spec.json"
    ) or handoff.data_access.content != package.members.get(DATA_ACCESS_NAME):
        raise _BindingRefusal("binding_authority_changed")
    assessment = package.snapshot.projection
    if assessment is None:
        raise _BindingRefusal("binding_projection_invalid")
    policy = role.brief_policy
    reconciled = data_access.reconcile_package_data_access(
        assessment,
        handoff.facts,
        requested_scope=policy.requested_scope if policy else None,
        fallback_authorization=policy.fallback_authorization if policy else None,
        provider=provider,
    )
    if reconciled.state in ("blocked", "cannot_establish"):
        code = "binding_data_access_refused"
        if reconciled is not assessment:
            if any(
                finding
                in (
                    "projection-invalid",
                    "spec-unreadable",
                    "source-key-invalid",
                    "source-key-set-changed",
                    "unknown-target",
                )
                for finding in reconciled.codes
            ):
                code = "binding_source_facts_mismatch"
            elif reconciled.codes == ("authorization-mismatch",):
                code = "binding_authorization_mismatch"
            elif reconciled.codes == ("provider-foreign",):
                code = "binding_provider_projection_mismatch"
            elif any(finding in ("provider-missing", "provider-ambiguous") for finding in reconciled.codes):
                code = "binding_provider_unresolved"
        raise _BindingRefusal(code, 1 if reconciled.state == "blocked" else 3)


def _binding_data_provider(inputs: _BindingInputs) -> tuple[str, data_access.DataAccessAssessment] | None:
    """Transport the exact S2-selected provider through the existing held cohort, without a policy fold."""
    if not inputs.roles[-1].is_start_ready or inputs.roles[-1].topology != pri.TOPOLOGY_PUBLISHED_CONSUMER:
        return None
    data_inputs = _DataAccessInputs(
        inputs.roots, tuple(package.snapshot for package in inputs.packages), inputs.roles, {}, None
    )
    selected, refusal = _selected_data_provider(data_inputs)
    if refusal or selected is None:
        raise _BindingRefusal("binding_provider_unresolved")
    return selected


def _binding_cohort(
    inputs: _BindingInputs, root: Path, *, original: bool = True
) -> tuple[pri.Phase1RoleIdentityResult, ...]:
    """Recheck the exact original roots and every ordinal, including unselected explicit providers."""
    roots = (*inputs.roots[:-1], root)
    roles = pri.verify_phase1_role_identity(roots)
    if len(roles) != len(inputs.roles):
        raise _BindingRefusal("binding_cohort_changed")
    for before, after in zip(inputs.roles, roles, strict=True):
        if (
            before != after
            or before.brief_policy != after.brief_policy
            or tuple((type(row.provider_ordinal), row.provider_ordinal) for row in before.dependencies)
            != tuple((type(row.provider_ordinal), row.provider_ordinal) for row in after.dependencies)
        ):
            raise _BindingRefusal("binding_cohort_changed")
    for index, package in enumerate(inputs.packages if original else inputs.packages[:-1]):
        location = roots[index]
        if not _binding_matches(location, package.members, package.directories, package.snapshot.directory_id):
            raise _BindingRefusal("binding_cohort_changed")
    return roles


def _binding_inputs(roots: tuple[Path, ...]) -> _BindingInputs:  # pylint: disable=too-many-boolean-expressions
    packages = tuple(_binding_hold(root) for root in roots)
    if len({package.snapshot.directory_id for package in packages}) != len(roots):
        raise _BindingRefusal("binding_cohort_duplicate", 1)
    for root, package in zip(roots, packages, strict=True):
        _binding_budget(root, package)
    for root, package in zip(roots[:-1], packages[:-1], strict=True):
        role = pri.verify_phase1_role_identity((root,))[0]
        _binding_access(package, role, root)
        if role.kind != KIND_DATASOURCE:
            raise _BindingRefusal("binding_provider_not_direct")
        if _binding_observation(package, root)["codes"]:
            raise _BindingRefusal("binding_provider_not_bound", 1)
    roles = pri.verify_phase1_role_identity(roots)
    inputs = _BindingInputs(roots, packages, roles)
    current = roles[-1]
    _binding_access(packages[-1], current, roots[-1], provider=_binding_data_provider(inputs))
    return inputs._replace(roles=_binding_cohort(inputs, roots[-1]))


def _binding_inspection(inputs: _BindingInputs, observation: dict[str, Any]) -> PackageBindingInspection:
    """Close the state only after the caller has checked the held current authorities."""
    if observation["applicability"] == "not_applicable":
        state, codes = "NOT_APPLICABLE", ("binding_not_applicable",)
    elif observation["codes"]:
        state, codes = "UNBOUND", tuple(observation["codes"])
    else:
        state, codes = "BOUND", ("binding_bound",)
    return PackageBindingInspection(state, codes, tuple(deepcopy(observation["parameters"])), inputs)


def _binding_text(raw: bytes, old: str, new: str) -> bytes:
    variants = [(old.encode("utf-8"), new.encode("utf-8"))]
    if "\n" in old:
        variants.append((old.replace("\n", "\r\n").encode("utf-8"), new.replace("\n", "\r\n").encode("utf-8")))
    matched = [(before, after) for before, after in variants if raw.count(before)]
    if len(matched) != 1 or raw.count(matched[0][0]) != 1:
        raise _BindingRefusal("binding_owned_text_ambiguous")
    return raw.replace(*matched[0], 1)


def _binding_plan(  # pylint: disable=too-many-locals
    package: _BindingPackage,
    root: Path,
    sanitize: bool,
) -> dict[str, bytes]:
    members = dict(package.members)
    rows, spans = _binding_expressions(package, root)
    manifest = pfs.parse_manifest_text(package.snapshot.manifest.decode("utf-8"))
    if not rows:
        return members
    if any(not row["target_exists"] for row in rows):
        raise _BindingRefusal("binding_target_missing", 1)
    for key, values in spans.items():
        raw = members[key]
        base = PACKAGE_ROOT_TOKEN if sanitize else str(root)
        for start, end, relative in reversed(values):
            replacement = flavour_join(base, relative, trailing=raw[start:end].endswith((b"\\", b"/")))
            raw = raw[:start] + replacement.replace('"', '""').encode("utf-8") + raw[end:]
        members[key] = raw
    before = manifest["data_sources"]["binding"]["state"]
    after = "unbound" if sanitize else "bound"
    if before != after:
        old_note, new_note = (_BOUND_NOTE, _UNBOUND_NOTE) if sanitize else (_UNBOUND_NOTE, _BOUND_NOTE)
        notes = manifest.get("notes")
        if not isinstance(notes, list) or notes.count(old_note) != 1 or new_note in notes:
            raise _BindingRefusal("binding_owned_text_ambiguous")
        notes[notes.index(old_note)] = new_note
        old_text, new_text = (
            (_BOUND_PARAGRAPH, _UNBOUND_PARAGRAPH) if sanitize else (_UNBOUND_PARAGRAPH, _BOUND_PARAGRAPH)
        )
        for key, old, new in (
            ("README.md", f"\n\n{old_text}\n\n", f"\n\n{new_text}\n\n"),
            ("handover.md", f"\nPACKAGE_NOTE text={old_note}\n", f"\nPACKAGE_NOTE text={new_note}\n"),
        ):
            if key not in members:
                raise _BindingRefusal("binding_owned_text_missing")
            members[key] = _binding_text(members[key], old, new)
        manifest["data_sources"]["binding"] = _binding_metadata(after)
    if members == package.members:
        return members
    files = dict(package.snapshot.digests)
    files.update({key: hashlib.sha256(raw).hexdigest() for key, raw in members.items() if key != MANIFEST_NAME})
    manifest["contents"]["files"] = files
    members[MANIFEST_NAME] = (
        (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
    )
    return members


def _binding_budget(root: Path, package: _BindingPackage) -> None:
    tails = [(KIND_FILE, key) for key in package.members]
    tails += [(KIND_DIR, key) for key in ("", *package.directories)]
    roots = (root, staging_dir(root.parent, root.name), retired_dir(root))
    if any(row.length > row.ceiling for row in _measure(roots, tails, platform_limits())):
        raise _BindingRefusal("binding_path_budget_exceeded", 1)


def _binding_stage(inputs: _BindingInputs, expected: dict[str, bytes], staged: Path) -> tuple[int, int]:
    package = inputs.packages[-1]
    root = inputs.roots[-1]
    _binding_cohort(inputs, root)
    identity = _package_directory_id(staged)
    shutil.copytree(root, staged, symlinks=True, dirs_exist_ok=True)
    if identity[0] != package.snapshot.directory_id[0]:
        raise _BindingRefusal("binding_volume_mismatch", 1)
    if not _binding_matches(staged, package.members, package.directories, identity):
        raise _BindingRefusal("binding_copy_changed")
    _binding_cohort(inputs, root)
    for key, raw in expected.items():
        if key != MANIFEST_NAME and raw != package.members[key]:
            (staged / key).write_bytes(raw)
    manifest = pfs.parse_manifest_text(expected[MANIFEST_NAME].decode("utf-8"))
    _seal_package(staged, manifest, files=dict(manifest["contents"]["files"]), verify=True)
    if not _binding_matches(staged, expected, package.directories, identity):
        raise _BindingRefusal("binding_candidate_changed")
    return identity


def _binding_final(
    inputs: _BindingInputs, expected: dict[str, bytes], identity: tuple[int, int], sanitize: bool
) -> PackageBindingInspection:
    root = inputs.roots[-1]
    fresh = _binding_hold(root)
    if not _binding_matches(root, expected, inputs.packages[-1].directories, identity):
        raise _BindingRefusal("binding_final_candidate_changed")
    observation = _binding_observation(fresh, root)
    if sanitize:
        if observation["codes"] != ["binding_not_current", "binding_unbound"] or any(
            not row["placeholder"] or not row["target_exists"] for row in observation["parameters"]
        ):
            raise _BindingRefusal("binding_sanitize_incomplete")
    elif observation["codes"]:
        raise _BindingRefusal("binding_final_inspection_failed", 1)
    roles = _binding_cohort(inputs, root, original=False)
    current = inputs._replace(packages=(*inputs.packages[:-1], fresh), roles=roles)
    _binding_access(fresh, roles[-1], root, provider=_binding_data_provider(current))
    if not _binding_matches(root, expected, fresh.directories, identity):
        raise _BindingRefusal("binding_final_candidate_changed")
    return _binding_inspection(current, observation)


def _replace_binding_dir(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    staged: Path,
    final: Path,
    verify: Callable[[Path], None] | None,
    verify_staged: Callable[[], None],
    verify_final: Callable[[], None],
) -> tuple[str, int, str]:
    """Binding-only extension: final inspection precedes cleanup; failure restores the directory.

    No power-loss or concurrent-writer guarantee. A failed rollback retains evidence rather than
    reconstructing an original from files. A post-inspection cleanup failure is never a clean exit.
    """
    retired = retired_dir(final)
    inspected = False
    original_id = _package_directory_id(final)
    candidate_id = _package_directory_id(staged)
    retiring = False
    try:
        if verify is None or os.path.lexists(retired):
            raise _BindingRefusal("binding_retired_occupied", 1)
        retiring = True
        _rename_retrying(final, retired)
        verify(retired)
        verify_staged()
        _rename_retrying(staged, final)
        verify_final()
        inspected = True
        residue = _discard_scratch(retired)
        return (
            ("published-with-residue", 1, "binding_cleanup_incomplete") if residue else ("published", 0, "binding_ok")
        )
    except BaseException as error:  # pylint: disable=broad-exception-caught
        interrupted = isinstance(error, KeyboardInterrupt)
        if inspected:
            outcome = "published-with-residue" if os.path.lexists(retired) else "published"
            return (
                outcome,
                130 if interrupted else 1,
                "binding_interrupted" if interrupted else "binding_cleanup_failed",
            )
        try:
            if retiring and os.path.lexists(retired):
                if _package_directory_id(retired) != original_id:
                    raise _BindingRefusal("binding_rollback_obstructed") from error
                if final.exists() and not staged.exists():
                    if _package_directory_id(final) != candidate_id:
                        raise _BindingRefusal("binding_rollback_obstructed") from error
                    _rename_retrying(final, staged)
                if final.exists():
                    raise _BindingRefusal("binding_rollback_obstructed") from error
                _rename_retrying(retired, final)
                outcome = "rolled-back"
            else:
                outcome = "unchanged"
        except BaseException as recovery:  # pylint: disable=broad-exception-caught
            return (
                "cannot-establish",
                130 if interrupted or isinstance(recovery, KeyboardInterrupt) else 3,
                "binding_rollback_failed",
            )
        code = error.code if isinstance(error, _BindingRefusal) else "binding_publication_failed"
        exit_code = error.exit_code if isinstance(error, _BindingRefusal) else 3
        return outcome, 130 if interrupted else exit_code, "binding_interrupted" if interrupted else code


def _binding_publish(
    inputs: _BindingInputs, expected: dict[str, bytes], sanitize: bool
) -> tuple[tuple[str, int, str], PackageBindingInspection | None]:
    root = inputs.roots[-1]
    staged = staging_dir(root.parent, root.name)
    outcome = ("unchanged", 3, "binding_staging_failed")
    owned = False
    identity = None
    inspection = None
    try:
        failure = _binding_discovery_assessment(inputs, require_empty_scratch=True)
        if failure is not None:
            raise failure
        staged.mkdir()
        owned = True
        identity = _binding_stage(inputs, expected, staged)

        def retired_check(retired: Path) -> None:
            package = inputs.packages[-1]
            if not _binding_matches(retired, package.members, package.directories, package.snapshot.directory_id):
                raise _BindingRefusal("binding_original_changed")

        def candidate_check() -> None:
            _binding_cohort(inputs, staged, original=False)
            if not _binding_matches(staged, expected, inputs.packages[-1].directories, identity):
                raise _BindingRefusal("binding_candidate_changed")

        def final_check() -> None:
            nonlocal inspection
            inspection = _binding_final(inputs, expected, identity, sanitize)

        outcome = replace_dir(
            staged,
            root,
            verify=retired_check,
            verify_staged=candidate_check,
            verify_final=final_check,
        )
        if outcome[1] == 0:
            if inspection is None:
                outcome = ("cannot-establish", 3, "binding_final_inspection_missing")
            else:
                outcome = (outcome[0], 0, f"binding_{inspection.state.lower()}")
    except KeyboardInterrupt:
        package = inputs.packages[-1]
        if (
            inspection is not None
            and identity is not None
            and _binding_matches(root, expected, package.directories, identity)
        ):
            state = "published-with-residue" if os.path.lexists(retired_dir(root)) else "published"
        else:
            state = (
                "unchanged"
                if _binding_matches(root, package.members, package.directories, package.snapshot.directory_id)
                else "cannot-establish"
            )
        outcome = (state, 130, "binding_interrupted" if owned else "binding_discovery_unassessable")
    except _BindingRefusal as failure:
        outcome = ("unchanged", failure.exit_code, failure.code)
    except Exception:  # pylint: disable=broad-exception-caught
        outcome = ("unchanged", 3, "binding_staging_failed" if owned else "binding_discovery_unassessable")
    finally:
        outcome = _binding_close_discovery(inputs, expected, inspection, outcome, discard_staged=owned)
    if outcome[0] not in ("published", "published-with-residue"):
        inspection = None
    return outcome, inspection


def _binding_checked_result(
    outcome: tuple[str, int, str], inspection: PackageBindingInspection | None, *, read_only: bool
) -> PackageBindingResult:
    """The only public result constructor; provisional inspections cannot bypass discovery assessment."""
    if inspection is not None:
        refusal = _binding_discovery_assessment(inspection.authority)
        if refusal is not None:
            outcome = ("cannot-establish", refusal.exit_code, refusal.code)
            if not read_only:
                outcome = _binding_close_discovery(
                    inspection.authority,
                    inspection.authority.packages[-1].members,
                    inspection,
                    outcome,
                    discard_staged=False,
                )
            inspection = None
    return PackageBindingResult(outcome[0], outcome[1], (outcome[2],), inspection)


def bind_package(
    package_root: str,
    *,
    inspect: bool = False,
    sanitize: bool = False,
    provider_packages: Sequence[str] = (),
) -> PackageBindingResult:
    """Lock the entire supplied cohort before any authority read or publication."""
    try:
        roots = tuple(_binding_admit(str(value)) for value in (*provider_packages, package_root))
        aliases = {
            transient: root for root in roots for transient in (staging_dir(root.parent, root.name), retired_dir(root))
        }
        with data_access.gate_transactions(
            list(roots),
            aliases=aliases,
            timeout=data_access.TX_READER_TIMEOUT if inspect else data_access.TX_WRITER_TIMEOUT,
        ):
            return _bind_package_locked(
                package_root, inspect=inspect, sanitize=sanitize, provider_packages=provider_packages
            )
    except _BindingRefusal as error:
        return PackageBindingResult("unchanged", error.exit_code, (error.code,), None)
    except OSError:
        return PackageBindingResult("cannot-establish", 3, ("binding_cannot_establish",), None)


def _bind_package_locked(
    package_root: str,
    *,
    inspect: bool = False,
    sanitize: bool = False,
    provider_packages: Sequence[str] = (),
) -> PackageBindingResult:
    """Public package binder/inspector. Local working bytes only; no readiness or sharing receipt."""
    inspection = None
    try:
        if inspect and sanitize:
            raise _BindingRefusal("binding_usage", 2)
        roots = tuple(_binding_admit(str(value)) for value in (*provider_packages, package_root))
        inputs = _binding_inputs(roots)
        package = inputs.packages[-1]
        observation = _binding_observation(package, roots[-1])
        if inspect:
            inputs = inputs._replace(roles=_binding_cohort(inputs, roots[-1]))
            inspection = _binding_inspection(inputs, observation)
            outcome = ("unchanged", 1 if inspection.state == "UNBOUND" else 0, inspection.codes[0])
        else:
            expected = _binding_plan(package, roots[-1], sanitize)
            if expected == package.members:
                inputs = inputs._replace(roles=_binding_cohort(inputs, roots[-1]))
                inspection = _binding_inspection(inputs, observation)
                outcome = ("unchanged", 0, f"binding_{inspection.state.lower()}")
            else:
                outcome, inspection = _binding_publish(inputs, expected, sanitize)
    except _BindingRefusal as error:
        outcome = ("unchanged", error.exit_code, error.code)
    except KeyboardInterrupt:
        outcome = ("unchanged", 130, "binding_interrupted")
    except Exception:  # pylint: disable=broad-exception-caught
        outcome = ("cannot-establish", 3, "binding_cannot_establish")
    return _binding_checked_result(outcome, inspection, read_only=inspect)


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _run_totals(
    results: list[dict[str, Any]], refused: list[PackageEditsRefused], failed: list[PackagingError]
) -> list[str]:
    """The lines after the per-unit list: every state that must not be inferred from a silence."""
    lines: list[str] = []
    starved = sorted(result["unit"] for result in results if not result["has_engine_working_copy"])
    if starved:
        lines.append(
            f"WARN: {len(starved)} ASSEMBLED unit(s) have NO engine working copy under pbip/. Their "
            f"diagnostic packages carry source, reference and handover only: {', '.join(starved)}"
        )
    if refused:
        lines.append(
            f"REFUSED: {len(refused)} unit(s) already carry edits in the package, which is the canonical "
            "place to work - they were left untouched. Re-run with --discard-package-edits to overwrite."
        )
    unassessable = sorted(item.unit for item in failed if isinstance(item, UnassessableInput))
    if unassessable:
        lines.append(
            f"CANNOT ASSESS: {len(unassessable)} unit(s) had an input that exists but could not be read, "
            "so their construction was not established: "
            f"{', '.join(unassessable)}"
        )
    hard = sorted(_failed_unit(item) for item in failed if not isinstance(item, UnassessableInput))
    if hard:
        lines.append(
            f"UNIT FAILED: {len(hard)} unit(s) raised, or hit a contradiction this packager refuses to "
            f"ship past; their construction was not established: {', '.join(hard)}"
        )
    incomplete = sorted(result["unit"] for result in results if not result.get("self_contained", True))
    if incomplete:
        lines.append(
            f"NOT SELF-CONTAINED: {len(incomplete)} unit(s) ship without something they name - a source "
            "their model reads, or the semantic model their report's byPath points at - so the package "
            f"alone is not enough to build on; see {MANIFEST_NAME}: {', '.join(incomplete)}"
        )
    unbound = sorted(result["unit"] for result in results if result["data_sources"].get("binding"))
    if unbound:
        lines.append(
            f"UNBOUND: {len(unbound)} unit(s) read their rows through a {PACKAGE_ROOT_TOKEN} placeholder. "
            f"Wherever a package ends up, run `{BIND_COMMAND}` there before opening the model."
        )
    return lines


def _dispatch_readiness() -> dict[str, str]:
    """The only readiness statement construction is allowed to make before #622."""
    return {
        "availability": "UNAVAILABLE",
        "status": DISPATCH_READINESS_NOT_EVALUATED,
        "message": NOT_START_READY_NOTICE,
    }


def _mode(explicit: bool) -> dict[str, Any]:
    """Describe the command's one behavior; the flag is an explicit alias, not a second path."""
    return {
        "name": ASSEMBLY_MODE,
        "explicit": explicit,
        "description": (
            "This command is inherently construction-only before #622; --assemble-only makes that "
            "existing behavior explicit and does not authorize dispatch."
        ),
    }


def render(  # pylint: disable=too-many-arguments,too-many-locals,unused-argument
    results: list[dict[str, Any]],
    out_root: Path,
    refused: list[PackageEditsRefused] | None = None,
    failed: list[PackagingError] | None = None,
    requested: list[str] | None = None,
    *,
    assemble_only_explicit: bool = False,
    interruption: AssemblyInterrupted | None = None,
    cleanup_findings: Sequence[dict[str, str]] = (),
) -> str:
    """The human construction verdict: one line per requested unit, then exact-denominator totals.

    ``requested`` is the units the operator ASKED for. It is passed rather than inferred so the
    totals are measured against the REQUEST, not against whatever survived it: a unit that vanished
    before it could be recorded anywhere would otherwise shrink the denominator and read as a clean
    run of a smaller estate (#478).
    """
    refused, failed = refused or [], failed or []
    requested = list(requested) if requested is not None else _bucketed_units(results, failed, refused)
    gaps = partition_gaps(requested, results, failed, refused)
    failed_rows = [_failure_row(failure) for failure in failed]
    refused_rows = [_refusal_row(item) for item in refused]
    construction = construction_status_projection(requested, results, failed_rows, refused_rows, gaps)
    assembled_counts = Counter(row["unit"] for row in construction["assembled"])
    mode_note = "explicit --assemble-only" if assemble_only_explicit else "current default"
    lines = [
        f"package_unit: {len(requested)} requested unit(s)",
        f"mode: {ASSEMBLY_MODE} ({mode_note}; construction only)",
    ]
    for result in results:
        if assembled_counts[result["unit"]]:
            lines.append(_unit_line(result))
            assembled_counts[result["unit"]] -= 1
    lines += [_blocked_line(row) for row in construction["blocked"]]
    with_oracle = sum(1 for result in results if result["oracle"].get("objects"))
    totals = construction["totals"]
    lines.append(f"ASSEMBLED: {totals['assembled']}/{totals['requested']} ({with_oracle} carry oracle evidence)")
    lines.append(f"BLOCKED: {totals['blocked']}/{totals['requested']}")
    lines.append(f"{totals['requested']} requested = {totals['assembled']} ASSEMBLED + {totals['blocked']} BLOCKED")
    lines.extend(_run_totals(results, refused, failed))
    if interruption is not None:
        publication = (
            "the current package was published" if interruption.published else "no final candidate was established"
        )
        lines.append(
            f"INTERRUPTED: {interruption.unit or '?'} ({interruption.reason_code}); {publication}. "
            "The command stopped and its result is nonzero."
        )
    for finding in cleanup_findings:
        lines.append(f"CLEANUP FINDING: {finding['unit']} [{finding['reason_code']}]; the command is nonzero")
    if gaps:
        lines.append(
            f"ACCOUNTING FINDINGS: {len(gaps)} raw outcome contradiction(s); this run is NOT clean: "
            + "; ".join(f"{gap['unit']} ({gap['state']})" for gap in gaps)
        )
    lines.append(NOT_START_READY_NOTICE)
    return "\n".join(lines)


def _unit_line(result: dict[str, Any]) -> str:
    """The summary line for one successfully constructed diagnostic package."""
    oracle = result["oracle"]
    objects = oracle.get("objects") or []
    untyped = sum(1 for obj in objects if obj["view_type"] == KIND_UNKNOWN)
    detail = f"{len(objects)} oracle object(s) via {oracle.get('route')}" if objects else "no oracle evidence"
    working_copy = "engine working copy present" if result["has_engine_working_copy"] else "no engine working copy"
    return (
        f"  {STATUS_ASSEMBLED} {result['unit']} [{result['kind']}] - {working_copy}; {detail}"
        + (f", {untyped} untyped" if untyped else "")
        + (f"; {len(result['notes'])} note(s)" if result["notes"] else "")
        + "".join(f"\n    {note}" for note in result["notes"] if note.startswith("DATA_ACCESS "))
    )


def _blocked_line(row: dict[str, Any]) -> str:
    """One named construction refusal/failure, never a readiness verdict."""
    return f"  {STATUS_BLOCKED} {row['unit']} [{row['reason_code']}] - {row['reason']}"


def _failed_unit(failure: PackagingError) -> str:
    """The unit a failure belongs to. `?` only if nothing ever attributed it - which is itself a gap."""
    return getattr(failure, "unit", None) or "?"


def _bucketed_units(
    results: list[dict[str, Any]], failed: list[PackagingError], refused: list[PackageEditsRefused]
) -> list[str]:
    """Every unit name any bucket recorded, duplicates included - the raw material of the partition."""
    return (
        [result["unit"] for result in results]
        + [_failed_unit(failure) for failure in failed]
        + [refusal.unit for refusal in refused]
    )


def partition_gaps(
    requested: list[str],
    results: list[dict[str, Any]],
    failed: list[PackagingError],
    refused: list[PackageEditsRefused],
) -> list[dict[str, str]]:
    """Every requested unit that did NOT land in exactly one bucket, named with what went wrong.

    ⚠️ **This is the check the totals line is not.** A line reading `n = a + b + c` proves nothing
    unless something independently establishes that every input reached a bucket - a row with an
    indeterminate status enters none of them, and the arithmetic still adds up. Both directions are
    gaps: a unit recorded nowhere silently shrinks the denominator into a clean run of a smaller
    estate, and a unit recorded twice inflates it.
    """
    counted = Counter(_bucketed_units(results, failed, refused))
    asked = Counter(requested)
    gaps: list[dict[str, str]] = []
    for unit in sorted(set(asked) | set(counted)):
        if counted[unit] < asked[unit]:
            gaps.extend(
                {
                    "unit": unit,
                    "state": "not_attempted",
                    "reason": "requested occurrence recorded in no outcome bucket",
                }
                for _ in range(asked[unit] - counted[unit])
            )
        elif counted[unit] > asked[unit]:
            state = "never_requested" if not asked[unit] else "recorded_too_many"
            gaps.append(
                {
                    "unit": unit,
                    "state": state,
                    "reason": f"requested {asked[unit]} time(s) but recorded {counted[unit]} outcome(s)",
                }
            )
    return gaps


def _refusal_row(refusal: PackageEditsRefused) -> dict[str, Any]:
    """Keep compatibility fields, but not arbitrary filenames or previous diagnostic text."""
    detail = f"{len(refusal.changed)} existing package file(s) differ from the recorded assembly"
    if refusal.reason is not None:
        detail = "whether the existing package carries edits could not be established"
    return {
        "unit": refusal.unit,
        "reason_code": refusal.reason_code,
        "reason": detail,
        "changed": [],
        "changed_count": len(refusal.changed),
    }


def _failure_reason(failure: PackagingError) -> str:
    """A stable, non-sensitive explanation for persisted construction failure rows."""
    reasons = (
        (UnassessableInput, "a required construction input could not be assessed"),
        (IdentityBlocked, "the requested identity does not select one unique package destination"),
        (InterruptedUnit, "construction was interrupted without an established final candidate"),
        (PackagePathTooLong, "the package destination exceeds the measured path ceiling"),
        (UnsafeUnitName, "the unit name cannot select a safe package destination"),
        (UnitCrashed, "the unit raised an unexpected exception during construction"),
    )
    return next((reason for kind, reason in reasons if isinstance(failure, kind)), "construction failed")


def _failure_row(failure: PackagingError) -> dict[str, Any]:
    """The compatibility-safe legacy failure row: stable codes/classes, never exception text."""
    details = _failure_details(failure)
    reason = _failure_reason(failure)
    for detail in details.get("inputs", []):
        reason += f"; input_role={detail['role']} basename={detail['basename']}"
    if "path_budget" in details:
        reason += "; " + " ".join(f"{key}={value}" for key, value in details["path_budget"].items())
    row = {
        "unit": _failed_unit(failure),
        "state": "cannot_assess" if isinstance(failure, UnassessableInput) else "unit_failed",
        "reason_code": failure.reason_code,
        "reason": reason,
        "exception_class": getattr(failure, "exception_class", _error_label(failure)),
        "traceback": getattr(failure, "traceback", None),
    }
    if details:
        row["details"] = details
    return row


def _failure_details(failure: PackagingError) -> dict[str, Any]:
    """Only typed producer facts cross the diagnostic boundary, never messages or host roots."""
    details: dict[str, Any] = {}
    if failure.inputs:
        details["inputs"] = [
            {
                "role": item.role,
                "basename": (
                    item.basename
                    if item.role != "brief"
                    and item.basename not in ("", ".", "..")
                    and len(item.basename) <= 160
                    and all(char.isalnum() or char in "._- " for char in item.basename)
                    else "<withheld>"
                ),
            }
            for item in failure.inputs
        ]
    if isinstance(failure, PackagePathTooLong):
        budget, worst = failure.budget, failure.budget.worst
        details["path_budget"] = {
            "path_kind": "directory" if worst.kind == KIND_DIR else "file",
            "length_utf16": worst.length,
            "ceiling_utf16": worst.ceiling,
            "overage_utf16": max(0, worst.length - worst.ceiling),
            "max_out_root_utf16": budget.hard_budget,
            "shorten_out_by_utf16": max(0, budget.out_root_length - budget.hard_budget),
            "relative_shape_overage_utf16": max(0, -budget.hard_budget),
        }
    return details


def construction_status_projection(
    requested: list[str],
    results: list[dict[str, Any]],
    failed_rows: list[dict[str, Any]],
    refused_rows: list[dict[str, Any]],
    gaps: list[dict[str, str]],
) -> dict[str, Any]:
    """One construction-only projection over the ordered compatibility buckets."""
    asked = Counter(requested)
    observed = Counter(
        [result["unit"] for result in results]
        + [row["unit"] for row in failed_rows]
        + [row["unit"] for row in refused_rows]
    )
    mismatched = {unit for unit in set(asked) | set(observed) if asked[unit] != observed[unit]}
    assembled = [
        {
            "unit": result["unit"],
            "status": STATUS_ASSEMBLED,
            "has_engine_working_copy": result["has_engine_working_copy"],
            "self_contained": result.get("self_contained", True),
        }
        for result in results
        if result["unit"] in asked and result["unit"] not in mismatched
    ]
    blocked = [
        {
            "unit": row["unit"],
            "status": STATUS_BLOCKED,
            "reason_code": row["reason_code"],
            "reason": row["reason"],
        }
        for row in [*failed_rows, *refused_rows]
        if row["unit"] in asked and row["unit"] not in mismatched
    ]
    for unit in requested:
        if unit in mismatched:
            blocked.append(
                {
                    "unit": unit,
                    "status": STATUS_BLOCKED,
                    "reason_code": "outcome_accounting_mismatch",
                    "reason": "the requested occurrence did not reach exactly one construction bucket",
                }
            )
    return {
        "schema": "package-construction/v1",
        "scope": "construction_only",
        "assembled": assembled,
        "blocked": blocked,
        "accounting_findings": gaps,
        "totals": {
            "requested": len(requested),
            "assembled": len(assembled),
            "blocked": len(blocked),
        },
    }


def _package_each(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    slots: Sequence[_ConstructionSlot],
    bundle: Path,
    out_root: Path,
    oracle_dir: Path | None,
    assets_dir: Path | None,
    reference_dir: Path | None,
    discard_edits: bool,
    brief: Path | None = None,
    gate_root: Path | None = None,
    provider_packages: Sequence[Path] = (),
) -> None:
    """Attempt pending occurrences, datasources first, without an independently mutable result bucket.

    The constructor completes its slot before returning or raising. The fallbacks here only complete
    an untouched slot; an interruption in caller/provider bookkeeping preserves the terminal outcome
    and stops further attempts. SystemExit and hard process termination remain outside handled runs.
    """
    workbooks, datasources = engine_unit_names(read_json(bundle / "report.json"))
    ordered = sorted(
        slots, key=lambda slot: (unit_kind(slot.unit, workbooks, datasources) != KIND_DATASOURCE, slot.unit)
    )
    providers = list(_external_providers(provider_packages, out_root, [slot.unit for slot in slots]))
    identities: dict[tuple[int, int], _ConstructionSlot] = {}
    for slot in ordered:
        if slot.outcome is not None:
            continue
        unit = slot.unit
        try:
            try:
                package_unit(
                    bundle,
                    unit,
                    out_root,
                    oracle_dir=oracle_dir,
                    assets_dir=assets_dir,
                    reference_dir=reference_dir,
                    brief=brief,
                    gate_root=gate_root,
                    provider_packages=tuple(providers),
                    discard_edits=discard_edits,
                    completion=slot,
                    identities=identities,
                )
            except PackagingError as failure:
                failure.unit = failure.unit or unit
                slot.complete(_ConstructionOutcome(None, failure))
            except Exception as error:  # pylint: disable=broad-exception-caught
                crash = UnitCrashed(unit, error)
                slot.complete(_ConstructionOutcome(None, crash))
            # A cleanup exception cannot remove a provider whose terminal slot is already ASSEMBLED.
            result = slot.outcome.result if slot.outcome is not None else None
            if result is not None and result["kind"] == KIND_DATASOURCE and result["has_engine_working_copy"]:
                providers.append(out_root / unit)
        except KeyboardInterrupt as error:
            slot.complete(_ConstructionOutcome(None, InterruptedUnit(unit, rollback_failed=False)))
            result = slot.outcome.result
            interruption = AssemblyInterrupted(
                published=result is not None,
                rollback_failed=isinstance(error, AssemblyInterrupted) and error.rollback_failed,
                secondary_code=(
                    error.secondary_code
                    if isinstance(error, AssemblyInterrupted)
                    else next(iter(slot.outcome.findings), None)
                ),
            )
            interruption.unit = unit
            interruption.result = result
            raise interruption from error


def _construction_buckets(
    slots: Sequence[_ConstructionSlot],
) -> tuple[list[dict[str, Any]], list[PackageEditsRefused], list[PackagingError], list[dict[str, str]]]:
    """The compatibility buckets are views of terminal slots, never independently appended outcomes."""
    results, refused, failed, findings = [], [], [], []
    for slot in slots:
        slot.complete(_ConstructionOutcome(None, None))
        outcome = slot.outcome
        if outcome.result is not None:
            results.append(outcome.result)
        elif isinstance(outcome.failure, PackageEditsRefused):
            refused.append(outcome.failure)
        elif outcome.failure is not None:
            failed.append(outcome.failure)
        findings.extend({"unit": slot.unit, "reason_code": code} for code in outcome.findings)
    results.sort(key=lambda result: (result["kind"] != KIND_DATASOURCE, result["unit"]))
    return results, refused, failed, findings


def _external_providers(packages: Sequence[Path], out_root: Path, selected: Sequence[str]) -> tuple[Path, ...]:
    """Exclude exact rebuild destinations, including failures; never rescue them from stale output.

    Address exclusion is not provider matching. Keep duplicate/aliased explicit roots for S2 to
    refuse, and do not resolve links before its no-follow boundary check.
    """
    rebuilding = {os.path.normcase(os.path.abspath(out_root / unit)) for unit in selected}
    return tuple(root for root in packages if os.path.normcase(os.path.abspath(root)) not in rebuilding)


def _report_location(path: Path) -> Path:
    """Normalize a reporting/input address only after proving its ancestors without following links."""
    path = path.absolute()
    for entry in reversed((path, *path.parents)):
        info, error = _discovery_entry(entry)
        if error is not None:
            raise ValueError("report_destination_unassessable") from error
        if info is not None and (
            is_reparse_entry(info) or not info.st_ino or (entry != path and not stat.S_ISDIR(info.st_mode))
        ):
            raise ValueError("report_destination_unsafe")
        if os.name == "nt" and entry.name not in ("", "..") and not pfs.is_canonical_key(entry.name):
            raise ValueError("report_destination_unsafe")
    return path.resolve()


def _report_entry_identity(path: Path) -> tuple[int, int] | None:
    """Native identity of a plain, already boundary-checked entry, or established absence."""
    info, error = _discovery_entry(path)
    if error is not None:
        raise ValueError("report_destination_unassessable") from error
    if info is None:
        return None
    if is_reparse_entry(info) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError("report_destination_unsafe")
    # The existing Windows no-follow handle reader accepts regular files as well as directories.
    identity = (
        _windows_directory(path).identity if os.name == "nt" else pfs._file_identity(info)[:2]  # pylint: disable=protected-access
    )
    if not identity[1]:
        raise ValueError("report_destination_unassessable")
    return identity


def _admit_report_reference(report: Path, report_id: tuple[int, int] | None, reference_dir: Path | None) -> None:
    """Prove report/source disjointness without reading any reference contents."""
    if reference_dir is None:
        return
    reference = _reference_location(reference_dir)
    if report.is_relative_to(reference):
        raise ValueError("report_destination_unsafe")
    if report_id is not None:
        members, findings, _empty = pfs.walk_package(reference)
        if findings:
            raise ValueError("report_destination_unassessable")
        if any(_report_entry_identity(member) == report_id for member in members.values()):
            raise ValueError("report_destination_unsafe")


def _admit_report_destination(
    path: Path, out_root: Path, selected: Sequence[str], brief: Path | None, reference_dir: Path | None = None
) -> Path:
    """Keep reports outside brief/reference/package addresses before any input read or publication."""
    report = _report_location(path)
    out_root = _report_location(out_root)
    report_id = _report_entry_identity(report)
    reserved = report.is_relative_to(out_root) and any(
        part == MANIFEST_NAME or is_reserved_packaging_name(part)
        for part in map(pfs.alias_key, report.relative_to(out_root).parts)
    )
    if reserved or report == out_root or (report_id is not None and not stat.S_ISREG(report.lstat().st_mode)):
        raise ValueError("report_destination_unsafe")
    _admit_report_reference(report, report_id, reference_dir)
    if brief is not None:
        brief = _report_location(brief)
        if report == brief or (report_id is not None and report_id == _report_entry_identity(brief)):
            raise ValueError("report_destination_unsafe")

    roots = []
    for unit in selected:
        if unit_name_problem(unit) is None:
            roots.extend(_report_location(root) for root in package_roots(out_root, unit))
    if any(report.is_relative_to(root) for root in roots):
        raise ValueError("report_destination_unsafe")

    if _construction_directory(out_root) is not None:
        walked, findings, empty = pfs.walk_package(out_root)
        if findings:
            raise ValueError("report_destination_unassessable")
        # Marker directories are damaged boundaries, not ordinary reporting space. The no-follow
        # walk covers them through either an empty directory or a descendant's parent chain.
        existing_roots = {
            entry.parent
            for member in (*walked.values(), *(out_root / relative for relative in empty))
            for entry in (member, *member.parents)
            if entry.parent.is_relative_to(out_root) and pfs.alias_key(entry.name) == pfs.alias_key(MANIFEST_NAME)
        }
        if any(report.is_relative_to(root) for root in existing_roots):
            raise ValueError("report_destination_unsafe")
        if report_id is not None:
            for member in walked.values():
                if (
                    any(member.is_relative_to(root) for root in existing_roots)
                    and _report_entry_identity(member) == report_id
                ):
                    raise ValueError("report_destination_unsafe")
    return report


def _build_parser() -> argparse.ArgumentParser:
    """The CLI surface, in its own function so ``main`` stays inside its complexity budget."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("Attribution", maxsplit=1)[0])
    parser.add_argument("--bundle", type=Path, required=True, help="engine bundle root (holds pbip/, handover/)")
    parser.add_argument("--out", type=Path, required=True, help="directory to write <Unit>/ packages into")
    parser.add_argument("--unit", action="append", default=[], help="package only this unit (repeatable)")
    parser.add_argument("--oracle", type=Path, help="oracle capture holding oracle-manifest.json")
    parser.add_argument(
        "--reference",
        type=Path,
        help="existing reference directory holding the current manifest.json and its declared original images",
    )
    parser.add_argument("--assets", type=Path, help="directory holding the harvested .twb/.twbx/.tds assets")
    parser.add_argument(
        "--brief",
        type=Path,
        help=(
            "the dispatcher's migration-brief.md for exactly one selected unit; repeat the command "
            "per unit for a batch. Strict policy/unit/scope and whole-message privacy are checked before assembly. "
            "Invalid/shared briefs produce BLOCKED outcomes (exit 5), with no package writes. "
            "Its bytes travel, never its external path"
        ),
    )
    parser.add_argument("--gate-root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--provider-package",
        type=Path,
        action="append",
        default=[],
        help="exact previously published datasource package root (repeatable); no sibling/output discovery",
    )
    parser.add_argument(
        "--json",
        type=Path,
        help=(
            "replace the construction report even on brief refusal; a reference/brief/output/package/transaction "
            "collision "
            "or an unassessable alias is a usage error before writes. Package-marker and reserved scratch segments "
            "beneath --out are forbidden even for unselected units; ordinary reporting directories and "
            "non-aliasing external reports are allowed"
        ),
    )
    parser.add_argument("--quiet", action="store_true", help="suppress the rendered summary")
    parser.add_argument(
        "--discard-package-edits",
        action="store_true",
        help="overwrite an existing package even though it carries edits made since it was written",
    )
    parser.add_argument(
        "--assemble-only",
        action="store_true",
        help=(
            "explicit alias/status marker for this command's current and only behavior: construct "
            "diagnostic packages without evaluating or authorizing dispatch readiness"
        ),
    )
    return parser


def _refuse_zero_units(_bundle: Path, _out_root: Path, json_path: Path | None, *, assemble_only_explicit: bool) -> int:
    """The verdict for a bundle that names no units at all.

    A zero denominator cannot establish construction status. The emptiness is a fact about the
    BUNDLE rather than about the command line, so it gets the cannot-assess code rather than
    argparse's 2, and the `--json` envelope is still written so an automated caller has a record.
    """
    print(
        "cannot assess the bundle: its report.json lists no workbooks or datasources and it has no "
        "pbip/ working copies, so there is no requested construction denominator. Point --bundle "
        f"at an engine run, or check that report.json parsed. {NOT_START_READY_NOTICE}",
        file=sys.stderr,
    )
    if json_path:
        construction = construction_status_projection([], [], [], [], [])
        write_json(
            json_path,
            {
                "id": "package-unit",
                "bundle": "<BUNDLE_ROOT>",
                "out": "<PACKAGE_OUTPUT_ROOT>",
                "mode": _mode(assemble_only_explicit),
                "dispatch_readiness": _dispatch_readiness(),
                "requested": [],
                "legacy_bucket_semantics": "construction_only; never dispatch readiness",
                "totals": {
                    "requested": 0,
                    "units": 0,
                    "failed": 0,
                    "refused": 0,
                    "unaccounted": 0,
                    **construction["totals"],
                },
                "units": [],
                "failed": [],
                "refused": [],
                "unaccounted": [],
                "construction": construction,
                "cannot_assess": ["the bundle names no units"],
            },
        )
    return EXIT_CANNOT_ASSESS


def _run_verdict(
    refused: list[PackageEditsRefused],
    failed: list[PackagingError],
    gaps: list[dict[str, str]] | None = None,
    interruption: AssemblyInterrupted | None = None,
    cleanup_findings: Sequence[dict[str, str]] = (),
) -> int:
    """The run's exit code, worst first; content limitations do not change construction status.

    The two "nothing was written" states rank ABOVE every verdict about content: a verdict computed
    from input that could not be read, or reported alongside a unit that never got assembled at all,
    is the fail-open shape this ordering exists to make impossible.

    ⚠️ **An UNACCOUNTED unit ranks with cannot-assess, at the top.** A requested unit that reached no
    outcome bucket is not "fine" and it is not "failed" - nobody knows what happened to it, which is
    the same third state, and it must never be able to leave a run clean (#478).
    """
    if not failed and not refused and not gaps and interruption is None and not cleanup_findings:
        return EXIT_OK
    if interruption is not None or gaps or any(isinstance(failure, UnassessableInput) for failure in failed):
        return EXIT_CANNOT_ASSESS
    if failed or cleanup_findings:
        return EXIT_UNIT_FAILED
    if refused:
        return EXIT_EDITS_REFUSED
    return EXIT_UNIT_FAILED


def _measure_unit_budgets(
    bundle: Path, slots: Sequence[_ConstructionSlot], out_root: Path, assets_dir: Path | None
) -> list[PathBudget]:
    """Measure every requested unit, keeping unit-specific budget failures in the batch accounting."""
    budgets: list[PathBudget] = []
    for slot in slots:
        if slot.outcome is not None:
            continue
        unit = slot.unit
        try:
            budget = path_budget(bundle, unit, out_root, assets_dir=assets_dir)
        except PackagingError as error:
            error.unit = unit
            slot.complete(_ConstructionOutcome(None, error))
            continue
        except Exception as error:  # pylint: disable=broad-exception-caught
            failure = UnassessableInput(unit, ["path budget could not be measured"], error)
            slot.complete(_ConstructionOutcome(None, failure))
            continue
        budgets.append(budget)
        if budget.refused:
            failure = PackagePathTooLong(budget)
            failure.unit = unit
            slot.complete(_ConstructionOutcome(None, failure))
    return budgets


def _prepare_out(requested: Path) -> Path:
    """The resolved `--out`, created."""
    out_root = requested.resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    return out_root


def _warn_shipping(budgets: list[PathBudget]) -> None:
    """Print the relocation advisory, if any unit earned one. Never changes the verdict."""
    advisory = render_shipping_advisory(budgets)
    if advisory:
        print(advisory, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """Freeze requested occurrences, complete their slots, then serialize one construction verdict."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.reference is not None:
        try:
            _require_reference_local(args.reference)
        except PackagingError:
            parser.error("--reference requires a local ordinary reference directory")
    bundle = args.bundle.resolve()
    if not bundle.is_dir():
        parser.error(f"--bundle {args.bundle} is not a directory")
    if args.gate_root is not None:
        try:
            load_bundle(args.gate_root)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            parser.error(
                "cannot load --gate-root; omit --gate-root to use --bundle, or supply the original bundle "
                "or parser spec (file or directory), not the run folder"
            )
    oracle_dir = args.oracle.resolve() if args.oracle else discover_dir(bundle, ("oracle", "_oracle"))
    assets_dir = args.assets.resolve() if args.assets else discover_dir(bundle, ("assets",))

    engine_report = read_json(bundle / "report.json")
    workbooks, datasources = engine_unit_names(engine_report)
    available = bundle_units(bundle)
    units = list(args.unit) if args.unit else bundle_unit_occurrences(bundle)
    unknown = [unit for unit in units if unit not in available]
    if unknown:
        parser.error(f"the bundle's report.json and pbip/ know nothing of: {', '.join(sorted(unknown))}")
    if args.reference is not None:
        if args.discard_package_edits:
            parser.error("--reference cannot be combined with --discard-package-edits")
        if len(units) != 1 or units[0] not in workbooks:
            parser.error("--reference requires exactly one selected workbook unit")

    if args.json is not None:
        try:
            args.json = _admit_report_destination(args.json, args.out, units, args.brief, args.reference)
        except (OSError, RuntimeError, ValueError, PackagingError):
            parser.error("--json destination is unsafe or unassessable; choose a separate ordinary report file")

    if not units:
        out_root = _prepare_out(args.out)
        return _refuse_zero_units(bundle, out_root, args.json, assemble_only_explicit=args.assemble_only)

    # The denominator stays sorted by name even though assembly publishes datasources first.
    requested = sorted(units)
    slots = tuple(_ConstructionSlot(unit) for unit in requested)
    out_root = args.out.absolute()
    budgets: list[PathBudget] = []
    interruption: AssemblyInterrupted | None = None
    try:
        _identity_preflight(slots, workbooks, datasources, out_root)
        if args.brief is not None and len(slots) != 1:
            for slot in slots:
                failure = PackagingError("brief_requires_one_unit")
                failure.unit = slot.unit
                slot.complete(_ConstructionOutcome(None, failure))
        else:
            # The constructor validates and holds a single brief before its first mkdir. Do not
            # eagerly create --out here, or a refused brief would still leave package output.
            if args.reference is not None:
                out_root = args.out.absolute()
            else:
                out_root = args.out.resolve() if args.brief is not None else _prepare_out(args.out)
            budgets = _measure_unit_budgets(bundle, slots, out_root, assets_dir)
            _warn_shipping(budgets)
            _package_each(
                slots,
                bundle,
                out_root,
                oracle_dir,
                assets_dir,
                args.reference,
                args.discard_package_edits,
                brief=args.brief,
                gate_root=args.gate_root,
                provider_packages=_external_providers(args.provider_package, out_root, requested),
            )
    except AssemblyInterrupted as error:
        interruption = error
    except KeyboardInterrupt:
        interruption = AssemblyInterrupted(published=False)
    except OSError as error:
        for slot in slots:
            slot.complete(_ConstructionOutcome(None, UnassessableInput(slot.unit, ["output unavailable"], error)))
    results, refused, failed, cleanup_findings = _construction_buckets(slots)
    gaps = partition_gaps(requested, results, failed, refused)
    failed_rows = [_failure_row(failure) for failure in failed]
    refused_rows = [_refusal_row(item) for item in refused]
    construction = construction_status_projection(requested, results, failed_rows, refused_rows, gaps)
    construction["cleanup_findings"] = cleanup_findings

    payload = {
        "id": "package-unit",
        "bundle": "<BUNDLE_ROOT>",
        "out": "<PACKAGE_OUTPUT_ROOT>",
        "oracle": "<ORACLE_ROOT>" if oracle_dir else None,
        "assets": "<ASSETS_ROOT>" if assets_dir else None,
        "mode": _mode(args.assemble_only),
        "dispatch_readiness": _dispatch_readiness(),
        "requested": requested,
        "legacy_bucket_semantics": "construction_only; never dispatch readiness",
        "totals": {
            "requested": len(requested),
            "units": len(results),
            "failed": len(failed_rows),
            "refused": len(refused_rows),
            "unaccounted": len(gaps),
            "assembled": construction["totals"]["assembled"],
            "blocked": construction["totals"]["blocked"],
        },
        "units": results,
        "failed": failed_rows,
        "refused": refused_rows,
        "unaccounted": gaps,
        "construction": construction,
        "cleanup_findings": cleanup_findings,
        "interruption": (
            {
                "unit": interruption.unit,
                "reason_code": interruption.reason_code,
                "published": interruption.published,
                "rollback_failed": interruption.rollback_failed,
                "secondary_code": interruption.secondary_code,
            }
            if interruption is not None
            else None
        ),
        # The relocation number, per unit, travelling WITH the report: how long a Windows root each
        # package still tolerates. Nothing downstream re-measures it, and it is the one figure that
        # says whether a package that is valid here will open where a customer unpacks it.
        "shipping_root_budget": {budget.unit: budget.shipping_budget for budget in budgets},
    }
    if args.json:
        write_json(args.json, payload, atomic=True)
    for row in [*failed_rows, *refused_rows]:
        print(_blocked_line(row), file=sys.stderr)
    for finding in cleanup_findings:
        print(f"CLEANUP FINDING: {finding['unit']} [{finding['reason_code']}]", file=sys.stderr)
    if not args.quiet:
        print(
            render(
                results,
                out_root,
                refused,
                failed,
                requested,
                assemble_only_explicit=args.assemble_only,
                interruption=interruption,
                cleanup_findings=cleanup_findings,
            )
        )
    elif args.assemble_only:
        print(NOT_START_READY_NOTICE)
    return _run_verdict(refused, failed, gaps, interruption, cleanup_findings)


if __name__ == "__main__":
    raise SystemExit(main())
