"""
purpose: Acquire one assessed datasource in the same Tableau session as both metadata reads.
usage:   python scripts/download_model_source.py --run RUN --datasource-id UUID
internal-reason: Watched child of harvest_estate_assets.py; never an independent migration entry point.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType

import assess_estate
import harvest_estate_assets as harvest
from tableau_env import require, resolve_env, scrub_tree


def _fetcher() -> ModuleType:
    scripts = harvest.engine_scripts_dir()
    sys.path.insert(0, str(scripts))
    try:
        module = importlib.import_module("fetch_tds")
        if Path(module.__file__).resolve() != (scripts / "fetch_tds.py").resolve():
            raise ValueError("Unexpected download implementation")
        return module
    finally:
        sys.path.pop(0)


def _observe(site: assess_estate.Site, expected: dict) -> list:
    if site.site_id != expected["site_id"]:
        raise ValueError("Authenticated site mismatch")
    revision = expected["source_revision"]
    response = site.get(f"/sites/{expected['site_id']}/datasources/{revision['id']}", inventory=True)
    if not isinstance(response, dict):
        raise ValueError("Unavailable datasource")
    observed = harvest.source_revision(response.get("datasource"))
    if observed != revision or site.reauths:
        raise ValueError("Unverified datasource")
    return [site.site_id, observed]


def _download(site: assess_estate.Site, expected: dict, stage: Path, fetch_tds: ModuleType) -> list:
    site.sign_in()
    before = _observe(site, expected)
    fetch_tds.download_datasource(
        site.base,
        site.version,
        site.site_id,
        site.token,
        expected["source_revision"]["id"],
        include_extract=True,
        reauth=None,
        dest=stage,
        timeout=harvest.ENGINE_READ_TIMEOUT_SECONDS,
    )
    after = _observe(site, expected)
    if before != after:
        raise ValueError("Datasource changed")
    return after


def _acquire(root: Path, luid: str) -> str:
    env = resolve_env()
    require(env)
    expected = harvest.model_scope(root, luid, env)
    if any((root / "assets").iterdir()):
        raise ValueError("Expected empty assets directory")
    policy = assess_estate.HttpPolicy(
        rest_timeout=harvest.ENGINE_SIGNIN_TIMEOUT_SECONDS, max_attempts=1, allow_reauth=False
    )
    site = assess_estate.Site(env, policy, verify_site=True)
    fetch_tds = _fetcher()
    stage = root / harvest.MODEL_STAGE
    try:
        try:
            observed = _download(site, expected, stage, fetch_tds)
            identity, hits = scrub_tree(observed, site.scrub_text)
        finally:
            site.sign_out()
        if hits:
            raise ValueError("Redacted datasource identity")
        raw = stage.read_bytes()
        if not raw:
            raise ValueError("Empty download")
        observation = json.dumps(
            {"site_id": identity[0], "source_revision": identity[1], "sha256": hashlib.sha256(raw).hexdigest()},
            ensure_ascii=True,
        )
        if len(observation) >= harvest.OBSERVATION_LIMIT:
            raise ValueError("Oversize observation")
        name = expected["source_revision"]["name"]
        target = harvest.asset_path(root / "assets", "datasource", name, luid)
        fetch_tds.save_outputs(raw, str(target), name, kind="datasource")
        return observation
    finally:
        stage.unlink(missing_ok=True)


def main() -> int:
    """Only a bounded success record may leave this credential-aware process."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--datasource-id", required=True)
    args = parser.parse_args()
    try:
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            observation = _acquire(args.run, args.datasource_id)
    except (Exception, SystemExit):  # pylint: disable=broad-exception-caught
        return 1
    print(observation)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
