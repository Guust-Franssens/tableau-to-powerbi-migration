# Reference-image capture architecture

How the pipeline obtains a **rendered image of the original Tableau dashboard**, and how that image
flows to the two agents that need it. This design is the consensus of a two-model review
(Claude opus-4.8 + GPT-5.6-sol) of an earlier "just Playwright-scrape the public URL" approach; the
sections below mark what is **✅ implemented**, **⚠️ partial**, or **❌ specified-only** so the
enterprise story stays honest.

## Why this exists (the two consumers)

`migration-spec.json` captures *structure* (worksheets, encodings, dashboard zones, theme hexes, mark
types) but **not appearance**. A picture of the source is needed by **two** stages, for two different
reasons:

1. **`pbi-report-builder` — to mimic.** Its workflow compares a positional wireframe skeleton against
   the whole-dashboard reference *before binding any fields*, and picks slicer/parameter defaults to
   match the source state. Without the image it builds the layout blind.
2. **`pbi-migration-validator` — as independent ground truth.** It grades fidelity figure-by-figure.
   Its independence comes from **not seeing the builder's reasoning**, *not* from being blind to the
   original — so both agents consuming the same original is correct.

### The core reframe

The reference is **not "an image the pipeline fetches."** It is a **versioned, provenance- and
state-stamped evidence artifact with one producer and two read-only consumers.** Nearly every problem
below dissolves once it is modelled that way.

## The reference bundle

A migration's reference lives at `migrations/workbooks/<slug>/reference/` (git-ignored — see *Governance*) and is
described by a `manifest.json` so consumers never treat a 200px thumbnail and a full-res Server render
as interchangeable ground truth.

```jsonc
// migrations/workbooks/<slug>/reference/manifest.json   (⚠️ schema implemented; some fields still TODO)
{
  "captured_at": "2026-07-19T20:43:01Z",
  "source_workbook_sha256": "…",          // declared source-file bytes at manifest creation, not image identity
  "dashboards": [
    {
      "name": "Price of Prosperity",
      "states": [
        {
          "state_slug": "default",
          "state": { "Year": 2020, "Region": "All" },   // filters/params pinned at capture (⚠️)
          "image": "Price of Prosperity/default.png",
          "provider": "public_playwright",
          "capabilities": ["layout_grade", "text_readable"],  // NOT validation_grade for public scrape
          "dimensions": { "w": 1600, "h": 2986, "dpr": 2 },
          "sha256": "…",
          "numeric_oracle": null            // optional CSV/crosstab captured at the SAME state
        }
      ]
    }
  ]
}
```

`source_workbook_sha256` binds the separately declared source file at manifest creation. It does
**not** prove that the screenshot depicts that workbook, object, revision or filter state. For
manual evidence, that attribution is a declared, attributable human assertion, not independently
proven image identity.

- **Capability flags, not a fidelity rank.** A provider advertises what its output is fit *for*:
  `layout_grade`, `text_readable`, `state_reproducible`, `revision_bound`, `validation_grade`. The
  validator refuses to sign off visual fidelity against anything lacking `validation_grade`.

⚠️ **A user-dropped screenshot is NOT `validation_grade` by default** — pass
`--manual-validation-grade` to assert it. Until 2026-08-18 the `manual` provider hardcoded
`validation_grade`, so any PNG left in `reference/` silently claimed the tier the validator signs off
on, with nothing verifying resolution, filter-state pinning, or even that the image came from the
handed-over workbook rather than a newer published revision. It failed **open**: the provider with
the weakest provenance claimed the strongest guarantee, by default, with no operator action and no
log line — and it outranked a live Tableau Server REST render, which is honestly graded layout+text
because `capture_tableau_oracle.py --images` captures the view's **default state** with no `?vf_`
pinning. Reported from a real estate run; the flag keeps the legitimate case (a human who did capture
full-resolution, state-pinned renders) while making the claim explicit and attributable.
- **Immutable + hashed.** The producer writes each image + its SHA-256; **neither consumer may
  regenerate, crop, or annotate it** (a builder-curated original silently destroys validator
  independence). Per-worksheet crops, if needed, are produced by the producer, not the builder.

### The oracle capture is FLAT, and grouping it is a separate step

`scripts/capture_tableau_oracle.py` does **not** write into the bundle above. It writes every view of
every workbook flat into `_oracle/images/<view>__<luid8>.png` and `_oracle/data/`, with the workbook
association living only in `oracle-manifest.json` (`workbook_luid` / `workbook_name` per view).

**That is deliberate and is not changing.** A LUID-keyed flat layout survives a workbook or view
rename; a folder-per-workbook layout is coupled to a name and silently splits a capture in two when
someone renames the workbook upstream. The flat capture stays the authoritative artifact.

⚠️ **Capture a whole batch in ONE invocation — `oracle-manifest.json` is rewritten wholesale per run,
never appended.** A second invocation into the same `--out` replaces the manifest, so a
workbook-at-a-time loop silently ends up with a manifest describing only the last workbook while the
image and data files from every earlier run are still on disk. That is the worst shape: the artifacts
look complete and the index says otherwise.

`--workbook` is `action="append"` and documented *"(repeatable)"* (`capture_tableau_oracle.py:469`),
so the fix needs no new CLI surface — pass one flag per workbook and capture the set in a single run:

```
python scripts/capture_tableau_oracle.py --out _oracle --images \
    --workbook "Sales Overview" --workbook "Ops Detail" --workbook "Exec Summary"
```

Capture and recovery read all visible view and workbook pages before exporting. Capture applies
`--workbook-id` and `--workbook` filters first, then `--limit` in server order. A limit does not
reduce inventory requests. Each listing's first page must report a valid `totalAvailable`; missing or empty
pagination metadata is refused. Failed pages, repeated IDs or JSON fields, inconsistent counts, views
without a matching workbook, or more than 1,000 pages per listing stop capture rather than
silently dropping views. The two listings are not an
atomic snapshot and cannot reveal items the signed-in user cannot see.

