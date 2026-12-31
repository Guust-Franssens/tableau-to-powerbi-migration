"""Source-contract tests for ``scripts/preflight.ps1`` severity tiers.

Two kinds of test live here. Most are **source contracts**: CI runs on Ubuntu while the script
deliberately depends on Windows/Power BI Desktop primitives, so the tiers and hints are asserted by
reading the source. The tests at the bottom are **executed**, because the two things they cover are
invisible to any amount of source reading: a base64url padding bug would make the wrong-tenant check
silently answer "cannot decode" on exactly the tokens it exists to inspect, and the comparison that
produces the verdict is one line whose two most damaging mutations (``$tenantOk = $true``; an
inverted ``-ne``) both survived a 15-mutation sweep against source-string assertions alone.
"""

import base64
from collections.abc import Iterator
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = REPO_ROOT / "scripts" / "preflight.ps1"

# The OTHER reader of the same file. `deploy_estate.py` resolves `FABRIC_WORKSPACE_ID` from `.env`,
# so preflight's promises about spelling are only worth what the deployer also honours.
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import deploy_estate as de  # noqa: E402  # pylint: disable=wrong-import-position
import t2p  # noqa: E402  # pylint: disable=wrong-import-position

TENANT_CHECK = "Fabric token tenant"
DESKTOP_PIN_CHECK = "PBI_DESKTOP_PATH (optional Desktop pin)"
ADOMD_CHECK = "ADOMD client (bundled with Desktop)"


def _preflight_source() -> str:
    return PREFLIGHT.read_text(encoding="utf-8")


def test_copilot_home_selection_and_missing_directory_are_explicit() -> None:
    """A selected profile must never silently fall back to the default home."""
    source = _preflight_source()
    assignments = re.findall(r"^\$copilot = (.+)$", source, re.MULTILINE)
    assert assignments == ["if ($env:COPILOT_HOME) { $env:COPILOT_HOME } else { Join-Path $HOME '.copilot' }"], (
        "select COPILOT_HOME once; never substitute the default after an existence check"
    )
    assert "$copilotOrigin = if ($env:COPILOT_HOME) { 'COPILOT_HOME' } else { 'default' }" in source
    assert 'Write-Host "Copilot home: $copilot (origin: $copilotOrigin)"' in source
    assert (
        "if ($env:COPILOT_HOME) {\n"
        "    Add-Check 'Copilot home' 'CRITICAL' (Test-Path -LiteralPath $copilot -PathType Container)"
    ) in source
    _assert_add_check_tier(source, "Copilot home", "CRITICAL")
    assert "$workspaceMcpPath = Join-Path $repoRoot '.mcp.json'" in source
    assert "configured in .mcp.json" in source
    assert "or configure in .mcp.json (repository) or $copilot\\mcp-config.json (user)." in source
    assert "~/.copilot" not in source


def _assert_add_check_tier(source: str, check_name: str, tier: str) -> None:
    """Assert EVERY emission of ``check_name`` carries ``tier`` - not merely one of them.

    A check is often emitted from more than one branch (the engine block emits ``engine: single
    source`` from both the verdict path and the could-not-verify path). Asserting "some occurrence is
    critical" lets a real downgrade hide behind a sibling branch: a mutation that weakened the
    verdict-path tier to ``optional`` survived that weaker assertion (measured 2026-08-13).
    """
    found = re.findall(rf"Add-Check\s+'{re.escape(check_name)}'\s+'(\w+)'(?=\s|$)", source)
    assert found, f"{check_name!r} must be emitted by preflight"
    assert all(seen == tier for seen in found), f"{check_name!r} must be tiered {tier!r} everywhere, saw {found}"


def _assert_add_cli_tier(source: str, command: str, tier: str) -> None:
    """Assert every emission of a CLI check carries ``tier`` (see `_assert_add_check_tier`)."""
    found = re.findall(rf"Add-Cli\s+'{re.escape(command)}'\s+'(\w+)'(?=\s|$)", source)
    assert found, f"cli: {command!r} must be emitted by preflight"
    assert all(seen == tier for seen in found), f"cli: {command!r} must be tiered {tier!r} everywhere, saw {found}"


def test_known_blocking_preflight_checks_are_critical() -> None:
    """Checks documented as migration blockers must not silently become warning-only.

    The renderer exits non-zero only for CRITICAL checks. These names are source-contract tests rather
    than a full PowerShell harness because CI runs on Ubuntu, while the script intentionally depends on
    Windows/Power BI Desktop primitives.

    ``PBI_DESKTOP_PATH`` is deliberately not on this list: launches look up the installed Desktop, so
    an unset or dead pin cannot stop one (see `test_the_desktop_pin_is_never_a_blocker`).
    """
    source = _preflight_source()

    for check_name in (
        "skill bundles installed",
        "skill bundles match published plugin",
        "engine: plugin installed",
        "Power BI Desktop",
        ADOMD_CHECK,
    ):
        _assert_add_check_tier(source, check_name, "critical")

    for command in ("npx", "powerbi-desktop", "dotnet"):
        _assert_add_cli_tier(source, command, "critical")


def test_the_adomd_check_runs_the_bundled_load_in_the_toolkit_python() -> None:
    """The check is the probe's own load (`open_desktop.py --check`), not a file lookup in a cache.

    `test_doctor_actual_windows_child` executes both failure reasons; this pins the two calls and
    that no NuGet lookup survives anywhere in preflight.
    """
    source = _preflight_source()
    block = source[source.index("# --- ADOMD client bundled with Desktop") : source.index("Add-Cli 'uv'")]
    assert '& python -c "import pythonnet" 2>$null' in block
    assert "& python (Join-Path $repoRoot 'scripts\\open_desktop.py') --check 2>$null" in block
    assert "-DoctorId 'adomd_client' -DoctorReason $adomdReason -DoctorRemedy 'restore_adomd'" in block
    assert "nuget" not in source.lower()


def test_the_correctness_floor_says_where_report_version_at_import_belongs() -> None:
    """The floor's justification is load-bearing prose, and stating it imprecisely produced a bug (#129).

    Measured against the known-good validator: `reportVersionAtImport` is REQUIRED inside each
    `themeCollection` entry and FORBIDDEN at the top level of `report.json`, which answers
    "must NOT have additional properties". Three documents called it "schema-required in report.json"
    without saying where, and an agent reading exactly that added it beside `$schema` in
    `scripts/probe_live_source.py` - a scaffold that then failed this repo's own gate. Ground truth is
    committed at examples/shipping-kpis/fabric/ShippingKPIs.Report/definition/report.json.
    """
    source = _preflight_source()
    claim = source[source.index("reportVersionAtImport") - 400 : source.index("reportVersionAtImport") + 400]
    assert "themeCollection" in claim, "say WHERE it is required, or the next reader puts it at the top level"
    assert re.search(r"(?i)forbidden at the top level", claim), (
        "the top-level prohibition is the half that was actually acted on incorrectly"
    )


def test_the_engine_check_asks_the_one_resolver_rather_than_listing_paths_itself() -> None:
    """A second copy of the candidate list IS the bug (#107) - in PowerShell as much as in Python.

    Preflight must delegate to `scripts/engine_source.py --json`, so there is exactly one definition
    of "where an engine can be", and no way for the check and the pipeline to disagree about it.
    """
    source = _preflight_source()
    assert "engine_source.py') --json" in source, "preflight must read the verdict from engine_source.py"
    assert "tableau-fabric-skills/skills/tableau-migration" not in source, (
        "preflight is re-deriving an engine path; that list belongs only in scripts/engine_source.py"
    )


def test_an_unverifiable_engine_check_fails_rather_than_being_skipped() -> None:
    """If the verdict cannot be obtained, preflight must MISS, never quietly omit the check.

    A silently absent check reads exactly like a passing one in the rendered output, which is the
    same false-green shape this whole script exists to prevent.
    """
    source = _preflight_source()
    block = source[source.index("$engineStatus = $null") : source.index("# --- Skill plugins ---")]
    assert "else {" in block, "no else-branch: an unobtainable engine verdict would be skipped silently"
    assert block.count("Add-Check 'engine: single source'") == 2, (
        "both the verdict path and the fallback path must emit the single-source check"
    )
    verdict, fallback = block.split("\nelse {", 1)
    _assert_add_check_tier(fallback, "engine: single source", "critical")
    # #727: "Keep nonselected sibling checkouts visible as advisory diagnostics rather than requiring
    # deletion." engine_source.py never runs them, so only the could-not-verify path may block.
    _assert_add_check_tier(verdict, "engine: single source", "recommended")


def test_the_upstream_engine_check_stays_opt_in_and_advisory() -> None:
    """Being behind upstream is not an error, and preflight must not pay for the network by default.

    The dispatcher runs plain preflight at EVERY migration start; a mandatory round trip there is a tax
    on every run, and the timing rule already says upgrading mid-migration is the worse mistake.
    """
    source = _preflight_source()
    upstream_block = source[source.index("if ($CheckUpstream) {") :]
    assert "Add-Check 'upstream: conversion engine' 'optional'" in upstream_block
    assert "upstream_version_url" in upstream_block, "the URL belongs to engine_source.py, not to preflight"


def test_bundle_engine_receipt_drift_is_surfaced_as_an_advisory_check() -> None:
    """A stale bundle must name its receipt version without blocking a migration in flight."""
    source = _preflight_source()
    block = source[source.index("# --- Engine receipt drift") : source.index("# --- Skill plugins ---")]
    assert "check_engine_receipts.py" in block
    assert "--root $repoRoot" in block
    _assert_add_check_tier(block, "engine: bundle receipt versions", "optional")


# --------------------------------------------------------------------------------------------------
# The wrong-tenant check (#124). A token that MINTS successfully can still be for another tenant, and
# Fabric then answers WorkspaceNotFound for a workspace that exists - measured four times across two
# operators, ~15 minutes each, every time read as a 404 rather than as an identity problem.
# --------------------------------------------------------------------------------------------------


def _tenant_block(source: str) -> str:
    return source[source.index("# --- Fabric token TENANT") : source.index("$odbc = ")]


def test_the_tenant_variable_is_documented_where_an_operator_would_look_for_it() -> None:
    """`FABRIC_TENANT_ID` is the one input this check has, and the hint text points at `.env`.

    It was previously named only inside `preflight.ps1` itself - so the hint said "put it in .env"
    and `.env.example`, the file that lists what goes in `.env`, did not mention it.

    The value must stay EMPTY. A placeholder like `<your-tenant-id>` would be copied into every
    clone's `.env`, where it becomes a declared-but-uncomparable intent: a permanent warning line
    on every run, for a tenant nobody chose.
    """
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declarations = [ln for ln in lines if ln.startswith("FABRIC_TENANT_ID=")]
    assert declarations == ["FABRIC_TENANT_ID="], f"expected one empty declaration, saw {declarations}"
    assert any("deploy_estate.py" in ln for ln in lines), "say what the value is FOR, not just its name"


def test_workspace_configuration_is_documented_and_preflight_checks_it() -> None:
    """The required deploy destination must persist next to the optional tenant configuration."""
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declarations = [ln for ln in lines if ln.startswith("FABRIC_WORKSPACE_ID=")]
    assert declarations == ["FABRIC_WORKSPACE_ID="]
    source = _preflight_source()
    assert "(Get-DotEnvValue 'FABRIC_WORKSPACE_ID')" in source
    assert "Add-Check 'Fabric landing-zone workspace'" in source
    assert 'Invoke-WebRequest -Uri "$fabricResource/v1/workspaces/$workspace"' in source


def test_the_tenant_check_reports_exactly_once_whatever_happens() -> None:
    """One unconditional emission, and a hint for every outcome the verdict can return.

    Four outcomes became six (a malformed intended id, and the verdict itself), and the previous
    shape - one ``Add-Check`` per branch - meant a new outcome could be added with no emission at
    all, which renders as nothing and reads as a check that passed. A single top-level call cannot
    be skipped; what CAN drift is the hint switch, so every ``Kind`` the function returns must have
    a branch there.
    """
    block = _tenant_block(_preflight_source())
    assert block.count(f"Add-Check '{TENANT_CHECK}'") == 1, "the tenant check must be emitted from exactly one place"
    assert re.search(rf"(?m)^Add-Check '{re.escape(TENANT_CHECK)}' ", block), (
        "that one emission must be unconditional (top level), not nested in a branch"
    )
    kinds = set(re.findall(r"Kind = '([a-z-]+)'", block))
    assert len(kinds) >= 6, f"expected every outcome to name a Kind, saw {sorted(kinds)}"
    hint_branches = set(re.findall(r"(?m)^\s{4}'([a-z-]+)' \{", block))
    assert kinds - {"match"} <= hint_branches, f"no hint branch for {sorted(kinds - {'match'} - hint_branches)}"
    # And the emission must carry the VERDICT, not a constant. This one stays a source contract
    # because the wiring can only be executed by running preflight itself, which probes npm, Desktop
    # and the plugin cache and cannot run in CI - but it is exactly where a correct verdict can still
    # be thrown away: rewriting `$verdict.Tier` to `'optional'` leaves every executed test green.
    assert re.search(
        rf"(?m)^Add-Check '{re.escape(TENANT_CHECK)}' \$verdict\.Tier \$verdict\.Ok \$verdict\.Detail \$tenantHint `$",
        block,
    ), "the rendered tier/status/detail must come from the verdict object, not from a literal"


