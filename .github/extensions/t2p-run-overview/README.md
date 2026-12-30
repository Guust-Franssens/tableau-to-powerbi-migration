# Migration workspace

A read-only Copilot canvas for **one local run**. Open an assessment to choose scope or a migration to see blockers and recorded work. No mode switch or extra intake.

<img src="docs/preview-wide.png" alt="Assessment ranked by lifetime usage" width="520"> <img src="docs/preview-narrow.png" alt="Migration next step and recorded stages in a sidebar" width="200">

*Synthetic data only.*

## Quick start

1. Ask Copilot, pasting your own absolute run folder:
   > Open Migration workspace for `C:\path\to\_runs\001-estate`
2. Or ask it to open the overview with no run, then use **Change run** in the header.
3. **Assessment:** select **Usage**, **Complexity**, **Lineage**, **Activity** or **Access** above the inventory. **Migration:** filter by stage or kind and select a unit. **Refresh** re-reads the run.

Select a usage cutoff or a linked source to narrow the workbook list. **Complexity** follows that selection; select a point or ranked workbook to inspect it. Other charts describe the whole estate. **Reset** clears filters.

**Lineage** opens first when a survey reports ambiguous references. Solid lines show confirmed published source → workbook links. Expand ambiguous names to compare candidate projects and IDs. These are not links or migration order; upstream tables are not inferred.

`t2p assess` gathers private evidence without generating HTML. Use `t2p assess --html` for an offline handover. Existing runs retain their original report checks.

<details>
<summary>Technical details</summary>

Canvas id `t2p-run-overview` (project extension; reload extensions after pulling). Open input: `{"run": "<absolute run folder>"}`; one action, `refresh`.

</details>

## What you see (and don't)

- The panel requests `scripts/run_status.py --run <run> --json --workspace` (v2). The local projection includes private planning data. Agent refresh returns only summary metadata.
- **Review** shows recorded page outcomes where available, not screenshots or live certification. A package is not a sign-off.
- **Recorded cost & effort** accepts a local `migration_cost_report.py --json` export. It matches the exact `run.json` path, never scans sessions, and does not upload the file.
- It is an **inventory** of recorded state. It is not validation, session liveness or deployment.
- **Unknown is not zero**: a missing scope or count is shown as unknown.
- A non-zero `run_status` exit with output is shown as **partial**, with a warning.
- Read-only: no launching, approvals, credentials or file serving. The local server binds to `127.0.0.1` with a per-panel key.

<details>
<summary>Troubleshooting</summary>

- **"Could not read this run"**: use the full absolute path, not an 8.3 short name (`GFRANS~1`).
- **Python errors**: `python` must be on `PATH` and have the toolkit's dependencies (e.g. `lxml`).
- **Relative or UNC paths** are rejected on purpose.
- **Partial banner**: `run_status` exited non-zero but still reported; the path may be wrong or the run incomplete. Check the recorded problems.

</details>

## Tests

```
node --test .github/extensions/t2p-run-overview/tests/
```

Tests generate synthetic runs (`tests/make_synthetic_run.py <empty-dir> [--assessment]`); no customer data is used.
