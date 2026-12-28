"""Install a verified Wall reconfiguration bundle on an existing CCVM."""

import argparse
import ast
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

import site_ports

TOOL = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL.parent / 'packaging/lib'))
from policy import GRAFANA, NETDIVE, PLUGIN_DIR, PROMTAIL, RELEASES, SEED_FILES, SITE_PORTS_HELPER, UNITS, WALL, WALL_CONFIG, WALL_TLS
from product_defaults import plugin_metadata, read_yaml, verify_plugin_versions, verify_wall_tls, yaml_backend
from product_seed import check_database
from source_io import BundleError, fail, file_digest, safe_relative, source_at
from source_safety import check_monitoring_data_removal, remove_reviewed_monitoring_cleanup
from wall_bundle import uses_template_wall_scripts, verify_bundle


CONFIG = WALL_CONFIG
PORT_HELPER = SITE_PORTS_HELPER
PROFILE = site_ports.PENDING_PROFILE.relative_to('/').as_posix()
RELEASE_MARKER = site_ports.RELEASE_MARKER.relative_to('/').as_posix()
LIVE_DB = GRAFANA + '/data/grafana.db'
NETDIVE_CONFIG = NETDIVE + '/netdive.yml'
MOLD_DB_SECRET = NETDIVE + '/secrets/mold-db-password'
DEFAULT_BACKUP_DIR = Path('/var/backups/ablestack-wall')
CCVM_WALL_UNITS = tuple(UNITS.values())
SEED_COLUMNS = {
    'dashboard': {'id', 'org_id', 'is_folder', 'data'},
    'dashboard_version': {'id', 'dashboard_id', 'data'},
    'alert_rule': {'id', 'org_id', 'data', 'annotations'},
    'data_source': {'id', 'org_id', 'name', 'url', 'json_data'},
    'plugin_setting': {'id', 'org_id', 'plugin_id', 'json_data'},
    'migration_log': {'migration_id', 'success'},
}


def target_at(root, relative, create_parents=False):
    parts = safe_relative(relative).parts
    current = root
    for part in parts[:-1]:
        current /= part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            if not create_parents:
                return root.joinpath(*parts)
            current.mkdir(mode=0o755)
            mode = current.lstat().st_mode
        if not stat.S_ISDIR(mode):
            fail(f'Install path has a non-directory or symbolic link parent: {relative}')
    target = current / parts[-1]
    try:
        mode = target.lstat().st_mode
    except FileNotFoundError:
        return target
    if not stat.S_ISREG(mode):
        fail(f'Install path is not a regular file: {relative}')
    return target


def check_seeds(stage, manifest=None, target_release=None):
    migrations = {}
    approval = manifest['components'].get('grafana-product-db', {}) if manifest else {}
    for variant, relative in SEED_FILES.items():
        path = stage / 'reconfigure' / relative
        checksum = approval['seeds'][variant] if approval.get('retain_template_auth') else None
        plugins = check_database(path, variant, approved_template_sha256=checksum)
        for name in plugins:
            if not (stage / 'reconfigure' / PLUGIN_DIR / name / 'plugin.json').is_file():
                fail(f'Bundle is missing a plugin required by the Grafana seed: {name}')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            if manifest and 'target_releases' in manifest:
                for release in ([target_release] if target_release else manifest['target_releases']):
                    site_ports.initial_admin(db, release)
            for table, required in SEED_COLUMNS.items():
                columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                if not required <= columns:
                    fail(f'Grafana {variant} seed lacks columns required by config_wall.py: {table}')
            migrations[variant] = {row[0] for row in db.execute(
                'SELECT migration_id FROM migration_log WHERE success=1',
            )}
    if not migrations['org'] or migrations['org'] != migrations['gfs']:
        fail('Grafana org and gfs seeds have different or empty successful migration histories')
    if manifest:
        approved = {entry['path'].removeprefix('reconfigure/'): entry['sha256'] for entry in manifest['files']
                    if entry.get('policy') == 'replace-product-plugin'}
        plugins = plugin_metadata(stage / 'reconfigure', approved.keys(), approved)
        verify_plugin_versions(plugins, manifest['components']['grafana']['value'])


