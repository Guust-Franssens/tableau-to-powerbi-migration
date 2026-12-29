# Reference readiness — the entry gate (issue #421)

`scripts/check_reference_readiness.py` is the **entry** gate. For a package-only cohort it returns
the final Phase-1 `START_READY` conjunction. Ordinary bundles retain their reference-only verdict.

```
python scripts/check_reference_readiness.py <bundle> [--require-validation-grade] [--json -]
```

## Conversion, dispatch, and fidelity boundaries

These are three separate decisions; this section is the authoritative timing and claim boundary
for the routes linked from `docs/INDEX.md`.

1. **Deterministic conversion may proceed without reference imagery.** Images are optional for
   parsing, semantic-model emission and report emission. Missing or unsuccessful acquisition does
   not, by itself, block that engine conversion; other engine prerequisites and failures still
   apply. Capture while source access is available, even if that is earlier than emission, but do
   not make capture success an engine prerequisite.
2. **Reference readiness is a post-emission, pre-agentic prerequisite.** Run
   `check_reference_readiness.py` after the engine emits the bundle and before dispatching
   fidelity-building or fidelity-review work. It checks source expectations, emitted pages and
   attributable evidence at the requested grade. Findings or `CANNOT_ESTABLISH` do not permit
   blind dispatch, and do not mean the deterministic engine could not run. An accepted layout/text
   manual image can meet the default reference bar without meeting a validation-grade request.
   For self-contained packages, this is one prerequisite of final Phase-1 `START_READY`, not a
   substitute for its package, source, data-access and binding authorities. The
   [final package consumer](#final-package-start_ready-562-622) now consumes those authorities:
   ordinary reference `READY` or engine-earned `NOT_APPLICABLE` is not final package `START_READY`
   or permission to dispatch that package. For a package already admitted and edited in place, see
   [resuming package review](#resuming-package-review).
3. **Fidelity claims require comparison, not just readiness.** Claims are limited to the accepted
   evidence's capabilities and provider ceiling for each relevant page/state, plus the actual
   comparison and remaining validation obligations. Reference `READY`, even at validation grade,
   is input readiness: it is not completed visual/numeric comparison, `COMPLETE`, or sign-off.
   A manifest's presence, filename, capture exit 0, structural-only capture, successful conversion
   or binding, and a higher-resolution render cannot establish identity or promote evidence grade.
   Oracle default-state images remain layout/text-grade only, including copied/grouped renders.

Use the existing [provider ceilings and provenance rules](#provider-ceilings--and-the-one-walkable-route-to-validation-grade)
and [capture-provider instructions](reference-capture.md#providers--resolve-by-fitness-not-availability)
to establish what each record supports; neither the route name nor an object-kind flag replaces
those checks.

---

## Why it exists

A customer audit (SES) found a shipped `columnChart` that should have been a `lineChart`, stacking
five airlines' 95/92/88/97/90 % into one ~462 % bar. Their own conclusion is the argument:

> *"This was only catchable because a Tableau reference image for that page happens to exist. The
> same class of bug on 'Availability Summary by Tail' would be completely invisible — there is
> nothing to compare against."*

So wherever a capture gap exists, an equivalent fidelity bug is **structurally unfalsifiable**, not
merely unverified. The gate makes that gap visible up front, per page, with its grade.

## Three questions, in order

1. **Completeness** — does the emitted report have a page for every source object the engine's own
   rule says it should? A missing page is a *conversion* gap the agent must know about before it
   starts, not a fidelity gap discovered later.
2. **Evidence** — is there a usable reference render attributable to the declared source object,
   workbook and source-file revision? For manual evidence, that attribution is a human assertion,
   not independently proven image identity. `source_workbook_sha256` binds the separately declared
   source file at manifest creation; it does **not** prove that the screenshot depicts that workbook,
   object, revision or filter state.
3. **Grade** — `validation-grade`, `layout/text only`, or unknown?

## Exit codes

The 0/1/2/3 shape is `check_connection_fidelity.py:160-163`'s, adopted rather than invented. Its
comment at `:165` records issue #366 — *"'nothing to compare here' and 'this unit could not be
examined' printed identically, and nine unexamined workbooks read as a clean bill of health"* — which
is precisely the failure this gate exists to prevent.

| exit | status | meaning |
|---|---|---|
| 0 | `START_READY` | every supplied package passes the complete current-package conjunction below |
| 0 | `READY` / `NOT_APPLICABLE` | ordinary reference-only behavior; never a final package dispatch verdict |
| 1 | `FINDINGS` | an established role/identity, canonical data, reference or binding refusal |
| 2 | — | usage error (argparse). A missing path never produces a verdict |
| 3 | `CANNOT_ESTABLISH` | the expectation or the page mapping could not be derived, so the gate has no opinion — **do not read that as a pass** |

Findings outrank cannot-establish; every target's failed stage, codes and cannot-establish count
survive aggregation. Neither a later success nor a reference grade warning hides an earlier failure.

## Final package START_READY (#562, #622)

✅ For a **nonempty, explicitly supplied package-only cohort**, the public check is read-only:

```text
original package boundary -> current S1 bytes -> S2 roles/cohort/brief/provider
 -> exact package source -> canonical data access -> reference readiness
 -> fresh binding inspection of those same held packages -> START_READY
```

It consumes the existing no-follow classifier, S1/S2 issued handoffs,
`package_data_access.reconcile_package_data_access`, reference policy, and
`package_unit.bind_package(..., inspect=True, sanitize=False)`. It does not reparse a spec, select
a provider by name, rebind, sanitize, reseal, earn credentials, or write package bytes.
S2's internal `START_READY`, construction `ASSEMBLED`, and binding `BOUND` are necessary inputs,
not substitutes for this final verdict. Applicable folder binding must be current; genuine
binding `NOT_APPLICABLE` is earned by the inspector. Custom quoted folder parameters use the same
existing use-based selector as assembly and binding (#616).

The **current issued v2 brief** must match the package's exact unit and topology. Both
`numeric_obligation = "none"` and `"required"` are accepted Phase-1 metadata; neither value
establishes a numeric comparison or Phase-2 completion. Valid v1 retains the older producer/S2
policy behavior but cannot supply this final v2 contract. Missing, legacy, malformed, mismatched
or stale policy never becomes inferred permission.

After construction and the original data proof have succeeded, bind separately, then check:

```powershell
# Owned package, when local-folder binding applies:
python scripts\set_data_folder.py --package <absolute-package>
python scripts\check_reference_readiness.py <package>

# Shared model: construct each unit with its own brief; bind provider before consumer.
python scripts\set_data_folder.py --package <absolute-provider>
python scripts\set_data_folder.py --package <absolute-consumer> --provider-package <absolute-provider>
python scripts\check_reference_readiness.py <provider-package> <consumer-package>
```

Provider/consumer input order does not change selection. Exact S2 cohort ordinals, not display
names, associate each provider with its root. Every original requested occurrence remains in the
denominator. Other workbook consumers are never passed as binder providers. Plain relative package
paths are expanded lexically after original classification; aliases and `..` do not earn a new root.
Only the direct provider selected by the target's resolved, typed S2 ordinal is passed to its
inspector. Unrelated datasources remain in the full cohort's denominator and retain their own
findings, but cannot contaminate the selected pair or an owned model's inspection. Missing,
ambiguous, malformed or inconsistent selections refuse; names and filesystem siblings are never
fallbacks. S2 is also asked for the inspector's selected-provider/target cohort against the same
held bytes: it, not the consumer, contextualizes a provider inspected without its consuming workbook.

The inspector must return typed exit-0 `BOUND` or earned `NOT_APPLICABLE`. Its held roots, native
identities, manifest/member bytes, roles, policy and mapped provider choices must still match the
earlier observations. A missing/foreign association returns `package_root_binding_invalid`; changed
composition returns `package_changed_since_integrity_check`. An unknown/malformed authority result
returns `package_readiness_input_invalid`, never success. Binding exit 1 maps to findings; exit 3
or a returned interrupt/130 maps to cannot-establish, retaining the original binding exit/codes.

Package-only invocations emit **one JSON result on stdout** unless `--quiet`. Explicit `--json -`
emits one complete serialized JSON document plus newline and flushes, **even with `--quiet`**, for
package, ordinary and mixed invocations. Without `--json`, ordinary/mixed invocations retain human
rendering unless quiet. `package_readiness[]` names every target's ordinal, status,
failed stage and codes. `package_data_access[]` retains the strict stored projection and canonical
assessment separately; `package_binding[]` retains the fresh inspection. Reference `units[]`, page
rows, counts and grades remain subordinate evidence. Public package output redacts names/locations
to ordinal labels (`identities_redacted: true`), never raw source values, host paths or exceptions.
The public `scan()` library result has the same privacy projection. Private reference-policy helpers
retain the original attribution rows for comparison; they are not shareable diagnostic output.
Top-level target ordinals use caller order; the inspector's nested `provider_ordinals` use its
datasource-prefix/target vector, not caller positions. Associations are checked through exact roots.

**Compatibility break: file-valued `--json` is removed globally. Capture stdout instead.** Any value
other than literal `-` is usage exit 2 with fixed `readiness_json_file_output_removed: use --json -`,
before target classification, scanning or any output-path probe. The supplied value is never echoed;
this gate has no file publisher in package or ordinary mode.

Serialization, stdout write (including a short write), or flush failure returns exit 3 with a
best-effort fixed `readiness_output_unwritable` diagnostic on stderr, without fallback output or a
file write. Successfully emitted negative readiness still exits **1 for FINDINGS** or **3 for
CANNOT_ESTABLISH**; output success does not grant readiness. Successful START_READY/ordinary success
exits 0. KeyboardInterrupt propagates as an interrupt/130; partial stdout is possible.
Stdout is **not atomic or durable**, and partial/captured output is not permanent dispatch authority.
Process capture and shell redirection are the caller's operations, outside this gate's path-safety
contract: a shell may create or truncate its destination before the checker runs.
Ordinary-only invocations retain reference `READY`/`NOT_APPLICABLE`; mixed invocations check package
members fully but **never** receive aggregate `START_READY`. Empty input is usage.

**Ceilings are unchanged:** `BOUND` remains `UNVALIDATED`; explicit authorized model-only remains
`unvalidated/structural_only` and cannot supply a report. Stored `data_validated` is not a new full
model refresh. Reference readiness may remain layout/text grade. Preserve `limitations_encountered`
and each reference provider's ceiling. No COMPLETE, fidelity PASS, sign-off, deployment, portability,
transfer approval, anti-rollback history or permanent credential clearance is established.
Moving/sanitizing invalidates applicable binding: sanitize before transfer, bind at the recipient,
then rerun the final check. Existing no-follow/between-syscall race limits remain.

⚠️ **There is deliberately NO `--warn-only`.** Every sibling gate has one, and this gate had one until
round-1 review of PR #428 measured it returning exit **0** on a bundle whose own output said
*"CANNOT_ESTABLISH is NOT a pass"*. An entry gate that can be asked to say yes is not an entry gate,
and a dispatch decision reading that exit code would launch an agent to build blind — the exact
outcome this exists to prevent, delivered by a flag. Advisory consumers read `--json -`, whose `status`
always carries the true verdict.

### Hidden tooltip worksheets (#930)

Normal workbook package entry warns without prompting when the **only** gaps are emitted
worksheets explicitly marked `HiddenInViewMode` with no standalone reference. Another named
Tableau worksheet must reference each one by exact name in a `customized-tooltip` formatted-text
run (decoded `<Sheet name="Detail" …>`). At least one emitted visible page (visibility omitted or
`AlwaysVisible`) must have ready evidence. A missing page, a same-name rejected, refused or
conflicting capture, or any other blocker gets no exception. Ordinary scans and
`--require-validation-grade` remain unchanged. Fresh binding and the full cohort still have to pass.

The redacted page `warning` also appears in human output. The unit retains `FINDINGS` and the
worksheet remains `blind`, unscored and in the denominator (for example, **1/2**, not 2/2).
Carry the warning into the handoff as a limitation: neither the worksheet nor the tooltip
interaction is verified. Package `START_READY` does not certify fidelity or completion.

### Resuming package review

**First package dispatch requires current `START_READY` and process exit 0.** A later integrity
refusal still stands. To resume, the operator must know the original check returned both before
authoring for this same run, exact package roots, provider/consumer cohort, unit, v2 brief and
original seal. Never infer admission from run status, redacted JSON, a stored flag or a new
receipt. Unknown or different admission is a human stop.

This guidance applies **only** to `package_file_digest_mismatch` and/or `package_file_undeclared`
from intentional `fabric/` edits or retained repair evidence. Privately reconcile **every** path
and hash across the cohort against the preserved original seal, not just the possibly truncated
tamper listing. Check the owner's before/after hashes and replay records. Confirm protected inputs
(brief, source, data, references and other non-working files) are unchanged. **Stop for a human**
on any missing or unreadable file, damaged or changed manifest, unexplained change, altered
protected input or other failure. Do not rerun the engine, reseal or delete evidence.

Preserve any dirty Desktop session and stop for a human; do not reload, save or discard it.
Disk hashes do not establish live state. Once reconciled and all human stops resolved, record
the human's inspection approval and scope privately **outside the package**, tied to the original
admission and the exact current paths and hashes. Any further change voids that review; no tool
verifies intent or the note.

Hand the same work back to `@tableau-migrator` for independent `@pbi-migration-validator`
inspection, not a new entry check. Inspection neither grants `START_READY` nor establishes
receipt acceptance, numeric parity, `COMPLETE` or promotion. Completion checks the set of working
files, not why they changed: a new receipt or clean namespace does not show a human reconciled the
edits. Keep **new** replay and repair evidence in the private run outside the package from the
outset; any extra file in the package fails the exact namespace check. Never move or delete
existing in-package evidence, or reseal, just to pass. DAX and refresh rules are unchanged.

---

## Fail closed — the one design rule

`blind`, `unverifiable` and `insufficient-grade` are all distinct from `ready`. Only the
[hidden tooltip warning](#hidden-tooltip-worksheets-930) permits package entry with a blind row.

The mechanism is that **evidence failing the checks below cannot be matched**. `Evidence` is only
reachable through `Evidence.build()`, which returns either an accepted record or a `RejectedEvidence`
that can never be matched. These checks verify declared metadata and render-file integrity, not what
the image depicts. Round-1 review found three separate fail-open paths — a zero-byte render, an empty
`capabilities` list, and evidence attributed to the wrong workbook — precisely because validity was
re-checked at three call sites instead of being a construction precondition.

Rejections are counted and **printed**, so a capture that does not count says why rather than vanishing.

### What `Evidence.build()` requires, and why

| precondition | what it replaced |
|---|---|
| **A structurally complete render.** The whole PNG chunk stream is walked — every length and CRC verified, a 13-byte IHDR required, IDAT and IEND required. SVG parses `width`/`height` or `viewBox`; a PDF has no cheap dimension read, so it is accepted on a `%PDF-` header plus a size floor. Both edges must clear `MIN_RENDER_EDGE` (64 px). | `Path.is_file()` — a **zero-byte** PNG reached `READY` (round 1). Then a **24-byte blob** did, because the parse read only the signature, the `IHDR` marker and 8 dimension bytes; Pillow rejects the same bytes as `Truncated File Read` (round 2) |
| **A match against the producer's own recorded facts** — `sha256`, `bytes`, `dimensions`. A recorded hash is *required*: both producers always write one, so its absence means a manifest nothing can confirm. | Measured on the real bundle: zeroing every manifest hash and setting dimensions to `1x1` still returned `READY 3/3` with **zero rejected records**, so a captured image could be swapped wholesale. The integrity data needed to catch it was already recorded and simply unread |
| **A grade capped by `PROVIDER_CEILING`**, derived from what the producer can physically capture. A claim above the ceiling is a rejection; an unrecognised provider has an **empty** ceiling. | Grade came from the self-reported capability list alone, so an `embedded_thumbnail` record — a 192×192 worksheet render — claimed `validation_grade`, reached `READY` under `--require-validation-grade`, and **suppressed the ceiling warning** |
| **Declared workbook attribution**, carrying **both** LUID and name. Reference evidence matches the declared source file via `source_workbook_sha256`; oracle evidence uses a LUID when provenance is byte-confirmed, else the workbook name. | One synthetic `Overview` record made **two different** units report `2/2 READY`. Separately, a record carrying a LUID *discarded* its name, so removing source provenance made correctly-named records return `0/3 blind` |
| **Trusted provenance only.** A LUID counts only when the stamped input hash is this file **and** `origin.match == "sha256"`. | `stamp_tableau_provenance.py` writes `match: "name_only"` when local and server bytes differ and says figures **will not reproduce** — yet that LUID made oracle evidence ready. Repo provenance today: **26 `sha256`, 15 `name_only`, 6 unmatched**, so this is the common case |
| **Declared source-file revision.** A manifest whose `source_workbook_sha256` no longer matches the resolved source does not match that unit. | a **stale** capture is worse than a missing one, because it looks like evidence |

The 64 px floor is set below Tableau's 192×192 embedded thumbnails (`extract_twb_thumbnails.py`), which
are a genuine low-fidelity evidence route, so it rejects placeholders without rejecting real captures.

### Provider ceilings — and the one walkable route to validation grade

| provider | may claim | scope |
|---|---|---|
| `embedded_thumbnail` | `layout_grade` | worksheet — Tableau `<thumbnail>` blocks are per-worksheet renders |
| `public_playwright` | `layout_grade`, `text_readable` | dashboard — driven from the spec's dashboard list |
| `oracle_capture` | `layout_grade`, `text_readable` | PR #422's `view_type`; absent or `unknown` ⇒ cannot establish |
| `manual` | `layout_grade`, `text_readable`, **`validation_grade`** | whatever the manifest's `view_type` declares; unknown if it declares none |
| `server_rest` | *nothing* (not wired) | — |
| anything else | *nothing* | — |

⚠️ **`manual` is the only route to validation grade**, via `capture_tableau_reference.py
--manual-validation-grade`, which logs a warning naming what it did **not** verify. That route was
also *unwalkable* until round 2: `collect_manual` globs `tableau-*.png` and names each record from the
file stem, so every name carried a `tableau-` prefix and matched nothing. The prefix is stripped now,
so a file dropped as `tableau-<object>.png` resolves. The ceiling note in the output names each
provider's ceiling and this route, rather than merely saying validation grade is rare.
The manual flag is an attributable human assertion, not independent proof of the depicted workbook,
object, revision or filter state. Likewise, `source_workbook_sha256` binds the separately declared
source file at manifest creation, not the screenshot's contents.

⚠️ **Grade does NOT widen scope, and the route stayed unwalkable for a second reason until #519.**
Round 3 removed the grade⇒kind promotion (`reference_evidence.MANUAL_KIND_HINT`), so a `manual` record
satisfies a page only when the manifest entry *declares* `view_type`. Nothing wrote one: measured
2026-09-04, a correctly named, sha256-attributed, `--manual-validation-grade` screenshot still came
back `UNVERIFIABLE - name only; scope unknown cannot satisfy a dashboard page`, and the hint asking
for `view_type` named a field no flag could produce. `capture_tableau_reference.py` now DERIVES it
from `migration-spec.json` — the name join is `object_identity.normalize`'s (whitespace-collapsed,
casefolded, **never slugified**), a name claimed by two kinds is dropped rather than guessed, and
`--manual-object-type` explicitly declares **kind only**. It cannot repair an unrepresentable,
different or ambiguous object name; unsupported identity remains a gap, not a successful join.

### The page mapping must be readable

An unreadable `page.json` is a **problem, not a page** — the first version fell back to the containing
directory's name, so forcing every read to fail still produced three pages and `READY`.

⚠️ `pages.json` is **required**, and must declare a list `pageOrder`. The cross-check originally ran
only when `pageOrder` *happened to be* a list, so absent, unreadable, wrong-shaped JSON or a non-list
`pageOrder` all reported no problem and every discovered `page.json` was trusted — measured, failing
**only** the `pages.json` reads still produced `READY 3/3`.

### Ambiguity is a refusal, not a resolution

One defect recurred at three successive layers, each time one object's excuse covering another's:

| round | layer | fix |
|---|---|---|
| — | **routing** | `viz_fidelity[]` instead of `pbip_warnings[]`, whose reason strings drop the object name |
| 1 | **matching** | key on `(kind, name)`, not `name` — a *worksheet* warning was excusing a missing *dashboard* |
| 2 | **normalization** | `_norm` collapsed case and repeated whitespace, so `Ops  Summary` and `Ops Summary` — which take **different** engine page ids — shared one key |

Rather than adding a fourth key component, the join changed shape:

- **Drop explanations match EXACTLY.** Both sides are engine/source artifacts and byte-exact:
  `viz_fidelity[].worksheet` is the IR's own object name, and `SourceObject.name` comes from the same
  workbook XML. There is no normalization to do.
- **Evidence names may still normalize**, because external providers spell them in ways this repo does
  not control — but only when unambiguous. More than one candidate is `AMBIGUOUS`, reported as
  `unverifiable`, because picking one would be a guess.
- **A normalized collision among the EXPECTED objects is `CANNOT_ESTABLISH`**, since it is
  unresolvable by construction: one evidence record would match both.

`NOT_APPLICABLE` is **earned** from the engine's own `report.json` (the unit is listed under
`datasources[]`, not `workbooks[]`) — never inferred from "I found no pages", and never from "some
semantic model exists". Round-1 review measured both of those granting a clean exit to a workbook
whose report generation had **failed**.

---

## Why it does not reuse `check_unit.expected_pages()`

It cannot, three ways, all measured. (`check_unit.py` is owned by another change and is untouched.)

- Its docstring says *"dashboards only, never worksheets"* (`check_unit.py:572`), but the engine emits
  a page per dashboard **and** per orphan worksheet (`twb_to_pbir.py:14040`). On the Meridian workbook
  — 0 dashboards, 3 worksheets — it expects **0** where the engine correctly emitted **3**.
- It reads `migration-spec.json` (`:285`), which **does not exist in an engine bundle**, so it returns
  `None`.
- Its consumer is then circular: `check_oracle_coverage:925` does
  `expected_pages(target) or actual_pages(target)`, grading the output against itself, so a page the
  engine dropped cannot be counted as missing evidence.

This gate derives its own expectation from the source workbook and **never** falls back to what was
built. No expectation means `CANNOT_ESTABLISH`.

## Candidates are not emitted pages

"dashboards + orphan worksheets" names the *candidates*. `twb_to_pbir.py` deliberately drops a page in
three further cases, each with a recorded warning:

| engine site | condition | warning |
|---|---|---|
| `:14529` | a dashboard whose zones yield no supported visuals | `"no supported visuals on this dashboard"` |
| `:14558` | an orphan worksheet with `visual_type == VT_UNSUPPORTED` | `"unsupported visual type"` |
| `:14562` | an orphan worksheet whose query state is incomplete | `"… no usable field bindings (skipped)"` |

A gate that simply diffs candidates against emitted pages therefore raises a completeness finding on
every **correct** bundle — the false-positive direction, and how a gate gets muted and stops
protecting anything. So drops are split into `dropped_explained` and `dropped_unexplained`; both are
counted, only the second is a finding.

### An explanation must match the dropped object, in kind as well as name

`pbip_warnings[]` is **not** the explanation channel: `_warn("dashboard", name, "no supported visuals
on this dashboard")` yields a reason string that does not contain the dashboard's name
(`twb_to_pbir.py:6428-6430`), so matching it would let one dashboard's excuse cover every dropped
dashboard. The structured `viz_fidelity[]` rows carry the name.

⚠️ Name alone is still not enough — that is the same defect one level down, and round-1 review measured
it: a *worksheet* warning for `Ops` excused a genuinely missing *dashboard* named `Ops`, and the unit
went `READY`. Explanations are keyed by **`(kind, normalized name)`**. The kind is recoverable because
`migrate_estate.py:1201-1204` writes dashboard-scope warnings with `visual_type` set to the *scope*
string `"dashboard"`, while a real worksheet row carries an actual visual type.

---

## Identity, not name slug

`check_unit.py:265` matches on `_slug(view_name)`. In Tableau a dashboard routinely shares its name
with its principal worksheet, so a worksheet render satisfies a dashboard page — the **normal** case,
and live today: `capture_tableau_reference.py:199` files `embedded_thumbnail` records (worksheet
renders — *"dashboards are not thumbnailed per se"*) under the manifest's `dashboards` key.

Two independent defences:

**1. Page identity is cryptographic.** The engine names pages `_sanitize("page-" + dashboard)` or
`_sanitize("page-ws-" + worksheet)`, appending an md5 of the **full prefixed string**
(`twb_to_pbir.py:748-761`). Verified against a real 2.339.0 bundle:

| source object | as worksheet | as dashboard |
|---|---|---|
| `Revenue by Region` | `page-ws-Revenuebb7d27f78` | `page-RevenuebyRe2b117987` |

⚠️ **Strong, not collision-free.** Only 8 md5 hex digits are kept, so `Collision030344` and
`Collision079370` both yield `page-ws-Collisioc5d9dc9d` (verified). One physical page must never
satisfy two expected pages, so a duplicate page id among the expected objects is `CANNOT_ESTABLISH`.

**2. Evidence carries a scope** that must match the page's kind:

| provider | scope | why |
|---|---|---|
| `embedded_thumbnail` | worksheet | Tableau `<thumbnail>` blocks are per-worksheet renders |
| `public_playwright` | dashboard | driven from the spec's dashboard list (`capture_tableau_reference.py:135`) |
| `manual` | **unknown** | `_manual_capabilities` says the tool cannot know "even that it is a screenshot of this dashboard" |
| oracle capture | PR #422's `view_type` | absent or `unknown` ⇒ cannot establish, never either type |

An entry's explicit `view_type`/`object_type` overrides the provider inference, so a manifest enriched
by PR #422's view-type join is honoured with no code change here.

## The page mapping must be readable

An unreadable `page.json` is a **problem, not a page**. The first version fell back to the containing
directory's name, so round-1 review measured forcing every read to fail and still getting three pages
and `READY`. `pages.json.pageOrder` is cross-checked for the same reason: it is the report's own
statement of which pages exist, and a disagreement means the join cannot be trusted.

## Grade ceiling — stated, not implied

`validation_grade` is today reachable **only** via `capture_tableau_reference.py
--manual-validation-grade`; even a `reference/` capture records `"state": {}` with a live TODO to pin
parameter defaults, and an oracle capture is default-view-state with no `?vf_` filter pinning. So in
practice nearly everything is layout/text grade.

The ceiling note prints unless **every** evidenced page is validation-grade — one good capture must not
silence the warning for the rest (round-1 finding 7). `--require-validation-grade` opts into treating
anything less as a finding, and the bar lands on the **page**, so every count agrees.

---

## Package integrity, before any evidence is read (issue #562, slice S1)

A target that declares a package boundary — a regular, non-reparse `package-manifest.json` at its root
— is verified against **its own manifest** before `_collect_evidence`, before source resolution and
before any legacy or ancestor rescue path. The invariant is narrow and complete: the manifest is
strict readable JSON, and `contents.files` describes **exactly** every regular file in the package and
its SHA-256 bytes. Missing, malformed, duplicate-keyed, non-finite, unsafe or unassessable input is
non-clean; only exact namespace-and-hash equality is clean. Anything else is `CANNOT_ESTABLISH`,
**exit 3** — a package whose composition nobody can describe cannot attribute the renders inside it,
and source resolution must not be able to rescue it by finding an asset the manifest never accounted
for. The rules live in `scripts/package_filesystem.py`; its module docstring is the detail.

Three boundaries are deliberate:

- **The classifier already refused a damaged boundary** (`bundle_corpus.classify_target`), and this
  slice does not restate it. Two guards that can both answer "refuse" for the same target are one
  guard too many: whichever reason reaches the operator first is the one they act on, and the other
  rots. A missing marker still reports `package_marker_missing`, not an integrity code.
- **It judges bytes, not meaning.** Roles (`artifacts.*`), workbook identity/LUID, oracle semantics,
  verified source resolution (#558) and the post-dispatch working lifecycle are separate invariants
  with separate evidence. A package that omits a role, or whose `workbook_identity` contradicts its
  provenance, is S1-**clean** and is refused (or not) further along.
- **The manifest is unsigned and excludes itself**, so this proves internal consistency: it detects
  accidental damage, a partial copy, a confused composition and an edit made without re-packaging. It
  does **not** detect an adversary who rewrites a file and its manifest entry together — that needs an
  anchor outside the package, which this slice does not invent. A second residual is stated rather
  than papered over: between the `lstat` that proves an entry regular and the `open` that reads it,
  the entry can be replaced; closing that needs non-portable handle-level verification the threat
  model above does not require.

⚠️ **At entry, a package is byte-exact — including `fabric/**`.** That tree becomes legitimately
mutable once an agent has been dispatched (see [`migration-phases.md`](migration-phases.md) phase 2),
and reading that backwards into the entry gate would let every half-finished unit look pristine.

⚠️ **A key must be canonical on EVERY host, not merely legal on the one reading it.** Alongside the
traversal, separator and device rules, a declared key may not hold `<`, `>`, `:`, `"`, `|`, `?` or
`*`. POSIX accepts all seven in a filename, which is the reason rather than an argument against it: a
key holding one describes a package that cannot be unpacked on Windows at all, `?`/`*` make one
declaration match many files wherever they are expanded, `:` is a drive qualifier or an NTFS
alternate data stream, and `<`/`>`/`|`/`"` are how a path ends up interpreted rather than opened.
Ordinary package punctuation — brackets, parentheses, ampersands, commas, apostrophes, `%`, `#`, `@`
— stays usable, and a control asserts it does.

### The structured verdict: `package_integrity`

The JSON verdict carries a **list** of per-target blocks, always present, one for every target whose
package integrity was assessed — clean or not — each with the target's `ordinal`, the same safe
`unit` label the rest of the report prints, and the typed `findings`/`unassessable` rows (stable
codes, package-relative paths, and bare ordinals for an unsafe key). It is empty for an ordinary
target and for an unsafe root, so "not assessed" and "assessed and correct" are distinguishable
rather than sharing one absent key.

⚠️ The list shape is a **review correction, not a preference**. The first version wrote a single
block only on refusal, and `_merge_scans` starts from `dict(reports[0])`: scanning a clean target and
a damaged one in the same invocation inherited the clean field and dropped the damaged target's
evidence entirely, while the merged status stayed `CANNOT_ESTABLISH`. A verdict that is right with
its evidence missing is the quietest failure this gate has. Blocks are now concatenated with the
ordinal rewritten to the target's position, and both the single-target and merged shapes are
deterministic.

Direct tests are `tests/test_package_filesystem.py`; a mutation harness (retired in #830) proved
each anchor asserts the **named** guard rather than any fail-closed refusal — several mutations leave
the package non-clean for a different reason, which is exactly what a "not clean" assertion would
have missed.

---

## Required roles and cross-artifact identity (issue #562, slice S2)

Intact bytes are not a migration unit. A package can hash perfectly while declaring no source role,
carrying a Tableau LUID that contradicts its own provenance, shipping a render no record accounts
for, or naming a published datasource that no supplied package provides. So after S1 and **still
before any evidence is collected or any page derived**, every package the invocation names is
verified by `scripts/package_role_identity.py`.

It asks one question: does this package carry exactly the roles its **kind** and **topology** require,
and do the identity claims those roles make agree? Each role is `resolved`, an **earned**
`not_applicable`, or one of `missing` / `ambiguous` / `mismatch`. Only the first two pass.
Published dependencies additionally admit `cannot_establish`, which never passes and is **not**
a general role state.

**An earlier S1 observation is not a reusable clearance.** S2 re-runs the existing no-follow S1
verifier at its entry seam, even when the caller supplies `VerifiedPackage`. A changed, missing or
reparse-replaced package is a typed block, not a traceback. This is a fresh entry check, not a
transactional filesystem snapshot or a second revision/digest registry.
Both the declared spec and package-local `source-provenance.json` are read through the existing
`VerifiedPackage.read_verified_member` capability. S2 parses those held bytes, never reopens the
walked provenance path to select a provider, and cannot mix a replacement with an earlier seal.

**Identity JSON is strict at every read.** Duplicate keys, non-finite/overflowing numbers and
incorrect container/scalar types block. Invalid collection rows are not filtered away: every declared
published dependency keeps a result, including duplicate, malformed and identity-less rows.

The spec's `data_sources` field is **required and list-valued**. The spec schema permits an explicit
empty list for a no-source workbook; missing, null or wrongly typed collections instead block with
`published_dependency_invalid`. A datasource row is non-published only when its `published_datasource`
key is **absent**. An explicitly present null or malformed value keeps a blocking dependency result
with that same code, before reference assessment; it cannot silently become `owned_model`.

| topology | how it is decided | model role | evidence roles |
|---|---|---|---|
| `owned_model` | a workbook whose spec declares no published datasource | exactly 1 `.SemanticModel` | reference and/or oracle, at least one resolved |
| `standalone_datasource` | a datasource no cohort consumer depends on | exactly 1 `.SemanticModel` | earned `not_applicable` |
| `published_provider` | a datasource a cohort consumer resolves to | exactly 1 `.SemanticModel` | earned `not_applicable` |
| `published_consumer` | a workbook whose spec declares a published datasource | **0 owned models** — it reuses the provider's | reference and/or oracle |

Kind comes from the engine's own `report.json`, never from the filesystem: a datasource package may
legitimately emit a self-service `.Report`, and that does not make it a workbook.
Datasource handover/reference/oracle roles earn `not_applicable` only when both the declarations and
the walked file set establish absence. Inapplicable content that is present is `inapplicable_role_present`.

⚠️ **A role is a DECLARATION the bytes confirm, never a discovery.** Deleting `artifacts.asset` while
the file stays in `assets/` is `missing` — the file is not rediscovered by scanning the directory, by
reading the handover slice's `source_id`, or by matching a display name. That rediscovery is the
fail-open this slice closes: measured on the audited master, exactly that package returned `READY
4/4`, exit 0.

⚠️ **Identity is typed; diagnostic names never become provider authority.** The
source identity is the SHA-256 (S1-verified) plus the Tableau LUID. The SHA joins asset → provenance
row; the spec `file_name` must name the held asset. The LUID, when one exists, must agree across
provenance, the held asset's `<luid>_<name>` filename prefix and every oracle view. The provenance
`input.file` is a display label, not identity: compact-ID staging renames the asset (#865). The two
LUID namespaces are **typed**: a datasource LUID in a workbook's provenance is a category error, not
a spelling difference.

**Current acquired P, not a spec LUID, selects a published provider.** P is the exact optional
`origin.published_dependencies` block (`tableau-published-dependencies/v1`) on the single provenance
row matched to the held workbook SHA. Its source SHA and enclosing workbook-origin
LUID must agree; `source_match` is exactly `sha256`, `revision_same` or `unestablished`. Rows are
nonempty and strictly increasing by physical `source_ordinal`. `resolved` carries count 1 and one
canonical datasource LUID; `ambiguous` carries count >1 and no LUID; `cannot_establish` carries a
null count and no LUID. An unestablished source permits only cannot-establish rows. Unknown fields,
malformed types/cardinalities and contradictory source/workbook claims block.

The held migration spec still owns **topology, the occurrence denominator and exact published key**.
Every P row joins one spec occurrence by `source_ordinal` **and exact `published_key`**, with equal
counts. A spec LUID is optional corroboration only: if present on a resolved occurrence it must
equal the acquired datasource LUID. Missing/unestablished P cannot be rescued by spec LUIDs or keys;
P cannot invent a dependency absent from the spec. Repeated physical occurrences remain separate
results and may share one selected provider ordinal.

Only supplied **datasource** packages with that acquired LUID are candidates (canonical UUID hex
is case-insensitive). Zero candidates is `provider_missing`, or `provider_luid_contradiction` when
an exact-key provider carries a different LUID. Multiple LUID candidates are `provider_ambiguous`;
caller order never selects the first. The sole candidate must also carry the **exact** published
key: missing/different keys are `provider_key_contradiction`. `bound_datasource`, display names,
package names, folder stems, captions and key-only matches admit nothing.

⚠️ **A cohort, because a consumer cannot prove its provider alone.** The verifier takes the whole
invocation, so `check_reference_readiness.py <provider-package> <consumer-package>` — still one
operator command — is what closes a shared-datasource pair. A consumer supplied on its own is
BLOCKED: resolved P without a supplied provider is `provider_missing`; missing P is instead an
authority cannot-establish, not a reason to search siblings or ancestors.

Every provider must first pass its **own S2 roles**. A consumer then reads its walked
`definition.pbir` strictly, cross-checks `model_binding`, and compares the complete normalized
binding with that provider's **declared, resolved model role**. A matching directory basename or a
model discovered in a blocked provider is insufficient.

**Evidence paths cannot reopen discovery.** A reference image or oracle leg path must be canonical
POSIX relative to its evidence directory, and its resulting package-relative key must exactly name a
walked file under that role. Absolute paths, backslashes, dot segments, traversal, aliases and
missing files block. The renderer receives only the walk-produced `Path` with the assessed record;
package invocations do not reread evidence manifests or honor external `--reference`/`--oracle`
overrides. Ordinary bundle handling is unchanged.

**Earned limitations** do not convert a role state; they record why one is `not_applicable`:

- `local_source_no_server_luid` — a genuinely local `.twb`/`.tds`: provenance SHA matches the held
  bytes, the spec `file_name` names the held asset, and there is no server LUID to agree with;
- `brief_policy_not_parsed` — the brief is absent, plain Markdown or legacy identity-only
  frontmatter. No policy is inferred (not even `stop`); a missing brief also retains its blocking
  role. The producer emits `cannot_establish/projection-invalid`.

`package_unit.py --brief` accepts **exactly one selected unit**; package a batch with one invocation
and one brief per unit rather than broadcasting one identity. Unit/scope are checked before assembly.
The complete brief is checked with the existing host-location and credential containment functions,
and unsafe text is refused without copying, redacting or echoing it. Only the bytes that passed
validation are copied, preserving the source file and its original line endings.

The **single** brief TOML parser returns a frozen, runtime-only
`BriefPolicy(requested_scope, fallback_authorization, numeric_obligation=None)`. Existing two-argument
construction and valid v1 Phase-1 behavior are unchanged. `None` means **UNKNOWN numeric authority**,
not the explicit string `none`. A v1 policy header has exactly four string keys, with no extras or
duplicates:

```toml
+++
schema = "phase1-start-ready/v1"
unit = "Exact_Unit"
scope = "model_only"
fallback_authorization = "model_only_unvalidated"
+++
```

### Numeric-obligation authority

✅ Schema `phase1-start-ready/v2` extends that same strict contract to **exactly five string keys**:

```toml
+++
schema = "phase1-start-ready/v2"
unit = "Exact_Unit"
scope = "model_and_report"
fallback_authorization = "stop"
numeric_obligation = "none"
+++
```

`numeric_obligation` is exactly `none` or `required`: respectively, an explicit commission without
numeric comparison, or one that owes it. Neither value is a numeric result or a completion verdict.
V2 requires the numeric field; v1 cannot acquire it as an extra field. No legacy package is upgraded
automatically.

`unit` must match exactly; `scope` must match the S2 topology (`model_only` for a datasource,
`model_and_report` for an owned workbook, `report_only_shared_model` for a consumer).
`fallback_authorization` is exactly `stop` or `model_only_unvalidated`. Unknown keys/schema/enums,
wrong types and incomplete explicit policy refuse before packaging. Plain/legacy text is not policy.
The opening and closing lines must be exactly `+++`; LF and CRLF are accepted without changing
the shipped brief bytes. Prefixes, suffixes, whitespace, missing or additional boundary forms
return `brief_frontmatter_unparseable`, not inferred policy or a fallback to prose.
The existing `brief_identity()` wrapper uses this same parser, not a second implementation.

**Current package read:** `package_role_identity.read_current_brief_policy(root)` takes only the
package root, never a receipt/request scope label, supplied policy object or numeric override. It:

1. Establishes a safe no-follow boundary with `current_artifact_revision.tree_files`, including
   ancestor, reparse-point and portable-name checks, before opening package bytes.
2. Strictly parses the current `package-manifest.json` with `package_filesystem`'s existing JSON and
   declaration utilities; duplicate JSON keys, unsafe/aliased declarations and malformed digests
   refuse. The brief role must name exactly the walked `migration-brief.md`.
3. Compares the held brief bytes with that role's existing `contents.files` digest, then passes those
   same UTF-8 bytes through `parse_brief_policy`.
4. Cross-checks against the manifest's unit/kind and the **current, declared** `migration-spec.json`
   topology, using S2's existing dependency/topology rule, not a folder name or reviewer label.

It returns `(None, policy)` only for a valid current v2 `none` or `required`; otherwise it returns a
fixed refusal code and no policy. A valid v1 retains its Phase-1 fallback behavior, but this numeric
reader returns `brief_numeric_obligation_unknown`. Identity-only, legacy and plain prose also have
UNKNOWN numeric scope; absent, undeclared, malformed, mismatched or stale brief authority refuses.
**None of those conditions can supply numeric `none`.**

The read is deliberately **not** fresh whole-package S1 readiness: it rehashes the immutable brief,
not unrelated model/report/spec working bytes. Their legitimate edits can stale the packaging
baseline without changing the commissioned brief. The consuming checker must bind this read to its
checked current working snapshot and re-establish it when that snapshot is checked again. A new
working revision does not repair a changed brief's stale manifest digest. Phase-2 tools never rewrite
brief/manifest policy to downgrade `required`; a commissioned rescope returns to Phase-1 packaging.

The new numeric member is included in S2's existing scalar authority comparison: an issued policy
cannot change through reconstruction, mutation or grafting fresh S1 into stale S2. No additional
authority registry is involved. The unsigned brief/manifest prove no customer/producer authenticity,
latest-ever history or anti-rollback property; replacing both authorities and a caller's external
snapshot token is outside that claim. The no-follow utilities retain their documented non-adversarial
between-syscall race limit. ❌ This slice introduces no receipt, numeric evidence or COMPLETE consumer.

### Remaining S2 handoffs

S2 also retains the successful dependency's **input-cohort `provider_ordinal`**, never serialized.
Results stay in input order, including blocked roots; bind them with the supplied roots by position,
not `unit`. Two distinct providers can legitimately have the same unit name. The opaque
`provider_reference(unit)` in the data projection is a privacy token, **not** a unique root identifier.

The public gate stops at **`role_identity` before source, data-access, reference or binding helpers**:

| S2 condition | Public verdict / exit | Stable reason |
|---|---|---|
| Spec-declared consumer with no P | `CANNOT_ESTABLISH / 3` | `published_dependency_authority_missing` |
| Valid P cannot-establish row or unestablished source | `CANNOT_ESTABLISH / 3` | `published_dependency_authority_unestablished` |
| Ambiguous P | `FINDINGS / 1` | `published_dependency_authority_ambiguous` |
| Malformed P or disagreement with source/workbook/spec | `FINDINGS / 1` | `published_dependency_authority_invalid` / `published_dependency_authority_contradiction` |
| Missing, ambiguous, foreign, blocked, model-less or misbound provider | `FINDINGS / 1` | Existing named provider finding |

**Any established S2 defect outranks a coexisting cannot-establish.** Neither verdict permits
dispatch. Model-only fallback cannot authorize missing/unestablished P, and an authorized model-only
provider still cannot serve a report-only consumer.

**Legacy published consumers must be reacquired/repackaged with current authority.** Reading a
legacy file does not grant readiness. Do not stamp a guessed LUID or rename a provider to repair it.
Owned workbooks and standalone datasources with no published consumer occurrences do not need P.
Carriage alone, successful construction and internal S2 readiness are not final START_READY: the
brief, source, canonical data access, reference and fresh binding conjunction above still applies.
`revision_same` establishes the association only; it upgrades no reference grade or data validation.

The JSON verdict carries `role_identity`: the same list-of-blocks shape as `package_integrity`, one
per assessed package, each with the target `ordinal`, the safe `unit` label, the per-role states, the
source identity, the resolved dependencies and the stable blocker codes. It returns **no source
`Path`** and performs no source search. Its internal result retains the fresh, root-bound S1
observation and exposes `source_handoff()` for the next slice, without reopening anything.

Direct tests are `tests/test_package_role_identity.py`, which asserts a named **role and state** for
every control rather than a bare "not clean"; the producer half is in `tests/test_package_unit.py`
and `tests/test_package_unit_gates.py`. The correction controls are in
the S2 review reproductions section of `tests/test_package_role_identity.py`, in
`tests/test_package_unit_reproductions.py` and
`tests/test_check_reference_readiness.py`, including both `[clean, blocked]` and `[blocked, clean]`
target orders and the exact structured S2 finding.

### Package data-access producer (#562)

Every newly published package declares `artifacts.data_access = "data-access.json"` and hashes
its final UTF-8/LF bytes in `contents.files`. Assembly writes a strict non-accepted provisional file,
seals and snapshots the candidate, runs real S1/S2, calls only `package_data_access.assess_data_access`,
and validates the nine-field projection with `parse_data_access` and the zero-drop shipment allowlist.
The snapshot holds the exact namespace/digests and assessment facts; every `data_sources.shipped`
role must exist. Resealing extends that held map, never baselines arbitrary new bytes. Only the exact
producer-generated projection, `handover.md`, `README.md` and manifest may change. Final S1 **and S2**
run over those final bytes and the same provider cohort before the path-budget/edit-safe swap.
Provider projection bytes are held and parsed once before S2, bound to the provider's root and
declared digest. Changed provider bytes/root or final provider ordinal/policy drift refuse rather
than silently selecting a new baseline.

⚠️ Production is **not** the final START_READY check. Construction success, internal S2
`START_READY`, and reference `READY` alone do not authorize Phase-2 dispatch or prove source access.
Handover, README and packaging output expose the actual closed data state.
`construction_status = "ASSEMBLED"` means only
that a diagnostic package directory was constructed; `has_engine_working_copy` and `self_contained`
remain separate limitations. Stored `dispatch_readiness.status = "NOT_EVALUATED"` remains unchanged
even after the read-only final consumer returns `START_READY`.

See [package data-access projection](#package-data-access-projection) for fields, provider and
scope limits. S1 stays byte authority, not a semantic interpreter of `artifacts.data_access`.

#### Package data-access projection

The strict nine fields are `schema`, `state`, `source_keys`, `provider_unit`, `provider_state`,
`validation`, `effective_scope`, `max_phase2_claim`, `codes`. They carry closed values and opaque
references, never endpoints, source/provider names, credentials, host paths or audit text. This
privacy boundary concerns the projection, not the existing source/spec/model content.
`source_keys` contains sorted canonical `source-key:<16-hex>` identities. `provider_unit` is an
opaque `provider-ref:v1:sha256:<64-hex>` token from `provider_reference(exact_unit)`, not a path or name.

The producer's read-only `assess_data_access` uses the packaged spec, brief policy and the held
localizer's `result["data_sources"]`. Its `gate_root` argument and the packaging `--gate-root` option
remain for caller compatibility only: they confer no credential, ledger or filesystem authority.
Staged spec generation still uses the pure parser/schema validator in a bounded subprocess.
Incomplete local bytes, unclassifiable source facts or absent policy never default to success.

A published-only consumer inherits only the published assessment of **one exact S2-selected,
S1/S2-clean direct provider**, supplied through `--provider-package` or published earlier in the
same invocation. Provider keys, validation and ceiling are preserved. No re-assessment from the
consumer's root, recursion or published-plus-direct aggregation is allowed. Every consumer row
must remain a complete scalar `sqlproxy` reference with valid published dependency; malformed,
mixed or nested direct connections cannot disappear from the denominator.
`authorized_model_only` comes from the brief's `fallback_authorization = "model_only_unvalidated"`
and `model_only` scope, remains unvalidated/structural-only, and cannot serve a report consumer.
An owned workbook is never silently downgraded.

`package_unit.py` production/binding, `check_reference_readiness.py` and `check_unit.py` use
`package_data_access`; `package_role_identity.py` carries its issued source/projection facts.
`parse_data_access` retains strict parsing of stored legacy states/codes.
`reconcile_package_data_access` checks only the issued/parsed assessment, canonical source facts,
brief scope/fallback and exact selected provider. Read-only readers never acquire gate/ledger
authority, reclassify a source to earn proof, or write a projection. START_READY additionally checks
current package/reference/binding evidence; it does not refresh the model or strengthen the stored
state. `BOUND` remains `UNVALIDATED`.

#### Data-access states

The projection schema stays `phase1-data-access/v1`. The producer no longer reads the gate's audit
trail or probe ledger, so no new package earns `live_data_ok` or a human-authorize code.

| state | validation / ceiling | codes | meaning |
|---|---|---|---|
| `local_import_ready` | `validated` / `data_validated` | `all-flat-file`, `package-self-contained` | all sources are local and shipped |
| `snapshot_ready` | `unvalidated` / `structural_only` | `embedded-snapshot` | one owned Hyper-only workbook, one attributable CSV; frozen local review only, no provider inheritance or upstream refresh proof |
| `live_unproven` | `unvalidated` / `data_validated` | `live-unproven` | live direct source, local bytes complete; START_READY, but no data proof yet |
| `authorized_model_only` | `unvalidated` / `structural_only` | `brief-model-only` (legacy: plus `human-authorize`) | brief `fallback_authorization = "model_only_unvalidated"` with `model_only` scope |
| `provider_inherited` | the provider's | `provider-exact` | consumer of one exact provider, including a `live_unproven` provider |
| `live_data_ok` | `validated` / `data_validated` | `probe-data-ok`, `probe-cleared` | **legacy only**: stored documents still parse and reconcile |
| `blocked` / `cannot_establish` | `not_established` / `none` | refusal code | not dispatchable |

⚠️ `live_unproven` is never validated by itself. `check_unit.py` grants `current-source-data` PASS
(`current_data_proved_by_evidence`) only when the same completion run's `data-evidence` row is PASS:
full refresh, persist and named canaries with rows > 0. Without it the row is `NOT_CHECKED` and the
run cannot be COMPLETE.

## Package-local source return (issue #558)

✅ After no-follow classification, S1 exact bytes and S2 cohort role/identity acceptance,
`scripts/package_source.py` projects **only** the declared asset role. The input carries S2's own
root, exact lexical root identity, unit, kind, **raw** package-relative POSIX spelling and SHA-256.
S1's pure cross-host path grammar validates that spelling before a `PurePosixPath` can normalize it.
Device names (including superscript COM/LPT aliases), dot/empty segments, repeated separators,
controls, trailing dot/space, and nonportable punctuation are refused, not repaired. Ready handoffs
require exact runtime field types; codes are a unique `tuple[str, ...]` of stable identifiers in
first-seen order. The projector performs no discovery,
JSON/provenance/handover parsing, filename matching, hashing, existence checks, registry lookup,
`resolve()` or ancestor traversal. It joins the verified relative role lexically to the bound root.

`check_reference_readiness.py` is the sole production consumer. It projects the source **before**
source parsing, report discovery or reference/oracle grading. Earlier refusals prevent those helpers
from running: S1 retains `CANNOT_ESTABLISH` and its stable codes; S2 returns the authority
cannot-establish or established role/provider finding described above. A missing or internally inconsistent ready handoff is
`source_handoff_invalid`, never a reason to search for another file.

Root binding uses the **case-sensitive lexical identity of the original classified target** through
S1, fresh S2, the complete result map and the source handoff. Windows `Path` equality never binds
authority results. Duplicate or case-colliding targets, duplicate/missing/extra results, or any exact
root-spelling mismatch yield `package_root_binding_invalid` before downstream reads. A mismatched
precheck cannot trigger a fresh search. Case folding detects target collisions only; it never selects
another package's result. Boundary and filesystem verification retain their own filesystem semantics.

The S2 result also carries the revision status derived from its already-read provenance by the
existing `reference_evidence.revision_status` function. Reference assessment therefore keeps its
existing revision rules without rehashing the source or reopening provenance to build `UnitIdentity`.
This is not a new evidence grade or a final `START_READY` aggregation.

- A workbook returns its own `.twb`/`.twbx`; redacting diagnostic `handover.workbook.source_id`
  cannot erase that source.
- A datasource returns its own `.tds`/`.tdsx` **before** reference coverage earns
  `NOT_APPLICABLE` from the engine classification.
- A provider/consumer invocation returns **two local sources**: the provider datasource and the
  consumer workbook. A shared Power BI model never substitutes the provider's Tableau source for
  the consumer's page expectations.
- JSON adds `package_source`, one ordinal-addressed result per projected package. Both this block
  and `units[].source` expose only the package-relative role, never the bound absolute source path.

**`--source` is only for ordinary non-package targets.** If any original target is a package or
damaged/package-shaped, the CLI refuses with
`--source is supported only for ordinary non-package targets`, before inspecting the supplied
source. A mixed ordinary/package invocation is refused too. Ordinary explicit-source and ancestor
compatibility remain unchanged.

Direct controls: `tests/test_package_source.py` arms forbidden I/O/search/JSON/hash/registry helpers
and pins all four source extensions and refusal states. `tests/test_package_source_binding.py`
isolates exact-root maps and guards, result bijections, both target orders and malformed handoffs.
`tests/test_check_reference_readiness.py`
pins the historical page denominator, provider/consumer ownership, CLI refusal order, earlier-gate
stops and ordinary compatibility.

---

## Tests and mutation proof

- `scripts/reference_evidence.py` — the evidence layer, split out because it answers a different
  question from the gate: not "is this bundle ready" but "is this a picture I may believe, and of
  what".
- `tests/test_check_reference_readiness.py` — one test per review finding, each naming its round and
  number, and each paired with a **discriminating twin** so "correctly refused" cannot be confused
  with "broken".
- The reference-readiness mutation harness (retired in #830) added an *expected verdict* per
  mutation, so it was a gate rather than a report.

⚠️ **Every mutation named its ANCHOR, and that was the point of the harness.** It originally ran each
mutation against the whole test file under `-x` and credited whichever test failed first, so two
unrelated mutations were both credited to `test_colliding_page_ids_cannot_be_attributed` simply
because it ran early — and the harness would have stayed green if their real anchors regressed while
an unrelated test failed first. Each entry now declares the node that must **CATCH** it run alone,
plus control nodes that must **SURVIVE** it run alone. 37 mutations, 73 anchor/control checks.

⚠️ Fixture rules, each because a review measured the fixtures themselves encoding the defect:

- renders are **real, parseable images** (the first version used an 8-byte PNG signature and asserted
  readiness);
- evidence **carries workbook identity** (without it, one record satisfied two units);
- evidence **carries the producer's recorded `sha256`/`bytes`/`dimensions`** (without them, a fixture
  could not notice that a swapped image still counted);
- the positive grade test uses the **producer's real shape** — it previously used `embedded_thumbnail`
  + `validation_grade`, an impossible combination, so it encoded the self-promotion bug as expected
  behaviour.
