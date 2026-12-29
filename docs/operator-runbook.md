# Operator runbook — migrating a Tableau estate into Fabric

**Audience:** the engineer sitting at the keyboard during a live migration, who may never have seen
this repo before. Read it top to bottom once the day before; use it as a lookup table on the day.

**Scope:** an *estate* migration — a whole Tableau site, or a folder of workbooks — from survey
through to items landing in a Fabric **landing-zone** workspace. A single-workbook migration is the
same pipeline with steps 1–4 skipped.

> **This repository is PUBLIC.** Nothing here names a customer, tenant, site, workspace, host or
> token. Every real value is a placeholder — `<site>`, `<workspace-id>`, `<tenant-id>`, `<bundle>` —
> and comes from either the git-ignored `.env` (Tableau credentials) or the migration brief
> (destination, scope, autonomy). If you paste a real value into a file that git can see, you have
> made a mistake; see [§7 Public-repo hygiene](#7-public-repo-hygiene).

## Start here

Install this toolkit in Windows PowerShell ([prerequisites](#11-tooling)):

```powershell
git clone https://github.com/Guust-Franssens/tableau-to-powerbi-migration.git
cd tableau-to-powerbi-migration
uv venv
uv sync --all-extras --no-editable

$toolkit = (Get-Location).Path
$t2p = Join-Path $toolkit '.venv\Scripts\t2p.exe'
& $t2p doctor
```

Resolve doctor blockers before continuing.

For a local workbook, use the [single-workbook guide](start-with-one-workbook.md).
For folders, datasources or whole-site expert operations, use the [manual pipeline](#2-the-happy-path).
For an **approved live project**:

```powershell
& $t2p start --project '<exact-name-or-LUID>' --session-id '<real-session-UUID>'
& $t2p status --run '<absolute-run>'
```

Use the absolute run printed by `start`; the assessment stage of a scoped start reads the site's workbook, datasource and project
listings only (no usage, IAM or scoring; run `t2p assess` for the estate assessment), and exit 0 means capture only.
After successful capture, continue with the [agent handoff](../AGENTS.md#starting-a-migration--the-dispatchers-job):
private briefs, START_READY / 0 before builders or validators, and independent Tableau sign-off.
Keep status output private. Doctor checks tooling, not source access or migration readiness.

[Installation details](../scripts/README.md#narrow-t2ppy-pilot-refs-749--773) ·
[Doctor troubleshooting](#doctor-fallback).

Historical counts and timings describe the toolkit's reference runs, not your environment.
Re-measure on the target estate before using them for planning.

---

## 0. The 60-second mental model

```
Tableau site ──1─► estate_survey.py ──► REST dependency ground truth (JSON)
                     │
             ──2─► assess_estate.py ──► WHAT to migrate + IAM decisions + estate.db
                     │
             ──3─► tableau_lineage.py --plan ──► model-first ORDER
                     │
             ──4─► harvest_estate_assets.py ──► <out>/assets/*.twbx|*.tdsx  (+ parse sweep)
                     │
             ──5─► run_estate.py ──► <bundle>/   (engine converts; OUR wrapper adjudicates)
                     │
             ──6─► deploy_estate.py ──► Fabric landing-zone workspace
```

Two tiers, and knowing which one you are talking to decides who owns a bug:

- **the engine** — `tableau-fabric-skills`, a separate upstream project this repo does **not** pin.
  It does the conversion. It is deliberately failure-isolated: one bad workbook never fails a batch,
  so **it exits 0 even when its own definition of done says `failed`.**
- **our tier** — everything in `scripts/`. It surveys, assesses, harvests, *adjudicates* the engine's
  output into a real exit code, and deploys. ✅ verified: `run_estate.py:check_definition_of_done`.

Three locations, one direction (from `AGENTS.md`, and it is enforced):

| stage | path | rule |
|---|---|---|
| pristine engine baseline / unbound pass | `<bundle>/reports/` (reliable); `<bundle>/semantic_models/` (only if emitted) | **never edit an existing baseline**; it is not the shipped visual |
| working copy | `<bundle>/pbip/` | model-bound working and shipped pass; agents edit here before package promotion |
| deliverable | `migrations/{workbooks,datasources}/<slug>/fabric/` | copied at sign-off |

Automated inventory command by phase:

```powershell
python scripts\check_unit.py <unit-or-bundle> --scope model
python scripts\check_unit.py <unit-or-bundle> --scope report
python scripts\check_unit.py <unit-or-bundle> --scope integration
python scripts\check_unit.py <unit-or-bundle> --scope all
```

Layer exit 0 is `AUTOMATED_CHECKS_PASS`, not unit completion; scoped runs print omitted checks.
Tokenless all-scope is diagnostic non-success. Only `check_unit.py <package> --scope all
--receipt-sha256 <H>` may return Phase-2 COMPLETE/0; see the caller-pinned route below.

---

## 1. Pre-flight — the day before, not on the day

Everything in this section fails silently or slowly if you leave it to the morning.

### 1.1 Tooling

Run the canonical direct command first; do not make a policy listing a prerequisite:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\preflight.ps1 -Update -CheckUpstream
```

**Only after an actual unsigned/ExecutionPolicy startup refusal**, follow
[preflight cannot start](#preflight-cannot-start).
If recovery is allowed, retry the **exact originating command and arguments**; this session-start
call retains `-Update -CheckUpstream`. An ordinary dependency failure uses preflight's own hints.

✅ verified — the timing rule is real and it matters:

| when | run | why |
|---|---|---|
| **session start, nothing in flight** | `preflight.ps1 -Update -CheckUpstream` | the only safe moment to change tooling |
| **migration start** | `preflight.ps1` (plain) | confirm READY without swapping tools mid-flow |
| **mid-migration** | **never** | swapping the validator under a half-built report is worse than a slightly old one |

Exit codes ✅ verified (the render block at the end of `preflight.ps1` — `$criticalMissing` decides,
nothing else does; cited by symbol because the line numbers drift on every edit):

| exit | meaning |
|---|---|
| `0` | all **critical** dependencies present — "Ready to migrate" (recommended warnings may still print) |
| `1` | one or more **critical** items missing — resolve before migrating |

A `[WARN]` in the RECOMMENDED tier **never** changes the exit code. Being *above* the known-good
version matrix is a WARN, not an error — it means the version-specific prose in `.github/agents/`
was written against an older build. Re-verify the prose; never "fix" it by downgrading.

**"Critical" does not mean "blocks the estate pipeline."** Preflight is tiered for the *whole*
toolkit, agents included, and steps 1–6 of §2 never open Power BI Desktop, never call an MCP server
and never invoke a skill (`run_estate.py`'s own docstring: *"never opens Power BI Desktop"* ✅
verified). So a `[MISS]` can be genuinely fatal or entirely irrelevant to the run in front of you.
Which is which ✅ verified by reading every `Add-Check`/`Add-Cli` tier in `preflight.ps1`:

| critical check | blocks §2 steps 1–6? | blocks the agent / Desktop phase? |
|---|---|---|
| `Python >= 3.11`, `python: lxml`, `python: jsonschema` | **yes** | yes |
| `engine: plugin installed` (`engine: single source` only when `engine_source.py` cannot report) | **yes** — step 5 resolves the plugin (§1.2) | yes |
| `cli: powerbi-report-author` + its version floor | no | yes — it is the PBIR validator |
| `plugin: powerbi-authoring@…`, `skill bundles installed`, `skill bundles match published plugin` | no | yes |
| `cli: npx`, `cli: powerbi-desktop`, `Power BI Desktop`, `adomd_client` | no | yes |
| `cli: dotnet` | no | yes — offline TMDL validator |

And the reverse trap, which is the more dangerous direction: **`az` is tiered `optional`, but step 6
cannot run without it** ✅ verified — `deploy_estate.py` mints its token by shelling out to
`az account get-access-token`. A green preflight is not a green light for the deploy; §1.3b is.

`adomd_client` loads `Microsoft.PowerBI.AdomdClient.dll` from beside the installed Desktop through
`pythonnet`. The `desktop` extra installs `pythonnet` only on Windows and is included in
`uv sync --all-extras --no-editable`. For `pythonnet_missing`, rerun that sync in the toolkit
checkout and use its `.venv`. For `assembly_missing`, install or repair Desktop; there is no
separate client download. The check gates **nothing in steps 1 to 6**.
`PBI_DESKTOP_PATH` is an optional override, not a pin: unset is fine, a
valid path is used, and a dead path is a WARN (ignored; the installed Desktop is used). See §1.4.

`-CheckUpstream` costs ~3s of network and is **advisory only**. It is the only check that asks *"has
the world moved"* rather than *"is what I have good enough"* — every other check compares against a
hard-coded number.

`scripts/preflight.ps1` is the environment contract: required tools, plugins, MCP servers, Python
dependencies, Desktop assumptions and version floors, with a repair hint beside each miss. If setup
guidance is thin, improve its hint through approved contributor work rather than adding a second recipe.
`-Update` is a **floor check, not blind `@latest`**; at or above the floor it does nothing.
The current CLI floors/known-good matrix are `$cliFloor` / `$cliKnownGood` in `preflight.ps1`;
the plugin policy is `$pluginPolicy`. These are correctness floors, not suggestions. Historically,
older report validators green-lit reports missing
`reportVersionAtImport`, which is required inside each `themeCollection` entry and forbidden at
the top level.
`-CheckUpstream` compares installed npm bridges, the engine's `VERSION`, and the Power BI plugin
with upstream; it neither upgrades nor fails the run. The plugin uses the GitHub-native
`.github/plugin/marketplace.json` catalog. Missing, ambiguous, malformed or prerelease upstream
metadata prints advisory `unknown`, not an assumed current version.

For **Copilot CLI**, the single `plugin: powerbi-authoring@fabric-collection` verdict jointly checks exact registry
identity, `enabled=true`, cache directory, effective `.github/plugin/plugin.json` name/version,
registry/manifest agreement, and the `skills\powerbi-report-cli\SKILL.md` **file**. Cannot establish
any of these, prerelease metadata or a version below the floor means a critical MISS. The capability
file remains mandatory above the floor. This blocks the agent phase, not §2 steps 1–6.
An on-PATH CLI with blank, noisy, malformed or prerelease version output also fails closed.
Versions between floor and known-good are allowed-but-unmeasured WARNs; above known-good is a
re-verification WARN with **no update/downgrade advice**.

### Installed plugin host selection (#727)

`discover_installed_plugin` in `scripts/engine_source.py` is the one resolver for the engine,
`powerbi-authoring` and the skill bundles; preflight, `skill_plugin_source.py` and `t2p doctor` consume
its evidence. It reads the Copilot CLI (`COPILOT_HOME`) and stable Windows VS Code
(`~\.vscode\agent-plugins\installed.json`, schema version 1, pinned to
[1.144.0, commit `2c33b50`](https://github.com/microsoft/vscode/blob/2c33b50b16c472efe58357d1d2a8a5414bc23fbf/src/vs/workbench/contrib/chat/common/plugins/fileBackedInstalledPluginsStore.ts)).
An entry's `relativePath` wins over its `file:` `pluginUri`; a root outside that cache is ignored.
The engine and authoring plugin match their registered `name`, or their plugin manifest when the
optional name is absent.

- **`T2P_PLUGIN_HOST` unset:** the one host holding a copy is used; a missing or unreadable registry counts as
  no copy, so a broken host never blocks the other. Distinct copies in **both** hosts refuse as `multiple`
  (equal versions do not prove equal bytes), with a hint naming `T2P_PLUGIN_HOST=cli|vscode`; one physical
  tree registered by both hosts is one copy.
- **`$env:T2P_PLUGIN_HOST = 'vscode'` (or `'cli'`):** that host only, no fallback; a missing or broken engine or
  authoring copy there is a critical MISS (missing bundles stay recommended). Other values refuse.
  `Remove-Item Env:T2P_PLUGIN_HOST` restores automatic selection.
- Two distinct copies in one host refuse as `multiple`. The skill bundles are identified by content. VS Code copies
  report **installed (enablement not verified)**: the registry holds no enablement state. Authoring still needs
  the manifest floor and `skills\powerbi-report-cli\SKILL.md`; without Python it is **not verified (Python
  unavailable)** and fails closed.

Inspect the selection with `python scripts\engine_source.py --json` and `python scripts\skill_plugin_source.py --json`.

An installed skill plugin can shadow correct repo-local skills. Preflight blocks on `STALE in plugin`.
`copilot plugin update` file-locks while a session is running; the lock blocks renaming, not content
writes. Use `python scripts/sync_installed_skills.py` for content drift. Newly started sessions and
subagents see the refreshed files; a running session keeps its old in-memory copy.
Before removing a second engine copy, confirm it has no uncommitted or unpushed work.

#### Updating the Power BI plugin and CLIs (between sessions)

`-Update` repairs **only below-floor npm CLIs**, never the plugin, unreadable versions or prereleases.
It does not install anything at/equal/above the floor. `sync_installed_skills.py` refreshes this
repo's reusable bundles, **not** the upstream Power BI plugin.

1. **Prepare, do not install in a running session.** Finish/checkpoint and push work; ensure no
   migration or blind run is active. Save a dated private checkpoint outside git: selected
   `COPILOT_HOME` config, registry (`copilot plugin list --json`), plugin directory (outside
   `installed-plugins`), both shipped plugin manifests, `npm ls -g --depth=0`, raw CLI versions and
   baseline plain preflight. Keep paths and profile contents private.
2. Close every Copilot session deliberately. Continue from a **plain shell**, with no migrations
   during this window. Running sessions lock the directory (`Access is denied / os error 5`) and
   retain their old skill snapshot. Do not kill processes by name.
3. Install the exact approved CLI **known-good versions from preflight**, not an unreviewed tag:

   ```powershell
   npm install -g @microsoft/powerbi-report-authoring-cli@<report-known-good> @microsoft/powerbi-desktop-bridge-cli@<bridge-known-good>
   copilot plugin marketplace update fabric-collection
   copilot plugin update powerbi-authoring@fabric-collection
   ```

   The plugin update cannot pin a version. Refresh the catalog first; a successful update command
   can otherwise reinstall old content. Update **only** `powerbi-authoring`: never use `--all`,
   never move `fabric-skills` or the conversion engine as part of this procedure. A failed fetch or
   update stops the window; do not loop indefinitely.
4. **Verify bytes and behavior independently of installer exits.** Require a plain plugin release
   at/above `$pluginPolicy.floor`, registry = effective GitHub-native manifest, both shipped
   manifests agreeing, `enabled=true`, and the capability file present. `.claude-plugin` agreement
   is window evidence, not a second runtime authority. Exactly known-good is the measured target;
   newer is WARN + re-verification, **not** a reason to downgrade. Confirm `fabric-skills` and
   engine versions/content are unchanged; check both raw single-line CLI versions, help,
   `powerbi-report-author doctor`, validator text/exit compatibility on the same corpus, and the
   direct bridge CLI. A rejected bridge operation may exit nonzero: the current `bridge_json`
   contract names that refusal `ReceiptError(DESKTOP_UNVERIFIED)`; do not demand `False` from
   `bridge_reload`. Record live Desktop/MCP limitations separately (#730).
5. Start a **fresh session**, run session-start preflight and the approved acceptance matrix.
   Positive profile preflight, actual update/rollback evidence and consumer re-verification are
   merge gates, not proven by offline fixtures. If a consumer needs code changes, stop and land
   a separate prerequisite; do not expand the floor change.
6. For the #729/#728 transition, blind-review #729's exact head, stack/review #728 on it, then
   perform this window **before merging either**. Merge #729 with a merge commit preserving its
   reviewed ancestry/tree, then retarget #728 without changing its reviewed head. If squashing or
   rebasing, re-review the changed head. Keep migrations stopped until both land: updated skills
   retire names the older personas still reference. If #728 cannot land, revert #729 rather than
   leave that mismatch. Failed verification means **do not merge**.
7. Restore the private checkpoint only for a broken update, then verify registry/content and CLI
   versions again. Plugin backup restoration and exact previous CLI installs are rollback
   candidates, **not a tested guarantee**. Never roll back merely for an above-known-good WARN.

#### Doctor fallback

Session-start preflight remains separate under [AGENTS.md](../AGENTS.md). If doctor cannot establish
the plain preflight cause, first **activate the same selected environment** in that private terminal
and confirm `(Get-Command python).Source` points to its selected Python. Invoking the absolute
`t2p.exe` above does **not** activate the parent shell; preflight uses `python` from PATH.
Then, from the selected toolkit checkout, run the existing manual fallback:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\preflight.ps1
```

**Only after an actual unsigned/ExecutionPolicy startup refusal**, follow
[preflight cannot start](#preflight-cannot-start).
If recovery is allowed, retry the **exact originating command and arguments** (plain preflight);
no policy pre-check.

#### Preflight cannot start

**Reactive, manual recovery only — not a pre-check.** First try the exact command in the document
that sent you here. Use this fallback **only after an actual unsigned/ExecutionPolicy startup
refusal**, not just exit `1`, an `UnauthorizedAccess` identifier or a policy listing. If preflight
started and printed dependency hints, use those hints instead. If you cannot establish whether it
started, stop as **CANNOT_ESTABLISH**; do not guess from an error identifier.

A customer reported a startup signing refusal on **September 11, 2026** (#610). The recovery does
not require customer screenshots, identity or local paths in a report. Keep the **exact originating
command and arguments** locally, including its interpreter and any `-ExecutionPolicy` request.

From that repository root, run these **read-only diagnostics**, one at a time, in Windows
PowerShell 5.1 or PowerShell 7 on Windows. They run built-in inspection commands, never repository
script contents. If the refusing interpreter was `pwsh`, use `pwsh` instead of the leading
`powershell` in each diagnostic — **not** as an alternate engine to run a denied script.
Check `$LASTEXITCODE` immediately after each child; a nonzero code stops diagnosis.

1. Read policy scopes. A fresh diagnostic child's **Process** scope need not match the failed
   child's: combine this listing with the original invocation, not an assumed effective policy.

```powershell
powershell -NoProfile -Command {
    $ProgressPreference = 'SilentlyContinue'
    try {
        Get-ExecutionPolicy -List -ErrorAction Stop | Out-String
        exit 0
    } catch {
        Write-Output 'CANNOT_ESTABLISH_POLICY'
        exit 1
    }
}
```

2. Check the exact target's existence and readability **before**, and separately from, its
   `Zone.Identifier` stream. Keep the literal path quoted, including in a checkout with spaces.
   If another script was refused, substitute that exact file, not `preflight.ps1`.

```powershell
powershell -NoProfile -Command {
    $ProgressPreference = 'SilentlyContinue'
    try {
        $file = Get-Item -LiteralPath '.\scripts\preflight.ps1' -ErrorAction Stop
        if ($file.PSIsContainer) { throw 'Not a file' }
        $reader = [IO.File]::OpenRead($file.FullName)
        $reader.Dispose()
    } catch {
        Write-Output 'CANNOT_ESTABLISH_FILE'
        exit 1
    }
    Write-Output 'FILE_READABLE'
    try {
        $streams = @(Get-Item -LiteralPath $file.FullName -Stream * -ErrorAction Stop)
        if ($streams.Stream -notcontains 'Zone.Identifier') {
            Write-Output 'MOTW_ABSENT'
            exit 0
        }
        Write-Output 'MOTW_PRESENT'
        Get-Content -LiteralPath $file.FullName -Stream Zone.Identifier -ErrorAction Stop |
            Select-String -Pattern '^ZoneId=[34]$' |
            Select-Object -ExpandProperty Line
        exit 0
    } catch {
        Write-Output 'CANNOT_ESTABLISH_STREAM'
        exit 1
    }
}
```

An existing, readable file without that stream prints **FILE_READABLE / MOTW_ABSENT, exit 0**.
A missing, unreadable or non-file target prints **CANNOT_ESTABLISH_FILE, exit 1**; stream inspection
failure prints **CANNOT_ESTABLISH_STREAM, exit 1**, never MOTW_ABSENT. A present stream prints only
**MOTW_PRESENT** and exact `ZoneId=3` / `ZoneId=4` lines, never its URL-bearing contents.

✅ **Microsoft's precedence, not a retry strategy:** the first defined scope wins:
**MachinePolicy → UserPolicy → Process → CurrentUser → LocalMachine**.
`-ExecutionPolicy Bypass` requests **Process** only; it does **not** override Group Policy and does
not persist a setting. `Zone.Identifier` is a file download marker, not a signature. Its existence
alone does not prove an Internet zone or explain a refusal.
Sources: Microsoft [execution-policy precedence and Group Policy](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_execution_policies?view=powershell-5.1)
and [Unblock-File](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/unblock-file?view=powershell-5.1).

**Choose the route from the actual refusal and established facts, not from a policy name alone:**

| Observed facts | Action |
|---|---|
| **No startup refusal**, including managed **RemoteSigned** or another permissive policy with **MOTW_ABSENT** | **USE_ORIGINAL_COMMAND.** No recovery is needed: use the exact originating command and arguments. A defined MachinePolicy/UserPolicy alone is not a reason to stop or diagnose. If the command already completed, continue normally rather than rerunning it. |
| **Actual startup refusal**; the highest-priority defined **MachinePolicy/UserPolicy** is **AllSigned** or **Restricted** | **STOP — MANAGED_SIGNING_POLICY.** Request **IT action / an approved signed distribution** for AllSigned; Restricted needs IT approval to permit scripts, not merely a signature. No retry, unblocking, alternate interpreter or script-content workaround. |
| **Actual unsigned startup refusal**; the **failed invocation's effective policy was RemoteSigned**, the target is **FILE_READABLE**, and its stream has **ZoneId=3 or ZoneId=4** | **MOTW_REMOTESIGNED.** This can include managed RemoteSigned, but never a winning AllSigned/Restricted policy. **Verify the repository source and review the file first. Prefer a fresh `git clone` from the verified repository.** Within the approved workflow, the alternative is the narrow trusted-file unblock below. Never auto-unblock, recurse over a checkout/downloads folder, or change persistent policy. |
| An **actual managed refusal** is not explained by the signing/MOTW cases, or a non-managed AllSigned/Restricted refusal needs an approved route | **STOP — POLICY_REFUSAL.** Ask IT for an approved distribution/path; do not weaken policy or assume removing a marker will help. |
| Both managed scopes are Undefined and the attempted command requested **Process Bypass**, but startup still failed | **STOP — CANNOT_ESTABLISH.** MOTW alone cannot explain this failure: Process Bypass outranks local RemoteSigned. Ask IT to inspect application-control logs; do not recommend unblocking merely because a stream exists. |
| **PowerShell is unavailable**, diagnostics fail, access is denied, facts disagree, or **AppLocker/WDAC** or another unknown block is suspected | **STOP — CANNOT_ESTABLISH.** This is distinct from a proven signing-policy refusal, not an AppLocker/WDAC diagnosis. Ask IT to check the approved installation/path and application-control logs. Do not switch engines or execute script contents. |

**Only for the MOTW_REMOTESIGNED row**, after source verification and review of this exact file:

```powershell
powershell -NoProfile -Command {
    $ProgressPreference = 'SilentlyContinue'
    try {
        Unblock-File -LiteralPath '.\scripts\preflight.ps1' -ErrorAction Stop
        exit 0
    } catch {
        Write-Output 'CANNOT_ESTABLISH_UNBLOCK'
        exit 1
    }
}
```

That removes only this file's alternate stream; it does not sign it or change policy. Any other
script needs its own review and diagnosis. After an allowed recovery, **retry the exact originating
command and arguments once**, from the verified repository root:

- **Session start** (`AGENTS.md`, `.github/copilot-instructions.md`, this runbook or the session-start
  example in `scripts/README.md`): retain `-Update -CheckUpstream`.
- **Migration personas** (`tableau-migrator`, `dry-run-operator`), a migration-start call or the
  Doctor fallback: return to **plain preflight**, with neither update flag.
- **Single-workbook setup** (`docs/start-with-one-workbook.md`): retain its `-Update`.

These are the defaults, not replacement commands: preserve any original `-Tenant`, `-Subscription`
or other arguments too. Never substitute a session-start command for a migration call. If the retry
is refused, stop and report the established facts; no relaunch loop. Do not post raw error output,
full paths, stream URLs or screenshots; report only the route, scope/policy names and redacted error type.

❌ **Automatic bootstrap remains unsupported (#610).** This manual fallback leaves `preflight.ps1`
unchanged and does not claim an automatic run-or-diagnose entrypoint or ship a `.cmd` dispatcher.
No signed release is provided: approved signing certificates, publisher trust and organizational
distribution remain prerequisites outside this change.
⚠️ `tests/test_preflight_signing_policy.py` exercises generated local files and child-process policy
controls; it does **not change or emulate Group Policy, AppLocker or WDAC enforcement**.
The managed-policy routes rely on Microsoft's documented precedence; customer-device validation
remains an IT/operator step.

### 1.2 Know which engine you are running — the bundle records it for you

**This has caused three retracted defect reports.** The engine resolves at runtime and is not pinned
by this repo, and it has been installed **twice at different versions on one machine**, with
different pipeline steps resolving different trees. The two are not equivalent: 2.113.0 emitted
deprecated Bing `shapeMap`/`filledMap` visuals and dropped a density-map worksheet entirely where
2.126.0 emits `azureMap` with a heat layer. Nothing in the run output said which one ran.
⚠️ reported (issue #107).

**That is fixed, and the manual workaround this section used to mandate is gone.** PR #109 merged
2026-08-13; ✅ verified against `master` @ `181324a`:

- **The installed plugin is the single canonical engine.** `run_estate.py --help` now reads
  *"DELIBERATE OVERRIDE ONLY. Defaults to the installed tableau-fabric-skills plugin"* — the default
  no longer points at a sibling clone.
- **A non-canonical `--engine` fails closed.** ✅ verified by running it: pointing `--engine` at
  another directory exits **5** with `ESTATE: ENGINE_SOURCE - … is not the canonical engine plugin
  … Pass --allow-noncanonical-engine to override deliberately; the bundle receipt will record the
  run as non-canonical.`
- **`preflight.ps1` reports a second tree** — `engine: plugin installed` is **critical**; since #727
  `engine: single source` names another tree as a recommended diagnostic, because it never runs (§1.1).
- **The bundle answers *"what built me?"* by itself.** `migration_bundle.write_engine_receipt` writes
  an `engine` key into `engine-output-receipt.json` from `engine_source.engine_provenance` — the
  resolved root, its `VERSION`, whether it was canonical, and where it came from:

```powershell
python -c "import json;print(json.load(open(r'<bundle>\engine-output-receipt.json',encoding='utf-8')).get('engine'))"
# {'root': '...\tableau-collection\tableau-fabric-skills', 'version': '2.126.0', 'canonical': True, 'source': 'plugin'}
```

The run also prints it before it starts — `ENGINE SOURCE: <path> VERSION=2.126.0 (canonical plugin)`
✅ verified from a `--dry-run`.

⚠️ **An OLD bundle has no `engine` key, and that is not a defect — it is an age check.** ✅ measured
on the 2026-08-12 reference bundle: its receipt carries only `version`, `created_at`,
`report_sha256`, `input_manifest_sha256`, `artifacts`. Any bundle produced before #109 (merged
2026-08-13 11:32 local) predates the field. If `.engine` is absent, the bundle cannot tell you what
built it — do not guess, and do not file a defect against a version you inferred.

> **On "delete this when X merges" notes.** The previous edition of this section carried exactly such
> a note, and rotted **within six hours** of the merge it predicted — the manual step it mandated
> then made §5.1 check 10 *fail on a correct bundle*. A promise to a future reader is not a
> mechanism. If you must write one, make it **checkable by the reader in one command, at the moment
> they read it**, and phrase the surrounding prose so both states are safe:
> *"run `<command>`; if it prints X the section below is live, if it prints Y it is stale — and here
> is what to do in each case."* The `.engine` check above is written that way on purpose: absent key
> → old bundle, present key → read it. Neither answer needs this paragraph to be up to date.

Resolve every engine step through `scripts/engine_source.py`, which raises rather than falling back.
The installed plugin remains read-only. Update it between sessions with
`copilot plugin update tableau-fabric-skills@tableau-collection`; a running session locks renames.
Mid-session content refresh uses `python scripts/sync_engine_plugin.py --source <checkout>` and
refuses a downgrade. Do not swap tools underneath previously validated work.

Version safety depends on downstream investment, not the calendar:

| operation | boundary |
|---|---|
| Compare versions | `--allow-noncanonical-engine` into a **fresh** output directory; leave the installed engine and old bundle untouched. This is not an upgrade. |
| Re-run with little hand-authoring | Fresh output only, after **both** report and model baseline diffs are nearly empty. |
| Re-run with substantial hand-authoring | Finish or checkpoint first if **either** diff is large. Missing baseline is **BASELINE UNAVAILABLE**, not no changes. |
| Partial re-run into an existing bundle | **Never**: one `engine.version` receipt would misrepresent mixed builds. |

The [model-baseline procedure](#engine-model-baseline-availability) owns diff commands and caveats.
`_build/generated-edit-declarations.json` is better evidence of hand edits than report-only diffs.
Engine defects route upstream to `Yarbrdab000/tableau-fabric-skills`; our tier's mitigation is a
separate cross-linked local issue. Use qualified issue links, not ambiguous bare numbers;
see [upstream routing](upstream-issue-gate.md). Customer migrations stop and ask before toolkit
patching; approval waives no human credential/dialog stop, plugin read-only rule or validator/dry-run role.
Artifact repairs and replay stay within each builder's existing layer.

### 1.3 Credentials — test them the day before

Two independent credentials, and both have a failure mode that looks like a hang.

**a. Tableau PAT.** Copy `.env.example` to `.env` (git-ignored ✅ verified) and fill in the four keys
it ships ✅ verified by reading the file:

```
TABLEAU_SERVER_URL=https://<pod>.online.tableau.com
TABLEAU_SITE=<site-content-url>          # empty string for a Tableau Server Default site
TABLEAU_PAT_NAME=<pat-name>
TABLEAU_PAT_SECRET=<pat-secret>
```

`TABLEAU_PAT_SECRET` is the one documented secret name. The engine's legacy
`TABLEAU_PAT_VALUE` spelling remains accepted for existing `.env` files, but
`scripts/tableau_env.py` mirrors both names in process and child environments. **Always use
`scripts/run_engine_survey.py` for the estate survey**: it extends that bridge across the only former
process boundary and always passes `--no-prompt`, so a missing credential fails clearly instead of
opening a hidden-input prompt.

We cannot mint a PAT for the customer: Tableau's API answers **HTTP 405** to create-PAT, so a
Tableau user with access must issue it, and it inherits that user's permissions (a restricted
account simply sees less of the estate). ✅ verified in `.env.example`.

Smoke-test it **the day before**, in this order — each is cheap and each proves a different layer:

```powershell
# 1. our tier reads .env and reaches the Metadata API (read-only, downloads nothing)
python scripts\tableau_lineage.py --plan --env .env --survey _assessment\estate_survey.json --save-json _assessment\lineage.json

# 2. the ENGINE's own auth path via the credential wrapper — see §4.1
python scripts\run_engine_survey.py `
    --server <host> --site <site> --pat-name <pat-name> --env-file .env `
    --json _assessment\estate_survey.json
```

**b. Fabric.** `deploy_estate.py` mints its token via the Azure CLI ✅ verified
(`az account get-access-token --resource https://api.fabric.microsoft.com`), so:

```powershell
az login --tenant <tenant-id>
az account get-access-token --resource https://api.fabric.microsoft.com | Out-Null   # must succeed
```

⚠️ **A token that mints successfully is not necessarily for the right tenant.** This is the single
most expensive stumble recorded against this document (⚠️ reported: ~15 minutes, and it hit **four
times across two independent operators on 2026-08-13**). On a multi-account machine the token
minted fine, for the *corp* tenant, while the landing zone lived in another — and `GET /workspaces/
{id}` then answered **`WorkspaceNotFound`** for a workspace that had just been filled with 74 items.
It reads like *"your deploy went somewhere else"*, and it lands in the phase where you are
reassuring the customer.

**Decode the token before you trust it.** ✅ verified end to end on 2026-08-13 — this prints the
claims and never the token:

```powershell
$tok = az account get-access-token --resource https://api.fabric.microsoft.com --query accessToken -o tsv
$p = $tok.Split('.')[1].Replace('-','+').Replace('_','/'); $p += '=' * ((4 - $p.Length % 4) % 4)
$claims = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p)) | ConvertFrom-Json
"tid=$($claims.tid)  aud=$($claims.aud)  upn=$($claims.upn)"   # tid must be the LANDING ZONE's tenant
```

`tid` matched `az account show --query tenantId` exactly ✅ verified, and `aud` proves the token was
scoped to `https://api.fabric.microsoft.com` rather than ARM.

**If `tid` is wrong**, in order of preference:

| do | why |
|---|---|
| `az account get-access-token --resource … --subscription <sub-id-in-that-tenant>` | ✅ verified as a real `az` flag (*"if the subscription argument isn't specified, the current account is used"*). Selects the account without mutating anything |
| `az login --tenant <id>` for the account that actually exists there | ⚠️ adding `--tenant` alone made it **worse** on the cold run: az picked the corp account and failed `AADSTS90072 … does not exist in tenant` |
| `az account set --subscription <id>` | works, but it changes the Azure CLI's **default** — not scoped to your shell, so it affects other work on the machine. ⚠️ reported; deliberately not re-tested here, because running it would mutate a shared machine |

⚠️ **`deploy_estate.py --tenant` inherits the same ambiguity** ✅ verified: it is appended verbatim to
the `az account get-access-token` command line, and there is **no `--subscription` passthrough**. So
fix the identity *before* the deploy — either by proving `tid` with the snippet above, or by taking
the `--subscription` route in your own `az` call and leaving `--tenant` off.

The identity needs **Contributor** on the landing-zone workspace. `deploy_estate.py:preflight`
distinguishes `404 does not exist (or this identity cannot see it)` from `403 no access … needs the
Contributor role` on purpose — conflating them costs an afternoon. ✅ verified. Note that a
wrong-tenant token lands in the **404** bucket, not the 403 one: see §4.4.

The landing zone must **already exist**: set its GUID once as `FABRIC_WORKSPACE_ID` in the
git-ignored `.env`, or pass `--workspace` to override that value for one deploy. ✅ verified.
Creating one means choosing a capacity, which is not our decision. It does **not** need an F capacity
— both item types we create (`SemanticModel`, `Report`) are Power BI items, so an appropriately
licensed identity suffices ✅ verified from the module's own comment.

### 1.4 Power BI Desktop

**Steps 1–6 never open Desktop** ✅ verified (`run_estate.py`: *"never opens Power BI Desktop"*).
Prepare Desktop for the per-workbook agent phase and visual verification. Preflight checks
installation; the privacy and native-query choices below require informed human decisions,
not mandatory setting changes.

**a. Desktop and its bundled client: preflight checks both, and nothing needs pinning.** Open a model
with `python scripts/open_desktop.py <pbip>`. It looks Desktop up live at every launch (a valid
`PBI_DESKTOP_PATH` override, else the Store install, else classic), prints the PID, waits for the
bridge and fits the frame; `--check` starts nothing and prints which exe it would use. Leave
`PBI_DESKTOP_PATH` unset unless you need a specific install. A Desktop auto-update needs no re-pin.

**b. Privacy isolation is a human choice.** Desktop's **Options → Global → Privacy** includes
**"Always ignore Privacy Level settings"**. Preflight cannot inspect this setting, and agents must
not disable it automatically. Keeping isolation on can raise a multi-source security dialog
*before the model loads*; that is a human stop, not permission to bypass the dialog.

Ignoring privacy levels lets Power Query combine sources without isolating them. Refresh executes
the **real working artifact**, not an isolated probe, so there is no probe-based protection against
cross-source disclosure. Leave isolation on whenever the sources require it and have a human
resolve the dialog without weakening that policy.

**c. Native-query approval is a separate human choice.** Tableau custom SQL can produce a
`Value.NativeQuery(...)` partition. Desktop may ask permission to execute it under the user's
database credentials. **Options → Global → Security → "Require user approval for new native
database queries"** controls this safeguard. Disabling it is not a toolkit prerequisite.
Consider the risk before changing it, particularly on an analyst's laptop.

Approval is keyed to the exact query text and is user- and machine-scoped; changed SQL or another
recipient can require fresh approval. The prompt is Desktop-specific, not a Service/gateway/XMLA
refresh prompt. Neither `EnableFolding` nor an alternative `Sql.Database(..., [Query=...])` removes
the approval requirement. See [Microsoft's native-query guidance](https://learn.microsoft.com/en-us/power-query/native-database-query).
Any setting change belongs to a human in the Desktop UI, never registry workarounds or automated
prompt dismissal. Neither privacy isolation nor native-query approval must be disabled to use
this toolkit; resulting dialogs remain human stops.

Concurrent Desktop instances are **fine** — the Bridge addresses one by `--pid` natively. What is
*not* fine is an unnamed lookup with several running: that is a coin flip, and it is a deliberate
error, not bad luck. Note your PID when you open one, and close only what you opened
(`Stop-Process -Id <literal-pid> -Force`; map instance → migration by `MainWindowTitle`).

### 1.5 Write the brief

The normal front door is `python scripts\start_migration.py` for the named scope; it allocates once
and prints absolute run/bundle/handover/reference paths. Repo-local `_runs` is the default;
`--runs-parent` is opt-in. Do not pre-allocate a second run or silently widen scope. Local folders,
`.twb/.twbx` and `.tds/.tdsx` use the expert/manual routes in §2 or the
[one-workbook guide](start-with-one-workbook.md). Published `sqlproxy` source calcs live on the server;
fetch the `.tds/.tdsx` as evidence rather than infer a complete model from a dependent workbook.

The brief is a **file**, not a conversation: it survives a dropped session and gives stateless agents
the same intent. **Issue each unit's current v2 brief before packaging** at the final private path
`<absolute-run>\assessment\briefs\<exact-unit>\migration-brief.md`, using the front door's printed
bundle/handover/reference paths. The front door creates no brief draft or `dispatch.md`.
For a run using compact workbook IDs, `<exact-unit>` is the printed `uNNNN` unit ID, and the brief's
front-matter `unit` must use that same ID. Keep the run's `engine-input/` directory for the run's
lifetime: the bundle's source and handover paths refer to those hard-linked files. The front door's
`UNITS` file (`UNITS.md`) and `t2p units` output carry original source names, so treat them as
private run evidence like the brief.
Use the [current v2 schema](../scripts/README.md#current-packaged-numeric-scope-authority-363).
Ask **once**, in one message, reusing known answers:

1. the plan from §2 — this ordering, these workbooks, this destination workspace;
2. **autonomy** — `guided` / `standard` (default) / `autopilot`;
3. **fidelity bar** — faithful re-creation, or modernise where Power BI is better; include explicit
   numeric comparison `none|required` (**no default**);
4. **if we hit a wall — stop, or degrade?** (pre-authorising the fallback is what lets an unattended
   run survive one);
5. **who drives refreshes?** `uia` (default automated route) or `operator` (human-driven Desktop
   handoff only).

Record any source restrictions with the affected workbook in the private brief **before
contacting a database**. If production is excluded, do not probe it. Record the original
source and any proposed test target separately. A requested alternative is not authority
to change the connection or proof that production works.

**Delivery target, before any provider brief.** A single selected workbook requests one owned
report/model unless you chose a shared target explicitly. A published source is evidence of a
dependency, not authorisation to commission its delivery, and no `package_unit.py` run is a dry run.
Decide from the survey and provenance you already hold, read-only. If the owned model cannot establish
its real source legs, or the workbook uses two distinct published providers that one binding cannot
share, stop before provider fanout and offer what is supported (explicit shared delivery for a single
provider, or split the workbook). Repeated references to one provider are fine; unresolved identity is unknown, not
two providers. This is a manual decision, not enforced by the packager, which cannot see intent across
commands (owned integration of published sources is not supported yet, #857/#858).

Record exact source/working paths, dependencies, limitations and reference provider/capabilities/
grade/ceiling. Pass the brief in every delegation (providers first only for commissioned shared work); never fabricate a spec.
Dispatch `@tableau-migrator` via the task/subagent tool, passing the existing bundle and exact run/unit.
Unavailable dispatch blocks work; it is not permission for inline substitution.
The migrator prepares; builders/validator wait for the complete current package-cohort
**START_READY + process exit 0** under the [entry authority](reference-readiness.md#final-package-start_ready-562-622).

Autonomy describes behaviour at a decision point:

| level | reversible choice | costly or irreversible | credential wall |
|---|---|---|---|
| `guided` | ask | ask | ask |
| **`standard`** (default) | decide, log it | **ask** | ask |
| `autopilot` | decide, log it | decide, flag in the summary | **ask — always** |

No level clears the credential stop — a modal sign-in dialog needs a human. Wall policy may
specify the fallback in the brief (`fallback_authorization: model_only_unvalidated` with model-only
scope, artifacts unvalidated),
never pretend a source was reachable or infer authorization.

> ⚠️ **Check the brief is actually ignored before you write anything into it:**
> `git check-ignore -v -- <actual-private-brief-path>` (without a trailing slash). Repo-local runs
> are covered by `/_*`; a short-root run outside the checkout cannot be committed by it, but is still
> private. Neither case licenses deletion; keep the run as evidence. See §7.

#### Refresh strategy and evidence

The verified contract comes from `refresh_pbip_model.py`; re-read it before quoting a timeout. The
[refresh skill](../.github/skills/pbip-model-refresh/SKILL.md) owns the procedure.

| strategy | who drives it / ceiling | evidence |
|---|---|---|
| **`uia`** (default) | `refresh_pbip_model.py --pid <pid>`: Desktop's own Refresh and guarded Save through UI Automation; **3600 s** absolute backstop, configurable with `--refresh-absolute-timeout-seconds` | Always-on `REFRESH_STATUS` lines (phase, Process job count, dialog title) and a `REFRESH_SUMMARY`; only the `REFRESH:` verdict decides. |
| `operator` | Agent prepares, stops and asks the operator to hit Refresh and Save in Desktop; never an automated fallback; no script-imposed ceiling | UI per-table row counts; then the same canary and cold-reopen evidence. |

An operator can run the whole sequence in one command: `t2p refresh <pbip-or-folder>` opens a new
Desktop, refreshes it, Saves and closes it (a skipped or failed close prints the PID and can leave that Desktop running), and streams the same progress. It passes no
`--automatic-source-scope`, so agents keep the two-step route
([refresh skill](../.github/skills/pbip-model-refresh/SKILL.md#one-step-open-refresh-save-close-863)).

While a launch waits, `t2p desktop observe --pid <pid>` (`t2p refresh` prints the PID at once), or
`t2p desktop observe <pbip-or-folder>`, gives a
read-only look from a second process: exit 0 only for `READY`, 3 for every other state, never a clean bill.
A specialist that runs `open_desktop.py`, `t2p refresh` or `t2p desktop observe` keeps the exact argv, every
`OPEN_DESKTOP:` and `REFRESH` line, the exit code and, for observe, the observation JSON in private run
scratch, never a paraphrased popup title.

The old recalculation, table-narrowing and progress-tuning flags were removed and fail at argument
parsing with exit 2. DAX-only edits need no source refresh: MCP Calculate (MCP-made DAX) or a reload
of a clean Desktop (file-made DAX), then `--save-only`. MCP never runs a source refresh.
`DATA_OK + PERSISTED` means the guarded Save ran and its checks passed; it is not durability proof.
The handoff still needs warm-cache canaries, a cold reopen and `check_migration_progress.py --handoff`
exit 0.

Read a self-timed tool's announced deadline; do not kill it at the generic external-system cap.
Any Desktop dialog is a human stop (`DIALOG_NEEDS_HUMAN`, exit 3); an unclassifiable timeout is
unknown, not proof of a credential failure.

#### Run identity and cost attribution

A run is **one invocation over a named scope** (site, project or workbook), not one per migration unit.
Keep the allocated absolute root and `run.json`; never rename, move or reuse its numbered identity.
**Multi-unit runs report one combined cost, not per-unit estimates.**
`migration_cost_report.py` produces one report per `run.json`; the by-kind summary is not a per-unit
allocation.

Record the real dedicated session's `session_id` in `run.json` at dispatch/allocation, **before spend**,
not at completion. A crash before attribution makes spend permanently unattributable. Unrelated work
or a shared session pollutes the run: flag it and exclude it from customer budget estimates rather
than silently averaging it. An optional dispatched root `agent_id` in `attribution.roots[]` captures
only that agent's own calls, never descendants; the session is the bucket containing all children.
Missing attribution stays **unknown**, not zero; retroactive attribution is impossible. Sessions
with no `run.json` are development work and excluded. Report **both model-call time and elapsed time**:
tool execution is outside model calls.

### 1.6 Capture the Tableau reference while authenticated

Capture in the **same trip**, the dispatcher's job: Desktop Bridge `screenshot`/`screenshot-all`
capture Power BI output, not Tableau. Imagery is not a conversion prerequisite; agentic work requires
reference readiness under the [conversion, dispatch and fidelity boundaries](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries).

| source | manual capture command | limits |
|---|---|---|
| Tableau Public URL or local `.twb/.twbx` | `python scripts/capture_tableau_reference.py migrations/workbooks/<slug> [--public-url <url> --view <view>]` | Per-record provenance/capabilities in `reference/manifest.json`; adopts manual `tableau-*.png`. An existing manifest short-circuits to exit 0: use `--force`, then recheck readiness. |
| Tableau Server/Cloud | `python scripts/capture_tableau_oracle.py --out <absolute-run>/oracle --images --reference-best [--workbook "<published name>"]` | Live REST image export; default-state imagery is layout/text only, not numeric fidelity proof. |

**Exit 4 is "no views selected"**, a wrong/over-narrow target, **not** "capture is impossible";
**exit 3** is a total non-credential failure. `--out` is required (omitting it is argparse exit 2).
`--workbook` is an exact case-insensitive published-workbook-name filter, repeatable; a migration slug
can silently select zero views. Read `oracle-manifest.json`'s `view_count` and per-render statuses:
`0` all captured / `1` partial non-credential failure / `2` human re-authorization in Tableau /
`3` total non-credential failure / `4` no views selected / `5` required `--reference-best` render absent.
Image stems are validated bare view LUIDs, never response names.
Credentials come from ignored `.env` or exported environment (the latter wins), never CLI secrets.

For dashboards, include `--reference-best`: it probes `svg` → `pdf` → `png_high`, recording the
best answered rung, per-rung verdicts and versions in `render_capability`. Never infer this from a
version string or Cloud behaviour. Report each reference's provider/capabilities/grade/ceiling in
the brief and `limitations_encountered`; oracle default-state images remain layout/text grade even
when copied into `reference/`. The ladder raises the ceiling within text grade, never the grade.
See [reference capture](reference-capture.md). Independent validation compares the shipped tree to
Tableau with data, including labels/layout/interactions and commissioned values; structural checks
and conversion/capture success alone never establish a match or COMPLETE.

---

## 2. The happy path

Run every step from the repo root with the venv active. Output directories are git-ignored by
convention — see §7 for which ones actually are.

These are **expert/manual routes**, not a second normal front door:

| input | first move |
|---|---|
| Server/Cloud site | Survey → assess → lineage → harvest → convert below; providers before consumers only for commissioned shared work. |
| Folder of `.twb/.twbx` | `python scripts/run_estate.py --input <folder> --output <absolute-run>/bundle`; parsed specs determine local ordering. |
| One `.twb/.twbx` | `python scripts/parse_tableau.py <file> -o <spec>`, then task-tool dispatch of `@tableau-migrator` with the brief; see the [one-workbook guide](start-with-one-workbook.md). |
| `.tds/.tdsx` | `parse_tableau.py` accepts it directly; model-first phase, no report. |

| # | command | ~time (38 wb / 55 assets) | produces |
|---|---|---|---|
| 1 | `python scripts/run_engine_survey.py --server <host> --site <site> --pat-name <name> --env-file .env --json _assessment/estate_survey.json` | ⚠️ ~32 s | REST dependency ground truth |
| 2 | `python scripts/assess_estate.py --out _assessment --survey _assessment/estate_survey.json` | ⚠️ ~34 s | `report.md`, `assessment.json`, `estate.db` |
| 3 | `python scripts/tableau_lineage.py --plan --survey _assessment/estate_survey.json` | seconds | model-first order — **survey edges override the Metadata API** |
| 4 | `python scripts/harvest_estate_assets.py --out _sweep` | ✅ **120 s / 55 assets** | `_sweep/assets/*`, `parse-sweep.md` |
| 5 | `python scripts/run_estate.py --input _sweep/assets --output _bundle --scope-survey _assessment/estate_survey.json [--storage-decision <file.json>]` | ✅ **81.7 s of recorded phases** (engine 41.3 s, provenance 38.7 s; predates the scope bridge) | `_bundle/` |
| 6 | `python scripts/deploy_estate.py --bundle _bundle --workspace <workspace-id> --tenant <tenant-id> --estate-db _assessment/estate.db --journal _bundle/deploy-journal.jsonl` | ⚠️ **~25 s per item** — budget 30 min for 75 items | items in the landing zone |

When an operator supplies `--storage-decision`, keep that JSON file outside the destructive bundle
output tree. `run_estate.py` checks only that the original path token names a readable file and
forwards that token to the engine; it does not parse, normalize, receipt, or prove the policy applies
to every datasource. `--dry-run` shows the intended JSON argv and does not validate policy content;
the engine validates it only during execution.

> ⚠️ **`--out _sweep`, not `_harvest`** — the previous edition said `_harvest`, which `.gitignore`
> reserves for a **different** tool. See §7: choosing an unignored name here stages real customer
> `.twbx` files in a public repo. Prove your exact path with `git check-ignore -v` before you
> download anything.

> **Scoping step 4 to one project, and the project URL a customer will actually paste.** Step 4 takes
> `--project NAME` and `--project-id LUID` (repeatable, matched exactly, never fuzzy), plus
> `--project-url URL` for a link copied out of the browser. ⚠️ **Tableau's own web-UI route carries a
> NUMERIC project id — `https://<site>/#/projects/35` — and that number cannot be resolved to a
> project by anything public**: verified against a live site 2026-08-17, REST
> `GET /sites/{id}/projects` exposes only GUID `id`s and the Metadata API answers `FieldUndefined`.
> A customer confirmed the same in the field: the only workaround was a human opening the link and
> reading the name off the page (#191). So `--project-url` accepts a URL carrying a **LUID** and
> normalises it into `--project-id` — **canonicalised to lowercase, unbraced**, because Tableau and
> `estate.db` both store LUIDs that way and an uppercase or `{braced}` paste otherwise matches no
> row at all — and **refuses a numeric one before any sign-in or download**, echoing the number and
> naming the two inputs that do work. The same refusal covers a malformed or ambiguous URL and a
> segment carrying a percent-decoded control or zero-width character (`…/projects/<luid>%0A` is a
> project id nothing can equal), and any mixture containing one unresolvable URL refuses the whole
> invocation — there is no partial scope, because a run that silently selects nothing looks exactly
> like a project with no content. ⚠️ Every one of those refusals is **exit 2** (a usage error) and
> never a traceback: exit **1** from this script means *the estate could not be assessed*, which is
> the wrong thing for a mistyped URL to say.

> **What `phase-timings.json` does and does not measure.** `total_elapsed_sec` is the plain **sum of
> the recorded phases** ✅ verified (`write_phase_record`: `sum(p["elapsed_sec"] for p in phases)`),
> which is *"where did the time go inside the run"* — **not** how long your command took. Work that
> sits outside a phase timer is invisible to it: reading the ~1.8 MB `report.json`, and the
> generated-artifact hash manifest that runs just before the `engine_receipt` timer starts.
> Interpreter start + engine resolution is ✅ measured at **0.3 s**, so the gap is normally small —
> but it is a *floor*, not a total. **If you need wall clock, measure wall clock**
> (`Measure-Command { … }`); if you want to know which phase was slow, read the file.
>
> ✅ **Re-measured 2026-08-13, correcting a report that said otherwise:** the empty-model scan **is**
> inside a recorded phase — `check_empty_models()` runs within the `adjudicate` timer in `main()`.
> Scanning the reference bundle's **55 models took 8.7 s** on this machine (the reference bundle
> shows `adjudicate: 0.0` only because it was built on 2026-08-12, before that check existed). So
> expect `adjudicate` to be seconds, not zero, on any bundle built today — and no, it is not the
> unrecorded phase it was once thought to be. Issue #106's *"137 s"* against the file's `81.7` is the
> same wall-clock-vs-phases distinction.

### Step 1 — survey the site

⚠️ **Three flag traps, all ✅ verified against `estate_survey.py --help`:**

- `--server` is **required** and has no default. It takes a host *or* a URL.
- `--json` takes a **PATH**, not a bare flag.
- `scripts/run_engine_survey.py` supplies `--no-prompt` itself, converting a missing secret from a
  hidden-input block into an instant, explanatory error.

`--pat-name` on the command line is the safe default, but **through `run_engine_survey.py` it is
optional**: the wrapper forwards the whole `.env` into the engine's child process environment, and
the engine reads the name from there ✅ verified (`fetch_tds._resolve_auth`:
`args.pat_name or os.environ.get("TABLEAU_PAT_NAME")`), and confirmed by a live sign-in with `.env`
alone. It is genuinely required only for a **direct** `estate_survey.py` call that bypasses the
wrapper — there the `--env-file` layer is consulted for *secrets* only, never the name, and omitting
it raises an immediate `SystemExit` naming both options ✅ verified by direct call.

⚠️ **It surveys the WHOLE site and prints NOTHING until it finishes. A working run is
indistinguishable from a hung one.** Field-measured 2026-08-24 on a 273-workbook site: the survey
issues **~275+ REST calls** — one site sweep plus a `/workbooks/{id}/connections` call for *every*
workbook — and takes **6+ minutes** during which it emits **zero bytes**. ✅ Verified against the
installed engine: the whole module holds exactly two `print` statements and both run *after* the
survey completes.

**Do not kill it, and do not go debugging your `.env`.** The rational reaction to several silent
minutes is to assume a credential prompt or a bad URL, and an experienced engineer lost a session to
exactly that — the cause was neither. Bare hostname and `https://…` normalise identically
(`fetch_tds.py:103-112`), so the URL form is not it either. Time it against the site size (~1.3 s per
workbook) and let it run.

There is **no scoping flag** — no `--project`, no `--workbook` — so 12 workbooks on a 273-workbook
site still costs the full sweep. Requested upstream as
[`Yarbrdab000/tableau-fabric-skills#175`](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/175),
together with progress output. If you only need one project's data and the wait is not acceptable,
a scoped REST script against `/projects` + `/workbooks?filter=projectName:eq:<name>` is a few dozen
lines; that is a workaround, not the supported path.

Expect on success: `[SURVEY] N workbook(s); M depend on a published datasource; K datasource(s) must
be fetched first.` then one `[DEPENDS]` line per dependent workbook, then `[OK] survey written to …`.

### Step 2 — assess

Emits a **decision, not an inventory**: a coverage curve, a per-workbook complexity score, a
migrate/consolidate/archive/retire tier, and the IAM hard cases.

Read `_assessment/report.md` and check three things before moving on:

- **Is usage data present?** If the site is new or usage stats are unavailable, the report says so:
  *"usage data is too sparse to tier on … Every tier below is therefore **unproven** — scope by hand,
  and do not present this curve to a customer as evidence."* ✅ verified — that exact warning fired on
  the reference run (0 lifetime view events across 38 workbooks). **Do not put an unproven curve on a
  slide.**
- **Understated complexity.** Workbooks backed by a published datasource have their calculated
  fields counted on the *server*, not in the workbook, so their score is low and wrong. The report
  names the count.
- **Without `--survey`, ordering is reported as `unknown`, never as "none"** ✅ verified from the
  module docstring. The Metadata API reported `upstreamDatasources` for **0 of 13** workbooks where
  REST `connections` showed `sqlproxy` on **9**. A plan built on that concludes "migrate in any
  order" and produces **empty reports**. Always pass `--survey`.

IAM is **exported, not mapped**. Mapping needs the Power BI workspace topology, and that is a human
decision. Two hard cases show up on nearly every estate: Power BI's Build permission is
all-or-nothing (*"see the chart, not the numbers"* is not expressible), and local Tableau groups have
no Entra counterpart — that one needs an identity owner and is usually the long pole.

**Check a fourth thing: is the run DEGRADED?** Since #193 a listing that cannot be read no longer
kills the run — it is retried within a bound, then recorded. The contract:

| where | what to look for |
|---|---|
| exit code | `0` clean or secondary-degraded · **`3` a PRIMARY listing is incomplete** · `1` nothing assessed |
| `report.md` | a `> ⚠️ **DEGRADED**` blockquote (secondary) or a `# ⚠️ DEGRADED` **first heading** (primary) |
| `assessment.json` | `degraded`, `degraded_primary`, and `listing_errors[]` naming each endpoint, page, attempts and elapsed time |
| `estate.db` | the `assessment_run` row carries `degraded` / `degraded_primary` and the counts; `listing_error` rows name each failed listing (error text scrubbed). This is the ONLY degradation signal a programmatic consumer (`harvest_estate_assets.py --db`, `deploy_estate.py --estate-db`) sees — neither opens `assessment.json` |
| the log | one `[WARN]` per failed listing, then one `[ACTION]` line |

A **secondary** failure (subscriptions, alerts, custom views, group membership, flows) only ever
*under*-reports deliberate use, so the retire-candidate tier is the one to distrust — the rest of the
assessment stands. A **primary** failure (workbooks, views, datasources, projects, structure) means
the coverage curve is computed from data known to be partial: **do not scope from it, re-run.**

Four flags tune the network behaviour; the defaults are the old hard-coded ones:
`--rest-timeout 180` · `--graphql-timeout 300` · `--max-attempts 3` · `--retry-budget 300`
(seconds, except attempts). Raise the timeout for a slow connection, raise attempts for a flaky one.
Neither retries an auth or permission refusal — that is a final answer, and a human has to fix it.

### Step 3 — lineage plan

`--plan` prints the migration order by leverage: most-consumed published datasource first. The dedup
key it prints is the same key `parse_tableau.py` stamps on a parsed workbook, so server-side lineage
and locally parsed workbooks line up ✅ verified.

Migrating workbook-by-workbook rebuilds a near-identical semantic model every time, and those copies
then drift. That is the whole reason this step exists.

> ⛔ **Where step 3 and step 1 disagree, STEP 1 WINS. Read them side by side before you act.**
>
> This step reads the **Metadata API** (GraphQL), and the Metadata-API blindness that step 2 already
> warns about applies here identically — the warning was simply never attached to step 3. ⚠️ reported
> from the cold run, same estate, minutes apart:
>
> | | says |
> |---|---|
> | step 1 (`estate_survey.py`, REST) | *38 workbooks; **10** depend on a published datasource; **11** datasources must be fetched first* — with explicit edges |
> | step 3 without `--survey` (`tableau_lineage.py --plan`, GraphQL only) | *17 published data sources feed **1** workbook* and warns that sources with no consumers have **no downstream usage VISIBLE TO THE METADATA API** — **not** evidence they are unused |
>
> Every certified source the survey proves is a **hard dependency** is unknown on the no-survey path.
> Treating that as abandoned at §3.1 means telling the customer their live sources are dead and
> migrating the consumers first — which is exactly the ordering that produces **empty reports**.
>
> **Always pass the survey.** ✅ verified 2026-08-13 against `tableau_lineage.py --help`:
> `--survey SURVEY` is `estate_survey.py --json output. Its dependency edges OVERRIDE the Metadata
> API's, which is blind to 'sqlproxy' connections. Without this the plan is known-incomplete.`
> Issue #126 is closed by #138. Without `--survey`, read every "no downstream usage VISIBLE TO THE
> METADATA API" line as unknown, never as unused; with `--survey`, the REST-derived dependency edges
> from step 1 are fed into the plan directly.

### Step 4 — harvest

Downloads every workbook and published datasource to `<out>/assets/`, then runs **both** parsers over
all of them and writes `parse-sweep.md` / `parse-sweep.json`.

⛔ **Choose `--out` before you download, and prove it is ignored.** `--out` is required and has no
default ✅ verified (`--help`: *"output directory (must be git-ignored, see below)"*), and this directory will
hold the customer's actual `.twbx`/`.tdsx`. `.gitignore`'s own comment assigns
`harvest_estate_assets.py` output to **`/_sweep*/`** (`/_harvest*/` belongs to
`harvest_tableau_public.py`'s public-corpus tool) ✅ verified. And ⚠️ measured 2026-08-13, the trap
that makes this urgent is now gated by code: `harvest_estate_assets.py` refuses to start unless git
already ignores probe files under `--out` (or `--allow-unignored-out` is passed deliberately) —

```powershell
git check-ignore -v _sweep/x.twbx        # ignored
git check-ignore -v _sweep2/x.twbx       # ignored too: /_sweep*/ is a prefix glob
```

The natural move when `_sweep/` is already occupied by a previous run — appending a date or a suffix
— is covered now, but the operational rule did not change: **`git check-ignore -v` before the
download, every time**. It is one second, the script enforces it, and this repo has already paid for
a history rewrite.

The sweep is worth more than the download: a workbook that one parser reads and the other refuses is
a finding *by construction*, and which way round it fails says which tier owns it. It also turns an
upstream feature request from an anecdote into an estate-wide failure distribution.

⚠️ **Downloads are the session-fragile part.** Tableau Cloud drops sessions intermittently and the
failure is a `401002` mid-loop, so each asset is fetched with its **own** sign-in. Measured: a shared
token truncated a 58-asset run repeatedly; fresh-per-asset completed. Slower, and the only thing that
finishes. Assets are fetched **by LUID, never by name** — Tableau permits duplicate names across
projects, and name-keyed identity has already produced four separate defects here.

Reference run ✅ verified from the harvest log: `55 asset(s) — ours failed 0, his failed 0, both
parsed 55` in 120 s.

Useful flags ✅ verified against `--help`: `--limit N` (quick pass), `--skip-download` (reuse
`<out>/assets`), `--workbooks-only`, `--db _assessment/estate.db` (take LUIDs from the assessment).

### Step 5 — convert

**This is the gate.** The engine exits 0 regardless; our wrapper is what turns its report into an
answer.

#### Site scope snapshot

For a **site run**, pass the exact survey selected in steps 1–2:

```powershell
python scripts\run_estate.py --input <run>\assets --output <run>\bundle --scope-survey <run>\assessment\estate_survey.json
```

✅ Producer contract (#469): `run_estate.py:capture_scope_inputs` reads and SHA-256 hashes the
survey's exact bytes and **only** `<input>/../parse-sweep.json`, once before launching the engine.
There is no parent-tree search, alternative sweep selection, server discovery or network request
in this bridge. Each harvest row's **`engine_input` version 1** is the only consumed-file authority
(#679). An established record has exactly `version`, `status`, `path`, `size_bytes`, `sha256`:
an absolute canonical path inside the input assets, a nonnegative integer size and lowercase
64-hex SHA-256. A cannot-establish record has exactly `version`, `status`, `reason`.
Only report `source_id` may retain a producer-relative path, resolved against the invocation's
working directory, never by trying several roots.

Legacy `file` remains the parser/archive landing and does **not** select scope identity. In the
canonical packaged-datasource flow, the fetcher lands both `.tdsx` and `.tds`, while engine 2.368
consumes the inner `.tds`. ✅ The original bridge reproduced `input_asset_missing_or_duplicate`
despite an established `.tds` engine-input record and matching report source. The bridge now follows
that record, not the archive. Changing/removing legacy `file` cannot change an otherwise valid join.

After conversion, `write_scope_bridge` upserts **version 1** of `input_manifest.scope_bridge`,
before generated-artifact hashes, the output-tree baseline and the existing receipt are written.
`engine-output-receipt.json.input_manifest_sha256` therefore seals the **final** manifest, including
the bridge. No separate ledger, outcome file or source-provenance schema is introduced.

| bridge field | meaning |
|---|---|
| `survey_sha256`, `parse_sweep_sha256` | the held pre-engine bytes, not a later reread; unreadable snapshots have no digest |
| `counts` | observed lengths of **all four** survey arrays: `workbooks`, `required_datasources`, `unresolved_dependencies`, `fetch_order`; a missing/non-array collection is `null`, not zero |
| `denominator_status` | `established` only for survey schema `1.0` with reconciled scope/fetch identities, dependency lists, summary counts, explicit non-degraded/error-free completeness and selected/site counts |
| `occurrences` | every workbook, required datasource and nested unresolved dependency, even when no artifact exists; `survey_collection`/`survey_index` identifies the source row (the parent workbook for a nested dependency) |
| unresolved `parent_workbook_luid`, `dependency_ordinal` | exact parent LUID and zero-based position in that workbook's ordered `published_dependencies`; status, connection key and candidate LUIDs are corroboration, never occurrence identity |
| `fetch_order` | every plan occurrence retained separately; it corroborates the denominator, never adds a second copy of a workbook to it |
| occurrence `status`, `issues`, `match` | `established` requires the complete exact join below; otherwise `cannot_establish`, stable reason codes, and no match |
| bridge `status` | `established` only when the denominator and every occurrence join are established; otherwise `cannot_establish` |

The only identity chain is **survey kind/LUID → unique parse-sweep kind/LUID → established v1
`engine_input` physical file, size and SHA-256 → unique engine `source_id` with report
collection/index**. The match also records fetch/sweep/input indexes and the input SHA. The
selected file is checked against its recorded size/SHA before the engine, then against the
input-manifest asset after the engine; a changed file or disagreeing hash cannot establish the join.
Names, projects,
slugs, directory leaves, sanitized names and case-insensitive captions are **display only**.
Duplicates, missing links, wrong kinds and same-byte copies at different physical files do not
fall back to first-match or name selection. No `.tds` sibling inference or archive substitution is
permitted, even if a plausible file is present. Reordering workbook/fetch observations changes
indexes, not LUID identity. Dependency order is different: its ordinal is part of occurrence identity.

The v1 reasons `download_failed`, `selection_unavailable`, `missing`, `ambiguous`, `outside_assets`,
`unreadable` and `unstable` remain explicit `engine_input_<reason>` occurrence issues. Missing or
malformed records, inaccessible/redirected/outside paths and size/SHA disagreement also leave the
occurrence and bridge `cannot_establish`, without dropping the denominator or unmatched engine
observations. Legacy sweeps with only `file` are insufficient: refresh evidence through the
canonical harvest producer; never manufacture `engine_input` from a neighboring filename.

❌ Engine **2.368.0**'s top-level `unresolved_dependencies` rows carry workbook captions, not
parent/ordinal pointers. The bridge retains each nested unresolved occurrence's identity from
`workbooks[].luid` and its ordered `published_dependencies`, but this top-level evidence cannot
establish the denominator. Reconciliation requires unique exact parent/ordinal pointers with
agreeing status, connection key and candidate LUIDs; missing, duplicate, out-of-range or
contradictory records leave `denominator_status: cannot_establish`, even at equal counts.
Neither captions nor top-level list order supplies missing pointers. An unresolved occurrence's
absent downstream artifact is `unresolved_dependency_artifact_unavailable`, not lost identity.
Older/missing survey completeness, missing parse sweeps and reports without `source_id` also stay
`cannot_establish`. A complete survey of five workbooks still contributes five workbook occurrences
when the engine emits only two, or none.

This is **producer evidence, not a new conversion/readiness/completion gate**. Existing exit codes
remain unchanged; an exit 0 does not establish scope identity. `--dry-run` reads neither snapshot
and prints only that a survey was supplied. Survey/sweep paths are not stored in the bridge or
printed by it; the engine's existing `source_id` paths remain local metadata in the ignored bundle.
Folder and single-file routes **omit** the flag and gain no inferred site denominator.
`--slice-only` ignores it, preserves any existing bridge (including damaged/future versions), and
never synthesizes or reseals one. The status/package consumer is a separate follow-up.

`run_estate.py` exit codes ✅ verified — read out of the `EXIT_*` constants and `final_verdict()`,
and 2/5 reproduced by running the command:

| exit | constant | meaning | what to do |
|---|---|---|---|
| `0` | `EXIT_OK` | `ESTATE: READY` — DoD not failed, no approval collisions, no invalid reports, no report-referenced BLANK() placeholders, no empty models, PBIR validation established (or the unit declared report-free) | proceed |
| `1` | `EXIT_ENGINE_FAILED` | the engine itself exited non-zero | read the last 2000 chars it printed (the wrapper prints them to stderr) |
| `2` | `EXIT_USAGE` | ✅ reproduced both shapes: `--input` missing without `--slice-only` prints `ERROR: --input is required…`; a missing `--output` is argparse's own exit 2 | fix the command |
| `3` | `EXIT_DOD_FAILED` | engine's definition of done is `failed` | **§3 decision point** — do not deploy |
| `4` | `EXIT_COLLISION` | two models claim the same calc name with different formulas | resolve before approving DAX |
| `5` | `EXIT_ENGINE_SOURCE` | **live** ✅ reproduced: a non-canonical `--engine` without `--allow-noncanonical-engine` | see §1.2 |
| `6` | `EXIT_EMPTY_MODEL` | **live** — a model would open and load **zero rows** (an Import partition over a flat file that never landed) | read `<bundle>/empty-model-check.json`; see the block below |
| `7` | `EXIT_INVALID_PBIR` | **live** ✅ reproduced — a shipped report FAILS the first-party `powerbi-report-author validate` (measured: `PBIR_ROLE_REQUIRED_MISSING` from a stubbed calc whose projection was dropped) | read `<bundle>/pbir-validity-check.json`; **bind the stub**, do not delete the visual |
| `8` | `EXIT_BLANK_PLACEHOLDER` | **live** ✅ reproduced — a handover-backed `BLANK()` placeholder is consumed by a report filter or visual field binding | read `<bundle>/blank-placeholder-check.json`; translate the calc or remove the consuming report dependency knowingly |
| `9` | `EXIT_BUNDLE_REWRITE` | **pre-engine refusal** (#250) — the `--output` bundle holds work an engine re-run would delete, a **different engine version** built it, **or the barrier cannot assess either question** (missing/empty/truncated baseline, `--slice-only`-backfilled baseline, unreadable engine version) | land into a FRESH `--output`, or acknowledge with `--accept-bundle-rewrite` / `--accept-engine-version-change`; the acknowledgement, the destroyed files **and the coverage gaps** are written to `<bundle>/bundle-rewrite-acknowledgement.json` |
| `10` | `EXIT_PATH_CEILING` | **pre-engine refusal** (#479): the projected canonical PBIP path exceeds Power BI Desktop's measured UTF-16 file or directory ceiling, or the estate cannot be assessed safely; workbook IDs do not shorten datasource or other residual source-derived paths. A datasource unit is projected only as its visual-free shell, so a longer datasource path is refused with the same exit after conversion, by the emitted-tree measurement | allocate a run under a short EXTERNAL parent instead: `python scripts/work_dirs.py <unit> --runs-parent <short-dir> --json`, then point `--output` at that run's `bundle/` and retry: `LongPathsEnabled` and `\\?\` prefixes do not make Desktop accept these paths |
| `11` | `EXIT_PROVENANCE_FAILED` | **post-engine refusal** (#576) — `<bundle>/source-provenance.json` could not be published, or the published result is not a pass: a failed or empty stamp, or one that contradicts itself (a `success`/`local_only` status carrying no inputs, a count that disagrees with its list) | read `<bundle>/source-provenance.json` — `phase.status` and `phase.errors[].code` name the cause; nothing downstream (adjudication, handover slices) ran |
| `12` | `EXIT_UNIT_IDS` | **staging or identity refusal** (#836): the host cannot hard-link selected workbooks, reconcile or enumerate the `engine-input/` mirror, verify the engine's report paths and unchanged source bytes, or safely restore a declared display name | keep the bundle as evidence; resolve the named source/destination or identity discrepancy and retry the same run. No copy fallback is attempted; a hard-link probe refusal occurs before reservation, while later failures reuse already reserved IDs |
| `13` | `EXIT_VALIDATION_UNAVAILABLE` | **applicable PBIR validation was not established** (#661): CLI absent, crash/timeout/unusable output, `PBIR_SCHEMA_UNREACHABLE` without a known defect, or no discovered report where the engine did not declare the report question inapplicable. Defects (exit 7) outrank it; the output is retained but not validated | read `<bundle>/pbir-validity-check.json`. Report the facts separately (tool present, schema access, defects); the cause of a schema failure is unknown unless the CLI says. `powerbi-report-author doctor --check-network` is a diagnostic only and does not clear a report-level `PBIR_SCHEMA_UNREACHABLE`. Never disable TLS verification or change trust stores automatically |

❌ **Correction: exits 5 and 6 are NOT "pending branch only"** — the previous edition said so, and
§5.1 check 10 was written against the same stale assumption. Both shipped 2026-08-13 (#109, #111).

⚠️ **One run, one exit code — but an estate can trip more than one gate.** `final_verdict()` returns
the **first** blocking verdict in a fixed order (collision → DoD → invalid PBIR → BLANK() placeholder → empty model), so a
bundle that is both `failed` **and** carries an empty model exits **3** and never mentions 6 in its
exit status. Both quieter verdicts are **printed** before the exit code is chosen, so neither is ever
hidden — read the text, not just `$LASTEXITCODE`.

⚠️ **Exit 7 exists because the engine's own definition of done never runs the Microsoft validator
over its own output.** Measured 2026-08-18 on engine 2.151.0: a report that fails `validate` with
`PBIR_ROLE_REQUIRED_MISSING` was graded `definition_of_done: warn`, `0 error`, `Viz=built`. The
engine's always-on linter (`pbir_lint.py`) is hand-rolled and has no required-role rule, and its real
`--validate` pre-gate is default-off *and* explicitly "never changes the structural aggregate" when
enabled. ⚠️ **Two corrections from the 2026-09-03 audit (issue #486).** (1) An earlier version of
this paragraph said *"filed upstream as #220 / #221"* — **those are OUR issue numbers, not
upstream's**, and this is exactly the two-ranges trap `AGENTS.md` warns about (a bare `#220` reads as
plausible in either tracker). The upstream counterparts are
[`Yarbrdab000/tableau-fabric-skills#143`](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/143)
(fixed 2.166.0) and
[`#144`](https://github.com/Yarbrdab000/tableau-fabric-skills/issues/144). (2) **#144 is CLOSED
COMPLETED but carries ZERO comments** — no fix version, no evidence — so this claim is
**NOT retracted**: keep exit 7 and `check_pbir_valid.py` binding until someone measures whether the
DoD now runs `validate`. A comment-free closure is not a measurement.
`check_pbir_valid.py` delegates to the first-party CLI and
makes the verdict bind. It degrades to `SKIPPED` (never blocks) when that CLI is not on PATH, and
reports `ERROR` — also non-blocking — when the validator itself cannot form an opinion.
The empty-model block *is* printed — deliberately before the verdict, and on a pass as well as a
fail — so **read the log body and `empty-model-check.json`, not just `$LASTEXITCODE`**. ⚠️ reported:
this is exactly what happened on the cold run, which saw the `EMPTY-MODEL CHECK` block and an exit 3.

Note `warn` is **deliberately allowed through** — it is the normal state of a real migration
(deferred visuals, stubbed calcs), and blocking on it would make the wrapper useless ✅ verified
(`DOD_BLOCKING = {"failed"}`).

Reference run ✅ verified from `_convert.log`: `bound=23/38 failed=15 warned=20`, the wrapper returned
**3** and refused to hand the bundle on. **That is the wrapper working, not the wrapper breaking.**

> ⚠️ **`--approved-dax` re-runs are DELETE-AND-RECREATE, not merge.** The engine `rmtree`s the
> `.SemanticModel` folder, the whole `.pbip` project dir and `<name>.Report` before rewriting them,
> and the stale-output guard *exempts* that path — so the most destructive re-run is the one that
> needs no `--force`. **All DAX approvals land in ONE run; per-workbook agent work starts only
> afterwards.** ✅ verified from `run_estate.py`'s own docstring.
>
> ✅ **This is now ENFORCED, not just documented** (#250). Before the engine runs, `run_estate.py`
> re-hashes **every file in every folder a re-run deletes** (`pbip/`, `semantic_models/`, `reports/`,
> `data/`) against the `engine_output_tree` baseline in `input_manifest.json`, plus
> `engine-output-receipt.json` and `generated_artifacts`. It **exits 9** naming what would be
> destroyed. Proceeding needs `--accept-bundle-rewrite`; a bundle built by a **different engine
> version** is refused separately and acknowledged with `--accept-engine-version-change` —
> deliberately two flags, so accepting a known engine bump does not silently waive the destruction
> guard.
>
> ⚠️ **"Cannot assess" blocks too, and that is the point.** A missing, empty, truncated or
> `--slice-only`-backfilled baseline, or an engine version that cannot be read, is an explicit
> indeterminate state — never a pass. The first cut reported *clean* through five such routes and a
> reviewer destroyed a sentinel through each at exit 0. **Bundles built before this shipped have no
> `engine_output_tree`, so their first destructive re-run will need both flags** — that is the
> intended cost of not being able to prove what is in them, and it is **one-time**: that
> acknowledged run writes the tree, and the next pristine invocation exits 0 again. `--slice-only`
> never runs the engine and is exempt.
>
> ⚠️ **`_build/` inside a `pbip/<project>/` folder DOES trip the barrier — deliberately.** It is
> this repo's durable replay-script convention (*"every edit re-runnable from `_build/`"*), so it is
> exactly where an agent's re-runnable work lives, and it sits inside a directory the engine
> `rmtree`s. A **bundle-root** `<bundle>/_build/` is outside the destructive roots, is never deleted,
> and is not guarded. The scope is the folder the engine destroys, not the folder name.

What a bundle contains ✅ verified against the reference bundle by listing it, 2026-08-13:

| path | what | may I edit it? |
|---|---|---|
| **`summary.md`** | **read this first** — the engine's human-readable estate report (~30 KB). Opens with the DEFINITION OF DONE verdict and a one-line reason **per failing workbook**, then the pending review gates, then a copy-pasteable list of every openable `.pbip`. It answers "what happened and why" faster than any JSON here | no |
| `report.json` | the engine's full estate report (~1.8 MB for 38 workbooks) — the machine-readable form of the above | no |
| `handover/` | one slice per workbook, so a per-workbook agent never loads the whole report | no |
| `pbip/` | **the working copy** — one folder per deployable unit; what `deploy_estate.py` reads | **yes** |
| `reports/` | the engine's pristine report output — reliable baseline for `diff` | **never** |
| `semantic_models/` (when emitted) | pristine model output — baseline only for a working model with a counterpart | **never** |
| `data/` | flat-file data landed next to the models that import it (4 folders on the reference bundle) | no |
| `empty-model-check.json` | the exit-6 verdict: every model, its partitions, and why any of them would load zero rows. **Written on every run, pass or fail** | — |
| `phase-timings.json` | per-phase elapsed seconds — see the note under §2's table for what it does *not* cover | — |
| `engine-output-receipt.json` | hashes of the engine's output **and `engine` — what built this bundle** (§1.2). Read back by the pre-engine rewrite barrier (exit 9) to tell engine output from downstream work | — |
| `input_manifest.json` → `engine_output_tree` | the barrier's authoritative baseline: **every** file in every folder a re-run deletes, with no format allowlist (so PBIR JSON and `textscan` extracts under `<project>.Data` are covered, which the receipt's suffix list does not reach). Absent ⇒ the next destructive run is indeterminate and blocks | — |
| `bundle-rewrite-acknowledgement.json` | present only when someone knowingly re-ran the engine over downstream work, a different engine version, or a bundle that could not be assessed — records when, which flag, every file destroyed, and every coverage gap | — |
| `input_manifest.json`, `source-provenance.json` | what went in, and where upstream it came from | — |
| `deploy-journal.jsonl` | written by step 6, not step 5: intent-then-outcome per item (§6.1) | — |
| `deploy-estate-id.txt` | **minted at first deploy — keep it with the bundle** (§3.3) | — |

#### Engine model-baseline availability

`reports/` is the pristine engine baseline / model-unbound report pass. `semantic_models/` is
conditional: a 12-workbook estate audited on 2026-08-24 had report baselines for all 12, but only 4
model pairs (33%); the remaining 8 working models had no pristine baseline counterpart. An unpaired
model does **not** mean “no changes were needed” — it means model churn is unmeasurable for that
unit.

Before diffing a model, verify its pristine baseline counterpart exists. Record an absent counterpart
as **BASELINE UNAVAILABLE**, distinctly from a clean/no-change diff; a tool using exit codes must
give that state its own non-success/skip result, following `check_stub_measures.py`'s rule that “no
stubs” and “no model” never print or exit the same way. Only an existing pair can produce “no
changes.”

For an engine-gap distribution, publish separate report and model denominators, state the paired-model
coverage, and do not generalize model churn from the paired subset to the whole estate. The first
field distribution in [issue #274](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/274)
is report-complete but model-covered for 4 of 12 workbooks; treat any estate-level reading as
report-biased unless that coverage is made explicit.

**`pbip/` is not one folder per workbook.** On the reference bundle it held **39** folders = **23**
converted workbooks + **16** datasource-only semantic models ✅ verified by reconciling `pbip/`
against `report.json`. That is model-first migration working as intended: a shared published
datasource becomes one model, not one per consumer. **The item count is not the workbook count** —
get the real number from `deploy_estate.py --dry-run`.

#### If one model is empty and the rest of the estate is fine

The verdict says *"never deploy it: it looks finished and shows nothing"*, and the two fixes it
offers — land the file and repoint the partition, or make the table live — are both *repairs*. On a
workshop clock the third option is usually the real one: **deploy the other N and leave that one
behind.**

✅ **Use the supported skip path — do not hand-move folders.** Verified against
`deploy_estate.py --help` and the module docstring: `--skip <unit>` withholds one named unit, and
`--skip-empty-models` withholds every unit that `<bundle>\empty-model-check.json` reports EMPTY.
Issue #127 is closed by #140.

Run a dry run first and confirm the item count drops by the withheld unit's model/report count:

```powershell
python scripts\deploy_estate.py --bundle <bundle> --workspace <workspace-id> --skip-empty-models --dry-run
# or, for one known unit:
python scripts\deploy_estate.py --bundle <bundle> --workspace <workspace-id> --skip <unit-id-or-legacy-name> --dry-run
```

On compact-ID runs, `--skip` accepts either the physical `uNNNN` unit ID or its indexed legacy name.
The pair key and empty-model withholding stay keyed by the physical ID; only the Fabric item name and
project placement use the legacy name.

The count dropping by exactly **2** (the model and its report) is the confirmation signal — a drop of
1, or no drop, means you withheld a model-only unit or named the wrong folder. A `--skip` name that
matches no directory under `<bundle>\pbip` refuses to start rather than silently deploying it.
Record the withheld unit in the brief: an accepted gap is a decision, an unmentioned one is a
defect. The real run exits **3 / `EXIT_INCOMPLETE`** when the attempted deploy succeeds but a unit
was withheld (§2 step 6).

#### Package one folder per unit, before you hand any of it to an agent

The bundle is organised for the **engine**, not for whoever picks up one report. Engine output is
keyed by sanitized workbook name, oracle renders and numbers by **bare view LUID** in a flat tree
*outside* the bundle, and the source asset is LUID-prefixed in a third place — four naming schemes
across two trees. So both gates need `--source`/`--oracle` paths that **cannot be derived from the
unit path**, and getting one wrong is silent: `check_reference_readiness.py` returns
`CANNOT_ESTABLISH` (exit 3), which reads as *"this unit is broken"* rather than *"you did not tell
me where the workbook is"* (issue #446).

This handoff is **after deterministic emission**; conversion output is not agentic dispatch
readiness. Apply the authoritative [conversion, dispatch, and fidelity boundaries](reference-readiness.md#conversion-dispatch-and-fidelity-boundaries),
before handing off the constructed package. Construction is only `ASSEMBLED`; final Phase-1
dispatch requires the current package-only `START_READY` result.

```powershell
python scripts\package_unit.py --bundle _bundle --unit <Unit> --brief <unit-specific-v2-brief> `
    --reference migrations\workbooks\<slug>\reference `
    --out _runs\<NNN>-<slug>\packages `
    --json _runs\<NNN>-<slug>\packages\packaging.json
# If status reports a data-access refusal, resolve it with the source owner before repackaging.
# Bind other independent packages separately when applicable:
python scripts\set_data_folder.py --package <absolute-package>
# Final Phase-1 readiness (stdout-only JSON; never a file-valued --json):
python scripts\check_reference_readiness.py _runs\<NNN>-<slug>\packages\<Unit> --json -
# Diagnostic work, not COMPLETE:
python scripts\check_unit.py _runs\<NNN>-<slug>\packages\<Unit>
# After final-v3/v4 evidence: H is supplied by the caller, never discovered on disk.
python scripts\check_unit.py <package> --scope all --receipt-sha256 <caller-held-final-sha256>
python scripts\promote_unit.py --package <package> --slug <slug> --receipt-sha256 <caller-held-final-sha256>
# Optional v4 human acceptance: keep the closed approval JSON at <run>\assessment\approvals\<unit>.json.
python scripts\check_unit.py <package> --scope all --receipt-sha256 <H> --approval-record <approval.json>
python scripts\promote_unit.py --package <package> --slug <slug> --receipt-sha256 <H> --approval-record <approval.json>
```

`--reference` is optional and accepts one existing manual-capture `reference\` directory for exactly
one unambiguous workbook occurrence in the engine report, with no workbook/datasource kind collision.
Both CLI and direct construction enforce that identity before reading reference contents.
Before any reference read, it checks the source root, ancestors and
manifest through the existing local no-follow boundary; declared image members must also be regular
non-reparse files. UNC/device spellings, junctions and symlinks are refused, not resolved through.
The source must be disjoint by path and native identity from `--out` and the final, staging and
retired package locations — **do not put the reference under `--out`**. A `--json` destination must
also be outside the reference tree and must not be a native alias of any retained member, including
the manifest or an image. Unsafe or unassessable reporting aliases are usage refusals before reference
reads or output creation; even a refusal report must not overwrite an original. These checks and holding the
declared original bytes precede any constructor mkdir or scratch cleanup, for both CLI and direct
calls. This is snapshot admission, not a concurrent-filesystem-adversary guarantee.

It copies only the existing manifest and its declared images, and declares `artifacts.reference`
before the normal package seals. It never restamps hashes, raises grades or forges oracle evidence.
Before copying, the closed capture contract rejects unknown fields, validation-grade capabilities,
non-null numeric or filter-state assertions, malformed typed metadata and recognized private paths
or credentials. It requires default/empty state, `numeric_oracle: null` and the provider's existing
layout/text ceiling; unsupported input is refused, never rewritten or silently stripped. See the
[manual-reference contract](reference-capture.md#one-manual-request-after-bounded-recovery).
Malformed/empty manifests and missing/unsafe members also refuse construction without changing
originals or old targets. Mismatched source/image identity remains subject to the existing
role/readiness refusals; successful construction does not establish its admissibility.

This admission path is **fresh-target only**. If `packages\<Unit>` already exists — clean, sealed or
edited — retain the screenshots outside it rather than selecting a replacement directory and losing
prior work. `--discard-package-edits` cannot be combined with `--reference`, and a target that appears
during assembly is not replaced. A cached `capture_tableau_reference.py` no-op does not admit newly
dropped files: only members already declared by its preserved manifest can enter the package.
Construction remains diagnostic; all ordinary binding, role-identity and final package
`START_READY` obligations still apply.

❌ **Final manual completion remains blocked by #664:** `check_unit` still interprets canonical
manual names/types differently from the reference/readiness authority. The producer/grouper fix in
PR #658 does not fix that consumer or make an entry-ready manual package final-complete.

The final check and promotion use **identical exact lowercase 64-hex H**, without a prefix. For v4,
an optional external approval record binds the human's explicit acceptance to the exact unit,
package revision, and open finding IDs; the file must remain outside the package. It does not change
receipt bytes or excuse missing evidence. Only the
all-scope checker may return COMPLETE/0; tokenless all-scope and every layer scope are not COMPLETE.
It judges the current pinned owned/import package, original W, current v2 brief and all remaining
data/AI/visual/history evidence. Current v2 numeric `none` waives comparison only, with the exact
numeric disclosure; required/unknown scope remains `CANNOT_ESTABLISH(NUMERIC)`/nonzero.
Preserve the checker's current-snapshot disclaimer: no authenticated producer, original commissioning,
latest-ever snapshot, durable persistence or receiving-machine proof. Full
[Phase-2 contract and disclosures](../scripts/README.md#phase-2-complete--one-caller-pinned-current-snapshot-check).
`--force` conflicts with H before effects; force never overrides shipment guards and records exactly:
**PROMOTED unchecked; Phase-2 COMPLETE was not established.**

For a shared datasource, construct **each unit separately with its own current v2 brief**. The
consumer construction command also receives `--provider-package <absolute-provider>`. Then:

```powershell
python scripts\set_data_folder.py --package <absolute-provider>
python scripts\set_data_folder.py --package <absolute-consumer> --provider-package <absolute-provider>
python scripts\check_reference_readiness.py <provider-package> <consumer-package>
```

The final command emits one privacy-safe JSON result and never performs those mutations for you.
Only whole-cohort `START_READY / 0` permits dispatch; inspect every ordinal's `failed_stage`/codes
on exits 1 or 3. Reference `READY` or `NOT_APPLICABLE`, assembly JSON and stored binding success
are insufficient. `BOUND` remains `UNVALIDATED`. Keep each reference grade/ceiling in
`limitations_encountered`. Sanitize **before** transfer, bind at the recipient, then rerun the
final check; moving a bound package invalidates applicable binding. Detailed
[authority/exit contract](reference-readiness.md#final-package-start_ready-562-622).

**`--out` now names the canonical `packages/` directory itself.** Each unit lands directly at
`packages/<Unit>/`. On a compact-ID run, `<Unit>` is the `uNNNN` unit ID. Both gates recognize a target beneath `packages/` as package-shaped even if an
interrupted assembly has not written `package-manifest.json`, so it never borrows the run's flat
`oracle/` or `reference/` evidence. A completed package's marker preserves the same isolation when
the package is copied elsewhere. Nested `packages/<batch>/<Unit>/` layouts remain readable for
compatibility, but are no longer the default. The evidence-discovery contract and controls are in
[`docs/migration-phases.md`](migration-phases.md).

What to check in the output:

- **Exit 1 is informative, not a failure.** It means the engine's `report.json` lists a unit with no
  `pbip/` working copy. On the reference estate that is 5 of 67 — 4 workbooks whose conversion
  produced no report plus 1 datasource — and they are still packaged for their source, reference and
  handover. Deriving the unit list from `pbip/` alone drops them silently.
- **`handover.md` is the agent's entry point**, one finding per line with a stable prefix, emptied
  visuals first:
  `Select-String -Path _runs\<NNN>-<slug>\packages\<Unit>\handover.md -Pattern '^EMPTIED_VISUAL'`
  (this runbook's commands are PowerShell; `grep` is not available there). They render blank on a report
  that validates clean, and nothing else in the toolkit surfaces them.
- **`package-manifest.json` carries every omission with its reason.** A render is attributed by
  **`workbook_luid` only** — a display name is not an identity, and #450 measured that class failing
  open in `check_unit` on 360 of 360 real records. A render that cannot be tied to a workbook by LUID
  is omitted, never copied in because it was in the same capture. On the reference estate that is 4
  renders belonging to two same-named workbooks the engine disambiguated on disk — real evidence,
  genuinely unattributable, correctly left out.
- **`oracle/` is layout/text grade only** — default view state, no `?vf_` pinning. Record that ceiling
  in `limitations_encountered`; a visual PASS signed off on it alone is overstated.
- **A `.png` and a `.svg` of the same object are different evidence, not duplicates.** The PNG is the
  one leg an agent can *look at*; the SVG is a **greppable data oracle** whose `<text>` elements carry
  the real label and value strings, so exact figures read out with no OCR — measured on this estate's
  `HR | Summary` dashboard, **122 `<text>` elements** including `Human Resources Dashboard`,
  `Active Employees` and `7,984`. ⚠️ Not universal: a chart whose labels render as paths carries
  **zero** — measured, **four** worksheets in that workbook (`Hired By Year`, `Terminated By Year`,
  `Age Groups`, `Education Levels`) — so absence of text is not absence of content; fall back to the
  PNG.
- **Oracle recovery is local and leg-selective.** After grouping completed batches, retry only
  eligible gaps from the grouped workbook evidence, then consolidate again:
  `python scripts\capture_tableau_oracle.py --run C:\...\_runs\123-unit --retry-failed-from migrations\workbooks\<slug>\reference --out C:\...\_runs\123-unit\oracle-retry-1`
  followed by `python scripts\group_oracle_by_workbook.py --oracle-root C:\...\_runs\123-unit`.
  Recovery accepts only grouped `tableau-oracle-workbook/1` manifests from the configured server/site,
  requires an intact absolute `--run`, and writes an absent/empty `--out` below that run. It retries
  only final `transient`, exhausted `session_lost`, and render `truncated` legs; a successful data leg
  never recaptures because the render failed, and a successful render never recaptures because data
  failed. A grouped success whose artifact is missing or digest-mismatched means **re-run grouping**,
  not metered recovery. `--workbook`, `--limit`, global render flags and `--reference-best` conflict
  with recovery; worker/timeout/attempt/budget tuning remains available. The freshness ceiling is the
  published view's `updatedAt` metadata only, not datasource or extract freshness.
  - Use local, non-reparse paths. Recovery rejects remote/device spellings before filesystem access,
    and checks the run, source/artifact paths and output ancestors without following junctions or
    symlinks. Do not replace/relink files during these snapshot checks; no locking/atomicity is claimed.
  - After changing capture tooling, **re-merge first** so each selected leg carries its own API policy.
    A newer data-only batch's top-level `max_age_minutes` is not the older failed render's cache policy.
    New captures record the effective API, including the unpinned **3.21** default. Legacy null/missing
    API pins use their own capture's capability configuration or the established producer default;
    `rest_api_version_source: legacy_producer_default` names an inference, not historical proof.
    Missing or incompatible selected API/cache evidence refuses before sign-in; do not fill it from
    an unrelated batch. A selected data leg's API must also match trusted configuration.
  - Once bounded recovery is exhausted, run the same grouper with
    `--manual-reference-handoff`. Present the exact consolidated request in
    `oracle-grouping-report.json`, not a separately assembled list. Record supplied context, retained
    paths, source SHA-256, manual origin and the actual image-inspection note back into those rows.
    Required visuals still need originals when no render tier was selected; missing revisions and
    local-copy/identity problems are named repair gaps. The handoff is retained in the existing
    report beside each accepted batch. Repeat, reordered **and ordinary unflagged** regrouping of
    that exact cohort preserves the original request text, timestamp and response fields. Added or
    removed batches and malformed/conflicting immutable state refuse instead of resetting the
    request. Do not edit the original request rows except their documented response fields; captions
    are not identity. For older last-batch-only reports, enumerate their complete original cohort.
    Printing still does not prove delivery.
  - Reused capability reports say `probe_performed: false` and retain `reused_from_grouped` provenance.
    Their probe counts are historical, not fresh probes. Different tier/API reports do not block
    ordinary per-leg grouping: ambiguous aggregate reports become null, without losing leg evidence.
    Only incompatible **selected failed-leg** policies constrain a retry, not an older probe or an
    unrelated successful leg. No capability probing occurs in recovery. Reused warnings are validated
    as string arrays and redacted before bounded console output; full manifest scrubbing remains active.
  - A render-only success prints its attempted leg (`svg=ok`), not a synthetic data failure. Unknown
    statuses or malformed consumed fields refuse before a no-work verdict. Read refusal positions
    against the numbered input manifests/views; diagnostic text deliberately omits unchecked values.
    The [recovery contract](reference-capture.md#local-recovery-retries-start-from-grouped-evidence)
    lists the precise policy, path and freshness boundaries.
- **Three files in the package are load-bearing rather than incidental**, and the package's own
  `README.md` now names them: `report.json` (this unit's engine classification — what earns a
  datasource-only unit its `NOT_APPLICABLE`), `source-provenance.json` (the only trusted route to a
  workbook LUID; read `origin.match` before trusting a render) and `engine-output-receipt.json`
  (`engine.version`, so version drift stays checkable). ⚠️ All three are **scoped to this unit**:
  `report.json` in particular is rebuilt from an allowlist, so a package names one unit and no other
  — do not read it as an estate census.

### Step 6 — deploy

```powershell
python scripts\deploy_estate.py --bundle _bundle --workspace <workspace-id> --tenant <tenant-id> `
    --estate-db _assessment\estate.db --journal _bundle\deploy-journal.jsonl --dry-run
```

**Always `--dry-run` first.** It prints, per workbook, where it would land and whether it is
`model + report` or `model only`, how many folders it would create, how many workbooks have no known
Tableau project (they land at the root), and finally the **item count** — *"the number to agree
BEFORE deploying, since each item carries a cost in the customer's capacity and licensing terms"* ✅
verified. On the **2026-08-12 reference bundle** a dry run plans **76 items** — 39 units × 2, minus
2 reports skipped as empty ✅ re-verified 2026-08-13 by calling `discover()` + `report_is_empty()`
offline against that bundle. (The cold run's newer bundle landed on 76 too, but only *after* the
empty model was withheld — do not read one estate's number as the other's.)

Then drop `--dry-run`.

⚠️ **Budget ~25 seconds per item, and say "about half an hour", not "about a quarter of an hour".**
The previous edition said *"~13 min / 64 items"* (~12 s/item) and was **2.4× optimistic**: measured
2026-08-13, **76 planned / 74 created took 30.4 minutes** — ~24 s per item, with nothing failing. It
is simply slow: every item is a create plus a `202` polled to a terminal state, and the poll's
own first sleep is 3 s ✅ verified (`await_operation`). This is the **only planning number an
operator has**, so an under-promise here is half an hour of silence in front of a customer.

**Confirm the rate from the journal after the first ten items** rather than trusting either number —
one line is appended per intent and per outcome, so it is a live progress meter:

```powershell
# in a second shell, while the deploy runs
(Get-Content <bundle>\deploy-journal.jsonl | Measure-Object -Line).Lines   # re-run; watch it climb
Get-Content <bundle>\deploy-journal.jsonl -Tail 3                          # what it is doing right now
```

Elapsed ÷ items-done, extrapolated to the dry-run count, is a better estimate than anything in this
document — and it is the number to give the customer once you have it.

`deploy_estate.py` exit codes ✅ verified (the `EXIT_OK` / `EXIT_FAILED` / `EXIT_PREFLIGHT` /
`EXIT_INCOMPLETE` constants):

| exit | constant | meaning | what to do |
|---|---|---|---|
| `0` | `EXIT_OK` | everything planned was deployed (skipped-as-empty reports are reported honestly, not counted as deployed) | proceed |
| `1` | `EXIT_FAILED` | at least one item failed, **or one or more workbooks were refused** — the run names them | fix the named failures/refusals, then re-run the same command to resume |
| `2` | `EXIT_PREFLIGHT` | never started: workspace missing, no access, item budget does not fit, an unreadable empty-model report was requested, or a `--skip` name matched no unit | fix the preflight/refusal message; for a bad `--skip`, use a directory name under `<bundle>\pbip` (or `--dry-run` to list them) |
| `3` | `EXIT_INCOMPLETE` | everything attempted succeeded, but one or more whole units were deliberately withheld by `--skip` / `--skip-empty-models`; nothing was created for those units, so the estate is knowingly incomplete | repair the withheld units, then re-run without the skip to finish the estate; a caller that intentionally withheld them may accept exactly this code |

What it does, in order, and why the order is not negotiable:

1. **preflight** — workspace readable, item budget fits (`1000` per workspace minus what is already
   there, minus 10 % headroom ✅ verified);
2. **folders** — mirror the Tableau project tree (`--estate-db`), or `--no-folders` for a flat root;
3. **models first** — a report cannot be rebound to a model that does not exist yet;
4. **rebind** — `definition.pbir` arrives as `byPath` (a Git-integration mechanism the service cannot
   resolve) and is rewritten to `byConnection` with the model guid *inside* the connection string as
   `semanticModelId=<guid>`;
5. **reports**.

Three service behaviours encoded here, each of which silently produces a broken deployment if you
hand-roll it ✅ verified from the module docstring:

- the five-field `byConnection` form everyone quotes is PBIR schema **1.0.0**; schema **2.0.0**
  declares `additionalProperties: false` and allows exactly `connectionString`. Sending the old form
  gets `Workload_FailedToParseFile`; omitting the guid gets `InvalidConnectionInformation`.
- **`202 Accepted` tells you nothing.** Create returns an empty body; a FAILED operation is
  indistinguishable from success until `/operations/{id}` is polled. **This is not only a create
  problem** — it applies to every long-running item call, including the `getDefinition` a verifier
  reaches for. See §5.1 check 8, where the naive version fabricates a plausible false defect.
- **Duplicate item names.** Cite the deployer's settled source-of-truth; do not restate an older
  contradiction here:

  > **Measured against a real Fabric tenant, via this script's own path** (`POST
  > https://api.fabric.microsoft.com/v1/workspaces/{id}/items`, Create Item, item types `Report` and
  > `SemanticModel`): **Fabric did NOT reject a second item with the same `displayName` and type** —
  > two identical pairs sat side by side in the workspace afterwards.

  ✅ verified 2026-08-13 from `deploy_estate.py`'s module docstring. The code still handles
  `ItemDisplayNameNotAvailableYet`/`ItemDisplayNameAlreadyInUse` defensively as *"already there, go
  verify"*, but the same source states those errors have **never been observed** for this create path
  and are **not** evidence that the service rejects duplicates. Operational rule: assume a duplicate
  name will be *accepted*, and let the journal (§6.1), run lock and ownership guard (§3.3) do the
  protecting. Nothing downstream catches it if you are wrong.

---

## 3. Decision points — stop and ask

**Gate B — after parse + source checks, before building.** Present these as **ONE block, not four serial stops**: serial
stops are the same questions with strictly more waiting, and each is another chance to catch the
customer out of the room. Where the brief (§1.5) already answered one, **apply it and say so** — do
not re-ask.

1. Published datasources → fetch the `.tds` as read-only evidence and apply the owned default (see §1.5 delivery target); ask only if the plan must change.
2. Unproven live sources → follow [live-source-reachability](../.github/skills/live-source-reachability/SKILL.md);
   distinguish structural findings from human credential/dialog stops, or use the brief's model-only
   unvalidated fallback.
3. Extract-only sources → explain what the saved copy means: “Power BI can review these
   saved rows, but they won't update from the original database.” Report the extract date
   if known, otherwise “unknown”. Repeat this limitation at handoff. If live data is required
   or snapshots are prohibited, stop that workbook for a human decision before using the copy.
   Never substitute a copy for a known database without approval.
4. The high-severity `limitations_encountered` digest → proceed, or narrow scope.

Name the project, workbook and source, what Power BI can use, and what remains unverified.
Group identical decisions only for the same source and scope. Continue independent workbooks.
A fallback clears neither credentials nor validation. Reuse actual choices; never infer
authorization from autonomy.

### 3.1 After assess/lineage — published datasources

A workbook pointing at a published datasource has its calcs on the *server*. Migrating the workbook
first rebuilds an incomplete model.

Fetch the `.tds`/`.tdsx` as read-only evidence; that is not delivery. Apply the owned default
without asking. Ask only if the plan must change, for example when two distinct published providers
that one binding cannot share force a split.

### 3.2 After convert — the DoD gate (`exit 3`) and the empty-model gate (`exit 6`)

`bound=<X>/<N> failed=<F> warned=<W>` is the whole decision. Read the *per-workbook* detail, never the
summary line: start with `summary.md` (one line per failing workbook, in English), then `report.json`
and the `handover/` slices.

**Ask:** resolve the failing workbooks, explicitly accept them as out of scope, or narrow the estate?

**Do not deploy an `exit 3` bundle** because "most of it is fine". If the customer accepts the gap,
record that acceptance in the brief — an accepted gap is a decision, an ignored one is a defect.

**Ask about any empty model in the same breath, because you will only get one exit code.** A bundle
that fails the DoD *and* contains a model that would load zero rows exits **3** and never says 6
(§2 step 5). Read `empty-model-check.json` on every run, and put the question in this same block:
repair it (land the data, or make the table live), or quarantine the unit and deploy the rest — the
folder-move recipe and its dry-run confirmation are in §2 step 5.

### 3.3 Before deploy — the ownership decision

`--adopt-existing` is **not a default**. It means *"take ownership of same-named items already in the
workspace"*, and it **overwrites them in place** ✅ verified.

| situation | do |
|---|---|
| empty or first-time landing zone | nothing — the normal path |
| the landing zone **is ours**, but the journal was lost | `--adopt-existing`, having confirmed the workspace really is ours |
| an item of that name exists and is **not** ours | **do not adopt** — rename the workbook, or use a separate workspace |

Why the guard exists: Fabric item identity is only `(displayName, type)`. An unrelated customer
report called e.g. `Sales` was indistinguishable from ours and **was overwritten in place**, reported
as *"already existed — definition updated"*. And a second estate deployed into the same landing zone
silently overwrote a same-named item from the first — one item where there should have been two, the
first project's folder left empty, and **both runs exited 0** ✅ verified from the module's comments.

**`deploy-estate-id.txt` — keep this file with the bundle.** It is minted into the bundle on first
deploy (`<bundle-name>-<12 hex>`) and is what lets a re-run recognise its own work ✅ verified
(`estate_identity()`). Naming the estate after the bundle *directory* was measured wrong in both
directions: too strict (a copy, a rename, an unzip as `bundle (1)`, or merely tab-completing a
different **case** on Windows made a legitimate re-run refuse the entire estate) and too loose (two
customers whose bundle folders were both called `bundle` silently overwrote each other, exit 0 both
times). Copy it, rename it, re-zip it — the identity travels. Lose it and a re-run will refuse.

A refused workbook is **skipped, not fatal**: the rest of the estate deploys and the run exits 1
naming the refusals ✅ verified (`_refusals` / `_announce_refusals` / `_run_all`). The refusal check
is **per workbook** on purpose — per item created a model and then discovered the report was foreign,
leaving an orphan; per estate let one colliding name block six already-deployed workbooks.

### 3.4 Any time — the credential wall

A refusal naming authentication, permissions or a sign-in prompt is a **final answer**. Try once.
Only a plainly transient timeout (a serverless warehouse cold-starting) earns a retry.

**Cap any unresponsive external system at ~2 minutes or 3 attempts, whichever comes first** — unless
the tool tells you it *is* the timer (some of our scripts self-bound and announce their own
deadline; killing one of those at 120 s records *no verdict at all*, which is strictly worse than
waiting). Then **stop and ask a specific question**: name the system, what you tried, the concrete
options. Never re-run the same call hoping for a different result.

**Autopilot does not override this.** It governs *choices*; a credential is a physical dependency on
a human.

---

## 4. Failure playbook

Ordered by what actually cost time.

> **Two rules that pre-empt half of this section.** ① A **`202 Accepted` is not an answer** — from
> any Fabric item call, create *or* `getDefinition`. The body is empty; you must poll the operation
> and then read `/result`. Parsing the `202` itself yields a clean-looking, entirely fictional
> result — see §5.1 check 8 for the recipe and the false defect it prevents. ② When a Fabric call
> disagrees with what you believe about your access, **check the token before you check the object**
> (§4.4).

### 4.1 `estate_survey.py` sits there doing nothing

| | |
|---|---|
| **symptom** | the command produces no further output and never returns. ⚠️ reported: 13 minutes lost; the tell was **0.11 CPU-seconds and zero network connections** |
| **cause** | it is **blocked on a hidden `getpass` prompt** for the PAT secret |
| **check** | `Get-Process -Id <pid> \| Select-Object CPU` — near-zero CPU with no sockets is a prompt, not work. Then: was the engine run through `scripts/run_engine_survey.py`? |
| **fix** | use `python scripts/run_engine_survey.py … --env-file .env`; it supplies the engine's legacy spelling and `--no-prompt` automatically |

**Why the wrapper is required** ✅ verified: our scripts document the secret as
`TABLEAU_PAT_SECRET`; the engine reads its legacy `TABLEAU_PAT_VALUE` spelling. The wrapper reads
either spelling from `.env`, exports both to the engine, and invokes it with `--no-prompt`.

**Correction to the folklore — the current engine is NOT silent.** ✅ verified by calling
`fetch_tds._resolve_auth` directly with injected seams: before prompting, 2.126.0 writes a loud
banner to **stderr**:

> `[auth] Tableau PAT secret: type it into THIS terminal now (input is hidden). Do NOT paste secrets
> into chat. For a non-interactive / agent-driven run, provide it instead via --pat-secret …`

The "no output at all" experience is consistent with the **older 2.113.0** tree, or with stderr being
redirected/swallowed. Either way the *hang* is real; the *silence* is version- and
plumbing-dependent. Do not rely on seeing the banner.

**`--no-prompt` turns it into an instant, explanatory failure** ✅ verified — it raises
`SystemExit: No Tableau PAT secret was provided. Supply --pat-secret …, set TABLEAU_PAT_VALUE, add it
to a git-ignored --env-file entry, store it in an OS keyring …`. **Always pass it.** The only reason
not to is if you genuinely intend to type the secret at a console.

Related, and *not* a hang ✅ verified: a missing PAT **name** raises immediately —
`Tableau PAT sign-in needs a token NAME (it is not a secret): pass --pat-name or set
TABLEAU_PAT_NAME.`

### 4.2 `run_estate.py` exits 3 with `bound=<X>/<N>`

Not a crash. Our wrapper refusing to hand a failed bundle downstream. See §3.2, and §4.3 for the
single most common cause.

### 4.3 A large slice of the estate is "skipped" — the union trap

| | |
|---|---|
| **symptom** | `pbip_status: "skipped"` on many workbooks, `bound` far below `workbooks_total`, but **`viz_status: "built"`** and a `.Report` folder exists |
| **cause** | ⚠️ upstream `Yarbrdab000/tableau-fabric-skills#124`: a **Tableau UNION** — a datasource with several relations — reports *every* member as having "no resolvable columns", and one unresolvable relation discards the **whole workbook** |
| **impact** | **14 of 38** on the reference estate (a further 1 failed for an unrelated, honest reason) |

**How to spot it, precisely** ✅ verified by querying the reference `report.json`:

```powershell
python -c "import json;r=json.load(open(r'<bundle>/report.json',encoding='utf-8'));[print(w['name'],'|',(w.get('pbip_warnings') or [''])[0][:120]) for w in r['workbooks'] if w.get('pbip_status')=='skipped']"
```

The warning reads:

> `manual attention required: embedded datasource '<name>' needs a storage decision (Direct-upstream
> rebuild not safe (relation '<a>.csv' has no resolvable columns; relation '<b>.csv' has no
> resolvable columns); the column schema IS readable -- what is missing is a storage-mode choice …)
> -- workbook .pbip skipped (model lands separately)`

⚠️ **The word "union" never appears** — ✅ verified: zero occurrences in the whole 1.8 MB
`report.json`. Search for `needs a storage decision` + `no resolvable columns`, not for `union`.

⚠️ **The warning names the WRONG datasource.** Upstream #124 established that the failing relations
belong to a *different* embedded datasource than the one named (11 of the 14 blamed a datasource that
was entirely healthy). **Do not spend time investigating the datasource in the message.**

**What it is not:** not a parse failure. Both parsers read 55/55 assets on the same run. The extracts
are present and typed — in the documented case, 11,807 real rows sat in the packaged `.hyper` that
was reported as unresolvable.

**What to tell the customer:** these workbooks were converted (the visuals built) but no semantic
model was produced, so there is nothing to deploy for them yet. It is a known upstream defect with a
filed issue — not a property of their data, and not a failed migration.

### 4.4 `WorkspaceNotFound` on a workspace you know exists

| | |
|---|---|
| **symptom** | `WorkspaceNotFound` / `EntityNotFound` (an HTTP **404**) for a workspace you can see in the portal — worst case, one you have *just* filled with items |
| **cause** | the token minted successfully **for the wrong tenant**. Fabric answers "not found" for a workspace your identity cannot see, so an identity problem arrives dressed as a missing object |
| **check** | **decode the token's `tid` before you check anything about the workspace** — the snippet in §1.3b prints `tid`/`aud` without printing the token |
| **fix** | re-mint scoped: `az account get-access-token --resource https://api.fabric.microsoft.com --subscription <sub-id-in-that-tenant>`. See §1.3b for why `--tenant` alone can make it worse, and why `deploy_estate.py --tenant` inherits the ambiguity |

⚠️ reported: ~15 minutes lost, and it recurred **four times across two independent operators on
2026-08-13** — every time presenting as a 404 rather than as an identity problem. If a `404` and a
`403` disagree with what you believe about your access, believe the token.

A genuine 404 (wrong workspace id, or an identity that truly lacks access) looks identical, so this
check is cheap *because* it is unambiguous: a `tid` that matches the landing zone's tenant rules the
whole class out in one command.

### 4.5 `deploy_estate.py` refuses a workbook

Read the refusal text — it is written to be actionable. Three distinct shapes ✅ verified:

| message contains | means | do |
|---|---|---|
| *"carries no marker from a previous deploy, and this run's journal has no record"* | an item of that name exists and is **not** ours | rename the workbook, use an empty workspace, or `--adopt-existing` **only if the zone is genuinely ours** |
| *"N items share this name, so which one to update is ambiguous"* | duplicates already in the workspace | remove the extras in the workspace, re-run |
| *"came from '<other-estate>', not '<this-estate>'"* | a **second estate** in the same landing zone | separate landing zone per estate — or `--adopt-existing` if you truly mean to overwrite |

### 4.6 Deploy stops partway naming connectivity

✅ verified: after **3 consecutive** `HTTP 0` failures (our client failing to resolve/reach the host,
not a service verdict) the run stops rather than marking the rest of the estate failed. A laptop
moving between networks mid-deploy previously burned through an entire estate emitting
`getaddrinfo failed`.

**Fix connectivity, then re-run the identical command.** Everything already deployed is skipped by
**content hash** — see §6.

### 4.7 `401 TokenExpired` mid-deploy

Handled ✅ verified: the token re-mints itself once on `401 TokenExpired` and continues. A 66-item
deploy previously outran its token and failed every remaining call. If you still see it, `az login`
has expired entirely — re-authenticate and re-run. ⚠️ If re-authenticating "fixes" it but the
workspace then 404s, you have changed identity as well as refreshed it — §4.4.

### 4.8 A report fails with `invalid package content stream`

The report has **no pages** (`pageOrder: []`), because the source workbook had no convertible
worksheets. ✅ verified: `report_is_empty()` detects this *before* the call and skips it with
`report has NO PAGES - skipping (the model is still deployed)`, so it should not reach you as a
service error. If it does, you are deploying by hand rather than through this script.

### 4.9 The engine's pristine output fails `powerbi-report-author validate`

⚠️ reported (issue #108), engine 2.126.0. Straight out of `run_estate.py`, no agent edits:
`PBIR_FORMATTING_PROP_UNKNOWN` on `azureMap` `dataPoint.defaultColor`, and `PBIR_ROLE_MAX_EXCEEDED`
on a `scatterChart` with two `Category` projections. Exit 1.

**We do not yet know whether the gate or the engine is wrong.** Do not present a red `validate` from
the engine's own output as a migration defect, and do not "fix" it by editing `reports/` (that is the
pristine baseline — §0). Also stale in the same area: `viz_fidelity` still labels these visuals
`shape_map`/`filled_map` and advises enabling a **preview feature that is no longer needed**. Do not
send a customer to that toggle.

### 4.10 Something feels stuck

**Report elapsed time whenever an operation exceeds ~60 s.** An anomaly in elapsed time or tool-call
count is a signal, not noise. Ground truth is readable *mid-run* — `phase-timings.json`, the deploy
journal, the artifact folder — and reading it early is what has caught real failures before a run
self-reported success.

### 4.11 `assess_estate.py` says DEGRADED, or exits 3

| | |
|---|---|
| **symptom** | the run finishes and `report.md` opens with a `DEGRADED` banner; the process may exit `3` |
| **cause** | one or more listings could not be read — a timeout, a dropped connection, or a refusal. Before #193 this was a **traceback** that discarded the whole run (three consecutive failures on one customer estate, on `customviews`, `groups/{id}/users`, `customviews`) |
| **check** | `listing_errors[]` in `assessment.json` (or the `listing_error` table in `estate.db`) names the endpoint, page, attempt count, elapsed seconds, and `transport: true` when no status code ever came back |
| **fix** | `transport: true` and slow (elapsed ≈ the timeout) → raise `--rest-timeout`; `transport: true` and fast → raise `--max-attempts` / `--retry-budget`; status `401`/`403` → a credential or permission problem, which **no retry can fix** |

**Exit `3` is not a crash — it is a refusal to let a partial inventory pass as an estate.** Exit `0`
with a blockquote banner means every primary listing was read in full and only a deliberate-use
signal is missing; that assessment is usable, with the retire tier flagged as unproven.

The pass-1 inventory is written to `_assessment/raw/` **before** the flakier passes run, so even a
later failure leaves the expensive part on disk.

### 4.12 Windows and PowerShell misreads — four ways the shell lies to you

All four are self-reported time sinks from a real customer engagement (issue #470), and none of them
is a defect in this toolkit. They are here because each one *looks* like one.

**① A succeeding command that looks failed: `NativeCommandError`.** PowerShell turns anything a
native process writes to **stderr** into an error record, and plenty of healthy tools report
*progress* on stderr — `git clone`'s `Receiving objects: …`, `pip`/`uv` progress bars, and any Python
script using `print(..., file=sys.stderr)` (which this repo does deliberately, so progress never
contaminates a `--json` stdout payload). Under `$ErrorActionPreference = 'Stop'` a red
`NativeCommandError` therefore appears for a command that **exited 0**.

> **Judge a native command by `$LASTEXITCODE`, never by whether red text appeared.** Capture it
> immediately, and never through a truncating pipe — `... | Select-Object -First 5` sets
> `$LASTEXITCODE` from the *pipeline*, not from your program:
>
> ```powershell
> git clone <url> <dir> 2>&1 | Out-String   # red output here means nothing on its own
> $code = $LASTEXITCODE                     # <- this is the verdict
> ```
>
> The same rule is why every gate in this repo is specified by exit code: `pylint` has been measured
> printing *"rated at 10.00/10"* while exiting 16.

**② `Remove-Item` cannot delete a bundle you were able to write.** Python is long-path aware, so the
pipeline can create paths that Explorer and `Remove-Item` refuse. The fix is documented — the `\\?\`
prefix **plus** a chmod handler, because a git repo inside the tree has read-only objects:

```python
shutil.rmtree("\\\\?\\" + str(root), onexc=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))
```

Full context, and why the ceiling bites in the first place:
[`docs/windows-path-limits.md`](windows-path-limits.md) (§5 *Reproducing it*).

**③ `Start-Process -ArgumentList` silently mangles a multi-word argument.** `-ArgumentList` joins its
elements with spaces and passes the result to the OS, so a display name containing a space is split
into two arguments. Measured cost: a whole `capture_tableau_oracle.py --workbook "Some Long Name"`
launch that matched **zero** views and reported no error, because `--workbook` is an exact,
case-insensitive published-name filter and the mangled value simply matched nothing.

> Do not hand-quote your way out of it. Put the command in a `.ps1`/`.py` file and launch **that**,
> or call the executable directly (`python scripts\capture_tableau_oracle.py --workbook "Some Long
> Name" --out _oracle`) where PowerShell's own parser handles the quoting. If you must use
> `Start-Process`, verify the child actually received the argument before trusting the run.

**④ An SSL probe fails where the toolkit succeeds — `requests` vs the Windows certificate store.**
✅ Verified 2026-09-03 against this repo: **`scripts/` contains no `requests` import at all.** Every
Tableau call goes through `urllib.request` (`scripts/tableau_http.py`, `capture_tableau_oracle.py`,
`assess_estate.py`, `tableau_render_capability.py`, `deploy_estate.py`, …), which uses CPython's
default `SSLContext`. On Windows that context is populated from the **Windows certificate store** via
`ssl.enum_certificates`, so an enterprise private CA or a TLS-inspecting proxy that an admin has
installed machine-wide is trusted automatically.

`requests` does not do this: it verifies against **certifi**'s static bundled PEM, which contains only
public roots. So an ad-hoc `requests.get(...)` probe raises `SSLCertVerificationError` against a
server the toolkit talks to happily — and the probe, not the server, is what is wrong.

Measured on the machine that wrote this:

```powershell
python -c "import ssl; print(len(ssl.create_default_context().get_ca_certs()), len(ssl.enum_certificates('ROOT')))"
# 98 69   -> the default context carries 98 CAs, 69 of them from the Windows ROOT store
```

> **Probe with the same transport the toolkit uses.** If you must use `requests`, point it at the
> Windows store (`pip install truststore` and `truststore.inject_into_ssl()`), and **never** reach
> for `verify=False` — that turns a diagnostic into a silent downgrade of every later call.

---

### 4.13 Desktop refuses to open a project and names a file that is too long

The tree is **physically** over Desktop's UTF-16 ceilings (file 259 / directory 247). The fix is a
short physical root: re-allocate with
`python scripts/work_dirs.py <slug> --runs-parent C:\t2p --json` and re-run the engine into it.

When relocating or rebuilding is blocked and you need Desktop only to open, refresh or capture, a
**same-user `subst` alias** is a measured fallback (2026-09-08, #566, on the committed issue-194
repro: a required path of **273** was refused; the same output root mapped to `R:` measured **253**,
opened, refreshed four real rows and captured the page). It is temporary, machine-local, not portable
and never the canonical path: `check_path_ceiling.py` still measures the physical tree, and no
receipt, package or promotion may claim path-safety because an alias opened it.

Safe sequence: prove the letter is unused → `subst R: <exact-existing-root>` → open only the mapped
`.pbip` → PID-scoped Desktop work → `Stop-Process -Id <literal pid> -Force` → `subst R: /d`. The full
recipe, the physical-fail/alias-open control and everything it does **not** prove:
[`docs/windows-path-limits.md`](windows-path-limits.md) (§6 *`subst` — a measured Desktop-open
fallback, never a repair*).

### 4.14 An old run folder refuses writes after the credential gate was retired

Trees armed by the retired credential gate keep its Windows deny ACE: the current user is denied
`(OI)(CI)(WD,AD,WA)` on each `fabric`, `pbip`, `*.SemanticModel` or `*.Report` folder, and every
child inherits it. Reads still work. Edits, refresh writes and Desktop saves fail with
`Access is denied`. Remove the deny only on trees you still mean to edit or refresh:

```powershell
python scripts\disarm_credential_gate.py <root>           # dry run: lists ARMED folders, exit 3 if any
python scripts\disarm_credential_gate.py <root> --apply   # removes them, exit 0 when nothing is left
```

It is idempotent, touches only your own explicit gate-shaped deny, and leaves other ACEs and the old
marker files alone. Exit 1 names a folder it could not read or clear, or one it skipped because you
also hold another explicit deny there (`/remove:d` would strip that one too). It also exits 1, before
scanning, if your user name has a letter the OEM code page icacls prints cannot hold; use the fallback.

**Manual fallback** (no script): for each `fabric`, `pbip`, `*.SemanticModel` and `*.Report` folder,
run the two lines below. Unlike the script, `/remove:d` also strips any other explicit deny you hold on
that folder, so check `icacls "<dir>"` first and re-add such a deny afterwards.

```powershell
icacls "<dir>" /remove:d %USERNAME%    # in PowerShell write $env:USERNAME
icacls "<dir>"                          # the line <DOMAIN>\<you>:(OI)(CI)(DENY)(WD,AD,WA) must be gone
```

Deleting an armed tree does not need a disarm (measured 2026-11-04 on a synthetic tree:
`rmdir /s /q`, Python `shutil.rmtree` and `Remove-Item -Recurse` all succeeded). `Remove-Item
-Recurse -Force` failed with `Access is denied`, because `-Force` rewrites file attributes and the
deny covers `WA`; drop `-Force` or disarm first.

---

## 5. Verification checklist

Run in order. Each line says what it proves — and §5.2 says what none of them prove.

### 5.1 What we can check

| # | check | how | pass |
|---|---|---|---|
| 1 | conversion was adjudicated | `echo $LASTEXITCODE` after step 5 | `0` |
| 2 | DoD not failed | `summary.md`'s first heading, and the `definition_of_done` line in the run summary | `status` ≠ `failed` |
| 3 | inputs are accounted for | `_sweep/parse-sweep.md` (§2 step 4 — **not** `_harvest/`) | `ours failed 0, his failed 0` |
| 4 | the item count was agreed | `deploy_estate.py --dry-run` | number matches what the customer signed off |
| 5 | deploy completed | `echo $LASTEXITCODE` after step 6 | `0`, or `3` when you deliberately withheld a unit (`1` = at least one failure or refusal — read the named list) |
| 6 | nothing was silently skipped | the final line: `all N item(s) deployed` **or** `N deployed; M skipped as empty` | M is a number you can explain |
| 7 | the journal has no unfinished intent | `Select-String -Path <bundle>\deploy-journal.jsonl -Pattern '"status":"failed"'` | no hits, or hits you have triaged |
| 8 | every report resolves its model | `python scripts\verify_bindings.py --workspace <workspace-id> --tenant <tenant-id>` (the API, polled) | exit `0`: every report resolves to a `SemanticModel` in this workspace; exit `1` = findings; exit `2` = the check could not be performed |
| 9 | the estate identity survived | `Get-Content <bundle>\deploy-estate-id.txt` | non-empty, and stored with the bundle |
| 10 | the engine version is recorded | `.engine` in `<bundle>\engine-output-receipt.json` (§1.2) | present, with `canonical: true` |
| 11 | no model would load zero rows | `<bundle>\empty-model-check.json` | `"status": "OK"`, or a unit you deliberately withheld with `--skip` / `--skip-empty-models` (§2 step 5) |
| 12 | connections the customer must make | `python scripts\connections_manifest.py --bundle <bundle>` (default ignored `_connections_manifest/`; any `--out` must be ignored or outside the checkout) | exit `0`: `connections.md` delivered; exit `2`: refused unsafe output path |

❌ **Correction: check 10 no longer looks for `ENGINE-VERSION.txt`.** That file was a manual
workaround, deleted with §1.2 — the previous edition's check therefore **failed on a correct
bundle**. Read the receipt:

```powershell
python -c "import json;print(json.load(open(r'<bundle>\engine-output-receipt.json',encoding='utf-8')).get('engine'))"
```

An absent `.engine` key means the bundle predates #109 (2026-08-13), not that something is wrong with
today's run — see §1.2.

#### Check 8 — the recipe, and the false defect it prevents

Check 8 used to say *"open each report in the portal"*, which nobody does at 36 reports, so an
operator reaches for the API — and **the obvious call returns a clean-looking wrong answer**:

> `POST /v1/workspaces/{ws}/items/{id}/getDefinition` returns **`202 Accepted` with an empty body**.
> Parsing that body yields `byPath=False  semanticModelId=NONE`, which reads exactly like a report
> bound to nothing — a real and serious defect. It is not. It is the *"`202` tells you nothing"*
> trap that `deploy_estate.py`'s docstring documents for **create**, applying identically to
> **getDefinition**.

⚠️ reported: 12 minutes lost on 2026-08-13 and a critical bug report nearly filed — and it caught a
second, independent operator the same day. That is a property of the documentation, not of the
operators, which is why the recipe now lives here.

**Poll it.** The shape ✅ verified against `deploy_estate.py`'s own `await_operation` + `/result`
handling, which is the same contract:

1. `POST {API}/workspaces/{ws}/items/{id}/getDefinition` → `202`, and a **`Location`** header (fall
   back to `{API}/operations/{x-ms-operation-id}` if absent);
2. `GET {Location}` every few seconds until `status` is `Succeeded` / `Failed` / `Undetermined` —
   ~15 lines, and the only part the naive version skips;
3. `GET {Location}/result` → the real body: `definition.parts[]`, base64 in `payload`;
4. decode the part whose `path` is `definition.pbir` and read `datasetReference`:
   `byConnection.connectionString` should contain `semanticModelId=<guid>`; a surviving
   `byPath` means the rebind did not happen.

For orientation, the *pre-deploy* form on disk is the failing one — ✅ verified by reading a
`definition.pbir` straight out of the reference bundle:
`{"datasetReference": {"byPath": {"path": "../<name>.SemanticModel"}}}`. Step 6 rewrites that to
`byConnection` at deploy time (§2 step 6), so `byPath` in the *service* is the defect signal;
`byPath` in the *bundle* is normal.

⚠️ reported, 2026-08-13: **36/36 reports carried a `semanticModelId` guid resolving to a semantic
model in the same workspace, none `byPath`.** Which proves they bind — and nothing more; see §5.2.

**Check 12 is a deliverable, not a diagnostic.** Credentials do not travel with a migrated item.
Without this list the customer discovers which sources need connecting **one failed refresh at a
time**. It never emits a secret (host/database/account are configuration; passwords and keys are
not — a test proves no credential-shaped value reaches it), and it never calls an extract
"connected": a model built from a materialised `.hyper` is a **snapshot frozen at extract time that
will never refresh**, listed separately and labelled. It is ordered by **blast radius** — a published
datasource feeding twelve workbooks is a different task from one feeding a single archived report.
✅ verified from the module docstring.

### 5.2 What this does NOT prove — say this out loud

❌ **We have never verified that a migrated report RENDERS.** The strongest claim we can make is
⚠️ reported: **36/36 reports on 2026-08-13, and 31/31 on an earlier estate, bound `byConnection` to a
real semantic model in the service** (check 8). **Binding resolves ≠ the report works.** We have not
confirmed the visuals draw, with data, matching the Tableau original. A better check-8 recipe raises
the *confidence* of the binding claim; it does not change *what is claimed*. Treat the deployed
estate as *ready for review*, never as *validated*.

❌ **A green `validate` is necessary, not sufficient.** TMDL deserialization and
`powerbi-report-author validate` both pass defects that only surface in Desktop **with data**. And
`validate` exits 0 when it could not fetch the visual schema at all
(`PBIR_SCHEMA_UNREACHABLE`), so `check_pbir_valid.py` treats that as **not validated** (exit 2, or 1 if a
real defect is also present). Bare `preflight.ps1` `doctor` never tests the network.

❌ **The engine's own output currently fails `validate`** on this estate (§4.9, issue #108), so a red
result there is not evidence about *your* migration.

❌ **No numbers have been reconciled against Tableau.** "It renders / it returned a number" is not
verification; "it matches the Tableau value" is. That comparison is the `pbi-migration-validator`
agent's job and is a separate phase.

❌ **Refresh has not been proven.** Live sources need a connection + credential established in the
target workspace (check 12) before any refresh can succeed.

---

## 6. Rollback, re-runs and cleanup

### 6.1 Re-running the deploy is safe — and here is why to believe that

Re-run the **identical command**. ✅ verified from the code:

- A **run journal** records **intent before the mutation and outcome after**, keyed to a **hash of
  the exact definition deployed**. Intent-first closes the window between "we called create" and "we
  recorded that we called create" — an outcome-only log cannot tell a crash there from never having
  called.
- The hash closes the more dangerous case: an item that **exists but uploaded partially**. A
  name-only *"does it exist?"* check answers *present*, and a resume would silently ship it broken.
  A resume skips an item **only when the journal says done AND the hash matches** what is about to be
  deployed.
- Rebinding happens **before** hashing, so the digest describes the bytes actually sent.
- A **run lock** prevents overlapping deploys. Not hypothetical: a truncated shell pipeline let a
  first run keep going invisibly, a second was started, and the workspace ended with **duplicate
  models and reports** — which also disproved the assumption that Fabric rejects duplicate names.

There is **no idempotency key** on the Fabric item APIs, so all of this is the client's job. That is
why the journal and the lock are load-bearing rather than conveniences.

`--force-unlock` takes the lock even if another deploy appears to hold it. **Only use it when you
have positively confirmed no other deploy is running** — that is the exact scenario that produced the
duplicates above.

### 6.2 Purging a landing zone

There is **no automated teardown** in this repo ❌ not proven — do not promise one. To reset a
landing zone, delete the items in the portal (or via the Fabric REST API), and then **also delete the
journal** — a journal that claims items exist which no longer do will cause a resume to skip work it
should do. Deleting the journal alone is safe: the next run re-derives ownership from the **service**
(the provenance stamp on each item description), which is stronger evidence than a local file.

Keep `deploy-estate-id.txt` unless you intend the next run to be a *different* estate.

### 6.3 Closing Power BI Desktop

Concurrent instances are fine; **orphans are not** — each holds an `msmdsrv` with the model in RAM,
so leaked instances exhaust the machine.

```powershell
Get-Process PBIDesktop | Select-Object Id, MainWindowTitle    # map instance -> migration by title
Stop-Process -Id <your-literal-pid> -Force
```

**Never** close a sibling's instance, and never close one mid-handoff that a peer still needs.

### 6.4 Scratch

Remove one-off probe scripts, `%TEMP%` harnesses, and `.pbip` cache/backups. Keep the committed
deliverables and the re-runnable `_build/` scripts. Confirm nothing scratch leaked into git before
reporting done.

**Canonical pre-bundle layout (issue #291/#234):** the normal front door allocates a numbered run.
Expert/manual operation uses the same home under
`_runs/<NNN>-<slug>/{assessment,assets,bundle,oracle,packages,deliverables,scratch}/` via
`python scripts/work_dirs.py <unit-name> --json`, rather than inventing another `_*` root. The number
is the identity — **never renamed, never renumbered, never reused**, because generated bundle output
embeds absolute self-paths, so renaming a run afterwards breaks every bundle beneath it (refresh, the
report's `byPath` model binding, `_build/` replay). One run per **pipeline run**, not one per
workbook: a 48-workbook estate sweep is a single run whose per-workbook units live inside its
`bundle/pbip/`. A real customer reorg renumbered **14** run directories on that misunderstanding
(issue #470) — allocate a new run instead; numbering is cheap and gaps are expected.

**If the canonical repo-local root itself projects over Desktop's path ceiling** (`run_estate.py`'s
`EXIT_PATH_CEILING`, table row `10` above), allocate under a short EXTERNAL parent instead of
inventing a second hand-maintained tree:

```powershell
python scripts/work_dirs.py <unit-name> --runs-parent C:\short\path --json
python scripts/work_dirs.py --verify --runs-parent C:\short\path
```

`--runs-parent` is a same-plumbing alias for `--repo-root` (issue #479): it allocates the identical
`_runs/<NNN>-<slug>/{...}` tree, `run.json` and `--verify` contract, just rooted somewhere with more
path budget to spare. It need not be a git checkout, and the two flags are mutually exclusive.

**Check it, don't assume it:**

```powershell
python scripts/work_dirs.py --verify          # exit 0 all intact / 1 something moved / 3 unverifiable
```

⚠️ **Exit 3 is `unverifiable`, and that is NOT a pass.** It means the question could not be answered
from the evidence — a different thing from answering it "fine". The gate rests on ONE invariant,
implemented in one discovery function and one classification function: **every child directory of an
existing `_runs/` root is a candidate run, any candidate whose identity cannot be positively
established from its own evidence is `unverifiable`, and `intact` is only ever returned on positive
proof.** Seven ways to land there, and each of the first five printed **exit 0** before it was
closed — they were found in two review rounds, one site at a time, which is why the fix collapsed
the surface rather than adding a guard per site:

| shape | why it is `unverifiable`, and what it used to print |
|---|---|
| `run.json` missing, empty, truncated, malformed, locked, or valid JSON that is not an object | there is nothing to assess. Skipped in **silence** and counted in no bucket: a canonical `_runs/001-acme/` with no manifest printed `0 run(s): 0 intact, 0 moved, 0 unverifiable`, exit 0 — the `unverifiable` bucket sitting at 0 exactly when something was unverifiable. It is also what an allocation interrupted between `mkdir` and the manifest write leaves behind |
| the directory was renamed out of the `<NNN>-` pattern **and** its manifest deleted | discovery reported only children whose *current* name matched `<NNN>` or which still held a `run.json`, so a real run that lost both was invisible: `(no run directories found)`, exit 0. The tree was still on disk — this is **not** the accepted "the run was deleted entirely" residual |
| the `_runs/` root itself cannot be enumerated (permissions, or it is a file) | the `OSError` became an empty list, i.e. "zero runs, exit 0", while every run beneath it still existed and simply could not be discovered |
| `run` contradicts the `<NNN>-<slug>` directory it sits in | only the *type* of `run` was checked. Changing nothing but `"run"` in a freshly allocated `001-acme` — to `2`, or to `10**100` — reported `1 intact`, exit 0. The number **is** the identity in this convention, so a manifest claiming a different one is contradictory evidence, not a healthy run |
| `allocated_abs_path` recorded as a **relative** path | it is *required* to be absolute, but the comparison completed it against the **verifier's** current directory, so a forged relative value reported `INTACT 001-acme`, exit 0 — a location verdict that depended on where the operator was standing |
| `run.json` parsed but carries no usable `run` number | the run number is the identity; without one it is not an assessable manifest |
| allocated before the check existed, so no self-path was recorded; or the recorded name matches but the recorded **absolute path** does not | nothing to compare against, or see below |

⚠️ **A relocated run is `unverifiable`, never `intact`.** A basename survives both a run-only move and
a copy, so the name alone cannot answer "still there": moving `source\_runs\001-acme` to
`moved\_runs\001-acme` reported `INTACT 001-acme`, exit 0, and so did a copy of a run into a second
`_runs\` root. Whether the whole checkout moved (legitimate) or this one run was moved or copied
(corruption) **cannot be distinguished from a single run's evidence**, and both break the absolute
self-paths embedded under `bundle/` — so the verdict is "cannot establish", not "fine". This is not a
fresh-clone false alarm: `_runs/` is git-ignored, so a clone and a fresh `git worktree` carry no runs
at all (`git check-ignore -v -- _runs/001-acme/run.json` → `.gitignore:162:/_*`).

Only `moved` (exit 1) is an established finding, and it names both the recorded and the actual
directory. If you did move the whole checkout deliberately, re-verify the bundles under each run
before trusting them; there is no acknowledge-and-clear switch, on purpose.

The whole tree is ignored by construction (`/_*` in
`.gitignore`; verify with `git check-ignore -v -- <path>`, **no trailing slash**, before trusting it).
`deliverables/` is specifically for operator-facing outputs that name real customer infrastructure
(e.g. `connections_manifest.py`'s `connections.json`/`.md`) — the `ses-prep/` near-miss (#322) landed
exactly that kind of output unprefixed and unignored at the repo root. `packages/` holds
`package_unit.py`'s agent-facing packages, one subdirectory per unit directly under `packages/`
(§ *Package one folder per unit*). Nested batch directories remain compatibility-only; the whole
shape is explained in
[`docs/migration-phases.md`](migration-phases.md).

⚠️ **Today's tools have not been migrated onto this yet.** `assess_estate.py --out _assessment`,
`harvest_estate_assets.py --out _sweep`, `capture_tableau_oracle.py --out _oracle` and
`run_estate.py --output _bundle` keep working exactly as documented in §2 below — migrating them onto
`work_dirs.py` is separate follow-up work, deliberately not bundled with landing the convention.

---

## 7. Public-repo hygiene

This repo is public, and customer-identifying files **have been committed here before** — a workshop
plan and a prerequisites email were pushed before anyone noticed, and required a history rewrite.

**Ignored ✅ verified by running `git check-ignore -v` on every row, 2026-08-13:**

| path | rule |
|---|---|
| `.env`, `.env.local` | git-ignored — prove it, do not trust a line number here |
| `_assessment*/` | `/_assessment*/` — real estate: workbook/project names, owner LUIDs, group membership, permissions |
| `_sweep*/` | `harvest_estate_assets.py` output — downloaded `.twbx`/`.tdsx` from a real site |
| `_harvest*/` | ⚠️ **a different tool's** output (`harvest_tableau_public.py`'s public corpus). Ignored, but not where §2 step 4 should write |
| `_bundle*/`, `_estate*/` | convert output — `report.json` carries every workbook name and calc formula |
| `_runs/` | the canonical per-run layout (§6.4) — covered by the general `/_*` rule, not its own entry |
| `migrations/workshop-*/`, `engagement-*/`, `customer-*/` | engagement notes |
| `**/data/`, `**/source/*.twb` | extracted customer data and source workbooks |

⛔ **The harvest entries are prefix globs now, not exact directory names.** ✅ verified from
`.gitignore` (`/_harvest*/`, `/_sweep*/`) and `git check-ignore -v`, after #137/#125:

| path | ignored? |
|---|---|
| `_harvest/`, `_sweep/` | **yes** |
| `_harvest-op/`, `_sweep2/`, `_harvest-2026-08-13/` | **yes** — `/_harvest*/` and `/_sweep*/` are globs |
| `_assessment2/`, `_bundle2/`, `_bundleX/`, `_estate9/` | yes — `/_assessment*/`, `/_bundle*/`, `/_estate*/` are globs |

The old failure was entirely natural: `_sweep/` already holds yesterday's run, so you date the new
one, and the dated name was not covered. That is fixed, but **prove your exact path with
`git check-ignore -v` before the download** anyway. The cold operator tested three candidate names
before fetching a single file — that is the correct amount of paranoia here.

**Two holes closed when this runbook landed** (PR #110):

| path | why it was a hole |
|---|---|
| `migrations/workbooks/<slug>/migration-brief.md` | the rule was `/migrations/*/migration-brief.md` — **one level deep** — but `AGENTS.md` instructs writing the brief **two** levels deep, at `migrations/workbooks/<slug>/`. `git check-ignore` returned **NOT IGNORED** for the exact documented path. The brief holds the customer's name, scope and destination workspace. |
| `_bundle/` (and `_bundle*/`) | the conventional convert output. It contains `report.json` with every workbook name, every calculated-field formula, and the generated TMDL/PBIR — i.e. the customer's content — while its sibling `_assessment*/` was already ignored. |

**Habit, regardless:** before staging anything during an engagement,

```powershell
git status --short          # anything unexpected?
git check-ignore -v <path>  # prove a customer file is ignored, do not assume
```

Placeholders used in this document — and where the real value lives:

| placeholder | source |
|---|---|
| `<host>`, `<site>`, `<pat-name>`, `<pat-secret>` | git-ignored `.env` (see `.env.example`) |
| `<workspace-id>`, `<tenant-id>` | the migration brief (git-ignored) |
| `<bundle>` | your local output dir, e.g. `_bundle` |
| `<engine>` | the resolved `tableau-fabric-skills` tree — §1.2 |

---

## 8. Quick reference

**Exit codes** ✅ verified 2026-08-13

`—` means that script cannot return that exit code.

| script | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `preflight.ps1` | ready | critical missing | — | — | — | — | — | — | — | — | — | — | — | — |
| `assess_estate.py` | assessed (may be secondary-degraded) | nothing assessed · sign-in refused (raises) | usage | **a PRIMARY listing is incomplete** | — | — | — | — | — | — | — | — | — | — |
| `run_estate.py` | READY | engine failed | usage | **DoD failed** | approval collision | non-canonical engine | **empty model** | **invalid PBIR** | **BLANK() placeholder** | **bundle rewrite refused** | **path ceiling / cannot assess** | **provenance not published / not a pass** | **unit-ID staging / identity refused** | **applicable PBIR validation not established** |
| `deploy_estate.py` | all deployed | item failed / refused | preflight | **incomplete by skip** | — | — | — | — | — | — | — | — | — | — |

One run returns **one** code, in the order collision → DoD → invalid PBIR → BLANK() placeholder →
empty model — so a bundle can trip a gate the exit code never mentions. Read the log body,
`pbir-validity-check.json`, `blank-placeholder-check.json` and `empty-model-check.json` too (§2 step 5).

**Where the truth lives**

| question | file |
|---|---|
| what happened, in English? | `<bundle>/summary.md` — **start here** |
| how long did each phase take? | `<bundle>/phase-timings.json` (sum of *recorded* phases, not wall clock) |
| what did the engine actually produce? | `<bundle>/report.json`, `<bundle>/handover/<workbook>.json` |
| which engine built this bundle? | `.engine` in `<bundle>/engine-output-receipt.json` (§1.2) |
| would any model load zero rows? | `<bundle>/empty-model-check.json` |
| what did the deploy do, and when? | `<bundle>/deploy-journal.jsonl` — also the live progress meter |
| which estate do these items belong to? | `<bundle>/deploy-estate-id.txt`, and each item's description in the service |
| what must the customer connect? | `connections.md` from `scripts/connections_manifest.py` |
| what is in scope, and who decided? | the migration brief (git-ignored) |
| am I holding the right token? | decode `tid`/`aud` — §1.3b |

**Related reading:** [`/AGENTS.md`](../AGENTS.md) (dispatcher flow, Gate B, shared conventions) ·
[`docs/capabilities-and-limitations.md`](capabilities-and-limitations.md) ·
[`docs/data-source-credentials.md`](data-source-credentials.md) ·
[`live-source-reachability`](../.github/skills/live-source-reachability/SKILL.md) ·
[`docs/migration-programme.md`](migration-programme.md)