def test_critical_is_reserved_for_a_mismatch_declared_on_this_run() -> None:
    """Exit 1 must follow deploy INTENT, and only ``-Tenant`` declares it for the run in hand.

    ``FABRIC_TENANT_ID`` in ``.env`` is persisted configuration: set once for a deploy, it then
    outlives that run and would block every later parse-only estate sweep - whose steps 1-6 never
    call Fabric - re-creating from the other side the false blocker this change set removed (a
    Desktop-only pin failing a run that never opens Desktop). ``-Tenant <id>`` is a statement about
    THIS invocation, so a wrong token there is unambiguously a blocker.

    The tier mapping itself is executed by `test_the_verdict_tiers_follow_where_the_intent_came_from`;
    this pins that ``critical`` appears nowhere else in the block, so no other outcome can acquire it.
    """
    block = _tenant_block(_preflight_source())
    assigns = [ln.strip() for ln in block.splitlines() if re.search(r"\$tier\s*=", ln)]
    assert assigns == ["$tier = if ($IntentIsExplicit) { 'critical' } else { 'recommended' }"], (
        f"exactly one line may decide the tier, and only from explicit intent, saw {assigns}"
    )
    others = [ln.strip() for ln in block.splitlines() if "'critical'" in ln and not re.search(r"\$tier\s*=", ln)]
    assert all("-eq 'critical'" in ln for ln in others), f"'critical' is assigned somewhere else too: {others}"
    assert "IsExplicit = [bool]$candidates[0]" in block, (
        "explicit intent means the -Tenant parameter - the FIRST channel - not an ambient environment variable"
    )
    assert "-IntentIsExplicit $intent.IsExplicit" in block, "the verdict must be told which channel actually won"


def test_the_tenant_check_costs_nothing_until_a_comparable_tenant_is_declared() -> None:
    """No declaration, no `az` call: preflight runs before EVERY migration, including parse-only ones.

    A mandatory token mint here would tax every run for a check that cannot say anything useful
    without an intended tenant to compare against - the same reasoning that keeps `-CheckUpstream`
    opt-in. Resolving a declared DOMAIN now costs a second `az` call, so the contract is about the
    top-level FLOW rather than the whole block: every `az` invocation the flow reaches must sit
    inside a branch that has already established something was declared.

    There are now TWO things worth minting a token for - a comparable tenant, or a landing-zone
    workspace to probe - so the guard is a disjunction. Both disjuncts are still declarations, which
    is the property being pinned: a parse-only machine that declares neither reaches no `az` call.
    """
    block = _tenant_block(_preflight_source())
    flow = block[block.index("$intent = Resolve-IntendedTenant") :]
    first_guard = flow.index("if ($intendedTenant")
    for line in flow.splitlines():
        if "& az" in line and not line.strip().startswith("#"):
            assert line.startswith((" ", "\t")), f"an unguarded `az` invocation at the top of the flow: {line}"
    assert first_guard < flow.index("& az"), "no `az` invocation may precede the declaration guard"
    mint_guard = "if ((($intendedTenant -and (Test-TenantIdShape $intendedTenant)) -or $workspace) -and $azPresent) {"
    guard = flow.index(mint_guard)
    assert guard < flow.index("'get-access-token'"), "the token mint must sit behind the declaration guard"
    # Resolution runs only for a declaration that is NOT already a GUID, so the ordinary path pays
    # for one `az` call, not two.
    assert "if ($intendedTenant -and -not (Test-TenantIdShape $intendedTenant) -and $azPresent) {" in flow, (
        "domain resolution must be guarded on a declared, non-GUID intent"
    )
    # And its answer must be USED. The resolver itself is executed by
    # `test_a_declared_domain_is_resolved_rather_than_given_up_on`; this one line of wiring can only
    # be executed by running preflight, which probes npm, Desktop and the plugin cache and cannot run
    # in CI - and it is exactly where a correct resolution can still be thrown away, silently
    # restoring the "not compared" verdict this change removed.
    assert "if ($resolved) { $intendedTenant = $resolved }" in flow, (
        "a successful resolution must replace the declared spelling for comparison"
    )


def test_the_wrong_tenant_hint_prefers_the_non_mutating_fix() -> None:
    """`az account set` rewrites the CLI profile on disk; every other process on the machine follows.

    That is hostile when other work is in flight, so the hint must lead with per-call scoping and
    must not present the global mutation as the plain fix.

    The `--subscription` text is asserted on `$subHint` rather than on the hint literal because the
    hint interpolates it: on a mismatch the script looks up a subscription that actually lives in the
    intended tenant, so the advice is copy-pasteable rather than a `<placeholder>`. Both branches of
    that lookup - one found, none found - must still name the flag.
    """
    block = _tenant_block(_preflight_source())
    sub_hint = re.search(r"\$subHint = .*", block)
    assert sub_hint, "the mismatch hint must build a --subscription suggestion"
    assert sub_hint.group(0).count("--subscription") == 2, (
        "both the found-a-subscription and no-subscription-found branches must name the flag"
    )
    hint = block[block.index("This is an IDENTITY problem") :]
    assert "$subHint" in hint, "the hint must actually offer the per-call, non-mutating fix"
    assert "az account set" in hint and re.search(r"(?i)profile on disk|process on this machine", hint), (
        "if `az account set` is mentioned it must carry the process-global caveat"
    )


def test_a_warning_only_mismatch_says_how_to_make_it_blocking() -> None:
    """A WARN that does not explain how to get the blocker is a downgrade, not a design.

    An operator who is about to deploy needs to know that the same mismatch fails preflight once the
    run declares `-Tenant`, or the recommended tier just reads as "we decided this matters less".
    """
    block = _tenant_block(_preflight_source())
    escalation = re.search(r"\$escalation = .*", block)
    assert escalation, "a warning-only mismatch must carry an escalation note"
    assert "-Tenant" in escalation.group(0), "the note must name the flag that makes it blocking"


def test_no_output_path_can_carry_the_token() -> None:
    """The token is a bearer credential: it must reach the decoder and the Fabric API, nothing else.

    Enumerating the allowed uses (rather than grepping `Write-Host` for it) is what makes this
    mutation-proof: any new line that touches the token - a debug print, a richer Detail string, an
    error message echoing `az` output - is a line this test has never seen and therefore fails.

    The token now also lives in `$fabricToken`, because the landing-zone check has to present it to
    Fabric. Watching the new name is the point of re-arming this: a filter that still looked only
    for `tokenJson`/`accessToken` would have stopped watching the variable that actually holds the
    credential - a silent disarm that passes.
    """
    block = _tenant_block(_preflight_source())
    allowed = (
        re.compile(r"^#"),  # commentary
        re.compile(r"^\$tokenJson = & az @azArgs 2>\$null$"),
        re.compile(r"^if \(\$tokenJson\) \{$"),
        # In-process only: az's already-captured stdout is parsed and bound to a variable. `Out-String`
        # feeds the pipeline into `ConvertFrom-Json`, not the host, and the assignment consumes it, so
        # this line has no output stream to escape into.
        re.compile(r"^\$fabricToken = \(\(\$tokenJson \| Out-String\) \| ConvertFrom-Json\)\.accessToken$"),
        re.compile(r"^\$actualTenant = Get-JwtTenantId \$fabricToken$"),  # the decoder, as before
        re.compile(r"^\$fabricToken = ''$"),  # declared/cleared: carries no value
        re.compile(r"^catch \{ \$actualTenant = ''; \$fabricToken = '' \}$"),  # cleared on a parse failure
        re.compile(r"^elseif \(-not \$fabricToken\) \{$"),  # truthiness only, never the value
        # The one OUTBOUND use, and it is what the token was minted for: the Authorization header of a
        # request to $fabricResource itself - the audience of the token - built into a local hashtable
        # that is passed only to that call, whose success body is discarded (`Out-Null`) and whose
        # failure path reads an HTTP status code and nothing else.
        re.compile(r"^\$workspaceHeaders\['Authorization'\] = 'Bearer ' \+ \$fabricToken$"),
    )
    carriers = ("tokenJson", "accessToken", "fabricToken")
    for line in block.splitlines():
        stripped = line.strip()
        if not any(name in stripped for name in carriers):
            continue
        assert any(pattern.match(stripped) for pattern in allowed), f"the token escapes into: {stripped}"


def test_the_closing_line_names_the_tenant_when_something_is_wrong_with_it() -> None:
    """A count is not a diagnosis, and the tenant line scrolls off before the verdict is read.

    Measured: the WRONG TENANT warning sat at line 22 of 38 output lines, with 16 `[OK]` lines after
    it; on an 80x24 terminal the only text still visible read "Ready to migrate. 3 recommended
    warning(s) present." Both exit paths therefore carry the tenant summary - the failing one too,
    because a run that is already blocking on something else must still say the tenant was wrong.
    """
    source = _preflight_source()
    summary_lines = [ln for ln in source.splitlines() if 'Write-Host "PREFLIGHT:' in ln]
    assert len(summary_lines) == 2, f"expected the two exit summaries, saw {summary_lines}"
    assert all("$tenantNote" in ln for ln in summary_lines), (
        f"every closing line must be able to name the tenant: {summary_lines}"
    )
    assert "$tenantNote = if ($verdict.Summary)" in source, "the note must come from the verdict, not be re-derived"


# Two things here cannot be established by reading the source:
#   * the base64url decode - a padding or charset bug fails CLOSED in the worst way, reporting "could
#     not decode" for real tokens so the check never fires, while every source contract still passes;
#   * the verdict itself - `$tenantOk = $true` and an inverted comparison both survived a 15-mutation
#     sweep, i.e. the one line that decides OK-vs-MISS was the least covered line in the file.
# So the decision lives in `Get-TenantVerdict`, and the harness below runs it for real.

_PS = shutil.which("pwsh") or shutil.which("powershell")

# Extract the functions under test from the script by AST and dot-source only those, so running these
# tests never executes preflight itself (which probes npm, Desktop and the plugin cache).
_EXTRACT_FUNCS = """
$ErrorActionPreference = 'Stop'
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:PREFLIGHT_PS1, [ref]$null, [ref]$null)
$defs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
foreach ($name in ($env:PREFLIGHT_FUNCS -split ',')) {
    $fn = $defs | Where-Object { $_.Name -eq $name } | Select-Object -First 1
    if (-not $fn) { Write-Output "FUNCTION-NOT-FOUND:$name"; exit 3 }
    . ([scriptblock]::Create($fn.Extent.Text))
}
"""

# Values are emitted between markers so a stray leading/trailing space is a FAILURE rather than
# something the test quietly strips - the whole point of these cases is that whitespace and quoting
# must be normalized by the script, not by the harness.
_EMIT = "function Emit($v) { if ($null -eq $v) { Write-Output '<<NULL>>' } else { Write-Output ('<<' + $v + '>>') } }\n"

# A synthetic tenant id that deliberately contains hex LETTERS. An all-digit GUID makes every
# casing test vacuous - measured here: with `11111111-2222-...`, mutating the comparison to the
# case-SENSITIVE `-ceq` survived the whole suite, because `.upper()` of a digit string is itself.
_TID = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
_OTHER_TID = "99999999-8888-7777-6666-555555555555"
_FIXTURE_ENV = REPO_ROOT / "tests" / "fixtures" / "dotenv-spellings.env"


