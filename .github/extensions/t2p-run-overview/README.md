# Migration Cockpit: Tableau → Power BI

Start a full-site assessment, plan a migration, prepare selected workbooks locally or inspect a migration. Opening the canvas never starts a scan or changes an existing run.

![Recorded stages, next step and evidence for a selected workbook](docs/preview-narrow.png)

![Assessment ranked by lifetime usage](docs/preview-wide.png)

![Migration plan with selected workbooks](docs/preview-plan.png)

*Synthetic data only.*

## Live workbook progress

When migrating one local workbook, Copilot can open **Migration progress** before delegating.
Ask for “Show workbook progress in this chat” to open it yourself. Use `t2p-run-overview`
with `instanceId: workbook-activity` and `input: {"activity": true}`, without a run path.
This is a separate, read-only view, not the saved-run inventory below.

The panel listens only while open. It shows the most recently started migration role still
active, other open roles, last observed activity and six recent handoffs. A return means a
delegate stopped working, not that a check passed. Reopening after a close or extension restart
starts a fresh observation window, not a replay. Closing the panel never stops the migration.
No run is opened or scanned. No prompts, commands, screenshots or tool results go to the panel.
The independent Tableau and Power BI comparison stays in the private handoff.

**Session AI credits** and elapsed time cover the **whole Copilot chat**, including work before
the panel opened, unrelated requests and delegated agents. Elapsed time includes pauses. The
panel reads the SDK's cumulative `session.rpc.usage.getMetrics()` when opened and about every
10 seconds, replacing the previous total. It never adds agent totals to that number or estimates
credit use from tokens. The expandable role totals appear only when they reconcile exactly
before display rounding. Unrecognized roles are combined; no custom names or IDs are displayed.
Partial accounting shows a subtotal only. Missing or unavailable billing is not zero. If a
read takes longer than five seconds, the panel shows **Not reported** and waits for the
outstanding request to settle before polling again. Agent activity continues independently.

