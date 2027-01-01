---
name: local-workbook-migration
description: Use this skill whenever the user asks to migrate one attached or named local Tableau .twb or .twbx to Power BI in this repo, even just "migrate this please", or supplies requested screenshots with no text. Not for live projects, standalone datasources, troubleshooting or an explicitly requested standalone engine workflow.
---

# Migrate one local workbook

Follow the [dispatcher contract](../../../AGENTS.md) and [one-workbook steps](../../../docs/start-with-one-workbook.md).
The toolkit calls the installed engine. Do not also start its standalone skill or allocate a second run.

1. **New request:** after session preflight succeeds, run `.\.venv\Scripts\t2p.exe start --file`
   with the workbook and session ID. No bare `t2p`, extra sync, confirmation or Tableau login.
   Keep the printed run path. Unit IDs are local to that root: for `t2p units list --runs-parent <parent>`,
   use the directory containing `_runs`.
2. **Screenshots:** ingest any supplied PNGs in the same run. If visible pages are still missing,
   send only the following in chat, not a form. List the missing page names in order, one per line.
   No setup recap, paths, run IDs or warning counts.

   > Please attach one full-page Tableau screenshot (PNG) for each of these pages:
   >
   > 1. [Missing page name]
   >
   > I'll continue automatically when you attach them. No message needed.

3. **References ready:** check delivery. If `t2p-run-overview` is available in the Copilot App,
   check its capabilities. If it supports `activity`, open it once before dispatch with `instanceId: workbook-activity` and
   `input: {"activity": true}`. Do not pass a run path or reopen a panel the user closed.
   If unavailable, continue without it. Never wait for the panel or treat activity as proof.
   Dispatch `@tableau-migrator` in this turn. A conversion
   summary is not a handoff. Keep package readiness, human stops and independent validation intact.
   After recovery is verified, continue the same assignment without another "continue".
   If Desktop is busy, coordinate with its owner, do safe offline work and resume when available.
   Don't ask the user to schedule Desktop or judge free memory.
4. **Hand off visually:** request the [private comparison](../../../scripts/README.md#private-visual-review)
   with the final review, including a reviewable draft. Open the returned HTML beside chat when
   supported: use the Copilot App browser canvas with the local file URI, or an available
   server-free HTML preview to the side in VS Code. Verify it renders; otherwise link the file.
   Never start a server or upload it.
   Lead with the comparison, draft/complete verdict and PBIP link. State material differences and
   unverified scope once (including numbers not compared with Tableau when applicable). Do not repeat accepted
   differences, narrate approval mechanics or offer another repair after the three-round cap.
   Offer **Open in Power BI Desktop**. Only reopen on request.
   If already requested, open the saved PBIP once safe without asking again. Finish any pending
   comparison first unless the user explicitly wants to inspect the draft now. Never close a
   window handed to the user; resume pending review after they release it.

Keep chat for action needed and the result. Without a live panel, give a brief milestone when
control returns after substantial work. No internal scheduling, tool logs or duplicate updates.
Never infer deployment consent.