def _run_ps(functions: str, body: str, extra_env: dict[str, str]) -> str:
    # -EncodedCommand rather than piping to `-Command -`: PowerShell 7 consumes stdin line by line,
    # which silently truncates a multi-line script block (measured: empty output, exit 0). Base64
    # UTF-16LE is also the one form that needs no shell quoting on either platform.
    script = _EXTRACT_FUNCS + _EMIT + body
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    result = subprocess.run(  # noqa: S603
        [_PS, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PREFLIGHT_PS1": str(PREFLIGHT), "PREFLIGHT_FUNCS": functions, **extra_env},
    )
    assert "FUNCTION-NOT-FOUND" not in result.stdout, f"renamed or removed: {result.stdout.strip()}"
    assert result.returncode == 0, f"harness failed: {result.stderr.strip()[:400]}"
    return result.stdout.strip()


def _emitted(raw: str) -> str:
    marked = re.search(r"<<(.*)>>", raw, re.DOTALL)
    assert marked, f"harness produced no marked value: {raw!r}"
    return marked.group(1)


_VERSION_FUNCS = "ConvertFrom-CliVersionOutput,Get-VersionFloorVerdict"
_PLUGIN_FUNCS = _VERSION_FUNCS + ",Get-PluginVerdict"


def _policy_source() -> str:
    source = _preflight_source()
    return source[source.index("$pluginPolicy = ") : source.index("function Get-PluginVerdict(")]


def _ps_json(functions: str, body: str, values: dict | list) -> dict | list:
    return json.loads(
        _emitted(
            _run_ps(
                functions,
                "$inputData = ConvertFrom-Json $env:CASES\n" + body,
                {"CASES": json.dumps(values), "POLICY": _policy_source()},
            )
        )
    )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_version_floor_verdict_table() -> None:
    """Independent expected outcomes include lexical traps and malformed/prerelease evidence."""
    rows = [
        ("0.3.11", "0.3.19", "0.3.19", "below-floor", "critical", False),
        ("0.3.19", "0.3.19", "0.3.19", "known-good", "optional", True),
        ("0.3.20", "0.3.19", "0.3.19", "above-known-good", "optional", False),
        ("0.4.0", "0.4.0", "0.5.0", "between", "optional", False),
        ("0.10.0", "0.4.0", "0.5.0", "above-known-good", "optional", False),
        ("0.3.9", "0.3.19", "0.3.19", "below-floor", "critical", False),
        *[
            (raw, "1.0.0", "1.0.0", "unreadable", "critical", False)
            for raw in ("", None, "garbage", "1.0.0.0.0", "1.0", "01.0.0", "999999999999.0.0", "noise\n1.0.0")
        ],
        ("1.0.0-beta.0", "1.0.0", "1.0.0", "prerelease", "critical", False),
        ("0.3.0-beta.0", "0.4.0", "0.5.0", "prerelease", "critical", False),
    ]
    actual = _ps_json(
        _VERSION_FUNCS,
        "$out = @(foreach ($r in $inputData) { Get-VersionFloorVerdict $r[0] $r[1] $r[2] 'repair' })\n"
        "Emit (ConvertTo-Json -InputObject $out -Compress)\n",
        rows,
    )
    for row, verdict in zip(rows, actual, strict=True):
        assert (verdict["Kind"], verdict["Tier"], verdict["Ok"]) == row[3:], row
        if verdict["Tier"] == "critical":
            assert verdict["Hint"] == "repair"
        else:
            assert verdict["Hint"] == ""
        if verdict["Kind"] == "between":
            assert "below known-good" in verdict["Detail"]
        if verdict["Kind"] == "above-known-good":
            assert "re-verify" in verdict["Detail"]
            assert not re.search("install|downgrade", verdict["Detail"], re.I)


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_cli_version_output_parsing() -> None:
    """Only a complete clean version response is accepted."""
    rows = [
        (["0.5.0"], "0.5.0"),
        (["v0.5.0"], "0.5.0"),
        ([" 0.5.0 "], "0.5.0"),
        (["1.0.0-beta.0"], "1.0.0-beta.0"),
        (["(node:1) DeprecationWarning", "0.5.0"], None),
        (["0.5.0", "warning"], None),
        (["0.5.0", "0.5.0"], None),
        ([], None),
        ([""], None),
        (["noise"], None),
        (["1.0.0.0.0"], None),
    ]
    actual = _ps_json(
        _VERSION_FUNCS,
        "$out = @(foreach ($r in $inputData) { "
        "[pscustomobject]@{ Value = (ConvertFrom-CliVersionOutput $r[0]) } })\n"
        "Emit (ConvertTo-Json -InputObject $out -Compress)\n",
        rows,
    )
    assert [v["Value"] for v in actual] == [r[1] for r in rows]


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_node_runtime_check_accepts_prerelease_above_floor_with_warning() -> None:
    """A prerelease Node above the floor passes the critical check and adds one non-blocking warning."""
    critical, warning = ("Node.js >= 20", "critical"), ("Node.js release build", "recommended")
    rows = [
        ("v20.0.0", [(*critical, True)]),
        ("v26.13.0", [(*critical, True)]),
        (" v22.1.0 ", [(*critical, True)]),
        ("v19.9.9", [(*critical, False)]),
        ("v27.0.0-alpha.0.0.0", [(*critical, True), (*warning, False)]),
        ("v27.0.0-nightly20260101abcdef", [(*critical, True), (*warning, False)]),
        ("v20.0.1-rc.1", [(*critical, True), (*warning, False)]),
        ("v20.0.0-rc.1", [(*critical, False)]),
        ("v19.0.0-rc.1", [(*critical, False)]),
        *[
            (raw, [(*critical, False)])
            for raw in (
                "",
                None,
                "garbage",
                "node v22.1.0",
                "v20",
                "v20.0",
                "v20.0.0.0",
                "v27.0.0+build",
                "v99999999999.0.0",
            )
        ],
    ]
    actual = _ps_json(
        "Add-Check,Add-NodeRuntimeCheck",
        "$out = @(for ($i = 0; $i -lt $inputData.Count; $i++) {\n"
        " $results = New-Object System.Collections.Generic.List[object]\n"
        " Add-NodeRuntimeCheck $inputData[$i][0]\n"
        " foreach ($c in $results) { [pscustomobject]@{ Case = $i; Name = $c.Name; Tier = $c.Tier; Ok = $c.Ok\n"
        "  Detail = $c.Detail; Hint = $c.Hint; Blocker = $(if ($c.DoctorBlocker) { $c.DoctorBlocker.id }) } } })\n"
        "Emit (ConvertTo-Json -InputObject $out -Compress)\n",
        [[raw] for raw, _ in rows],
    )
    for index, (raw, expected) in enumerate(rows):
        checks = [c for c in actual if c["Case"] == index]
        assert [(c["Name"], c["Tier"], c["Ok"]) for c in checks] == expected, raw
        assert checks[0]["Blocker"] == (None if checks[0]["Ok"] else "node_runtime"), raw
        assert checks[0]["Detail"] == ((raw or "").strip().removeprefix("v") or "no version reported"), raw
        if len(checks) == 2:
            assert checks[1]["Blocker"] is None and "prerelease" in checks[1]["Detail"], raw
            assert "LTS" in checks[1]["Hint"], raw


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_plugin_verdict_fails_closed() -> None:
    """Registry, effective manifest and capability must jointly satisfy policy."""
    rows = [
        ({}, "known-good", "optional", True),
        ({"version": "0.3.11", "skill": False}, "below-floor", "critical", False),
        ({"version": "0.3.20"}, "above-known-good", "optional", False),
        ({"version": "0.3.20", "skill": False}, "skill-missing", "critical", False),
        ({"skill": False}, "skill-missing", "critical", False),
        ({"enabled": False}, "disabled", "critical", False),
        ({"enabled": "true"}, "disabled", "critical", False),
        ({"cache": False}, "cache-missing", "critical", False),
        ({"absent": True}, "missing", "critical", False),
        ({"duplicate": True}, "missing", "critical", False),
        ({"name": "other"}, "missing", "critical", False),
        ({"marketplace": "other"}, "missing", "critical", False),
        ({"version": ""}, "unreadable", "critical", False),
        ({"version": None}, "unreadable", "critical", False),
        ({"version": "1.0.0-beta.0"}, "prerelease", "critical", False),
        ({"manifest_version": "0.3.18"}, "manifest-mismatch", "critical", False),
        ({"manifest_version": ""}, "unreadable", "critical", False),
        ({"manifest_version": "0.3.19-beta.0"}, "prerelease", "critical", False),
        ({"manifest_name": "other"}, "manifest-unreadable", "critical", False),
        ({"manifest_absent": True}, "manifest-unreadable", "critical", False),
    ]
    cases = []
    for overrides, *_ in rows:
        case = {
            "version": "0.3.19",
            "enabled": True,
            "cache": True,
            "skill": True,
            "name": "powerbi-authoring",
            "marketplace": "fabric-collection",
        }
        case.update(overrides)
        cases.append(case)
    actual = _ps_json(
        _PLUGIN_FUNCS,
        ". ([scriptblock]::Create($env:POLICY))\n"
        "$out = @(foreach ($r in $inputData) {\n"
        " $entry = [pscustomobject]@{ name=$r.name; marketplace=$r.marketplace; version=$r.version;"
        " enabled=$r.enabled; cache_path='synthetic-cache'; installed_at='synthetic'; source_sha='synthetic' }\n"
        " $manifestVersion = $r.version\n"
        " if ($r.PSObject.Properties.Name -contains 'manifest_version') { $manifestVersion=$r.manifest_version }\n"
        " $manifestName = if ($r.manifest_name) { $r.manifest_name } else { 'powerbi-authoring' }\n"
        " $manifest=[pscustomobject]@{name=$manifestName; version=$manifestVersion}\n"
        " if ($r.manifest_absent) { $manifest=$null }\n"
        " $entries=@($entry); if ($r.absent) { $entries=@() }; if ($r.duplicate) { $entries=@($entry,$entry) }\n"
        " Get-PluginVerdict $entries $r.cache $manifest $r.skill $pluginPolicy\n"
        "})\nEmit (ConvertTo-Json -InputObject $out -Compress)\n",
        cases,
    )
    for row, verdict in zip(rows, actual, strict=True):
        assert (verdict["Kind"], verdict["Tier"], verdict["Ok"]) == row[1:], row
        if verdict["Tier"] == "critical":
            assert "BETWEEN Copilot sessions" in verdict["Hint"]
            assert "copilot plugin marketplace update fabric-collection" in verdict["Hint"]
            assert "copilot plugin update powerbi-authoring@fabric-collection" in verdict["Hint"]
            assert not re.search(r"--all|~/\.copilot|check-updates|STALE", verdict["Hint"])
        else:
            assert verdict["Hint"] == ""


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_upstream_verdict_never_advises_a_downgrade() -> None:
    """Unknown evidence warns; an ahead installation never gets update advice."""
    rows = [
        ("0.3.18", "0.3.19", "behind", False),
        ("0.3.19", "0.3.19", "current", True),
        ("0.3.20", "0.3.19", "ahead", True),
        *[("0.3.19", raw, "unknown", False) for raw in ("", "garbage", "0.3.20-beta.0", "1.0.0.0.0")],
        ("", "0.3.19", "unknown", False),
    ]
    actual = _ps_json(
        _VERSION_FUNCS + ",Get-UpstreamVerdict",
        "$out=@(foreach ($r in $inputData) { Get-UpstreamVerdict $r[0] $r[1] 'BETWEEN sessions: update' })\n"
        "Emit (ConvertTo-Json -InputObject $out -Compress)\n",
        rows,
    )
    for row, verdict in zip(rows, actual, strict=True):
        assert (verdict["Kind"], verdict["Ok"], verdict["Tier"]) == (*row[2:], "optional"), row
        assert verdict["Hint"] == ("BETWEEN sessions: update" if row[2] == "behind" else "")


def test_the_new_checks_are_wired_from_their_verdicts() -> None:
    """The production emissions and only installer use the tested verdicts."""
    source = _preflight_source()
    assert source.count("Add-Check 'plugin: powerbi-authoring@fabric-collection'") == 1
    assert "Add-Check 'plugin: powerbi-authoring@fabric-collection' $pv.Tier $pv.Ok $pv.Detail $pv.Hint" in source
    assert 'Add-Check "version: $cliName" $v.Tier $v.Ok $v.Detail $v.Hint' in source
    assert "if ($Update -and $v.Kind -eq 'below-floor') {" in source
    loop = source[source.index("foreach ($cliName in $cliFloor.Keys)") : source.index("# --- PBIR")]
    assert loop.count("& npm install") == 1
    guard = loop[loop.index("if ($Update") : loop.index('Add-Check "version:')]
    assert "& npm install" in guard and "(Get-CliVersion $cliName)" in guard
    assert "if (-not $actual) { continue }" not in loop
    assert "Get-Command $cliName" in loop
    assert not re.search(r"&\s+copilot\b", source)
    assert ".github\\plugin\\plugin.json" in source
    assert "-PathType Container" in source[source.index("$pluginEntries =") : source.index("$skillPlugin =")]
    assert "-PathType Leaf" in source[source.index("$pluginEntries =") : source.index("$skillPlugin =")]
    upstream = source[source.index("if ($CheckUpstream) {") : source.index("# Get-DesktopPinVerdict")]
    assert "Add-Check 'upstream: powerbi-authoring plugin' $uv.Tier $uv.Ok $uv.Detail $uv.Hint" in upstream
    assert ".github/plugin/marketplace.json" in _policy_source()
    assert ".claude-plugin/marketplace.json" not in _policy_source()


def test_floors_never_drop_below_what_upstream_requires() -> None:
    """Policy cannot fall below the capability and stable CLI minima."""
    source = _preflight_source()

    def numeric(value: str) -> tuple[int, ...]:
        return tuple(int(part) for part in value.split("."))

    floor = dict(
        re.findall(r"'(powerbi-[^']+)'\s*=\s*'([0-9.]+)'", re.search(r"\$cliFloor\s*=\s*@\{([^}]+)", source)[1])
    )
    known = dict(
        re.findall(r"'(powerbi-[^']+)'\s*=\s*'([0-9.]+)'", re.search(r"\$cliKnownGood\s*=\s*@\{([^}]+)", source)[1])
    )
    for name, minimum in (("powerbi-report-author", "0.4.0"), ("powerbi-desktop", "1.0.0")):
        assert numeric(minimum) <= numeric(floor[name]) <= numeric(known[name])
    plugin_floor = re.search(r"floor = '([^']+)'", _policy_source())[1]
    plugin_known = re.search(r"knownGood = '([^']+)'", _policy_source())[1]
    assert numeric(plugin_floor) >= numeric("0.3.17")
    assert numeric(plugin_floor) <= numeric(plugin_known)


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_session_setup_uses_pip_only_for_missing_uv_and_stops_on_failure(tmp_path: Path) -> None:
    """Exercise the update guard and command sequence without running a package manager."""
    source = _preflight_source()
    guard = tmp_path / "setup.ps1"
    setup = source[source.index("if ($DoctorDiagnostics) { $Update") : source.index("# --- Python (")]
    # A native failure leaves LASTEXITCODE nonzero even if the script mistakenly continues.
    guard.write_text(setup + "\n$global:steps += 'continued'\nexit 0\n", encoding="utf-8")
    body = r"""
    $repoRoot = Split-Path -Parent $env:GUARD
    $originalPath = $env:PATH
    function Get-Command($name) {
        if ($name -ne 'uv.exe' -or $case -eq 'installed') { 'Record' }
    }
    function Join-Path($base, $child) {
        if ($child -eq 'python.exe') { 'CheckBinding' }
        elseif ($child -eq 't2p.exe') { 'CheckLauncher' }
        else { [IO.Path]::Combine($base, $child) }
    }
    function CheckBinding { $global:steps += 'bind'; $global:LASTEXITCODE = [int]($case -eq 'wrong-root') }
    function CheckLauncher { $global:steps += 'launch'; $global:LASTEXITCODE = [int]($case -eq 'bad-launcher') }
    function Record {
        $global:LASTEXITCODE = 0
        if ($args -contains 'sync') {
            if ($args -notcontains '--no-editable' -or $args -notcontains '--all-extras' -or
                $args -notcontains '--inexact' -or $args[$args.IndexOf('--no-extra') + 1] -ne 'dev' -or
                $args -notcontains '--reinstall-package' -or $args -notcontains $repoRoot -or
                $env:UV_PROJECT_ENVIRONMENT -ne [IO.Path]::Combine($repoRoot,'.venv')) { throw 'wrong target' }
            $global:steps += $(if ($args -contains 'uv') { 'module' } else { 'uv' })
            $global:LASTEXITCODE = [int]($case -eq 'sync-error')
        } elseif ($args -contains 'pip') {
            if ($args -notcontains '--user' -or $args[-1] -ne 'uv') { throw 'wrong pip target' }
            $global:steps += 'pip'
            $global:LASTEXITCODE = [int]($case -eq 'pip-error')
        } elseif ($args -contains '-P' -and $case -in 'missing','pip-error') { $global:LASTEXITCODE = 10 }
        elseif ($case -eq 'probe-error') { $global:LASTEXITCODE = 1 }
    }
    $results = foreach ($case in $inputData) {
        $Update = $case -ne 'plain'
        $DoctorDiagnostics = $case -eq 'doctor'
        $env:PATH = $originalPath
        $global:steps = @()
        $global:LASTEXITCODE = 0
        & $env:GUARD
        if ($LASTEXITCODE -eq 1) { $global:steps += 'stop' }
        if ($env:PATH.StartsWith([IO.Path]::Combine($repoRoot,'.venv','Scripts') + ';')) { $global:steps += 'local' }
        $global:steps -join ','
    }
    Emit (ConvertTo-Json -InputObject $results -Compress)
    """
    cases = {
        "plain": "continued",
        "doctor": "continued",
        "installed": "uv,bind,launch,continued,local",
        "module": "module,bind,launch,continued,local",
        "missing": "pip,module,bind,launch,continued,local",
        "probe-error": "stop",
        "pip-error": "pip,stop",
        "sync-error": "module,stop",
        "wrong-root": "module,bind,stop",
        "bad-launcher": "module,bind,launch,stop",
    }
    output = _run_ps(
        "Initialize-ToolkitPython",
        "$inputData = ConvertFrom-Json $env:CASES\n" + body,
        {"GUARD": str(guard), "CASES": json.dumps(list(cases))},
    )
    assert json.loads(_emitted(output)) == list(cases.values())


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_cli_update_executes_only_below_floor_and_rereads_version() -> None:
    """Execute the production loop with a recording npm, never a real installer."""
    rows = [
        ("0.3.0", False, "0.5.0", 0, "below-floor"),
        ("0.3.0", True, "0.5.0", 1, "known-good"),
        ("0.3.0", True, "", 1, "unreadable"),
        ("0.3.0", True, "0.3.0", 1, "below-floor"),
        ("0.4.0", True, "0.5.0", 0, "between"),
        ("0.5.0", True, "0.5.0", 0, "known-good"),
        ("0.6.0", True, "0.5.0", 0, "above-known-good"),
        ("1.0.0-beta.0", True, "0.5.0", 0, "prerelease"),
        ("", True, "0.5.0", 0, "unreadable"),
    ]
    source = _preflight_source()
    loop = source[source.index("foreach ($cliName in $cliFloor.Keys)") : source.index("# --- PBIR")]
    actual = _ps_json(
        _VERSION_FUNCS,
        "function Get-Command { return $true }\n"
        "function Get-CliVersion { return $script:installed }\n"
        "function npm { $script:installs++; $script:installed=$script:repaired }\n"
        "function Add-Check($Name,$Tier,$Ok,$Detail,$Hint) { $script:emissions++ }\n"
        "$cliFloor=@{'powerbi-report-author'='0.4.0'}\n"
        "$cliKnownGood=@{'powerbi-report-author'='0.5.0'}\n"
        "$cliPackage=@{'powerbi-report-author'='synthetic-package'}\n"
        "$out=@(foreach ($r in $inputData) {\n"
        " $script:installed=$r[0]; $Update=$r[1]; $script:repaired=$r[2]; $script:installs=0; $script:emissions=0\n"
        + loop
        + "\n [pscustomobject]@{ Installs=$script:installs; Kind=$v.Kind; Emissions=$script:emissions }\n"
        "})\nEmit (ConvertTo-Json -InputObject $out -Compress)\n",
        rows,
    )
    for row, verdict in zip(rows, actual, strict=True):
        assert (verdict["Installs"], verdict["Kind"], verdict["Emissions"]) == (*row[3:], 1), row


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_cli_command_failure_and_noisy_output_are_not_versions() -> None:
    """The real adapter must inspect command status and the complete output."""
    actual = _ps_json(
        _VERSION_FUNCS + ",Get-CliVersion",
        "function synthetic-cli { $global:LASTEXITCODE=$script:code; $script:lines | Write-Output }\n"
        "$out=@(foreach ($r in $inputData) {\n"
        " $script:code=$r[0]; $script:lines=$r[1]\n"
        " [pscustomobject]@{ Value=(Get-CliVersion 'synthetic-cli') }\n"
        "})\nEmit (ConvertTo-Json -InputObject $out -Compress)\n",
        [[0, ["0.5.0"]], [1, ["0.5.0"]], [0, ["noise", "0.5.0"]], [0, ["1.0.0-beta.0"]]],
    )
    assert [r["Value"] for r in actual] == ["0.5.0", None, None, "1.0.0-beta.0"]


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("valid", "known-good"),
        ("cache-absent", "cache-missing"),
        ("manifest-absent", "manifest-unreadable"),
        ("manifest-invalid", "manifest-unreadable"),
        ("lower-manifest-only", "manifest-unreadable"),
        ("skill-directory", "skill-missing"),
        ("skill-absent", "skill-missing"),
        ("manifest-mismatch", "manifest-mismatch"),
    ],
)
def test_plugin_production_reads_effective_manifest_and_capability_leaf(
    tmp_path: Path, state: str, expected: str
) -> None:
    """Execute joint-verdict wiring over independent synthetic on-disk evidence."""
    cache = tmp_path / "plugin"
    if state != "cache-absent":
        manifest = cache / ".github" / "plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True)
        contents = {"name": "powerbi-authoring", "version": "0.3.18" if state == "manifest-mismatch" else "0.3.19"}
        if state not in ("manifest-absent", "lower-manifest-only"):
            manifest.write_text("{" if state == "manifest-invalid" else json.dumps(contents), encoding="utf-8")
        # Lower-priority evidence must neither override nor rescue the effective manifest.
        lower = cache / ".claude-plugin" / "plugin.json"
        lower.parent.mkdir()
        lower.write_text(json.dumps({"name": "powerbi-authoring", "version": "9.9.9"}), encoding="utf-8")
        skill = cache / "skills" / "powerbi-report-cli" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        if state == "skill-directory":
            skill.mkdir()
        elif state != "skill-absent":
            skill.write_text("synthetic capability", encoding="utf-8")
    source = _preflight_source()
    block = source[source.index("$pluginEntries =") : source.index("$skillPlugin =")]
    actual = _ps_json(
        _PLUGIN_FUNCS,
        ". ([scriptblock]::Create($env:POLICY))\n"
        "$cfg=[pscustomobject]@{installedPlugins=@([pscustomobject]@{name='powerbi-authoring';"
        "marketplace='fabric-collection';enabled=$true;version='0.3.19';cache_path=$inputData.cache})}\n"
        "function Add-Check($Name,$Tier,$Ok,$Detail,$Hint) { $script:emissions++ }\n"
        "$script:emissions=0\n" + block + "\n"
        "Emit (@{Kind=$pv.Kind;Emissions=$script:emissions} | ConvertTo-Json -Compress)\n",
        {"cache": str(cache)},
    )
    assert actual == {"Kind": expected, "Emissions": 1}


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_plugin_upstream_fetch_ambiguity_and_failure_are_visible_unknown() -> None:
    """Run the real catalog consumer, including its catch and cardinality check."""
    rows = [
        ({"plugins": [{"name": "powerbi-authoring", "version": "0.3.20"}]}, "behind"),
        ({"plugins": [{"name": "powerbi-authoring", "version": "0.3.19"}]}, "current"),
        ({"plugins": [{"name": "powerbi-authoring", "version": "0.3.18"}]}, "ahead"),
        ({"plugins": []}, "unknown"),
        ({"plugins": [{"name": "other", "version": "0.3.20"}]}, "unknown"),
        ({"plugins": [{"name": "powerbi-authoring", "version": "0.3.20"}] * 2}, "unknown"),
        ({"plugins": [{"name": "powerbi-authoring", "version": "0.3.20-beta.0"}]}, "unknown"),
        ({"plugins": [{"name": "powerbi-authoring"}]}, "unknown"),
        ("{", "unknown"),
        (None, "unknown"),
    ]
    source = _preflight_source()
    block = source[
        source.index("    $latestPlugin = $null") : source.index("    # The deterministic engine is an unpacked")
    ]
    actual = _ps_json(
        _VERSION_FUNCS + ",Get-UpstreamVerdict",
        ". ([scriptblock]::Create($env:POLICY))\n"
        "function Invoke-WebRequest { param($Uri)\n"
        " if ($script:content -eq 'FETCH-FAIL') { throw 'synthetic unavailable' }\n"
        " if ($Uri -ne $pluginPolicy.upstreamUrl) { throw 'wrong URL' }\n"
        " [pscustomobject]@{Content=$script:content}\n"
        "}\n"
        "function Add-Check($Name,$Tier,$Ok,$Detail,$Hint) { $script:emissions++ }\n"
        "$plugin=[pscustomobject]@{version='0.3.19'}\n"
        "$out=@(foreach ($r in $inputData) {\n"
        " $script:content=$r; $script:emissions=0\n" + block + "\n"
        " [pscustomobject]@{Kind=$uv.Kind;Emissions=$script:emissions;Tier=$uv.Tier;Hint=$uv.Hint}\n"
        "})\nEmit (ConvertTo-Json -InputObject $out -Compress)\n",
        [
            "FETCH-FAIL" if value is None else value if isinstance(value, str) else json.dumps(value)
            for value, _ in rows
        ],
    )
    for row, verdict in zip(rows, actual, strict=True):
        assert (verdict["Kind"], verdict["Emissions"], verdict["Tier"]) == (row[1], 1, "optional"), row
        if row[1] != "behind":
            assert verdict["Hint"] == ""


