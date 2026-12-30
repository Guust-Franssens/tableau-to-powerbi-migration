"""
purpose: Acquire a provenance-stamped reference image of the SOURCE Tableau dashboard(s) for a
         migration, so pbi-report-builder can mimic the original and pbi-migration-validator can grade
         fidelity against immutable ground truth. See docs/reference-capture.md for the full design.
usage:   python scripts/capture_tableau_reference.py <tree>/<slug> [--bundle PATH] [--source PATH]
                                                       [--public-url URL --view NAME] [--force]

Providers, resolved by FITNESS (not availability):
  - manual              : user-dropped screenshots already in reference/ (implemented; validate + hash).
                          Runs FIRST and ALWAYS: dropping a file in is an explicit operator act, so no
                          automatic provider may quietly supersede it, and every candidate file is
                          accounted for - adopted, or named in the log with the reason it was not.
  - public_playwright   : Tableau Public only (implemented; needs --public-url + --view)
  - embedded_thumbnail  : extract thumbnails baked into the .twb (implemented; layout-hint only)
  - server_rest         : Tableau Server/Cloud REST image export (provider NOT wired; the transport is
                          implemented and live-tested in capture_tableau_oracle.py --images, which
                          calls the same /views/{id}/image?resolution=high endpoint. What is missing
                          here is the provider CONTRACT: the provenance manifest and state-pinning.)

Default is FAIL CLOSED: if nothing can produce a reference the script exits non-zero and asks for a
source, unless --structural-only is passed (which records a blocked manifest and cannot claim
visual fidelity). Secrets are read only from the environment, never from args/spec/logs.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import check_reference_readiness as readiness
import object_identity as oid
from current_artifact_revision import RevisionError, read_json
from package_unit import write_json
from reference_evidence import MANUAL_NAME_PREFIX as MANUAL_PREFIX
from reference_evidence import MIN_RENDER_EDGE, reference_candidate

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("capture-reference")

# Capabilities a provider's output is fit FOR (see docs/reference-capture.md). Only outputs carrying
# "validation_grade" may be used by the validator to sign off visual fidelity.
CAP_LAYOUT = "layout_grade"
CAP_TEXT = "text_readable"
CAP_STATE = "state_reproducible"
CAP_REVISION = "revision_bound"
CAP_VALIDATION = "validation_grade"

# Node/Playwright capture script. Kept inline so the tool is a single file; Chromium is already
# installed for this repo. Uses the documented Tableau-Public technique (domcontentloaded + explicit
# timeouts + dismiss OneTrust; Tableau Public never reaches networkidle).
_CAPTURE_JS = r"""
const { chromium } = require("playwright");
(async () => {
  const [url, out] = [process.argv[2], process.argv[3]];
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 }, deviceScaleFactor: 2 });
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(3000);
    for (const sel of ["#onetrust-reject-all-handler", "#onetrust-accept-btn-handler"]) {
      const b = await page.$(sel);
      if (b) { await b.click().catch(() => {}); break; }
    }
    await page.waitForTimeout(14000);
    await page.screenshot({ path: out, fullPage: true });
    console.log("OK");
  } catch (e) {
    console.log("ERR " + e.message);
    process.exitCode = 2;
  } finally {
    await browser.close();
  }
})();
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _png_dimensions(path: Path) -> dict[str, int] | None:
    """Read pixel width/height from a PNG's IHDR chunk without extra dependencies."""
    try:
        with path.open("rb") as handle:
            header = handle.read(24)
        if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            return None
        width, height = struct.unpack(">II", header[16:24])
        return {"w": width, "h": height, "dpr": 2}
    except OSError:
        return None


def _is_valid_png(path: Path) -> bool:
    """Did a GENERATED capture produce a real render? Size is a fair proxy *here* only.

    A Playwright run that lands on an error/consent page still writes a PNG, and that PNG is small.
    Do NOT reuse this for a file a human handed over - see `MIN_MANUAL_EDGE`.
    """
    return path.exists() and path.stat().st_size > 20000 and _png_dimensions(path) is not None


# A legible, mostly flat PNG can compress below 20 KB. Use readiness's pixel floor, not file size.
MIN_MANUAL_EDGE = MIN_RENDER_EDGE

# Files this toolkit itself writes into `reference/`. They are not failed manual candidates, so they
# must never appear in a rejection list - `capture_powerbi_pages.py` lands `powerbi-*.png` beside the
# operator's screenshots, and `manifest.json` is our own output.
_OUR_OUTPUT_NAMES = ("powerbi-",)