`--workers N` overlaps selected views in a bounded pool inside that **one invocation** and that **one
authenticated Tableau session**. The default is `2`; accepted values are `1..4`.
There is no workbook affinity or per-workbook restriction, and each view still does `/data` before
its requested render legs. Use `--workers 1` for serial recovery or to reduce server load;
`--workers 4` remains opt-in, with live qualification deferred. More concurrent exports can increase
server load even though client requests wait independently. ✅ The accepted September 12, 2026
qualification (#619, after #627) found two workers faster than one with equivalent successful
captures on **our nine-view lab Superstore workload**. ⚠️ That narrow result supports choosing
default `2`, not universal safety, optimal performance or an estate-wide guarantee.

There is no `--project` flag, and server-side project filtering is blocked for now: Tableau's numeric
project id (the one in the site's own URL) has no public API mapping (issue #191). So expand the
project to its workbook names first, then pass them all in one invocation.

Only split into batches when you deliberately want crash-isolation on a long run — and then archive
each `oracle-manifest.json` before the next invocation overwrites it, and merge afterwards. Merging
is not automated on purpose: two manifests can disagree about a view's `capabilities`, and silently
picking one would corrupt the evidence grade this whole document exists to protect.

It is, however, the one artifact in this toolkit that does not follow the
`migrations/workbooks/<slug>/{source,fabric,data,reference}` convention, so browsing "what did we
capture for workbook X" otherwise means cross-referencing JSON by hand. Bridge it *after* capture:

```
python scripts/group_oracle_by_workbook.py --oracle _oracle [--migrations migrations/workbooks] [--dry-run]
```

It **copies** (never moves) each workbook's views into `<slug>/reference/{images,data}/` and writes a
per-workbook `oracle-manifest.json` subset beside them, with the per-workbook counts recomputed so a
partial capture cannot read as complete.

### Local recovery retries start from grouped evidence

When a completed grouping still shows retry-eligible gaps, do **not** re-run the whole workbook or
hand-maintain a queue. Recovery consumes the grouped per-workbook manifest that
`group_oracle_by_workbook.py` already produced, then writes a fresh ordinary flat capture batch
containing only the legs it actually retried:

```
python scripts/capture_tableau_oracle.py \
    --run /absolute/path/to/_runs/123-unit \
    --retry-failed-from migrations/workbooks/<slug>/reference \
    --out /absolute/path/to/_runs/123-unit/oracle-retry-1
python scripts/group_oracle_by_workbook.py --oracle-root /absolute/path/to/_runs/123-unit
```

`--retry-failed-from` is repeatable, but the inputs must be disjoint grouped workbook manifests from
the same configured Tableau server/site. `--run` is mandatory and must be an intact allocated run;
`--out` must be absent or empty, must stay below that run, and must be distinct from all grouped
evidence directories. A grouped manifest with **zero** eligible legs is explicit no-work: no sign-in,
no export and no new batch. That verdict follows validation of the complete final-status vocabulary,
request intent and consumed field types/counts: an unknown status is a refusal, **not** empty work.

✅ Recovery rejects UNC, device and remote path spellings lexically, before filesystem access, and
checks existing path components root-first with no-follow `lstat` and the shared reparse predicate.
This includes the selected run and its ancestors, `run.json`, source manifests, referenced artifacts,
and every existing output ancestor. A junction/symlink/reparse entry is refused rather than resolved
and then read through. ⚠️ These are **snapshot checks**, not race-free handles or locking: do not
move, replace or relink the tree while recovery is running.

Only final leg statuses `transient`, exhausted `session_lost`, and render `truncated` are selected.
Successful sibling legs suppress their own re-export even when another leg on the same view failed;
`retry_reasons` are history, not selection input. Before any network work, recovery verifies every
grouped `ok` artifact is still contained in the grouped evidence root and still matches its recorded
SHA-256 digest. Missing, changed or undigestible successes are a **re-merge** action, not a metered
retry target.

### One manual request after bounded recovery

After the bounded automatic recovery above is exhausted, project the remaining visual gaps from the
same completed batches:

```powershell
python scripts\group_oracle_by_workbook.py --oracle-root C:\runs\123-unit\oracle `
    --manual-reference-handoff
```

This opt-in writes `manual_reference_handoff` into the existing
`oracle-grouping-report.json` beside **each accepted batch**, not a second ledger, and prints one
consolidated request. The copies prevent a smaller cohort that omits the last batch from erasing the
request. Ordinary initial grouping still writes only beside the last batch and creates no handoff.
The request includes only residual original Tableau screenshots: any successful visual sibling
satisfies it. Intent is unioned only across accepted batches containing that view: a later data-only
retry cannot retract an earlier visual request, and distinct data-only views do not inherit it.
Within a recovery batch, `recovery.selected_legs_by_view` supplies that per-view intent; its
capture-wide render union never makes a data-only leg a screenshot target. Only a **grouped**
workbook can create screenshot rows. Every other outcome, including `incomplete` and `unreconciled`
foreign files, is a repair gap first, and successful evidence remains untouched.
A required reference with no selected render
tier still needs an original; its request says **tier not selected**, without inventing a tier.
Missing `updated_at`, unknown/conflicting identity and failed local copies remain named repair gaps,
not guessed screenshot targets. A repair-only handoff is `REPAIR_REQUIRED`, never a clean no-gap
claim. Valid historic revisions do not conflict with the authoritative merged current revision;
server/site/workbook/view identity must still agree across the accepted records. Kind and render
reasons use bounded vocabularies; unsafe readable labels become `UNKNOWN`.
The request initially records filter, parameter
and period context as `UNKNOWN`; supplied declarations belong in the caller-recorded response
context. An empty manual-capture `state` is not proof of filter state.

Present that exact request once. `requested_at` records creation, while `delivery_status: UNKNOWN`
correctly avoids claiming that console output reached a person. Reuse requires the **exact,
order-independent accepted `oracle_dirs` cohort** and server/site/workbook/view/**revision** identity.
Repeat, reordered and ordinary unflagged regrouping preserve the exact original request text,
timestamp and responses; a caption change never rewrites what was originally prepared. Added or
removed batches, changed identity and malformed/conflicting request state refuse at the handoff
boundary rather than silently resetting or repeating it. This does not change ordinary capture
merging when no handoff exists. Only reports beside already enumerated batches are read; prior
`oracle_dirs` strings and response paths are never dereferenced. Every carrier is admitted before
grouping writes begin; hard-linked or reparse carriers refuse without changing captures or prior
outputs. Admitted reports are published by replacement, never by truncating an existing file.

Request identity is field-specific: lowercase canonical Tableau UUIDs for workbook/view LUIDs,
canonical UTC `Z` timestamps, and an HTTP(S) server authority without userinfo, path, query, fragment
or escapes. The site is a bounded content-URL identifier; **`""` is the valid Default site**.
Unknown handoff/row fields and malformed or unsafe response values refuse without echoing their
contents. Retained paths are compared as data, never opened.

⚠️ Retain the original complete cohort when upgrading an older **last-batch-only** handoff. A report
outside the enumerated inputs, or one whose copies were deleted, cannot be discovered without an
additional scan/ledger; neither is provided. A successful local write does not prove human delivery
or protect against concurrent editing of these unsigned report files.

When screenshots arrive, the caller records `supplied_context`, retained reference/image paths,
source-file SHA-256, `manual_origin`, the actual image-inspection note and `response_recorded_at` in
those same handoff rows. These are navigation and human assertions, not gate authority. Keep the
original evidence outside an already edited/sealed package; admission is only through a fresh package
as described in the operator runbook. PNG/hash tests establish bytes and structure, **not** image
inspection; an image-capable human/model must perform and record that qualification.

The seven optional response fields are closed: `supplied_context`, `retained_reference_paths`,
`retained_image_paths`, `source_file_sha256`, `manual_origin`, `image_inspection_note` and
`response_recorded_at`. Omit an unknown response field rather than supplying a placeholder of the
wrong type. Path fields are lists of at most 64 distinct canonical relative `/`-separated paths,
each at most 1,024 characters; absolute, traversal, alias and encoded host paths refuse. The digest
is exactly 64 lowercase hex characters, and the response timestamp is canonical UTC. Origin and
inspection notes are printable, nonblank, privacy-screened text of at most 512 characters.
`supplied_context` has exactly `filters`, `parameters` and `period`; each has exactly `status` and
`value`, either `UNKNOWN`/`null` or `SUPPLIED`/a bounded privacy-screened text declaration. These
declarations do not change the immutable request's unknown context or become filter-state proof.

Keep supplied references disjoint from package output, final, staging and retired paths; admit
only local non-reparse roots and regular members. A fresh `package_unit.py --reference <dir>`
first validates the closed existing capture format, then preserves accepted manifest/image bytes
unchanged. Root fields are `captured_at`, `source_workbook_sha256` and `dashboards`; entries contain
`name` and `states`. States contain `state_slug: default`, `state: {}`, a PNG `image`, `provider`,
`capabilities`, `dimensions`, `sha256` and `numeric_oracle: null`. Known optional identity enrichment
is limited to workbook LUID claims at all three scopes, object-kind claims on entries/states, and
positive `bytes` on states. Dimensions contain positive integer `w`/`h` and optional positive `dpr`.
Supported providers are `manual`, `public_playwright` and `embedded_thumbnail`, capped by the existing
provider authority and by **layout/text only**. Validation-grade, numeric/filter-state assertions,
unknown fields, non-finite/duplicate-key JSON and unsafe metadata refuse; nothing is stripped or
restamped to make it acceptable. Existing source/image identity, seal and readiness authorities
still apply. Privacy screening reuses the host-location and credential detectors; it does not prove
arbitrary prose or pixels secret-free. Construction is not `START_READY`.

❌ **Blocking dependency: #664.** The final `check_unit` consumer does not yet share the canonical
manual-reference name/type interpretation. Entry readiness does not establish usable final manual
completion; PR #658's producer/grouper corrections do not close that separate consumer issue.

✅ API/cache policy belongs to the **selected failed leg**, not the newest batch's top-level
metadata. Grouping preserves the winning leg's `rest_api_version`, deriving it from that capture's
configuration and selected-tier override when the leg predates the field. New ordinary captures
record their effective configured API, including **3.21 when no environment pin was supplied**.
For legacy captures with a null/missing pin, grouping uses that capture's recorded capability
configuration, or the producer's established 3.21 default. A derived leg's `rest_api_version_source`
distinguishes `capture_configuration`, `selected_render_api`, `capability_configuration` and
`legacy_producer_default`. ⚠️ The last is an inference, not proof of historical configuration,
freshness or authenticity. Re-merge original batches to repair older grouped null/missing policies;
never infer a leg's API from an unrelated newest batch. Recovery requires each
selected leg's recorded `max_age_minutes`; it never substitutes another batch's value. Missing or
incompatible selected policies refuse **before sign-in**. If original batches never recorded the
cache policy, recovery cannot establish it. A data leg must match the trusted configured
API; render legs reuse their recorded API overrides. One invocation does not split incompatible
policies into a new scheduler.

Ordinary same-source, same-revision batches still consolidate per leg when their selected tiers or
APIs differ. An unambiguous prior `render_capability` report survives a partial or data-only batch;
otherwise the aggregate report is null, while original reports remain in their source batches and
each leg retains its API provenance. A retained probe is not authority over a later leg's policy.
Recovery likewise omits ambiguous reports rather than blocking retries whose **selected failed-leg**
policies can be honored; unrelated successful-leg policies do not constrain the retry.
Recovery marks a reused report with `probe_performed: false` and `reused_from_grouped`
provenance. Its tier, original probe counts and other capability metadata remain **prior observations**,
not a new capability probe. Repeated recovery/grouping retains this distinction in the package-facing
grouped manifest.

Reused warnings must be an array of strings, not assumed fixed vocabulary. Every emitted warning
passes through the existing session redactor before the console note is bounded to 1,000 characters;
the full metadata still passes through whole-manifest scrubbing.

Progress reports only the selected recovery legs (`svg=ok`, for example), including their redacted
failure details; it never invents a new successful data leg for render-only work. Ordinary capture's
row-oriented progress is unchanged. Completions remain visible immediately, while the final manifest
retains deterministic selected-view order. Refusals identify numbered manifests/views and field
names rather than echoing unchecked values, paths or exception text.

Recovery reuses the current trusted Tableau configuration for the server destination. The prior
manifest's server/site, view LUID, workbook LUID and published-view `updated_at` must match current
metadata before exports; the revision ceiling is only Tableau's published-view metadata, not an
underlying datasource/extract revision or atomic server-snapshot claim. `--workbook`, `--limit`, `--images`, `--svg`,
`--pdf`, and `--reference-best` conflict with recovery; existing worker, timeout, attempt and retry
budget tuning remains available. Consolidation and packaging still consume only ordinary grouped
evidence; there is no new recovery manifest family.

Why a post-step rather than a `--group-by-workbook` flag on the capture:

- it re-runs against an **existing** capture at **zero REST cost**. Tableau meters
  `/views/.../data` and `/image` at 100 calls/hr/Creator, so re-capturing merely to change the on-disk
  layout is the expensive way to get bytes you already have.
- capture stays a pure "talk to the API" step and grouping a pure "arrange local files" step, so the
  grouping is testable with no network at all.

**It matches folders that ALREADY EXIST and never slugifies a name into a path.** Both sides are
normalized (lowercased, non-alphanumerics dropped). A workbook with no folder is **reported, not
created**; a name that normalizes onto two folders is **reported ambiguous, not resolved by picking
one**. Exit `0` = everything landed, `1` = grouped what it could (details in
`_oracle/oracle-grouping-report.json`), `2` = the capture could not be read.

⚠️ **A copy that could not happen is a grouping FAILURE, not a warning.** When the capture manifest
names an artifact that is not on disk, the grouped manifest marks that leg `not_copied` (dropping its
`path`, and its place in `data_ok` / `image_ok` / `svg_ok` / `pdf_ok`), the workbook is reported
`incomplete` rather than `grouped`, and the command exits `1`. Carrying the source manifest's
`status: ok` across instead — which it used to — produces a per-workbook folder asserting evidence
that was never copied, the same shape as a capture claiming a render it never obtained. `not_copied`
is deliberately its own status and not `failed`: the **capture** succeeded and only the (free)
grouping did not, so the fix is to re-group, never to re-capture at 100 metered calls/hr.

⚠️ **The normalizer drops punctuation and case but never words**, so a workbook carrying Tableau's
cross-project disambiguation suffix (`"Sales | Project : Finance"`) does **not** match a `sales`
folder and is reported unmatched. That is the same blind spot as the engine's own `_norm_ds()`, filed
upstream as [tableau-fabric-skills#145](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/145);
reporting it is the honest outcome, and is why the exit code distinguishes "grouped everything" from
"grouped what it could".

> Credit: this pattern was validated independently by a user against a real capture — 38/38 workbooks,
> 95/95 views, zero ambiguous matches, zero name mismatches — before it was upstreamed here.

⚠️ **An oracle capture is NOT `validation_grade`.** Its images land outside `reference/`, carry no
`capabilities` manifest, and are taken in the view's **default state only** (no `?vf_` filter
pinning), so they are **layout- and text-grade only**. Grouping moves the files; it does not upgrade
the evidence. A visual PASS signed off on oracle imagery alone is overstated — log the ceiling in
`limitations_encountered`.

## Providers — resolve by *fitness*, not availability

The most important correction from the review: **REST is not automatically "highest fidelity."** A
Server/Cloud render is fidelity to *the published view, for that PAT user, at that moment* — which can
diverge from the handed-over `.twbx` via a newer published revision, an extract refresh, row-level
security, or personalized custom views. So there is **no global precedence ladder**; a resolver picks
the best provider *for the requested purpose* and records which it used and why.

| Provider | Typical role | Status |
|---|---|---|
| **Server/Cloud REST** (`/views/{id}/image?resolution=high`, `?format=svg` for vector, `?vf_<field>=<value>` for state) | Canonical when the published view *is* the source and revision/state can be pinned | ⚠️ **transport implemented and live-tested** in [`scripts/capture_tableau_oracle.py`](../scripts/capture_tableau_oracle.py) `--images` / `--svg` (same endpoint, with `401002` re-auth + backoff); **not wired into this provider chain** — no provenance manifest, no state-pinning. See #194, and the route survey below for what each query actually returns |
| **Authenticated browser** (Playwright w/ session) | States/actions/extensions REST can't reproduce | ❌ specified-only |
| **Public Playwright** | Tableau **Public** only, after capture QA | ⚠️ works (this repo's demos); hardening TODO |
| **Guided manual export from the exact `.twbx`** (Tableau Desktop/Reader) | Extract-only workbooks with no live Server view — can be *validation-grade* | ❌ specified-only (guided prompts) |
| **Embedded `.twbx` thumbnail** | Low-resolution rendered evidence for mark shape, layering, axis direction and labels; XML wins any conflict | ⚠️ extractor implemented; found in 17/17 workbooks in one Superstore-family estate, superseding the older "~4% carry thumbnails" figure for this measurement shape; worksheet coverage was still partial (5/10 in one workbook) |
| **User-supplied screenshots** | Always-available floor; must be *guided* (exact filenames, reset state, viewport) | ✅ implemented — runs FIRST and unconditionally (#519) |

⚠️ **The manual leg is not ordered by grade, it is ordered by AUTHORSHIP.** Dropping a file into
`reference/` is an explicit operator act, so no automatic provider may quietly outrank it. It used to
run last and only when everything else had failed, which meant a workbook carrying embedded
thumbnails — 17/17 in the estate measured above — made the operator's own screenshots invisible:
192×192 layout-only records were written while the full-page dashboard PNG sat unread beside them,
and `--manual-validation-grade` silently did nothing. Thumbnails are now emitted *alongside*, because
the two are not substitutes (a thumbnail is per-worksheet, a dropped screenshot is usually a
dashboard page). Every candidate file is also accounted for: adopted, or named in the output with the
reason (wrong prefix, wrong extension, not a PNG, empty, or below the 64 px legibility floor —
`MIN_RENDER_EDGE`, shared with the readiness gate so a file adopted here cannot be rejected as
illegible there). Byte size is no longer a criterion for a hand-supplied file: PNG is lossless, so a
legible 1440×900 flat-fill dashboard measures ~7 KB and was silently discarded by the old 20 KB floor.
`--manual-object-type` declares **kind only**; normally the type is derived from
`migration-spec.json`. It cannot turn a different, ambiguous or unrepresentable filename into the
source object's identity, and it does not assert a higher grade. First-timer
route, verified end to end with no server: [`start-with-one-workbook.md`](start-with-one-workbook.md).

### Default = fail **closed**

If a fresh capture gets no provider records, **the capture command** refuses acquisition; this is not
an engine-conversion refusal. Its explicit `--structural-only` mode can instead write an empty
manifest and exit 0, but produces no usable reference evidence. Neither outcome is a readiness
verdict or permission for normal agentic fidelity planning. Use the authoritative
[conversion, dispatch, and fidelity boundaries](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries)
for what can proceed and what remains non-clean. In non-interactive/CI runs, report the acquisition
gap rather than hanging on input or interpreting capture exit 0 as dispatch/sign-off.

**Configured-but-auth-failed ≠ not-configured.** During an explicit Server request, if
`TABLEAU_SERVER_*` is set but the PAT is dead/expired, **halt with a specific credential error** —
never silently fall through to public scraping (there is usually no public URL for a Server workbook).

Server capture is requested explicitly with **`--server-rest`**; credentials merely present in the
default `.env` do not request it and cannot pre-empt an offline thumbnail or manual reference.
`--env <path>` is the credential-file selector reserved for an explicit Server request (for example,
an engagement-specific file rather than the repository default); the unwired provider does not open
it yet. A requested Server capture still halts instead of degrading. `--structural-only` explicitly
requests no capture and can bypass that acquisition halt; it does not grant data-access/model-only
authorization, clear a physical credential stop, or supply evidence for visual fidelity/sign-off.

## Route survey — what the server can actually give you for a DASHBOARD (issue #403)

Measured 2026-08-30 against site `fabric-migration-lab`, REST **3.29**, over **60 dashboards** located
via the Metadata API (`/api/metadata/graphql`), of which **52 were capturable** and 8 were blocked. The
REST `/views` list **does not carry `sheetType` at 3.29** — every one of 360 views returned the same
seven keys and no type — so *the GraphQL Metadata API is the only route that tells you a view is a
dashboard*. That is a prerequisite for everything below: you cannot prefer a dashboard route without
first knowing which views are dashboards.

| route | resolution | vector? | credential | live connection | dashboards | survives disconnected sources |
|---|---|---|---|---|---|---|
| `.twb`/`.twbx` embedded thumbnail | **192×192, always** | no | **none** | **none** | yes (composite) | **yes** (it is offline) |
| `/views/{id}/image` | dashboard's declared size (650×800 … 1500×850) | no | PAT | yes | yes | no |
| `/views/{id}/image?resolution=high` | **exactly 2× declared, 52/52** | no | PAT | yes | yes | no |
| **`/views/{id}/image?format=svg`** (3.29+) | **unbounded** (vector) | **yes** | PAT | yes | yes | no |
| `/views/{id}/pdf?type=Unspecified` | unbounded (vector) | yes | PAT | yes | yes | no |
| `/views/{id}/crosstab/excel`, `/data` | n/a (numbers) | n/a | PAT | yes | yes | no |

### The raster ceiling is real, and it is not a dial

`resolution` is a **strict enum of one**: `high` is accepted, `standard` → HTTP 400, `veryhigh` → 400,
and even `HIGH` → 400 (it is case-**sensitive**, unlike `format`). `vizWidth`/`vizHeight` are accepted
without complaint and **silently ignored** — byte-identical responses (728,498 B with and without).
`maxAge=1` likewise changes nothing about size. So the maximum raster the REST API will ever return is
**2× the dashboard's declared size**, and the author of the dashboard, not the caller, sets that
ceiling. Worst observed: `Section 11 - Actions` dashboards are 650×800 → **1300×1600 maximum, forever**.

That is why "high resolution" and "legible" are not the same claim. `Superstore | Order Details` is an
800×800 dashboard carrying **410 text labels**; at its 1600×1600 ceiling it is structurally legible and
content-illegible at the same time — exactly the failure mode #403 describes.

### `?format=svg` is the answer, and it costs one extra call

New in **REST 3.29** (`format` accepts `PNG` or `SVG`, case-insensitively — the server names both
values in its own rejection text). Measured on the captured files:

- **Real text.** `<text>` elements hold the literal strings — `Active Employees`, `7,984`, `Hired`,
  `8,950`. A consumer can read the dashboard's **content** without rendering a pixel. Counts ranged
  21 → 410 per dashboard (median 69).
- **Self-contained.** Raster sub-elements (maps, logos) arrive as `data:` URIs; **external refs = 0**
  on every file measured. It is durable offline evidence, unlike an embed URL.
- **Exact geometry.** `round(mm × 96 / 25.4)` is the declared size **+1 px per axis**, 52/52. Use
  `round`, never `int` — the true value lands at 1400.99, so truncation is off by one erratically
  (three different offsets across the same 52).
- **Rasterises with tooling this repo already has.** Chromium via Playwright at `deviceScaleFactor: 3`
  turned the 1400×800 `HR | Summary` SVG into a 4203×2403 PNG, layout-identical to the REST PNG and
  with no page margin. **No new Python dependency.**
- **Degrades loudly below 3.29.** On 3.21 / 3.24 / 3.28 the server returns HTTP 400 *"SVG export
  requires API version 3.29 or later"*. It never silently returns a PNG, so a `.svg` file can never
  contain PNG bytes. ⚠️ `capture_tableau_oracle.py` still defaults to **3.21**, so a site that *can*
  do SVG still needs `TABLEAU_REST_API_VERSION=3.29` in `.env`. ⚠️⚠️ **But that is only the remedy when
  the SERVER clears the floor too** — see [Why SVG failed](#why-svg-failed-three-states-never-two)
  below. Raising a client preference above a server's advertised ceiling cannot make a 3.27 server
  export SVG, and telling a customer otherwise is issue #474.
- **It is not free.** SVG bytes ranged 39 KB → 5.0 MB per dashboard (PNG: 48 KB → 897 KB). A
  crosstab-shaped *worksheet* produced a **21 MB** SVG with 37,439 `<text>` elements against a 4.5 MB
  PNG. Prefer `--svg` for dashboards; think before sweeping it across every worksheet in an estate.

### `/pdf` also works, and is the second choice

`/pdf` returns real vector for a dashboard: embedded `/FontFile` programs, hex-encoded `Tj` glyph runs
(792 of them on `HR | Summary`), and thousands of path operators — one measured file carried **1.1 MB
of inflated vector content stream in a 37 KB PDF**. Two things make it second, not first:

- **The default page is US Letter portrait** (`MediaBox [0 0 612 792]`), which squeezes a 1.75:1
  dashboard onto a 0.77:1 page. **`?type=Unspecified` is the fix**: the page becomes
  `0.75 × declared_px + 72 pt` in *both* axes, 52/52 — i.e. the dashboard at 1:1 CSS scale plus a
  0.5-inch margin per side. `type=A3|Tabloid|Ledger|A4|Letter` + `orientation` all work and all
  distort. `vizWidth`/`vizHeight` are ignored here too.
- **Rendering it needs a new dependency.** No PDF rasteriser is present (`pypdfium2`, `pymupdf`,
  Ghostscript, poppler, ImageMagick all absent); the SVG route needs none. Its one genuine advantage
  is **embedded fonts**, so the PDF is the more faithful choice when the reviewing machine lacks the
  workbook's typefaces — SVG names fonts (`Trebuchet MS`, `Arial`) and does not embed them.

### What kills every server route, identically

`global_superstores_db` (and `RESTAPISample`, `filtering`) fail on **`image`, `image?format=svg`,
`pdf` *and* `data`** with the same HTTP 400:

```
ExportViewException: Error: data sources not connected
```

The failure is in VizQL, **upstream of the output format**, so no format choice rescues it. It is a
final answer that names a human action — connect the sources on the Tableau site — and must never be
retried. Only the offline `.twb` thumbnail path survives this, at 192×192.

### Query cache freshness and `maxAge` (issue #473)

Without an explicit `maxAge`, Tableau REST `/data`, `/image`, and `/pdf` endpoints are served from
Tableau Server's server-side query cache (governed by the server or site's configured query cache policy;
an environment-specific observation in issue #473 noted a 360 min / 6 hour cache window). Because each
endpoint maintains independent query cache entries, a capture after a workbook or data change could return
a fresh render alongside stale data (or vice versa) with zero disclosure that cached results were served.

To ensure oracle baselines reflect freshly computed server state:
- **`capture_tableau_oracle.py` passes an explicit `maxAge` query parameter** on all `/data`, `/image`,
  and `/pdf` requests as well as `--reference-best` capability probes, defaulting to **1 minute**
  (`DEFAULT_MAX_AGE_MINUTES = 1`).
- **CLI option `--max-age <minutes>`** allows operators to tune the cache age (integer `>= 1`, matching
  Tableau's supported minimum).
- **Machine-readable provenance** is persisted in `oracle-manifest.json`:
  - Top-level `max_age_minutes` on the run.
  - Per-view `max_age_minutes` on each view record.
  - Per-leg `max_age_minutes` on each data and render (`png`, `svg`, `pdf`) record.
  - `render_capability` manifest block recording `max_age_minutes` used during capability probing.
- **Fail-closed on rejection**: If a server rejects the `maxAge` parameter (e.g., HTTP 400), the request
  fails loudly and is recorded as a failure / unassessable leg — it is **never silently retried
  without `maxAge`**.

### Practical consequence

**Best available: `--reference-best`, which probes rather than assumes.** On Cloud that resolves to
`svg`; on an on-prem site below 2026.2 it resolves to `pdf`. Explicit `--images --svg --pdf` still
work and are always honoured on top. Where the site is unreachable or its sources are disconnected,
the 192×192 thumbnail is the only thing left and a verdict signed off on it is **layout-grade, never
validation-grade**.

⚠️ **One PAT = one live session.** Two concurrent probes against the same PAT invalidated each other
mid-run (`401002` on the older token, then a hard 401 on every later call). Do not run two Tableau
capture **processes/invocations** in parallel with one PAT. `--workers` is different: one process,
one sign-in and one shared token generation; a simultaneous `401002` causes one reauthentication,
and an HTTP 429 `Retry-After` pauses later requests across the whole worker pool.

### Reach — which of these a customer can actually use (issue #403 follow-up)

Everything above was measured on **Tableau Cloud**, which is force-upgraded and gets features first.
On-prem **Tableau Server customers routinely run 2023.x–2025.x**, and they are the ones doing large
migrations — so "use `?format=svg`" is only a recommendation if it reaches them. It mostly does not.

**Documented version floors** (Tableau's REST reference; these rows are **INFERRED from documentation**,
not measured against a real old Server — we have only a Cloud site):

| route | API floor | Tableau release | reach for a 2023.x–2025.x on-prem site |
|---|---|---|---|
| `/image` + `?resolution=high` | **2.5** | **Server 10.2** (2017) | ✅ universal |
| `/pdf` | **2.8** | **Server 10.5** (2018) | ✅ universal |
| `/data` | 2.8 | Server 10.5 | ✅ |
| `/crosstab/excel` | 3.9 | Server 2020.3 | ✅ |
| **`/image?format=svg`** | **3.29** | **Cloud June 2026 / Server 2026.2** | ❌ **none** |

> *"Available in API 3.29 (Tableau Cloud June 2026 / Server 2026.2 and later:"* — verbatim, and
> identical on both `Query View Image` and `Get Custom View Image` (including the unclosed
> parenthesis). SVG **is** documented for on-prem, just only from 2026.2.

**The API → release map** is the translation an API number alone cannot give a customer. It lives in
[`scripts/tableau_render_capability.py`](../scripts/tableau_render_capability.py) as `API_RELEASE`,
transcribed from Tableau's [version
table](https://help.tableau.com/current/api/rest_api/en-us/REST/rest_api_concepts_versions.htm), and is
gated by tests. Six rows are **Cloud-only** — API 3.26, 3.24, 3.22, 3.20, 3.18, 3.16 — so an on-prem
site can never reach them at all. An on-prem 2025.1 site tops out at **API 3.25**; 2023.3 at **3.21**.

⚠️ **The published table lags the product.** A live Cloud site probed on 2026-08-30 advertised
`restApiVersion 3.30 / productVersion 2026.3.0`, and neither 3.30 nor 2026.3 appears in Tableau's
version table, REST "What's New", or method reference. `release_for()` says *"not in the published
table"* rather than inventing a release.

### Detect capability; never infer it from a version string

**The same Cloud site moved from `2026.2.5 / 3.29` to `2026.3.0 / 3.30` between two runs a week
apart.** Three numbers claim to answer "can this site export SVG?" and they disagree:

| # | source | what it really is |
|---|---|---|
| 1 | `TABLEAU_REST_API_VERSION` in `.env` | a **client preference** we send in the URI — asking as 3.21 against a 3.30 server loses SVG, and the error blames the API version without saying *we* set it |
| 2 | `/api/{v}/serverinfo` → `restApiVersion` | the **server's advertised ceiling**. Unauthenticated; measured HTTP 200 at 2.4, 3.15, 3.21 and 3.29 alike (404 at 3.99), always reporting the server's own number rather than echoing the one asked for |
| 3 | what the endpoint does | **the only authoritative answer** |

So `--reference-best` **probes** the ladder (`svg` → `pdf` → `png_high`), stops at the first rung that
answers **with the format it asked for**, and records the tier, the per-rung verdicts and all three
version numbers in `oracle-manifest.json` under `render_capability`. Measured live:

| client pin | server | selected tier | note |
|---|---|---|---|
| 3.29 | 2026.3.0 / advertises 3.30 | **svg**, `capability_complete: true` | — |
| **3.21** (on-prem-shaped) | same site | **svg**, recovered | the version gate triggers a **floor re-probe at 3.29**, which succeeds — so the warning *"tier 'svg' WORKS on this server — **proved by re-probing at API 3.29** — but TABLEAU_REST_API_VERSION is pinned to 3.21"* is measured, not inferred |
| 3.29, probing a **blocked** workbook | same site | **`null`** → **exit 5** | *"capability UNDETERMINED … re-probe with a different view"* |

Three rules keep a probe from producing a confident wrong answer:

1. **An HTTP 200 is not proof of the format.** The payload signature (`<svg`, `%PDF-`, the PNG magic)
   is checked, with `Content-Type` corroborating. This is exactly the on-prem case the ladder exists
   for: an older server that does not recognise `format=svg` **ignores the unknown parameter and
   returns its default PNG**. Without the check that rung is selected as `svg` and the PNG bytes are
   written to a `.svg` labelled `vector: true`. A mismatch is **indeterminate**, and the walk
   continues to the next rung; on capture it is `format_mismatch` and **no file is written**.
2. **A selection can be PROVISIONAL.** If a rung *above* the winner was indeterminate — a gateway
   blip, a blocked view, a wrong-format 200 — a better tier may exist and simply could not be
   measured. The report carries `provisional` and `capability_complete`, and `--reference-best` keeps
   trying further views rather than treating the first answer as the site's ceiling. ⚠️ Two
   provisional views are then ranked by **ladder position**, not by which was probed first: with only
   *settled-beats-provisional* they tie, and a first view whose SVG and PDF both failed transiently
   would hold PNG against a later view that actually proved PDF.
3. **"No tier available" requires every rung to have been definitively refused.** A mix of version
   gates and blocked routes is **UNDETERMINED**, not negative — the unassessable-collapsing-into-clean
   shape, one level up from where it was first caught.
4. **The probe reports what it really did.** `probe_views_tried` counts loop iterations and
   `probe_view_luids` names them, so a probe that settled on its first view says `1` and lists one
   LUID. It used to report `min(len(views), 3)` — the number of *eligible* views — which presented a
   single measurement as three independent corroborations.

### Why SVG failed: three states, never two

⚠️ **A customer was told to raise a knob that could not help them.** An on-prem Tableau Server
reported `productVersion 2025.3.3` / `restApiVersion 3.27`; its SVG legs were refused, and the run's
loudest, most actionable-looking line said *"Set `TABLEAU_REST_API_VERSION=3.29` in `.env` and
re-run"*. A **client preference cannot lift a server's ceiling** — this is arithmetic, not judgement —
so the advice was simply false there. The code that printed it already had the advertised ceiling in
scope and never looked at it (#474).

Every place we now say why SVG failed resolves through one classifier
(`tableau_render_capability.svg_gate_advice`) to exactly one of three states — the three values of
`supports(advertised, 3.29)`, so the partition is total by construction:

| `cause` | when | what it says |
|---|---|---|
| `server_meets_floor` | advertised **≥ 3.29** | set `TABLEAU_REST_API_VERSION` to **exactly `3.29`** — see the exact-floor rule below. Where a **floor re-probe proved** the tier, it says so; otherwise it says the advertised number is a *claim*, not proof. If the pin already clears the floor too, it says **that** instead of naming a knob already turned |
| `server_below_floor` | advertised **< 3.29** (the customer above) | SVG is unavailable **at any client setting**, and raising the pin above the ceiling is **not** a fix. Routes to the next rung: **PDF**, API 2.8, vector with embedded fonts |
| `ceiling_not_established` | the ceiling was not **established** — see the three ways below | the **conditional**, never a confident instruction — plus how to establish the ceiling |

⚠️ **The remedy names the floor EXACTLY, never "3.29 or later".** That phrasing survived the first
fix and was caught in review of the fix (#475): on a server advertising **exactly 3.29** — which is
what Server 2026.2 reports — every value "or later" licenses is above that server's own ceiling, so
the message still contained the impossible configuration #474 exists to remove, one case in from the
edge. The invariant is now stated as a relationship rather than as a literal: **no remedy may name a
REST version the advertised ceiling cannot serve.** The floor is the highest number that is safe for
every server in this state, because `server_meets_floor` means `advertised >= 3.29` by construction.
The same "or later" wording in the capability probe's pin warning went with it.

⚠️ **"`/serverinfo` answered" is not "the ceiling was established", and THREE different failures land
in `ceiling_not_established`** (also #475's review, and each was measured producing a confident
verdict beforehand):

| what came back | what it used to be read as | what it is |
|---|---|---|
| no answer at all (`probe_status` 0) | unknown ✅ | unknown |
| an **unsuccessful** answer whose body still carries `<restApiVersion>` — a proxy's 404, the server's own 500 | **the site's ceiling**: a 500 carrying `3.30` was read as REST 3.30, SVG *available* | unknown; the status is the diagnosis |
| a **200** reporting something that is not a version (`garbage-999`, `not-a-version`, `3.x`) | a ceiling, in *both* directions: `garbage-999` → `(999,)` → best rung **SVG**; `not-a-version` → `(0,)` → **no rung reachable at all** | unknown; the report quotes what came back |

The same input class produced both the most optimistic and the most pessimistic answer, so *"it fails
safe"* was never available as a defence. A version field is now trusted only from a **successful**
response and only when it matches a numeric API-version grammar; the offending text is kept —
redacted at the parse boundary — as `invalid_rest_api_version`, so the report says *which* failure
this was rather than only *"`/serverinfo` answered 200"*, which beside "not established" reads as a
bug in this tool.

⚠️ **The grammar is NOT membership in the version→release table.** `API_RELEASE` stops at 3.29 and a
live Cloud site measured on 2026-08-30 already advertised **3.30**, so requiring membership would
classify every real server past the documentation as unassessable. A numeric but unpublished version
(`9.99`) stays **established and above the floor**; only text that is not a version at all is
refused.

Three consequences worth stating plainly:

- **A plain `--svg` run now establishes the ceiling too.** `/serverinfo` is unauthenticated and costs
  no metered export call, so it no longer takes `--reference-best` to know why a refusal happened.
- **The manifest carries it.** `oracle-manifest.json` gains `advertised_rest_api_version` and
  `server_product_version` beside the `rest_api_version` it already recorded (which is the *client*
  preference), and each version-gated `svg` leg carries `cause` plus the same `remedy` the console
  printed. One wording, two surfaces.
- **What is NOT claimed.** Tableau documents an unsupported-REST-version error, so pinning *above* a
  server's ceiling may well break other calls — **nobody here has measured that**, so nothing says
  it. The only assertion is the provable one: it cannot enable SVG. Equally, "PNG and PDF reach back
  to API 2.5 and 2.8" is a statement about **those routes' floors**, not a prediction about what
  changing the pin would do.

**The assessment reports the ceiling before anyone captures anything.** `assess_estate.py` is the
first thing an operator runs against a new site, and the render ceiling is a property of the *site* —
so `report.md`, `assessment.json` and the console now carry a **verdict per rung**, not two numbers
to do arithmetic on:

```
- what we send            TABLEAU_REST_API_VERSION = 3.21   (a client preference)
- the server advertises   REST 3.27, product 2025.3.3       (from /serverinfo)

| rung     | route                  | needs                       | verdict                     |
| svg      | /image?format=svg      | REST 3.29 (Server 2026.2)   | ❌ UNAVAILABLE on this server |
| pdf      | /pdf?type=Unspecified  | REST 2.8  (Server 10.5)     | ✅ available (vector, embedded fonts) |
| png_high | /image?resolution=high | REST 2.5  (Server 10.2)     | ✅ available |

Bottom line: --reference-best should resolve to `pdf` on this site.
```

Three properties of that block are load-bearing:

- **It states the raster ceiling, because *available* is the half operators over-trust.**
  `?resolution=high` is **exactly 2× the dashboard's declared size** (52/52 above), so a **650×800**
  dashboard tops out at **1300×1600, forever** and a label-dense page can be structurally legible and
  content-illegible at once. That is *why* PDF matters on a sub-3.29 server: it is the only vector
  rung left. ⚠️ Scoped to **dashboards** — a worksheet does honour `vizHeight` (see the route survey
  above); the over-general phrasing was corrected once already and must not come back.
- **It grades its own verdicts.** `unavailable` is firm — the site's own ceiling is below that rung's
  documented floor. `available` is a *claim* the endpoint has not been asked to honour. Only
  `--reference-best` settles it.
- ⚠️ **State C applies here exactly as it applies to the capture warnings.** If the ceiling was not
  established — `/serverinfo` did not answer, answered **unsuccessfully**, or answered 200 with
  something that is not a version — the block says the ceiling was **not established**, names which
  of those it was, and prints **no rung table at all** —
  every rung's structured `verdict` is `unknown`, in the same field a consumer reads, because a rung
  table rendered from a ceiling nobody established is indistinguishable at a glance from a measured
  one. It **fails soft**: it never degrades the assessment, since nothing downstream is computed
  from it.

**A required reference that never arrived is exit code 5, never 0.** With `--reference-best` and an
UNDETERMINED probe no render kind is requested at all, every view's data still succeeds, and the run
would otherwise exit 0 having captured **zero** reference images. The manifest records
`requested_renders`, `reference_required` and `reference_missing` so the gap between what was asked
for and what arrived is legible rather than inferred.

⚠️ **But a credential-only run is exit 2, never 3 or 5.** All four routes come from the same VizQL
render, so once a view's `/data` leg returns `source_credential` the render legs are not attempted —
and counting each unattempted render as an independent `not_captured` failure put the same view in
`blocked` **and** `failed`, where `failed` wins. A purely credential-blocked run therefore exited
`3` (or `5` under `--reference-best`) when the only actionable instruction is *"a human must
reauthorize the source in Tableau"*, which is code `2`. A render skipped because its prerequisite
failed now inherits that prerequisite's status, so one root cause is counted once. A **partial**
block still yields `5`: something renderable was reachable and nothing came back, so the absence is
not explained by the credential.

⚠️ **Nothing derived from a response body reaches the manifest unredacted.** A proxy or WAF that
echoes `X-Tableau-Auth` puts a **live session token** in an error body, and the capability report is
written to disk. Probe details are scrubbed through the session's redactor before they are printed or
serialised — while classification still reads the **raw** text, because redaction is handed the
human-chosen PAT *name* and a short one would rewrite Tableau's own error codes.

⚠️ **That includes `/serverinfo`, and "the request was unauthenticated" is NOT a reason to exempt
it.** That argument is about the *request*; the hazard is the *speaker*. The same server — or any
intermediary on the path — watched the PAT sign-in earlier in the run and can echo the credential in
any later response, authenticated or not. Measured on a 200-shaped `/serverinfo` with a token in
`productVersion` and its `build` attribute: it reached `assessment.json`, `report.md` and the console
verbatim, because the redactor in hand was applied to one field out of four.

⚠️⚠️ **Nor is "it matched a version grammar", and that second exemption is the more instructive one.**
`restApiVersion` was then kept exempt because `api_tuple` had proved it numeric — a shape *"no
credential can satisfy"*. **Nothing enforces that.** A Tableau session token has no validated shape at
all (`assess_estate.Site` binds `creds["token"]` exactly as it arrives), so a server can issue a token
that is literally `3.27`, reflect it as its own version, and be published as this site's advertised
ceiling on all three surfaces. Measured. It is the same defect one layer down: **an assumption
standing where an enforced property was needed.** The fix is deliberately *not* a tighter grammar —
that narrows the overlap between credential shapes and version shapes and leaves the assumption in
place for the next token shape.

So **no response string leaves `server_info` unredacted**, and the capability is separated from the
text that displays it:

| what leaves | what it is |
|---|---|
| `rest_api_version` | the **redacted display** string — byte-identical to the advertised value in every run where the redactor finds nothing, i.e. every honest one |
| `rest_api_version_reflected` | the redactor rewrote it, i.e. the server quoted a credential we hold back at us |
| `ceiling_established`, `rung_support` | the **derived capability**, computed from the raw value inside the function: one boolean per *published* ladder floor |

A reflected credential therefore costs the operator **the printed number and nothing else** — the
ceiling is still established, every rung verdict is still correct, and `--reference-best` still
resolves. The **release name is suppressed with the number** (`API_RELEASE` is a bijection, so
printing *"Tableau 2025.3"* would hand back the digits redaction removed), and both `report.md` and
the console **say** the number was suppressed and why: a bare redaction marker where a version belongs
reads as a bug in this tool, and a server echoing a credential is worth raising with whoever operates
it. ⚠️ Residual, stated rather than hidden: three booleans against documented floors do narrow a
suppressed version to an *interval* (`svg: False, pdf: True` ⇒ `[2.8, 3.29)`). That is unavoidable for
any honest report — the operator's question *is* which rungs the site reaches — and an interval across
a published range is not a credential; the exact string was.

⚠️ **Redaction happens per value, BEFORE case-folding, splitting, stripping or truncation** — every
one of those transforms defeats the repo redactor, which matches literals. Four review rounds each
found one call site that had done them in the other order, so this is no longer a call-site rule but
a **chokepoint**: `tableau_env.redacted_note()` takes the value *untransformed*, redacts the whole of
it, and only then truncates/strips/quotes. The wrong order is not expressible there — a caller cannot
truncate first, because truncation lives inside the function, after the redactor.

| round | escape | what ran before the redactor |
|---|---|---|
| 2 | `raw_get()` error bodies | *nothing* — the redactor was simply absent |
| 3 | the HTTP-200 wrong-format diagnostic | the message was built and **returned** first |
| 3 | `format_matches` Content-Type | `.lower()` |
| 4 | `format_matches` body head | `.lstrip()`, a 256-byte window, `[:8]` |
| 4 | `classify_probe`'s `<detail>` extraction | the capture group was pulled from the **raw** body |
| 5 | `data.columns`, and `data/<view>.csv` itself | **nothing — it was never a diagnostic** |
| 6 | the artifact **filename**, from a view name | `safe_slug()` — slugged and truncated |
| 6 | a `format_hints` dict **KEY** | key construction; the sink walked values only |

⚠️ **Seven transformations across six rounds, and the rate did not decay.** That falsifies the premise
these fixes were built on — that the set of transformations is small and fixed — so the architecture
changed rather than growing an eighth screen. Three mechanisms, differing in *kind*:

1. **Allowlist at the path boundary.** `artifact_stem()` is the only way a filename is built, and its
   sole input is a **LUID whose UUID shape is verified in full**. `safe_slug()` is deleted, not fixed:
   redacting before slugging would have closed round 6 and left round 7 open. A response-derived
   string cannot reach a path because no code puts one there. The cost is real — `_oracle/data/` now
   lists LUIDs — and the manifest still maps `view_name` → `path`, so the readable index moved one file
   over rather than disappearing.
2. **Refuse at the seam.** `export()` screens every **successful** body and raises
   `credential_reflected` if it echoes the PAT **secret** or the live **session token**. Nothing is
   written. This is the only mechanism that can protect a file: the bytes hit disk before any manifest
   exists, so no manifest-side scrub could ever reach them.
3. **Scrub at the sink, keys included.** `write_manifest()` walks the whole manifest — **values and
   dict keys** — through the session redactor immediately before serialising, disambiguates a
   redaction-induced key collision rather than letting a field vanish, records what it scrubbed in
   `credential_scrubbed_at_sink`, and builds those recorded paths from the **scrubbed** key so the
   report cannot re-emit what the scrub just caught. The console is the third artifact: `log_progress`
   and the blocked-view list both go through the chokepoint, because CI keeps its logs.

**Why a `RedactedText` type is still not the answer**, on the same evidence: rounds 3–4 are
*mis-orderings* of a value already inside a redaction-aware path, and a type would prevent them — but
so does the chokepoint, provably. Rounds 5–6 are *omissions*: the value never entered such a path at
all, because nobody perceived a CSV column or a filename as a diagnostic. **A type cannot fix an
omission** — you must choose to construct one, and `safe_slug(view["name"])` would have been written
identically either way. The allowlist removes the call instead of asking anyone to remember.

**Why round 8 should differ from rounds 2–7:** every gate so far enumerated **sources**, an open set
whose next member is by definition the one nobody enumerated. The gate now enumerates **exits** —
`write_bytes`/`write_text` (content *and* the path written to), `LOG.*`, `print`, `raise`, and the
constructions that carry a value into one. Python closes that set; our imagination does not.

⚠️ **The PAT *name* is redacted, never refused — a deliberate asymmetry.** The secret and token are
machine-generated, so a match is a reflection and their exposure is unrecoverable: refusing costs one
view. The name is human-chosen, visible in Tableau's own UI, does not authenticate on its own, and a
PAT called `Migration` colliding with a real column heading would refuse a legitimate estate. So it is
scrubbed from the manifest and **knowingly left in the `.csv` on disk**; `test_the_pat_name_is_KNOWN_to
_survive_in_the_csv_on_disk` pins that as a decision rather than an oversight.

`tests/test_diagnostic_redaction.py` holds the whole inventory of sites — now including the
**successful** `/data` and `?format=svg` routes, asserted against the manifest *and the bytes of every
file written* — and runs each against a battery of secret shapes. A second gate tracks **provenance**:
response data is tainted at the parameters it arrives on, propagated through assignments, cleared only
by `redacted_note()`, and every sink (f-string, dict value, `**` unpack, log/exception argument) is
checked against the tainted set of **its own function**, with certification keyed per occurrence and
required to name one of five categories. That replaces a global, expression-keyed, f-string-only gate
that a reviewer showed could be satisfied by reusing a certified name in a new function.

⚠️ **What `redact()` still does NOT cover, and why that is deliberate.** Percent-encoded, base64,
NFD-normalised and case-changed copies of a secret survive it. Every one of those requires a **third
party** to re-encode our credential before echoing it, and none has been observed on this path; the
one transport we do measure (ElementTree's numeric character references, from `tableauserverclient`)
*is* covered, by `_wire_forms`. Making the redactor case-insensitive was measured rather than
assumed and rejected: a plausible PAT name — `DataSource` — then falsely redacts inside Tableau's own
`FederatedDataSourceException` (10 characters per hit in a 476-character error body), degrading
exactly the credential-block message that is the most actionable output the capture produces. What
would change this answer is an observed reflection of a **re-encoded** credential, not another
hypothetical.

### Which rung to default to

**Cloud → `svg`. On-prem below 2026.2 → `pdf`.** `--reference-best` decides that by probing.

- **PDF is the portable answer** (API 2.8 / Server 10.5, i.e. 2018), genuinely vector, and it **embeds
  its fonts** — which SVG does not — so it is *more* faithful on a machine lacking the workbook's
  typefaces. Its cost is a rasteriser dependency (none installed here), which is the only reason it is
  not the default where SVG exists.
- **SVG is the premium answer**, needs no new dependency (Chromium via Playwright already ships), and
  additionally carries the content as machine-readable `<text>` — but reaches only 2026.2+.
- **PNG is the floor** and always works.

⚠️ **`type=Unspecified` is measured, not documented.** Tableau's documented `type` values are
`A3, A4, A5, B5, Executive, Folio, Ledger, Legal, Letter, Note, Quarto, Tabloid` — `Unspecified` is
**absent**, and the docs say the default is `Legal`. Measured: the default is **612×792 = Letter
portrait** (explicit `?type=Legal` gives 612×1008), and `Unspecified` fits the page to the viz. So
`pdf_facts` records the `MediaBox` actually returned; a server that ignored the value is then visible
rather than assumed.

⚠️ **Correction to the sweep above: `vizWidth`/`vizHeight` are ignored for DASHBOARDS, not universally.**
A dashboard has a fixed declared size and cannot be resized — byte-identical responses on both
dashboards, on both endpoints. On a **worksheet** `vizHeight` *is* honoured: `Revenue by Region` went
361×835 → **361×1535** with `vizHeight=1500`, and → 722×3070 with `resolution=high` as well. `vizWidth`
alone changed nothing on that content-width-bound viz. The 2× dashboard ceiling stands; the "silently
ignored" claim was over-general.

## State-locking (the single-image trap)

A single default-state render manufactures false discrepancies: our own demo defaults to **year 2020**,
so grading a PBI report that defaults elsewhere shows *state* drift, not *fidelity* drift — and the
builder might then bake `Year=2020` in to match. Therefore:

- **Capture pins and records state**, derived from the parser's parameter/filter **defaults** (so the
  reference reproduces the workbook's *own* default state deterministically).
- **State flows downstream:** the builder sets PBI defaults to that state; the validator sets the PBI
  report to the manifest's recorded state *before* comparing. A discrepancy that disappears when state
  is matched is a **state difference, not a fidelity defect**.
- **Separate the oracles.** The image is the **visual oracle**; a CSV/crosstab exported *at the same
  state* is the **numeric oracle** (the validator already prefers exported CSV for numbers). Never read
  numbers off pixels.
- **A ZERO-ROW capture is a state, and the manifest names it (#471).** Tableau answers `/data` with a
  200 and no rows for a view whose default state has nothing to show — a relative-date filter whose
  window has not landed yet, or a required filter defaulting to None — so the export *succeeds* and
  the evidence is empty. Measured in the field: 12 of 91 views on one site, every one recorded
  `status: "ok"`. `data_empty_views` names them with a classification, each record carries
  `flags: ["data_empty", …]`, and the run warns per view and at the end; the exit code is deliberately
  unchanged, because this is a legibility fact and not a transport failure. ⚠️ The classification stops
  where the evidence does: a CSV that returns a HEADER proves a query ran (`empty_query_no_rows`), but
  a payload with no header at all is `empty_cannot_classify` — a glossary/reference sheet with no
  underlying query and a real query returning nothing are indistinguishable from the payload (both are
  `row_count=0, columns=[]`, differing only in `bytes`, which is **not** used as the discriminator).
  Separating those two needs field-level metadata the capture does not hold. The re-runnable cause and
  the one that needs `?vf_` pinning (#194) are likewise not separable from a default-state capture.
  ⚠️⚠️ **"A header proves a query ran" holds only for a payload already CERTIFIED as CSV, and the
  qualifier is not pedantry — without it the sentence was false (#480).** The parser had established
  neither that the body was CSV nor that its first row was a header: measured on a real HTTP 200, a
  `text/html` error page produced `columns: ["<html>"]` with `row_count: 2`, and an
  `application/octet-stream` body reading `not CSV at all` was *classified* `empty_query_no_rows` —
  a specific diagnosis about bytes never shown to be a table. `certify_csv` now decides that first:
  a declared non-CSV type, a markup/JSON opener, an unterminated quote, a strict-parse error or
  ragged rows are recorded `status: "format_mismatch"` with **no** row count, **no** header and no
  file written, so nothing downstream can classify them.
- **A capture we cannot ASSESS is a third state, it is not the clean one, and it must be impossible
  to CONSUME (#480).** Rows present, zero rows and *unassessable* are three outcomes, not two. A CSV
  carries no signature — nothing in the bytes proves a body is CSV the way `%PDF-` proves a PDF — so a
  200 that arrives with **no `Content-Type` at all**, or declaring **`text/plain`** (true of a CSV and
  equally true of a plain-text error banner), cannot be certified however well-formed it looks: the
  transport succeeded, the bytes are kept, and **no `row_count` and no `columns` are recorded**. Such
  a view carries `flags: ["data_unassessable", …]`, is counted and named in `data_unassessable` /
  `data_unassessable_views`, warns per view and at the end, and is **not counted in
  `captured_complete`**. The same applies to an older manifest that predates the row count
  (`row_count_unrecorded`). `data_ok` deliberately still counts it, because the HTTP call genuinely
  succeeded; that is why the pair beside it exists, so `data_ok` is never read as evidence.
  ⚠️⚠️ **Round 1 stopped at the flag and that was still fail-open.** Blind review found a FOURTH
  consumer — `build_reconcile_items.build()` — reading such a record as Tableau numeric ground truth
  (`item_count: 1`, `tableau_value: 10.0`) because it gates on `status == "ok" and data["path"]`, as
  `check_unit`, `package_unit` and `group_oracle_by_workbook` all do. A flag has to be remembered by
  every consumer that ever reads a capture, including the ones not written yet. So the invalid state
  is now **unrepresentable**: uncertified bytes are written to `unassessable/<luid>.bin` and named
  `retained_path`, never under `data/`, never suffixed `.csv`, never under `path`, with an authored
  `evidence_withheld` sentence beside them. Every existing consumer skips them without a line of
  change. A manifest already on disk cannot be rewritten retroactively, so
  `tableau_oracle_manifest.read_manifest()` applies the same rule at load — **read a capture manifest
  through it, never `json.loads`**.
  ⚠️ `text/plain` was accepted as a CSV declaration until round 2 measured what that costs: an HTTP
  200 `text/plain` reading `Service unavailable\r\nRetry later\r\n` was recorded `certified` with
  `columns: ["Service unavailable"]` and `row_count: 1`, and its single-line variant was *diagnosed*
  `empty_query_no_rows`. It is now `content_type_unspecific` — retained, uncertified, undiagnosed.
  `text/csv` and `application/csv` remain explicit declarations and still certify.
- **Bind numeric truth to the workbook's source file, never the estate.** List the bundle's `data/`
  directory before reusing an estate-wide constant. In the measured estate, most workbooks bound the
  9,994-row source (`SUM(Sales) = 2,297,200.8603`), but `book_7-3-LOWESS-Python` bound
  `Sample - EU Superstore.xls` (10,000 rows, `SUM(Sales) = 2,938,089.0615`, 21 columns and no
  `Postal Code`).
- **Bounded multi-state (P1):** baseline + one alternate per important parameter, pairwise-sampled — not
  a Cartesian explosion. `reference/<dashboard>/<state-slug>.png` is used from day one even when only
  `default` is populated, so multi-state drops in without re-architecting.

## Migration mode (builder ↔ validator contract)

The builder is told "feel free to improve the theme"; the validator "permits intent-preserving
redesigns." With no declared mode they can *reasonably disagree*. Every migration therefore declares a
**mode**, and both agents honour it:

- **`strict-fidelity`** — reproduce the look as closely as PBI allows; deviations are defects.
- **`intent-preserving`** *(default)* — faithful to intent + data; PBI-native improvements allowed.
- **`modernize`** — deliberately re-imagine in PBI idioms; fidelity graded on intent, not pixels.

## Secrets policy

- Nothing secret ever lands in `migration-spec.json` (it is the **shareable** artifact) — not a PAT,
  not a session token, not a signed image URL (itself a bearer credential). Only *intrinsic* workbook
  provenance (derived-from, path, revision) belongs in the spec.
- Runtime capture config (server URL, site content-URL, dashboard→view-LUID map, secret **names**)
  lives in a **local, git-ignored** capture config / the reference manifest — never the spec.
- Credentials are read by the **deterministic capture script directly** from env vars or a git-ignored
  `.env.local` (already ignored) — never passed through agent prompts, CLI args, URLs, or logs. Hold the
  short-lived `X-Tableau-Auth` token in memory only and sign out in `finally`. Use a least-privilege,
  POC-specific PAT and revoke it afterward. Tableau forbids concurrent sessions on one PAT — serialize
  capture invocations. `capture_tableau_oracle.py --workers 1..4` shares one login/session inside one
  invocation; it never creates a session per worker.

## Producer and consumer responsibilities

For timing and dispatch decisions, use the sole authoritative
[conversion, dispatch, and fidelity boundaries](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries).

The capture producer supplies the reference bundle and manifest to `pbi-report-builder` and
`pbi-migration-validator`. Both consume the **same immutable evidence**; neither may regenerate,
crop or annotate the originals. Any per-worksheet crops are producer outputs. The validator
**consumes the reference; it does not capture it**.

## Governance (source-data safety)

A reference screenshot is a picture of the source dashboard's data. **In this repo the sources are
public Tableau Public workbooks, so reference images are committed** as showcase material (kept
reasonably sized — downscale big infographic captures). The caution below applies when you **fork the
toolkit to migrate real customer dashboards**:

- In a customer fork, add `**/reference/` back to `.gitignore` so customer screenshots stay
  local; commit only curated, customer-agnostic before/after images.
- Never embed image bytes (base64) in the shareable spec — paths/metadata only.
- The capture bundle's scratch (`reference/_thumbnails/`, `reference/manifest.json`) is git-ignored
  here regardless.
- Confirm that sending screenshots to a configured vision model is permitted before doing so; protect
  any CI reference artifacts with access controls + short retention.

## Enterprise traps checklist (for the Server/Cloud providers)

> **Several of these are already solved** — in `scripts/capture_tableau_oracle.py`, which talks to the
> same REST endpoints against a live site. Reuse that code; do not reimplement it. Items below are
> marked ✅ where it ships a working answer.

- **Negotiate the REST API version** (`/api/<v>/serverinfo`) — don't hardcode; `vizWidth/vizHeight`
  needs newer versions.
- ✅ **429s / retry-backoff** — `capture_tableau_oracle.py` classifies transient (gateway 5xx, 429,
  connection reset) vs session-lost (`401002`, re-authenticates) vs credential
  (`FederatedDataSourceException`, never retried), with exponential backoff + full jitter honouring
  `Retry-After`, and a retry budget. **Server-side image caching** serving a stale render after a
  recent edit is still unaddressed.
- ✅ **Don't silently degrade** — the same script records `reauths`, `retries` and `retry_reasons` per
  view, on the stated principle that a capture which silently healed itself is indistinguishable from a
  clean one. Detecting *disabled image export / missing Read+download permissions* specifically is
  still open.
- **Record the PAT principal** — RLS can materially change what the reference shows.
- **Pin** workbook revision + extract-refresh time + declared `.twbx` SHA-256 for comparison;
  these recorded facts alone do not prove that a render depicts that snapshot.
- **Normalize** viewport/device layout, locale, timezone, fonts, DPI to the dashboard's **declared
  size** (the parser has it) or you get false "proportion" discrepancies from capture geometry alone.
- Treat dashboard **extensions / web objects / maps** as provider capability checks.
- ⚠️ `.twbx` result-cache `tmn:` columns decoding to `None` is not characterised yet and needs a
  fixture before this trap can be classified as decoder bug vs source limitation.
- A reference is only valid for the source it was captured from — **re-capture if the source changed**.

## Implementation status

- ✅ Governance gitignore; the public Playwright capture technique — `waitUntil: "domcontentloaded"`
  plus explicit `waitForTimeout` calls (Tableau Public never reaches `networkidle`, because of
  continuous background telemetry), dismiss the OneTrust cookie overlay
  (`#onetrust-reject-all-handler, #onetrust-accept-btn-handler`), fixed known viewport, full-page,
  and click by pixel coordinate rather than by text. Implemented in
  [`scripts/capture_tableau_reference.py`](../scripts/capture_tableau_reference.py) (`_CAPTURE_JS`),
  which is the authority; `pbi-migration-validator.agent.md` now points here rather than restating it.
- ⚠️ `scripts/capture_tableau_reference.py`: public-Playwright + embedded-thumbnail + manual providers,
  manifest writing, fail-closed default, `structural-only` flag. The Server-REST and
  authenticated-browser providers are **not wired here** and raise a clear error — but note the
  Server-REST **transport is already implemented and live-tested** in
  [`scripts/capture_tableau_oracle.py`](../scripts/capture_tableau_oracle.py) `--images`; only this
  provider's contract (provenance manifest + state-pinning) is outstanding (#194).
- ❌ Multi-state capture, numeric-oracle export, API-version negotiation, and the agent-file contract
  edits (builder input contract, orchestrator step-reorder, migration-mode declaration) are the next
  increments.

---
*Design credit: consensus of a two-model architecture review (Claude opus-4.8, GPT-5.6-sol),
2026-07-19. Gemini was attempted and returned empty output.*
