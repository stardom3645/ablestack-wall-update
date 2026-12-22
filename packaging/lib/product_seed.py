"""Check approved Grafana seed DBs for the full DB replacement bundle."""

import json
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from policy import PRODUCT_PLUGINS, SEED_FILES
from seed_content import decode, seed_sidecars
from source_io import fail, file_digest, source_at
from source_safety import inspect_model, inspect_text


REQUIRED_TABLES = {"dashboard", "alert_rule", "data_source", "user"}
EMPTY_TABLES = {"user", "org_user", "api_key", "user_auth", "user_auth_token", "secrets", "data_keys", "login_attempt"}
CREDENTIAL_FIELDS = {
    "user": ("password", "salt", "rands", "reset_password_code"),
    "data_source": ("password", "basic_auth_password", "secure_json_data"),
    "plugin_setting": ("secure_json_data",),
}
SYSTEM_VM_DASHBOARDS = ('fec03giqwtw5cf', 'fec04uh7zzapsf')
SYSTEM_VM_SELECTOR = 'up{job=~"ccvm|scvm"}'
SYSTEM_VM_QUERIES = {
    'A': f'count({SYSTEM_VM_SELECTOR})',
    'B': f'sum({SYSTEM_VM_SELECTOR})',
    'C': f'count({SYSTEM_VM_SELECTOR}) - sum({SYSTEM_VM_SELECTOR})',
}
LEGACY_VM_TOTAL = 'count(probe_success{pingip=~"$hostips"}) + 1'
LEGACY_VM_RUNNING = 'sum(node_uname_info{nodename="ccvm"}) + sum(node_uname_info{nodename=~"scvm.*"})'
LEGACY_VM_QUERIES = {
    'A': LEGACY_VM_TOTAL,
    'B': LEGACY_VM_RUNNING,
    'C': f'({LEGACY_VM_TOTAL}) - ({LEGACY_VM_RUNNING})',
}


def prepare_seed_copies(args, edit):
    """Publish the validated seed copies together in a new private directory."""
    output = args.output_dir.absolute()
    if output.exists() or output.is_symlink():
        fail('Choose a new output directory for the Grafana seed copies')
    with tempfile.TemporaryDirectory(prefix='.grafana-seeds-', dir=output.parent) as directory:
        staged = Path(directory)
        for variant, original in (('org', args.org_db), ('gfs', args.gfs_db)):
            source = original.resolve(strict=True)
            source_hash = file_digest(source)
            check_database(source, variant, approved_template_sha256=source_hash)
            target = staged / f'grafana_{variant}.db'
            shutil.copyfile(source, target)
            target.chmod(0o600)
            edit(target, variant)
            check_database(target, variant, approved_template_sha256=file_digest(target))
            if file_digest(source) != source_hash:
                fail(f'Common Grafana seed changed during preparation: {variant}')
        staged.rename(output)
    print(output)


