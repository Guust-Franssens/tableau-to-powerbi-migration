# The three-phase migration pipeline

Where everything lives, what moves between the locations, and which gate guards each hop.

Read this when you are picking up a migration and need to know *where to find what*. The
command-by-command procedure — flags, timings, exit codes, failure playbook — is
[`docs/operator-runbook.md`](operator-runbook.md); this document explains the **shape** that runbook
walks through.

The pipeline has three locations, and the direction is one-way:

```
   TABLEAU SITE  /  .twb .twbx .tds .tdsx
            │
            │  PHASE 1 — collect and convert  (deterministic; scripts only)
            ▼
   _runs/<NNN>-<slug>/
       assessment/   what exists, what is used, migration ORDER
       assets/       the downloaded workbooks and datasources
       bundle/       the engine's conversion output
       oracle/       Tableau's OWN renders and numbers
       packages/     ┐
       deliverables/ ├─ see phase 2 and the "not a stage" note below
       scratch/      ┘
            │
            │  PHASE 2 — package for the agent  (scripts/package_unit.py)
            ▼
   _runs/<NNN>-<slug>/packages/<Unit>/
       one diagnostic folder per migration unit; BOTH gates accept it with NO flags
            │            bind separately when applicable, then:
            │            entry gate: check_reference_readiness.py   (START_READY / nonzero)
            │            exit  gate: check_unit.py                  (is this unit done?)
            │
            │  PHASE 3 — ship   (scripts/promote_unit.py, #458/#462) — FROM the package,
            │                      which is the canonical edit location (#460, settled)
            ▼
   migrations/{workbooks,datasources}/<slug>/fabric/
       the deliverable a customer opens in Power BI Desktop
```

Everything under `_runs/` is gitignored by construction — `.gitignore:162` is a root-anchored `/_*`
— so phases 1 and 2 never risk a commit. Phase 3 is the only location where committing is possible,
which is also why it is the one with a privacy footgun (see below).

⚠️ **Gitignored is not the same as disposable.** A run directory holds the agent's editable working
copy *and* the evidence trail behind every verdict. Only `scratch/` is disposable — `work_dirs.py`
calls it "the only subdir a future `--prune` may ever delete". A whole run becomes safe to delete
only **after** its units have been promoted to phase 3 and that promotion has been verified.

Measured figures below come from **one real cold run** against a 48-workbook Tableau Cloud site,
`_runs/408-…`, 2026-09-03. They are *our* reference estate, not a customer's — never quote them as a
customer's numbers.

---

## Phase 1 — collect and convert

