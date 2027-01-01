---
name: live-source-reachability
description: Prove a Tableau migration's live database sources are reachable through the Power BI artifact that will ship. Use before builders start on any workbook/datasource with live sources, when a Desktop refresh stops on a sign-in or other dialog, or when sign-off needs real-data evidence for a live source.
---

# Live-source reachability

Use this before any builder starts on a workbook/datasource with live database sources. Prove that
the **Power BI artifact you will ship** can reach its source. A Python, SQL client or Tableau-only
check does not use Power BI Desktop's credential store, so it proves nothing here.

Run it **before dispatching builders**. START_READY can admit `live_unproven`; it is not data proof.
There is no write-time enforcement. Use the existing
[`pbip-model-refresh` one-step refresh](../pbip-model-refresh/SKILL.md#one-step-open-refresh-save-close-863),
with its Desktop, bridge and client-library prerequisites; do not create a second refresh route.

## Run order

1. **Classify the sources (read-only, no network).**

   ```powershell
   python scripts\preflight_source_credentials.py --spec <spec>
   ```

   Any live database source needs steps 2 to 5. No live source: record that and stop here.

2. **Check the emitted artifact before opening Desktop.**

   ```powershell
   python scripts\check_bundle_sources.py <bundle> --spec <spec>
   ```

   Non-zero means a static finding or unavailable input, not a credential diagnosis. Route
   `M_PARAM_UNDEFINED` / `M_PARAM_EMPTY` (undefined/blank M parameters) and `SOURCE_COLLAPSED`
   (declared endpoints missing from the model) to the model owner first. Exit 0 is structural only.

3. **Use the shipped working copy.** That is `<bundle>/pbip/`, or `<package>/fabric/` when you were
   handed a package. Never the pristine `<bundle>/reports/` baseline.

4. **Refresh it with named canaries** covering the live sources; each must return rows:

   ```powershell
   t2p refresh <pbip> --canaries <table> [<table> ...]
   ```

5. **A dialog is a human stop.** Any sign-in, permission or other Desktop dialog that stops the
   refresh ends the attempt. The refresh refuses to act while a dialog is open.
   - While `t2p refresh` runs, Desktop's own refresh popup shows as `dialog=""` in its progress
     lines. Progress lines never end the attempt; the final `REFRESH:` line does. On
     `REFRESH_ATTENTION`, ask the human to check Desktop and leave the tool running.
   - Ask the human **once**, naming the source and what Desktop showed. Never type, paste or store
     credentials, and never click through a prompt.
   - Autopilot does not override this. End the turn and wait.
   - Structural refusals do **not** prove missing credentials. Inspect the reported model
     finding; retain wrong-model checks and do not enter credentials or automate approval.
   - Only after the human resolves a dialog or the owner corrects the finding, repeat step 4.
     An unchanged credential/permission refusal is final, not a transient retry.

## Record the outcome

| Outcome | Meaning | Next |
|---|---|---|
| Exit 0, `DATA_OK + PERSISTED` | Power BI reached the source through the shipped model and every canary returned rows. | Continue; keep the output for sign-off. |
| A dialog finding | Needs a human; the structural stop alone does not classify the dialog. | Ask once (step 5). |
| `UI_PREFLIGHT_REFUSED` | Readiness or model identity was not established; not proof of missing credentials. | Stop; route the reported cause. |
| `NO_DATA` (a canary returned zero rows) | The refresh ran but a canary is empty. | Check the canary choice and source filters. Not proof. |
| `DATA_CHECK_FAILED`, `ERROR`, `ERROR ADOMD_UNAVAILABLE`, `TIMEOUT`, `COMPLETION_UNKNOWN`, `NOT_PERSISTED`, `WRONG_MODEL` | No real-data proof. | Stop; correct the cause and binding before a new attempt. |

- Report the outcome in the unit's closeout. An unproven live source
  is a disclosed limitation, never a silent pass.
- **COMPLETE needs real-data proof.** `check_unit.py` reports COMPLETE for a live source only with a
  same-run PASS `data-evidence` row: full refresh, persisted, and named canaries that returned rows.
  Independent `@pbi-migration-validator` shipped-artifact fidelity sign-off remains mandatory;
  data proof alone is not a Tableau match or COMPLETE.
- **Never downgrade a live source to model-only.** A requested datasource model still owes
  real-data proof. Stop dependent work until the source is verified.

If a run folder refuses writes, follow [runbook §4.14](../../../docs/operator-runbook.md#414-an-old-run-folder-refuses-writes-after-the-credential-gate-was-retired).
Markers and audit logs do not prove live access.
