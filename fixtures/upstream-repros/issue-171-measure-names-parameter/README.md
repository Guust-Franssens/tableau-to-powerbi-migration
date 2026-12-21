# Yarbrdab000/tableau-fabric-skills#171: parameter-driven `:Measure Names` swap

Upstream: https://github.com/Yarbrdab000/tableau-fabric-skills/issues/171

This minimal `.twb` encodes a Tableau Measure Names/Measure Values view with an explicit workbook parameter `Select Measure`. It is intentionally small and text-only; it does not try to reverse-engineer the customer workbook.

The repro question is whether the engine emits a Power BI field parameter / equivalent selector, or instead leaves the virtual `:Measure Names` binding unresolved/deferred.

Measured on canonical engine 2.260.0: **partially reproduces / bounds the issue**. The parameter-driven calculated measure itself translates successfully to an `IF(EXACT([Select Measure Value], ...))` measure, and a parameter table/value measure is emitted. However, no Power BI field parameter table is emitted (`NAMEOF` / `ParameterMetadata` absent in TMDL), and the Measure Names/Values worksheet is not rebuilt: `report.json` records `Measure Values shelf could not be enumerated to member measures (no member list found; skipped)` plus a dashboard zone left empty.

On engine 2.450.0 the shipped PBIP still contains only the `Select Measure` slicer. It has no chart for `Parameter Measure Names Swap` and no Field Parameter table. The engine classifies the worksheet as unsupported, now leading with the unresolved `sum:SALES:qk` field rather than the member-enumeration diagnostic. This is a negative control for raw aggregate members, not a claim that the engine lacks Field Parameter support: upstream's `test_171_measure_swap_field_parameter_and_visual_binding` covers the supported single-member filter on a parameter-driven calculation and asserts both model and chart bindings.
