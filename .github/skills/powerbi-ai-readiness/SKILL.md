---
name: powerbi-ai-readiness
description: Make a Power BI semantic model answer natural-language questions correctly - descriptions, enumerated domains, model-level AI instructions (CustomInstructions), and the qnaEnabled switch that silently voids all of it. Use when a migrated or newly built semantic model needs to be prepped for Copilot / Fabric data agents, when writing or reviewing an ai-instructions.md, or when a Copilot answer is wrong and you suspect the model's AI metadata. Source-tool agnostic (Tableau, Qlik, Cognos to Power BI).
---

# Power BI AI readiness

Copilot and Fabric data agents never see your report. They see **model metadata plus the Prep-for-AI
config** and generate DAX from that. This skill covers the levers that are committable to Git, the two
scripts that stamp and audit them, the cache-first workflow for descriptions, and **what to write**.

## 0. Deliberate deviation: owned instruction stamping

**Owner decision #731: direct stamping is a bounded exception, not general Prep-for-AI authoring.**
Upstream `semantic-model-authoring` treats these artifacts as user-configured, draft-only. This repo
stamps only the default culture's `linguisticMetadata.CustomInstructions`, its own
`T2P_CustomInstructionsSha256` Culture annotation, the needed `ref cultureInfo`, and `settings.qnaEnabled`.
The versioned markdown is the editable source; the Modeling MCP cannot write this JSON key.
Decision: [local #731](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/731),
[upstream #72](https://github.com/microsoft/skills-for-fabric/issues/72) (stripping guidance),
[upstream #89](https://github.com/microsoft/skills-for-fabric/issues/89) (supported write path; reopen
the decision when it exists). Never strip linguistic metadata; preserve Entities, synonyms, unknown keys,
translations, descriptions and unrelated annotations. Never send `annotations: []` to the Modeling MCP:
it clears annotations, including ownership evidence.

- **Ownership.** A non-empty value without a valid marker is unowned: **refuse**. Only an operator's
  explicit `--adopt-existing <sha256>` may adopt text equal to the stripped markdown and the pin; an
  agent never adopts or replaces unowned text. The marker is the SHA-256 of the exact decoded string.
  Missing, duplicate, malformed or mismatching markers refuse; a marker with no `CustomInstructions`
  member is invalid. Empty text is never an AI-ready stamp.
- **Preservation.** Every byte outside the instruction value, marker, necessary `ref cultureInfo` and
  qna member is preserved (key order, escaping, whitespace, LF/CRLF, `///` text). BOMs, invalid UTF-8,
  malformed JSON and duplicate keys refuse. Markdown is normalized to LF and stripped; nothing else is.
- **Write safety.** All targets are validated before writing, staged, atomically replaced (culture,
  then model reference, then pbism) and restored on a caught failure. This is **not** a transaction:
  power loss, concurrent writers and persistent rollback failures are not covered. Use one writer on a
  closed Desktop model.
- **Hard gates.** Non-empty, at most 10,000 decoded characters, no unresolved explicitly marked
  table/field references (qualified pairs must resolve), valid JSON, `qnaEnabled` true. Style and the
  4,000-char lint are advisory. This checks explicit names, not whether the prose is right.
- **Seal.** `--check --strict --model <model> --md <md>` also requires stamped text == stripped md and
  marker == hash. Repeat it **after** the final reopen/save/refresh: lost ownership fails closed.

| Evidence | Permitted claim |
|---|---|
| Offline stamping and rollback tests | Disk stamping and byte preservation only, not Desktop openability or consumption |
| Historical 2026-07-30 publish of unmarked text | That older payload survived that publish; **not** marker survival |
| Desktop save, MCP export or service round-trip with the marker | **Unmeasured.** Never claim survival or Copilot obedience; re-seal after each |

AI data schema (including AI visibility), synonyms authoring, verified answers, semantic indexing,
"Approved for Copilot" and tenant/workspace Copilot/Q&A settings are **deferred** post-deploy work, not
inferred from the file gate. Pull service-authored state before redeploying local files, which can
replace Prep-for-AI state absent locally. Name what was deferred; do not call a model "Copilot verified".

## 1. The levers you can commit

| # | Lever | Where | Status |
|---|---|---|---|
| 1 | **Descriptions** on tables, columns, measures | `///` lines in `definition/tables/*.tmdl` | committable, audited |
| 2 | **Enumerated domains** ("One of: A, B, C") | inside those descriptions | committable, audited |
| 3 | **Synonyms** (`Entities`) | `linguisticMetadata` JSON | preserved byte-for-byte, never authored here; fold abbreviations into descriptions |
| 4 | **AI instructions** (`CustomInstructions`) | `definition/cultures/<lcid>.tmdl` | stamped under section 0 |
| 5 | **`qnaEnabled`** | `settings.qnaEnabled` in `definition.pbism` | committable, and **silently voids 1-4 if false** |

DAX Copilot reads roughly the **first 200 chars** of a description, so "One of: Onshore, Offshore" is
what resolves *"how did offshore do?"* to a filter ([Microsoft Learn](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data)).
Migrated models default to `qnaEnabled: false`, which makes Q&A ignore everything above; the stamper
sets it true and `--check` flags stamped-but-disabled models.

## 2. Storage

```
definition/cultures/<lcid>.tmdl
  cultureInfo <lcid>
      linguisticMetadata = {"Version": "2.0.0", "Language": "<lcid>", "CustomInstructions": "<markdown>"}
          contentType: json
```

`CustomInstructions` is a top-level sibling of `Version`/`Language`, not under `Entities`. Scaffold
`Version` is `2.0.0` (`4.2.0` is `definition.pbism`'s schema). The Modeling MCP culture `Update` cannot
reach this key, so the TMDL is edited directly. The markdown (`<migration>/ai-instructions.md`) is the
source; the culture TMDL is generated: edit the markdown, re-stamp. Stamping does not update an open
Desktop model, and whether it keeps `.pbi/cache.abf` valid is **unmeasured**: stamp last among
`definition/` edits, then reopen.

## 3. Run it

```bash
python scripts/check_ai_readiness.py <tree>/<slug> [--strict]      # description + domain audit
python scripts/set_ai_instructions.py --plan --model <*.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --model <*.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --check --strict --model <*.SemanticModel> --md <ai-instructions.md>
```

Use the scoped, explicit-md `--check --strict` as the hand-off gate; unscoped `--check` is an advisory
backlog counter. Exit codes: 0 pass/unchanged, 1 strict findings, 2 usage, 3 refused stamp. `--plan`
never writes. For a bundle always pass `--md` and declare all printed targets in **one** wrapper call:

```bash
python scripts/declare_generated_edit.py --bundle <bundle> \
  --targets pbip/<Model>.SemanticModel/definition/cultures/en-US.tmdl \
    pbip/<Model>.SemanticModel/definition/model.tmdl pbip/<Model>.SemanticModel/definition.pbism \
  --script <bundle>/_build/stamp_ai.py -- --model <model> --md <md>
```

The wrapper belongs to the host repo; copied skills can stamp without it. Package edits keep the host's
informational package contract, never a bundle declaration.

### Descriptions: cache first, no refresh

Reuse a model whose Import data is already cached; metadata work needs no source refresh. A missing
cache, an unproven binding, DirectQuery or a dirty Desktop is not permission to query sources or
discard work: **stop**.

1. **Read.** Open the model with its cache. Verify named rows, query only the domains you need
   (`EVALUATE VALUES('Table'[Col])`, read-only) and draft meaningful descriptions: business meaning,
   then unit/grain, then the enum domain. Never invent a domain. Close only a clean Desktop you own.
2. **Author offline.** `connection_operations` **ConnectFolder** on a copy or the `definition` folder
   loads metadata from TMDL with no Desktop, but `Update` there changes **memory only** (measured with
   Modeling MCP 1.0.0: reconnecting returned the original). Make all edits in one pass, then
   `ExportToTmdlFolder` to a **fresh private staging folder**, never the working definition (it would
   rewrite the whole model from memory and clobber newer disk edits).
3. **Transfer.** Disconnect. Copy only the requested `///` lines, each directly above its target, by
   exact-context edit of the current unchanged working file; refuse if the target changed. No blanket
   copy, no fallback. On a bundle, replay it through the declaration wrapper above (`--targets` the
   edited tables); never declare package edits.
4. **Verify without refreshing.** Reopen and check metadata and cached rows, then run
   `check_ai_readiness.py`. Do not auto-save or refresh to repair missing rows or stale handoff
   evidence: a read is not fresh-data proof, and the refresh/persistence gates elsewhere still apply.

Limits: current on-disk input, one writer, no concurrent-writer safety, no interception of an agent's
raw MCP calls. This is local metadata work, separate from service-side post-deployment requirements.

## 4. Writing good AI instructions

1. **A writing task, not engineering.** Ground every line in the real model: TMDL, extracted data,
   ground-truth totals. Do not mass-generate.
2. **Highest-signal tokens only.** Target ~1-3 KB; the stamper warns above 4,000 chars and fails at
   10,000. Say nothing the schema already shows (names, types, formats).
3. **Resolve ambiguity.** Map fuzzy terms to specific measures; state the default table, filter and
   period. Tell the agent to prefer the model's measures over implicit `SUM`/`AVERAGE`.
4. **Add "For Copilot"** for style and visuals; data agents use only the DAX guidance.
5. **Instructions are the only free-text lever reaching the DAX tool**; data-agent notes are ignored
   for semantic-model queries ([Learn](https://learn.microsoft.com/en-us/fabric/data-science/semantic-model-best-practices)).
   They complement, never replace, star schema, descriptions and explicit measures.
6. **Iterate from real questions.** Never state anything unverified against the model: a disconnected
   geometry table once shipped as "geography for the map". `unresolved_references()` fails the build on
   unknown `` `'quoted'` `` or `[bracketed]` names.

### Section template

The single source of truth for recommended sections. Drop any section that only restates metadata.

```markdown
# <Model name>
<1-3 sentences: what the model is, its grain, what questions it answers.>

## Grain and tables
- <fact table>: grain + role. <dimension/disconnected tables>: role (especially migration proxy tables
  the agent must NOT treat as dimensions).

## Business terminology and defaults        # the highest-value part
- "<fuzzy term>" means [<specific measure>], not [<other>].
- Default to <table/filter/period> when a question is ambiguous.

## Measure-naming conventions               # explain PATTERNS, not every measure
- Prefix/suffix conventions the migration introduced (e.g. CM = current month).

## Verified headline numbers                # optional: anchor to known-correct totals
- [<measure>] = <ground-truth value>.

## For Copilot (style + visuals)
- Answer length/tone; preferred/avoided chart types.

## Things to avoid
- Proxy tables that must not be grouped by; measures that must not be summed; "latest" = max date in
  the data, not today.
```

## 5. Migration idioms an agent will mishandle

Name these explicitly; they are the highest-yield part for a migrated model.

| Idiom | Tableau / Qlik / Cognos source | Tell the agent |
|---|---|---|
| Control/proxy tables | Parameters / island tables / prompt tables | not a dimension or calendar; never group or filter by it |
| "Latest" semantics | frozen extract / QVD snapshot / cube build date | latest = max date in the data, never the system date |
| Pre-scoped snapshot measures | `Latest*`/`Prior*`/`CM*` / set analysis / rolling queries | already period-scoped; do not re-aggregate across dates |
| Visual-geometry helpers | spiral X/Y, chart-position, layout items | not business metrics; never surface in an answer |
| Domain-narrowing filters | datasource filter / section access / package filter | state the surviving domain so totals have the right universe |

## 6. Evidence and limits

- A model round-trip showed text reached the service, **not** that Copilot obeys it. Verify with real
  questions before claiming it works.
- Consumption needs `qnaEnabled: true` and, per Microsoft, a semantic-model refresh after a
  Git/deployment change so the linguistic layer re-syncs.
- 100% description coverage with a fabricated reference is worse than 80% with none.

## 7. Reuse in another repo

Copy this folder: the scripts import nothing outside it and the bundled tests resolve imports relative
to themselves. `MIGRATION_TREES` at the top of each script lists the folders to scan; edit it for a
different layout. Host-repo fixtures are optional and their tests skip with a reason.

## Sources

[Semantic model best practices](https://learn.microsoft.com/en-us/fabric/data-science/semantic-model-best-practices),
[Prepare your data for AI](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-prepare-data-ai),
[Evaluate and improve Copilot answers](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data),
[tabulareditor.com](https://tabulareditor.com/blog/how-to-write-good-ai-instructions-for-a-semantic-model),
[Anthropic context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents),
[data-marc.com](https://data-marc.com/2025/06/04/automatically-populate-data-agents-with-semantic-model-synonyms/).

## No `allowed-tools` here, deliberately

The scripts run through `shell`; pre-approving it would remove the confirmation step for every command.