def stage_ccvm_config(path, release='diplo', common_target=None):
    """Apply the reviewed CCVM hook to an exact source match in staging."""
    original = remove_reviewed_monitoring_cleanup(path.read_text())
    lines = original.splitlines(keepends=True)
    diff = (TOOL / 'config_wall-site-ports.patch').read_text()
    legacy_log_call = ('json.loads(sh.python3("/usr/share/ablestack/ablestack-wall/python/config_loki.py",'
                       '"config", "--ccvm", args.ccvm, "--cube", args.cube))')
    if f'                {legacy_log_call}\n' in lines:
        # Some Monitor revisions call config_loki.py directly in the non-HCI branch.
        diff = diff.replace('configLokiPromtail(args.ccvm, args.cube)', legacy_log_call)
    for hunk in re.split(r'(?m)^@@ ', diff)[1:]:
        header, raw = hunk.split('\n', 1)
        if not re.fullmatch(r'-\d+,\d+ \+\d+,\d+ @@.*', header):
            fail('Invalid repository config_wall.py patch')
        edits = raw.splitlines(keepends=True)
        old = [line[1:] for line in edits if line.startswith((' ', '-'))]
        new = [line[1:] for line in edits if line.startswith((' ', '+'))]
        matches = [index for index in range(len(lines)) if lines[index:index + len(old)] == old]
        if len(matches) != 1:
            fail(f'Bundle config_wall.py does not match the reviewed {release} profile hook')
        index = matches[0]
        lines[index:index + len(old)] = new
    source = ''.join(lines)
    compile(source, str(path), 'exec')
    tree = ast.parse(source)
    assignments = {target.id for node in tree.body if isinstance(node, ast.Assign)
                   for target in node.targets if isinstance(target, ast.Name)}
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    profile_vars = {name + '_port' for name in site_ports.PORT_NAMES | {'glue_prometheus'}}
    missing = profile_vars - assignments
    known_legacy = ('adaptGrafanaPorts' not in functions
                    and missing <= {'wall_grafana_port', 'wall_loki_port', 'netdive_analyzer_port'})
    if not {'configYaml', 'configDS', 'configSkydiveLink', 'initDB'} <= functions or (
        not known_legacy and (missing or 'adaptGrafanaPorts' not in functions)
    ):
        fail('Bundle config_wall.py lacks the reviewed port variables or Grafana conversion')
    if known_legacy and missing:
        source = source.replace('\ndef main():', '\n' + '\n'.join(
            f'{name} = None' for name in sorted(missing)
        ) + '\n\ndef main():', 1)
    if known_legacy and 'configGlueDsCron' not in functions:
        # The legacy script schedules Glue discovery at the end of configDS().
        # Separate the existing statements so the profile can keep that schedule.
        lines = source.splitlines(keepends=True)
        config_ds = next(node for node in ast.parse(source).body
                         if isinstance(node, ast.FunctionDef) and node.name == 'configDS')
        start, end = config_ds.body[-2:]
        cron = ''.join(lines[start.lineno - 1:end.end_lineno])
        if (not isinstance(start, ast.Assign) or not isinstance(end, ast.If)
                or "grep 'config_wall.py glueDsUpdate'" not in cron or '>> /var/spool/cron/root' not in cron):
            fail('Legacy config_wall.py lacks the reviewed Glue discovery schedule')
        lines[start.lineno - 1:end.end_lineno] = ['    configGlueDsCron()\n\n\ndef configGlueDsCron():\n', cron]
        source = ''.join(lines)
    license_job = "    ensureScrapeJob(prometheus_org, 'host-license', hostLicenseConfig(cube))\n"
    source = source.replace(license_job, "    if globals().get('site_has_license_exporter', True):\n    " + license_job)
    if common_target:
        source = adapt_mold_connection_port(source)
        source = source.replace('\ndef main():', f'\nwall_common_target_release = {common_target!r}\n\ndef main():', 1)
    compile(source, str(path), 'exec')
    check_monitoring_data_removal(source)
    path.write_text(source)