def _desktop_pin_verdict(*, configured: bool, valid: bool) -> dict:
    raw = _run_ps(
        "Get-DesktopPinVerdict",
        "$v = Get-DesktopPinVerdict -Configured ([bool]::Parse($env:D_CONFIGURED)) "
        "-Valid ([bool]::Parse($env:D_VALID))\n"
        "Emit ($v | ConvertTo-Json -Compress)\n",
        {"D_CONFIGURED": str(configured), "D_VALID": str(valid)},
    )
    return json.loads(_emitted(raw))


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_the_desktop_pin_is_never_a_blocker() -> None:
    """Execute `Get-DesktopPinVerdict` for all three states.

    Launches look up the installed Desktop and ignore a pin whose file is missing, so unset and valid
    are OK and a dead pin is only a WARN that says it is ignored. The check also carries no doctor id.
    """
    unset = _desktop_pin_verdict(configured=False, valid=False)
    valid = _desktop_pin_verdict(configured=True, valid=True)
    dead = _desktop_pin_verdict(configured=True, valid=False)

    assert (unset["Tier"], unset["Ok"]) == ("recommended", True)
    assert unset["Detail"] == "not set; the installed Desktop is looked up at each launch"
    assert (valid["Tier"], valid["Ok"]) == ("recommended", True)
    assert (dead["Tier"], dead["Ok"]) == ("recommended", False)
    assert dead["Detail"] == "ignored; the installed Desktop is used"
    assert "Unset PBI_DESKTOP_PATH" in dead["Hint"]
    assert (
        f"Add-Check '{DESKTOP_PIN_CHECK}' $pinVerdict.Tier $pinVerdict.Ok $pinVerdict.Detail $pinVerdict.Hint\n"
        in _preflight_source()
    ), "the pin check must not carry a doctor id"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_desktop_options_are_set_only_where_exactly_one_known_entry_is_found(tmp_path: Path) -> None:
    """Each known value moves to its target; anything unexpected leaves that entry alone and warns."""
    nq, pl = "DisableNativeDbQueries", "GlobalPrivacyLevel"
    wanted = "[ordered]@{ DisableNativeDbQueries = 'l1', 'l0'; GlobalPrivacyLevel = 'l0', 'l1', 'l2' }"

    def settings(*entries: tuple[str, str] | str) -> bytes:
        body = "".join(e if isinstance(e, str) else f'<Entry Type="{e[0]}" Value="{e[1]}" />' for e in entries)
        return f'\ufeff<?xml version="1.0"?><UISettingsConfig><Entries>{body}</Entries></UISettingsConfig>'.encode()

    others = {"[Content_Types].xml": b"<Types/>", "Credentials/Credentials.bin": bytes(range(256)) * 9}
    reversed_nq = f'<Entry Value="l0" Type="{nq}" />'
    cases = {  # name: (entries, outcome per type, entries after; None = file unchanged)
        "kept": ([(nq, "l1"), (pl, "l0")], ["kept", "kept"], None),
        "both": ([(nq, "l0"), (pl, "l2")], ["set", "set"], [(nq, "l1"), (pl, "l0")]),
        "privacy-missing": ([(nq, "l0")], ["set", None], [(nq, "l1")]),
        "duplicate": ([(nq, "l0"), (nq, "l0"), (pl, "l1")], [None, "set"], [(nq, "l0"), (nq, "l0"), (pl, "l0")]),
        "other-shape": ([(nq, "l0"), reversed_nq, (pl, "l0")], [None, "kept"], None),
        "unknown": ([(nq, "l1"), (pl, "l7")], ["kept", None], None),
        "no-settings": (None, [None, None], None),
        "torn": ([(nq, "l0"), (pl, "l2")], [None, None], None),  # the temp copy differs after the copy
        "race": ([(nq, "l0"), (pl, "l2")], [None, None], None),  # Desktop rewrites the zip after the copy
        "garbled": ([(nq, "l0"), (pl, "l2")], [None, None], None),  # the temp copy is not a zip: the write fails
        "held": ([(nq, "l0"), (pl, "l2")], ["set", "set"], [(nq, "l1"), (pl, "l0")]),  # held at the first replace
        # Desktop writes during the retry wait; Linux renames past the hold, so no wait happens there.
        "held-write": (
            [(nq, "l0"), (pl, "l2")],
            *([[None, None], None] if os.name == "nt" else [["set", "set"], [(nq, "l1"), (pl, "l0")]]),
        ),
    }
    for name, (entries, _, _) in cases.items():
        with zipfile.ZipFile(tmp_path / name, "w") as archive:
            if entries is not None:
                archive.writestr("UserInterface/Settings.xml", settings(*entries))
            for other, data in others.items():
                archive.writestr(other, data)
    with zipfile.ZipFile(tmp_path / "concurrent", "w") as archive:
        archive.writestr("UserInterface/Settings.xml", settings((nq, "l0"), (pl, "l2")))
        archive.writestr("Credentials/Credentials.bin", b"written by Desktop meanwhile")
    (tmp_path / "broken").write_bytes(b"not a zip")
    names = [*cases, "broken", "absent"]
    before = {name: (tmp_path / name).read_bytes() for name in [*names, "concurrent"] if (tmp_path / name).exists()}
    actual = _ps_json(
        "Read-ZipEntries,Set-DesktopSettings",
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        "function Copy-Item {\n"
        "    Microsoft.PowerShell.Management\\Copy-Item @args\n"
        "    $concurrent = [IO.File]::ReadAllBytes((Join-Path (Split-Path $args[1]) 'concurrent'))\n"
        "    $target = @{ race = $args[1]; torn = $args[3]; garbled = $args[3] }[(Split-Path -Leaf $args[1])]\n"
        "    if ($target -like '*garbled*') { $concurrent = [byte[]](1, 2, 3) }\n"
        "    if ($target) { [IO.File]::WriteAllBytes($target, $concurrent) }\n"
        "    if ((Split-Path -Leaf $args[1]) -like 'held*') { $global:held = [IO.File]::Open($args[1], 'Open', 'Read', 'Read'); $global:zip = $args[1] }\n"
        "}\n"
        "function Start-Sleep {  # the scanner lets go of 'held*'\n"
        "    if ($global:held) { $global:held.Dispose(); $global:held = $null } else { Microsoft.PowerShell.Utility\\Start-Sleep @args }\n"
        "    if ($global:zip -like '*held-write') { [IO.File]::WriteAllBytes($global:zip, [IO.File]::ReadAllBytes((Join-Path (Split-Path $global:zip) 'concurrent'))); $global:zip = $null }\n"
        "}\n"
        f"$out = @($inputData | ForEach-Object {{ Set-DesktopSettings $_ ({wanted}) }})\n"
        "Emit (ConvertTo-Json -Compress -InputObject $out)\n",
        [str(tmp_path / name) for name in names],
    )

    assert [[row[nq], row[pl]] for row in actual] == [outcome for _, outcome, _ in cases.values()] + [[None, None]] * 2
    for name, (_, _, after) in cases.items():
        if after is None:
            assert (tmp_path / name).read_bytes() == before["concurrent" if name in ("race", "held-write") else name], (
                name
            )
            continue
        with zipfile.ZipFile(tmp_path / name) as archive:
            assert archive.namelist() == ["UserInterface/Settings.xml", *others]
            assert archive.read("UserInterface/Settings.xml") == settings(*after), name
            assert {other: archive.read(other) for other in others} == others
    assert (tmp_path / "broken").read_bytes() == before["broken"]
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(before)
    source = _preflight_source()
    store = "Set-DesktopSettings (Join-Path $HOME 'Microsoft\\Power BI Desktop Store App\\User.zip')"
    assert f"if (-not $DoctorDiagnostics) {{\n    $desktopOptions = {store} `\n        ({wanted})\n" in source
    assert "if ($desktopOptions[$row[0]] -eq 'set') { Add-Check $row[1] 'recommended' $true $row[2] }" in source
    assert "elseif ($desktopOptions[$row[0]] -ne 'kept') { Add-Check $row[1] 'recommended' $false" in source


