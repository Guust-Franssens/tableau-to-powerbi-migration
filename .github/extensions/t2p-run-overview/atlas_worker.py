"""
purpose: Give an Atlas job and its console descendants a single hidden Windows console.
usage:   python -B atlas_worker.py plan | assess SESSION_UUID (panel only; request on stdin)
"""

import argparse
import subprocess
import sys
import uuid
from pathlib import Path


def main() -> int:
    """Preserve the panel pipes, but don't let each stage allocate a visible terminal."""
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("plan", "assess"))
    parser.add_argument("session", nargs="?", type=uuid.UUID)
    args = parser.parse_args()
    if (args.job == "assess") != bool(args.session):
        parser.error("Only assessment requires a session ID")
    folder = Path(__file__).parent
    command = [sys.executable, "-B"]
    if args.job == "plan":
        command.append(str(folder / "atlas_plan.py"))
    else:
        command.extend([str(folder / "assess_site.py"), "assess", str(args.session)])
    # windowsHide applies only to Node's direct child. A detached child has no
    # console for PowerShell, Python and the engine's own helpers to inherit.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return subprocess.run(
        command,
        startupinfo=startup,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        stdin=sys.stdin,
        stdout=sys.stdout,
        stderr=sys.stderr,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