def adapt_mold_connection_port(source):
    """Use the captured MySQL port in the reviewed Mold dashboard update."""
    for function in ast.parse(source).body:
        if not isinstance(function, ast.FunctionDef) or function.name != 'configMoldUserDashboard':
            continue
        for node in ast.walk(function):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == 'connect' and isinstance(node.func.value, ast.Name) and node.func.value.id == 'pymysql'):
                continue
            setting = next((kw.value for kw in node.keywords if kw.arg == 'port'), None)
            if isinstance(setting, ast.Constant) and setting.value in (3306, 13306):
                lines = source.splitlines(keepends=True)
                line = lines[setting.lineno - 1].encode()
                lines[setting.lineno - 1] = (line[:setting.col_offset] + b"int(mold_db_port.lstrip(':'))"
                                                 + line[setting.end_col_offset:]).decode()
                return ''.join(lines)
    return source


def deployment_plan(root, stage, manifest, target_release=None):
    if manifest['profiles'] != ['wall-reconfigure']:
        fail('Apply requires a verified wall-reconfigure bundle')
    check_seeds(stage, manifest, target_release)
    native_config = uses_template_wall_scripts(manifest)
    tls = {name: stage / 'reconfigure' / name for name in WALL_TLS if (stage / 'reconfigure' / name).is_file()}
    reviewed_serving_pair = any(
        item.get('source_path') == 'approved-tls/wall.crt'
        or ('target_releases' in manifest and item.get('component') == 'grafana-product-db'
            and item['source_path'].startswith('/'))
        for item in manifest['files']
    )
    verify_wall_tls(tls, require_ccvm=reviewed_serving_pair)
    tls_dir = GRAFANA + '/tls/'
    root_ca = tls_dir + 'rootCA.crt'
    cert, key = tls_dir + 'wall.crt', tls_dir + 'wall.key'
    site_ca = target_at(root, root_ca)
    site_pair = {name: target_at(root, name) for name in (cert, key)}
    different_site_cert = site_pair[cert].exists() and cert in tls and file_digest(site_pair[cert]) != file_digest(tls[cert])
    if any(name in tls and not target.exists() for name, target in site_pair.items()):
        pair = {name: target if target.exists() else tls[name] for name, target in site_pair.items()}
        verify_wall_tls({root_ca: site_ca if site_ca.exists() else tls[root_ca], **pair})
    plan = {}
    kept = []
    for item in manifest['files']:
        payload = item['path']
        relative = payload.removeprefix('reconfigure/')
        policy = item.get('policy')
        if relative == CONFIG and (
            item.get('transformation') == 'reference-site-mold-db-password-file'
            or (native_config and re.search(r'''\bmold_db_config\[\s*["']passwordFile["']\s*\]''',
                                            (stage / payload).read_text()))
        ):
            plan.update(check_mold_access(root, stage / payload, native_config, stage, target_release))
        if policy in {'reference-scvm-only', 'stage-python-wheel', 'review-provisioning-resources'}:
            kept.append(payload)
            continue
        if policy and policy not in {
            'install-seed-for-config-wall-initDB', 'review-bootstrap-source',
            'replace-product-plugin', 'merge-approved-prometheus-rules', 'install-missing-wall-tls',
            'install-bundled-site-port-helper',
        }:
            kept.append(payload)
            continue
        destination = target_at(root, relative)
        if different_site_cert and relative in {tls_dir + 'wall.cnf', tls_dir + 'wall.csr'}:
            kept.append(payload)
            continue
        if ((relative.startswith(PROMTAIL + '/') and relative.endswith('-config.yaml'))
                or policy in {'merge-approved-prometheus-rules', 'install-missing-wall-tls'}) and destination.exists():
            kept.append(payload)
            continue
        plan[relative] = (stage / payload, int(item['mode'], 8), item['uid'], item['gid'])
    config_file = plan[CONFIG][0]
    if native_config:
        compile(config_file.read_bytes(), str(config_file), 'exec')
    else:
        stage_ccvm_config(config_file, manifest['role'].removesuffix('-ccvm'),
                          target_release if 'target_releases' in manifest else None)
    config = config_file.read_text()
    if 'ROOT_CA_CERT_PATH' in config and 'configTrustStore()' in config and not (site_ca.exists() or root_ca in plan):
        fail('Wall reconfiguration requires grafana/tls/rootCA.crt on the site or in the bundle')
    for relative, (source, *_metadata) in plan.items():
        if relative.startswith(WALL + '/python/') and relative.endswith('.py'):
            check_monitoring_data_removal(source.read_text())
    if not native_config:
        plan.setdefault(PORT_HELPER, (TOOL / 'site_ports.py', 0o644, 0, 0))
    helper = plan[PORT_HELPER][0]
    compile(helper.read_bytes(), str(helper), 'exec')
    return plan, sorted(kept)