The euro figure is **list value, not an invoice**. It uses [GitHub's $0.01 per credit](https://docs.github.com/en/billing/concepts/product-billing/github-copilot-billing)
and a fixed [ECB reference rate on 31 December 2026](https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.USD.EUR.SP00.A)
of €1 = $1.0585. No exchange-rate service is contacted. Credits included in your plan, taxes
and billing currency can change your actual cost. This does not change saved-run cost reports.

## Quick start

Ask Copilot to **open Migration Cockpit**. It opens the latest usable site assessment for the configured Tableau server and site. If none exists, it shows setup or **Assess entire site**. No sign-in or live scan happens automatically.

**Workspace** lets you switch between saved sites, **Assessment history** and **Migrations**. Refresh updates the local list without switching to another run. Choose **Reassess site** or **New assessment** to review the configured target before a new scan. Choosing a different saved site only changes what you browse, never the configured credentials.

History comes from this checkout's private `_runs` folders, not Copilot session storage. It is available across sessions in the same checkout. Other worktrees, clones and external folders are not searched. For an external run, use **Workspace → Advanced → Open external run folder** and supply one absolute run path. An explicit path always takes precedence over automatic selection. Without local credentials you can still browse saved work from **Workspace**.

### Manage saved work

In **Workspace → Assessment history** or **Migrations**, use **⋯** beside a saved result.

- **Archive** hides it from active history and automatic selection without moving the run or changing its contents. **Archived → ⋯ → Restore to history** brings it back. Other panels pick up changes on refresh.
- **Delete permanently…** first shows the local folder, file count, size and contents. Deleting an assessment also removes its dated plan if shown, **not** the migrations it links to. Deleting a migration removes the whole batch, including packages, captures and manual edits. Confirm only after backing up anything you want to keep. Nothing on Tableau or in Power BI is deleted.

Migration Cockpit rechecks the selection and files on confirmation. Active Migration Cockpit operations, recovery references (including archived runs), saved plan links, shared provider packages and unsafe or unverifiable local files can block deletion. Converted runs normally contain hard links between downloads and staged engine inputs. **Archive** these runs instead: the panel refuses to delete hard-linked files, even within a single run. Close other tools using the folder first: Migration Cockpit cannot detect references outside this checkout or undo a partial filesystem deletion. Manually opened external runs, including short-path runs, are not managed here.

### Connect to Tableau

Opening the welcome screen or choosing **Workspace → New assessment** checks this checkout's local settings. Missing or incomplete settings show the setup instructions immediately. The walkthrough loops automatically unless reduced motion is enabled. Use the video’s built-in playback controls. The panel prefers an edited, private `files/tableau-cloud-guide.mp4` in this session, then `files/tableau-cloud-guide.gif`, then the bundled [illustrated GIF](docs/tableau-token-guide.gif). Use only de-identified frames. Stop before creating a token and label example dialogs. Never put account screenshots or token records in Git.

Enter the HTTPS server, site URL name, token name and masked **Token secret**. Use [Tableau's instructions](https://help.tableau.com/current/pro/desktop/en-us/useracct.htm#pat) to create your token yourself. Paste the secret only into the form, never into chat. **Save connection** stores one connection for this checkout in Windows Credential Manager under your Windows account on this computer. Saving does not test the connection or start an assessment. Use **Change connection** to update it. Replacing a saved connection requires confirmation and a fresh secret.

Use a dedicated token per site and automation. The PAT belongs to a user; the [REST session](https://help.tableau.com/current/api/rest_api/en-us/REST/rest_api_concepts_auth.htm) is scoped to the site. Reusing the same PAT for concurrent sessions can disconnect another job. Tableau Cloud requires the site URL name after `/site/` and the correct pod host. The Cockpit supports site names up to 100 ASCII letters, digits, underscores or hyphens. Only Tableau Server's default site allows a blank site.

Migration Cockpit previews the saved destination without signing in. To remove the saved entry, use Windows Credential Manager → Windows Credentials → Generic Credentials (`MigrationAtlas:Tableau:` followed by the checkout path digest). Removing the local entry doesn't revoke the token in Tableau. Each worktree has its own entry. Windows Credential Manager protects data at rest, but is not a boundary against other software running as the same Windows user.

**Assess entire site** checks the tools and connects to Tableau using the existing assessment-only workflow. It collects metadata visible to the token owner, not workbook downloads, conversion or deployment. Keep the panel open. The new local snapshot opens automatically with elapsed time and any partial-result notice. For a subset of projects, filter an existing snapshot instead; that is not a scoped scan.

**Timing** uses up to three recent established inventories on the configured site, from run creation to the inventory timestamp. The final activity check is separate. A moving bar means the current task has no known total. When counts are available, the bar and time remaining cover only that step. Estimates use the observed pace after at least five items and five seconds, and disappear after 30 seconds without an update. Workbook connections show the current request; permission checks count attempts, not grants.

### Explore the results

**Assessment** opens with a short guide to choosing a first workbook. **Explore projects** opens the Tableau folder hierarchy. **Usage** holds the site-wide workbook table and shows where views are concentrated when data permits. The other tabs open the relevant workbook in **Usage** rather than repeating the table. Return via **Assessment**. The panel remembers the last tab, filters and sort for each dated assessment while it stays open.

**Planning scope.** Assessment, Usage and Complexity default to business content. **Include platform and sample content** restores the full inventory in those views. Ranks, coverage thresholds and view shares use the selected scope. Recognized defaults show **Platform content** or **Sample content** instead of a migration recommendation, including in CSV. Other proposed tiers are the original site recommendations. This changes neither the saved assessment nor migration scope.

Migration Cockpit matches known workbook and data source names only in their unique original top-level projects. This includes **Admin Insights Starter** in **Admin Insights**, and **Superstore** and **World Indicators** in **Samples**. It is a naming convention, not proof of authorship. Review customizations to defaults. Unrecognized, ambiguous and nested matches remain in scope. Projects, the Lineage explorer, Activity and Access retain the full inventory. Opening an excluded workbook or its linked set in Usage switches the toggle on so that selection is visible.

**Migration:** filter by stage or kind and select a unit. **Refresh** re-reads the run. The assessment date is the date of the snapshot, not the time its local files were read.

In a migration, **Local files read** is the time of the read, not the last unit update. Same-name units show their recorded IDs when available. **Evidence & sources** lists recorded locations relative to the run. Packages without a unit association appear separately, even when there are no recorded units. They do not count toward scope.

**Projects** lists folders by name (A–Z) by default. Choose **Name Z–A** or **Most workbooks** to change the order. Search a path, follow the breadcrumbs or choose **Back to all projects**. Counts and lifetime views include subprojects. Missing or cyclic paths stay separate under **Project not established**. Migration status is not inferred from an assessment.

**In this project** lists only the folder's own workbooks and published data sources. Expand a row for details without changing your filters. **View workbooks in Usage** replaces earlier filters with the direct project, excluding subprojects. A linked data source can instead open its confirmed workbooks across projects in **Usage**.

The **Tableau** icon opens the original workbook or published data source page in a new tab using your browser's Tableau access. It does not download content or send the saved token. Migration Cockpit shows it only for a matching HTTPS page recorded in this checkout's selected assessment. Older or external snapshots may have no links. The chevron still expands local details.

**Data sources linked to workbooks here** appears below the contents only when the survey or a recorded match links a workbook in this branch to a published data source. The data source may live in another project. Expand it to see the workbooks. Recorded matches still need confirmation; a missing link does not prove disuse.

The workbook list leads with **Project**: the top-level project above the direct parent, shown once if they are the same project. Expand a workbook for the full path. Select a heading to sort, then select it again to reverse. Use **Then by** or **Shift-click** another heading to break ties. For example, select **Project** then **Lifetime views ↓** to rank workbooks within each project path. Shift-click the second heading again to reverse it, or choose **Clear second sort**. Missing values stay last at each level. Sorting never changes usage ranks. The summary follows the filtered rows; share is withheld when the denominator is incomplete.

**Export CSV** writes the filtered workbook list in display order to a new private file in this session's workspace. Treat it as sensitive: it includes names, project paths and workbook IDs. Unknown numbers are blank; formula-like text is prefixed with an apostrophe. No data is sent to Tableau.

### Select, prepare and review workbooks

**Migration plan** follows the dated assessment. In **Usage**, the header checkbox selects or clears all eligible workbooks matching the current filters, including rows below the fold. A dash means some matches are selected. Selections outside the filter and planned models stay unchanged. **Complexity** has **Add filtered**. In **Projects**, add the current folder including subprojects. In **Lineage**, add the displayed confirmed consumers of a published source. Bulk actions respect the business scope; a recognized default can still be added individually. Missing or duplicate workbook IDs cannot be selected. Filtering does not remove selections.

Selections are saved privately in this checkout under `_runs/.atlas-plan-*.json`, separate from run evidence and CSV exports. Workbook and source IDs are tracked separately. The plan shows site-wide lifetime view coverage when known, distinct projects, planned models and unresolved references. Expand a workbook for its assessment details. External or degraded-primary assessments support planning only.

**Clear all** removes all workbook and model selections, including items hidden by filters. The **Undo** notice lasts eight seconds after saving and pauses while hovered or focused. Undoing a bulk addition keeps earlier picks. Neither action deletes saved runs, packages or preparation results.

Under **Add to plan**, the **+** button shows how many eligible workbooks and published data sources in the project and its subprojects aren’t already selected. A source-only project adds model plans, not workbooks outside the project. In Projects or Lineage, choose **Add model** for one source. **Add linked workbooks** is a separate action for its confirmed consumers.

The plan lists each confirmed source once. A dependency alone does not request a model. Expand a planned source and use **Prepare model with Copilot** to copy a model-only request. The selected reports are context, not permission to start them. Review the verified model before handing off individual reports; shared delivery still requires explicit provider binding and a current readiness check of the whole group. Multiple or unresolved providers require review. **Prepare** runs only selected workbooks; it does not build standalone models or automatically package shared delivery. Preparing or copying a request does not dispatch an agent.

**Prepare N workbooks** starts the listed pending work immediately. Selection alone never contacts Tableau. Multiple workbooks share one `start_migration.py` run, with one `--workbook-id` per exact Tableau ID. Migration Cockpit checks the tools, surveys dependencies and reads the catalogue once. It downloads shared sources once, captures up to four views concurrently in one Tableau session and converts the selection together. A single workbook still uses the standalone workflow. Preparation shares the checkout lock with assessment and connection changes. You can browse other tabs or close the panel. Reopen the same assessment for the saved status.

The animated tab shows the batch size. During a build, the card separates work still in progress from **needs attention**. Expand that count to see the affected workbooks and reasons. The last update is the last recorded result, not a timeout. Download and capture count files or views processed, including failed attempts. Moving segments mark the active step, not a time estimate.

**Retry failed steps** keeps previous attempts. For collection or build failures, Migration Cockpit opens a fresh run, checks tools, surveys dependencies and refreshes the Tableau catalogue. It copies unchanged, verified downloads into that run for local parsing and fetches only missing or changed inputs. It checks current Tableau view IDs, owners, revisions and saved file hashes, and exports only views without a matching complete capture. A missing manifest means those files cannot be reused. **✓ Reused** or a fraction shows what was retained. Source verification can still contact Tableau. A matching publication date does not prove the underlying data hasn’t changed.

For a failed package assembly, Migration Cockpit checks the retained project and retries construction without repeating collection or conversion. A failed handoff check on an intact package reruns just that check, without rebinding it. Existing packages and edits are never replaced. **Start fresh** deliberately runs all stages for all selected workbooks, including previously ready ones. Use it to capture changed underlying data or start over with new inputs.

If Tableau capture fails, Migration Cockpit can still build from downloaded files. The timeline keeps the capture warning visible while the build runs. After the batch stops, its stage results, last recorded counts and **Open saved run** remain in the plan while any workbook from that batch is selected. Unfilled steps have no recorded completion. A build without complete references does not clear packaging or report handoff.

If the engine aborts after successful collection, Migration Cockpit rebuilds smaller groups in fresh local runs, splitting again down to one workbook if necessary. An unfinished output can guide the split but never proves success. If checks identify specific failing reports, only the independently passing siblings get a fresh build. Migration Cockpit separates workbooks with published dependencies from those without. Each group uses verified copies of the downloads, a scoped survey and the original captures. Source verification contacts Tableau again using the same confirmed connection. Migration Cockpit stops recovery if the connection changes or source verification fails.

**Partially ready** means some workbooks can proceed independently. Orange marks a mixed or blocked step, red a failed step, and grey a step that hasn’t run. **Build** counts generated Power BI projects, even when group checks block them. **Package** counts assembled packages. **Handoff** checks whether Copilot can start from a package, not whether the report matches Tableau. Click **?** for details. Counts use the whole batch as the denominator.

When different models claim the same calculation name, Migration Cockpit separates the conflicting workbooks and rebuilds passing workbooks separately from those with findings. This also applies inside a recovery group. Each new group must pass its own checks. Migration Cockpit never takes a package from the conflicting build or applies a shared calculation approval. Eligible projects with remaining conversion findings can be packaged for repair, not Copilot handoff.

Expand a workbook for its own run and prior attempts. **Retry failed steps** skips workbooks under **Ready for review** and **Needs follow-up**. Opening a plan never starts a retry.

**Open run** shows the recorded result without asking for a folder. The breadcrumb **Assessment → Migration plan → Preparation batch → Workbook** lets you go up without switching panels. **Preparation batch** closes the workbook details and keeps the filters. **Migration plan** returns to the assessment you came from. For a directly opened run, Migration Cockpit labels the latest established assessment on that site, or a same-site pin if no local assessment is available. This shortcut is not proof that the saved plan created the batch. If neither is available, **Workspace** opens the picker.

On Windows, Migration Cockpit uses `C:\t2p\_runs` directly if any selected workbook requires it. If a later length check fails in the default location, Migration Cockpit retries the exact selection once in the shorter location. Neither the path checks nor the normal output guards are skipped. No run is moved or overwritten. Migration Cockpit remembers previous runs without scanning the external folder.

**Package and check.** Migration Cockpit reads each run’s status and unit index once before starting package writes. Independent workbooks can run in parallel even within one run. They share the source bundle lock, not a destination: each workbook uses its own staging folder and guarded atomic publication under `packages/<unit>`. Workbooks that would use the same scratch path run in sequence. The progress card shows completed attempts and active jobs; expand the list for additional workbooks.

Migration Cockpit still checks ownership, source identity and delivery for each workbook. It preserves existing packages and does not automatically package published dependencies. Each eligible project gets its own data-folder binding where applicable and its own handoff check. A package assembled for repair does not clear a structural or calculation finding.

**Continue with Copilot** is available only after a successful conversion and a package check returning `START_READY` with exit 0. Recheck before agent work. Older results without a package check are labelled separately. Copying a request does not launch agents, open Desktop or deploy anything.

**Workbook details** open directly for a single workbook and show the captured Tableau PNGs, dashboards first. Choose a view, use the arrows or click the preview to enlarge it. The counter shows the selected view while a spinner in the image area indicates loading. Migration Cockpit checks the workbook identity and image digest before serving a capture. On Windows, **Open package folder** opens the verified package in File Explorer. Its `fabric` folder contains the Power BI project. Opening the folder is not a refresh or a readiness check. If you opened an older attempt with no conversion report from the plan, **Open newer attempt** returns to that workbook’s newer result. Technical diagnostics are collapsed by default.

### Review Tableau access

**Access** reads the selected assessment's saved rules, not the workbook filters or a new Tableau scan. **By content** can filter to items with explicit denies, locked projects, workbooks allowing export or underlying data, and direct user rules. **By group** can filter to local Tableau groups. The overview counts individual deny rules; filters count distinct items. These are review prompts, not confirmed conflicts or claims about Entra group availability.

**By content** follows the Tableau project hierarchy. Use a chevron to expand a folder and select its name to inspect permissions. Subprojects appear before workbooks, sorted A–Z within each level. Platform and sample projects come last. Search and filters reveal matching items with their parent paths; muted parent folders provide context only.

**By group** shows recorded rules in collapsible project branches. Groups with more than 50 content rows start collapsed; **Expand all** reveals every recorded item. Select a matrix row to switch between content and group views. Arrows reveal additional capabilities in wide matrices. A dash means no rule was recorded, not denial. **Both** means both allow and deny were observed. Locked projects do not automatically populate workbook rules here. Tableau site roles, ownership and memberships affect effective access; Migration Cockpit does not calculate it or assign Power BI permissions.

The matrix distinguishes Tableau's [project and workbook capabilities](https://help.tableau.com/current/server/en-us/permissions_capabilities.htm). `Write` appears as **Publish** for projects and **Overwrite** for workbooks. **Web Edit** is browser authoring, not permission to overwrite. Hover over a column heading for context. Columns appear only for capabilities observed in the selection.

The private panel uses group labels subject to the same filtering as project labels, membership counts when available and snapshot-local aliases for users. Grantee IDs and user names are not included. Access details are not added to history, CSV or ordinary run status. Partial or unavailable evidence is labelled; no recorded rule is not proof of no access.

Under **Workspace → Advanced**, **Run details** keeps the local folder, evidence status and diagnostic checks available for troubleshooting. Optional pins remember extra assessment shortcuts for the current session, for example an external assessment. They do not replace checkout history. From a migration use **View assessment** or **Pinned assessments** and **Back to migration**. Unpin from the original assessment.

In **Usage**, each row shows a target (80% or 99%), the first rank to reach it and the actual share of views. Select a row to filter the list, or select it again to clear. **Reset** clears filters.

**Complexity** starts with the Usage selection. Search by project or workbook, or narrow the list to scores of 40+, possibly understated scores or unscored workbooks. **Score breakdown** shows how the recorded counts and weights add up. Select **?** beside the title for scoring coverage and the meaning of the asterisk. Scores measure structure, not migration time, and exclude calculations in published data sources. If the inputs do not reconcile, Migration Cockpit withholds the breakdown. **Usage vs. score** shows only workbooks with both measurements. Select a point to see its breakdown, or a numbered cluster to choose a workbook.

**Lineage → Explorer** ranks published data sources by distinct confirmed workbooks. Search the full inventory by name, project path or ID. Filter **By data source** to see confirmed links, no confirmed links, usage outside the publishing project or usage across multiple projects. Select a workbook to switch to **By workbook** and trace its dependencies. Unknown projects do not increase the project count. If only unresolved workbook references exist, the explorer starts with those workbooks instead.

**Project dependencies** opens a searchable project list. **Most connected** ranks by the number of upstream plus downstream projects, then by link count. Expand a project to inspect each direction, including links within the project. Use the list and grid icons to switch between the list and matrix. Both support **Top-level projects** and **Direct projects**.

At the selected project level, a shared source serves at least two known workbook projects and is counted under its publishing project. Cross-project links count distinct source/workbook pairs between different known projects. Missing project identities are not guessed.

**Matrix** compares data source projects (rows) to workbook projects (columns). The most connected projects appear first. Larger matrices show up to ten rows and eight columns at a time, with only the workbook projects linked to the current rows. Use the arrows to page or **View in matrix** to isolate one project's incoming and outgoing links. Each number counts distinct workbooks, even when a workbook uses multiple data sources from the row. Select a count to inspect the links, then a workbook or data source to trace it in Explorer. A dash means no confirmed link was recorded, not proof of disuse.

In business scope both views hide confirmed links between recognized Tableau defaults in the same project. **Include Tableau-only links** restores them. Hiding a link does not move its data source into **No confirmed links**. Opening linked workbooks in Usage replaces earlier filters.

**Review links** appears only for unresolved survey references and groups identical data source names and candidate IDs. Expand one to compare workbooks and possible projects. Recorded matches never count as confirmed or change migration order. A missing link does not mean a data source is unused.

**Activity** separates Admin Insights **Event history** from **Workbook updates**. The latter shows the most recent modification per workbook as of the snapshot, not a history of edits or views. Search by workbook or project and filter by UTC month. Missing or invalid dates are unknown. If Admin Insights was unavailable, see **Workspace → Advanced → Run details**; missing events are not zero.

`t2p assess` gathers private evidence without generating HTML. Use `t2p assess --html` for an offline handover. Existing runs retain their original report checks.

<details>
<summary>Technical details</summary>

Canvas id `t2p-run-overview` (project extension; reload extensions after pulling). Open input: `{"run": "<absolute run folder>"}`; one action, `refresh`.

The local library selects by recorded assessment timestamp, breaking ties by creation time and run number. A usable assessment requires an intact location, known site identity, site scope, dated planning data and established assessment evidence. A partial assessment with incomplete lineage retains its warning. Degraded primary assessments remain available for manual inspection, never automatic selection. No catalogue-only migration can be promoted to a site assessment. Unreadable or incompatible records are omitted with a count. History is not a migration certification or a merged snapshot.

Use trusted checkouts only. Protect the local `_runs` folder and never share a panel URL. Saving and scanning require separate, explicit requests with the current generation, panel key and exact loopback origin. A save sends the form to the local service and then to the adapter over stdin. The secret is cleared from the form and never included in panel responses, browser storage written by Migration Cockpit, agent results or command arguments. The adapter verifies the saved revision before calling `start_migration.py --assess-only`. It passes the connection in the assessment process environment and uses an empty temporary configuration input to isolate collectors from unrelated checkout settings. Raw child logs are not forwarded.

Without a saved Windows entry, an existing ignored `.env` remains supported. Saving a connection never writes to that file or migrates its contents. The Windows entry takes precedence for Migration Cockpit assessment and preparation; command-line workflows still use the [operator runbook](../../../docs/operator-runbook.md) configuration. An inaccessible vault is an error, never a reason to save a plaintext secret.

Pins store only a local path, assessment timestamp and site key in the session workspace. A matching server origin and site content URL indicate compatibility, not immutable site identity. A recreated site at the same URL cannot be distinguished. The viewer rechecks the target before switching; it does not merge snapshots, infer workbook matches, or treat a conversion catalogue as a full assessment.

The optional `t2p-lineage-<site_key>.json` is a private session artifact from a separate operator investigation, not generated by an ordinary assessment. Version 1 requires `version: 1`, `site` (site key), `run` (exact path), `assessed_at`, `date` (observation timestamp), and `rows`. Each row identifies one surveyed `workbook` ID, exact source `name` and `candidates` (source IDs). `state` is `matched` with a candidate `provider` ID, `timestamp` for conflicting catalogue/detail timestamps, or `route` for unsupported URL parameters. All references must match uniquely. These notes are not independently certified by the viewer.

</details>

## What you see (and don't)

- The panel uses `atlas_library.py --run <run>` to call `run_status.build_status(..., workspace=True)` (v2). The adapter checks optional page links in `assessment/raw/workbooks.json` and `assessment/raw/datasources.json` against the recorded site, asset type, ID, name and project. Links stay out of history, CSV and the ordinary `run_status.py` output. The local projection is private, **not anonymized**: asset and project labels may identify people. Agent refresh returns only summary metadata.
- **Review** shows recorded page outcomes separately from Tableau reference images. Neither a screenshot nor a package is a sign-off.
- **Recorded cost & effort** accepts a local `migration_cost_report.py --json` export. It matches the exact `run.json` path, never scans sessions, and does not upload the file.
- It is an **inventory** of recorded state. It is not validation, session liveness or deployment.
- **Unknown is not zero**: a missing scope or count is shown as unknown.
- When only lineage is incomplete, review the **Lineage** indicator and affected workbooks. Other partial results retain a workspace-level warning.
- Browsing does not edit a run. Only an explicitly confirmed local history deletion removes it. Only confirmed preparation starts new deterministic migration runs. The local server binds to `127.0.0.1` with a per-panel key.

<details>
<summary>Troubleshooting</summary>

- **"Could not read this run"**: use the full absolute path, not an 8.3 short name (`GFRANS~1`).
- **Python errors**: `python` must be on `PATH` and have the toolkit's dependencies (e.g. `lxml`).
- **Relative or UNC paths** are rejected on purpose.
- **Partial results**: `run_status` exited non-zero but still reported. Investigate the affected evidence before relying on it.
- **Workspace busy**: wait for the current save or assessment to finish before refreshing. The operating system releases the lock when the adapter exits. The empty lock file is not an indication of running work.

</details>

## Tests

```
node --test .github/extensions/t2p-run-overview/tests/
```

Tests generate synthetic runs (`tests/make_synthetic_run.py <empty-dir> [--assessment]`); no customer data is used.