@pytest.mark.skipif(
    os.name != "nt" or _PS is None, reason="requires Windows PowerShell/PowerShell 7 on Windows and NTFS"
)
def test_the_desktop_lookup_matches_open_desktop(tmp_path: Path) -> None:
    """Execute preflight's Desktop lookup: a valid pin, else the Store install, else the classic one.

    The same order as `open_desktop.find_desktop`; a pin whose file is missing is skipped.
    """
    source = _preflight_source()
    lookup = source[source.index("$desktop = $null") : source.index("$pinVerdict = ")]
    pin, store, program_files = tmp_path / "pin" / "PBIDesktop.exe", tmp_path / "store", tmp_path / "pf"
    classic = program_files / "Microsoft Power BI Desktop" / "bin" / "PBIDesktop.exe"
    for exe in (pin, store / "bin" / "PBIDesktop.exe", classic):
        exe.parent.mkdir(parents=True)
        exe.write_text("synthetic executable, never launched", encoding="utf-8")
    cases = [
        ({"PBI_DESKTOP_PATH": str(pin), "D_STORE": str(store)}, str(pin), "PBI_DESKTOP_PATH"),
        (
            {"PBI_DESKTOP_PATH": str(tmp_path / "dead.exe"), "D_STORE": str(store)},
            str(store / "bin" / "PBIDesktop.exe"),
            "Store install",
        ),
        ({"PBI_DESKTOP_PATH": str(pin.parent), "D_STORE": ""}, str(classic), "classic install"),
    ]
    for env, desktop, via in cases:
        raw = _run_ps(
            "Add-Check",
            # Windows resets ProgramFiles for every new process, so set it inside the child.
            "$env:ProgramFiles = $env:D_PROGRAM_FILES\n"
            "$results = New-Object System.Collections.Generic.List[object]\n"
            "function Get-AppxPackage { if ($env:D_STORE) { [pscustomobject]@{InstallLocation=$env:D_STORE} } }\n"
            + lookup
            + "\nEmit (@{desktop=$desktop; via=$desktopVia} | ConvertTo-Json -Compress)\n",
            {**env, "D_PROGRAM_FILES": str(program_files)},
        )
        assert json.loads(_emitted(raw)) == {"desktop": desktop, "via": via}, env


def _verdict(
    intended: str,
    actual: str = _TID,
    *,
    explicit: bool = False,
    az_present: bool = True,
    declared_as: str = "",
) -> dict:
    raw = _run_ps(
        "Get-TenantVerdict,Remove-SurroundingQuotes,Test-TenantIdShape",
        "$v = Get-TenantVerdict -IntendedTenant $env:T_INTENDED -ActualTenant $env:T_ACTUAL "
        "-IntentIsExplicit ([bool]::Parse($env:T_EXPLICIT)) -AzPresent ([bool]::Parse($env:T_AZ)) -Scope '' "
        "-DeclaredAs $env:T_DECLARED\n"
        "Emit ($v | ConvertTo-Json -Compress)\n",
        {
            "T_INTENDED": intended,
            "T_ACTUAL": actual,
            "T_EXPLICIT": str(explicit),
            "T_AZ": str(az_present),
            "T_DECLARED": declared_as,
        },
    )
    return json.loads(_emitted(raw))


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_a_matching_tenant_passes_and_a_mismatched_one_does_not() -> None:
    """The verdict line, executed in both directions.

    This is the test the mutation sweep was missing: with it, `$tenantOk = $true` (the check can
    never fire) fails on the mismatch case, and `$tenantOk = ($ActualTenant -ne $IntendedTenant)`
    (fires on every correct machine) fails on the match case. Neither was detectable before, because
    the verdict was asserted by matching the source string that contains it.
    """
    match = _verdict(_TID, _TID)
    assert (match["Kind"], match["Ok"], match["Tier"]) == ("match", True, "optional")
    assert _TID in match["Detail"]

    mismatch = _verdict(_OTHER_TID, _TID, explicit=True)
    assert (mismatch["Kind"], mismatch["Ok"]) == ("mismatch", False)
    assert "WRONG TENANT" in mismatch["Detail"]
    assert _OTHER_TID in mismatch["Detail"] and _TID in mismatch["Detail"], (
        "both tenants must be named, or the operator cannot tell which end is wrong"
    )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "declared"),
    [
        ("double-quoted, as dotenv convention teaches", f'"{_TID}"'),
        ("single-quoted", f"'{_TID}'"),
        ("padded with whitespace", f"  {_TID}  "),
        ("quoted AND padded", f'  "{_TID}"  '),
        ("uppercased, as the Entra portal shows it", _TID.upper()),
    ],
)
def test_a_correct_tenant_spelled_differently_is_still_correct(label: str, declared: str) -> None:
    """Be liberal in what you accept; be strict only about what you compare.

    Measured 2026-08-13 on the version this replaces: `FABRIC_TENANT_ID="72f988bf-..."` naming the
    CORRECT tenant produced `[MISS] WRONG TENANT ... intended "72f988bf-..."` and exit 1 on a fully
    configured machine - a hard blocker, in front of a customer, caused by a pair of quotes that
    every dotenv consumer strips. The casing case is here for the same reason: the portal and the
    `tid` claim disagree on it, and PowerShell's `-eq` is case-insensitive - a well-meaning "fix" to
    `-ceq` would reintroduce exactly this class of false blocker.
    """
    verdict = _verdict(declared, _TID)
    assert verdict["Ok"] is True, f"{label} must still match: {verdict['Detail']}"
    assert verdict["Tier"] == "optional"
    assert '"' not in verdict["Detail"] and "'" not in verdict["Detail"], (
        "the normalized id, not the raw spelling, belongs in the output"
    )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_the_verdict_tiers_follow_where_the_intent_came_from() -> None:
    """Blocking follows an in-run declaration; persisted configuration warns (#124 follow-up).

    `-Tenant <id>` says "this run points at that tenant" - a token for another one is a blocker.
    `FABRIC_TENANT_ID` in `.env` is a standing preference that outlives the deploy it was set for,
    and a parse-only estate run (steps 1-6 never call Fabric) must not exit 1 because of it.
    """
    assert _verdict(_OTHER_TID, _TID, explicit=True)["Tier"] == "critical"
    ambient = _verdict(_OTHER_TID, _TID, explicit=False)
    assert ambient["Tier"] == "recommended", "persisted configuration must warn, not block"
    assert re.search(r"(?i)warning only|-Tenant", ambient["Detail"]), (
        "a warning-only mismatch must say so, or it reads as an ordinary WARN"
    )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    "declared",
    [
        "contoso.onmicrosoft.com",  # a real default domain, but for a tenant this machine cannot see
        "contoso.com",  # a VANITY domain - never the default domain, so never resolvable
        "<your-tenant-id>",  # copied out of a .env.example and never filled in
        "72f988bf86f141af91ab2d7cd011db47",  # a GUID with the hyphens lost
        "not-a-guid",
    ],
)
def test_an_uncomparable_tenant_id_never_blocks(declared: str) -> None:
    """A `tid` is always a GUID, so anything else is "cannot compare", never "wrong tenant".

    Comparing a domain name or a placeholder against a GUID answers WRONG TENANT and exits 1 - the
    same false blocker as the quoting bug, arriving by a different route. Note the caller RESOLVES a
    default domain before it gets here (`Resolve-TenantIdFromDomain`); what reaches this function is
    the residue that resolution could not turn into a GUID, and for that "cannot compare" is honest.
    """
    verdict = _verdict(declared, _TID)
    assert (verdict["Kind"], verdict["Ok"], verdict["Tier"]) == ("malformed", False, "optional")
    assert declared in verdict["Detail"], "name the value that could not be compared"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "kwargs", "expected_kind"),
    [
        ("nothing declared", {"intended": "", "actual": _TID}, "no-intent"),
        ("az not installed", {"intended": _TID, "actual": "", "az_present": False}, "no-az"),
        ("declared, az present, no token", {"intended": _TID, "actual": ""}, "no-token"),
        ("declared as an unresolvable name", {"intended": "contoso.com", "actual": _TID}, "malformed"),
    ],
)
def test_every_reason_the_check_could_not_run_is_advisory(label: str, kwargs: dict, expected_kind: str) -> None:
    """ "Could not run" is not evidence of a problem, and must never spend exit 1.

    Each still reports a line, though: a check that renders as nothing reads as a check that passed,
    which is the false-green shape this whole script exists to prevent.
    """
    verdict = _verdict(**kwargs)
    assert verdict["Kind"] == expected_kind, label
    assert verdict["Ok"] is False, f"{label}: an unrun check is not a pass"
    assert verdict["Tier"] != "critical", f"{label}: must not block"
    assert verdict["Detail"], f"{label}: must still say something"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "kwargs"),
    [
        ("unresolvable spelling", {"intended": "contoso.com", "actual": _TID}),
        ("az not installed", {"intended": _TID, "actual": "", "az_present": False}),
        ("no token could be minted", {"intended": _TID, "actual": ""}),
    ],
)
def test_a_declared_tenant_that_could_not_be_verified_is_not_filed_under_optional(label: str, kwargs: dict) -> None:
    """A check the operator ASKED FOR that did not run is a blank space, not a pass.

    Measured: `preflight.ps1 -Tenant contoso.onmicrosoft.com` printed its one line under
    `== OPTIONAL ==`, beneath a green "Ready to migrate" - i.e. an explicit, blocking-channel
    declaration of intent bought exactly zero verification and said so in the tier nobody reads.
    Provenance decides how loud that is, exactly as it does for a mismatch: `-Tenant` is a statement
    about THIS run, `.env` is a standing preference. The generalisation past the reviewed case
    (`malformed`) is deliberate - "az is missing" and "no token" leave a declared intent just as
    unverified as an unresolvable name does.
    """
    ambient = _verdict(**kwargs, explicit=False)
    explicit = _verdict(**kwargs, explicit=True)
    assert ambient["Tier"] == "optional", f"{label}: configured intent stays optional"
    assert explicit["Tier"] == "recommended", f"{label}: declared intent must be visible"
    assert explicit["Tier"] != "critical", f"{label}: could-not-verify is still not a blocker"
    assert "NOT VERIFIED" in explicit["Summary"], f"{label}: the closing line must say it was not verified"
    assert ambient["Summary"] == "", f"{label}: a standing preference must not shout on every run"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "kwargs", "expect_summary"),
    [
        ("a match says nothing", {"intended": _TID, "actual": _TID}, False),
        ("nothing declared says nothing", {"intended": "", "actual": _TID}, False),
        ("a mismatch always speaks", {"intended": _OTHER_TID, "actual": _TID}, True),
        ("an explicit mismatch speaks", {"intended": _OTHER_TID, "actual": _TID, "explicit": True}, True),
    ],
)
def test_the_summary_speaks_only_when_it_has_something_to_say(label: str, kwargs: dict, expect_summary: bool) -> None:
    """The closing line is the last thing an operator reads; it must stay quiet on the happy path.

    A mismatch names the tenant whatever its provenance - a WARN that scrolled off the top is the
    exact failure mode this exists for - while a match, and a run with nothing declared, add nothing.
    """
    verdict = _verdict(**kwargs)
    assert bool(verdict["Summary"]) is expect_summary, f"{label}: Summary={verdict['Summary']!r}"
    if expect_summary:
        assert _OTHER_TID in verdict["Summary"] and _TID in verdict["Summary"], (
            "both ends must be named, or the summary cannot be acted on without scrolling back"
        )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_a_resolved_domain_is_compared_but_still_reported_the_way_it_was_written() -> None:
    """The operator typed a domain; the verdict must be about the GUID yet legible to them.

    Without `DeclaredAs`, a resolved domain produces a message naming two GUIDs the operator never
    typed, and no way to connect either to what they wrote.
    """
    resolved = _verdict(_OTHER_TID, _TID, explicit=True, declared_as="contoso.onmicrosoft.com")
    assert resolved["Kind"] == "mismatch" and resolved["Tier"] == "critical"
    assert "declared as contoso.onmicrosoft.com" in resolved["Detail"]
    assert "declared as contoso.onmicrosoft.com" in resolved["Summary"]
    # When nothing was translated, the same string twice is noise.
    plain = _verdict(_TID, _TID, declared_as=_TID)
    assert "declared as" not in plain["Detail"], "only a RESOLVED spelling is worth repeating"


