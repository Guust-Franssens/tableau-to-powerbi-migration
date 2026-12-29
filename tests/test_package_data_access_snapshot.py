"""Producer/binder snapshot controls and the canonical published-source/data-access conjunction."""

# These controls deliberately exercise private producer/binder seams and shared fixtures.
# pylint: disable=protected-access,missing-function-docstring
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

import check_reference_readiness
import test_data_access_contract as authority
import test_package_role_identity as s2
import test_package_unit_reproductions as producer
from migration_bundle import engine_artifact_records
from test_data_access_contract import _root_fixture  # noqa: F401  # pylint: disable=unused-import
from test_package_unit_gates import (
    DS_LUID,
    UNIT,
    _binding_cli,
    _binding_package,
    _bundle,
    _stamp_resolved_published_pair,
    _write_input_manifest,
    pkg,
    sdf,
    write_handover,
)


def _files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_binding_changes_only_the_exact_owned_bytes_and_corresponding_hashes(tmp_path: Path) -> None:
    """Independent oracle: literal substitution + deep manifest comparison, not the producer's plan."""
    root = _binding_package(tmp_path, folder=True)
    before = _files(root)
    result = _binding_cli(root)
    assert (result["exit_code"], result["outcome"]) == (0, "published")
    after = _files(root)
    expression = f"fabric/{UNIT}.SemanticModel/definition/expressions.tmdl"
    changed = {key for key in before if before[key] != after[key]}
    assert set(after) == set(before)
    assert changed == {expression, "README.md", "handover.md", "package-manifest.json"}
    old_value = next(line for line in before[expression].decode().splitlines() if "Extract Folder" in line)
    new_value = f'expression #"Extract Folder" = "{root / "data" / "Extract.Data"}"'
    assert old_value.endswith('"')
    assert after[expression] == before[expression].replace(old_value.encode(), new_value.encode())
    old_manifest, new_manifest = json.loads(before["package-manifest.json"]), json.loads(after["package-manifest.json"])
    assert new_manifest["data_sources"]["binding"]["state"] == "bound"
    assert set(new_manifest["data_sources"]["binding"]) == {"state", "token", "command", "reason"}
    new_manifest["data_sources"]["binding"] = old_manifest["data_sources"]["binding"]
    old_notes, new_notes = old_manifest["notes"], new_manifest["notes"]
    assert len(old_notes) == len(new_notes)
    assert sum(old != new for old, new in zip(old_notes, new_notes, strict=True)) == 1
    new_manifest["notes"] = old_notes
    new_manifest["contents"]["files"] = old_manifest["contents"]["files"]
    assert new_manifest == old_manifest, "no status/revision/data-access/role field may be minted or changed"
    declared = json.loads(after["package-manifest.json"])["contents"]["files"]
    assert declared == {
        key: hashlib.sha256(raw).hexdigest() for key, raw in after.items() if key != "package-manifest.json"
    }
    assert _binding_cli(root)["outcome"] == "unchanged"
    assert _files(root) == after


@pytest.mark.parametrize("seam", ["digest", "concurrent-reseal", "directory", "empty-directory"])
def test_binding_mutations_reach_their_intended_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam: str
) -> None:
    """Each mutant crosses the named boundary; unrelated setup failure cannot count as a kill."""
    root = _binding_package(tmp_path)
    before = _files(root)
    hits = []
    if seam == "digest":
        seal = pkg._seal_package

        def omit_digest(dest, manifest, **kwargs):
            assert manifest["data_sources"]["binding"]["state"] == "bound"
            kwargs["files"] = json.loads(before["package-manifest.json"])["contents"]["files"]
            hits.append(True)
            return seal(dest, manifest, **kwargs)

        monkeypatch.setattr(pkg, "_seal_package", omit_digest)
    else:
        stage = pkg._binding_stage

        def mutate(*args, **kwargs):
            identity = stage(*args, **kwargs)
            location = root if seam in ("concurrent-reseal", "directory") else args[2]
            if seam == "directory":
                replacement = root.with_name("replacement")
                shutil.copytree(root, replacement)
                root.rename(root.with_name("previous-original"))
                replacement.rename(root)
                assert _files(root) == before, "only physical directory identity changes"
            elif seam == "empty-directory":
                (location / "empty-new-directory").mkdir()
            else:
                path = location / "migration-spec.json"
                path.write_bytes(path.read_bytes() + b"\n")
                producer._reseal(location)
            assert pkg.pri.verify_s1(location).integrity.is_clean
            hits.append(True)
            return identity

        monkeypatch.setattr(pkg, "_binding_stage", mutate)
    result = _binding_cli(root)
    assert hits == [True]
    assert result["exit_code"] != 0
    expected_codes = {
        "digest": "binding_staging_failed",
        "concurrent-reseal": "binding_discovery_unassessable",
        "directory": "binding_discovery_unassessable",
        "empty-directory": "binding_candidate_changed",
    }
    assert result["codes"] == [expected_codes[seam]], result
    if seam == "concurrent-reseal":
        assert _files(root)["migration-spec.json"] == before["migration-spec.json"] + b"\n"
        assert not (root / pkg.MANIFEST_NAME).exists()
    elif seam == "directory":
        assert _files(root) == {key: raw for key, raw in before.items() if key != pkg.MANIFEST_NAME}
        assert _files(root.with_name("previous-original")) == before
    else:
        assert _files(root) == before
    assert result["inspection"] == {}
    assert not pkg.staging_dir(root.parent, root.name).exists()
    assert not pkg.retired_dir(root).exists()


