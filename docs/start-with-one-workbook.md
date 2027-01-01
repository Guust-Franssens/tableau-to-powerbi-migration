# Start with one workbook

Attach one `.twb` or `.twbx` and say **"Migrate this to Power BI."** No Tableau Server settings,
`t2p doctor` or screenshots are needed to start. When asked, send the listed screenshots in the
same chat. No "continue" message is needed. For live projects, see the [runbook](operator-runbook.md#start-here).

## Start once

The agent's [session preflight](../AGENTS.md#session-start-do-this-first-before-any-other-work)
prepares and checks this checkout's `.venv`. Do not run setup again. For **manual setup only**,
run this from the toolkit root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/preflight.ps1 -Update
```

**Only after an actual unsigned/ExecutionPolicy startup refusal**, follow
[preflight cannot start](operator-runbook.md#preflight-cannot-start).
If allowed, retry the **exact originating command and arguments**, retaining `-Update`.
Stop on nonzero. Preflight does not change your shell's PATH. In each new shell use the local
launcher below and `.\.venv\Scripts\python.exe` for `python`. Start runs plain preflight without updates.

```powershell
.\.venv\Scripts\t2p.exe start --file 'C:\inputs\Sales.twbx' --session-id '<real-session-UUID>'
```

Use one file, not `--project` or `--env`. Leave the original unchanged. New Windows file runs
default to `%USERPROFILE%\t2p\_runs` even in short checkouts. Other platforms use repo-local `_runs`.
An explicit `--runs-parent` always wins. Verify in-repo outputs with `git check-ignore -v -- <path>`.
Resume existing runs at their printed path. IDs are local to a runs root; for the Windows default
use `.\.venv\Scripts\t2p.exe units list --runs-parent "$HOME\t2p"`.
Keep the printed run and all evidence private. **Exit 0 means conversion only.**
If setup failed before allocation, repair it and retry the same request. After allocation,
inspect `.\.venv\Scripts\t2p.exe status --run <absolute-run>` first. Continue verified, in-scope steps without asking.
Never guess whether conversion ran, replay a partial bundle or bypass a failed gate.

## Supply only missing screenshots

Use the page names from private stderr in the [skill's screenshot request](../.github/skills/local-workbook-migration/SKILL.md).
After a partial reply, ask only for the remaining pages. If none are missing, continue immediately.
For `Sales Overview`, either `Sales Overview.png` or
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

Capture exit 0 can mean partial coverage. Resolve rejected images and outstanding findings.
On bundle `READY`, the [dispatcher](../AGENTS.md#starting-a-migration--the-dispatchers-job)
checks [delivery](operator-runbook.md#15-scope-and-handoff) and sends the unit to `@tableau-migrator`
in the same turn. Do not wait for permission to package. Bundle readiness alone does not admit builders.
For the default owned report and model, the migrator prepares a fresh package:

```powershell
python scripts\package_unit.py --bundle "<run>\bundle" --assets "<run>\assets" --reference "<run>\reference" --unit "<id>" --out "<run>\packages"
```

Use the generated brief. Bind where applicable with `python scripts\set_data_folder.py --package "<package>"`.
Keep `packages\<id>` intact: the comparison depends on it. A path refusal is not permission
to shorten internal folders, move a run or bypass a gate.
Require `python scripts\check_reference_readiness.py "<package>"` to return **START_READY and exit 0**
for the [whole cohort](reference-readiness.md#final-package-start_ready-562-622) before builders or validators.
Live data still needs real-data proof through the shipped artifact. A credential, sign-in or modal
dialog stops work for a human; never send credentials in chat.

Compare layout and text against Tableau. Manual images support a **reviewable draft**, not final
fidelity sign-off. Screenshots do not prove revision, filter state or values.
Report **numbers not compared with Tableau** (`numbers_not_compared`) by default. Only an explicit
numeric request warrants `--require-numeric-comparison` when packaging. Warn up front that
required comparison cannot earn COMPLETE.

## Review the result

In the Copilot App, [Migration progress](../.github/extensions/t2p-run-overview/README.md#live-workbook-progress)
shows who is working and recent handoffs while agents build and review the workbook. It can be
closed without interrupting work. Chat still carries requests for input and the result.

Show the [private comparison](../scripts/README.md#private-visual-review) beside chat where supported,
or link the offline HTML. Tableau is on the left and Power BI on the right. Use **Overlay** for a
movable divider, **Fit** to reset zoom, and **Review notes** for page findings. These are snapshots,
not live filters. Close agent-owned Desktop windows when safe. If the user asked to open the report,
open the saved PBIP after review without asking again. Honor an explicit request to see the draft
sooner when safe, then resume review once the user releases Desktop. Otherwise offer to open it.
If no current comparison is available, still hand off the draft and explain the missing evidence.

If the installed `tableau-migration` skill was explicitly chosen, keep its allocator and route.
Its `reference_images` manifest is not repository readiness evidence; apply the
[evidence checks](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries) at handoff.