def _resolve_intent(flag: str = "", env: str = "", dotenv: str = "") -> dict:
    raw = _run_ps(
        "Resolve-IntendedTenant,Remove-SurroundingQuotes",
        "$i = Resolve-IntendedTenant $env:T_FLAG $env:T_ENV $env:T_DOTENV\nEmit ($i | ConvertTo-Json -Compress)\n",
        {"T_FLAG": flag, "T_ENV": env, "T_DOTENV": dotenv},
    )
    return json.loads(_emitted(raw))


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "channels", "expected", "expected_explicit"),
    [
        ("the flag wins over both", {"flag": _TID, "env": _OTHER_TID, "dotenv": _OTHER_TID}, _TID, True),
        ("the exported variable beats .env", {"env": _TID, "dotenv": _OTHER_TID}, _TID, False),
        (".env is the last resort", {"dotenv": _TID}, _TID, False),
        ("nothing declared", {}, "", False),
        # Every channel is normalized, not just the one with a reader function of its own.
        ("a quoted flag", {"flag": f'"{_TID}"'}, _TID, True),
        ("a quoted exported variable", {"env": f'"{_TID}"'}, _TID, False),
        ("a padded flag", {"flag": f"  {_TID} "}, _TID, True),
        # An empty higher channel must not shadow a populated lower one, and must not claim intent.
        ("an empty flag falls through", {"flag": "", "env": _TID}, _TID, False),
        ("a whitespace-only flag falls through", {"flag": "   ", "env": _TID}, _TID, False),
    ],
)
def test_the_three_channels_resolve_in_order_and_are_all_normalized(
    label: str, channels: dict, expected: str, expected_explicit: bool
) -> None:
    """Precedence AND normalization, executed - the pipeline they share was previously only grepped.

    Two mutations survived a sweep here: dropping the normalization step, and inverting the
    precedence. The first is not cosmetic - a quoted `$env:FABRIC_TENANT_ID` then fails the GUID
    guard and degrades to "no Fabric token could be minted", the quoting bug re-entering through the
    one channel `Get-DotEnvValue` does not cover. The second silently makes a persisted `.env` beat
    an in-run `-Tenant`, which also flips the tier from critical to recommended.
    """
    intent = _resolve_intent(**channels)
    assert intent["Tenant"] == expected, label
    assert intent["IsExplicit"] is expected_explicit, f"{label}: only -Tenant declares intent for this run"


def _resolve_domain(domain: str, az_stdout: str) -> str:
    # `az` is shadowed by a FUNCTION here: PowerShell resolves functions before executables, so the
    # resolver runs against canned JSON with no CLI, no network and no credentials involved.
    raw = _run_ps(
        "Resolve-TenantIdFromDomain,Test-TenantIdShape",
        "function az { $env:T_AZOUT }\n$r = Resolve-TenantIdFromDomain $env:T_DOMAIN\nEmit $r\n",
        {"T_DOMAIN": domain, "T_AZOUT": az_stdout},
    )
    return _emitted(raw)


_AZ_ACCOUNTS = json.dumps(
    [
        {"id": "sub-1", "tenantId": _OTHER_TID, "tenantDefaultDomain": "other.onmicrosoft.com"},
        {"id": "sub-2", "tenantId": _TID, "tenantDefaultDomain": "contoso.onmicrosoft.com"},
    ]
)


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "domain", "az_stdout", "expected"),
    [
        ("the default domain resolves to its tenant", "contoso.onmicrosoft.com", _AZ_ACCOUNTS, _TID),
        ("DNS names are case-insensitive", "CONTOSO.OnMicrosoft.COM", _AZ_ACCOUNTS, _TID),
        ("the right row is chosen, not the first", "other.onmicrosoft.com", _AZ_ACCOUNTS, _OTHER_TID),
        ("a vanity domain is not the default domain", "contoso.com", _AZ_ACCOUNTS, ""),
        ("a tenant never signed in to", "fabrikam.onmicrosoft.com", _AZ_ACCOUNTS, ""),
        ("az said nothing (not logged in)", "contoso.onmicrosoft.com", "", ""),
        ("az said something that is not JSON", "contoso.onmicrosoft.com", "ERROR: please run az login", ""),
        ("no domain to resolve", "", _AZ_ACCOUNTS, ""),
    ],
)
def test_a_declared_domain_is_resolved_rather_than_given_up_on(
    label: str, domain: str, az_stdout: str, expected: str
) -> None:
    """ "Cannot compare" was a choice, not a necessity: the CLI already holds the mapping.

    `contoso.onmicrosoft.com` is accepted by `az --tenant` and by `deploy_estate.py --tenant`, so an
    operator has every reason to use it here too - and before this, that spelling bought zero
    verification. `az account list --all` returns `tenantDefaultDomain` beside `tenantId`, so the
    honest answer is available for the asking.

    The failure rows matter just as much: resolution is best-effort, and every way it can fail must
    return "" (fall back to "cannot compare") rather than throw or guess. A vanity domain is the
    common one - it is not the DEFAULT domain and will never appear in that mapping.
    """
    assert _resolve_domain(domain, az_stdout) == expected, label


def _dotenv(key: str) -> str:
    raw = _run_ps(
        "Get-DotEnvValue,ConvertFrom-DotEnvValue,Remove-SurroundingQuotes",
        "Emit (Get-DotEnvValue $env:T_KEY $env:T_PATH)\n",
        {"T_KEY": key, "T_PATH": str(_FIXTURE_ENV)},
    )
    return _emitted(raw)


# The spellings `.env` promises to accept, and the ONE table both readers of that file are pinned to
# (see the two tests below). Written down once on purpose: when the PowerShell and Python readers each
# carried their own idea of a `.env` value, they diverged silently and preflight blessed an id the
# deployer then mangled.
_DOTENV_SPELLINGS = [
    ("PLAIN", _TID),
    ("DOUBLE_QUOTED", _TID),
    ("SINGLE_QUOTED", _TID),
    ("PADDED", _TID),
    ("QUOTED_AND_PADDED", _TID),
    # An inline note next to a GUID nobody recognizes by sight is the natural thing to write.
    ("COMMENTED", _TID),
    ("COMMENTED_TIGHT", _TID),
    ("QUOTED_AND_COMMENTED", _TID),
    # ...but inside quotes a '#' is DATA, and one with no whitespace in front of it is part of
    # the value. Over-stripping corrupts a declaration just as quietly as not stripping at all.
    ("HASH_INSIDE_QUOTES", "ab #cd"),
    ("HASH_IS_DATA", "abc#def"),
    # The closer is the first quote that actually ENDS the value: here the `#` right after it
    # opens a comment, so the value stops at `ab`...
    ("HASH_AFTER_INNER_QUOTE", "ab"),
    # ...whereas here the first inner quote is followed by more value, so the scan keeps going
    # and the '#' it passed over stays data.
    ("HASH_STILL_INSIDE", 'a #b" c'),
    ("ONLY_A_COMMENT", ""),
    # Only a MATCHED outer pair is a quoting convention. Everything else is the value.
    ("UNMATCHED_QUOTE", f'"{_TID}'),
    ("INNER_QUOTES", 'ab"cd"ef'),
    ("HAS_EQUALS", "a=b=c"),
    # The closing quote must END the value. These two stay visibly malformed rather than
    # decoding to '' or to a truncated fragment - a silent downgrade to "nothing was declared"
    # would be worse than the complaint.
    ("DOUBLE_QUOTED_TWICE", f'"{_TID}"'),
    ("QUOTE_THEN_TAIL", 'a"b'),
    # Present-but-empty and absent are both "no value" to every caller, which filters falsy;
    # the PowerShell reader still distinguishes them ('' vs $null) rather than inventing one.
    ("EMPTY", ""),
    ("ABSENT_FROM_THE_FILE", "NULL"),
]


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(("key", "expected"), _DOTENV_SPELLINGS)
def test_the_dotenv_reader_accepts_every_ordinary_spelling(key: str, expected: str) -> None:
    """`.env` is the documented home for a customer tenant id, so its parse decides the verdict.

    This is where the false blocker actually lived: the reader mirrored
    `scripts/tableau_env.py:load_env` exactly - `value.strip()`, no quote handling - and the comment
    saying so was the argument for keeping it. The two parsers agreed by being wrong in the same way.
    `load_env` is owned elsewhere and still reads values that way; nothing asks it for a Fabric key,
    so that divergence stays inert. The Python reader that is NOT inert is
    `deploy_estate.py:_dotenv_value`, pinned to this same table by the test below.
    """
    assert _dotenv(key) == expected


@pytest.mark.parametrize(("key", "expected"), _DOTENV_SPELLINGS)
def test_the_python_reader_of_the_same_file_agrees_with_preflight(key: str, expected: str) -> None:
    """One `.env`, two readers: preflight VERIFIES the workspace id, `deploy_estate.py` USES it.

    The divergence stopped being inert the moment Python started reading a Fabric key. Measured on
    `FABRIC_WORKSPACE_ID=<guid>\\t# customer landing zone`, preflight reported the workspace
    reachable while the deployer kept the comment and failed with the late `WorkspaceNotFound` that
    the preflight check exists to prevent - two of our own tools contradicting each other, using a
    value one of them had just blessed.

    Pinning both readers to ONE table is what keeps that closed: a spelling either works in both or
    fails in both, and neither can drift alone. This half runs everywhere, PowerShell or not.

    `$null` (absent) and `''` (present but empty) collapse to `""` in Python. Every caller filters on
    falsiness, so nothing is lost - the deployer asks "is a workspace declared", not "which way was
    it left out".
    """
    assert de.dotenv_value(key, _FIXTURE_ENV) == ("" if expected == "NULL" else expected)


# --- The base64url decode --------------------------------------------------------------------------

# Its own id, unrelated to the verdict tests: what matters here is only that whatever went into the
# payload comes back out byte-for-byte.
_TOKEN_TID = "11111111-2222-3333-4444-555555555555"


def _jwt(payload: dict) -> str:
    """A JWT-shaped string. Only the middle segment is ever read, so header/signature are stubs."""
    body = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode()
    return f"header.{body.rstrip('=')}.signature"


def _payload_with_stripped_padding(remainder: int) -> dict:
    """A payload whose base64url segment is `remainder` mod 4 long once its '=' padding is stripped.

    Real tokens arrive unpadded, and `FromBase64String` rejects an unpadded string, so every
    remainder has to be reconstructed correctly - 0, 2 and 3 are the three that can occur.
    """
    for size in range(64):
        payload = {"tid": _TOKEN_TID, "pad": "x" * size}
        if len(_jwt(payload).split(".")[1]) % 4 == remainder:
            return payload
    raise AssertionError(f"no payload found with segment length {remainder} mod 4")


def _payload_using_the_url_safe_alphabet() -> dict:
    """A payload whose encoding actually contains '-' and '_'.

    base64url substitutes those for '+' and '/', which `FromBase64String` rejects. Most ASCII
    payloads never produce either, so a decoder that forgets the substitution passes every casual
    test and then fails on a real token. Multi-byte UTF-8 fillers are what reliably set the high bits
    that encode to those two characters.
    """
    for filler in ("\u07ff", "\u00ff", "\uffff", "\u0080"):
        for size in range(1, 64):
            payload = {"tid": _TOKEN_TID, "pad": filler * size}
            segment = _jwt(payload).split(".")[1]
            if "-" in segment and "_" in segment:
                return payload
    raise AssertionError("no payload found that exercises the base64url alphabet")