@pytest.mark.parametrize("mode", ["inspect", "bind", "sanitize"])
def test_binder_only_folder_decision_bypass_fails_the_exact_identity_or_bytes(  # pylint: disable=too-many-locals
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Replacement for the removed checkout callback mutation; the shared interpreter stays real."""
    root = _binding_package(tmp_path, quoted=True)
    pristine = _files(root)
    expression = f"fabric/{UNIT}.SemanticModel/definition/expressions.tmdl"
    portable = ("<PACKAGE_ROOT>" + os.sep + "data" + os.sep + "Extract.Data").encode()
    bound = str(root / "data" / "Extract.Data").encode()
    identity = hashlib.sha256(b"""'Owner''s "Archive" Root'""").hexdigest()
    assert pristine[expression].count(portable) == 1
    assert b'expression Caption = "data"' in pristine[expression]
    assert pkg.pri.verify_s1(root).integrity.is_clean
    assert pkg.pri.verify_phase1_role_identity((root,))[0].is_start_ready
    assert pkg.data_access.read_data_access(root / "data-access.json").state == "local_import_ready"
    initial = pkg.bind_package(root, inspect=True)
    assert initial.exit_code == 1 and initial.inspection is not None
    assert initial.inspection.parameters[0]["parameter_identity"] == identity
    assert _files(root) == pristine
    if mode == "sanitize":
        assert pkg.bind_package(root).exit_code == 0
    before = _files(root)
    expected = (
        before[expression]
        if mode == "inspect"
        else before[expression].replace(bound, portable)
        if mode == "sanitize"
        else before[expression].replace(portable, bound)
    )

    def exercise():
        result = pkg.bind_package(root, inspect=mode == "inspect", sanitize=mode == "sanitize")
        assert result.exit_code == (1 if mode == "inspect" else 0), result.codes
        assert result.inspection is not None
        return result

    def assert_selected(result):
        if mode == "inspect":
            assert result.inspection.parameters[0]["parameter_identity"] == identity, (
                "binder inspection selected the unrelated Caption"
            )
            assert _files(root) == before
        else:
            assert (root / expression).read_bytes() == expected, "binder changed Caption instead of the folder value"

    # A real successful control at the same public entry point, before substituting only its consumer.
    assert_selected(exercise())
    if mode != "inspect":
        assert pkg.bind_package(root, sanitize=mode == "bind").exit_code == 0
        assert _files(root) == before
    hits = []
    interpreter = pkg.interpret_folder_parameter

    def first_data_shaped_declaration(package, current):
        raw = package.members[expression]
        match = re.search(rb'expression Caption = "([^"]*)"', raw)
        assert match is not None
        value = match[1].decode()
        hits.append(mode)
        # Old first/data-shaped selection mistakes Caption for the root. The remainder of the real
        # binder still plans, publishes and inspects, so an unrelated failure cannot kill this bypass.
        row = {
            "member": expression,
            "parameter_ordinal": 0,
            "parameter_identity": hashlib.sha256(b"Caption").hexdigest(),
            "data_tail": "data/Extract.Data",
            "trailing_separator": False,
            "current_root_match": value == str(current / "data" / "Extract.Data"),
            "placeholder": value == "data" or value == portable.decode(),
            "target_exists": "data/Extract.Data" in package.directories,
            "codes": [],
        }
        return [row], {expression: [(*match.span(1), "data/Extract.Data")]}

    monkeypatch.setattr(pkg, "_binding_expressions", first_data_shaped_declaration)
    result = exercise()
    assert hits and set(hits) == {mode}, "the intended binding consumer never ran"
    message = "binder inspection selected" if mode == "inspect" else "binder changed Caption"
    with pytest.raises(AssertionError, match=message):
        assert_selected(result)
    assert pkg.interpret_folder_parameter is interpreter
    if mode != "inspect":
        assert pkg.pri.verify_s1(root).integrity.is_clean, "S1 cleanliness cannot detect a wrong selected symbol"


def test_binding_legacy_dirty_baseline_is_not_repaired(tmp_path: Path) -> None:
    root = _binding_package(tmp_path)
    path = root / f"fabric/{UNIT}.SemanticModel/definition/expressions.tmdl"
    text, count, _untouched = sdf._rewritten(path.read_text(encoding="utf-8"), str(root))
    assert count == 1
    path.write_text(text, encoding="utf-8")
    before = _files(root)
    assert not pkg.pri.verify_s1(root).integrity.is_clean
    result = _binding_cli(root)
    assert (result["exit_code"], result["codes"]) == (1, ["binding_s1_not_clean"])
    assert _files(root) == before


def _binding_consumer(parent: Path, provider: Path) -> Path:
    """Independent S2 fixture plus a strict, pre-existing inherited wire projection."""
    root = parent / "Consumer"
    model = json.loads((provider / "package-manifest.json").read_bytes())["artifacts"]["model"]
    relative = os.path.relpath(provider / model, root / "fabric" / "Revenue.Report").replace("\\", "/")
    root = s2.workbook_package(root, published={"luid": DS_LUID}, binding=relative)
    spec_path = root / "migration-spec.json"
    spec = json.loads(spec_path.read_bytes())
    spec["data_sources"][0]["connection"].update(
        server="published.example", database="Shared", powerbi_target="live_source"
    )
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    manifest = json.loads((root / "package-manifest.json").read_bytes())
    manifest["data_sources"] = {
        "parameter": None,
        "shipped": [],
        "omissions": [],
        "bytes": 0,
        "neutralized": [],
        "retained_network": [],
        "binding": None,
        "self_contained": True,
    }
    s2.seal(root, **manifest)
    provider_manifest = json.loads((provider / "package-manifest.json").read_bytes())
    producer._projection_fixture(
        root,
        {
            **producer.LOCAL_PROJECTION,
            "state": "provider_inherited",
            "provider_unit": pkg.data_access.provider_reference(provider_manifest["unit"]),
            "provider_state": "local_import_ready",
            "effective_scope": "report_only_shared_model",
            "codes": ["provider-exact"],
        },
    )
    _stamp_resolved_published_pair(provider, root)
    return root


@pytest.mark.parametrize("reverse", [True])
def test_binding_provider_cohort_is_explicit_ordered_read_only_and_independently_bound(
    tmp_path: Path, reverse: bool
) -> None:
    provider = _binding_package(tmp_path / "selected", datasource=True)
    other = _binding_package(tmp_path / "other", datasource=True, datasource_luid=s2.WB_LUID)
    consumer = _binding_consumer(tmp_path, provider)
    providers = (other, provider) if reverse else (provider, other)
    flags = tuple(value for path in providers for value in ("--provider-package", str(path)))
    assert _binding_cli(consumer, *flags)["codes"] == ["binding_provider_not_bound"]
    assert _binding_cli(consumer, "--sanitize", *flags)["codes"] == ["binding_provider_not_bound"]
    for path in providers:
        assert _binding_cli(path)["exit_code"] == 0
    before = [_files(path) for path in (*providers, consumer)]
    binding = _binding_cli(consumer, *flags)
    assert binding["exit_code"] == 0 and binding["codes"] == ["binding_not_applicable"]
    result = _binding_cli(consumer, "--inspect", *flags)
    assert result["exit_code"] == 0 and result["codes"] == ["binding_not_applicable"]
    assert result["inspection"]["state"] == "NOT_APPLICABLE"
    assert result["inspection"]["applicability"] == "not_applicable"
    assert result["inspection"]["provider_ordinals"] == [1 if reverse else 0]
    assert before == [_files(path) for path in (*providers, consumer)]
    sanitized = _binding_cli(consumer, "--sanitize", *flags)
    assert sanitized["exit_code"] == 0, "report-only sanitize must use the same accepted provider cohort"
    assert sanitized["codes"] == ["binding_not_applicable"]
    assert sanitized["inspection"]["state"] == "NOT_APPLICABLE"
    assert sanitized["inspection"]["provider_ordinals"] == [1 if reverse else 0]
    assert before == [_files(path) for path in (*providers, consumer)]
    current = pkg.bind_package(consumer, sanitize=True, provider_packages=providers)
    assert current.inspection.authority.roots == (*providers, consumer)
    assert (
        current.inspection.authority.roles[-1].data_access_handoff(consumer).data_access.content
        == (consumer / "data-access.json").read_bytes()
    )


@pytest.mark.parametrize("fault", ["duplicate", "wrong", "dirty", "blocked", "nested", "stale", "retired-inherited"])
@pytest.mark.parametrize("sanitize", [True])
def test_binding_provider_refusals_do_not_recurse_or_modify_any_package(
    tmp_path: Path, fault: str, sanitize: bool
) -> None:
    provider = _binding_package(tmp_path / "selected", datasource=True)
    consumer = _binding_consumer(tmp_path, provider)
    assert _binding_cli(provider)["exit_code"] == 0
    providers = [provider]
    if fault == "duplicate":
        providers.append(provider)
    elif fault == "wrong":
        other = _binding_package(tmp_path / "other", datasource=True, datasource_luid=s2.WB_LUID)
        assert _binding_cli(other)["exit_code"] == 0
        providers = [other]
    elif fault == "dirty":
        (provider / "data-access.json").write_bytes(b"{}")
    elif fault == "stale":
        moved = provider.with_name("moved-provider")
        provider.rename(moved)
        providers = [moved]
        assert pkg.pri.verify_s1(moved).integrity.is_clean
    elif fault == "retired-inherited":
        payload = json.loads((consumer / "data-access.json").read_bytes())
        payload.update(provider_state="live_data_ok", source_keys=[authority.KEY])
        producer._projection_fixture(consumer, payload)
    else:
        payload = json.loads((provider / "data-access.json").read_bytes())
        if fault == "blocked":
            payload.update(
                state="blocked",
                validation="not_established",
                effective_scope=None,
                max_phase2_claim="none",
                codes=["probe-no-credential"],
            )
        else:
            payload.update(
                state="provider_inherited",
                provider_unit=pkg.data_access.provider_reference("Other"),
                provider_state="local_import_ready",
                codes=["provider-exact"],
            )
        producer._projection_fixture(provider, payload)
    before = {str(path): _files(path) for path in (*providers, consumer)}
    flags = tuple(value for path in providers for value in ("--provider-package", str(path)))
    result = _binding_cli(consumer, *(("--sanitize",) if sanitize else ()), *flags)
    expected = {
        "duplicate": (1, "binding_cohort_duplicate"),
        "wrong": (3, "binding_s2_not_clean"),
        "dirty": (1, "binding_s1_not_clean"),
        "blocked": (1, "binding_data_access_refused"),
        "nested": (3, "binding_provider_unresolved"),
        "stale": (1, "binding_provider_not_bound"),
        "retired-inherited": (3, "binding_projection_invalid"),
    }
    assert (result["exit_code"], result["codes"]) == (expected[fault][0], [expected[fault][1]])
    assert result["inspection"] == {}, "an invalid cohort cannot issue even NOT_APPLICABLE authority"
    assert before == {str(path): _files(path) for path in (*providers, consumer)}


def test_binding_report_only_sanitize_rechecks_the_held_cohort_after_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh S1-clean provider reseal must not be accepted as the earlier held cohort."""
    provider = _binding_package(tmp_path / "selected", datasource=True)
    assert _binding_cli(provider)["exit_code"] == 0
    consumer = _binding_consumer(tmp_path, provider)
    before = _files(consumer)
    observation = pkg._binding_observation
    changed = []

    def resealed(package, location):
        result = observation(package, location)
        if location == consumer:
            assert result["applicability"] == "not_applicable"
            path = provider / "data-access.json"
            path.write_bytes(path.read_bytes() + b"\n")
            producer._reseal(provider)
            assert pkg.pri.verify_s1(provider).integrity.is_clean
            changed.append(_files(provider))
        return result

    monkeypatch.setattr(pkg, "_binding_observation", resealed)
    result = _binding_cli(consumer, "--sanitize", "--provider-package", str(provider))
    assert len(changed) == 1, "the mutation must occur after the first cohort was held"
    assert (result["exit_code"], result["codes"], result["inspection"]) == (3, ["binding_cohort_changed"], {})
    assert _files(consumer) == before and _files(provider) == changed[0]


@pytest.mark.parametrize("seam", ["provider-reseal", "ordinal"])
def test_binding_provider_recheck_is_against_the_fixed_held_cohort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam: str
) -> None:
    provider = _binding_package(tmp_path / "selected", datasource=True)
    assert _binding_cli(provider)["exit_code"] == 0
    consumer = (
        _binding_package(tmp_path / "owned") if seam == "provider-reseal" else _binding_consumer(tmp_path, provider)
    )
    before = _files(consumer)
    hits = []
    if seam == "provider-reseal":
        stage = pkg._binding_stage

        def changed(*args, **kwargs):
            result = stage(*args, **kwargs)
            path = provider / "data-access.json"
            path.write_bytes(path.read_bytes() + b"\n")
            producer._reseal(provider)
            assert pkg.pri.verify_s1(provider).integrity.is_clean
            hits.append(True)
            return result

        monkeypatch.setattr(pkg, "_binding_stage", changed)
    else:
        verify = pkg.pri.verify_phase1_role_identity
        calls = []

        def switched(roots, **kwargs):
            results = verify(roots, **kwargs)
            if len(roots) == 2:
                calls.append(True)
                if len(calls) == 2:
                    original = results[-1]
                    ordinal = False if seam == "boolean-ordinal" else 1
                    mutated = replace(
                        original, dependencies=(replace(original.dependencies[0], provider_ordinal=ordinal),)
                    )
                    assert mutated == original, "ordinary dataclass equality deliberately omits ordinal"
                    hits.append(True)
                    return (*results[:-1], mutated)
            return results

        monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", switched)
    result = _binding_cli(consumer, "--provider-package", str(provider))
    assert hits == [True]
    assert (result["exit_code"], result["codes"]) == (3, ["binding_cohort_changed"])
    assert _files(consumer) == before


