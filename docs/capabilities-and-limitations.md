# Tableau → Power BI Migration: Capabilities & Limitations

**Answers the question**: "Are there AI tools that can help migrate dashboards from Tableau to
Power BI, and what are their limitations?"

This is a grounded, evidence-based answer, not a generic claim. Most examples below come from actual
end-to-end runs of this toolkit against **16 real, publicly available Tableau Public workbooks** (every
folder under `examples/`), ranging from a 7-worksheet KPI dashboard to a 91-worksheet enterprise
navigation app, plus IronViz infographics and custom-geometry charts. The known-limits section also
cites later field evidence from a 44-unit customer estate where the hardest report-layer migrations
exposed gaps the public examples did not. Where a specific behavior was observed on a specific
workbook or unit, that source is cited so the claim is checkable.

## What the pipeline does automatically

1. **Structural extraction (deterministic, reliable).** `scripts/parse_tableau.py` captures every data
   source, field, calculated-field formula, worksheet encoding, dashboard layout element, and reference
   line from the raw `.twb` XML into a normalized `migration-spec.json`. This runs with zero manual
   effort on all 16 workbooks and is covered by a 48-test `pytest` suite, so it is the reproducible
   foundation the fuzzy AI steps build on.
2. **Real data extraction from `.hyper` extracts.** `scripts/extract_hyper_data.py` pulls actual row
   data out of packaged extracts via `tableauhyperapi`, so a migrated model shows real numbers rather
   than just a correct-looking empty shell (used, for example, on `eea-urban-adaptation`).
3. **Calculated-field translation to DAX, including the hard cases.** The `pbi-semantic-builder` agent
   translates Tableau formulas to DAX measures, calculated columns, or Power Query reshapes, guided by
   `docs/tableau-dax-translation-guide.md`. This is no longer just string logic and conditionals:
   - **FIXED LOD expressions** are exercised and translated (for example the per-shipment profit-ratio
     FIXED LOD in `shipping-kpis`, and LOD logic in `health-tracker`).
   - **Table calculations** are exercised and translated (LOOKUP first/last and running INDEX in
     `tale-of-100-entrepreneurs`; WINDOW/RANK-style quad-axis calculations in `quadruple-axis-charts`).
   - **What-If parameters** become native Power BI what-if parameters (three of them driving a live
     Sales-vs-Compensation calculator in `sales-commission-model`).
4. **Recognizing and upgrading Tableau workarounds, not just transliterating them.** The AI simplifies
   Tableau-specific tricks into more idiomatic, more capable Power BI equivalents:
   - Tableau's classic "scatter point + reference lines" fake-gauge trick was upgraded to Power BI's
     native Gauge visual in `eea-urban-adaptation` (a fidelity improvement, not a workaround).
   - A recurring "select one value" parameter workaround collapsed into a single native slicer, and
     cross-tab pivot re-derivation was moved into Power Query reshaping instead of brittle DAX
     string-parsing (both in `eea-urban-adaptation`).
   - Bucketed conditional coloring (GOOD/OK/BAD in `shipping-kpis`, 4-bucket quota attainment in
     `sales-commission-model`) is reproduced with Power BI conditional formatting.
5. **Reusing verified PBIR JSON instead of guessing.** The `pbi-report-builder` agent draws on the
   `.github/pbi.kb/` visual cookbook (27 known-good `visual.json` templates harvested from real
   migrations) so structurally unusual visuals are built from proven encodings rather than
   invented ones.
6. **Preparing the model for AI/Copilot.** The
   [`powerbi-ai-readiness`](../.github/skills/powerbi-ai-readiness/SKILL.md) skill.
   `check_ai_readiness.py` reports description coverage across tables, columns, and measures and flags
   categorical columns that do not enumerate their domain values; `set_ai_instructions.py` stamps the
   model's AI instructions into its culture TMDL and forces `qnaEnabled: true`. Getting to near-100%
   coverage is a required final phase of `pbi-semantic-builder`, so the generated model can answer
   Power BI Copilot / natural-language questions. What that does **not** prove is covered in the
   skill's [bounded stamping policy](../.github/skills/powerbi-ai-readiness/SKILL.md#0-deliberate-deviation-owned-instruction-stamping):
   direct stamping deliberately differs from upstream guidance; historical text round-trip evidence
   does not prove ownership-marker survival or Copilot obedience, and consumption still requires
   a post-deploy refresh and validation with real questions.
7. **Full traceability.** Every parser decision is recorded in a structured `limitations_encountered`
   list; later translation choices and simplifications are reported as limitations. Nothing is silently guessed.

