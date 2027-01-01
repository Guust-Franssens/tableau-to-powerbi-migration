# Copilot instructions, tableau-to-pbi-migration

> This file exists so agent runtimes that auto-load **`.github/copilot-instructions.md`** (VS Code
> Copilot) pick up the same conventions as runtimes that auto-load **`/AGENTS.md`** (Copilot CLI).
> **`/AGENTS.md` at the repo root is the source of truth — read it.** Only the session-start step is
> duplicated here, because it has to fire before anything else.

## Session start, do this first (before any other work)

**Linux contributor-only sessions:** follow the offline-work exception in `AGENTS.md`.
On Windows the top-level dispatcher runs this once. Delegates in that checkout reuse the
prepared environment; do not repeat setup at handoff or resume.

```
powershell -ExecutionPolicy Bypass -File scripts/preflight.ps1 -Update -CheckUpstream
```

**Only after an actual unsigned/ExecutionPolicy startup refusal**, follow
[preflight cannot start](../docs/operator-runbook.md#preflight-cannot-start).
If recovery is allowed, retry the **exact originating command and arguments**; this session-start
call retains `-Update -CheckUpstream`. Do not run policy diagnostics first.

Nonzero preflight blocks agent/Desktop work; use its repair hints.
Use the prepared `.\.venv\Scripts\t2p.exe` and `.\.venv\Scripts\python.exe` in each new shell.
Migration-start preflight is **plain**; no tooling upgrades mid-migration.
Setup details live in [runbook §1.1](../docs/operator-runbook.md#11-tooling).

## Everything else

For a single local `.twb` or `.twbx` migration or its requested screenshots, use the
[local-workbook-migration](skills/local-workbook-migration/SKILL.md) project skill, not the
standalone engine workflow unless explicitly requested.

Read [`/AGENTS.md`](../AGENTS.md): front door → check requested delivery → task-tool dispatch of
`@tableau-migrator` → package-generated brief → independent Tableau comparison before done.
Contributor process lives in [CONTRIBUTING.md](../CONTRIBUTING.md); navigate with
[docs/INDEX.md](../docs/INDEX.md).