def _decode(token: str) -> str:
    return _emitted(
        _run_ps(
            "Get-JwtTenantId", "Emit (Get-JwtTenantId $env:PREFLIGHT_TEST_TOKEN)\n", {"PREFLIGHT_TEST_TOKEN": token}
        )
    )


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("padding 0 mod 4", _payload_with_stripped_padding(0)),
        ("padding 2 mod 4", _payload_with_stripped_padding(2)),
        ("padding 3 mod 4", _payload_with_stripped_padding(3)),
        ("base64url alphabet", _payload_using_the_url_safe_alphabet()),
    ],
)
def test_the_tid_survives_every_base64url_shape(label: str, payload: dict) -> None:
    """The decoded tenant is what the whole check compares against; it must never be approximate."""
    assert _decode(_jwt(payload)) == _TOKEN_TID, label


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-jwt",
        "header..signature",
        "header.@@@@.signature",
        _jwt({"aud": "https://api.fabric.microsoft.com"}),  # a real token shape, minus the tid claim
    ],
)
def test_an_undecodable_token_yields_nothing_rather_than_a_wrong_answer(token: str) -> None:
    """No tid must read as "cannot verify", never as a tenant.

    An exception here would abort the check, and a garbage value would compare unequal to the
    intended tenant and raise a WRONG TENANT alarm on a perfectly good machine. Both are worse than
    the advisory WARN the script emits for an absent tid.
    """
    assert _decode(token) == "NULL"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_doctor_summary_is_blockers_only_with_one_shared_aggregate() -> None:
    """All critical failures retain order; recommended is count-only and manual/optional stay out."""
    actual = _ps_json(
        "Add-Check,Get-PreflightSummary",
        "$results=New-Object System.Collections.Generic.List[object]\n"
        "foreach ($r in $inputData) {\n"
        " Add-Check 'PRIVATE_NAME_CANARY' $r[0] $r[1] 'PRIVATE_DETAIL_CANARY' 'PRIVATE_HINT_CANARY' "
        "-DoctorId $r[2] -DoctorReason $r[3] -DoctorRemedy $r[4]\n"
        "}\nEmit (Get-PreflightSummary $results | ConvertTo-Json -Depth 4 -Compress)\n",
        [
            ["critical", True, "passing", "private", "private"],
            ["recommended", False, "warning", "private", "private"],
            ["optional", False, "optional", "private", "private"],
            ["optional", True, "manual", "private", "private"],
            ["critical", False, "python_lxml", "import_failed", "sync_python_dependencies"],
            ["CRITICAL", False, "python_jsonschema", "import_failed", "sync_python_dependencies"],
        ],
    )
    assert actual == {
        "critical_missing": 2,
        "recommended_warnings": 1,
        "blockers": [
            {"id": "python_lxml", "source": None, "reason": "import_failed", "remedy": "sync_python_dependencies"},
            {
                "id": "python_jsonschema",
                "source": None,
                "reason": "import_failed",
                "remedy": "sync_python_dependencies",
            },
        ],
    }, "all critical blockers, count equality and owner order must survive projection"
    source = _preflight_source()
    assert source.count("$summary = Get-PreflightSummary $results") == 1
    render = source[source.index("# --- Render ---") :]
    assert "$criticalMissing++" not in render and "$recommendedWarnings++" not in render
    assert "$criticalMissing = $summary.critical_missing" in source
    assert "$recommendedWarnings = $summary.recommended_warnings" in source


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_doctor_merged_version_and_plugin_critical_reasons_are_projected() -> None:
    """Execute all merged critical decision kinds through their production Add-Check wiring."""
    source = _preflight_source()
    cli_emission = source[source.index("    $doctorCliId =") : source.index("# --- PBIR")].rsplit("\n}", 1)[0]
    plugin_emission = source[
        source.index("Add-Check 'plugin: powerbi-authoring@fabric-collection'") : source.index("$skillPlugin =")
    ]
    kinds = [
        ("missing", {"absent": True}),
        ("disabled", {"enabled": False}),
        ("cache-missing", {"cache": False}),
        ("manifest-unreadable", {"manifest": False}),
        ("unreadable", {"version": "garbage"}),
        ("prerelease", {"version": "0.3.19-beta.0"}),
        ("manifest-mismatch", {"manifest_version": "0.3.18"}),
        ("below-floor", {"version": "0.3.11"}),
        ("skill-missing", {"skill": False}),
    ]
    actual = _ps_json(
        _PLUGIN_FUNCS + ",Add-Check,Get-PreflightSummary",
        ". ([scriptblock]::Create($env:POLICY))\n"
        "$results=New-Object System.Collections.Generic.List[object]\n"
        "$cliName='powerbi-report-author'\n"
        "foreach ($version in @('noise','0.5.0-beta.0','0.3.0')) {\n"
        " $v=Get-VersionFloorVerdict $version '0.4.0' '0.5.0' 'PRIVATE_HINT_CANARY'\n"
        + cli_emission
        + "\n}\nforeach ($r in $inputData) {\n"
        " $entry=[pscustomobject]@{name='powerbi-authoring';marketplace='fabric-collection';"
        "enabled=$true;version='0.3.19'}\n"
        " if ($r.PSObject.Properties.Name -contains 'enabled') { $entry.enabled=$r.enabled }\n"
        " if ($r.version) { $entry.version=$r.version }\n"
        " $entries=@($entry); if ($r.absent) { $entries=@() }\n"
        " $manifest=[pscustomobject]@{name='powerbi-authoring';version=$entry.version}\n"
        " if ($r.manifest_version) { $manifest.version=$r.manifest_version }\n"
        " if ($r.PSObject.Properties.Name -contains 'manifest' -and -not $r.manifest) { $manifest=$null }\n"
        " $cache=-not ($r.PSObject.Properties.Name -contains 'cache' -and -not $r.cache)\n"
        " $skill=-not ($r.PSObject.Properties.Name -contains 'skill' -and -not $r.skill)\n"
        " $pv=Get-PluginVerdict $entries $cache $manifest $skill $pluginPolicy\n"
        + plugin_emission
        + "\n}\nEmit (Get-PreflightSummary $results | ConvertTo-Json -Depth 4 -Compress)\n",
        [overrides for _, overrides in kinds],
    )
    assert actual["critical_missing"] == len(actual["blockers"]) == 12
    assert [(row["id"], row["reason"], row["remedy"], row["source"]) for row in actual["blockers"]] == [
        *[
            ("report_author_version", kind, "inspect_cli_release", None)
            for kind in ("unreadable", "prerelease", "below-floor")
        ],
        *[("authoring_plugin", kind, "repair_authoring_plugin_between_sessions", None) for kind, _ in kinds],
    ], "every merged CLI/plugin critical reason needs its exact safe owner code/remedy"


def _preflight_host_cache_observation(sidecar: Path) -> str:
    """An assessable directory may be empty or contain only the exact selected file."""
    selected = sidecar / "ModuleAnalysisCache"
    try:
        entries = list(sidecar.iterdir())
    except OSError as exc:
        raise AssertionError("actual-child unexpected sidecar entry must fail") from exc
    assert all(path == selected and path.is_file() and not path.is_symlink() for path in entries), (
        "actual-child unexpected sidecar entry must fail"
    )
    return "OBSERVED" if entries else "NOT_OBSERVED"


def _actual_child_timeout_report(exc: subprocess.TimeoutExpired, trace: Path, spawned_ms: int) -> str:
    """Issue #791: say where a timed-out actual child spent its budget (the budget itself is unchanged)."""
    raised_ms = time.time_ns() // 1_000_000
    try:
        rows = trace.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        rows = []
    events = []
    for row in rows:
        stamp, _, event = row.partition(" ")
        events.append(f"  +{(int(stamp) - spawned_ms) / 1000:7.2f}s {event}" if stamp.isdigit() else f"  ? {row}")

    def partial(value: str | bytes | None) -> str:
        text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value or ""
        return repr(text[-4000:])

    return "\n".join(
        [
            f"actual preflight child exceeded its {exc.timeout}s budget; "
            f"TimeoutExpired raised +{(raised_ms - spawned_ms) / 1000:.2f}s after spawn",
            "child trace (seconds after spawn: launcher start, every stub launch, every mocked "
            "Test-Path/Get-AppxPackage/Get-OdbcDriver call with its calling script:line, launcher return):",
            *(events or ["  <empty: the launcher never reached its first statement>"]),
            f"partial stdout: {partial(exc.stdout)}",
            f"partial stderr: {partial(exc.stderr)}",
        ]
    )


def _timeout_after_partial_trace(command: list[str], env: dict, root: Path) -> None:
    """Calibrate the #791 report: a launcher-style row, a row from the real generated stub, then bytes
    cut mid-write by a kill; never a real 60 s child."""
    trace = Path(env["CHILD_TRACE"])
    trace.write_text(f"{time.time_ns() // 1_000_000} launcher start\n", encoding="utf-8")
    # check_call goes through Popen, which the boundary test's subprocess.run patch leaves real.
    stub = [sys.executable, "-B", str(root / "commands" / "stub.py"), "python", "--version"]
    subprocess.check_call(stub, env=env, stdout=subprocess.DEVNULL)
    with trace.open("ab") as handle:
        handle.write(b"\xff\xfe")
    raise subprocess.TimeoutExpired(command, 60, output="partial-out", stderr="partial-err")


