---
name: powerbi-ai-readiness
description: Make a Power BI semantic model answer natural-language questions correctly - descriptions, enumerated domains, model-level AI instructions (CustomInstructions), and the qnaEnabled switch that silently voids all of it. Use when a migrated or newly built semantic model needs to be prepped for Copilot / Fabric data agents, when writing or reviewing an ai-instructions.md, or when a Copilot answer is wrong and you suspect the model's AI metadata. Source-tool agnostic (Tableau, Qlik, Cognos to Power BI).
---

# Power BI AI readiness

Copilot and Fabric data agents see **model metadata plus the Prep-for-AI config**, never your report,
and generate DAX from that. Five levers are committable to Git: (1) **descriptions** as `///` lines in
`definition/tables/*.tmdl`, (2) **enumerated domains** inside them ("One of: Onshore, Offshore"; only
the first ~200 chars are read), (3) **synonyms** (`Entities`, preserved byte-for-byte, never authored
here), (4) **AI instructions** (`CustomInstructions`) and (5) **`qnaEnabled`** in `definition.pbism`,
which **silently voids 1-4 when false** (migrated models default to false).

## 0. Deliberate deviation: owned instruction stamping

**Owner decision #731: direct stamping is a bounded exception, not general Prep-for-AI authoring.**
Upstream `semantic-model-authoring` treats these artifacts as user-configured, draft-only. This repo
stamps only the default culture's `linguisticMetadata.CustomInstructions` (a top-level sibling of
`Version`/`Language` in `definition/cultures/<lcid>.tmdl`), its own `T2P_CustomInstructionsSha256`
Culture annotation, the needed `ref cultureInfo`, and `settings.qnaEnabled`. The markdown
(`<migration>/ai-instructions.md`) is the editable source; the Modeling MCP cannot write this key.
Decision: [local #731](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/731),
[upstream #72](https://github.com/microsoft/skills-for-fabric/issues/72),
[upstream #89](https://github.com/microsoft/skills-for-fabric/issues/89) (reopen when a supported
write path exists). Never strip linguistic metadata; preserve Entities, synonyms, unknown keys,
translations, descriptions and unrelated annotations. Never send `annotations: []` to the Modeling MCP:
it clears the ownership evidence.

- **Ownership.** A non-empty value without a valid marker is unowned: **refuse**. Only an operator's
  explicit `--adopt-existing <sha256>` may adopt text equal to the stripped markdown and the pin; an
  agent never adopts or replaces unowned text. The marker is the SHA-256 of the exact decoded string.
  An absent or empty value can be stamped first time, but an invalid marker (duplicate, malformed,
  mismatching, or present without a `CustomInstructions` member) refuses even then; so does a non-empty
  value with no marker. Empty text is never an AI-ready stamp.
- **Preservation.** Every byte outside the instruction value, marker, needed `ref cultureInfo` and qna
  member is kept (key order, escaping, whitespace, LF/CRLF, `///`). BOMs, invalid UTF-8, malformed JSON
  and duplicate keys refuse. Markdown is normalized to LF and stripped; nothing else is.
- **Write safety.** All targets are validated first, staged, atomically replaced (culture, model
  reference, pbism) and restored on a caught failure. This is **not** a transaction: power loss,
  concurrent writers and persistent rollback failures are not covered; a rollback failure is a hard
  refusal needing recovery. One writer, closed Desktop. Missing/unreadable pbism or model,
  translations-only culture and unsafe culture ids refuse before writes.
- **Hard gates.** Non-empty, at most 10,000 decoded chars, no unresolved explicitly marked
  table/field references (qualified pairs must resolve), valid JSON, `qnaEnabled` true. Style and the
  4,000-char lint are advisory. This checks explicit names, not whether the prose is right.
- **Evidence.** Offline tests prove disk stamping and byte preservation only. A 2026-07-30 publish
  kept an older *unmarked* payload. Marker survival across Desktop save, MCP export or service
  round-trip is **Unmeasured**: never claim it, nor Copilot obedience; re-seal after each.
- **Deferred, post-deploy:** AI data schema (including AI visibility), synonyms authoring,
  verified answers, semantic indexing, "Approved for Copilot" and tenant/workspace Copilot/Q&A
  settings. Pull
  service-authored state before redeploying local files. Never call a model "Copilot verified".

Stamping does not update an open Desktop model and its effect on `.pbi/cache.abf` is unmeasured: stamp
last among `definition/` edits, validate with `check_datamodel.py <SemanticModel>` (exit 0), then reopen.

## 3. Run it

```bash
python scripts/check_ai_readiness.py <tree>/<slug> [--strict]      # description + domain audit
python scripts/set_ai_instructions.py --plan --model <*.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --model <*.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --check --strict --model <*.SemanticModel> --md <ai-instructions.md>
```

The scoped `--check --strict --model <model> --md <md>` is the hand-off **seal**: it also requires stamped text == stripped
markdown and marker == hash. Repeat it **after** the final reopen; lost ownership fails closed. Unscoped
`--check` is an advisory backlog counter. Exit codes: 0 pass, 1 strict findings, 2 usage, 3 refused
stamp; `--plan` never writes. For a bundle always pass `--md` and declare every printed target in one
host-repo wrapper call (package edits are never declared this way):

```bash
python scripts/declare_generated_edit.py --bundle <bundle> \
  --targets pbip/<Model>.SemanticModel/definition/cultures/en-US.tmdl \
    pbip/<Model>.SemanticModel/definition/model.tmdl pbip/<Model>.SemanticModel/definition.pbism \
  --script <bundle>/_build/stamp_ai.py -- --model <model> --md <md>
```

### Descriptions: cache first, no refresh

Reuse a model whose Import data is already cached; metadata work needs no source refresh. A missing
cache, unproven binding, DirectQuery or dirty Desktop is not permission to query sources or discard
work: **stop**.

1. **Read.** Open the cached model, verify named rows, run only read-only domain queries
   (`EVALUATE VALUES('Table'[Col])`) and draft descriptions: business meaning, then unit/grain, then the
   enum domain, e.g. `Latest recorded Body Mass Index (kg/m²), as of the most recent date.` Never invent
   a domain. Close only a clean Desktop you own.
2. **Edit directly.** Single writer, Desktop closed. Keep a private copy of each original outside the
   package. Change only the `///` block directly above one unique, unchanged declaration in
   `definition/tables/*.tmdl`, at that declaration's indent; write nothing if the declaration is
   missing, duplicated or changed. Confirm the diff is description lines only. No MCP write and no
   `ExportToTmdlFolder` onto the working definition (it rewrites the whole model from memory). On a
   bundle, replay it through the wrapper above with `--targets` the edited tables; package edits are
   never declared.
3. **Validate before reopening.** After all edits, `python scripts/check_datamodel.py
   <path-to-model.SemanticModel>` (default parser) must exit 0. If it fails or the parser is
   unavailable, stop before opening: undo only your own edit if the file still matches what you wrote,
   otherwise stop for a human. Never restore a whole file. A pass does not rule out every problem.
4. **Verify read-only.** Reopen, confirm each object's `Description` via MCP `Get` and check cached rows.
   Audit `fabric/` layouts with `check_ai_readiness.py` above; for bundles inspect `ai-descriptions`
   in `python scripts/check_unit.py <bundle> --scope model`. Never Save or Refresh to clear a stale
   cache or missing rows. Stop and report the gap. Cached reads do not replace source or handoff proof.

Limits: current on-disk input, no concurrent-writer safety, no interception of raw MCP calls. Local
metadata work, separate from service-side post-deployment requirements.

## 4. Writing good AI instructions

A writing task, not engineering: ground every line in the real model (TMDL, extracted data, verified
totals). Aim for ~1-3 KB (warn above 4,000 chars, fail above 10,000) and say nothing the schema already
shows. Resolve ambiguity: map fuzzy terms to specific measures, state the default table/filter/period,
tell the agent to prefer the model's measures over implicit `SUM`/`AVERAGE`. Add a "For Copilot"
section for style (data agents use only the DAX guidance). Instructions are the only free-text lever
reaching the DAX tool, and complement, never replace, descriptions and star schema
([Learn](https://learn.microsoft.com/en-us/fabric/data-science/semantic-model-best-practices)).
Never state anything unverified: a disconnected geometry table once shipped as "geography for the
map"; `unresolved_references()` fails on unknown `` `'quoted'` `` or `[bracketed]` names.

### Section template

The single source of truth for sections; drop any that only restate metadata.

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

Name these in the instructions (Tableau / Qlik / Cognos source): **control tables** (parameters, island
tables, prompts: never group or filter by them); **"latest"** (frozen extract, QVD, cube date: max date
in the data, never the system date); **pre-scoped snapshot measures** (`Latest*`/`CM*`/set analysis:
do not re-aggregate across dates); **visual-geometry helpers** (spiral X/Y, layout items: never surface
them); **domain-narrowing filters** (state the surviving domain so totals have the right universe).

## 6. Limits and reuse

Coverage is necessary, not sufficient: 100% descriptions with a fabricated reference is worse than 80%
with none. Consumption needs `qnaEnabled: true` and, per Microsoft, a refresh after a Git/deployment
change. To reuse elsewhere, copy this folder: the scripts import nothing outside it; edit
`MIGRATION_TREES` for a different layout.

Sources: [Prepare your data for AI](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-prepare-data-ai),
[Evaluate Copilot answers](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data),
[tabulareditor.com](https://tabulareditor.com/blog/how-to-write-good-ai-instructions-for-a-semantic-model),
[data-marc.com](https://data-marc.com/2025/06/04/automatically-populate-data-agents-with-semantic-model-synonyms/).
No `allowed-tools` here, deliberately: pre-approving `shell` would drop the confirmation step.