## What needs human validation, every time

The most important finding across all 16 runs: **structural validation is necessary but nowhere near
sufficient.** A file that opens cleanly in Power BI Desktop can still show the wrong number. Two
structurally different validation passes are needed, and each catches bugs the other cannot. This is
why the pipeline has a dedicated, read-only `pbi-migration-validator` agent whose only job is to
critique the built report against the Tableau original.

### Pass 1: "Does it open?" (file-format mechanics)

Hand-authoring Fabric TMDL (rather than going through the modeling MCP or Desktop's native save path)
surfaces issues that only appear when the file is actually opened, not from reading it:

- Placeholder values left in the `.pbip` schema version.
- TMDL indentation/formatting errors that Desktop's parser rejects.
- Multi-line DAX expression formatting Desktop will not accept.
- Measures whose names collide with their underlying columns (a Tabular naming-uniqueness rule that
  only surfaces on model commit).

These are file-format mechanics, not migration-logic problems. A "does the PBIP open without crashing"
check catches this class quickly. The `pbi-migration-validator` and the official
`powerbi-report-author validate` step handle the structural layer, but see the warning below: they pass
many defects that only surface with data in Desktop.

### Pass 2: "Is it right?" (figure-by-figure fidelity)

A systematic, figure-by-figure comparison against the source Tableau dashboard, checking both the
visual and the underlying numbers via live DAX queries, finds real bugs a clean open never surfaces.
Concrete classes seen across migrations:

- **Format-scale bugs that silently multiply by ~100x.** A percentage-scale measure (for example a
  value of `12.83` meaning "12.83%") given a `0.00%` display format shows the wrong number and throws
  no error. Easy to introduce when Tableau bakes the `* 100` or `/ 100` into the formula while Power BI
  keeps formatting separate (seen in `eea-urban-adaptation`).
- **Wrong or redundant field projection.** A table visual projecting an extra/wrong field, crowding out
  the value column it actually needed (seen in `eea-urban-adaptation`).
- **Systematic DAX-pattern bugs at scale.** In `airline-alliance-activity` (91 worksheets, 4 pages,
  108 measures), 58 comparison measures used the illegal compact filter `'Table'[Col]=[Measure]`. It
  deserializes fine and only fails in Desktop; the fix was hoisting each to a VAR. One structural
  mistake repeated 58 times is exactly what a figure-by-figure pass with live queries catches.
- **Source-workbook quirks that must be preserved, not "fixed."** A duplicated/unreachable branch in
  one EEA source formula, and the Expected-minus-Actual delay convention in `shipping-kpis`, were
  reproduced faithfully and flagged back rather than silently corrected. Whoever owns the source
  workbook should decide whether those are intentional.

**Practical implication:** "the model loaded and the report renders" is not a fidelity check. The
reliable way to catch scaling/format/field-projection bugs is to pick a concrete filter value (one
city, one shipment, one company), open the original and the migrated report side by side, and compare
every visible number. Doing this with more than one independent reviewer (or model) surfaces more than
a single pass does.

> **Structural validation is necessary, not sufficient.** `powerbi-report-author validate` and TMDL
> deserialization pass many defects that only appear in Desktop with data (field-parameter
> `sourceColumn` bracketing, the `'Table'[Col]=[Measure]` error above, flat-lined trend measures). A
> page is not "done" until it is verified in Desktop against real data.

## Known limitations and honest gaps

- **Tableau Set support depends on the set and its reference shape.** Upstream engine 2.448.0
  added member-list and condition Sets alongside existing Top-N support. Its regression tests
  cover boolean model columns and PBIR filter bindings; range Sets remain unsupported. On
  **2.454.0**, our public `tests/fixtures/issue-185-set-filter.twb` gets a boolean
  `Technology Set` model column (`NOT(EXACT('tails.csv'[Technology], "NC"))`), but the emitted
  chart carries no filter on it, and `viz_fidelity` records `could not resolve field 'Technology Set'`
  for the `InOut` reference. A Set column in the model is not a working chart filter: verify landed
  filter bindings and compare values; a chart can otherwise render over an unfiltered superset.

  **Historical evidence (2.339.0 through 2.356.0):** none of the tested Set forms translated.
  Disclosure varied by reference shape starting in 2.349.0:
  - a filter naming the **set column directly** now gets a set-specific warning: *"FILTER DROPPED:
    Tableau set `<name>` ... renders over an UNFILTERED SUPERSET -- it will look complete and show
    MORE rows than Tableau"*, recorded in `remediation_worklist.items[]` as `category:
    dropped_filter`, `severity: high`, with a remediation naming the Power BI forms to rebuild it as.
    `twb_to_pbir`'s own warning additionally carries a machine-readable `dropped_set_filter` record
    (`set`, `caption`, `kind`, `level`, `datasource`, `detail`). That key does **not** survive into
    the estate `report.json` (0 occurrences bundle-wide), so gate on `category == "dropped_filter"`
    there, not on the marker.
  - a filter reaching the set through an **`InOut` column-instance**, Tableau's own authoring shape
    and the form used by our committed fixture, still falls through to the generic `could not resolve field
    '<name>' (skipped)`, `category: field_binding`: indistinguishable from a mistyped column, and
    naming none of the consequence.

  Confirmed on a real Tableau training sample (`Section 08 - Organizing
  Data`) for four distinct forms: a manual/lasso set, a **condition** set (`SUM([Score]) > 400`), a
  **top-N rank** set, and a **combined** set (`intersection` of two set references). A set used as a
  `<color>` encoding is dropped just as silently; the emitted `scatterChart` lost its In/Out series
  split entirely. Reproduction fixture: `tests/fixtures/issue-185-set-filter.twb`; filed upstream as
  [`Yarbrdab000/tableau-fabric-skills#185`](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/185).
  **Set discovery requires the correct source markers.** Three earlier counts in this project were
  incorrect. There is no `class='set'` attribute (count: 0). Naming the set literally
  (`[Set 1]`) finds only sets a user never renamed (count: 4 workbooks). The correct marker is the
  authoring attribute on the group: **`user:ui-builder='filter-group'`** (condition / top-N sets) or
  **`'lasso-group'`** (manual sets). `.twbx` are ZIP archives and must be extracted, or a `.twb`-only
  sweep misses them entirely. Measured correctly, with controls:

  ```
  assets scanned                              137
  files containing <group>                     51
  files with a SET marker                      23   -> 12 DISTINCT workbooks
  NEGATIVE CONTROL: <group> but no set marker  28
  POSITIVE CONTROL: a known set-bearing file   FOUND
  set kinds: top-n 32 | membership 27 | condition 13
  ```

  **Set kind matters when reporting a defect:** "sets are dropped" and "top-N sets are dropped" are
  different claims. The old engine dropped all three kinds in those workbooks, but a count of
  set *markers* is not a count of *defects*: `Airline Alliance` carries 10 markers and only 2 warn,
  because only sets actually referenced by a view are ever resolved.
- **A zero is not a measurement unless you state the positive control that proves the predicate can
  see what it is looking for.** Four false zeros were produced here in one day: the `class='set'` sweep
  above; a `[Set N]` sweep that undercounted 12 workbooks as 4; a shell function-scope bug that
  silently returned an empty array; and a `Conditional.Cases` search that returned 0 against the
  engine and was used to infer the engine cannot emit conditional fills; it emits **13 of them** into
  a public workbook, because `Conditional.Cases` is *path notation in prose* and the serialized form is
  nested keys `{"Conditional": {"Cases": [...]}}`. Every count in this repo should name its positive
  control beside it, and a corpus too simple to exhibit the effect is a control failure too: our first
  "0 visuals under 20px tall" was measured on single-zone workbooks, and a real multi-zone dashboard
  produced **14 in its `pbip/` tree** (9 in `reports/`), the smallest at **12.56px**. **Name the
  tree with any bundle count:** `reports/` and `pbip/` hold different visual populations, so a count
  without its tree is not reproducible.
- **Layout lint is not visual fidelity.** The upstream engine added R13 in 2.449.0 for charts under
  24px high and tables with at least four visible columns below 32px per column. That does not
  establish renders or legibility in Desktop. The older `powerbi-report-author 0.1.4` result below
  is historical: measured on engine 2.339.0 against the public `Airline Alliance Activity
  Dashboard _ #VOTD.twbx`, **in the `pbip/` tree** (the tree is part of the measurement: the
  pristine `reports/` tree holds 95 positioned visuals and 9 under 20px, because `image` visuals are
  `pbip/`-only):

  ```
  pbip/  positioned visuals            111        <- positive control
         under  20px tall               14        clusteredColumnChart 5 | image 5 | textbox 4
         under  76px tall               64        clusteredColumnChart 26 | tableEx 17 | textbox 9
                                                  | image 6 | slicer 6
         under 150px wide               22        multiRowCard 9 | tableEx 6 | image 6
                                                  | clusteredBarChart 1
  powerbi-report-author 0.1.4          6 errors, 4 warnings
         PBIR_SLICER_HEIGHT_BELOW_FLOOR   x6  (errors)
         PBIR_TEXTBOX_HEIGHT_BELOW_FLOOR      (4 warnings)
  ```

  So of the 14 sub-20px visuals, the **4 textboxes get a height diagnostic** and the **5 charts
  (12.56px, plus four at 14.0px) got none** in that validator build. "Validate passed" does not
  mean "the visuals can be seen", but the gap is specifically *chart* visuals, not visuals in general.
  This is the concrete, named instance of the general rule that structural validation is necessary but
  not sufficient. Reported upstream on
  [#186](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/186).

  **Measurement scope:** the counts above are our measurement at engine 2.339.0 and have not been re-measured since. An
  earlier version of this bullet said "still OPEN as of 2026-09-03, so this chart-height gap still
  reproduces", which is exactly the issue-state inference this document exists to remove (issue #486,
  our tracker #494). Issue state establishes nothing in either direction. What the evidence actually
  supports, split by claim:

  - **Remeasured, 2026-09-04: the validator finding holds.** `powerbi-report-author` 0.1.4's
    shipped `dist/` contains exactly two height-floor rule codes, `PBIR_SLICER_HEIGHT_BELOW_FLOOR`
    and `PBIR_TEXTBOX_HEIGHT_BELOW_FLOOR`, and no chart equivalent. This is a property of the
    *validator*, so it is unaffected by any engine version.
  - **Historical measurement: the population counts are ours at 2.339.0, not current at 2.356.0.** Treat the
    numbers as a worked example, not as today's estate. They cannot be refreshed from this repo:
    the source `Airline Alliance Activity Dashboard _ #VOTD.twbx` is a public `#VOTD` workbook that is
    **not committed here** (only its built output under `examples/airline-alliance-activity/` is), so
    re-measuring the population needs the workbook re-downloaded first.
  - **Not reproduced in the maintainer's corpus.** His 2026-09-03 sweep of 312 `visual.json`
    across 34 workbooks at engine **2.355.0** reports *"Neither reproduces in our 34-workbook
    corpus"*: 2 sub-20px visuals, none near 12px. He kept #186 open because **code inspection**
    confirmed the structural gap (every size floor in the emit path is type-based, the only
    content-aware sizer is text, and `geometry_defects.floor` at ≤41px is not a blocking gate) while
    his corpus could not exercise the reported shape, not because he reproduced it.

  Related to [#180](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/180).

  **Correction: the "#180 slicers *regressed*" framing is retracted.** The engine is not wrong here,
  and the correction changes who should receive the next report. #180 was closed
  COMPLETED on 2026-09-02 with the maintainer's verdict that *"this was not a regression, and my
  attempt to fix it was the actual defect. The engine is correct; the validator rule cannot see what
  the engine emits."* The 57px floor was lowered deliberately in **2.295.0** and is render-verified;
  a 76px re-clamp shipped in 2.342.0 and was reverted in 2.344.0 after the probe justifying it was
  found to search for `fontSize` when the emitted property is `textSize`.

  **The measured heights remain.** Re-measured by us on
  2026-09-03 against a fresh 48-workbook Tableau Cloud estate on canonical engine **2.353.0**,
  pristine `pbip/`: of 168 slicers, `100px` x79, **`57px` x78**, **`62px` x6**, `95px` x2, and one
  each at 50/87/71: **86 of 168 (51%) below the documented 80px floor**, and
  `PBIR_SLICER_HEIGHT_BELOW_FLOOR` is still the single most common `powerbi-report-author` 0.1.4
  failure code across the bundle (8 of 62 reports, including stock Superstore x16). We have **not**
  established whether that is the same emission path or a second one reaching the same heights; the
  bimodal 100/57 split within one estate suggests two paths. So the *validator will still fail your
  bundle*; what is retracted is only the claim that the engine regressed.
- **An explicit `mark class='Bar'` supports strictly fewer shelf layouts than `mark class='Automatic'`**
  (engine 2.339.0). **Partly re-measured 2026-09-03 at engine 2.356.0 (issue #486).** The **`bar`
  half is confirmed**: the committed `issue-424-d-explicit-bar-mark` fixture still emits
  `columnChart` across
  [#184](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/184)'s fix, and upstream kept the
  explicit-`bar` carve-out with its own test, so the *direction* of this claim (Bar is narrower)
  holds. What **changed** is the `automatic` branch it is compared against: `_has_continuous_date` was
  replaced by `_has_date_dimension` in 2.351.0, so an Automatic mark over a *discrete* date now
  reaches the **line** path rather than the column one. Re-measure before quoting the fallback
  enumeration below as current.
  `twb_to_pbir.py::_visual_type` accepts `bar` for exactly two layouts
  (dimension-on-cols + measure-on-rows, or dimension-on-rows + measure-on-cols); `automatic` reaches
  five further fallbacks (scatter, matrix, table, column, continuous-date line). So changing a mark
  from Automatic to Bar in Tableau (a cosmetic change there) can silently cost the whole visual here
  (`mark class 'Bar' / shelf layout not supported -> no visual emitted`, `zone left empty`). A raw
  count of `Bar` marks proves nothing: they are common and mostly work. Controlled A/B fixture:
  `tests/fixtures/issue-185-bar-shelf-layout.twb`.
- **Origin-destination and line maps are the hardest surface, and not all are verified yet.** Tableau's
  MAKELINE great-circle arc has no native Power BI equivalent, so `airline-alliance-activity` uses
  destination bubbles instead of arcs (an honest downgrade, documented). Two map-heavy renders,
  `telecommunications-analytics` (a two-point route/line map) and `superstore-sales-performance`
  (Azure Maps choropleths), are being re-rendered and are **not yet render-verified**; treat them as
  in progress rather than proven.
- **LOD and table-calc grain must be checked per field.** These now translate automatically (see
  above), but grain and filter-context assumptions still have to be verified against known Tableau
  output before the translated measure is trusted; the automation gets you a first draft, not a
  guarantee.
- **IronViz infographics and custom geometry parse and build, but render capture may lag.**
  `broadway-stage-to-screen` (IronViz), `spiraling-satellites` (custom spiral geometry) and
  `fast-fashion-impact` all produce a semantic model and report, but their Power BI Desktop render
  verification is still pending, so they are marked built-but-not-yet-render-verified.
  (`wind-energy-utilization` is render-verified; its committed before/after pair is
  `docs/showcase/assets/wind-energy-utilization-1.png`, also listed in the [showcase](showcase/README.md#nl-wind-energy-utilization).)
- **Extract-based data sources with no live upstream** migrate structurally, but real row data requires
  the separate `.hyper` extraction step (or repointing to a true upstream if one exists behind the
  extract).
- **Report-layer fidelity is the biggest variable, not just "visual polish."** On the hardest field
  units, the customer did not elect to rebuild the semantic models, but that does not mean the model
  tier is risk-free: the same field record includes unresolved model defects such as stubbed
  `BLANK()` measures and missing reference columns. The report layer is where manual rework was chosen
  before customer rollout. In a later 44-unit SES estate, the two hardest units exposed this tail risk:
  [**IA CAPS Dashboard**](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/342)
  shipped provisional after retry validation found **3 FAIL / 8 PARTIAL of 11 pages**, including two
  hard-crash pages, and the customer chose to have their team manually repair the visual layer;
  [**IA IPTV Dashboard**](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/342)
  was baseline **FAIL / NOT READY with 22 findings**. Other measured failure modes include wrong chart
  types for Tableau idioms, field-parameter swaps that validate but do not engage, bindings that
  validate but render against the wrong field, and pages that fail outright in high-page-count
  workbooks. This is the tail of an estate rather than the median outcome, and the available evidence
  does not yet prove which part of "not great" on CAPS was chart choice, data binding, layout, or
  formatting, so treat the report layer as a first draft that needs explicit fidelity validation.

## Bottom line

AI-assisted migration turns a multi-week, worksheet-by-worksheet manual rebuild into an automated first
draft plus a structured, evidence-based validation pass, not a rubber stamp. Across 16 workbooks the
pipeline generated the semantic models and reports with no hand-written DAX and no hand-built layout,
including FIXED LOD expressions, table calculations, what-if parameters, and a 91-worksheet enterprise
workbook. But getting from "generated" to "trustworthy" still takes two distinct validation rounds
(file mechanics, then figure-by-figure fidelity), and some visuals (great-circle line maps, choropleths,
IronViz custom geometry) still need a human to confirm or finish. That is the honest ratio: hours of
automated build plus a real, structured review versus weeks of fully manual rebuild. The value is in
shifting human effort from rebuilding to reviewing, and the reviewing step has to be taken seriously for
the output to be trustworthy.
