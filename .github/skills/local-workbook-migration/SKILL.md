---
name: local-workbook-migration
description: Use this skill whenever the user asks to migrate one attached or named local Tableau .twb or .twbx to Power BI in this repo, even just "migrate this please", or supplies requested screenshots with no text. Not for live projects, standalone datasources, troubleshooting or an explicitly requested standalone engine workflow.
---

# Migrate one local workbook

Follow the [dispatcher contract](../../../AGENTS.md) and [one-workbook steps](../../../docs/start-with-one-workbook.md).
The toolkit calls the installed engine. Do not also start its standalone skill or allocate a second run.

1. **New request:** after session preflight succeeds, run `.\.venv\Scripts\t2p.exe start --file`
   with the workbook and session ID. No bare `t2p`, extra sync, confirmation or Tableau login.
2. **Screenshots:** ingest any supplied PNGs in the same run. If visible pages are still missing,
   send only the following in chat, not a form. List the missing page names in order, one per line.
   No setup recap, paths, run IDs or warning counts.

   > Please attach one full-page Tableau screenshot (PNG) for each of these pages:
   >
   > 1. [Missing page name]
   >
   > I'll continue automatically when you attach them. No message needed.

3. **References ready:** check delivery and dispatch `@tableau-migrator` in this turn. A conversion
   summary is not a handoff. Keep package readiness, human stops and independent validation intact.

Never infer deployment consent.
