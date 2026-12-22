"""Export approved Grafana product objects from immutable template seed copies."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing

from policy import SEED_FILES
from source_io import fail, file_digest, source_at
from source_safety import inspect_model


UID = re.compile(r"[a-zA-Z0-9_-]{1,40}")


def approved_uids(values, kind):
    if not isinstance(values, list) or any(not isinstance(uid, str) or not UID.fullmatch(uid)
                                         for uid in values):
        fail(f"Invalid seed {kind} UID list")
    if len(values) != len(set(values)):
        fail(f"Duplicate seed {kind} UID")
    return values


def seed_sidecars(path):
    return any(os.path.lexists(path.with_name(path.name + suffix))
               for suffix in ("-wal", "-shm", "-journal"))


def decode(value, uid):
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        fail(f"Invalid JSON for seed object {uid}")


def exact(connection, sql, org, uid):
    rows = connection.execute(sql, (org, uid)).fetchmany(2)
    if len(rows) != 1:
        fail(f"Missing or ambiguous seed object {uid} in approved organization")
    return rows[0]


def dashboard(connection, org, uid):
    row = exact(connection, """
        SELECT data, folder_uid FROM dashboard
        WHERE org_id = ? AND uid = ? AND is_folder = 0 AND deleted IS NULL
    """, org, uid)
    model = decode(row["data"], uid)
    if not isinstance(model, dict) or model.get("uid") != uid or not isinstance(model.get("panels"), list):
        fail(f"Invalid model for seed dashboard {uid}")
    for key in ("id", "version", "iteration"):
        model.pop(key, None)
    for variable in model.get("templating", {}).get("list", []):
        if variable.get("type") in {"query", "datasource"}:
            variable.pop("current", None)
            variable.pop("options", None)
    return {"dashboard": model, "folderUid": row["folder_uid"] or ""}, {}


def alert(connection, org, uid):
    row = exact(connection, """
        SELECT uid, title, "condition", data, namespace_uid, rule_group,
               interval_seconds, no_data_state, exec_err_state, "for",
               annotations, labels, dashboard_uid, panel_id, is_paused, record
        FROM alert_rule WHERE org_id = ? AND uid = ?
    """, org, uid)
    pending = row["for"]
    if not isinstance(pending, int) or pending < 0 or pending % 1_000_000:
        fail(f"Unsupported alert pending duration for {uid}")
    milliseconds = pending // 1_000_000
    duration = f"{milliseconds // 1000}s" if milliseconds % 1000 == 0 else f"{milliseconds}ms"
    data = decode(row["data"], uid)
    annotations = {} if not row["annotations"] else decode(row["annotations"], uid)
    labels = {} if not row["labels"] else decode(row["labels"], uid)
    if not isinstance(data, list) or not isinstance(annotations, dict) or not isinstance(labels, dict):
        fail(f"Invalid rule fields for seed alert {uid}")
    if row["dashboard_uid"]:
        annotations["__dashboardUid__"] = row["dashboard_uid"]
    if row["panel_id"] is not None:
        annotations["__panelId__"] = str(row["panel_id"])
    if not isinstance(row["interval_seconds"], int) or row["interval_seconds"] <= 0:
        fail(f"Invalid evaluation interval for seed alert {uid}")
    model = {
        "uid": uid, "orgID": org, "folderUID": row["namespace_uid"], "title": row["title"],
        "ruleGroup": row["rule_group"], "condition": row["condition"], "data": data,
        "noDataState": row["no_data_state"], "execErrState": row["exec_err_state"],
        "for": duration, "isPaused": bool(row["is_paused"]),
        "annotations": annotations, "labels": labels,
    }
    if row["record"]:
        record = decode(row["record"], uid)
        if record is not None:
            if not isinstance(record, dict):
                fail(f"Invalid recording rule model for {uid}")
            model["record"] = record
    return model, {"evaluation_interval_seconds": row["interval_seconds"]}


def apply_portable_strings(model, kind, corrections, uid):
    prefixes = (
        {("dashboard", "panels"), ("dashboard", "links"), ("dashboard", "templating"),
         ("dashboard", "annotations")}
        if kind == "dashboards" else {("data",), ("annotations",)}
    )
    paths = set()
    if not isinstance(corrections, list):
        fail(f"Reviewed portable strings must be a list for {uid}")
    for change in corrections:
        if not isinstance(change, dict) or set(change) != {"path", "before_sha256", "value"}:
            fail(f"Invalid portable string change for {uid}")
        path = change["path"]
        if (
            not isinstance(path, list) or not path
            or any(type(part) not in (str, int) or (type(part) is int and part < 0) for part in path)
            or not any(tuple(path[:len(prefix)]) == prefix for prefix in prefixes)
            or tuple(path) in paths or not isinstance(change["value"], str)
        ):
            fail(f"Invalid or duplicate portable string path for {uid}")
        if kind == "alerts" and path[-1] in {"__dashboardUid__", "__panelId__"}:
            fail(f"Portable string change would alter a panel association for {uid}")
        parent = model
        try:
            for part in path[:-1]:
                parent = parent[part]
            before = parent[path[-1]]
        except (KeyError, IndexError, TypeError):
            fail(f"Reviewed portable string path is absent for {uid}")
        if (
            not isinstance(parent, (dict, list)) or not isinstance(before, str)
            or hashlib.sha256(before.encode("utf-8")).hexdigest() != change["before_sha256"]
        ):
            fail(f"Reviewed portable string source changed for {uid}")
        parent[path[-1]] = change["value"]
        paths.add(tuple(path))
    return len(paths)


def export_seed(root, plan):
    if not isinstance(plan, dict) or not plan or set(plan) - set(SEED_FILES):
        fail("Seed approval plan must select org and/or gfs")
    items, databases, plugins = [], {}, set()
    for variant, approval in sorted(plan.items()):
        expected_fields = {"sha256", "org_id", "dashboards", "alerts"}
        if (not isinstance(approval, dict) or not expected_fields.issubset(approval)
                or set(approval) - expected_fields - {"portable_strings"}):
            fail(f"Invalid seed approval for {variant}")
        org = approval["org_id"]
        checksum = approval["sha256"]
        if type(org) is not int or org < 1 or not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            fail(f"Seed approval needs organization ID and SHA-256: {variant}")
        uids = {kind: approved_uids(approval[kind], kind) for kind in ("dashboards", "alerts")}
        if not any(uids.values()):
            fail(f"No approved UIDs in {variant}")
        substitutions = approval.get("portable_strings", {})
        if not isinstance(substitutions, dict) or any(
            kind not in uids or not isinstance(objects, dict) or set(objects) - set(uids[kind])
            for kind, objects in substitutions.items()
        ):
            fail(f"Portable strings must reference selected UIDs in {variant}")
        relative = SEED_FILES[variant]
        path = source_at(root, relative)
        if seed_sidecars(path) or file_digest(path) != checksum:
            fail(f"Seed requires an unchanged offline database with no SQLite sidecars: {variant}")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
                fail(f"SQLite quick_check failed on seed {variant}")
            if db.execute(
                "SELECT 1 FROM data_source WHERE org_id = ? AND type = ? LIMIT 1",
                (org, "yesoreyeram-infinity-datasource"),
            ).fetchone():
                plugins.add("yesoreyeram-infinity-datasource")
            for kind, reader in (("dashboards", dashboard), ("alerts", alert)):
                for uid in uids[kind]:
                    model, metadata = reader(db, org, uid)
                    target = f"content/{variant}/{kind}/{uid}.json"
                    corrections = substitutions.get(kind, {}).get(uid, [])
                    modified = apply_portable_strings(model, kind, corrections, uid)
                    inspect_model(model, target)
                    data = (json.dumps(model, ensure_ascii=False, sort_keys=True, indent=2,
                                       allow_nan=False) + "\n").encode("utf-8")
                    items.append((target, data, {
                        "source_path": "/" + relative,
                        "source_sha256": checksum,
                        "policy": "merge-grafana-object-by-uid",
                        "reviewed_string_changes": modified,
                        **metadata,
                    }))
        if seed_sidecars(path) or file_digest(path) != checksum:
            fail(f"Template seed changed during export: {variant}")
        databases[variant] = {"org_id": org, "dashboards": len(uids["dashboards"]),
                              "alerts": len(uids["alerts"]), "sha256": checksum}
    return items, {
        "value": None,
        "source": "approved-template-seed-objects",
        "seed_objects": databases,
        "datasource_plugin_types": sorted(plugins),
    }