@pytest.mark.parametrize(
    "state", ["missing", "malformed", "blocked", "cannot_establish", "authorized_model_only", "live_data_ok"]
)
def test_binding_existing_data_access_is_required_and_never_upgraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """Cleanly sealed retired states are refused even when the live source keys agree."""
    root = _binding_package(tmp_path, datasource=True)
    manifest_path = root / "package-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    path = root / "data-access.json"
    payload = json.loads(path.read_bytes())
    if state == "missing":
        manifest["artifacts"].pop("data_access")
    elif state == "malformed":
        path.write_bytes(b"{}")
    else:
        payload.update(state=state, validation="not_established", effective_scope=None, max_phase2_claim="none")
        payload["codes"] = ["audit-missing"] if state == "cannot_establish" else ["probe-no-credential"]
        if state in ("authorized_model_only", "live_data_ok"):
            spec_path = root / "migration-spec.json"
            spec = json.loads(spec_path.read_bytes())
            spec["data_sources"][0]["connection"] = copy.deepcopy(authority.LIVE)
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            payload.update(
                source_keys=list(pkg.data_access.package_spec_facts(spec).live_source_keys),
                effective_scope="model_only",
                validation="unvalidated" if state == "authorized_model_only" else "validated",
                max_phase2_claim="structural_only" if state == "authorized_model_only" else "data_validated",
                codes=["brief-model-only", "human-authorize"]
                if state == "authorized_model_only"
                else ["probe-cleared", "probe-data-ok"],
            )
        path.write_bytes((json.dumps(payload) + "\n").encode())
        if state in ("blocked", "cannot_establish"):
            assert pkg.data_access.read_data_access(path).state == state
    manifest["contents"]["files"] = pkg.package_contents(root)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = _files(root)

    def forbidden(*_args, **_kwargs):
        pytest.fail("binder attempted assessment, proof creation or reassembly")

    monkeypatch.setattr(pkg.data_access, "assess_data_access", forbidden)
    monkeypatch.setattr(pkg, "_assemble_unit", forbidden)
    result = _binding_cli(root)
    assert result["exit_code"] == (1 if state == "blocked" else 3)
    if state in ("authorized_model_only", "live_data_ok"):
        assert result["codes"] == ["binding_projection_invalid"]
    assert _files(root) == before


