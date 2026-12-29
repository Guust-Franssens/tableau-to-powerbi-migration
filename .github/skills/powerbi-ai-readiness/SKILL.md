---
name: powerbi-ai-readiness
description: Make a Power BI semantic model answer natural-language questions correctly - descriptions, enumerated domains, model-level AI instructions (CustomInstructions), and the qnaEnabled switch that silently voids all of it. Use when a migrated or newly built semantic model needs to be prepped for Copilot / Fabric data agents, when writing or reviewing an ai-instructions.md, or when a Copilot answer is wrong and you suspect the model's AI metadata. Source-tool agnostic (Tableau, Qlik, Cognos to Power BI).
---

# Power BI AI readiness

A model that renders correct visuals can still answer natural-language questions wrongly. Copilot and
Fabric data agents never see your report — they see **model metadata plus the Prep-for-AI config**, and
generate DAX from that. This skill covers the levers that are committable to Git, the exact storage
mechanism, the two scripts that stamp and audit them, and — the largest part — **what to write**.

## 0. Deliberate deviation: owned instruction stamping

**Owner decision #731: direct stamping is a bounded exception, not general Prep-for-AI authoring.**
The upstream `semantic-model-authoring` skill classifies these artifacts as user-configured and
provides draft-only guidance (`references/semantic-model-ai-readiness.md`, v0.3.19, lines 22–35,
104–108). This repository deliberately stamps only the default culture's
`linguisticMetadata.CustomInstructions`, its own `T2P_CustomInstructionsSha256` Culture annotation,
the necessary model culture reference, and `settings.qnaEnabled`. The versioned markdown is the
editable source; the Modeling MCP cannot write this JSON key.

