"""Generate a tiny synthetic migration run for the canvas tests and demo (no customer data).

usage: python make_synthetic_run.py <empty-output-dir>   # prints the absolute run folder
Reuses the producer's own test helpers so the shape cannot drift from run_status.py.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "scripts"))

import test_run_status as helpers  # noqa: E402  # pylint: disable=wrong-import-position


def main(out: str) -> None:
    run = helpers._run(Path(out))  # pylint: disable=protected-access
    helpers._report(run, ("Alpha Sales", "Beta Finance"), ("Shared Source",))  # pylint: disable=protected-access
    helpers._package(run / "packages" / "Alpha Sales", unit="Alpha Sales")  # pylint: disable=protected-access
    print(run)


if __name__ == "__main__":
    main(sys.argv[1])
