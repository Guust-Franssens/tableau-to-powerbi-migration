---
name: local-workbook-migration
description: Use this skill whenever the user asks to migrate one attached or named local Tableau .twb or .twbx to Power BI in this repo, even just "migrate this please", or supplies requested screenshots with no text. Not for live projects, standalone datasources, troubleshooting or an explicitly requested standalone engine workflow.
---

# Migrate one local workbook

Follow the [dispatcher contract](../../../AGENTS.md) and [one-workbook steps](../../../docs/start-with-one-workbook.md).
The toolkit calls the installed engine. Do not also start its standalone skill or allocate a second run.

1. **New request:** after session preflight succeeds, run `.\.venv\Scripts\t2p.exe start --file`
   with the workbook and session ID. No bare `t2p`, extra sync, confirmation or Tableau login.
2. **Existing request:** a screenshot reply is input, not a new migration. Ingest it in the retained
   run. If pages are missing, list only those pages together and ask for full-page PNGs in chat.
   A yes/no form cannot receive files.
3. **References ready:** check delivery and dispatch `@tableau-migrator` in this turn. A conversion
   summary is not a handoff. Keep package readiness, human stops and independent validation intact.

Report the result and outstanding evidence, or the specific missing input. Never infer deployment consent.