def _synthetic_preflight_child(
    tmp_path: Path,
    mode: str,
    *,
    diagnostics: bool,
    workspace_mcp: bool = False,
) -> tuple:
    """Full script, synthetic profile/toolkit, command stubs only; not a real-host cache claim."""
    # Keep this one fixture's setup, invocation and monitored snapshot together.
    # pylint: disable=too-many-locals
    root = tmp_path / ("doctor" if diagnostics else "direct")
    scripts, profile, commands = root / "scripts", root / "PRIVATE_PROFILE_PATH_CANARY", root / "commands"
    for path in (scripts, profile, commands, root / "scratch", root / "azure"):
        path.mkdir(parents=True)
    sidecar = tmp_path / ("doctor-host-cache" if diagnostics else "direct-host-cache")
    sidecar.mkdir()
    # Outside the monitored root and the sidecar, so neither tree assertion sees it.
    trace = tmp_path / f"{root.name}-trace.log"
    shutil.copyfile(PREFLIGHT, scripts / "preflight.ps1")
    (root / ".env").write_text("", encoding="utf-8")
    log = root / "commands.jsonl"
    log.write_text("", encoding="utf-8")
    copilot, cache = profile / "copilot", profile / "authoring"
    for path in (copilot, cache / ".github" / "plugin", cache / "skills" / "powerbi-report-cli"):
        path.mkdir(parents=True)
    (cache / ".github" / "plugin" / "plugin.json").write_text(
        json.dumps({"name": "powerbi-authoring", "version": "0.3.19"}), encoding="utf-8"
    )
    (cache / "skills" / "powerbi-report-cli" / "SKILL.md").write_text("synthetic", encoding="utf-8")
    (copilot / "config.json").write_text(
        json.dumps(
            {
                "installedPlugins": [
                    {
                        "name": "powerbi-authoring",
                        "marketplace": "fabric-collection",
                        "enabled": True,
                        "version": "0.3.19",
                        "cache_path": str(cache),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (root / ".mcp.json" if workspace_mcp else copilot / "mcp-config.json").write_text(
        json.dumps({"mcpServers": {"powerbi-modeling-mcp": {}}}), encoding="utf-8"
    )
    desktop = root / "desktop" / "bin" / "PBIDesktop.exe"
    desktop.parent.mkdir(parents=True)
    if mode != "blocked":
        desktop.write_text("synthetic executable, never launched", encoding="utf-8")
    for parent in (root / ".github" / "skills", profile / "skills"):
        leaf = parent / "synthetic_bundle" / "SKILL.md"
        leaf.parent.mkdir(parents=True)
        leaf.write_text("different" if mode == "blocked" and parent == profile / "skills" else "same", encoding="utf-8")
    (commands / "stub.py").write_text(
        "import json,os,sys,time\nfrom pathlib import Path\n"
        "tool,*args=sys.argv[1:]\nmode=os.environ['PREFLIGHT_CASE']\n"
        "with Path(os.environ['CHILD_TRACE']).open('a',encoding='utf-8') as trace: "
        "trace.write(f'{time.time_ns()//1000000} stub {json.dumps([tool,*args])}\\n')\n"
        "with Path(os.environ['STUB_LOG']).open('a',encoding='utf-8') as log: "
        "log.write(json.dumps([tool,*args])+'\\n')\n"
        "if tool=='python':\n"
        " if args==['--version']: print('Python 3.10.0' if mode=='blocked' else 'Python 3.11.9')\n"
        " elif args[0]=='-c': sys.exit(1 if mode=='blocked' and args[1] in "
        "('import lxml','import jsonschema','import pythonnet') else 0)\n"
        " elif Path(args[0]).name=='open_desktop.py' and args[1:]==['--check']:\n"
        "  if mode=='no_adomd': print('OPEN_DESKTOP: ERROR ADOMD_UNAVAILABLE PRIVATE_ADOMD_DETAIL_CANARY'); sys.exit(2)\n"
        "  print(json.dumps({'exe_source':'Store install','desktop_version':'2.157.627.0',"
        "'adomd_version':'19.0.0'}))\n"
        " elif Path(args[0]).name=='engine_source.py':\n"
        # Mirror engine_source._cli: the CLI registry is read from COPILOT_HOME, never a profile default.
        "  cfg=Path(os.environ['COPILOT_HOME'])/'config.json'\n"
        "  print(json.dumps({'present':mode!='blocked','alternatives':['PRIVATE_ENGINE_PATH_CANARY'] "
        "if mode=='blocked' else [],'version':'9.9.9','root':'PRIVATE_ENGINE_PATH_CANARY',"
        "'install_hint':'PRIVATE_HELPER_HINT_CANARY','authoring_plugin':{"
        "'host':'cli','status':'found' if cfg.is_file() else 'missing',"
        "'ok':cfg.is_file(),'detail':'PRIVATE_PLUGIN_DETAIL_CANARY','install_hint':'PRIVATE_HELPER_HINT_CANARY',"
        "'entries':json.loads(cfg.read_text())['installedPlugins'] if cfg.is_file() else []}}))\n"
        " elif Path(args[0]).name=='check_engine_receipts.py': print('PRIVATE_RECEIPT_OUTPUT_CANARY')\n"
        " elif Path(args[0]).name=='skill_plugin_source.py':\n"
        "  print(json.dumps({'status':'multiple' if mode=='multiple' else 'found',"
        "'detail':'PRIVATE_PLUGIN_DETAIL_CANARY','identity':'PRIVATE_PLUGIN_ID_CANARY',"
        "'plugin_root':'PRIVATE_PLUGIN_PATH_CANARY','skills_dir':str(Path(os.environ['USERPROFILE'])/'skills'),"
        "'shipped_skills':['synthetic_bundle','missing_bundle'] if mode=='blocked' else ['synthetic_bundle']}))\n"
        " else: sys.exit(91)\n"
        "elif tool=='node': print('v18.0.0' if mode=='blocked' else 'v20.0.0')\n"
        "elif tool=='powerbi-report-author': print(('noise\\n0.5.0' if mode=='blocked' else '0.5.0') "
        "if args==['--version'] else '{\"ok\":true}')\n"
        "elif tool=='powerbi-desktop': print('1.0.0-beta.0' if mode=='blocked' else '1.0.0')\n",
        encoding="utf-8",
    )
    for tool in (
        "python",
        "node",
        "powerbi-report-author",
        "powerbi-desktop",
        "npx",
        "dotnet",
        "az",
        "uv",
        "npm",
        "copilot",
        "git",
        "curl",
        "wget",
        "pip",
        "setx",
    ):
        if mode == "missing" and tool in {
            "python",
            "node",
            "powerbi-report-author",
            "powerbi-desktop",
            "npx",
            "dotnet",
        }:
            continue
        (commands / f"{tool}.cmd").write_text(f'@"{sys.executable}" -B "%~dp0stub.py" {tool} %*\n', encoding="utf-8")
    launcher = root / "launch.ps1"
    launcher.write_text(
        "function Add-ChildTrace([string]$What, $Site) { if ($Site) { $What += ' ' + "
        "[IO.Path]::GetFileName($Site.ScriptName) + ':' + $Site.ScriptLineNumber }\n"
        ' [IO.File]::AppendAllText($env:CHILD_TRACE,"$([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) $What`n") }\n'
        "Add-ChildTrace 'launcher start'\n"
        "$ErrorActionPreference='Stop'\n"
        "Set-Variable -Name HOME -Value $env:USERPROFILE -Force\n"
        "function Get-AppxPackage { Add-ChildTrace Get-AppxPackage $MyInvocation\n"
        " if ($env:PREFLIGHT_CASE -ne 'blocked') { "
        "[pscustomobject]@{InstallLocation=(Join-Path $env:FIXTURE_ROOT 'desktop');Version='2.157.627.0'} } }\n"
        "function Get-OdbcDriver { Add-ChildTrace Get-OdbcDriver $MyInvocation }\n"
        'function Invoke-WebRequest { [IO.File]::AppendAllText($env:STUB_LOG,\'["network","Invoke-WebRequest"]\'+"`n");'
        " [pscustomobject]@{Content='{}'} }\n"
        "function Invoke-RestMethod { [IO.File]::AppendAllText($env:STUB_LOG,"
        '\'["network","Invoke-RestMethod"]\'+"`n") }\n'
        "function Test-Path { param($Path,$LiteralPath,$PathType)\n"
        " Add-ChildTrace Test-Path $MyInvocation\n"
        " $target=if ($LiteralPath) { $LiteralPath } else { $Path }\n"
        " if ($target -eq 'C:\\Program Files\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe') { return $false }\n"
        " if (-not ([IO.Path]::GetFullPath($target)).StartsWith($env:FIXTURE_ROOT+'\\',"
        "[StringComparison]::OrdinalIgnoreCase)) { throw 'non-synthetic path' }\n"
        " Microsoft.PowerShell.Management\\Test-Path @PSBoundParameters\n}\n"
        "& (Join-Path $env:FIXTURE_ROOT 'scripts\\preflight.ps1') @args\n"
        'Add-ChildTrace "launcher return $LASTEXITCODE"\n'
        "exit $LASTEXITCODE\n",
        encoding="utf-8",
    )
    environment = {
        **{key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC") if key in os.environ},
        "PATH": str(commands),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "HOME": str(profile),
        "USERPROFILE": str(profile),
        "APPDATA": str(profile / "appdata"),
        "LOCALAPPDATA": str(profile / "localappdata"),
        "PSModuleAnalysisCachePath": str(sidecar / "ModuleAnalysisCache"),
        "COPILOT_HOME": str(profile / "missing-copilot" if mode == "blocked" else copilot),
        "AZURE_CONFIG_DIR": str(root / "azure"),
        "TEMP": str(root / "scratch"),
        "TMP": str(root / "scratch"),
        "PBI_DESKTOP_PATH": str(desktop),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "FIXTURE_ROOT": str(root),
        "PREFLIGHT_CASE": mode,
        "STUB_LOG": str(log),
        "CHILD_TRACE": str(trace),
    }
    before = {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file() and path != log
    }
    spawned_ms = time.time_ns() // 1_000_000
    try:
        child = subprocess.run(
            [
                shutil.which("powershell") or _PS,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(launcher),
                *(["-DoctorDiagnostics"] if diagnostics else []),
            ],
            env=environment,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(_actual_child_timeout_report(exc, trace, spawned_ms)) from exc
    after = {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file() and path != log
    }
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert after == before, "actual-child monitored synthetic tree must remain byte/mtime/tree unchanged"
    assert all(call[0] in {"python", "node", "powerbi-report-author", "powerbi-desktop"} for call in calls), (
        "actual-child forbidden network/updater/installer/login command must not be invoked"
    )
    assert all(call[1:] == ["--version"] for call in calls if call[0] in {"node", "powerbi-desktop"})
    assert all(call[1:] in (["--version"], ["doctor"]) for call in calls if call[0] == "powerbi-report-author")
    _preflight_host_cache_observation(sidecar)
    return child, calls


@pytest.mark.skipif(
    os.name != "nt" or _PS is None, reason="requires Windows PowerShell/PowerShell 7 on Windows and NTFS"
)
def test_preflight_accepts_repository_mcp_config(tmp_path: Path) -> None:
    """A project-level MCP config satisfies the check without a user-level copy."""
    child, _ = _synthetic_preflight_child(tmp_path, "ready", diagnostics=False, workspace_mcp=True)

    assert child.returncode == 0
    assert "[OK  ] mcp: powerbi-modeling-mcp" in child.stdout
    assert "configured in .mcp.json" in child.stdout


def test_windows_preflight_host_cache_boundary(tmp_path: Path, monkeypatch) -> None:
    """Portable predicate calibration through the owning fixture, not host/cache causality."""
    completed = []
    original_iterdir = Path.iterdir
    allowed_calls = [
        ["python", "--version"],
        ["node", "--version"],
        ["powerbi-report-author", "doctor"],
        ["powerbi-desktop", "--version"],
    ]

    def controlled_child(command: list[str], **options) -> subprocess.CompletedProcess:
        root = Path(options["cwd"])
        selected = Path(options["env"]["PSModuleAnalysisCachePath"])
        assert selected.name == "ModuleAnalysisCache"
        assert selected.parent.parent == root.parent and not selected.is_relative_to(root), (
            "host-cache transport assertion: the exact selected file must be in a sibling sidecar"
        )
        assert selected.parent.is_dir() and not any(selected.parent.iterdir()), (
            "host-cache transport assertion: every child must start with a fresh empty writable sidecar"
        )
        child = subprocess.CompletedProcess(command, 0, "CONTROL_CHILD_OK\n", "")
        completed.append(case)
        calls = allowed_calls + ([["network", "synthetic-forbidden"]] if case == "forbidden-command" else [])
        Path(options["env"]["STUB_LOG"]).write_text(
            "".join(json.dumps(call) + "\n" for call in calls), encoding="utf-8"
        )
        protected = {
            "protected-script": root / "scripts" / "ModuleAnalysisCache",
            "protected-config": root / "config" / "ModuleAnalysisCache",
            "protected-run": root / "run" / "ModuleAnalysisCache",
            "protected-profile": Path(options["env"]["USERPROFILE"]) / "ModuleAnalysisCache",
        }
        if case in protected:
            target = protected[case]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"known protected write after positive child setup")
        elif case == "exact-cache":
            selected.write_bytes(b"standalone synthetic cache calibration, never prepopulated for an actual child")
        elif case == "extra-file":
            (selected.parent / "unexpected").write_bytes(b"unexpected sidecar file")
        elif case == "empty-directory":
            (selected.parent / "unexpected-directory").mkdir()
        elif case in {"missing-root", "file-root"}:
            selected.parent.rmdir()
            if case == "file-root":
                selected.parent.write_bytes(b"unexpected replacement of the observation directory")
        elif case == "unassessable-root":

            def unreadable(path: Path) -> Iterator[Path]:
                if path == selected.parent:
                    raise PermissionError("synthetic observation root cannot be enumerated")
                return original_iterdir(path)

            monkeypatch.setattr(Path, "iterdir", unreadable)
        elif case == "timeout":
            _timeout_after_partial_trace(command, options["env"], root)
        return child

    monkeypatch.setattr(subprocess, "run", controlled_child)
    cases = [
        ("empty", None),
        ("exact-cache", None),
        *[
            ("protected-" + location, "actual-child monitored synthetic tree must remain byte/mtime/tree unchanged")
            for location in ("script", "config", "run", "profile")
        ],
        ("extra-file", "actual-child unexpected sidecar entry must fail"),
        ("empty-directory", "actual-child unexpected sidecar entry must fail"),
        ("missing-root", "actual-child unexpected sidecar entry must fail"),
        ("file-root", "actual-child unexpected sidecar entry must fail"),
        ("forbidden-command", "actual-child forbidden network/updater/installer/login command must not be invoked"),
        (
            "timeout",
            '(?s)exceeded its 60s budget.*s launcher start\n.*s stub \\["python", "--version"\\]\n'
            "  \\? \ufffd.*partial stdout: 'partial-out'\npartial stderr: 'partial-err'",
        ),
        ("unassessable-root", "actual-child unexpected sidecar entry must fail"),
    ]
    for case, assertion in cases:
        parent = tmp_path / case
        if assertion is not None:
            with pytest.raises(AssertionError, match=assertion):
                _synthetic_preflight_child(parent, "ready", diagnostics=True)
        else:
            child, calls = _synthetic_preflight_child(parent, "ready", diagnostics=True)
            assert child.returncode == 0 and child.stdout == "CONTROL_CHILD_OK\n" and child.stderr == ""
            assert calls == allowed_calls
            sidecar = parent / "doctor-host-cache"
            assert _preflight_host_cache_observation(sidecar) == ("NOT_OBSERVED" if case == "empty" else "OBSERVED")
            if case == "exact-cache":
                (sidecar / "ModuleAnalysisCache").write_bytes(b"updated exact calibration file")
                assert _preflight_host_cache_observation(sidecar) == "OBSERVED"
        assert completed[-1] == case, "each negative must reach the controlled child before its named assertion"


@pytest.mark.skipif(
    os.name != "nt" or _PS is None, reason="requires Windows PowerShell/PowerShell 7 on Windows and NTFS"
)
@pytest.mark.parametrize(
    "mode,ids",
    [
        ("ready", set()),
        (
            "blocked",
            {
                "copilot_home",
                "python_runtime",
                "python_lxml",
                "python_jsonschema",
                "node_runtime",
                "report_author_version",
                "desktop_bridge_version",
                "engine_plugin",
                "authoring_plugin",
                "skill_bundles",
                "published_skill_bundles",
                "desktop_install",
                "adomd_client",
            },
        ),
        (
            "missing",
            {
                "python_runtime",
                "node_runtime",
                "report_author",
                "desktop_bridge",
                "engine_source",
                "authoring_plugin",
                "npx",
                "dotnet",
                "adomd_client",
            },
        ),
        ("multiple", {"reusable_skill_plugins"}),
        ("no_adomd", {"adomd_client"}),
    ],
)
def test_doctor_actual_windows_child(tmp_path: Path, mode: str, ids: set) -> None:
    """Actual full Windows child, bounded synthetic observations only; never workstation credentials."""
    child, calls = _synthetic_preflight_child(tmp_path, mode, diagnostics=True)
    assert child.stderr == "", "actual doctor child must withhold ordinary host rendering and helper noise"
    assert "PRIVATE_" not in child.stdout, "owner safe records must never copy dynamic detail/hint/path/helper output"
    detail = json.loads(child.stdout)
    assert {row["id"] for row in detail["blockers"]} == ids, "all actual failed-critical blockers must be retained"
    assert detail["critical_missing"] == len(detail["blockers"]) == len(ids), "owner count must equal all blockers"
    assert all(set(row) == {"id", "source", "reason", "remedy"} for row in detail["blockers"])
    assert detail["recommended_warnings"] == {"blocked": 3, "missing": 1}.get(mode, 0)
    assert child.returncode == (1 if ids else 0), "doctor and direct native exits use the same shared aggregate"
    if "adomd_client" in ids:
        assert next(row for row in detail["blockers"] if row["id"] == "adomd_client") == {
            "id": "adomd_client",
            "source": None,
            "reason": "assembly_missing" if mode == "no_adomd" else "pythonnet_missing",
            "remedy": "restore_adomd",
        }, "each ADOMD failure needs the exact owner ID/reason/remedy tuple"
    safe = t2p._doctor_preflight(child.stdout.encode(), b"", child.returncode)  # pylint: disable=protected-access
    assert safe["availability"] == "available" and safe["blockers"] == detail["blockers"], (
        "facade must accept and retain every complete known owner blocker"
    )
    direct, direct_calls = _synthetic_preflight_child(tmp_path, mode, diagnostics=False)
    assert direct.returncode == child.returncode
    assert direct.stdout.count("[MISS]") == detail["critical_missing"]
    assert direct.stdout.startswith("Copilot home: ") and "== CRITICAL ==" in direct.stdout
    # Direct mode adds two WARNs that doctor mode skips: the synthetic profile has no Store User.zip.
    assert "[WARN] Native-query approval" in direct.stdout and "[WARN] Privacy levels" in direct.stdout
    assert "Native-query" not in child.stdout and "Privacy levels" not in child.stdout
    assert re.search(rf"\b{detail['recommended_warnings'] + 2} recommended warning\(s\)", direct.stdout)
    assert [call[0] for call in direct_calls] == [call[0] for call in calls], "plain checks run once in both modes"


@pytest.mark.skipif(_PS is None, reason="no PowerShell on PATH")
def test_doctor_explicit_tenant_mismatch_projection_is_value_free() -> None:
    """Existing explicit-only critical family; doctor itself never adds a -Tenant argument."""
    source = _preflight_source()
    emission = source[source.index("Add-Check 'Fabric token tenant'") : source.index("$workspaceCheck =")]
    actual = _ps_json(
        "Get-TenantVerdict,Remove-SurroundingQuotes,Test-TenantIdShape,Add-Check,Get-PreflightSummary",
        "$results=New-Object System.Collections.Generic.List[object]\n"
        "$verdict=Get-TenantVerdict $inputData[0] $inputData[1] $true $true\n"
        "$tenantHint='PRIVATE_HINT_CANARY'\n" + emission + "\n"
        "Emit (Get-PreflightSummary $results | ConvertTo-Json -Depth 4 -Compress)\n",
        [_TID, _OTHER_TID],
    )
    assert actual == {
        "critical_missing": 1,
        "recommended_warnings": 0,
        "blockers": [
            {"id": "fabric_tenant", "source": None, "reason": "tenant_mismatch", "remedy": "scope_intended_tenant"}
        ],
    }, "explicit tenant mismatch retains only the fixed safe owner codes"
