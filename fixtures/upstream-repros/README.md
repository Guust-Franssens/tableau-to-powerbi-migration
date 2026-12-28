# Upstream engine repro fixtures

Small, text-only Tableau workbook fixtures for upstream `Yarbrdab000/tableau-fabric-skills` issues. These are intentionally minimal inputs for the deterministic engine; generated `migration-spec.json` and engine output are not committed.

## Pinning test semantics

`tests/test_upstream_repro_pins.py` runs these fixtures through the canonical installed engine and pins the behaviour observed at the engine version named in that test. Some pins intentionally expect a known upstream defect: while the engine is broken, the test passes; when upstream fixes the defect, the test fails so we notice the change, verify the new output, and update both the expectation and pinned engine version. Do not "repair" a failing pin without checking whether it means an upstream fix landed.

The engine version the shared pins were last verified at is `PINNED_ENGINE_VERSION` in that test (2.454.0). Run the fixtures by hand with:

```powershell
$py = ".\.venv\Scripts\python.exe"
$json = & $py scripts\engine_source.py --json | ConvertFrom-Json
& $py ($json.scripts + "\migrate_estate.py") -i fixtures\upstream-repros -o _repro_runs\engine-b
```

## Fixtures

| Issue | Fixture | Result (2.260.0 unless the row names a version) |
|---:|---|---|
| #166 / #164 | [`issue-166-custom-sql-disambiguation`](issue-166-custom-sql-disambiguation/README.md) | Meaningful negative: model tables disambiguate, but report fails closed/skips fields; no wrong PBIR binding emitted. |
| #168 | [`issue-168-case-one-bad-branch`](issue-168-case-one-bad-branch/README.md) | Reproduces: one unresolved CASE branch stubs the whole dispatcher measure to `BLANK()`. |
| #171 | [`issue-171-measure-names-parameter`](issue-171-measure-names-parameter/README.md) | Deferred by design **at 2.454.0**: a static Measure Names / Measure Values bar chart with no dimension (the parameter drives an unused calc, so this is not a swap). The worksheet is recorded as unsupported, only the parameter slicer is emitted, and no field parameter is inferred. |
| #194 | [`issue-194-long-pbir-path`](issue-194-long-pbir-path/README.md) | Reproduces **at 2.368.0**: `_MAX_FS_BASE = 64` caps the emitted *folder* bases but not `<model>.SemanticModel/definition/tables/<table>.tmdl`, so an ordinary long export filename pushes a **required** child to **273** UTF-16 units at the skill's own `C:\tfmig\runs\NNNN\out` root. Engine exit 0; Power BI Desktop refuses with *"Issues were found … too long"* naming that exact path, while the short control opens and renders real data. A downloadable `.twbx` A/B, not a pin. |
| #424 | [`issue-424-automatic-mark-discrete-date`](issue-424-automatic-mark-discrete-date/README.md) | Reproduces **at 2.339.0** (upstream [#184](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/184)): an `Automatic` mark over a *discrete* date emits a stacked `columnChart` where Tableau draws a line — silently (`tier: rebuilt`, no warning, empty worklist). **8 fixtures, not 3**: four defect pins plus four permanent invariants that bound how a fix may be written. |

⚠️ The #424 fixture is pinned by its own module, **`tests/test_issue_424_chart_type_pin.py`**, not by
`tests/test_upstream_repro_pins.py`. The shared harness once asserted `PINNED_ENGINE_VERSION` before
anything else, so every pin in it failed the moment the canonical plugin moved. It now only warns on a
version mismatch and still runs every behaviour assertion. The #424 module reports the observed engine
version in its failure text instead of asserting one.
