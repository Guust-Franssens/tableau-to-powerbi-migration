# Migration Cockpit: Tableau → Power BI

Open a local assessment to explore a Tableau site, or a migration to see blockers and recorded work. The canvas never changes the selected run.

![Recorded stages, next step and evidence for a selected workbook](docs/preview-narrow.png)

![Assessment ranked by lifetime usage](docs/preview-wide.png)

*Synthetic data only.*

## Quick start

1. Ask Copilot, pasting your own absolute run folder:
   > Open Migration Cockpit for `C:\path\to\_runs\001-estate`
2. Or ask it to open the workspace with no run, then use **Change run** in the header.
3. **Assessment:** select **Usage**, **Complexity**, **Lineage**, **Activity** or **Access** above the inventory. **Migration:** filter by stage or kind and select a unit. **Refresh** re-reads the run.

In a migration, **Observed** is the time of the read, not the last unit update. Same-name units show their recorded IDs when available. **Evidence & sources** lists recorded locations relative to the run. Packages without a unit association appear separately, even when there are no recorded units. They do not count toward scope.

**Browse projects** follows the recorded site hierarchy. Open a subproject or search its path. Counts describe direct contents, not all descendants. Choosing an asset or a direct-workbook filter replaces earlier list filters. Missing or cyclic paths stay separate under **Project not established**.

The workbook list leads with **Project**: the top-level project above the direct parent, shown once if they are the same project. Expand a workbook for the full path.

**Pin assessment** remembers one assessment per site in this Copilot session. Open a migration with **Change run**, then use **View assessment** and **Back to migration**. Refresh reads local evidence, not Tableau. Unpin from the original assessment. Runs without a known site or hosts without session storage can still be opened directly.

In **Usage**, each row shows a target (80% or 99%), the first rank to reach it and the actual share of views. Select a row to filter the list, or select it again to clear. **Complexity** follows the filtered list. Other charts describe the whole assessment. **Reset** clears filters.

**Lineage** distinguishes confirmed published source → workbook links from ambiguous references. Check the flagged references before choosing migration order. Candidate projects are not confirmed links; upstream tables are not inferred.

`t2p assess` gathers private evidence without generating HTML. Use `t2p assess --html` for an offline handover. Existing runs retain their original report checks.

<details>
<summary>Technical details</summary>

Canvas id `t2p-run-overview` (project extension; reload extensions after pulling). Open input: `{"run": "<absolute run folder>"}`; one action, `refresh`.

Pins store only a local path, assessment timestamp and site key in the session workspace. A matching server origin and site content URL indicate compatibility, not immutable site identity. A recreated site at the same URL cannot be distinguished. The viewer rechecks the target before switching; it does not merge snapshots, infer workbook matches, or treat a conversion catalogue as a full assessment.

</details>

## What you see (and don't)

- The panel requests `scripts/run_status.py --run <run> --json --workspace` (v2). The local projection is private, **not anonymized**: asset and project labels may identify people. Agent refresh returns only summary metadata.
- **Review** shows recorded page outcomes where available, not screenshots or live certification. A package is not a sign-off.
- **Recorded cost & effort** accepts a local `migration_cost_report.py --json` export. It matches the exact `run.json` path, never scans sessions, and does not upload the file.
- It is an **inventory** of recorded state. It is not validation, session liveness or deployment.
- **Unknown is not zero**: a missing scope or count is shown as unknown.
- When only lineage is incomplete, review the **Lineage** indicator and affected workbooks. Other partial results retain a workspace-level warning.
- Read-only: no launching, approvals, credentials or file serving. The local server binds to `127.0.0.1` with a per-panel key.

<details>
<summary>Troubleshooting</summary>

- **"Could not read this run"**: use the full absolute path, not an 8.3 short name (`GFRANS~1`).
- **Python errors**: `python` must be on `PATH` and have the toolkit's dependencies (e.g. `lxml`).
- **Relative or UNC paths** are rejected on purpose.
- **Partial results**: `run_status` exited non-zero but still reported. Investigate the affected evidence before relying on it.

</details>

## Tests

```
node --test .github/extensions/t2p-run-overview/tests/
```

Tests generate synthetic runs (`tests/make_synthetic_run.py <empty-dir> [--assessment]`); no customer data is used.
