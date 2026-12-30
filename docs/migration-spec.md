# migration-spec.json — schema guide

`scripts/parse_tableau.py` parses a Tableau `.twb`/`.twbx` workbook into `migration-spec.json`, a
normalized intermediate representation. This is the contract between the deterministic parser and
the two LLM subagents (`pbi-semantic-builder`, `pbi-report-builder`). Formal schema:
[`migration-spec.schema.json`](./migration-spec.schema.json) (JSON Schema draft-07, validated by the
parser itself via `jsonschema` before it writes the file).

## Why a separate intermediate representation

Tableau's `.twb` XML is deeply nested, uses internal names that are meaningless out of context
(`[Calculation_5871029]`), and separates "what a shelf references" (a `column-instance`, e.g.
`[sum:CDD_0_1:qk]`) from "what that instance actually is" (base column `[CDD_0_1]` + `Sum`
derivation). Parsing this correctly once, in code, and handing subagents a clean normalized JSON is
far more reliable than asking an LLM to re-derive this structure from raw XML on every run.

## Top-level shape

| Key | Purpose |
|---|---|
| `parameters` | Tableau's `Parameters` pseudo-datasource — user-facing controls (e.g. the city selector) |
| `data_sources` | Tables, joins, fields (columns + calculated fields) per Tableau datasource |
| `worksheets` | One Tableau worksheet = mark type + shelf encodings + filters + reference lines |
| `dashboards` | Recursive zone tree (Tableau's actual `<zones>` layout) + cross-worksheet actions |
| `theme` | Best-effort aggregated palette — a starting point, not an authoritative theme |
| `limitations_encountered` | Parser-written; sealed once packaged, so later limitations are reported, not appended |

## Field-level notes (grounded in the EEA "Urban Adaptation" sample workbook)

- **Stable synthetic `id`s everywhere.** Tableau internal names collide or are opaque
  (`[Calculation_-6493909170053079029]`); every object gets a parser-assigned id so subagents
  cross-reference unambiguously.
- **`referenced_fields` + `is_lod` / `is_table_calc`.** Detected via formula pattern
  (`{FIXED...}`/`{INCLUDE...}`/`{EXCLUDE...}` for LOD; `WINDOW_*`/`RUNNING_*`/`INDEX()`/`RANK()` for
  table calcs). The EEA workbook has neither — its 94 calculated fields are all row-context
  conditional/string logic or simple `SUM(x)*100`-style aggregations — but the flags exist because
  real customer workbooks will likely have both.
- **`reshape_hint: "pivot_derived"`.** The EEA workbook's source data was cross-tab shaped, so
  Tableau auto-pivoted it into generic `[Pivot Field Names]`/`[Pivot Field Values]` columns, and ~15
  calculated fields re-derive real category/date labels by string-matching the pivoted field name
  (`IF CONTAINS([Pivot Field Names],'aseline') THEN 'Baseline'...`, `LEFT([Pivot Field Names],3)`,
  `DATE(DATEPARSE(...))`). These are flagged so `pbi-semantic-builder` handles the reshape in Power
  Query (`Table.Unpivot` + conditional columns) instead of replicating brittle string-parsing as DAX
  calculated columns — cleaner and matches where the transform actually belongs.
- **Parameter-equality filter idiom.** Recurring pattern: a calculated field
  `IF [Parameters].[Parameter 1] = [NAME] THEN [NAME] END`, then filtered to exclude nulls. This is
  Tableau's workaround for "show only the selected city." In Power BI this collapses entirely — a
  native single-select slicer on the `Name` dimension does the same job with no calculated column.
  Flagged via the filter's `note` field so the semantic builder doesn't waste a DAX measure recreating
  a workaround PBI doesn't need.
- **`reference_lines`.** Several worksheets (e.g. `CDD_0_1`) are Tableau's classic
  "scatter point + Min/Max/Average reference line" trick used to fake a gauge (Tableau has no native
  gauge mark). This maps cleanly and *better* to Power BI's native **Gauge visual**
  (Value / Minimum / Maximum / Target) — a fidelity improvement, not just a workaround.
- **`worksheets[].measure_names_values_pivot`.** Tableau's built-in "Measure Names/Measure Values"
  virtual pivot (dragging the `Measure Names` pseudo-dimension onto rows/columns/label so
  `Measure Values` can carry N real measures side by side) has no backing datasource field and no
  direct Power BI equivalent. The EEA workbook uses it on 5+ worksheets (e.g. the "Forest Fires"
  chart, which pivoted 5 raw `Fire Perc *` measures this way). Rather than leaving it as an opaque
  `UNRESOLVED:[:Measure Names]` shelf/filter reference for a subagent to reverse-engineer, the parser
  detects the idiom and resolves the real field ids straight from the accompanying "Measure Names"
  filter's member list (`{"axis": "columns", "pivoted_field_ids": ["fld....", ...], "note": "..."}`).
  `pbi-report-builder` should bind each resolved field directly onto the target visual (e.g. one
  Y-axis field per measure on a clustered column chart) instead of trying to recreate a literal pivot
  column. `pivoted_field_ids` is empty when no resolvable filter was found (e.g. the idiom is used
  purely for text-table labeling) — that case needs a manual look at the worksheet's shelves/tooltip.
- **`published_datasource` (Tableau PUBLISHED data sources).** Present only when a workbook merely
  *points at* a server-side datasource (connection `class: sqlproxy` + a datasource-scoped
  `<repository-location>`). Two things follow, and both are easy to get wrong:
  - **The workbook is an incomplete source of truth.** That datasource's connection details, custom SQL
    and calculated-field formulas live on Tableau Server/Cloud, *not* in the `.twb`. Calcs the author
    added on top of it *do* appear, so the gap is partial and silent. Export the `.tds`/`.tdsx` and
    parse it too — `parse_tableau.py` accepts both (a `.tds` has `<datasource>` as its root and simply
    yields no worksheets/dashboards).
  - **`key` is a stable dedup identity** (`<site>/<name>`, lowercased, excluding revision + host).
    One published datasource usually feeds MANY workbooks. When a shared model is explicitly
    commissioned, they bind to **one Power BI semantic model**, not a near-duplicate each time;
    otherwise the pointer is a dependency, not a delivery request.
    `scripts/published_datasource_registry.py` indexes this key across all migrations so the
    orchestrator can reuse an existing model. The name is resolved from `derived-from` → connection
    `dbname` → `repository-location@id`, in that order, because `@id` can go stale: a real Tableau
    Cloud workbook was found carrying `id='new'` after its datasource was renamed to `dandan003`, and
    keying on `@id` would have split one shared datasource into two keys. `name_source` records which
    attribute won and `id_attribute` preserves the raw (possibly stale) `@id` for audit.
- **`connection.mode`.** The EEA workbook's 7 datasources are all `.hyper` extracts (`mode: extract`,
  no live DB) — real rows must be pulled from the embedded `.hyper` file via `tableauhyperapi` (see
  `scripts/extract_hyper_data.py`). Real-world workbooks may have `mode: live` connections instead;
  the schema supports both without changing shape.
