"""Generate a tiny synthetic migration run for the canvas tests and demo (no customer data).

usage: python make_synthetic_run.py <empty-output-dir> [--assessment]   # prints the absolute run folder
Reuses the producer's own test helpers so the shape cannot drift from run_status.py.
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "scripts"))

import test_run_status as helpers  # noqa: E402  # pylint: disable=wrong-import-position


def main(out: str, *, assessment: bool = False) -> None:
    """Build the requested synthetic run without contacting Tableau."""
    run = helpers._run(Path(out))  # pylint: disable=protected-access
    manifest = run / "run.json"
    record = json.loads(manifest.read_text(encoding="utf-8"))
    record["scope"] = {
        "kind": "site" if assessment else "project",
        "server": "https://tableau.example.invalid",
        "site": "synthetic",
        "display": "synthetic" if assessment else "Customers",
        "selection": {"project": None if assessment else "Customers", "workbook": None},
    }
    record["assessment_scope"] = "site" if assessment else "catalogue"
    if assessment:
        import test_assessment_report as fixtures  # pylint: disable=import-outside-toplevel

        record.update(intent="assessment", assessment_html=False)
        fixtures._write_full(run / "assessment", collector=fixtures._collector())  # pylint: disable=protected-access
    else:
        helpers._report(run, ("Alpha Sales", "Beta Finance"), ("Shared Source",))  # pylint: disable=protected-access
        helpers._package(run / "packages" / "Alpha Sales", unit="Alpha Sales")  # pylint: disable=protected-access
    manifest.write_text(json.dumps(record), encoding="utf-8")
    print(run)


if __name__ == "__main__":
    main(sys.argv[1], assessment="--assessment" in sys.argv[2:])
