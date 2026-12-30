# Start with one workbook

Give the agent a `.twb` or `.twbx` and ask for a local Power BI re-creation. No Tableau Server
settings, `t2p doctor` or screenshots are needed to start. Manual images support a **reviewable
draft**, not final fidelity sign-off. For live projects, see the [runbook](operator-runbook.md#start-here).

## Start once

The agent uses the [session preflight](../AGENTS.md#session-start-do-this-first-before-any-other-work).
For first-time manual setup, follow [installation](operator-runbook.md#start-here), then from
the toolkit root in PowerShell:

```powershell
$env:Path = "$(Join-Path (Get-Location) '.venv\Scripts');$env:Path"
powershell -ExecutionPolicy Bypass -File scripts/preflight.ps1 -Update
```

**Only after an actual unsigned/ExecutionPolicy startup refusal**, follow
[preflight cannot start](operator-runbook.md#preflight-cannot-start).
If allowed, retry the **exact originating command and arguments**, retaining `-Update`.
Stop on nonzero. The start command runs plain tooling preflight, without updates.

```powershell
t2p start --file 'C:\inputs\Sales.twbx' --session-id '<real-session-UUID>'
```

Use one file, not `--project` or `--env`. Leave the original unchanged. Use `--runs-parent`
for a requested external output root; verify in-repo outputs with `git check-ignore -v -- <path>`.
Keep the printed run and all evidence private. **Exit 0 means conversion only.**

## Supply only missing screenshots

The agent reads the private request on stderr and asks for one legible, full-page PNG per
missing visible page. For `Sales Overview`, either `Sales Overview.png` or
`tableau-Sales Overview.png` works. Preserve originals. Ask which page an image shows only if
the agent cannot map it uniquely. Unknown visibility is not a request for every worksheet.

## Continue in the same session

The agent keeps the absolute run, takes the retained `<run>\assets\<name>` from `run.json`
(`scope.selection.file`) and uses the run's unit ID. No path handoff, new run or reconversion.
Copy supplied PNGs into `<run>\reference` without overwriting originals. After each delivery,
run capture again without `--force`, then check readiness:

```powershell
python scripts\capture_tableau_reference.py "<run>" --bundle "<run>\bundle" --source "<retained-file>"
python scripts\check_reference_readiness.py "<run>\bundle" --source "<retained-file>" --reference "<run>\reference"
```

Capture exit 0 can mean partial coverage. Resolve rejected images and outstanding findings;
bundle `READY` is not permission to build. The [dispatcher](../AGENTS.md#starting-a-migration--the-dispatchers-job)
checks [delivery](operator-runbook.md#15-scope-and-handoff) and sends the unit to `@tableau-migrator`.
For the default owned report and model, the migrator prepares a fresh package:

```powershell
python scripts\package_unit.py --bundle "<run>\bundle" --assets "<run>\assets" --reference "<run>\reference" --unit "<id>" --out "<run>\packages"
```

Use the generated brief. Bind where applicable with `python scripts\set_data_folder.py --package "<package>"`.
Require `python scripts\check_reference_readiness.py "<package>"` to return **START_READY and exit 0**
for the [whole cohort](reference-readiness.md#final-package-start_ready-562-622) before builders or validators.
Live data still needs real-data proof through the shipped artifact. A credential, sign-in or modal
dialog stops work for a human; never send credentials in chat.

Compare layout and text against Tableau. Screenshots do not prove revision, filter state or values.
Report **numbers not compared with Tableau** (`numbers_not_compared`) by default. Only an explicit
numeric request warrants `--require-numeric-comparison` when packaging. Warn up front that
required comparison cannot earn COMPLETE.

If the installed `tableau-migration` skill was explicitly chosen, keep its allocator and route.
Its `reference_images` manifest is not repository readiness evidence; apply the
[evidence checks](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries) at handoff.