def check_mold_access(root, staged, native_config, stage, target_release):
    installed_yaml = source_at(root, NETDIVE_CONFIG)
    original = installed_yaml.read_bytes()
    model = read_yaml(original.decode('utf-8'), NETDIVE_CONFIG)
    if not isinstance(model, dict) or not isinstance(model.get('mold', {}), dict):
        fail('Invalid deployed Netdive Mold configuration')
    db = model.setdefault('mold', {}).setdefault('db', {})
    if not isinstance(db, dict):
        fail('Invalid deployed Netdive Mold DB configuration')
    password_file = db.get('passwordFile')
    if password_file not in (None, ''):
        check_mold_password_file(root, password_file)
        return {}
    if not native_config:
        keep_legacy_mold_access(source_at(root, CONFIG), staged)
        return {}
    if target_release != 'diplo':
        fail('The deployed Netdive configuration needs an absolute Mold DB passwordFile')

    if db.get('user', 'cloud') != 'cloud':
        fail('Configure an absolute Mold DB passwordFile for the deployed non-default Netdive DB user')
    migration = stage / 'site-mold-db'
    migration.mkdir(mode=0o700)
    plan = {}
    password_file = '/' + MOLD_DB_SECRET
    if target_at(root, MOLD_DB_SECRET).exists():
        current = check_mold_password_file(root, password_file)
        if db.get('password') not in (None, '', current):
            fail('The deployed Netdive DB password and the existing credential file differ')
    else:
        password = db.get('password')
        if password in (None, ''):
            password = legacy_mold_password(source_at(root, CONFIG))
        if not isinstance(password, str) or not password.strip() or password.strip() != password:
            fail('Cannot safely reuse the deployed Mold DB password. Configure an absolute passwordFile.')
        credential = migration / 'mold-db-password'
        with open(credential, 'x', encoding='utf-8', opener=private_file) as output:
            output.write(password + '\n')
        plan[MOLD_DB_SECRET] = (credential, 0o600, 0, 0)

    db['passwordFile'] = password_file
    db.pop('password', None)
    config = migration / 'netdive.yml'
    with open(config, 'x', encoding='utf-8', opener=private_file) as output:
        yaml_backend().safe_dump(model, output, sort_keys=False, allow_unicode=True)
    config.with_suffix('.sha256').write_text(hashlib.sha256(original).hexdigest(), encoding='ascii')
    owner = installed_yaml.stat()
    plan[NETDIVE_CONFIG] = (config, stat.S_IMODE(owner.st_mode), owner.st_uid, owner.st_gid)
    return plan


def private_file(path, flags):
    return os.open(path, flags, 0o600)


def check_mold_password_file(root, password_file):
    if not isinstance(password_file, str) or not password_file.startswith('/'):
        fail('The deployed Netdive configuration needs an absolute Mold DB passwordFile')
    password = source_at(root, password_file[1:]).read_text().strip()
    if not password:
        fail('The deployed Netdive Mold DB password file is empty')
    return password


def check_target_release(manifest, release, root):
    try:
        detected = site_ports.read_site_release(root / 'etc/os-release')
    except site_ports.ReleaseNotFound:
        if release is None:
            raise
        detected = None
    if release is not None and detected is not None and release != detected:
        fail('Selected target release differs from the deployed CCVM')
    release = release or detected
    if 'target_releases' in manifest:
        if release not in manifest['target_releases']:
            fail('CCVM release is not supported by this common bundle')
    elif manifest['role'] != release + '-ccvm':
        fail('Bundle release differs from the selected CCVM release')
    return release, detected is None