def _local_bundle(parent: Path) -> tuple[Path, Path, dict]:
    bundle, oracle, _objects = _bundle(parent, covered=None)
    source = parent / "rows.csv"
    source.write_bytes(b"value\n7\n")
    tables = bundle / "pbip" / UNIT / f"{UNIT}.SemanticModel" / "definition" / "tables"
    tables.mkdir()
    (tables / "Rows.tmdl").write_text(
        f'table Rows\n\tpartition Rows = m\n\t\tmode: import\n\t\tsource = Csv.Document(File.Contents("{source}"))\n',
        encoding="utf-8",
    )
    return (
        bundle,
        parent / "out",
        {
            "oracle_dir": oracle,
            "assets_dir": bundle.parent / "assets",
        },
    )


def _hyper_asset(bundle: Path, change: str) -> None:
    original = next((bundle.parent / "assets").glob("*.twb"))
    asset = original.with_suffix(".twbx")
    connection = "class='postgres' dbname='sales'" if change == "database" else "class='hyper' dbname='Original.hyper'"
    enabled = "false" if change == "disabled" else "true"
    xml = (
        original.read_text(encoding="utf-8")
        .replace("class='excel-direct'", connection)
        .replace("enabled='true'", f"enabled='{enabled}'")
        .replace("Data/test.twb Files/federated.hyper", "Data/Current.hyper")
    )
    with zipfile.ZipFile(asset, "w") as archive:
        archive.writestr("Book.twb", xml)
        archive.writestr("Data/Current.hyper", b"fixture")
    original.unlink()
    write_handover(bundle, UNIT, source_id=asset.name)
    _write_input_manifest(bundle, [asset])
    provenance = pkg.read_json(bundle / "source-provenance.json")
    provenance["inputs"][0]["input"] = {"file": asset.name, "sha256": pkg.sha256_of(asset)}
    pkg.write_json(bundle / "source-provenance.json", provenance)


def _hyper_output(bundle: Path, change: str) -> Path:
    csv = bundle / "data" / "Cities" / "Current" / "Extract_Extract.csv"
    csv.parent.mkdir(parents=True)
    csv.write_bytes(b"City\nExample\n")
    table = bundle / "pbip" / UNIT / f"{UNIT}.SemanticModel" / "definition" / "tables" / "Rows.tmdl"
    table.with_name("_Measures.tmdl").write_text(
        'table _Measures\n\tpartition _Measures = calculated\n\t\tmode: import\n\t\tsource = Row("Value", BLANK())\n',
        encoding="utf-8",
    )
    database = 'Web.Contents("https://example.invalid")' if change == "extra-read" else '"Original.hyper"'
    (table.parent.parent / "expressions.tmdl").write_text(
        f'expression Database = {database} meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n',
        encoding="utf-8",
    )
    promoted_from = "#shared[Other]" if change == "decoy" else "Source"
    table.write_text(
        "table Rows\n\tpartition Rows = m\n\t\tmode: import\n\t\tsource =\n"
        f'\t\t\tlet Source = Csv.Document(File.Contents("{csv}"), [Delimiter=",", Encoding=1252, '
        f"QuoteStyle=QuoteStyle.Csv]), Promoted = Table.PromoteHeaders({promoted_from}, [PromoteAllScalars=true]), "
        'Typed = Table.TransformColumnTypes(Promoted, {{"City", type text}}) in Typed\n',
        encoding="utf-8",
    )
    receipt = pkg.read_json(bundle / "engine-output-receipt.json")
    if change == "noncanonical":
        receipt["engine"]["canonical"] = False
    receipt["artifacts"] = engine_artifact_records(bundle)
    hashes = {row["path"]: row["sha256"] for row in receipt["artifacts"]}
    if change == "stale-tree":
        hashes[table.relative_to(bundle).as_posix()] = "0" * 64
    inputs = bundle / "input_manifest.json"
    pkg.write_json(inputs, {**pkg.read_json(inputs), "engine_output_tree": {"version": 1, "files": hashes}})
    receipt.update(input_manifest_sha256=pkg.sha256_of(inputs), report_sha256=pkg.sha256_of(bundle / "report.json"))
    pkg.write_json(bundle / "engine-output-receipt.json", receipt)
    if change == "substituted":
        csv.write_bytes(b"City\nOther\n")
    return table.relative_to(bundle / "pbip" / UNIT)