- **Raw physical relation evidence.** The parser preserves each leaf relation's raw `table`
  and `connection` attributes in `tables[].table` and `tables[].connection`, when present.
  `connection.connections[].name` preserves the containing named-connection's exact name.
  `tables[].name` remains the Tableau alias; it is not a physical navigation target. Connection
  schemas are never backfilled from relations, and equal table aliases on different legs remain
  separate evidence.

  These optional fields do not change JSON-schema validity. Although reconstructed live-source
  probes are retired, **`preflight_source_credentials.resolve_probe_scope` and source-key hashing
  still apply**: `package_data_access.package_spec_facts` uses `_classify_legs` / `_leg_key` to
  derive the direct-source identities carried by `data-access.json`.

  Ordinary relations bind by exact `tables[].connection` to a unique named leg; a missing reference
  is allowed only for a single-leg datasource. Physical identifiers, not Tableau aliases, supply
  candidate table names. An unqualified table needs that leg's explicit schema. Two-/three-part
  identifiers supply the effective schema, require a recorded database, and refuse ambiguous or
  conflicting database evidence. All ordinary candidates for a leg must resolve to one schema.
  Unsupported connectors, unsafe identifiers or ambiguous bindings remain unresolved, not guessed.
  Custom-SQL candidates retain their datasource-wide identity policy; this does not authorize
  executing custom SQL through automatic refresh.

  `_key_from_resolved_scope` hashes the connector/endpoint identity, including effective schema
  and sorted unique `ordinary_tables` when resolved (`null` on resolution failure). Class/server
  are case-folded; database/schema and connector-specific warehouse/role or HTTP path retain exact
  trimmed values; port participates when present. Sorted-key compact JSON is SHA-256 hashed into
  `source-key:<first-16-hex>`. Duplicate keys refuse rather than collapsing legs. These keys are
  **identity, not connectivity proof**. Real-data proof now comes from named-canary refresh of the
  shipped model (see [`live-source-reachability`](../.github/skills/live-source-reachability/SKILL.md)).
- **`dashboards[].zones.type == "layout-floating"`.** Tableau dashboards built entirely from
  "Floating" (freeform, absolute-position) containers serialize `<zones>` as N flat sibling `<zone>`
  elements with no wrapping root container at all — unlike a "Tiled" dashboard's single nested root
  zone (`layout-basic`/`layout-flow`). The parser detects this (>1 top-level `<zone>`) and synthesizes
  a `layout-floating` root whose `children` are each top-level zone, so no sibling is silently dropped.
  Seen on all 3 dashboards of the Superstore sample workbook (one had 23 flat sibling zones). Treat
  each child's `x`/`y`/`w`/`h` as independently absolute, not nested-relative.
- **Parameter-control zones (`type: "parameter"`, aliased from Tableau's raw `paramctrl`) resolve
  their `field_id` from the zone's `param` XML attribute** (e.g. `[Parameters].[Insight 1 (copy)]`),
  looked up against the already-parsed `parameters[]` list — the same stale-internal-name caveat as
  calculated fields applies (see the parameter-equality idiom note above): resolve through `field_id`,
  never the raw name text. A zone's raw `bitmap` type is likewise aliased to `image`.

## Validation

The parser validates its own output against `migration-spec.schema.json` before writing the file —
fail fast on a malformed spec rather than handing broken input to an LLM subagent.

```bash
python scripts/parse_tableau.py <workbook>.twbx -o migration-spec.json
python -c "import json, jsonschema; s=json.load(open('docs/migration-spec.schema.json')); jsonschema.validate(json.load(open('migration-spec.json')), s)"
```