def check_common_loki(stage):
    binary = WALL + '/loki/loki'
    candidate = stage / binary
    if file_digest(candidate) == file_digest(Path('/') / binary):
        return
    listeners = site_ports.ListenerCheck()
    _, argv, _ = listeners.service('loki.service')
    result = subprocess.run([str(candidate), *argv[1:], '-verify-config=true'], check=False, timeout=30,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        fail('The common Loki executable rejected the deployed site configuration')


def legacy_mold_password(installed):
    tree = ast.parse(installed.read_text())
    credentials = []
    for function in tree.body:
        if not isinstance(function, ast.FunctionDef) or function.name != 'configMoldUserDashboard':
            continue
        assignments = [node.value for node in function.body if isinstance(node, ast.Assign)
                       and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                       and node.targets[0].id == 'mold_db_auth']
        for node in ast.walk(function):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == 'connect' and isinstance(node.func.value, ast.Name) and node.func.value.id == 'pymysql'):
                continue
            for keyword in node.keywords:
                value = keyword.value
                if (keyword.arg is None and isinstance(value, ast.Dict) and len(value.keys) == 1
                        and isinstance(value.keys[0], ast.Constant) and value.keys[0].value == 'password'
                        and isinstance(value.values[0], ast.Name) and value.values[0].id == 'mold_db_auth'
                        and len(assignments) == 1):
                    value = assignments[0]
                elif keyword.arg != 'password':
                    continue
                if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value:
                    credentials.append(value.value)
    if len(credentials) != 1:
        fail('Cannot reuse the deployed Wall Mold DB credential. Configure an absolute passwordFile.')
    return credentials[0]


def keep_legacy_mold_access(installed, staged):
    password = legacy_mold_password(installed)
    original = staged.read_text()
    block = re.compile(r'(?m)^    with open\("/' + re.escape(NETDIVE) + r'/netdive\.yml", encoding="utf-8"\) as config:\n'
                       r'        mold_db_config = yaml\.safe_load\(config\)\["mold"\]\["db"\]\n'
                       r'    with open\(mold_db_config\["passwordFile"\], encoding="utf-8"\) as credential:\n'
                       r'        mold_db_auth = credential\.read\(\)\.strip\(\)\n')
    updated, count = block.subn(lambda _: f'    mold_db_auth = {password!r}\n', original)
    if count != 1:
        fail('Unexpected staged Mold DB connection')
    staged.write_text(updated)


def copy_file(source, destination, mode, uid, gid, metadata=None):
    with source.open('rb') as original, tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix='.' + destination.name + '.', delete=False,
    ) as output:
        temporary = Path(output.name)
        try:
            shutil.copyfileobj(original, output)
            output.flush()
            os.fchown(output.fileno(), uid, gid)
            if metadata:
                shutil.copystat(metadata, temporary, follow_symlinks=False)
            os.fchmod(output.fileno(), mode)
            os.fsync(output.fileno())
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def snapshot_files(root, backup, paths):
    records = {}
    for relative in sorted(set(paths)):
        original = target_at(root, relative)
        if not original.exists():
            records[relative] = None
            continue
        attributes = original.stat()
        copy = backup / 'files' / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, copy)
        checksum = file_digest(copy)
        if file_digest(original) != checksum:
            fail(f'Target changed during backup: {relative}')
        records[relative] = {'sha256': checksum, 'mode': stat.S_IMODE(attributes.st_mode),
                             'uid': attributes.st_uid, 'gid': attributes.st_gid, 'size': attributes.st_size}
    return records


def backup_grafana(root, backup):
    database = source_at(root, LIVE_DB)
    target = backup / 'grafana.db'
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
            if list(destination.execute('PRAGMA quick_check')) != [('ok',)]:
                fail('Grafana backup failed SQLite quick_check')


def label(path):
    if Path('/sys/fs/selinux/enforce').exists():
        subprocess.run(['restorecon', str(path)], check=True)