@pytest.mark.parametrize(
    "change", ["none", "substituted", "disabled", "database", "stale-tree", "noncanonical", "extra-read", "decoy"]
)
def test_attributable_hyper_import_only(tmp_path: Path, change: str) -> None:
    """Use the engine's literal Import shape, real parser and normal producer/binder, without Desktop."""
    bundle, out, options = _local_bundle(tmp_path)
    _hyper_asset(bundle, change)
    table = _hyper_output(bundle, change)
    manifest = pkg.package_unit(bundle, UNIT, out, **options)
    root = out / UNIT
    assessment = pkg.data_access.read_data_access(root / "data-access.json")
    assert manifest["data_sources"]["self_contained"]
    assert (
        pkg.data_access.package_spec_facts(pkg.read_json(root / "migration-spec.json")).refusal_code
        == "source-key-invalid"
    )
    if change != "none":
        assert assessment.codes == ("source-key-invalid",)
        assert pkg.bind_package(root).exit_code == 3
        return
    assert assessment.to_json() == {
        **producer.LOCAL_PROJECTION,
        "state": "snapshot_ready",
        "codes": ["embedded-snapshot"],
        "validation": "unvalidated",
        "effective_scope": "model_and_report",
        "max_phase2_claim": "structural_only",
    }
    assert pkg.data_access.parse_data_access(assessment.dumps()) == assessment
    assert "Frozen snapshot for local review only" in (root / "README.md").read_text(encoding="utf-8")
    bound = pkg.bind_package(root)
    assert bound.exit_code == 0 and bound.inspection.state == "BOUND"
    assert bound.inspection.validation == "UNVALIDATED"
    assert check_reference_readiness.scan(root)["status"] == "START_READY"
    shipped_table = root / "fabric" / table
    shipped_table.write_bytes(shipped_table.read_bytes().replace(b"Extract_Extract.csv", b"Other.csv"))
    s2.reseal(root)
    assert pkg.bind_package(root, inspect=True).codes == ("binding_source_facts_mismatch",)


