# Contributing

Thanks for your interest. This is a proof-of-concept toolkit that migrates Tableau workbooks to
Microsoft Fabric Power BI using GitHub Copilot agents and a deterministic Python parser.
Contributions that make migrations more faithful, more honest about their limitations, or easier to
reproduce are very welcome.

## Platform scope

Design the operator journey for the **GitHub Copilot App** first, with **VS Code**
as the alternative. Lead examples with a chat request or a
[Migration Cockpit](.github/extensions/t2p-run-overview/README.md) action. Keep the CLI
for automation, diagnostics and the commands Copilot runs behind the scenes.
Reuse those commands and evidence readers rather than adding another orchestration layer.
Ports to other agent frameworks belong in independently maintained forks.

Describe assessment requests in terms of the decision someone needs to make.
For example, an advisor needs to identify which workbooks share a data source before
choosing a pilot. That capability belongs in the Cockpit; it doesn't need a second
implementation in the standalone HTML export.

Please read [`SECURITY.md`](SECURITY.md) first — the single most important rule is **never commit
customer data** (source workbooks, extracted data, or reference screenshots are all git-ignored for
this reason).

## Issue-to-PR lifecycle

1. **File the problem and outcome.** Use the
   [implementation form](https://github.com/Guust-Franssens/tableau-to-powerbi-migration/issues/new?template=implementation.yml) or a blank issue. Only the
   observed journey, desired outcome/default, and privacy confirmation are required at filing;
   plan details are optional seeds, not a demand for a worktree or review link.
2. **Plan, then independently review.** Before behavioral coding, turn those seeds into a bounded
   issue plan: affected consumers/shared files, controls, non-goals and dependencies. Follow the
   [canonical review contract](#the-review-contract--state-this-in-the-brief-before-coding),
   not a copied essay. An independent simplicity/UX reviewer records a link and verdict:
   **approve, simplify, split, close/no-change, or blocked**. Only an approved revision proceeds.
3. **Implement the approved scope.** Once ready, record the approved base SHA in the implementation
   brief, check open work and upstream/local ownership, and keep one concern per PR. A substantive
   plan delta goes back to plan review before implementation.
4. **Open a PR, then review the diff blind.** Use the
   [PR template](.github/PULL_REQUEST_TEMPLATE.md): `Fixes #N` for a complete fix, `Refs #N` for
   partial work; link the plan review and record acceptance evidence, validation exits and privacy.
   A reviewer gets only the issue/requirement and diff, not the author's rationale. Record the
   verdict and exact reviewed head SHA; **every later commit makes that review stale**. Obtain
   fresh review before merge. The canonical after-round-2 scope freeze still applies.

### Status labels

Existing issue labels are the state authority; templates prompt, maintainers/reviewers decide.

| Label | Meaning |
|---|---|
| `status:needs-decision` | Scope, design, evidence or owner decision needed before implementation. |
| `status:plan-approved` | Plan passed independent simplicity review; dependencies may remain. |
| `status:ready-for-implementation` | Plan-approved with no known implementation dependency or evidence blocker. |

Approval removes `status:needs-decision` and adds `status:plan-approved`; readiness adds
`status:ready-for-implementation` **without removing approval**. A new blocker removes readiness;
an invalidated plan also loses approval and returns to `status:needs-decision`.

### Automated issue intake

[Issue intake](.github/workflows/issue-intake.md) reviews opened, edited and reopened issues,
including those filed through `gh issue create`. Use the form's headings in CLI-created issues:
`Observed problem / current journey`, `Desired outcome / default`, optional `Plan seeds (optional)`,
and `Privacy confirmation` with the form's checked privacy statement. The workflow comments on
missing information; it never rewrites the issue body or approves a plan.

Routing is advisory: `env:cloud-ok` means bounded offline implementation/validation appears possible;
`env:local-only` includes unknown scope and carries `needs:desktop`, `needs:tableau-server`,
`needs:engine-plugin`, `needs:credentials`, `needs:protected-files`, or `needs:details`.
A mention of Desktop alone is not a local dependency. Persona/shared-convention/hash-pin edits stay
local. The fixed labels are created on first use; no existing-issue backfill runs.

**Editing or reopening an issue clears implementation readiness.** Every intake first clears old
routing labels, so a failed run leaves the issue unclassified, not falsely cloud-ready. After review,
a maintainer can reapply `status:ready-for-implementation`; this triggers fresh classification and
may assign Copilot only if `env:cloud-ok`, `status:plan-approved` and readiness are all still present.
The agent cannot grant any status label. Existing work/assignees should be resolved before rearming.
Concurrent runs are superseded; changed/closed targets refuse publication. GitHub API operations
are not transactional, and classification does not prove live-source access or correctness.

**Activation requires human setup.** For this personal repository, configure `COPILOT_GITHUB_TOKEN`
for inference (fine-grained PAT, account-level Copilot Requests permission) and `GH_AW_AGENT_TOKEN`
for assignment (repository Actions, Contents, Issues and Pull requests read/write, Metadata read).
Scope the latter to this repository. Add secrets through GitHub Settings, never in issue text or
commands containing their values. Assignment credentials are not exposed to the agent.
See [gh-aw authentication](https://github.github.com/gh-aw/reference/auth/) and
[assignment requirements](https://github.github.com/gh-aw/reference/copilot-cloud-agent/).
Inference and coding consume Copilot usage. Missing/expired credentials need a human; a green run
alone does not prove assignment. Check the assignment summary and actual assignee.

Edit the Markdown workflow, never its generated `.lock.yml`. Use gh-aw **v1.0.1** and run
`gh aw compile issue-intake --strict --validate --no-check-update`; commit generated changes.
The dedicated compile check detects drift, and ordinary pytest covers the issue-state guard.
Disable the **Issue intake** Actions workflow to pause automation.

### Narrow mechanical exception

A mechanical change is **byte-local**, with no runtime, policy, authority, safety, privacy, fidelity,
data-loss or customer-facing consequence (for example, a typo that changes no instruction). A
one-line behavioral change is not mechanical. Qualifying fixes may skip the issue/plan-review
gate with a one-sentence justification; N/A fields need a reason. Validation exits, privacy
confirmation and ordinary blind diff review at an exact head SHA remain required.
Why these boundaries exist: [review-throughput post-mortem](docs/review-throughput-postmortem.md).

### The review contract — state this in the brief BEFORE coding

Measured over eight merged PRs (mean **7.75** pre-merge review rounds): the cause was **an unbounded
claim fixed one site at a time** — 66 % of round-2+ findings shared a defect class with round N−1 of
a *different* PR. Size, file contention, operator routing and proof machinery were each ruled out by
a discriminating case, and the reviews were mostly right, so none of this means "review less". Data,
method and limits: [`docs/review-throughput-postmortem.md`](docs/review-throughput-postmortem.md).
⚠️ **Two rules an earlier edition proposed are contradicted — do not reintroduce them:** a hard
artifact cap (new test files vs rounds is Spearman **−0.695**: *more* test files went with *fewer*
rounds) and an absolute two-round cap (44 false-clean / wrong-object / security findings arrived
after round 2, and those normally block a merge).

1. **Invariant and direction.** State the exact pass / refuse / cannot-establish contract. Name the
   fail-open consequence, the fail-closed consequence, and which one blocks merge.
2. **Closed surface.** Enumerate every consumer, phase, transformation, identity-loss join and
   mutable read that can affect the invariant (`N = ___`); name residuals explicitly. **If review
   finds a new class or an unlisted surface after round 1, do not add another local guard —
   simplify, delete, split, or descope.** This is the stop rule the 66 % recurrence argues for.
3. **Independent oracle.** For each verdict name evidence *not produced by the code under test*, plus
   one positive and one negative control. A proof must fail on its intended assertion; a non-zero
   exit alone is not a kill.
4. **Proof escalation.** Direct tests are the default. A new mutation runner, digest, census, anchor
   map or pin requires **all four**: a real need (customer/repo reproduction, accepted requirement,
   or a mandatory security/data-loss boundary); a severe consequence if the ordinary test is vacuous;
   a **demonstrated** mutation that direct positive/negative tests miss; and evidence the mechanism
   has power over *this* claim. ⚠️ The deciding factor is the **consequence of vacuity**, not file
   type and not the guard's nominal direction. Machinery larger than the product change is a
   **split trigger**.
5. **Round route.** R1 reviews the invariant and the enumerated surface; R2 checks regressions and
   whether the class is closed. **After R2 freeze scope**: a further defect *in the same class* may
   be fixed; a **new class or new proof mechanism** forces simplify/delete/split/descope. Fail-open,
   security and data-loss findings block; fail-closed, diagnostic and proof residuals become issues.
6. **Integration.** Name shared/contended files and the base SHA. Bring the branch current once
   before final review and **prove the reviewed tree's SHA** — a stale head is how a review round
   gets spent on code that no longer exists.

⚠️ No PR has yet used this contract prospectively, so its benefit is a testable hypothesis, not a
measured result. Record what happens on the first ones that do, and correct it from that evidence.

## Environment setup

The agent/skill/MCP dependencies are described in [runbook §1.1](docs/operator-runbook.md#11-tooling) and verified by the
preflight script (run it after cloning to see what's missing — it works even before Python is
installed):

```bash
powershell -ExecutionPolicy Bypass -File scripts/preflight.ps1
```

Python tooling uses [`uv`](https://github.com/astral-sh/uv) (never bare `pip`/`venv`/`conda`):

```bash
uv venv
uv sync --all-extras          # install parser, extraction and tooling dependencies
```

Run contributor commands from this checkout. This default editable development environment is for
direct `python -B scripts\t2p.py` calls, not the regular-installed operator contract in the
[operator setup](docs/operator-runbook.md#start-here). `uv run` can automatically resync back to editable; `--no-sync`
only suppresses syncing and does **not** select a previously chosen environment from another cwd.
For operator commands use that environment's absolute `t2p` executable/Python, or activate it first.
Operator preflight uses `uv sync --all-extras --no-extra dev --no-editable --inexact`.
Contributors and CI still install the `dev` extra with the command above.
Ordinary `python -m pip install <absolute-toolkit>` is also supported when the selected environment
already has pip; uv environments need not. No pip bootstrapper or external-tool installer is added.
Required qualification retains pip and canonical regular `uv sync --all-extras --no-editable` on
plain/spaced **and** combined Unicode/#/% checkouts. Selected-environment `uv pip install` retains
plain/spaced compatibility; **only its raw native combined-punctuation cell is explicitly deferred**.
That is not a blanket uv Unicode-path exclusion. Other unisolated path/representation cells remain
unverified; no URL fallback, copied/renamed checkout, tool upgrade or environment switch is implied.

Packaging copies only the existing `scripts\t2p.py` singleton as module `t2p`; backend scripts/assets
remain live in the checkout recorded by standard local-directory installer metadata. Reinstall for
facade/packaging changes, a moved checkout or an intentional rebind. Moving a nested environment can
break its generated executable before Python starts; recreate/reinstall rather than expecting JSON.
For uv facade updates, explicitly add `--reinstall-package tableau-to-pbi-migration` to that
checkout's canonical regular sync, or its qualified plain/spaced uv-pip form, retaining the same
selected environment. Ordinary cache reuse is not an editable source update.
Editable console, index/wheel/VCS, standalone, user/target/pipx and copied environments are not
supported operator forms. Early editable imports can write source bytecode; `-B` direct calls remain.

`tests\test_t2p_install.py` uses real pip/uv installers, disposable public synthetic toolkits and the
generated executable (including Windows `.exe`) from outside the selected checkout. It also covers
module routing, metadata failures, transport and cache boundaries. Installers run only during tests,
not collection; setup failures fail rather than skip. Run it with
`uv run python -B -m pytest -q tests\test_t2p_install.py --basetemp _t2p_install_tests`.
CI runs it in the ordinary full Linux suite and explicitly on Windows; synthetic controls establish
neither live migration acceptance nor a global zero-write/offline promise.
The existing full fixture matrix includes canonical uv-sync for both path classes, not only doctor.
Its standard `UV_PROJECT_ENVIRONMENT` selects an owned separate environment so protected directory/
no-pyc snapshots need no new exclusions; the two nested `.venv` sync cases remain separately required.
Installer setup cwd never changes the actual command's caller cwd or relative arguments.

The full synthetic Windows preflight tests keep fresh profiles, the same PowerShell host and the
original protected-root file membership/bytes/file-mtime equality (except the existing command log).
Only the child's explicit environment selects a new empty sibling sidecar and exact
`PSModuleAnalysisCachePath` file. The whole sidecar is observed, including empty directories:
only conditional creation/update of that exact file is allowed. Empty means **NOT_OBSERVED**, not
relocation proof. Protected same-basename writes and unexpected sidecar files/directories still fail;
forbidden-command/native/output controls and stronger installed-command directory snapshots remain.
No cache producer, profile exemption, real user setting or causal/global-zero-write claim is added.

## Python conventions (enforced)

After editing any `.py`/`.ipynb`, run the ritual on the changed file(s) before opening a PR:

```bash
uv run ruff format <path>           # format
uv run ruff check <path> --fix      # lint + autofix
uv run pylint <path>                # must meet fail-under = 10 (config in pyproject.toml)
```

Use `uv run` so these commands see the project's dependencies: `uv sync` populates `.venv`
but does not activate the parent shell. The full gate list lives in
[CI](.github/workflows/checks.yml); the local commands here are not the whole workflow.

- Python 3.11+, PEP 604 unions (`int | None`, not `Optional[int]`), `pathlib`, f-strings, `logging`,
  `argparse`. Every script in `scripts/` starts with a `purpose:` / `usage:` header docstring.
- Ruff replaces black/isort/flake8/pyupgrade — do not add those.
- **Adding a script? Add a row to [`scripts/README.md`](scripts/README.md).** That file is the index
  for a 20+ file folder, and `tests/test_repo_layout.py` fails if a tracked script is missing from it.
  The gate exists because five scripts had quietly drifted to zero references anywhere in the repo —
  nothing failed, they were just invisible.

### Where code lives (and the one exception)

Shared tooling lives in `scripts/`, its tests in `tests/`. **Exception: a skill bundle owns its own
code.** A skill under `.github/skills/<name>/` may ship `scripts/` and `tests/` next to its
`SKILL.md`, because the whole folder is the unit that gets copied into another migration repo (or
promoted to a global skill location) — splitting it across `scripts/` and `tests/` is what made the
"just copy it" claim untrue. Same conventions apply inside the bundle (`purpose:`/`usage:` headers,
10.00/10 pylint), and the same commands, with the extra paths:
```bash
uv run ruff format --check conftest.py scripts tests .github/skills
uv run ruff check conftest.py scripts tests .github/skills
uv run pylint scripts                                          # one invocation PER bundle, never combined:
uv run pylint .github/skills/pbip-model-refresh/scripts        # a shim and its bundled script share a
uv run pylint .github/skills/powerbi-ai-readiness/scripts      # module name, so a combined run resolves
uv run pylint conftest.py                                      # the import to the shim (false E0611)
```

**A bundle need not ship code at all.** The rule is
conditional: *if* a bundle ships `scripts/`, it must ship the `tests/` that travel with them
(`tests/test_skills.py` and `tests/test_build_plugin.py` both enforce this shape rather than demanding
code unconditionally).

### New craft learnings go in a bundle, not a persona

All five personas must stay under the **22,000-char project target** and the **30,000-char hard cap**.
`sync_agent_conventions.py --check` **fails the build** on a hard-cap overage
(use `--allow-over-cap` only for a deliberate, temporary overage).
Route new learnings to a skill, a doc or a test, not into a persona.
Rationale and the residual risk this accepts:
[`docs/agent-architecture.md`](docs/agent-architecture.md) §5.

If you edit a bundle that is also published, re-run `python scripts/build_plugin.py --out <clone>` and
push, or `scripts/preflight.ps1` will flag `STALE in plugin` — the plugin copy shadows the repo copy
for a subagent, so an unpublished edit is served stale and silently.

`scripts/probe_desktop_query.py`, `scripts/refresh_pbip_model.py`, `scripts/open_desktop.py`,
`scripts/set_ai_instructions.py` and `scripts/check_ai_readiness.py` are **forwarding shims** that `runpy` the bundled copies, so the
existing `python scripts/…` invocations in the personas keep working.

**Think before deleting them.** The stated goal was "delete once every caller points at the skill
path", but measure the cost first: the personas call these short paths in ~10 places, and rewriting
each to `python .github/skills/<bundle>/scripts/<name>.py` makes every persona *longer* — which fights
the 30,000-char cap that motivated the bundles in the first place (`docs/agent-architecture.md` §5).
A four-line shim that `tests/test_skills.py` proves still reaches its target is cheap; the personas are
not. Delete them only if they actually go stale, not to tick off the plan.

A bundled script must not assume its depth below the repo root — `parents[N]` resolves to the skill
folder, where every glob silently matches nothing. Walk up for a known migration tree instead (see
`host_root()` in `powerbi-ai-readiness`), and let host-repo fixtures like `examples/` **skip** with a
reason when absent rather than fail.

## Tests

Two tiers. Iterate on the fast one; **quote the slow one**:

```bash
uv run pytest -q -n auto --dist loadfile -m "not timing"   # tier 1, ~4 min
uv run pytest -q                                                       # tier 2, the gate of record
```

Measured on 22 cores: 911 s serial against ~250 s parallel, identical node id by node id. Tier 1 is
not a substitute for tier 2 — one green parallel run is not proof of isolation, and tier 1 deselects
six wall-clock-budget tests by construction. `-n auto` **without** `--dist loadfile` is refused by the
root `conftest.py` (exit 4). Full reasoning, evidence and the marker rules:
[`docs/parallel-test-loop.md`](docs/parallel-test-loop.md).

`testpaths` in `pyproject.toml` covers both roots (`tests` **and** `.github/skills`) — pytest skips
dot-directories by default, so a skill's bundled tests would otherwise be collected by nobody.

If you change `scripts/parse_tableau.py` or `docs/migration-spec.schema.json`, add or update a test in
`tests/`. The parser must always emit a `migration-spec.json` that validates against the schema.

**Net test growth needs a reason.** If `git diff --numstat origin/master` over test files (`tests/`
and skill tests under `.github/skills/`) adds more lines than it removes, say why in the PR body
(for example: new behaviour, or a regression test for a fixed bug). Write one focused test per new
behaviour or fixed bug, extend an existing test rather than adding a near-duplicate, and never pad
tests for coverage. This is a stated reason, not a cap.

## Anatomy of a migration

Each workbook migration lives under `migrations/workbooks/<slug>/` (data-source migrations under `migrations/datasources/<slug>/`; our worked examples under `examples/<slug>/` — all three share this shape):

```
migrations/workbooks/<slug>/
├── source/              # .twb/.twbx  (git-ignored — may contain customer data)
├── data/                # extracted CSVs  (git-ignored)
├── reference/           # Tableau screenshots + manifest  (git-ignored — see SECURITY.md)
├── migration-spec.json  # the shareable parser contract (structure only)
└── fabric/
    ├── <Name>.SemanticModel/   # TMDL (committed)
    └── <Name>.Report/          # PBIR (committed)
```

Only the `migration-spec.json` and the `fabric/` TMDL/PBIR are committed. To add a new migration, drive
the `tableau-migrator` agent (`/agent tableau-migrator`) end-to-end, or run the stages manually
(`scripts/parse_tableau.py` → `pbi-semantic-builder` → `pbi-report-builder` → `pbi-migration-validator`).

Keep every capability/mapping/number claim backed by evidence (a spec field, a TMDL/PBIR path, a live
`EVALUATE`, or a doc URL), and record anything the pipeline couldn't reproduce in the spec's
`limitations_encountered` array — that honesty is the point of the toolkit.

## Before you open a PR

- For code changes, run the Python ritual on edited Python files and `pytest -q`; both must be
  clean. Record commands and exit codes.
- For documentation/template-only changes, run applicable metadata/layout checks,
  `python scripts/check_navigation_index.py`, `python scripts/sync_agent_conventions.py --check`,
  and `git diff --check`. A full pytest run is not required.
- When model artifacts changed, sanitize machine-specific paths and confirm the gate passes:
  ```bash
  python scripts/set_data_folder.py --sanitize
  python scripts/set_data_folder.py --check
  ```
- Confirm no source workbook, extracted data, secret, or customer-identifiable screenshot is staged.
- Keep shared tooling customer-agnostic (customer context stays inside `migrations/workbooks/<slug>/` or `migrations/datasources/<slug>/`).

## Commits & branches

- Branch names: `feat/<topic>`, `fix/<topic>`, `chore/<topic>`. Keep PRs focused — one concern each.
- Commits made with Copilot include the trailer:
  ```
  Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>
  ```
- Never rewrite pushed history on shared branches without agreement.

By contributing, you agree your contributions are licensed under the repository's [LICENSE](LICENSE).