def check_install_space(root, plan, records):
    filesystems = {}
    for relative, (source, *_metadata) in plan.items():
        parent = target_at(root, relative).parent
        while not parent.exists():
            parent = parent.parent
        device = parent.stat().st_dev
        mount, growth, scratch = filesystems.get(device, (parent, 0, 0))
        old_size = records[relative]['size'] if records[relative] else 0
        new_size = source.stat().st_size
        filesystems[device] = (mount, growth + max(new_size - old_size, 0), max(scratch, old_size, new_size))
    for parent, growth, scratch in filesystems.values():
        if shutil.disk_usage(parent).free < growth + scratch:
            fail(f'Insufficient space for replacement and rollback under {parent}')


def install_files(root, plan, records, touched, install_label=label):
    for relative, (source, mode, uid, gid) in sorted(plan.items()):
        target = target_at(root, relative, create_parents=True)
        old = records[relative]
        if target.exists() != (old is not None) or (old and file_digest(target) != old['sha256']):
            fail(f'Target changed after backup: {relative}')
        checksum = file_digest(source)
        if old and old['sha256'] == checksum and (relative != PROFILE or old['mode'] == 0o600):
            continue
        if old:
            mode = old['mode'] if relative != PROFILE else 0o600
            uid, gid = old['uid'], old['gid']
        touched.append(relative)
        copy_file(source, target, mode, uid, gid, target if old else None)
        install_label(target)
        if file_digest(target) != checksum:
            fail(f'Installed checksum mismatch: {relative}')


def restore_files(root, backup, records, touched):
    errors = []
    for relative in reversed(touched):
        try:
            target = target_at(root, relative)
            old = records[relative]
            if old is None:
                target.unlink(missing_ok=True)
            else:
                source = backup / 'files' / relative
                if file_digest(source) != old['sha256']:
                    fail(f'Backup checksum mismatch: {relative}')
                copy_file(source, target, old['mode'], old['uid'], old['gid'], source)
        except (BundleError, OSError) as error:
            errors.append(f'{relative}: {error}')
    return errors


def active_units():
    active = []
    for unit in CCVM_WALL_UNITS:
        state = subprocess.check_output(['systemctl', 'show', '--property=ActiveState', '--value', unit],
                                        text=True, timeout=10).strip()
        if state == 'active':
            active.append(unit)
        elif state != 'inactive':
            fail(f'Wall unit is not in a stable active or inactive state: {unit} ({state})')
    return active


def systemctl(command, *units):
    if units:
        subprocess.run(['systemctl', command, *units], check=True, timeout=120)


