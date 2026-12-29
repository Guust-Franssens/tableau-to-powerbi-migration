# Migration run overview

A read-only Copilot canvas that shows **one migration run you pick** at a glance: stage counts, recorded problems, the next action, and a searchable unit list with details.

<img src="docs/preview-wide.png" alt="Wide layout with synthetic data" width="520"> <img src="docs/preview-narrow.png" alt="Narrow layout with synthetic data" width="200">

*Synthetic data only.*

## Quick start

1. Ask Copilot, pasting your own absolute run folder:
   > Open Migration run overview for `C:\path\to\_runs\001-estate`
2. Or ask it to open the overview with no run, then use **Change run** in the header.
3. Click a stage count or kind chip to filter, search by name, select a unit for details. **Refresh** re-reads the run.

<details>
<summary>Technical details</summary>

Canvas id `t2p-run-overview` (project extension; reload extensions after pulling). Open input: `{"run": "<absolute run folder>"}`; one action, `refresh`.

</details>

## What you see (and don't)

- Data comes only from `scripts/run_status.py --run <run> --json` (schema v2). Nothing else is read.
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

Tests generate a synthetic run (`tests/make_synthetic_run.py`); no customer data is used.