def set_diplo_admin(target, variant):
    with closing(sqlite3.connect(target.as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('PRAGMA trusted_schema=OFF')
        row = db.execute('SELECT login FROM user WHERE id=1 AND is_admin=1 AND is_disabled=0 '
                         'AND COALESCE(is_service_account,0)=0').fetchone()
        if row not in {('ablestack',), ('admin',)}:
            fail(f'Unrecognized initial Grafana administrator: {variant}')
        if db.execute("SELECT 1 FROM user WHERE id<>1 AND lower(login)='admin'").fetchone():
            fail(f'Grafana login admin is already assigned to another user: {variant}')
        if row == ('ablestack',):
            db.execute('UPDATE user SET login=? WHERE id=1', ('admin',))


def prepare_diplo_seeds(args):
    """Create the Diplo distribution copies from the approved common seeds."""
    prepare_seed_copies(args, set_diplo_admin)


def system_vm_panels(panels):
    for panel in panels:
        if panel.get('id') == 17 and panel.get('title') == '시스템 VM 현황':
            yield panel
        yield from system_vm_panels(panel.get('panels', []))


def update_system_vm_queries(target, variant):
    if variant != 'org':
        return
    with closing(sqlite3.connect(target.as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('PRAGMA trusted_schema=OFF')
        for uid in SYSTEM_VM_DASHBOARDS:
            rows = db.execute('SELECT id, data FROM dashboard WHERE uid=? AND org_id=1 AND is_folder=0', (uid,)).fetchall()
            if len(rows) != 1:
                fail(f'Expected one product dashboard: {uid}')
            row_id, raw = rows[0]
            model = decode(raw, uid)
            panels = list(system_vm_panels(model.get('panels', [])))
            if len(panels) != 1:
                fail(f'Expected one system VM status panel: {uid}')
            targets = panels[0].get('targets', [])
            original = {item['refId']: item.get('expr') for item in targets}
            if len(targets) != len(SYSTEM_VM_QUERIES) or original not in (LEGACY_VM_QUERIES, SYSTEM_VM_QUERIES):
                fail(f'Unrecognized system VM queries: {uid}')
            if original == SYSTEM_VM_QUERIES:
                continue
            for item in targets:
                item['expr'] = SYSTEM_VM_QUERIES[item['refId']]
            updated = json.dumps(model, ensure_ascii=False, separators=(',', ':'))
            db.execute('UPDATE dashboard SET data=? WHERE id=?',
                       (updated.encode() if isinstance(raw, bytes) else updated, row_id))


def prepare_system_vm_seeds(args):
    """Copy the product seed pair and correct the HCI system VM counts."""
    prepare_seed_copies(args, update_system_vm_queries)


def has_transport_settings(model):
    pending = [model]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if key.endswith("_configs") and value:
                    return True
                pending.append(value)
        elif isinstance(item, list):
            pending.extend(item)
    return False


def check_database(path, variant, *, approved_template_sha256=None):
    retain_template = approved_template_sha256 is not None
    if retain_template and (seed_sidecars(path) or file_digest(path) != approved_template_sha256):
        fail(f"Grafana product seed must match the approved offline template: {variant}")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
            fail(f"Grafana product seed has invalid SQLite integrity: {variant}")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED_TABLES.issubset(tables):
            fail(f"Grafana product seed has an unsupported schema: {variant}")
        blocked = []
        for table in sorted(EMPTY_TABLES.intersection(tables)):
            if db.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                blocked.append(table)
        for table in CREDENTIAL_FIELDS.keys() & tables:
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            for column in sorted(columns.intersection(CREDENTIAL_FIELDS[table])):
                if db.execute(f"""
                    SELECT 1 FROM "{table}" WHERE "{column}" IS NOT NULL
                    AND trim(CAST("{column}" AS TEXT)) NOT IN ('', '{{}}', '[]', 'null') LIMIT 1
                """).fetchone():
                    blocked.append(table + "." + column)
        if blocked and not retain_template:
            fail(f"Grafana product seed contains authentication state ({variant}): {', '.join(sorted(blocked))}")
        if not retain_template and db.execute("PRAGMA freelist_count").fetchone()[0]:
            fail(f"Grafana product seed contains unused SQLite pages: {variant}")
        for url, json_data in db.execute("SELECT url,json_data FROM data_source"):
            if url:
                inspect_text(url, "Grafana seed datasource", allow_private_addresses=True)
            if json_data:
                inspect_model(decode(json_data, variant), "Grafana seed datasource",
                              allow_private_addresses=True)
        if "alert_configuration" in tables:
            for (value,) in db.execute("SELECT alertmanager_configuration FROM alert_configuration"):
                if value and has_transport_settings(decode(value, variant)) and not retain_template:
                    fail(f"Grafana product seed contains alert contact point configuration: {variant}")
        plugins = {row[0] for row in db.execute('SELECT DISTINCT type FROM data_source')
                   if row[0] in PRODUCT_PLUGINS or (isinstance(row[0], str) and row[0].endswith('-datasource'))}
        if "plugin_setting" in tables:
            columns = {row[1] for row in db.execute('PRAGMA table_info(plugin_setting)')}
            if {"plugin_id", "enabled"} <= columns:
                plugins.update(row[0] for row in db.execute('SELECT plugin_id FROM plugin_setting WHERE enabled=1'))
        # Check copied content for embedded credentials as well as the
        # dedicated credentials tables. Template sample addresses are allowed.
        for table, column in (("dashboard", "data"), ("dashboard_version", "data"),
                              ("alert_rule", "data"), ("alert_rule", "annotations"),
                              ("plugin_setting", "json_data")):
            if table not in tables:
                continue
            for (value,) in db.execute(f'SELECT "{column}" FROM "{table}"'):
                if value:
                    model = decode(value, variant)
                    inspect_model(model, f"Grafana seed {table}.{column}", allow_private_addresses=True)
                    if table in {"dashboard", "dashboard_version"}:
                        pending = [model]
                        while pending:
                            current = pending.pop()
                            if isinstance(current, dict):
                                kind = current.get("type")
                                if isinstance(kind, str) and (kind in PRODUCT_PLUGINS or kind.endswith("-panel")):
                                    plugins.add(kind)
                                pending.extend(current.values())
                            elif isinstance(current, list):
                                pending.extend(current)
        return plugins


def approved_product_seeds(root, plan, *, retain_template_auth=False, common_dir=None):
    if not isinstance(plan, dict) or set(plan) != set(SEED_FILES):
        fail("Reconfiguration requires approved org and gfs Grafana seeds")
    sources, plugins = {}, set()
    for variant, relative in SEED_FILES.items():
        checksum = plan[variant]
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            fail(f"Reconfiguration requires a seed SHA-256: {variant}")
        path = source_at(common_dir, Path(relative).name) if common_dir else source_at(root, relative)
        if seed_sidecars(path) or file_digest(path) != checksum:
            fail(f"Grafana seed must match the reviewed offline file with no SQLite sidecars: {variant}")
        plugins.update(check_database(path, variant, approved_template_sha256=checksum if retain_template_auth else None))
        if seed_sidecars(path) or file_digest(path) != checksum:
            fail(f"Grafana seed changed during inspection: {variant}")
        sources[variant] = checksum
    return sources, sorted(plugins)