def run_apply(root, backup, plan, profile, kept):
    profile_target = target_at(root, PROFILE)
    if profile is None and profile_target.exists():
        fail('기존 사이트 포트 프로필이 있습니다. --unconfigured 없이 적용하세요.')
    if profile is not None:
        staged = backup / 'verified.site-ports.json'
        site_ports.write_pending_profile(profile, staged)
        plan[PROFILE] = (staged, 0o600, 0, 0)
    live_db = target_at(root, LIVE_DB)
    properties = source_at(root, WALL + '/properties')
    shutil.copytree(properties, backup / 'properties', symlinks=True)
    backup_paths = [*plan, GRAFANA + '/conf/defaults.ini', NETDIVE_CONFIG, PROMTAIL + '/promtail-local-config.yaml']
    if profile is not None:
        backup_paths.append(Path(profile['scrape_file']).relative_to('/').as_posix())
    records = snapshot_files(root, backup, backup_paths)
    if NETDIVE_CONFIG in plan and (
        records[NETDIVE_CONFIG] is None
        or records[NETDIVE_CONFIG]['sha256'] != plan[NETDIVE_CONFIG][0].with_suffix('.sha256').read_text()
    ):
        fail('The deployed Netdive configuration changed during preparation. Retry the update.')
    if MOLD_DB_SECRET in plan and records[MOLD_DB_SECRET] is not None:
        fail('The Netdive Mold DB credential file appeared during preparation. Retry the update.')
    if RELEASE_MARKER in plan and records[RELEASE_MARKER] is not None:
        fail('A Wall release marker appeared during the update. Confirm the release and retry.')
    active = active_units()
    if profile is None and active:
        fail('--unconfigured는 Wall 서비스가 모두 비활성 상태인 CCVM에만 사용하세요.')
    inventory = {'files': records, 'install': sorted(plan), 'preserved_payloads': kept, 'active_units': active}
    (backup / 'files.json').write_text(json.dumps(inventory, indent=2, sort_keys=True) + '\n')
    touched = []
    try:
        if profile is not None:
            # Let the log shipper flush while its Loki receiver is still running.
            if 'promtail.service' in active:
                systemctl('stop', 'promtail.service')
            systemctl('stop', *(unit for unit in active if unit != 'promtail.service'))
        if active_units():
            fail('A CCVM Wall service is still active before the file replacement')
        if profile is not None or live_db.exists():
            backup_grafana(root, backup)
        check_install_space(root, plan, records)
        install_files(root, plan, records, touched)
        if profile is not None:
            script = target_at(root, CONFIG)
            role_args = [value for role in ('ccvm', 'cube', 'scvm') if profile['hosts'][role]
                         for value in ['--' + role, *profile['hosts'][role]]]
            result = subprocess.check_output([sys.executable, '-B', str(script), 'checkSitePorts', *role_args],
                                             text=True, timeout=30)
            if result.strip() != 'ready':
                fail('Installed config_wall.py did not validate the saved port profile')
    except BaseException:
        errors = restore_files(root, backup, records, touched)
        if not errors and active:
            try:
                systemctl('start', *active)
            except (OSError, subprocess.SubprocessError) as error:
                errors.append(f'기존 Wall 서비스 재시작 실패: {error}')
        for error in errors:
            print(f'복구 미완료: {error}', file=sys.stderr)
        raise
    return len(touched)