One numbered run directory per pipeline run, allocated by
[`scripts/work_dirs.py`](../scripts/work_dirs.py) (`allocate_run`). **The number is the identity**
— never renamed, never reused, because generated bundle output embeds absolute self-paths. The slug
is decoration for human navigation; nothing may parse it back into a display name (two projects can
legitimately hold same-named workbooks — issue #234, rule 2).

⚠️ **"Per pipeline run" means per *invocation*, not per workbook.** Run 408 below is **one** run
covering a 48-workbook site; its per-workbook units live inside that run's `bundle/pbip/`, never in
48 sibling run directories. `unit_key` names what the run is *about* (a site, a project, or a single
workbook when that is genuinely the whole job) — it is not a promise that each workbook gets a run.
A customer's agent read `work_dirs.py`, inferred one-run-per-workbook, and renumbered **14** run
directories in the resulting reorg, breaking the absolute self-paths inside each one (issue #470).

⚠️ **Renaming an existing run is destructive, and it is now detectable.** `allocate_run` records both
the directory name and the absolute path it allocated, and `python scripts/work_dirs.py --verify`
reports each run as `intact` (exit 0 — recorded name *and* recorded path both still match), `moved`
(exit 1 — renamed or renumbered since allocation, naming both directories) or `unverifiable`
(exit 3 — the question cannot be answered from the evidence). **`unverifiable` is not a pass.**

⚠️ **`--verify` is a GATE, so it never silently drops what it cannot assess.** It rests on one
invariant, implemented in one discovery function and one classification function: **every child
directory of an existing `_runs/` root is a candidate run, any candidate whose identity cannot be
positively established from its own evidence is `unverifiable`, and `intact` is only ever returned
on positive proof.** Five shapes land there, and every one of them used to exit 0:

| shape | what it printed before |
|---|---|
| `run.json` missing, empty, truncated, malformed, locked, or valid JSON that is not an object | `0 run(s): 0 intact, 0 moved, 0 unverifiable`, exit 0 — a half-written run, exactly what an allocation interrupted between `mkdir` and the manifest write leaves behind |
| the directory renamed out of the `<NNN>-` pattern **and** its manifest deleted; or the `_runs/` root itself unreadable | `(no run directories found)`, exit 0 — discovery filtered on the *current* name and turned an `OSError` on the root into an empty list, while the tree was still on disk |
| `run` contradicts the `<NNN>-<slug>` directory it sits in (`2`, or `10**100`, inside `001-acme`) | `1 intact`, exit 0 — only the *type* of `run` was checked, never its agreement with the directory. The number **is** the identity, so a manifest claiming a different one is contradictory evidence |
| `allocated_abs_path` recorded as a **relative** path | `1 intact`, exit 0 — it was completed against the *verifier's* current directory, so the verdict depended on where the operator was standing |
| recorded name matches but the recorded absolute path does not | see below |

⚠️ **A run that is where it was allocated but at a different absolute path is `unverifiable`, not
`intact`.** A basename is unchanged by a run-only move *and* by a copy, so the name alone cannot
answer "still there": moving `source/_runs/001-acme` to `moved/_runs/001-acme` reported `INTACT`,
exit 0. Whether the whole checkout moved (legitimate) or this one run was moved or copied
(corruption) cannot be told apart from a single run's evidence — and **both** break the absolute
self-paths embedded under `bundle/`, so neither is reported as healthy. Note that a clone and a
fresh `git worktree` carry no runs at all (`_runs/` is git-ignored: `git check-ignore -v --
_runs/001-acme/run.json` → `.gitignore:162:/_*`), so this is not a fresh-clone false alarm.

`CANONICAL_SUBDIRS` (`scripts/work_dirs.py:72`) is the single source of truth for the layout:

| subdir | produced by | contents | measured on run 408 |
|---|---|---|---|
| `assessment/` | `run_engine_survey.py`, then `assess_estate.py` | what exists on the site, what is actually **used**, migration **order**, `estate.db`, `report.md`, `estate_survey.json` | 48 workbooks, 0 listing errors, 11 required published datasources |
| `assets/` | `harvest_estate_assets.py` | the downloads under `assets/assets/`, plus an estate-wide `parse-sweep.md`/`.json` | 67 assets (48 workbooks + 19 published datasources); **0 parse failures on either tier** |
| `bundle/` | `run_estate.py` (wraps the deterministic engine) | `pbip/`, `reports/`, `semantic_models/`, `handover/`, `data/` | 62 `pbip/` units, 48 report baselines, **18** model baselines, 46 handover slices |
| `oracle/` | `capture_tableau_oracle.py` | Tableau's OWN renders and numbers, keyed by **view LUID** | 360 views (60 dashboards / 300 worksheets), 288 captured complete |
| `packages/` | `package_unit.py` | phase 2 — see below | |
| `deliverables/` | *nothing yet* | a safety convention, not a stage — see below | not created until first use (issue #481) |
| `scratch/` | whoever needs it | disposable, run-owned; the only subdir a future `--prune` may ever delete | |

✅ Verified 2026-09-03 by direct measurement of `_runs/408-…` (`oracle-manifest.json` `view_count` /
`view_types`; `assets/parse-sweep.md`; `assessment/estate_survey.json` `summary`; directory counts
under `bundle/`).

⚠️ **`assessment/estate_survey.json` counts *required* datasources (11), `assets/` counts *harvested*
ones (19).** They answer different questions — "which published datasources does a workbook depend
on" versus "what did we download" — so a mismatch between them is not a defect.

### Two things about `bundle/` that mislead people

**1. `reports/` is the pristine engine baseline / model-unbound pass and must never be edited; `pbip/` is the model-bound engine working pass and the source lineage used for packaging.**
There is **no `out/` level** — a bundle is `{pbip,reports,semantic_models,handover,data}`. Per
`AGENTS.md`'s shared-conventions Custody bullet, agents edit `pbip/`
before packaging, but `reports/` stays pristine so the engine-gap
Delta remains attributable. Once a phase-2 package exists, `<package>/fabric/` is the canonical edit
and ship tree, and phase 3 promotes it via `scripts/promote_unit.py` into
`migrations/{workbooks,datasources}/<slug>/fabric/` (#460, settled; phase 3 below). The actual
agent-edited and shipped bytes live in the package and the promoted destination, not in a potentially
stale bundle copy. `shipped_tree_divergence` is disclosure, not fidelity proof: a report can
legitimately diverge from the baseline and still be broken in the shipped visual, so the validator
must inspect the package or promoted destination and treat divergence as a finding. Compare the
baseline/working pair with `git diff --no-index --stat`, never PowerShell's `diff` (which is an
alias for `Compare-Object` and compares the two path *strings*).

**2. `semantic_models/` is NOT a per-workbook guarantee.** ✅ Measured on run 408: **18 model
baselines for 62 `pbip/` units**. That tree is keyed by *model*, not by workbook, and is emitted for
models not owned by a single workbook (published/shared datasources). A missing counterpart must be
reported as **BASELINE UNAVAILABLE** — never as a clean or no-change diff. The miss is silent:
`git diff --no-index` exits **1** both for *"could not access"* and for *"they differ"*, so an absent
baseline reads as "large diff, do not re-run" (issue #274, #359).

---

## Phase 2 — package for the agent

[`scripts/package_unit.py`](../scripts/package_unit.py) (issues #446 / #451) assembles **one
diagnostic folder per migration unit that both gates accept with NO flags.** Source, imported rows,
engine output, handover and reference evidence are conditional; the manifest names every omission.

That "no flags" property is the entire point. Before it, the three things an agent needs lived in
four naming schemes across two trees — the engine keys `pbip/`, `reports/` and `handover/` by
sanitized workbook name, the oracle keys renders and numbers by bare view LUID in a flat tree
*outside* the bundle, and the source asset is a LUID-prefixed filename in a third place. So both
gates needed `--source`/`--oracle` paths that **cannot be derived from the unit path**, and getting
one wrong reads as *"this unit is broken"* rather than *"you did not tell me where the workbook
is"*.

Per-unit layout (authoritative list: `package_unit.py`'s module docstring):

```
<out>/<Unit>/
    migration-spec.json          parse_tableau.py; check_unit.py's expected page set (#443)
    migration-brief.md           the dispatcher's brief, COPIED in (--brief). Bytes only: the
                                 external path is never recorded (#562 S2)
    data-access.json             strict, declared S1-covered projection; blocked/cannot states ship too;
                                 a live source ships as live_unproven (proof owed at COMPLETE)
    report.json                  the engine's own classification, SCOPED to this unit
    source-provenance.json       SCOPED; the only trusted route to a workbook/datasource LUID
    engine-output-receipt.json   what built this, so version drift stays checkable
    assets/<luid>_<Name>.twb(x)  the source, under the name resolve_source() already looks for
    assets/<luid>_<Name>.tds(x)  a DATASOURCE unit's source - complete since #562 S2
    fabric/<Name>.Report/        the engine WORKING COPY (a copytree of pbip/), never the baseline
    fabric/<Model>.SemanticModel/
    handover/<Unit>.json         the engine's per-workbook slice, plus this packager's scope stamp
    handover.md                  flat, one finding per line, emptied visuals FIRST
    oracle/
        oracle-manifest.json     THIS unit's views only, paths rewritten
        dashboard/{images,data}/<Object>.<ext>
        worksheet/{images,data}/<Object>.<ext>
        unknown/{images,data}/<Object>.<ext>
    package-manifest.json        what was assembled, and every omission with its reason
    README.md
```

⚠️ **A DATASOURCE package is source-complete too, and was not before (#562 S2).** A datasource unit
has no handover slice, and the harvester writes `<luid>_<name>.tdsx` while the engine strips exactly
that prefix to derive the unit name — so the asset never resolved, and every datasource package
shipped `artifacts.asset: null`, no `migration-spec.json` and an empty provenance `inputs` list at
exit 0. It now carries its `.tds`/`.tdsx`, its parsed spec, and exactly one SHA-matching provenance
row carrying the **datasource** LUID (a different namespace from a workbook LUID, never mixed). A
local `.tds` with no LUID prefix keeps its row and earns `not_applicable` for the server LUID.
Resolution retains the unique selecting `input_manifest.json` row with its no-follow walked source
path. That exact row's basename, staged path and declared digest are checked; duplicate matching rows
or several existing candidates refuse rather than choosing the first, unless the row names the
staged file, carries a digest and every candidate has identical bytes (the retained original beside
its staged copy); the digest check then proves the staged bytes.

⚠️ **The brief is COPIED, never referenced.** The dispatcher's `migration-brief.md` lives outside the
package and is git-ignored, so a stateless agent handed only the package could not read the one
document saying what the migration is for. Recording its path instead would disclose a host location
and prove no availability, so `--brief` copies the bytes under a fixed role name. A package written
without one is blocked by the entry gate.
One `--brief` requires exactly one selected unit; run packaging once per unit with its own brief.
Typed unit/scope and the whole brief's host-location/credential containment are checked before
assembly. Unsafe text is refused, not redacted or echoed, and the copy uses the exact validated bytes.
The `phase1-start-ready/v1` policy header requires exactly `schema`, `unit`, `scope`,
`fallback_authorization`, all strings. Its Phase-1 behavior is unchanged; it has **UNKNOWN numeric
authority**, never an inferred `none`. The `phase1-start-ready/v2` header requires exactly those four
string keys **plus** `numeric_obligation`, whose only values are `none` and `required`. Both versions
require exact unit/topology scope and fallback `stop` or `model_only_unvalidated`. Duplicate boundaries
or keys, malformed TOML, unknown keys/schema/values, wrong types and identity/scope mismatches refuse;
invalid explicit policy never falls back to prose. Legacy/plain/missing policy still yields
`brief_policy_not_parsed` and a non-accepted `data-access.json`. No package is automatically upgraded.

✅ **Numeric-scope authority is package-bound, not a reviewer label.**
`package_role_identity.read_current_brief_policy(root)` uses the existing no-follow working-tree
walk, strictly reads the current manifest, and requires `artifacts.migration_brief` to declare exactly
`migration-brief.md`. Its held bytes must match the existing `contents.files` digest and pass the
same brief parser against the package's current unit/kind and declared spec topology. The reader
returns a v2 policy or a fixed refusal with no policy; v1/legacy/plain/absent or malformed authority
cannot become `none`. Its numeric value also participates in S2's existing issued-state comparison,
so reconstruction or mutation cannot change an issued handoff's scope.

This is **not a fresh whole-package S1 check**: legitimate model/report working edits do not make an
unchanged brief stale merely because their packaging-time digests changed. Changing the brief alone
does fail its independent digest check. Consumers must separately bind this current read to their
checked package snapshot; no receipt, numeric result or COMPLETE predicate is introduced here.
The unsigned brief/manifest do not authenticate the customer's agreement. Full v1/v2 examples and
limits: [the brief contract](reference-readiness.md#numeric-obligation-authority).

**Data-access producer (#562):** selected datasource units publish first, then workbooks, sorted
within each phase; the requested denominator and every outcome bucket are unchanged. Providers are
only successfully published datasource packages from this invocation or repeatable explicit
`--provider-package <exact-root>` inputs. There is no output/sibling scan, stale failed-provider
reuse, recursive inheritance or post-publication cohort rewrite. Separate provider/consumer commands
each need their own brief; this does not introduce bulk brief support. A live direct source needs no
probe or ledger evidence to publish: it projects `live_unproven` (`unvalidated`, ceiling
`data_validated`), and its real-data proof is the COMPLETE run's `data-evidence` row.

`--gate-root <original-bundle-or-spec-dir-or-spec-file>` binds the existing audit authority exactly.
Without it, the default is `load_bundle(bundle).migration_dir`, **not** the run parent or package.
Neither runtime gate/provider paths nor audit contents are shipped. The nine-field projection is
declared and hashed after final rendering; its accepted state does not imply a new full-PBIP refresh.
Authorized model-only is limited to a model-only datasource, authentic same-root authorization and
explicit fallback policy. No owned-workbook scope downgrade or published-plus-direct aggregate is
invented; a report cannot inherit an authorized-unvalidated model-only provider.

✅ **Final Phase-1 START_READY is a separate read-only check.** Packaging exit 0 still means
construction (`ASSEMBLED`), not dispatch. Bind applicable folder parameters, then run
`check_reference_readiness.py` on the complete current package/provider cohort. It consumes the
issued **v2** brief and canonical data result, preserves reference policy, and freshly inspects
binding before returning `START_READY / 0`. Both numeric-obligation values remain metadata here;
v1's earlier producer/S2 behavior does not establish this final v2 contract. No gate is cleared,
and `BOUND` remains `UNVALIDATED`. The command does not rewrite stored `NOT_EVALUATED`.

⚠️ **The oracle kind directories are SINGULAR on purpose** — `dashboard/`, `worksheet/`, `unknown/`
are `object_identity`'s `KIND_*` values *verbatim*, never a pluralised copy. `unknown/` is carried
but **marked** (`UNTYPED_RENDER`), never filed as either kind, because `view_type` is the only type
discriminator and its resolver is non-fatal by design.

⚠️ **Attribution is fail-closed and by LUID only.** A render that cannot be tied to a workbook by
`workbook_luid` is omitted with its reason recorded, never copied in because it was in the same
capture. A display name is not an identity (#450).

❌ **`fabric/` here is a `shutil.copytree` of `<bundle>/pbip/<unit>/` (`scripts/package_unit.py:847`),
not a link — so edits made here do NOT appear in the bundle, and vice versa.** ✅ **Which one is
authoritative is SETTLED (#460): once a package exists, `<package>/fabric/` is canonical.** Two
pieces of code enforce it rather than merely documenting it — `promote_unit.py` ships FROM the
package (*"Promoting FROM the package is settled (#460)"*, `scripts/promote_unit.py:60`), and
`package_unit.py` refuses to repackage over a package that carries edits, checking the digest twice
and again under the swap. The shared-conventions Custody bullet (edit only the working tree you were handed) governs the window **before**
packaging; after it, work in the package. See phase 3 below for the promotion mechanics.

### Where `packages/` goes, and the package-boundary marker

```powershell
python scripts\package_unit.py --bundle _runs\<NNN>-<slug>\bundle `
    --unit <Unit> --brief <unit-specific-v2-brief> `
    --out _runs\<NNN>-<slug>\packages `
    --json _runs\<NNN>-<slug>\packages\packaging.json
# After original data proof and construction, bind separately when applicable:
python scripts\set_data_folder.py --package <absolute-package>
# Final Phase-1 decision, stdout only (include provider roots for shared models):
python scripts\check_reference_readiness.py _runs\<NNN>-<slug>\packages\<Unit> --json -
# Diagnostic work:
python scripts\check_unit.py                _runs\<NNN>-<slug>\packages\<Unit>
# Final v3/v4 current snapshot, then identical-token promotion:
python scripts\check_unit.py <package> --scope all --receipt-sha256 <caller-held-final-sha256>
python scripts\promote_unit.py --package <package> --slug <slug> --receipt-sha256 <caller-held-final-sha256>
# Optional v4 human acceptance, stored outside the package:
python scripts\check_unit.py <package> --scope all --receipt-sha256 <H> --approval-record <approval.json>
python scripts\promote_unit.py --package <package> --slug <slug> --receipt-sha256 <H> --approval-record <approval.json>
```

`--out` directly targets `_runs/<NNN>-<slug>/packages` (flat layout, creating `packages/<Unit>/`).
Optional nested batch folders (`packages/<batch>/<Unit>/`) remain supported for compatibility.

Constructed packages carry `package-manifest.json` (`bundle_corpus.is_self_contained`), which
marks the package boundary and stops the ancestor walk in both gates
(`check_reference_readiness.py` and `check_unit.py`). The package matches only its own scoped oracle
evidence and never borrows omitted renders or double-matches against run-root captures at
`_runs/<NNN>-<slug>/oracle/`. An incomplete or failed package lacking `package-manifest.json` fails
closed.

⚠️ **The boundary is classified before anything is followed** (`bundle_corpus.classify_target`,
issue #562). Placement is decided **lexically** — `packages/<Unit>` and `packages/<batch>/<Unit>` —
and the marker is typed with a no-follow `lstat`, so a marker that is a symlink, junction, directory
or special file is a **damaged** package, never an ordinary bundle, and never a reason to walk
upward. The **entry gate** refuses a damaged boundary with `CANNOT_ESTABLISH` (exit 3) before it
resolves the root or discovers any source or evidence — in both its library entry (`scan`) and its
CLI (`main`), which classifies before its own `is_dir`/`is_file` pre-checks.

⚠️ **Pass the real path, not an alias.** A supplied target that is itself a directory symlink or
NTFS junction is refused the same way: following it would decide the boundary about a directory you
never named. This is deliberate and fails **closed** — including for an ordinary, unpackaged bundle
reached through an alias.

✅ **The EXIT gate's `run_all` and CLI now share that ordering.** `check_unit.py` classifies the
**original** caller-supplied target — in `run_all`, from its own argument, with no injectable
`classification` parameter — before `_unit_dir()` (which `resolve()`s, and therefore follows), before
any `is_dir`/`is_file`/`rglob`, and before oracle/reference discovery, the manifest read or the
ancestor walk. A damaged or unsafe boundary gets the gate's existing `NOT_CHECKED` verdict (**exit
2** — the gate forms no opinion, which is not a pass), reading nothing through the alias and printing
only the classifier's stable code, its generic detail and a **constant** target label: never the
supplied path, never its final component (a unit folder is routinely the customer's name), never the
link destination or a raw exception. The CLI classifies before its own `is_dir` pre-check and
deliberately does **not** hand that verdict on — `run_all` re-asks about the same path, because a
boundary verdict a caller can supply is one a caller can supply for a *different* path.

✅ **The DIRECT per-check helpers now carry the same ordering.** `load_exemptions`,
`page_expectation`, `check_page_parity`, `check_oracle_coverage` and `_oracle_capture_oracles` each
classify **their own argument as their first operation** — before `_unit_dir`, before
`shipping_reports` (which `page_expectation` reached *ahead of* `_unit_dir`, measured), before any
`resolve`/`is_file`/`is_dir`/`exists`/`rglob` or read, and before an **explicit** oracle directory is
loaded (an explicit `--oracle` bypasses `_unit_dir` entirely, so `_unit_dir` could never have been
the boundary). Each catches independently and returns its **existing** non-clean shape — `path: None`
exemptions, `assessable: False`, `NOT_CHECKED` parity, not-assessable oracle coverage — while
`_oracle_capture_oracles` raises a path-free typed refusal that `tests/estate_page_gate_digest.py`,
the one production caller of this surface, catches at its tool boundary and reports as its existing
`EXIT_UNMEASURABLE` (**exit 3**) with a constant message. There is no `classification`, clearance or
context parameter anywhere on that surface: a verdict a caller can hand in is one a caller can hand
in for a *different* path. Safe targets keep byte-identical results and the committed estate digest
is unchanged.

⚠️ **Limited closure, stated rather than implied.** This covers exactly the production
direct-helper surface: **1 consumer, 5 entry functions, 6 call sites**. Other target-bearing helpers
with no production caller — `inspect_brownfield`, `expected_pages`, `page_drop_explanations`,
`actual_pages`, `check_occlusion`, and the internal `run_all` components — are **not** hardened
standalone library APIs. Do not read this as "every function in `check_unit.py` is safe to call with
an arbitrary path"; making it so is a different consumer class and a separate API-hardening issue.

⚠️ Boundary **ordering** is one of three checks the ENTRY gate now performs before it reads any
evidence, and only `check_reference_readiness.py` performs the other two: it verifies that a
package's `package-manifest.json` still describes exactly the bytes on disk (#562 S1, exit 3 when it
does not) and that the package carries every role its kind and topology require with agreeing
identities (#562 S2, exit 1 when it does not) — see
[`docs/reference-readiness.md`](reference-readiness.md). Phase-2 `check_unit.py` instead binds current
working bytes to caller H and the original W handoff; it never rehashes mutable files against S1.
The final entry consumer also checks the current v2 brief, package-local source,
canonical data access and fresh binding, without reimplementing those authorities.

### The two gates

The entry check is **post-emission, before agentic fidelity work**, not before engine conversion.
Use the authoritative [conversion, dispatch, and fidelity boundaries](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries)
for the transition. The order is **ASSEMBLED → applicable binding → START_READY → agentic work**;
none of these input checks establishes Phase-2 COMPLETE or changes the later promotion lifecycle.

| gate | question | verdicts |
|---|---|---|
| [`check_reference_readiness.py`](../scripts/check_reference_readiness.py) — the **ENTRY** gate | are all current package/cohort inputs internally consistent, with adequate reference evidence and current binding? | package-only `START_READY / 0`; ordinary reference `READY`/`NOT_APPLICABLE` unchanged; 1 findings / 3 `CANNOT_ESTABLISH`. Neither 1 nor 3 is a pass |
| [`check_unit.py`](../scripts/check_unit.py) — the **EXIT** gate | are all obligations satisfied for the exact caller-pinned current package? | sole COMPLETE/0: `--scope all --receipt-sha256 H`; v4 may additionally take an artifact-bound `--approval-record` outside the package; tokenless all-scope nonzero; layer scopes never COMPLETE |

H is supplied by the caller, exactly lowercase ASCII 64 hex with no prefix — never discovered from
history, environment or a promotion record. An optional v4 approval record is human-owned, outside
the package, and bound to the exact package revision and unit; it can approve only explicitly listed
open findings. It is not a receipt edit or a waiver for missing evidence. The initial COMPLETE class
is one owned/import workbook model/report/PBIP, literal final-v3/v4 all-pages sign-off, current strict v2 brief, exact
namespace, canonical data access, positive A1 canaries/cache readback, AI and validation-grade
whole-page/every-visual passes. **Live data proof is the `data-evidence` row:** a live source packaged
as `live_unproven` (no probe or ledger proof) earns `current-source-data` PASS only when the same
completion run's `data-evidence` row is PASS (full refresh, persist, named canaries with rows > 0);
otherwise it stays `NOT_CHECKED` and the run is never COMPLETE. Stored legacy `live_data_ok` keeps
its meaning. Unsupported/shared/report-free classes remain non-success.
Numeric `none` waives **only** comparison; raw missing counts survive. Required/unknown numeric
authority remains `CANNOT_ESTABLISH(NUMERIC)`, never warning-only COMPLETE. The exact
[disclosures, precedence and limits](../scripts/README.md#phase-2-complete--one-caller-pinned-current-snapshot-check)
are authoritative: current snapshot only, not original commissioning, producer authentication,
latest-ever history, native qualification, durable persistence or receiving-machine proof.

A **blind** page means an equivalent fidelity bug there is *structurally unfalsifiable*, not merely
unverified. Detail: [`docs/reference-readiness.md`](reference-readiness.md).

⚠️ An oracle capture is **layout/text grade only** — default view state, no `?vf_` filter pinning —
regardless of render leg. Record that ceiling in `limitations_encountered`; a visual PASS signed off
on oracle imagery alone is overstated (issue #194).

---

## Phase 3 — ship

The deliverable lands in `migrations/workbooks/<slug>/fabric/` (a workbook's report + model) or
`migrations/datasources/<ds-slug>/fabric/` (a shared/published datasource's model).

✅ **The current phase 2 → phase 3 path is `scripts/promote_unit.py`**. It is the package-canonical
ship step and is the current path for promotion. Manual copy remains only as a clearly labelled
fallback/reference for understanding the mechanics or for a hand-checked promotion when the tool is
not available.

Checked promotion forwards identical caller H to the public all-scope checker and retains its
result/disclosures; the promotion record's H is linkage, never a later credential. `--force` and H
conflict before side effects. Force alone cannot confer COMPLETE or deployment eligibility; existing
non-forceable shipment guards remain, and the exact successful forced-shipment warning is:
**PROMOTED unchecked; Phase-2 COMPLETE was not established.**

The copy is still a high-risk hop for one evidenced reason: `definition.pbir`'s `byPath` can stop
resolving after the move, and the validator must inspect the shipped PBIP rather than assume the
earlier engine pass is the shipped truth.

### WHERE you promote from — settled (#460): the package

✅ **The package's `fabric/` is canonical once phase 2 has run.** Two pieces of code enforce it, so
this is not a documentation preference:

| what enforces it | how |
|---|---|
| [`scripts/promote_unit.py:60`](../scripts/promote_unit.py) | *"Promoting FROM the package is settled (#460)"* — `--package` is the only source it takes; `--bundle` produces a drift REPORT and never a promotion source |
| [`scripts/package_unit.py`](../scripts/package_unit.py) | refuses to repackage over a package that carries edits (`PackageEditsRefused`), checking the digest before assembly **and again under the swap** — the package is the tree it protects |
| [`scripts/check_migration_progress.py`](../scripts/check_migration_progress.py) | `--tamper` and progress mode both scan the packages beside the bundle; an edited canonical package is `PACKAGE_DRIFT` (exit 1), never `CLEAN` |

`AGENTS.md`'s shared-conventions Custody bullet (edit only the working tree you were handed) governs the window **before** packaging — there is
no package yet to edit. After phase 2 the package is where the work goes, and `pbip/` is left as the
engine's own copy.

The package's `fabric/` is still a **`shutil.copytree`** of `<bundle>/pbip/<unit>/`
(`scripts/package_unit.py:847`), not a link, so an edit in one is invisible in the other. ✅ Proven by
sentinel edit during review of this document: after editing inside the package,
`PACKAGE_EDIT_EXISTS=True` / `BUNDLE_EDIT_EXISTS=False`. ✅ Corroborated here — immediately after
packaging the two trees are byte-identical (`git diff --no-index` exit 0, no output), so they can
only diverge by someone editing one of them. Promoting from `<bundle>/pbip/` therefore ships
**unchanged engine output and loses every agent-authored TMDL/PBIR change, silently** — which is what
the rule above exists to prevent, not a live ambiguity.

**Verify anyway, before and after.** A settled rule tells you where the work *should* be; only a diff
tells you where it *is*, and a unit migrated before the rule was settled may have been edited in the
bundle:

```powershell
# BEFORE promoting — has anyone edited the tree we are NOT promoting from?
git diff --no-index --stat <bundle>\reports\<WB>.Report <bundle>\pbip\<WB>\<WB>.Report
git diff --no-index --stat <bundle>\pbip\<WB> <run>\packages\<Unit>\fabric

# AFTER promoting, model per workbook — ONE comparison
git diff --no-index --stat <run>\packages\<Unit>\fabric migrations\workbooks\<slug>\fabric

# AFTER promoting, shared datasource — TWO comparisons, because the halves split up
git diff --no-index --stat <source>\<Name>.Report        migrations\workbooks\<slug>\fabric\<Name>.Report
git diff --no-index --stat <source>\<Name>.SemanticModel migrations\datasources\<ds-slug>\fabric\<Name>.SemanticModel
```

⚠️ **`--stat` proves DIVERGENCE ONLY; it cannot establish provenance.** Exit 0 with no output means
the two are still identical, so the choice does not matter yet — measured on a fresh package. A
non-empty result means they have diverged, **and nothing more**. In particular the **insertion count
does not identify the edited side**: ✅ measured, a deletion-only edit *inside the package* reports
`1 file changed, 9 deletions(-)` — no extra insertions on the edited side at all; a replacement
yields equal insertions and deletions; and both trees may have been edited. To establish which side
is authoritative, use the **full diff** (drop `--stat`), the `_build/generated-edit-declarations/`
records where they exist,
`check_migration_progress.py --tamper` (which now names an edited package by file), and your own
knowledge of where the agent was told to work. **If a diff says the BUNDLE was edited after
packaging, stop and do not promote** — that work is not in the canonical tree and promoting would
drop it.

⚠️ **Never use the whole-tree form on a shared datasource — it calls a correct promotion wrong.**
✅ Measured on a correctly split promotion: source-unit vs workbook destination exits **1**
(`20 files changed, 1272 deletions(-)`) *precisely because the model correctly landed under
`migrations/datasources/`*, while the report half and the model half each exit **0**. The whole-tree
form is right only for the model-per-workbook case (measured: exit **0**).

⚠️ Require a real stat line, not just the exit code — `git diff --no-index` exits **1** both when
trees differ and when a path is wrong. And on Windows use `git diff`, never bare `diff`: that is a
PowerShell alias for `Compare-Object` and compares the two path *strings*.

### The `byPath` mechanics (still correct, and still necessary)

🟢 Verified 2026-08-11. These apply whichever source location you promote from.

**Model per workbook — plain copy, but copy the CONTENTS.** The promoted unit folder already holds
`<Name>.Report/` and `<Name>.SemanticModel/` as **siblings**, with `"path": "../<Name>.SemanticModel"`,
and the delivery folder has the identical shape. So copy the *contents* of that folder, not the folder
itself — it is named for the **workbook**, the model inside for the **datasource**, so copying the
folder nests them wrongly.

**Shared/published datasource — the reference MUST be rewritten, and the two halves SPLIT UP.**
⚠️ The report and model do **not** both stay under the workbook's own `fabric/`: the model lands
**once** in `migrations/datasources/<ds-slug>/fabric/` and is shared, while each downstream report
goes to its own `migrations/workbooks/<slug>/fabric/`. They are no longer siblings, so
`definition.pbir` becomes:

```
"../../../../datasources/<ds-slug>/fabric/<Name>.SemanticModel"
```

— four levels up from inside `<Name>.Report/`. **Verify it resolves on disk after writing it.**

⚠️ **A wrong `byPath` opens as a report with NO MODEL, and `powerbi-report-author validate` returns
`errorCount: 0` for it** — it checks reference *shape*, not *target*. So this failure mode is
invisible to the validator you would reach for.

⚠️ **Never ship `<bundle>/reports/` itself.** It is a reference-only baseline: `reports/` holds only
`*.Report` folders, so the `byPath` beside it has no model to point at, and its exact (unresolvable)
value is engine-version dependent.

⚠️ **A shipped deliverable can be structurally present and functionally EMPTY.** Assert the shipped
`<Name>.Report/definition/pages/` enumerates real pages *with visuals* and the shipped
`<Name>.SemanticModel/definition/tables/` holds real tables. A folder count is not a content check,
and verifying a fix in one location proves nothing about `migrations/**/fabric/`.

### What is actually tracked in git here

⚠️ **Phase 3 artifacts are NOT blanket-gitignored** — this is a common misreading, and it is the
reason the privacy rules exist. ✅ Measured 2026-09-03 with `git check-ignore -v`:

| path | status |
|---|---|
| `migrations/workbooks/<slug>/fabric/<Name>.Report/**` | **trackable** (no ignore rule matches) |
| `migrations/workbooks/<slug>/reference/**` | ignored (`.gitignore:82`) |
| `migrations/workbooks/<slug>/data/**` | ignored (`**/data/`) |
| `migrations/workbooks/<slug>/source/*.twbx` | ignored (`**/source/*.twbx`) |
| `migrations/workbooks/<slug>/migration-brief.md` | ignored (`**/migration-brief.md`) |
| `migrations/{workbooks,datasources}/<prefix>-<slug>/**` for `customer-`, `workshop-`, `engagement-` | ignored (`.gitignore:46-51`) |

So a customer migration is kept out of this public repo by **prefixing the slug**
(`customer-<name>`), not by any rule on `fabric/`. Today exactly **3** files are tracked under
`migrations/` — the three `README.md` navigation files — because no public-safe migration has been
committed there yet.

---

## `packages/` versus `deliverables/` — one is a stage, one is not

✅ **Fixed in issue #481: `deliverables/` is no longer created eagerly.** It used to be — of nine
directories under `_runs/` measured 2026-09-03, the three allocated through `work_dirs.py` each had
an always-empty `deliverables/`, and no script in `scripts/` wrote to it (the only `scripts/`
matches for the word were prose in `check_migration_progress.py` and `run_estate.py`). An
always-empty, prominently-named folder in every run reads to an operator as "something failed" or
"something is missing".

The convention itself is still real (issue #322: an operator-facing `connections.json`/`.md`
naming real customer servers once landed unprefixed at the **repo root**, one `git add -A` away
from being committed to this public repository — `deliverables/` is the designated landing zone
that `.gitignore`'s root-anchored `/_*` covers by construction). What changed is *when* the folder
comes into being: `RunPaths.deliverables` now creates it **lazily, on first access**, instead of
`allocate_run` creating it up front for every run whether or not anything ever writes there. An
absent folder in a run that never used it says nothing; an empty one made a false claim.

⚠️ **This fixes the always-empty folder, not the underlying "no writer" gap.** Nothing in
`scripts/` writes to `run.deliverables` today — see the Known gaps table below.

| | `packages/` | `deliverables/` |
|---|---|---|
| consumer | the **agent** (machine-read) | a **human / the customer** |
| produced by | `package_unit.py` | by hand, or a one-off script |
| granularity | one folder per unit | whole-run, ad hoc |
| a pipeline stage? | **yes** | **no** |
| created | eagerly, at allocation | **lazily, on first access** (issue #481) |

⚠️ **"Deliverable" unfortunately means two different things in this repo**: this run-local
`deliverables/` subdirectory (an operator's ad-hoc output, never git) and phase 3's
`migrations/**/fabric/` (the customer's actual Power BI deliverable, which *is* trackable). Renaming
the subdirectory — to something like `operator-output/` — is worth considering; it has no current
user, so the rename is cheap today and gets more expensive the moment one appears.

---

## Known gaps

| # | gap | status |
|---|---|---|
| 1 | The `byPath` rewrite at phase 2 → phase 3 is a place a wrong reference validates clean | ✅ tooled by `promote_unit.py` (#458, #462), which rewrites and then proves the target resolves ON DISK |
| 2 | Two documented edit locations — `<bundle>/pbip/` and `<package>/fabric/` — that are physical copies | ✅ **settled (#460): the package is canonical once phase 2 has run.** `promote_unit.py` ships from it, `package_unit.py` refuses to repackage over its edits, and `check_migration_progress.py --tamper` reports an edited package as `PACKAGE_DRIFT` rather than `CLEAN` |
| 3 | `semantic_models/` baselines exist for only 18 of 62 units on the reference run, so model churn cannot be measured for the rest | ❌ report as **BASELINE UNAVAILABLE** (#274, #359) |
| 4 | `deliverables/` is a convention with no writer, and its name collides with phase 3's meaning | ⚠️ partially addressed (#481) — the always-empty eager folder is fixed (now created lazily, on first access); it still has **no production writer** and the name collision with phase 3's "deliverable" is unchanged, both still open |
| 5 | Phase 1 stages still default to their own `_assessment*/` / `_oracle*/` / `_bundle*/` paths rather than the `_runs/` layout | ⚠️ deliberate scope limit of issue #234; migrating them is follow-up |
| 6 | Oracle evidence is layout/text grade only; validation grade requires a render you captured yourself | ⚠️ provider limit, not an oversight (#194) |

## See also

- [`docs/operator-runbook.md`](operator-runbook.md) — the command-by-command procedure, timings, exit
  codes and failure playbook.
- [`docs/reference-readiness.md`](reference-readiness.md) — the entry gate in detail.
- [`docs/reference-capture.md`](reference-capture.md) — how Tableau reference evidence is captured
  and graded.
- [`AGENTS.md`](../AGENTS.md) — the dispatcher's intake, the engine-source rule, and the canonical
  work layout this document expands on.