@pytest.mark.parametrize("change", ["csv-delete", "spec", "projection"])
def test_post_s2_candidate_mutation_refuses_without_rebaselining(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    bundle, out, options = _local_bundle(tmp_path)
    pkg.package_unit(bundle, UNIT, out, **options)
    prior = _files(out / UNIT)
    verify = pkg.pri.verify_phase1_role_identity
    attacked = []

    def mutate_after_s2(roots, **kwargs):
        results = verify(roots, **kwargs)
        if not attacked:
            candidate = roots[-1]
            assert results[-1].is_start_ready, results[-1].codes()
            manifest = json.loads((candidate / "package-manifest.json").read_text(encoding="utf-8"))
            targets = {
                "csv-delete": manifest["data_sources"]["shipped"][0]["path"],
                "spec": "migration-spec.json",
                "projection": "data-access.json",
            }
            path = candidate / targets[change]
            if change == "csv-delete":
                path.unlink()
            elif change == "spec":
                spec = json.loads(path.read_text(encoding="utf-8"))
                spec["data_sources"] = authority._spec(authority.LIVE)["data_sources"]
                path.write_text(json.dumps(spec), encoding="utf-8")
            else:
                path.write_bytes(path.read_bytes() + b"\nchanged-after-S2\n")
            attacked.append(change)
        return results

    monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", mutate_after_s2)
    with pytest.raises(pkg.PackagingError, match="^data_access_candidate_changed$"):
        pkg.package_unit(bundle, UNIT, out, **options)
    assert attacked == [change], "the intended post-S2 seam must actually run"
    assert _files(out / UNIT) == prior
    assert not pkg.staging_dir(out, UNIT).exists()


def test_live_spec_cannot_be_replaced_by_flat_rows_after_s2(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate = producer._assessment_candidate(tmp_path, authority._spec(authority.LIVE))
    verify = pkg.pri.verify_phase1_role_identity
    calls = []

    def replace_spec(roots, **kwargs):
        result = verify(roots, **kwargs)
        spec = json.loads((candidate / "migration-spec.json").read_text(encoding="utf-8"))
        assert spec["data_sources"][0]["connection"] == authority.LIVE
        spec["data_sources"] = authority._spec(authority.FLAT)["data_sources"]
        s2._write(candidate / "migration-spec.json", spec)
        producer._reseal(candidate)
        assert pkg.pri.verify_s1(candidate).integrity.is_clean, "replacing AND resealing must not help"
        calls.append(True)
        return result

    monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", replace_spec)
    result = producer._assess_candidate(candidate, root)
    assert calls == [True]
    assert (result.state, result.codes) == ("cannot_establish", ("projection-invalid",))


def test_shipped_role_must_exist_even_when_the_snapshot_is_otherwise_s1_clean(tmp_path: Path) -> None:
    candidate = producer._assessment_candidate(tmp_path, authority._spec(authority.FLAT))
    assert pkg.pri.verify_s1(candidate).integrity.is_clean
    local = {**authority.LOCAL, "shipped": [{"path": "data/missing.csv"}]}
    with pytest.raises(pkg.PackagingError, match="^data_access_shipped_role_missing$"):
        pkg._data_access_inputs(candidate, local, ())


@pytest.mark.parametrize("change", ["namespace", "file-digest", "manifest-digest", "lexical-root"])
def test_snapshot_guards_have_independent_negative_controls(tmp_path: Path, change: str) -> None:
    """Each assertion isolates one snapshot check; no second changed file or reseal can mask it."""
    package = producer._assessment_candidate(tmp_path, authority._spec(authority.FLAT))
    snapshot = pkg._package_snapshot(package)
    assert snapshot is not None and pkg._snapshot_matches(snapshot)
    if change == "namespace":
        (package / "extra.txt").write_bytes(b"extra")
    elif change in ("file-digest", "manifest-digest"):
        name = "migration-spec.json" if change == "file-digest" else "package-manifest.json"
        path = package / name
        path.write_bytes(path.read_bytes() + b"\n")
    else:
        snapshot = snapshot._replace(
            verified=replace(snapshot.verified, root_identity=str(package.with_name("foreign")))
        )
    assert not pkg._snapshot_matches(snapshot), f"independent {change} guard did not refuse"


def test_generated_allowlist_cannot_expand_to_spec_or_an_unknown_file(tmp_path: Path) -> None:
    package = producer._assessment_candidate(tmp_path, authority._spec(authority.FLAT))
    snapshot = pkg._package_snapshot(package)
    assert snapshot is not None
    for key in ("migration-spec.json", "other.txt"):
        raw = b"changed"
        (package / key).write_bytes(raw)
        assert not pkg._snapshot_matches(snapshot, {key: raw}), "only the explicit generated roles may change"


def test_final_seal_never_inventories_new_bytes(tmp_path: Path) -> None:
    """Final S1 sees an extra file because the final manifest must extend the held map."""
    package = producer._assessment_candidate(tmp_path, authority._spec(authority.FLAT))
    snapshot = pkg._package_snapshot(package)
    assert snapshot is not None
    manifest = json.loads(snapshot.manifest)
    (package / "unexpected.txt").write_bytes(b"never declared by the provisional S1 snapshot")
    generated = {"data-access.json": json.dumps(producer.LOCAL_PROJECTION).encode("utf-8")}
    with pytest.raises(pkg.PackagingError, match="^data_access_final_integrity_failed$"):
        pkg._write_data_access_final(package, manifest, snapshot, generated)
    final_manifest = json.loads((package / "package-manifest.json").read_bytes())
    assert "unexpected.txt" not in final_manifest["contents"]["files"]


@pytest.mark.parametrize("phase", ["before-final-seal", "after-final-s2"])
def test_candidate_stays_pinned_through_the_entire_finalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    bundle, out, options = _local_bundle(tmp_path)
    pkg.package_unit(bundle, UNIT, out, **options)
    prior = _files(out / UNIT)
    hit = []
    if phase == "before-final-seal":
        seal = pkg._seal_package

        def change_before_seal(dest, result, **kwargs):
            if kwargs.get("verify"):
                (dest / "unexpected.txt").write_bytes(b"unexpected after assessment")
                hit.append(True)
            return seal(dest, result, **kwargs)

        monkeypatch.setattr(pkg, "_seal_package", change_before_seal)
    else:
        verify = pkg.pri.verify_phase1_role_identity
        rounds = []

        def change_after_final_s2(roots, **kwargs):
            result = verify(roots, **kwargs)
            rounds.append(True)
            if len(rounds) == 2:
                path = roots[-1] / "README.md"
                path.write_bytes(b"unexpected after final S2")
                producer._reseal(roots[-1])
                assert pkg.pri.verify_s1(roots[-1]).integrity.is_clean
                hit.append(True)
            return result

        monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", change_after_final_s2)
    code = "data_access_final_integrity_failed" if phase == "before-final-seal" else "data_access_candidate_changed"
    with pytest.raises(pkg.PackagingError, match=f"^{code}$"):
        pkg.package_unit(bundle, UNIT, out, **options)
    assert hit == [True]
    assert _files(out / UNIT) == prior
    assert not pkg.staging_dir(out, UNIT).exists()


def test_foreign_projection_after_assessment_cannot_be_overwritten_as_an_allowed_delta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The allowlist covers producer writes, not somebody else's bytes overwritten by them."""
    bundle, out, options = _local_bundle(tmp_path)
    assess = pkg._assess_package_data_access
    hits = []

    def change_after_assessment(bundle_arg, candidate, local, **kwargs):
        assessment, notes = assess(bundle_arg, candidate, local, **kwargs)
        assert assessment.state == "local_import_ready"
        (candidate / "data-access.json").write_bytes(b"not producer generated")
        hits.append(True)
        return assessment, notes

    monkeypatch.setattr(pkg, "_assess_package_data_access", change_after_assessment)
    with pytest.raises(pkg.PackagingError, match="^data_access_candidate_changed$"):
        pkg.package_unit(bundle, UNIT, out, **options)
    assert hits == [True]
    assert not (out / UNIT).exists()


@pytest.mark.parametrize("change", ["verdict", "policy", "ordinal"])
def test_final_s2_reselection_or_policy_drift_refuses(tmp_path: Path, change: str) -> None:
    provider = producer._direct_provider(tmp_path / "provider")
    consumer = producer._provider_consumer(tmp_path, provider)
    inputs = pkg._data_access_inputs(consumer, copy.deepcopy(authority.LOCAL), (provider,))
    assert inputs.roles[-1].is_start_ready
    old = inputs.roles[-1]
    if change == "verdict":
        altered = replace(old, verdict="BLOCKED", blockers=("fixture-final-S2-refused",))
    elif change == "policy":
        altered = replace(old, brief_policy=replace(old.brief_policy, numeric_obligation="required"))
    else:
        altered = replace(old, dependencies=(replace(old.dependencies[0], provider_ordinal=1),))
        assert altered == old, "ordinal is intentionally absent from ordinary dataclass equality"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pkg.pri, "verify_phase1_role_identity", lambda roots: (*inputs.roles[:-1], altered))
        with pytest.raises(pkg.PackagingError, match="^data_access_final_roles_changed$"):
            pkg._final_data_access_check(inputs, {})


@pytest.mark.parametrize("change", ["projection", "projection-reseal", "manifest-digest", "manifest-bytes", "root"])
def test_provider_projection_and_root_stay_bound_to_the_pre_s2_snapshot(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    provider = producer._direct_provider(tmp_path / "provider")
    consumer = producer._provider_consumer(tmp_path, provider)
    baseline = producer._assess_candidate(consumer, root, providers=(provider,))
    assert (baseline.state, baseline.source_keys) == ("provider_inherited", (producer.DIRECT_KEY,))
    verify = pkg.pri.verify_phase1_role_identity
    hit = []

    def replace_provider(roots, **kwargs):
        results = verify(roots, **kwargs)
        assert results[-1].is_start_ready
        if change == "root":
            replacement = provider.with_name("replacement")
            shutil.copytree(provider, replacement)
            provider.rename(provider.with_name("retired"))
            replacement.rename(provider)
            assert _files(provider) == _files(provider.with_name("retired"))
        elif change.startswith("projection"):
            path = provider / "data-access.json"
            payload = json.loads(path.read_bytes())
            payload["source_keys"] = [producer.OTHER_DIRECT_KEY]
            path.write_text(json.dumps(payload), encoding="utf-8")
            if change.endswith("reseal"):
                producer._reseal(provider)
        elif change == "manifest-digest":
            path = provider / "package-manifest.json"
            payload = json.loads(path.read_bytes())
            payload["contents"]["files"]["data-access.json"] = "0" * 64
            path.write_text(json.dumps(payload), encoding="utf-8")
        else:
            path = provider / "package-manifest.json"
            path.write_bytes(path.read_bytes() + b"\n")
        hit.append(True)
        return results

    monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", replace_provider)
    assessment = producer._assess_candidate(consumer, root, providers=(provider,))
    assert hit == [True]
    assert (assessment.state, assessment.codes) == ("cannot_establish", ("projection-invalid",))
    assert assessment.provider_unit is None and assessment.source_keys == ()


def test_provider_declared_digest_is_checked_at_the_held_byte_read(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = producer._direct_provider(tmp_path / "provider")
    consumer = producer._provider_consumer(tmp_path, provider)
    read = Path.read_bytes
    hits = []
    replacement = {**producer.LOCAL_PROJECTION, "source_keys": []}
    raw = json.dumps(replacement).encode("utf-8")

    def different_read(path):
        if path == provider / "data-access.json":
            hits.append(True)
            return raw
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", different_read)
    result = producer._assess_candidate(consumer, root, providers=(provider,))
    assert hits == [True]
    assert (result.state, result.codes) == ("cannot_establish", ("provider-missing",))
    assert result.provider_unit is None, "a clean S1 on disk cannot bless different held bytes"


def test_provider_remains_pinned_after_final_s2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A final S2 result cannot bless a provider replaced just after that verification."""
    provider = producer._direct_provider(tmp_path / "provider")
    consumer = producer._provider_consumer(tmp_path, provider)
    inputs = pkg._data_access_inputs(consumer, copy.deepcopy(authority.LOCAL), (provider,))
    verify = pkg.pri.verify_phase1_role_identity

    def changed_after_final_s2(roots):
        result = verify(roots)
        path = provider / "data-access.json"
        payload = json.loads(path.read_bytes())
        payload["source_keys"] = [producer.OTHER_DIRECT_KEY]
        path.write_text(json.dumps(payload), encoding="utf-8")
        producer._reseal(provider)
        return result

    monkeypatch.setattr(pkg.pri, "verify_phase1_role_identity", changed_after_final_s2)
    with pytest.raises(pkg.PackagingError, match="^data_access_provider_changed$"):
        pkg._final_data_access_check(inputs, {})


@pytest.mark.parametrize(
    "fault",
    [
        "string",
        "class-wrong",
        "mode-missing",
        "mode-wrong",
        "unknown-scalar",
        "row-list",
        "table-connection",
        "published-missing",
        "published-empty",
        "additional-direct",
        "additional-scalar",
    ],
)
def test_published_only_rows_are_complete_before_any_inheritance(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    provider = producer._direct_provider(tmp_path / "provider")
    consumer = producer._provider_consumer(tmp_path, provider)
    baseline = producer._assess_candidate(consumer, root, providers=(provider,))
    assert (baseline.state, baseline.source_keys) == ("provider_inherited", (producer.DIRECT_KEY,))
    spec = json.loads((consumer / "migration-spec.json").read_bytes())
    row = spec["data_sources"][0]
    if fault == "string":
        row["connection"] = "sqlproxy"
    elif fault == "class-wrong":
        row["connection"]["class"] = "sqlserver"
    elif fault == "mode-missing":
        row["connection"].pop("mode")
    elif fault == "mode-wrong":
        row["connection"]["mode"] = True
    elif fault == "unknown-scalar":
        row["connection"]["unknown-leg"] = "sqlserver"
    elif fault == "row-list":
        row["connections"] = [dict(authority.LIVE)]
    elif fault == "table-connection":
        row["tables"] = [{"connection": dict(authority.LIVE)}]
    elif fault == "published-missing":
        row.pop("published_datasource")
    elif fault == "published-empty":
        row["published_datasource"] = {}
    else:
        extra = {"additional-direct": {"connection": dict(authority.LIVE)}, "additional-scalar": "sqlproxy"}
        spec["data_sources"].append(extra[fault])
    s2._write(consumer / "migration-spec.json", spec)
    producer._reseal(consumer)
    original_rows = copy.deepcopy(spec["data_sources"])
    assert not pkg.data_access.package_spec_facts(spec).published_only, f"canonical source facts accepted {fault}"
    assert spec["data_sources"] == original_rows, "malformed rows cannot shrink the denominator"

    reconcile = pkg.data_access.reconcile_package_data_access
    observed = []

    def checked(assessment, facts, **kwargs):
        result = reconcile(assessment, facts, **kwargs)
        if kwargs.get("provider") is not None:
            observed.append(result)
            assert result.state in ("blocked", "cannot_establish"), "malformed rows passed the canonical conjunction"
        return result

    monkeypatch.setattr(pkg.data_access, "reconcile_package_data_access", checked)
    result = producer._assess_candidate(consumer, root, providers=(provider,))
    assert result.state in ("blocked", "cannot_establish")
    assert result.provider_unit is None and result.max_phase2_claim == "none"
    if observed:
        assert observed == [result]


def _package_shared_pair(bundle: Path, oracle: Path, out: Path) -> tuple[Path, Path]:
    """Commission numbers on both units, but request shared delivery only on the consumer."""
    provider = out / producer.DS_UNIT
    consumer = out / UNIT
    options = [
        "--bundle",
        str(bundle),
        "--out",
        str(out),
        "--oracle",
        str(oracle),
        "--assets",
        str(bundle.parent / "assets"),
    ]
    for unit, scope in ((producer.DS_UNIT, "model_only"), (UNIT, "report_only_shared_model")):
        command = [*options, "--unit", unit, "--require-numeric-comparison", "--quiet"]
        if unit == UNIT:
            command.extend(("--provider-package", str(provider)))
        assert pkg.main(command) == 0
        generated = (out / unit / "migration-brief.md").read_text(encoding="utf-8")
        code, policy = pkg.pri.parse_brief_policy(generated, unit, scope)
        assert code is None and policy.numeric_obligation == "required"
        manifest = json.loads((out / unit / "package-manifest.json").read_bytes())
        assert manifest["construction_status"] == "ASSEMBLED"
        assert manifest["dispatch_readiness"]["status"] == "NOT_EVALUATED"
        assert manifest["dispatch_readiness"]["availability"] == "UNAVAILABLE"
        assert pkg.pri.verify_s1(out / unit).integrity.is_clean
    return provider, consumer


@pytest.mark.parametrize("reverse", [True])
def test_real_parsed_shared_provider_reaches_producer_handoff_and_binder(  # pylint: disable=too-many-locals
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reverse: bool
) -> None:
    """Use the unchanged TWB, real parser/producer and explicit cohort; no projection/source override."""
    bundle, oracle = producer._shared_bundle(tmp_path)
    reconcile = pkg.data_access.reconcile_package_data_access
    observations = []
    phase = ["producer"]

    def recorded(assessment, facts, **kwargs):
        result = reconcile(assessment, facts, **kwargs)
        observations.append((phase[0], assessment, facts, kwargs, result))
        return result

    monkeypatch.setattr(pkg.data_access, "reconcile_package_data_access", recorded)
    provider, consumer = _package_shared_pair(bundle, oracle, tmp_path / "out")
    manifest = json.loads((consumer / "package-manifest.json").read_bytes())
    assert (consumer / manifest["artifacts"]["asset"]).read_bytes() == (
        Path(__file__).parent / "fixtures" / "published_datasource.twb"
    ).read_bytes()
    spec = json.loads((consumer / "migration-spec.json").read_bytes())
    connection = spec["data_sources"][0]["connection"]
    assert (connection["class"], connection["powerbi_target"]) == ("sqlproxy", "live_source")
    expected_facts = pkg.data_access.PackageSpecFacts((), False, False, True, None)
    assert pkg.data_access.package_spec_facts(spec) == expected_facts
    roots = (consumer, provider) if reverse else (provider, consumer)
    roles = pkg.pri.verify_phase1_role_identity(roots)
    assert all(role.is_start_ready for role in roles)
    role = roles[roots.index(consumer)]
    assert (role.brief_policy.requested_scope, role.brief_policy.numeric_obligation) == (
        "report_only_shared_model",
        "required",
    )
    assert {dependency.provider_ordinal for dependency in role.dependencies} == {roots.index(provider)}
    handoff = role.data_access_handoff(consumer)
    assert isinstance(handoff, pkg.pri.PackageDataAccessHandoff)
    assert handoff.facts == expected_facts
    assert handoff.migration_spec.content == (consumer / "migration-spec.json").read_bytes()
    inherited = pkg.data_access.parse_data_access(handoff.data_access.content.decode("utf-8"))
    expected_reference = (
        "provider-ref:v1:sha256:" + hashlib.sha256(b"phase1-data-access/provider-unit/v1\0Shared_Extract").hexdigest()
    )
    assert inherited.to_json() == {
        **producer.LOCAL_PROJECTION,
        "state": "provider_inherited",
        "provider_unit": expected_reference,
        "provider_state": "local_import_ready",
        "effective_scope": "report_only_shared_model",
        "codes": ["provider-exact"],
    }

    def forbidden(*_args, **_kwargs):
        pytest.fail("the binder attempted to earn proof or reassemble the package")

    monkeypatch.setattr(pkg.data_access, "assess_data_access", forbidden)
    monkeypatch.setattr(pkg, "_assemble_unit", forbidden)
    phase[0] = "binder"
    provider_binding = pkg.bind_package(provider)
    assert provider_binding.exit_code == 0 and provider_binding.inspection.state == "NOT_APPLICABLE"
    before = [_files(root) for root in roots]
    result = pkg.bind_package(consumer, inspect=True, provider_packages=(provider,))
    assert (result.exit_code, result.inspection.state, result.inspection.validation) == (
        0,
        "NOT_APPLICABLE",
        "NOT_APPLICABLE",
    )
    assert result.inspection.authority.roots == (provider, consumer)
    assert before == [_files(root) for root in roots], "inspection must not rewrite either stored projection"
    consumer_checks = [row for row in observations if row[1].state == "provider_inherited"]
    assert {row[0] for row in consumer_checks} == {"producer", "binder"}
    for _phase, assessment, facts, arguments, accepted in consumer_checks:
        assert accepted is assessment and facts == expected_facts
        assert arguments["provider"][0] == expected_reference
        assert arguments["provider"][1].state == "local_import_ready"


@pytest.mark.parametrize("state,code,exit_code", [("blocked", "unknown-target", 1)])
def test_producer_and_binder_propagate_the_same_canonical_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str, code: str, exit_code: int
) -> None:
    package = _binding_package(tmp_path)
    manifest = json.loads((package / "package-manifest.json").read_bytes())
    before = _files(package)
    refused = pkg.data_access.parse_data_access(
        json.dumps(
            {
                **producer.LOCAL_PROJECTION,
                "state": state,
                "validation": "not_established",
                "effective_scope": None,
                "max_phase2_claim": "none",
                "codes": [code],
            }
        )
    )
    seen = []

    def reject(assessment, facts, **kwargs):
        assert assessment.state == "local_import_ready" and facts.all_flat
        assert kwargs["requested_scope"] == "model_and_report"
        seen.append(True)
        return refused

    monkeypatch.setattr(pkg.data_access, "reconcile_package_data_access", reject)
    assessment, _notes = pkg._assess_package_data_access(
        tmp_path / "bundle",
        package,
        manifest["data_sources"],
        gate_root=None,
        provider_packages=(),
    )
    assert assessment == refused and seen == [True]
    result = pkg.bind_package(package, inspect=True)
    assert (result.exit_code, result.codes, result.inspection) == (exit_code, ("binding_source_facts_mismatch",), None)
    assert seen == [True, True]
    assert _files(package) == before


def test_binder_consumes_issued_facts_without_reparsing_or_reclassification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _binding_package(tmp_path)
    inputs = pkg._binding_inputs((package,))
    before = _files(package)

    def forbidden(*_args, **_kwargs):
        pytest.fail("the binder reparsed or reclassified its issued handoff")

    monkeypatch.setattr(pkg.pfs, "parse_manifest_text", forbidden)
    monkeypatch.setattr(pkg.pri, "package_spec_facts", forbidden)
    monkeypatch.setattr(pkg.data_access, "package_spec_facts", forbidden)
    monkeypatch.setattr(pkg.data_access, "_classify_legs", forbidden)
    pkg._binding_access(inputs.packages[-1], inputs.roles[-1], package)
    assert _files(package) == before


@pytest.mark.parametrize("change", ["projection-key", "connection-identity", "missing-connection"])
@pytest.mark.parametrize("reverse", [True])
def test_selected_provider_cannot_borrow_a_projection_key_from_another_root(  # pylint: disable=too-many-locals
    tmp_path: Path, root: Path, change: str, reverse: bool
) -> None:
    selected = producer._direct_provider(tmp_path / "selected")
    other = producer._direct_provider(
        tmp_path / "other", luid=s2.WB_LUID, key=producer.OTHER_DIRECT_KEY, connection=authority.OTHER
    )
    consumer = producer._provider_consumer(tmp_path, selected)
    providers = (other, selected) if reverse else (selected, other)
    baseline = producer._assess_candidate(consumer, root, providers=providers)
    assert baseline.state == "provider_inherited" and baseline.source_keys == (producer.DIRECT_KEY,)
    if change == "projection-key":
        path = selected / "data-access.json"
        payload = json.loads(path.read_bytes())
        payload["source_keys"] = [producer.OTHER_DIRECT_KEY]
    else:
        path = selected / "migration-spec.json"
        payload = json.loads(path.read_bytes())
        if change == "connection-identity":
            payload["data_sources"][0]["connection"]["server"] = "other.example"
        else:
            del payload["data_sources"][0]["connection"]
    s2._write(path, payload)
    producer._reseal(selected)
    before = [_files(package) for package in (*providers, consumer)]
    roles = pkg.pri.verify_phase1_role_identity((*providers, consumer))
    assert all(role.is_start_ready for role in roles)
    assert {dependency.provider_ordinal for dependency in roles[-1].dependencies} == {providers.index(selected)}
    handoff = roles[providers.index(selected)].data_access_handoff(selected)
    assert isinstance(handoff, pkg.pri.PackageDataAccessHandoff)
    projection = pkg.data_access.parse_data_access(handoff.data_access.content.decode("utf-8"))
    assert projection.state == "live_unproven"
    assert projection.source_keys != handoff.facts.live_source_keys
    result = producer._assess_candidate(consumer, root, providers=providers)
    assert (result.state, result.codes, result.source_keys, result.provider_unit) == (
        "cannot_establish",
        ("provider-foreign",),
        (),
        None,
    )
    assert before == [_files(package) for package in (*providers, consumer)]