def handle_interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('capture', help='print the read-only port preflight')
    commands.add_parser('prepare', help='validate and save the port profile only')
    apply = commands.add_parser('apply', help='verify, back up and replace approved CCVM files')
    apply.add_argument('bundle', nargs='?', type=Path, help='Wall bundle directory (default: current directory)')
    apply.add_argument('--release', choices=RELEASES, help='target Wall CCVM release (default: auto-detect)')
    apply.add_argument('--backup-dir', type=Path, help=f'existing site-local backup directory (default: {DEFAULT_BACKUP_DIR})')
    apply.add_argument('--unconfigured', action='store_true',
                       help='back up and replace files on a CCVM before its first monitoring configuration')
    args = parser.parse_args(argv)
    if args.command in {'capture', 'prepare'}:
        return site_ports.main([args.command])
    if platform.system() != 'Linux' or platform.machine() != 'x86_64' or os.geteuid() != 0:
        parser.error('apply는 x86_64 Linux CCVM에서 root로 실행하세요.')
    backup = None
    step = '적용 준비'
    signal.signal(signal.SIGTERM, handle_interrupt)
    try:
        root = Path('/')
        bundle = (args.bundle if args.bundle is not None else Path.cwd()).resolve(strict=True)
        parent = (args.backup_dir or DEFAULT_BACKUP_DIR).resolve(strict=args.backup_dir is not None)
        if any(parent == path or path in parent.parents for path in (
            Path('/') / WALL, Path('/') / NETDIVE, bundle,
        )):
            fail('Choose an existing backup directory outside the Wall, Netdive and bundle directories')
        if args.backup_dir is None:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not parent.is_dir():
            fail('Choose a directory for Wall backups')
        with site_ports.update_lock(source_at(root, WALL + '/properties')):
            with tempfile.TemporaryDirectory(prefix='wall-stage-', dir=parent) as directory:
                stage = Path(directory)
                step = '번들 검증'
                print('[1/3] Wall 번들과 체크섬을 검증합니다.', flush=True)
                manifest = verify_bundle(bundle, stage=stage)
                step = '사이트 사전 점검'
                print('[2/3] 대상 CCVM 릴리즈와 기존 사이트 포트를 확인합니다.', flush=True)
                release, manual_release = check_target_release(manifest, args.release, root)
                print(f'      대상 릴리즈: {release.capitalize()}', flush=True)
                plan, kept = deployment_plan(root, stage, manifest, release)
                probe_args = []
                if manual_release and 'target_releases' in manifest:
                    # The installed helper needs the same release for later Cockpit reconfiguration.
                    probe_root = stage / 'manual-release'
                    marker = probe_root / RELEASE_MARKER
                    marker.parent.mkdir(parents=True)
                    marker.write_text(release + '\n', encoding='utf-8')
                    plan[RELEASE_MARKER] = (marker, 0o644, 0, 0)
                    os_release = probe_root / 'etc/os-release'
                    os_release.parent.mkdir()
                    os_release.touch()
                    probe_args = [str(os_release)]
                if 'target_releases' in manifest and uses_template_wall_scripts(manifest):
                    # Native helpers are installed verbatim. Check their release reader before stopping services.
                    result = subprocess.run(
                        [sys.executable, '-B', '-c',
                             "from pathlib import Path; import runpy, sys; "
                             "print(runpy.run_path(sys.argv[1])['read_site_release'](*map(Path, sys.argv[2:])))",
                             str(plan[PORT_HELPER][0]), *probe_args],
                        capture_output=True, text=True, timeout=10,
                    )
                    if result.returncode or result.stdout.strip() != release:
                        fail('The bundled site_ports.py cannot confirm the CCVM release. '
                             'Build a bundle with a current template helper.')
                if args.unconfigured and not uses_template_wall_scripts(manifest):
                    fail('--unconfigured에는 템플릿 원본 Python을 포함한 최신 번들이 필요합니다.')
                profile = None if args.unconfigured else site_ports.capture()
                if 'target_releases' in manifest:
                    check_common_loki(stage)
                if profile is not None:
                    if 'target_releases' in manifest:
                        profile['target_release'] = release
                    retain_auth = manifest['components']['grafana-product-db'].get('retain_template_auth', False)
                    if retain_auth:
                        profile['retain_template_auth'] = True
                    elif profile.get('grafana_disable_initial_admin_creation'):
                        fail('Grafana initial admin creation is disabled by the site configuration')
                step = '백업 및 파일 교체'
                print('[3/3] 기존 구성을 백업하고 Wall 파일을 교체합니다.', flush=True)
                backup = Path(tempfile.mkdtemp(prefix='wall-backup-', dir=parent))
                count = run_apply(root, backup, plan, profile, kept)
    except site_ports.ReleaseNotFound:
        print('대상 CCVM의 버전 정보를 찾을 수 없습니다. 실제 릴리즈를 확인한 뒤 --release를 지정해 다시 실행하세요.',
              file=sys.stderr)
        for name in RELEASES:
            command = ['./update/update-wall.sh', 'apply']
            if args.bundle is not None:
                command.append(str(args.bundle))
            command.extend(['--release', name])
            if args.unconfigured:
                command.append('--unconfigured')
            if args.backup_dir is not None:
                command.extend(['--backup-dir', str(args.backup_dir)])
            print(f'  {shlex.join(command)}', file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, EOFError, sqlite3.Error, tarfile.TarError,
            subprocess.SubprocessError, KeyboardInterrupt) as error:
        detail = '사용자가 작업을 중단했습니다.' if isinstance(error, KeyboardInterrupt) else error or type(error).__name__
        print(f'\n{step} 단계에서 중단됐습니다.\n상세 오류: {detail}', file=sys.stderr)
        if backup:
            print(f'백업 작업 경로: {backup}', file=sys.stderr)
        return 1
    if args.unconfigured:
        print('\n기존 Wall 파일을 백업하고 최초 구성에 사용할 파일을 적용했습니다.')
    else:
        print('\nWall 업데이트와 적용 후 검증을 완료했습니다.')
    print(f'교체·추가한 파일: {count}개')
    print(f'백업 위치: {backup}')
    print('\n다음 단계는 브라우저에서 Cube Cockpit을 열고 모니터링 센터 구성을 실행하는 것입니다.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