Decision and re-evaluation: [local #731](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/731),
[upstream #72](https://github.com/microsoft/skills-for-fabric/issues/72) (older stripping guidance),
and [upstream #89](https://github.com/microsoft/skills-for-fabric/issues/89) (supported write path).
Reopen the decision when upstream supplies that write path; retain direct TMDL only as fallback.
Do not strip linguistic metadata. Preserve Entities, synonyms, unknown keys, translations, descriptions
and unrelated annotations; this exception does not authorize their creation or modification. Never
send `annotations: []` to the Modeling MCP: that clears annotations, including ownership evidence.

### Ownership, preservation and failure contract

- A non-empty existing value without a valid marker is **unowned: refuse**, even when identical to
  the markdown. No overwrite option exists. Only an operator's explicit
  `--adopt-existing <sha256>` can adopt an existing value that already equals the stripped markdown
  and the pin. Adoption changes the marker only within the culture; qna/ref prerequisites still apply.
  An agent/persona must never adopt or replace unowned text on its own.
- Markdown retains the original stamper's universal-newline semantics (CRLF/CR → LF), then
  `.strip()`. This normalization applies only to source markdown, never existing decoded
  instructions or model bytes; ownership always hashes the exact decoded stamped string.
- The single Culture annotation is `T2P_CustomInstructionsSha256 = "<64 lowercase hex>"`, hashing
  the **exact decoded instruction string**, not its JSON literal. Missing ownership on non-empty
  text, duplicate/malformed/mismatching markers refuse; a differing unowned value can never be adopted.
  An absent/empty value can be stamped, but an invalid marker still refuses.
  A marker with **no `CustomInstructions` member** is invalid, even if it contains SHA-256(empty).
  An explicitly present empty string with its correct marker can be initialized to non-empty text,
  but empty markdown/stamped text is never an AI-ready stamp and strict checks refuse it.
- Preserve every byte outside the instruction JSON value/member, marker annotation, necessary
  `ref cultureInfo` insertion and qna member. This includes key order, escaping, number lexemes,
  whitespace, LF/CRLF, trailing newline, `///` text and `contentType: json`. Reject BOMs, invalid
  UTF-8, malformed JSON (comments/trailing commas/non-finite constants included), and duplicate keys.
- Validate **all** targets before writing, stage sibling files, atomically replace each target and
  restore all prior replaced/created targets on a caught write failure. This is **not** a filesystem
  transaction: power loss, concurrent writers, persistent rollback I/O failures and cross-process
  all-or-none visibility are not established. Use one writer on a closed Desktop model; a rollback
  failure is a hard refusal requiring recovery, never a success.
  Replacement order is culture → model reference → pbism: all siblings must be staged before the
  first replacement, and Q&A activation is last, after the instruction/reference definition is ready.
  Tests observe every replace boundary and assert that order and caught-failure restoration.
  Intermediate filesystem prefixes can be visible; this does not promise cross-file observational
  atomicity or a filesystem transaction.
- Hard gates: non-empty text, at most **10,000 decoded characters**, no unresolved explicitly marked
  table/object references, valid JSON and `qnaEnabled is true`. Missing/unreadable pbism or model,
  translations-only culture, and an unsafe culture identifier refuse before writes. Style/4,000-char
  context-rot lints remain advisory. This checks explicit names, not semantic correctness of prose.
  Qualified references must resolve the **table-field pair**, not just two independently existing
  names; quoted/backticked table names, escaped apostrophes/brackets and adjacent unquoted
  qualifiers are checked. A plain flattened name set cannot establish a qualified pair.
  The declaration inventory reads direct table children only; words inside deeper expression
  text cannot create columns, measures or tables, or change a later declaration's owning table.
- `--check --strict --model <model> --md <md>` additionally requires stamped text == stripped md and
  marker == SHA-256(stamped text). Repeat **after** the final reopen/refresh/save: missing ownership
  after Desktop/MCP/service work must fail closed. Strict checks without explicit md retain legacy
  coverage compatibility; they are not the ownership/source seal. Repo-wide `--check` stays advisory.

### Evidence boundaries and deferred work

| Evidence | Permitted claim / limit |
|---|---|
| Offline direct positive/negative tests and caught-failure injections | ✅ Disk stamping, byte preservation and rollback for tested failures; not Desktop openability or consumption |
| Offline `TmdlSerializer` annotation parse (independent #731 plan review) | ✅ Parser accepts the marker; says nothing about saving/exporting it |
| Historical 2026-07-30 Fabric round-trip of instruction text | ✅ That older unmarked payload survived that publish only; **not** evidence for ownership-marker survival |
| Desktop save, Modeling MCP export, Fabric service round-trip with ownership marker | ⚠️ **Unmeasured**. Never claim survival or Copilot obedience; repeat the marker+md seal after each such flow |

AI data schema (including AI visibility), synonyms authoring, verified answers, semantic indexing,
Approved for Copilot, and tenant/workspace Copilot/Q&A settings remain **deferred**, not inferred from
the file gate. Pull and inspect service-authored state before redeploy: uploading local model files
can replace service-side Prep-for-AI state absent locally. A model refresh after deployment and real
questions are still required to assess consumption. #730's reload/cache experiment is separate;
do not pre-adopt a result or call this model "Copilot verified".

## Available scripts

| Script | What it does |
|---|---|
| `scripts/set_ai_instructions.py` | Stamps a migration's `ai-instructions.md` into the model's culture TMDL, forces `qnaEnabled: true`, lints the text, and reports/gates coverage (`--check [--strict] [--model]`) |
| `scripts/check_ai_readiness.py` | Audits TMDL description coverage per table/column/measure and flags categorical columns whose description does not enumerate its domain |

Both are standalone (`python <path>`), import nothing outside this folder, and locate the host repo by
walking up for a migration tree — so they work from the bundle, from a `scripts/` forwarding shim, or
from a copy in another repo.

## 1. The five levers you can commit

| # | Lever | Where it lives | Status |
|---|---|---|---|
| 1 | **Descriptions** on every table, column, measure | `/// ` lines in `definition/tables/*.tmdl` | ✅ committable, audited by `check_ai_readiness.py` |
| 2 | **Enumerated domains** on categorical columns ("One of: A, B, C") | inside those descriptions | ✅ committable, audited |
| 3 | **Synonyms** (linguistic schema `Entities`) | same `linguisticMetadata` JSON as #4 | Preserved byte-for-byte; never authored here. Fold abbreviation meanings into descriptions instead |
| 4 | **AI instructions** (`CustomInstructions`) | `definition/cultures/<lcid>.tmdl` | Stamped here by the deliberate exception in section 0, not general Prep-for-AI authoring permission |
| 5 | **`qnaEnabled`** | `settings.qnaEnabled` in `definition.pbism` | ✅ committable — **and the one that silently voids 1–4 if false** |

Why #2 matters specifically: DAX Copilot reads roughly the **first 200 chars** of each description, so
"One of: Onshore, Offshore" is what lets it resolve *"how did offshore do?"* to a filter rather than a
guess ([Microsoft Learn](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data)).

Why #5 matters: migrated models default to `qnaEnabled: false`. With it false the natural-language
surface ignores the linguistic metadata **and** the `CustomInstructions` entirely — you get a stamped
model, a green report, and zero effect. `set_ai_instructions.py` sets it to `true` when stamping and
flags any stamped-but-disabled model in `--check`.

### ⏸️ Not committable today (do these post-deploy, and say so)

| Item | Why it can't be a file |
|---|---|
| **AI data schema** | Lives in service LSDL; no stable file-authoring contract |
| **Verified answers** | Not Git-supported and requires report visuals — author after the report ships |
| **"Approved for Copilot" + semantic indexing** | Tenant/workspace runtime settings, not model files |

Listing these explicitly is part of the job: a migration that claims "AI-ready" without naming what was
deferred is overstating its own coverage.

## 2. Storage mechanism (and why the TMDL is edited directly)

```
definition/cultures/<lcid>.tmdl
  cultureInfo <lcid>
      linguisticMetadata = {"Version": "2.0.0", "Language": "<lcid>", "CustomInstructions": "<markdown>"}
          contentType: json
```

- `CustomInstructions` is a **top-level key of the linguistic-metadata JSON**, a sibling of `Version`
  and `Language` — not nested under `Entities`.
- Scaffold `"Version"` is **`2.0.0`**, matching Power BI's own culture output. `4.2.0` is
  `definition.pbism`'s version — a different schema. (Measured 2026-07-30: a model published with
  `4.2.0` still round-tripped intact, so this is correctness hygiene, not a fix for observed data loss.)
- **The Modeling-MCP culture `Update` surface cannot reach this key** (it exposes name / annotations /
  extendedProperties). Editing the TMDL directly is therefore the mechanism, not a shortcut.
- ⚠️ **"No XMLA refresh is required" is a claim about the WRITE, not about the cost.** Stamping needs
  no XMLA call to land on disk — but it does **not** update an already-open Desktop model
  (`pbip-model-refresh`: `reload` does not re-read edited TMDL, measured 2026-08-01), and whether it
  leaves the persisted `.pbi/cache.abf` valid is **UNMEASURED**. The one dated cache experiment we
  have changed `expressions.tmdl`, not a culture file, so it does not cover this case. Until that is
  settled, treat stamping as a **final** `definition/` edit — stamp, *then* reopen Desktop, refresh
  and save — so you pay any reload once at most.
- The markdown source is the editable artifact (`<migration>/ai-instructions.md`, two levels above the
  `.SemanticModel` folder); the culture TMDL is **generated**. Edit the markdown, re-stamp.

## 3. Run it

```bash
# audit description coverage + categorical domain enumeration
python scripts/check_ai_readiness.py <tree>/<slug>            # one migration
python scripts/check_ai_readiness.py <tree>/<slug> --strict   # exit 1 below 100% coverage
python scripts/check_ai_readiness.py --all                    # every migration

# stamp the instructions (also forces qnaEnabled: true) and lint them
python scripts/set_ai_instructions.py --plan --model <path to *.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --model <path to *.SemanticModel> --md <ai-instructions.md>
python scripts/set_ai_instructions.py --all                   # every migration that has an ai-instructions.md

# report / gate
python scripts/set_ai_instructions.py --check                                     # advisory, always exits 0
python scripts/set_ai_instructions.py --check --strict --model <*.SemanticModel> --md <ai-instructions.md>
```

**Use the scoped, explicit-md form as your hand-off gate, after final refresh/save.** `--check --strict` without `--model` scans every
migration tree, so it fails on any model that predates this layer — a repo-wide gate nobody can turn on
is a gate that never runs. `--model` narrows it to the model you just built, which is the one you are
actually accountable for. Advisory repo-wide `--check` still belongs in CI as a visible backlog counter.

`--check` prints, per model: char count, lint flags, and a loud warning for **stamped but
`qnaEnabled != true`** — the silent-no-op state.

Exit codes: **0** stamp/plan/unchanged or advisory/gate pass; **1** strict findings;
**2** CLI usage; **3** refused stamp (including caught I/O failures). `--plan` prints relative
added/changed targets and STAMP / NO_CHANGE; it never writes. No `--only` mode exists.
`--all` validates all eligible models before writing any; it never adopts.

For a bundle, always pass `--md`; the migration-layout default cannot locate bundle instructions.
Declare all changed targets printed by `--plan` in **one** host-repo wrapper call (paths below are
illustrative; use the actual default culture and complete target list):

```bash
python scripts/declare_generated_edit.py --bundle <bundle> \
  --targets pbip/<Model>.SemanticModel/definition/cultures/en-US.tmdl \
    pbip/<Model>.SemanticModel/definition/model.tmdl pbip/<Model>.SemanticModel/definition.pbism \
  --script <bundle>/_build/stamp_ai.py -- --model <model> --md <md>
```

The replay script calls this stamper **once** for the complete model. The wrapper snapshots all
listed targets, records every changed file and requires `check_migration_progress.py --tamper`
exit 0 in batch mode. An unlisted generated mutation must exit 1; a failed declaration/gate is not
a successful seal. Single-target `--target` remains compatible. This wrapper belongs to the host
repository, not the portable skill; copied skills can stamp without it. Package edits keep the
host's existing informational package contract, never a bundle declaration workaround.

### Setting the descriptions themselves (levers 1–2)

The scripts above *audit* descriptions and *stamp* instructions; they do not write descriptions. Write
them as exact-context edits of the current on-disk TMDL (step 3). The Modeling MCP is for **reading
only**: it must never write the working definition back (step 4).

1. `connection_operations` **ConnectFolder**, `folderPath` = the `…SemanticModel` folder. This loads
   the model **offline — no Power BI Desktop required** (it reads tables/measures/relationships
   straight from the TMDL). That is offline *metadata* only; it holds no data.
2. **Learn the real domains before you describe them.** Read the extracted data, or run a live
   `dax_query_operations` **Execute** → `EVALUATE VALUES('Table'[Col])` per categorical column (this
   needs a data-bearing model, e.g. Desktop, not the offline folder load). Never
   invent a domain list; an enumerated domain that does not match the data is worse than none.
3. Write each description as a `///` line directly above its object, by an exact-context edit of the
   **current on-disk** TMDL. Lead with business meaning, then unit/grain, then the enum domain for
   categoricals: `"Latest recorded Body Mass Index (kg/m²), as of the most recent date."` — not a raw
   formula dump. Remember only the first ~200 chars are read (§1).
4. Do **not** persist with `database_operations` **ExportToTmdlFolder** onto the working `definition`
   folder: it writes the whole in-memory model back and clobbers any newer on-disk edit. The MCP above
   is for reading and verifying only. If a separate export is ever unavoidable, write it to a fresh
   staging folder, never the working tree. (This skill cannot intercept an MCP call an agent makes anyway.)
5. Audit with `check_ai_readiness.py` (§3) before claiming done.

The edit, as a runnable example. The preimage includes the declaration, its line ending and the blank
line above it. A missing, changed, conflicting or duplicate target writes nothing and exits non-zero;
an exact, unique already-applied result is a no-op success, so the replay is idempotent. Unrelated
text is never touched. On a bundle, run it as the `--script` of the `declare_generated_edit.py`
wrapper above, naming the TMDL file as the target:

```python
from pathlib import Path


def replace_exact(path, old, new):
    p = Path(path)
    text = p.read_bytes().decode("utf-8")
    if old in text:
        if text.find(old) != text.rfind(old) or new in text:
            raise SystemExit(f"{p}: ambiguous or conflicting context; nothing written")
        p.write_bytes(text.replace(old, new).encode("utf-8"))
    elif text.find(new) < 0 or text.find(new) != text.rfind(new):
        raise SystemExit(f"{p}: target context not found or duplicated; nothing written")


replace_exact(
    "<Model>.SemanticModel/definition/tables/Sales.tmdl",
    "\n\n\tmeasure Total = SUM(Sales[x])\n",
    "\n\n\t/// Sum of x.\n\tmeasure Total = SUM(Sales[x])\n",
)
```

Match the file's line endings in `old`/`new`. Limits: it edits the current on-disk bytes only and is
not safe against a concurrent writer between its read and write.

## 4. How to write good AI instructions

### Principles

1. **It is a writing task, not an engineering one.** Do not mass-generate it. Ground every line in the
   real model — read the TMDL, the extracted data, the ground-truth totals.
2. **Highest-signal tokens only; beware context rot.** Recall of *any* single line drops as the text
   grows. Target **~1–3 KB of dense guidance**; `set_ai_instructions.py` warns above **4,000 chars**
   and hard-fails the Power BI cap at **10,000**. The cap is a ceiling, not a target.
3. **Say nothing the metadata already shows.** Names, data types, and format strings are already in the
   schema the agent receives. Write only what the schema *cannot* convey: conventions, defaults,
   business logic, intent.
4. **Resolve the ambiguities a user's phrasing leaves open.** This is the core value — map fuzzy
   business terms to specific measures, and state the default table/filter/period for a vague question.
5. **Add a "For Copilot" section for output and visualization style.** Data agents use only the DAX-gen
   guidance; Copilot uses the style/visual guidance too.
6. **Iterate from real questions.** Test with the questions the dashboard answers, watch where the agent
   guesses wrong, tighten. Record durable learnings back into this skill.

### What the agent actually consumes

Per [Microsoft Learn](https://learn.microsoft.com/en-us/fabric/data-science/semantic-model-best-practices),
the DAX-generation tool grounds itself in: model **schema**, object **descriptions**, **synonyms**,
numeric column **min/max**, **report-visual metadata**, and the **Prep-for-AI** config. Two consequences:

- **AI instructions are the only free-text lever that reaches the DAX tool.** Data-agent-level notes are
  **ignored** for semantic-model queries, so all model-specific guidance MUST live in
  `CustomInstructions` — never on the data agent.
- **Instructions complement, never replace, base metadata.** Keep doing the fundamentals: star schema,
  business-friendly names, a description on every object, hidden helper columns, explicit measures.

Without steering, agents invent **implicit measures** (raw `SUM`/`AVERAGE` over columns) and bypass the
carefully built DAX a migration produces. An explicit "prefer the model's measures" line is high-value
([data-marc](https://data-marc.com/2025/06/04/automatically-populate-data-agents-with-semantic-model-synonyms/)).

### Section template

This is the **single source of truth** for the recommended sections — a second copy elsewhere is how the
"Verified headline numbers" section went missing from one of them. Keep the headings; drop any section
that would only restate metadata.

```markdown
# <Model name>
<1–3 sentences: what the model is, its grain, and what questions it answers.>

## Grain and tables
- <fact table>: grain + role. <dimension/disconnected tables>: role (especially the proxy tables a
  migration produces, which the agent must NOT treat as dimensions).

## Business terminology and defaults        # resolve ambiguity — the highest-value part
- "<fuzzy term>" means [<specific measure>], not [<other>].
- Default to <table/filter/period> when a question is ambiguous.

## Measure-naming conventions               # explain PATTERNS, do not enumerate every measure
- Prefix/suffix conventions the migration introduced (e.g. CM = current month, T = turbine-filtered).

## Verified headline numbers                # optional: anchor the agent to known-correct totals
- [<measure>] = <ground-truth value> (so a wrong answer is self-evident).

## For Copilot (style + visuals)
- Answer length/tone; preferred/avoided chart types.

## Things to avoid
- Disconnected/proxy tables that must not be grouped by; measures that must not be summed/averaged;
  "latest" = max date in data, not today; etc.
```

### Patterns that work

- **Business terminology:** "'churn' = no purchase in 90 days"; "'sales' means `[Net Sales]`, never `[Gross Sales]`".
- **Metric preferences:** when several measures look similar, name the one to use ("for profitability use `[Contribution Margin]`, not `[Gross Profit]`").
- **Data-source routing:** which table to prefer for a kind of question ("for inventory, prefer `'Warehouse Inventory'` over `'Sales Orders'`").
- **Default groupings / time:** fiscal vs calendar, default period, default filter (e.g. completed orders only).
- **Clarification triggers:** when to ask the user to disambiguate (which region? which period?).
- **Prefer explicit measures:** tell the agent to use the model's measures rather than build implicit
  `SUM`/`AVERAGE` over raw columns — that is where the migrated logic lives.

### Anti-patterns

- A wall of prose, or a line-per-measure catalog (context rot; restates metadata).
- Restating data types / format strings / obvious column meanings.
- Generic BI advice with no reference to this model's real fields.
- **Anything you could not verify against the model.** Two real errors shipped this way: a disconnected
  spiral-geometry scaffold described as "geography for the map", and a comparison term borrowed from an
  entirely different migration. Instructions that name the wrong object are **worse than none** — they
  actively steer Copilot wrong. `unresolved_references()` now fails the build on this class of error;
  it only checks `` `'quoted'` `` and `[bracketed]` names, because those are the explicit claims.

## 5. Migration-produced idioms an agent will mishandle

Every BI-to-Power-BI migration leaves behind artifacts that look like dimensions but are not. Name them
explicitly in the instructions — this is the highest-yield section for a migrated model.

| Idiom | Tableau source | Qlik source | Cognos source | What to tell the agent |
|---|---|---|---|---|
| **Control / proxy tables** | Parameters → single-row `'* Parameter'` tables feeding a `[... Value]` measure | Variables and island (unlinked) tables | Prompt/parameter tables | "Not a dimension, not a calendar; never group or filter by it" |
| **"Latest" semantics** | `.hyper` extract frozen at a max date | QVD reload snapshot | Cube build date | "'latest'/'current' = the max date present in the data, never the system date" |
| **Pre-scoped snapshot measures** | `Latest*` / `Prior*` / `CM*` / `PM*` from table calcs | Set-analysis measures | Rolling-period query items | "Already period-scoped — do not re-aggregate across dates" |
| **Visual-geometry helpers** | Spiral X/Y, angle, thickness for IronViz-style charts | Chart-position expressions | Layout-only query items | "Visual helpers, not business metrics — never surface in an answer" |
| **Domain-narrowing filters** | Data-source-level `<filter>` elements | Section-access / reduction | Package-level filters | State the surviving domain, so totals are interpreted against the right universe |

Add a row when a new source tool teaches you one. The mechanism sections above are entirely Power BI —
this table is the only place source-tool specifics belong.

## 6. Evidence and limits

- ✅ **Historical unmarked text survived one publish, byte-for-byte.** Measured 2026-07-30: a model published via the Fabric items API
  round-tripped through `getDefinition` with `definition/cultures/<lcid>.tmdl` intact and the
  `CustomInstructions` payload exactly as stamped.
  This predates the ownership annotation; its survival remains unmeasured (section 0).
- ⚠️ **"Copilot obeys it" is NOT proven by that.** A round-trip shows the text reached the service, not
  that it changed an answer. Verify on your own model with real questions before claiming it works.
- ❌ **Two hard gates on consumption:** `qnaEnabled: true`, and — per Microsoft's guidance — a
  semantic-model **refresh after a Git/deployment change** so the linguistic layer re-syncs.
- **Coverage checks are necessary, not sufficient.** 100% description coverage with a fabricated
  reference in the instructions is worse than 80% with none.

## 7. Reusing this in another migration repo

Copy **this folder**. That is the whole contract — the two scripts import nothing outside it, and the
bundled tests import via `tests/conftest.py` relative to their own location, so they run wherever the
folder lands. There is no repo-root walk in the import path and no dependency on `scripts/`.

Adjust one thing: `MIGRATION_TREES` at the top of each script lists the folders to scan
(`examples`, `migrations/workbooks`, `migrations/datasources`). A repo with a different layout edits
that tuple. `host_root()` finds the owning repo by walking up for the first of those directories, so
nothing else is path-dependent.

Host-repo fixtures (an `examples/` corpus of real models) are optional: the tests that need them skip
with a reason rather than fail.

## Sources

- Microsoft Learn — [Semantic model best practices for data agent](https://learn.microsoft.com/en-us/fabric/data-science/semantic-model-best-practices) (query-processing flow; the DAX tool ignores data-agent-level instructions).
- Microsoft Learn — [Prepare your data for AI](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-prepare-data-ai) (AI instructions, AI data schema, verified answers).
- Microsoft Learn — [Evaluate and improve Copilot answers](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data) (descriptions, first ~200 chars).
- tabulareditor.com — [How to write good AI instructions for a semantic model](https://tabulareditor.com/blog/how-to-write-good-ai-instructions-for-a-semantic-model) (writing task; storage in `CustomInstructions`).
- Anthropic — [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (right altitude, context rot).
- rossmcneely.com — [Maximizing Power BI Copilot](https://rossmcneely.com/2025/11/17/maximizing-power-bi-copilot-a-data-analyst-guide-to-ai-ready-semantic-models/) (fundamentals + instruction content categories).
- data-marc.com — [Automatically populate data agents with semantic model synonyms](https://data-marc.com/2025/06/04/automatically-populate-data-agents-with-semantic-model-synonyms/) (steer to explicit measures).

## No `allowed-tools` here, deliberately

Both scripts run through `shell`. Pre-approving it in frontmatter would remove the confirmation step
for every command this skill runs, which GitHub explicitly warns against; the one-time approval prompt
is cheap and is the only thing standing between a skill and unattended shell access.
