"""
purpose: Project recorded permission rules for the private Atlas panel, not effective access.
usage:   Called by atlas_library.py for an admitted assessment; never opens a Tableau connection.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import assessment_report

# Only these Tableau capability names can reach the renderer. Unknown rules are counted, not inferred.
CAPABILITIES = frozenset(
    "Read Write Delete ChangePermissions ProjectLeader InheritedProjectLeader WebAuthoring Connect "
    "ExportData ExportImage ViewUnderlyingData ExportXml Filter AddComment ViewComments ShareView "
    "ViewRemote ContentAdmin SaveAs Download FullDataQuery WriteFullDataQuery".split()
)


def _subjects(db: sqlite3.Connection) -> tuple[dict, list[dict]]:
    """Use snapshot-local indexes, keeping user and group identifiers off the wire."""
    keys = {}
    subjects = []
    for key, name, domain, members in db.execute("SELECT luid, name, domain, members FROM grp ORDER BY luid"):
        if not isinstance(key, str) or not key or ("group", key) in keys:
            raise ValueError("Ambiguous group")
        keys["group", key] = len(subjects)
        label = assessment_report._project_label(name) if isinstance(name, str) else None  # pylint: disable=protected-access
        subjects.append(
            {
                "kind": "group",
                "name": label,
                "local": domain == "local",
                "members": members if isinstance(members, int) and members >= 0 else None,
            }
        )
    return keys, subjects


def _rules(db: sqlite3.Connection, plan: dict) -> dict:
    keys, subjects = _subjects(db)
    listed = len(subjects)
    objects = {
        "project": {p["luid"] for p in plan["project_tree"] if p["luid"]},
        "workbook": {b["luid"] for b in plan["workbooks"]},
    }
    rules = []
    omitted = 0
    for kind, target, who, key, capability, mode in db.execute(
        "SELECT object_type, object_luid, grantee_type, grantee_luid, capability, mode FROM permission"
    ):
        valid_subject = who in ("user", "group") and isinstance(key, str) and key
        if (
            not valid_subject
            or target not in objects.get(kind, ())
            or capability not in CAPABILITIES
            or mode not in ("Allow", "Deny")
        ):
            omitted += 1
            continue
        if (who, key) not in keys:
            keys[who, key] = len(subjects)
            subjects.append({"kind": who, "name": None})
        rules.append((kind, target, keys[who, key], capability, mode))
    return {
        "subjects": subjects,
        "listedGroups": listed,
        "groupsPartial": bool(db.execute("SELECT 1 FROM listing_error WHERE listing='groups' LIMIT 1").fetchone()),
        "locked": [
            key
            for key, policy in db.execute("SELECT luid, content_permissions FROM project")
            if key in objects["project"] and (policy == "Locked" or (policy or "").startswith("LockedToProject"))
        ],
        "rules": rules,
        "omitted": omitted,
    }


def access_snapshot(path: Path, plan: dict) -> dict:
    """A missing or incompatible detail schema must not invalidate an otherwise usable assessment."""
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
            if db.execute("SELECT assessed_at FROM assessment_run").fetchall() != [(plan["assessed_at"],)]:
                return {"unavailable": True}
            return _rules(db, plan)
    except (sqlite3.Error, ValueError):
        return {"unavailable": True}
