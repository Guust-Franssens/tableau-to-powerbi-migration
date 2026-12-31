"""
purpose: Embed an independent review's paired Tableau and Desktop PNGs in one private offline page.
usage:   python scripts/make_visual_review.py <package> --preview <preview.json> [--judgement <review.json>]
         python scripts/make_visual_review.py <package> --receipt-sha256 <H> [--check <check-unit.json>]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import current_artifact_revision as revision
import iteration_receipt as receipt
from bundle_corpus import is_reparse_entry
from harvest_estate_assets import refuse_unignored_output
from work_dirs import check_run_location

TEMPLATE = Path(__file__).with_name("visual_review.html")
FILE = "comparison.html"


def _png(path: Path, digest: str | None = None) -> str:
    blob = path.read_bytes()
    if digest is not None and hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError("review image changed")
    receipt.assert_png(blob)
    return "data:image/png;base64," + base64.b64encode(blob).decode("ascii")


def _preview(path: Path, report: Path, pages: list[revision.PageInventory]) -> dict[str, str]:
    """Use Desktop's page IDs, not filename guesses or the order screenshots arrived in."""
    files, _ = revision.tree_files(path.parent)
    data = receipt.read_strict_json(path)["data"]
    if not isinstance(data, dict) or data["host"] != "desktop":
        raise ValueError("expected a Desktop preview result")
    if (
        data["ok"] is not True
        or data["status"] != "ok"
        or data.get("failures")
        or Path(data["report"]["folder"]) != report
    ):
        raise ValueError("expected a successful Desktop capture of this report")
    names = {page.page_id: page.display_name for page in pages}
    images = {}
    seen = set()
    for row in data["screenshots"]:
        key, image = row["page"], Path(row["path"])
        if key in images or key not in names or row["pageDisplayName"] != names[key]:
            raise ValueError("unmatched or repeated Desktop page")
        if files.get(image.name) != image or image.suffix.lower() != ".png" or image.stat().st_nlink != 1:
            raise ValueError("expected a PNG beside the preview response")
        if image in seen:
            raise ValueError("multiple pages refer to the same Desktop image")
        seen.add(image)
        images[key] = _png(image)
    return images


def _completed(check: Path, target: receipt.PackageTarget, iteration: receipt.Iteration) -> bool:
    """Display the existing all-scope result only for the pinned package snapshot."""
    result = receipt.read_strict_json(check)
    return (
        iteration.payload["mode"] == receipt.MODE_SIGN_OFF
        and iteration.payload["schema_version"] in (3, 4)
        and iteration.payload["generated"]["scope"] == "all_pages"
        and result["status"] == "COMPLETE"
        and result["scope"] == "all"
        and result["exit_code"] == 0
        and Path(result["target"]) == target.root
        and any(
            row["id"] == "finalized"
            and row["status"] == "PASS"
            and row["receipt_sha256"] == iteration.receipt_sha256
            and row["package_revision"] == iteration.payload["generated"]["artifact"]["package_revision"]
            for row in result["checks"]
        )
    )


def _capture(
    args: argparse.Namespace, target: receipt.PackageTarget, pages: list[revision.PageInventory]
) -> tuple[dict[str, str], dict[str, Any], bool]:
    if args.preview:
        images = _preview(args.preview.absolute(), target.report_dir, pages)
        judgement = receipt.read_strict_json(args.judgement) if args.judgement else {}
        receipt.assert_shareable(judgement)
        return images, judgement, False
    iteration = receipt.read_chain(target.root, args.receipt_sha256)[-1]
    images = {
        row["page_id"]: _png(iteration.directory / row["powerbi"]["path"], row["powerbi"]["sha256"])
        for row in iteration.payload["generated"]["pages"]
        if row["powerbi"]["capture"]["converged"]
    }
    return images, iteration.payload["judgement"], bool(args.check and _completed(args.check, target, iteration))


def _review(args: argparse.Namespace, target: receipt.PackageTarget) -> dict[str, Any]:
    pages = receipt.report_inventory(target.report_dir)
    references = receipt.tableau_matches(target, pages)
    images, judgement, complete = _capture(args, target, pages)
    receipt.assert_shareable([page.display_name for page in pages])
    scores = {row["page_id"]: row.get("fidelity_score") for row in judgement.get("pages", [])}
    if len(scores) != len(judgement.get("pages", [])) or not scores.keys() <= references.keys():
        raise ValueError("ambiguous review page")
    findings = [item for item in judgement.get("findings", []) if item["status"] != receipt.FINDING_RESOLVED]
    output = []
    for page in pages:
        match = references[page.page_id]
        source = None
        if match and match["path"].lower().endswith(".png"):
            source = _png(target.root / match["path"], match["sha256"])
        score = scores.get(page.page_id) if source and page.page_id in images else None
        if score is not None and (not isinstance(score, int) or isinstance(score, bool) or not 1 <= score <= 5):
            raise ValueError("expected a page score from 1 to 5")
        output.append(
            {
                "name": page.display_name,
                "tableau": source,
                "powerbi": images.get(page.page_id),
                "score": score,
                "notes": [item["detail"] for item in findings if item["page_id"] in (page.page_id, None)],
            }
        )
    paired = sum(bool(page["tableau"] and page["powerbi"]) for page in output)
    if not paired:
        raise ValueError("no paired PNGs available")
    return {
        "pages": output,
        "paired": paired,
        "validated": complete and paired == len(output),
        "created": datetime.now(timezone.utc).strftime("%d %b %Y · %H:%M UTC"),
    }


def _publish(package: Path, payload: dict[str, Any]) -> Path:
    run = package.parent.parent
    if (
        package.parent.name != "packages"
        or not check_run_location(receipt.read_strict_json(run / "run.json"), run).is_intact
    ):
        raise ValueError("expected an original run and packages/<unit> directory")
    directory = run / "deliverables" / package.name
    pending = f".{FILE}.tmp"
    for folder in (directory.parent, directory):
        folder.mkdir(exist_ok=True)
        if is_reparse_entry(folder.lstat()):
            raise ValueError("redirected review directory")
    if refuse_unignored_output(directory, None, artifacts=(FILE, pending), hint="Keep the review private."):
        raise ValueError("unsafe review destination")
    # Untrusted captions and findings are data, never HTML or executable script.
    data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__REVIEW_DATA__", data)
    path = directory / FILE
    temporary = directory / pending
    stream = temporary.open("x", encoding="utf-8")
    try:
        with stream:
            stream.write(html)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def main(argv: list[str] | None = None) -> int:
    """Create a presentation artifact, never change a migration verdict or open Desktop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--preview", type=Path, help="Desktop --all-pages JSON beside its PNGs")
    source.add_argument("--receipt-sha256", help="caller-held final receipt H")
    parser.add_argument("--judgement", type=Path, help="draft page scores and findings for this preview")
    parser.add_argument("--check", type=Path, help="matching all-scope check_unit JSON for a pinned receipt")
    args = parser.parse_args(argv)
    if (args.check and args.preview) or (args.judgement and not args.preview):
        parser.error("--check requires a receipt; --judgement requires a preview")
    try:
        target = receipt.resolve_package(args.package.absolute())
        payload = _review(args, target)
        path = _publish(target.root, payload)
    except (receipt.ReceiptError, revision.RevisionError, OSError, ValueError, TypeError, KeyError) as exc:
        print(
            f"Visual review unavailable ({getattr(exc, 'code', type(exc).__name__)}). "
            "Check the selected package, captures and private output.",
            file=sys.stderr,
        )
        return 1
    print(f"Visual review: {payload['paired']}/{len(payload['pages'])} paired. {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