# Near-miss extensions: a file a human plausibly meant as a reference. Anything else in `reference/`
# (notes, JSON, a spreadsheet) is not a rejected candidate and is not reported.
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic"})


@dataclass(frozen=True)
class ManualScan:
    """Every candidate file in `reference/`, accounted for: adopted, or rejected WITH a reason."""

    adopted: list[Path] = field(default_factory=list)
    rejected: list[tuple[Path, str]] = field(default_factory=list)


def _slug_for(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "dashboard"


def _source_workbook(slug_dir: Path) -> Path | None:
    found = [
        path
        for sub in ("source", "in")
        for path in (slug_dir / sub).glob("*")
        if path.suffix.lower() in {".twb", ".twbx"} and path.is_file()
    ]
    if len(found) > 1:
        raise ValueError("More than one workbook found. Select the exact workbook with --source.")
    return next(iter(found), None)


def _spec_objects(slug_dir: Path) -> dict:
    spec = slug_dir / "migration-spec.json"
    if not spec.is_file():
        return {}
    try:
        data = json.loads(spec.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _dashboard_names(slug_dir: Path) -> list[str]:
    return [d.get("name", "dashboard") for d in _spec_objects(slug_dir).get("dashboards", [])]


def _identities(slug_dir: Path, workbook: Path | None) -> list[oid.ObjectIdentity]:
    """Only a workbook can establish page candidates. A legacy spec can supply names and kinds."""
    if workbook:
        return [
            oid.ObjectIdentity(obj.kind, obj.name)
            for obj in readiness.source_objects(workbook) or []
            if obj.name.strip()
        ]
    spec = _spec_objects(slug_dir)
    return [
        identity
        for kind in ("dashboard", "worksheet")
        for obj in spec.get(f"{kind}s") or []
        if isinstance(obj, dict) and (identity := oid.ObjectIdentity.from_engine(kind, obj.get("name")))
    ]


def capture_public_playwright(public_url: str, view: str, out_path: Path) -> dict | None:
    """Capture a Tableau PUBLIC view via headless Chromium. Returns a state-record dict or None."""
    node = shutil.which("node")
    if not node:
        log.error("node not found on PATH - cannot run the Playwright provider")
        return None
    url = f"https://public.tableau.com/views/{public_url}/{view}?:showVizHome=no&:embed=y"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tmp:
        tmp.write(_CAPTURE_JS)
        js_path = tmp.name
    try:
        proc = subprocess.run(
            [node, js_path, url, str(out_path)],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        log.info("playwright: %s", (proc.stdout or proc.stderr).strip()[:200])
    except subprocess.TimeoutExpired:
        log.error("playwright capture timed out for %s", url)
        return None
    finally:
        Path(js_path).unlink(missing_ok=True)
    if not _is_valid_png(out_path):
        log.error("playwright produced no valid PNG (likely an error/consent page, not the viz)")
        return None
    return {
        "provider": "public_playwright",
        # A public full-page scrape is a good layout/text reference but NOT validation-grade ground
        # truth (canvas render, page chrome, single default state).
        "capabilities": [CAP_LAYOUT, CAP_TEXT],
    }


def extract_embedded_thumbnail(twb_or_twbx: Path, out_dir: Path) -> list[dict] | None:
    """Extract <thumbnails> images baked into a .twb/.twbx. Layout hint only; low-res and possibly stale."""
    try:
        if twb_or_twbx.suffix.lower() == ".twbx":
            with zipfile.ZipFile(twb_or_twbx) as archive:
                members = [n for n in archive.namelist() if n.lower().endswith(".twb")]
                if not members:
                    return None
                xml = archive.read(members[0]).decode("utf-8", "ignore")
        else:
            xml = twb_or_twbx.read_text(encoding="utf-8", errors="ignore")
    except (OSError, zipfile.BadZipFile):
        return None
    thumbs = re.findall(r"<thumbnail\b[^>]*\bname='([^']+)'[^>]*>\s*([A-Za-z0-9+/=\s]+?)\s*</thumbnail>", xml)
    if not thumbs:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    for name, payload in thumbs:
        try:
            raw = base64.b64decode("".join(payload.split()))
        except (ValueError, TypeError):
            continue
        target = out_dir / f"{_slug_for(name)}.png"
        target.write_bytes(raw)
        records.append({"name": name, "image": target, "provider": "embedded_thumbnail", "capabilities": [CAP_LAYOUT]})
    return records or None


def _manual_rejection(path: Path) -> str | None:
    """Why this screenshot cannot serve as a reference, or None when it is fit to adopt."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"unreadable ({exc.strerror or exc})"
    if size == 0:
        return "empty file (0 bytes) - the export did not write anything"
    dims = _png_dimensions(path)
    if dims is None:
        return "not a readable PNG (no PNG signature/IHDR) - re-export or re-save it as a real .png"
    if min(dims["w"], dims["h"]) < MIN_MANUAL_EDGE:
        return f"{dims['w']}x{dims['h']} px is below the {MIN_MANUAL_EDGE}px legibility floor"
    return None


def _manual_image(name: str, allow_bare: bool) -> bool:
    """Use the same loose-file boundary for discovery and existing manifest refresh."""
    name = name.lower()
    if "/" in name or "\\" in name or name.startswith(_OUR_OUTPUT_NAMES):
        return False
    return Path(name).suffix == ".png" and (allow_bare or name.startswith(MANUAL_PREFIX))


def collect_manual(reference_dir: Path, reserved: set[Path] | None = None, *, allow_bare: bool = False) -> ManualScan:
    """Scan case-insensitively on every platform and report near misses, not other providers' files."""
    scan = ManualScan()
    if not reference_dir.is_dir():
        return scan
    for path in sorted(reference_dir.iterdir()):
        if not path.is_file() or (reserved and path in reserved):
            continue
        name = path.name.lower()
        if name.startswith(_OUR_OUTPUT_NAMES) or name == "manifest.json":
            continue
        if not _manual_image(name, allow_bare):
            if name.startswith(MANUAL_PREFIX) or path.suffix.lower() in _IMAGE_SUFFIXES:
                reason = f"'{path.suffix}' is not read - export the page as .png"
                if path.suffix.lower() == ".png":
                    reason = f"standalone capture expects {MANUAL_PREFIX}<page>.png"
                scan.rejected.append((path, reason))
            continue
        reason = _manual_rejection(path)
        if reason is None:
            scan.adopted.append(path)
        else:
            scan.rejected.append((path, reason))
    return scan


def capture_server_rest(_slug_dir: Path) -> list[dict] | None:
    """NOT WIRED: Tableau Server/Cloud REST image export. The transport already exists elsewhere.

    ``capture_tableau_oracle.py --images`` calls the same ``/views/{id}/image?resolution=high``
    endpoint against a live site, with ``401002`` re-auth, classified transient/credential failures
    and jittered backoff. Do not reimplement it here; what is missing is this provider's *contract*.
    """
    raise NotImplementedError(
        "server_rest is not wired into this provider chain -- but the REST image transport IS "
        "implemented and live-tested. Use: python scripts/capture_tableau_oracle.py --out <dir> --images "
        "(same /views/{id}/image?resolution=high endpoint, with retry/re-auth hardening). "
        "What is still missing HERE is the provider contract, not the endpoint: the provenance "
        "manifest (layout_grade/text_readable/state_reproducible/revision_bound/validation_grade, "
        "without which the validator will not grade visual fidelity) and state-pinning via "
        "?vf_<field>=<value>. See docs/reference-capture.md and issue #194."
    )


def _dashboard_record(name: str, image: Path, reference_dir: Path, state_rec: dict) -> dict:
    dims = _png_dimensions(image) or {}
    state = {
        "state_slug": "default",
        "state": {},  # TODO: pin from parser parameter defaults (see docs/reference-capture.md)
        "image": str(image.relative_to(reference_dir)).replace("\\", "/"),
        "provider": state_rec["provider"],
        "capabilities": state_rec["capabilities"],
        "dimensions": dims,
        "sha256": _sha256(image),
        "numeric_oracle": None,
    }
    # Only ever WRITTEN when it was established. `_entry_scope` reads `view_type` as an override of
    # the provider's default scope, so emitting a placeholder here would be a claim, not a record.
    if state_rec.get("view_type"):
        state["view_type"] = state_rec["view_type"]
    return {"name": name, "states": [state]}


def _matches(name: str, objects: list[oid.ObjectIdentity], kind: str | None) -> list[oid.ObjectIdentity]:
    """Use the reader's actual aliases, including the literal name before prefix removal."""
    index = oid.CandidateIndex()
    for scope in (kind,) if kind else ("dashboard", "worksheet"):
        index.add(reference_candidate({"name": name}, {"provider": "manual", "view_type": scope}), name)
    return [obj for obj in objects if index.resolve(obj).outcome == oid.UNIQUE]


def _manual_capabilities(args: argparse.Namespace) -> list[str]:
    """Retain the explicit standalone assertion, never infer it from a file or a previous capture."""
    if getattr(args, "manual_validation_grade", False):
        log.warning("--manual-validation-grade records YOUR assertion, not independent verification.")
        return [CAP_LAYOUT, CAP_TEXT, CAP_VALIDATION]
    return [CAP_LAYOUT, CAP_TEXT]


def _manual_records(
    reference_dir: Path, objects: list[oid.ObjectIdentity], args: argparse.Namespace, reserved: set[Path]
) -> tuple[dict[Path, dict], set[str]]:
    """Keep unresolved images untyped. A kind assertion cannot choose between two page names."""
    scan = collect_manual(reference_dir, reserved, allow_bare=bool(args.bundle))
    for path, reason in scan.rejected:
        log.error("REJECTED, not missing: %s: %s", path.name, reason)
    assignments = {}
    for img in scan.adopted:
        hits = _matches(img.stem, objects, args.manual_object_type)
        assignments[img] = hits[0] if len(hits) == 1 else None

    records = {}
    unmapped = set()
    capabilities = _manual_capabilities(args)
    for img, obj in assignments.items():
        # Writing the exact source spelling can itself introduce a second prefix alias.
        if obj and list(assignments.values()).count(obj) == 1 and _matches(obj.name, objects, obj.kind) == [obj]:
            kind = obj.kind
        else:
            kind = args.manual_object_type if not _matches(img.stem, objects, None) else None
            unmapped.add(img.name)
        records[Path(img.name)] = _dashboard_record(
            obj.name if obj else img.stem,
            img,
            reference_dir,
            {"provider": "manual", "capabilities": capabilities, "view_type": kind},
        )
    return records, unmapped


def _refresh_assignment(
    entry: dict, state: dict, record: dict, unmapped: set[str], objects: list[oid.ObjectIdentity]
) -> tuple[dict, dict]:
    """A filename must not silently supersede a prior explicit page assignment."""
    fresh = record["states"][0]
    image = fresh["image"]
    prior_stem = Path(state["image"]).stem
    state = {**state, "image": image}
    if entry["name"] not in (prior_stem, record["name"]) or (
        image in unmapped
        and "view_type" not in fresh
        and reference_candidate(entry, state).kind != readiness.KIND_UNKNOWN
    ):
        if fresh["sha256"] != state["sha256"]:
            raise ValueError(f"{image} changed. Which Tableau page does it show? Confirm the mapping before updating.")
        if len(_matches(entry["name"], objects, reference_candidate(entry, state).kind)) == 1:
            unmapped.discard(image)
        else:
            unmapped.add(image)
        return entry, state
    if fresh["sha256"] != state["sha256"]:
        return record, fresh
    if reference_candidate(entry, state).kind != reference_candidate(record, fresh).kind:
        if "object_type" in entry or "view_type" in entry or "object_type" in state:
            raise ValueError(f"Cannot change the existing assignment of {image} automatically.")
        state.pop("view_type", None)
        if "view_type" in fresh:
            state["view_type"] = fresh["view_type"]
    return {**entry, "name": record["name"]}, state


def _merge_manual(
    previous: list[dict],
    current: dict[Path, dict],
    unmapped: set[str],
    objects: list[oid.ObjectIdentity],
    *,
    allow_bare: bool,
) -> list[dict]:
    """Replace only loose manual files managed by this scan, not a provider's other states."""
    result = []
    seen = set()
    for entry in previous:
        if not isinstance(entry["states"], list) or not entry["states"]:
            raise ValueError("Cannot update a manifest with missing states.")
        kept = []
        for state in entry["states"]:
            image = state["image"]
            if state["provider"] != "manual" or not _manual_image(image, allow_bare):
                kept.append(state)
                continue
            key = Path(image)
            if key in seen:
                raise ValueError(f"Multiple states use {image}. Check the mapping before updating references.")
            seen.add(key)
            record = current.pop(key, None)
            if not record:
                log.warning("No usable screenshot at %s; removing its stale reference.", image)
                continue
            refreshed, updated = _refresh_assignment(entry, state, record, unmapped, objects)
            if refreshed != entry:
                result.append({**refreshed, "states": [updated]})
            else:
                kept.append(updated)
        if kept:
            result.append({**entry, "states": kept})
    return result


def _run_providers(args: argparse.Namespace, reference_dir: Path, workbook: Path | None, slug_dir: Path) -> list[dict]:
    """Only an initial capture or explicit rebuild may run automatic providers."""
    public_records: list[dict] = []
    if args.public_url and args.view:
        dashboards = _dashboard_names(slug_dir) or ["dashboard"]
        out = reference_dir / _slug_for(dashboards[0]) / "default.png"
        state_rec = capture_public_playwright(args.public_url, args.view, out)
        if state_rec:
            public_records.append(_dashboard_record(dashboards[0], out, reference_dir, state_rec))
    if not public_records and workbook:
        thumbnails = [
            _dashboard_record(rec["name"], rec["image"], reference_dir, rec)
            for rec in extract_embedded_thumbnail(workbook, reference_dir / "_thumbnails") or []
        ]
        if thumbnails:
            log.warning("using embedded thumbnails - LAYOUT HINT ONLY, not validation-grade")
            return thumbnails
    return public_records


def _capture_requested_server(slug_dir: Path) -> tuple[int, list[dict] | None]:
    """Run an explicit Server capture request; return an exit code plus records on success."""
    try:
        server_records = capture_server_rest(slug_dir)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.error("Server capture requested (--server-rest) but: %s", exc)
        return 3, None
    if not server_records:
        log.error("Server capture requested (--server-rest) but no records were returned")
        return 3, None
    return 0, server_records


def _bundle_unit(bundle: Path, workbook: Path, reference: Path) -> dict | None:
    report = readiness.scan(bundle, explicit_source=workbook, reference_dir=reference)
    if report["package_readiness"] or report["units_scanned"] != 1:
        log.warning("Cannot identify one workbook report. Check the selected conversion bundle.")
        return None
    unit = report["units"][0]
    if not unit["pages"] or unit["source"] != str(workbook):
        log.warning("Cannot establish visible pages: %s", unit["detail"])
        return None
    return unit


def _skip_covered(current: dict[Path, dict], unit: dict) -> None:
    covered = {
        (page["source_type"], page["source_object"])
        for page in unit["pages"]
        if page["readiness"] == readiness.READY and page["evidence"] == "present"
    }
    for image, entry in list(current.items()):
        if (reference_candidate(entry, entry["states"][0]).kind, entry["name"]) in covered:
            log.info("Not adding %s: %s already has a reference.", image, entry["name"])
            del current[image]


def _capture(args: argparse.Namespace, slug_dir: Path, workbook: Path | None) -> tuple[bool, bool]:
    """Refresh manual screenshots without rebuilding or rebinding earlier evidence."""
    reference = slug_dir / "reference"
    path = reference / "manifest.json"
    digest = _sha256(workbook) if workbook else None
    existing = path.exists() and not args.force
    manifest = (
        read_json(path) if existing else {"captured_at": _utcnow(), "source_workbook_sha256": digest, "dashboards": []}
    )
    previous = manifest["dashboards"]
    if manifest["source_workbook_sha256"] != digest or manifest.get("synthetic") or not isinstance(previous, list):
        raise ValueError("Existing references do not belong to this workbook. Keep them separate.")
    reserved = {
        reference / state["image"] for entry in previous for state in entry["states"] if state["provider"] != "manual"
    }
    if existing and not digest and reserved:
        raise ValueError("Cannot establish the workbook for the existing provider records.")
    if existing and args.manual_validation_grade:
        raise ValueError("An existing manifest cannot be promoted. An explicit standalone rebuild requires --force.")
    objects = _identities(slug_dir, workbook)
    current, unmapped = _manual_records(reference, objects, args, reserved)
    records = _merge_manual(previous, current, unmapped, objects, allow_bare=bool(args.bundle))
    if unmapped:
        log.warning("Which Tableau page does each of these files show? %s", ", ".join(sorted(unmapped)))
    if current and args.bundle and workbook and not args.force:
        if unit := _bundle_unit(args.bundle, workbook, reference):
            _skip_covered(current, unit)
    records.extend(current.values())
    if not existing and (not args.bundle or args.public_url):
        records.extend(_run_providers(args, reference, workbook, slug_dir))
    if records != previous or (not existing and args.structural_only):
        write_json(path, {**manifest, "dashboards": records}, atomic=True)
    return bool(records), bool(unmapped)


def _request_screenshots(bundle: Path, workbook: Path, reference: Path) -> bool:
    """Only readiness can establish coverage; only emitted pages establish visibility."""
    unit = _bundle_unit(bundle, workbook, reference)
    if not unit:
        return False
    visibility, problems = readiness.page_map(Path(unit["report"]))
    if problems:
        log.warning("Cannot establish visible pages: %s", problems[0])
        return False
    missing = [
        page["source_object"]
        for page in unit["pages"]
        if visibility.get(page["page_id"]) == "AlwaysVisible" and page["readiness"] == readiness.BLIND
    ]
    if missing:
        log.warning(
            "Please save one full-page Tableau screenshot for each page below in %s as <page>.png:\n%s",
            reference,
            "\n".join(f'{i}. "{name}"' for i, name in enumerate(missing, 1)),
        )
    if sum(page["readiness"] != readiness.READY for page in unit["pages"]) > len(missing):
        log.warning("Reference readiness also reports hidden, unverified or unconverted pages.")
    return unit["status"] == readiness.STATUS_READY


def resolve_and_capture(args: argparse.Namespace) -> int:
    """Acquisition is not a readiness verdict; partial captures may still need screenshots."""
    slug_dir = Path(args.slug_dir).resolve()
    if not slug_dir.is_dir():
        raise ValueError(f"not a directory: {slug_dir}")
    reference_dir = slug_dir / "reference"
    workbook = args.source.resolve() if args.source else _source_workbook(slug_dir)
    if args.bundle and not workbook:
        raise ValueError("Cannot establish visible pages without the workbook. Supply its path with --source.")
    if workbook and (not workbook.is_file() or workbook.suffix.lower() not in {".twb", ".twbx"}):
        raise ValueError("Select an existing .twb or .twbx with --source.")

    # A requested-but-unavailable Server must HALT, not silently fall through to a lower-fidelity
    # source. Merely inheriting credentials from an unrelated `.env` is not a capture request.
    if args.server_rest and not args.structural_only:
        status, server_records = _capture_requested_server(slug_dir)
        if status:
            return status
        write_json(
            reference_dir / "manifest.json",
            {
                "captured_at": _utcnow(),
                "source_workbook_sha256": _sha256(workbook) if workbook else None,
                "dashboards": server_records,
            },
            atomic=True,
        )
        return 0

    captured, needs_mapping = _capture(args, slug_dir, workbook)
    if args.bundle and workbook:
        reference_dir.mkdir(exist_ok=True)
        if not needs_mapping and _request_screenshots(args.bundle, workbook, reference_dir):
            return 0
    elif not args.structural_only:
        log.info("To identify missing visible pages, provide the source workbook and its conversion --bundle.")
    if captured:
        return 0
    if args.structural_only:
        log.warning("STRUCTURAL-ONLY: no reference image. Visual fidelity cannot be claimed.")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Acquire a provenance-stamped Tableau reference image.")
    parser.add_argument("slug_dir", help="path to <tree>/<slug> (e.g. migrations/workbooks/my-dash)")
    parser.add_argument("--bundle", type=Path, help="single-workbook conversion bundle for visible page requests")
    parser.add_argument("--source", type=Path, help="exact .twb or .twbx (otherwise discovered in source/ or in/)")
    parser.add_argument("--public-url", help="Tableau Public workbookRepoUrl (demo provider)")
    parser.add_argument(
        "--env", type=Path, default=Path(".env"), help="git-ignored KEY=VALUE credentials (default .env)"
    )
    parser.add_argument("--server-rest", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--view", help="Tableau Public view name (with --public-url)")
    parser.add_argument(
        "--structural-only", action="store_true", help="proceed without a reference (cannot claim visual fidelity)"
    )
    parser.add_argument("--force", action="store_true", help="rebuild from scratch, discarding prior records")
    parser.add_argument("--manual-validation-grade", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--manual-object-type",
        choices=("dashboard", "worksheet"),
        help="declare screenshot kind only; it cannot establish the page name or change the grade",
    )
    args = parser.parse_args(argv)

    if args.manual_validation_grade and args.bundle:
        parser.error("Bundle screenshots are layout and text only. A manual assertion cannot certify them.")
    try:
        return resolve_and_capture(args)
    except (OSError, RevisionError, KeyError, TypeError, ValueError) as exc:
        log.error("Cannot update references: %s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
