"""Select reviewed defaults from the template, including mixed configuration."""

import ast
import configparser
import fnmatch
import hashlib
import io
import json
import os
import operator
import re
import stat
import subprocess
import zipfile
from email.parser import BytesParser
from pathlib import PurePosixPath

from policy import (
    DEFAULT_POLICIES, GRAFANA, NETDIVE, PLUGIN_DIR, PLUGIN_ROOT, PRODUCT_PLUGINS, PROMETHEUS_CONFIG, RECONFIGURE_REQUIRED, UNITS,
    SITE_PORTS_HELPER, WALL, WALL_CONFIG, WALL_SERVING_PAIR, WALL_TLS, WHEEL_STAGE, default_policy, excluded,
)
from source_io import BundleError, fail, file_digest, regular_stream, safe_relative, source_at
from source_safety import (
    check_monitoring_data_removal, inspect_api_script, inspect_model, inspect_text, is_secret_key, private_address,
    python_imports, remove_reviewed_monitoring_cleanup,
)


MAX_TEXT = 32 * 1024 * 1024
PYTHON_DEPENDENCIES = {
    "yaml": "PyYAML", "sh": "sh", "pymysql": "PyMySQL", "requests": "requests",
    "ablestack": "ABLESTACK host Python module",
}
WALL_API_SCRIPTS = {WALL + '/python/' + name + '.py' for name in (
    'wall_api', 'create_admin_apikey', 'create_noti_channel', 'test_noti_channel', 'update_noti_channel',
)}


def mask_netdive_credential_paths(text):
    """Skip only the three known filename references during credential scanning."""
    for key, filename in {
        "apiKeyFile": "mold-api-key",
        "secretKeyFile": "mold-secret-key",
        "passwordFile": "mold-db-password",
    }.items():
        path = re.escape(f"/{NETDIVE}/secrets/{filename}")
        text = re.sub(rf"(?m)^([ \t]+{key}:)[ \t]*(?:{path}|'{path}'|\"{path}\")[ \t]*$", r"\1 ''", text)
    return text


def verify_wall_tls(paths, *, require_ccvm=False):
    """Verify the reviewed CA and serving pair without exposing key material."""
    if not paths:
        return
    files = {PurePosixPath(relative).name: path for relative, path in paths.items()}
    ca = files.get('rootCA.crt')
    if ca is None or (('wall.crt' in files) != ('wall.key' in files)):
        fail('Wall TLS payload needs rootCA.crt and, if present, a complete serving pair')

    def openssl(*args):
        result = subprocess.run(['openssl', *map(str, args)], stdin=subprocess.DEVNULL,
                                capture_output=True, check=False, timeout=10)
        if result.returncode:
            fail('OpenSSL could not validate the approved Wall TLS files')
        return result.stdout

    pem = re.compile(rb'(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----\s*)+')
    for name in ('rootCA.crt', 'wall.crt'):
        if name in files and not pem.fullmatch(files[name].read_bytes()):
            fail('Wall TLS certificate must contain only PEM certificates: ' + name)
    if b'CA:TRUE' not in openssl('x509', '-in', ca, '-noout', '-ext', 'basicConstraints'):
        fail('Wall rootCA.crt must be a CA certificate')
    openssl('verify', '-CAfile', ca, ca)
    if 'wall.csr' in files:
        request = files['wall.csr']
        csr_pem = rb'\s*-----BEGIN CERTIFICATE REQUEST-----\s+[A-Za-z0-9+/=\s]+-----END CERTIFICATE REQUEST-----\s*'
        if not re.fullmatch(csr_pem, request.read_bytes()):
            fail('Wall certificate request must contain only a PEM request')
        openssl('req', '-in', request, '-noout', '-verify')
    if 'wall.crt' in files:
        cert, key = files['wall.crt'], files['wall.key']
        private_pem = rb'\s*-----BEGIN ((?:RSA |EC )?PRIVATE KEY)-----\s+[A-Za-z0-9+/=\s]+-----END \1-----\s*'
        if not re.fullmatch(private_pem, key.read_bytes()):
            fail('Wall serving key must contain exactly one private key')
        if b'CA:TRUE' in openssl('x509', '-in', cert, '-noout', '-ext', 'basicConstraints'):
            fail('Wall serving key may not belong to a CA certificate')
        public_key = openssl('x509', '-in', cert, '-noout', '-pubkey')
        if public_key != openssl('pkey', '-in', key, '-passin', 'pass:', '-pubout'):
            fail('Wall TLS serving certificate and key do not match')
        if 'wall.csr' in files and public_key != openssl('req', '-in', request, '-noout', '-pubkey'):
            fail('Wall certificate request does not match the serving certificate')
        if require_ccvm and not re.search(rb'(?:^|[,\s])DNS:ccvm(?:[,\s]|$)',
                                         openssl('x509', '-in', cert, '-noout', '-ext', 'subjectAltName')):
            fail('Wall serving certificate must include ccvm in its DNS SAN')
        hostname = ('-verify_hostname', 'ccvm') if require_ccvm else ()
        openssl('verify', *hostname, '-purpose', 'sslserver', '-CAfile', ca, '-untrusted', cert, cert)


def use_site_mold_db_port(text):
    """Bind the Mold dashboard connection to the site port loaded by config_wall."""
    tree = ast.parse(text)
    function = next((n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'configMoldUserDashboard'), None)
    if function is None:
        return text
    calls = [n for n in ast.walk(function) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == 'connect'
             and isinstance(n.func.value, ast.Name) and n.func.value.id == 'pymysql']
    if len(calls) != 1:
        fail('Unsupported Mold dashboard connection in config_wall.py')
    call = calls[0]
    port = next((k.value for k in call.keywords if k.arg == 'port'), None)
    expression = "int(mold_db_port.lstrip(':'))"
    lines = text.encode('utf-8').splitlines(keepends=True)
    if port is not None:
        if ast.dump(port) == ast.dump(ast.parse(expression, mode='eval').body):
            return text
        if not isinstance(port, ast.Constant) or port.value not in (3306, 13306):
            fail('Unsupported Mold dashboard port in config_wall.py')
        if port.lineno != port.end_lineno:
            fail('Unsupported multiline Mold dashboard port')
        line = lines[port.lineno - 1]
        lines[port.lineno - 1] = line[:port.col_offset] + expression.encode() + line[port.end_col_offset:]
    else:
        end = call.func.end_col_offset
        line = lines[call.func.end_lineno - 1]
        if line[end:end + 1] != b'(':
            fail('Unsupported Mold dashboard connection layout')
        lines[call.func.end_lineno - 1] = line[:end + 1] + ('port=' + expression + ', ').encode() + line[end + 1:]
    result = b''.join(lines).decode('utf-8')
    compile(result, 'config_wall.py', 'exec')
    return result


def use_site_mold_db_password(text):
    """Replace the legacy literal inside the product Mold dashboard connection."""
    model = ast.parse(text)
    update = next((n for n in model.body if isinstance(n, ast.FunctionDef)
                   and n.name == "configMoldUserDashboard"), None)
    if update is None:
        return text
    for statement in update.body:
        if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Call):
            continue
        connection = statement.value
        if not (isinstance(connection.func, ast.Attribute) and connection.func.attr == "connect"
                and isinstance(connection.func.value, ast.Name) and connection.func.value.id == "pymysql"):
            continue
        password = next((k for k in connection.keywords if k.arg == "password"), None)
        if not (password and isinstance(password.value, ast.Constant) and isinstance(password.value.value, str)
                and password.value.value):
            continue
        lines = text.splitlines(keepends=True)
        password_line = password.value.lineno
        old_line = lines[password_line - 1]
        indent = old_line[:len(old_line) - len(old_line.lstrip())]
        if (password_line != password.value.end_lineno or not old_line.strip().endswith(',')
                or not old_line.strip().startswith('password=')):
            fail("Unsupported literal Mold DB password layout in config_wall.py")
        port = "" if any(k.arg == "port" for k in connection.keywords) else (
            f"{indent}port=int(mold_db_port.lstrip(':')),\n"
        )
        lines[password_line - 1] = f'{indent}**{{"password": mold_db_auth}},\n' + port
        indent = " " * statement.col_offset
        lines[statement.lineno - 1:statement.lineno - 1] = [
            f'{indent}with open("/{NETDIVE}/netdive.yml", encoding="utf-8") as config:\n',
            f'{indent}    mold_db_config = yaml.safe_load(config)["mold"]["db"]\n',
            f'{indent}with open(mold_db_config["passwordFile"], encoding="utf-8") as credential:\n',
            f'{indent}    mold_db_auth = credential.read().strip()\n',
        ]
        return ''.join(lines)
    return text


def read_text(root, relative, sha256=None):
    path = source_at(root, relative)
    with regular_stream(path) as stream:
        mode = os.fstat(stream.fileno()).st_mode
        if mode & (stat.S_ISUID | stat.S_ISGID):
            fail(f"Unexpected set-id mode: {relative}")
        data = stream.read(MAX_TEXT + 1)
    if len(data) > MAX_TEXT:
        fail(f"Reviewed configuration exceeds the size limit: {relative}")
    checksum = hashlib.sha256(data).hexdigest()
    if sha256 is not None and checksum != sha256:
        fail(f"Reviewed source changed: {relative}")
    return data.decode("utf-8"), checksum


def yaml_backend():
    try:
        import yaml
    except ImportError:
        fail("PyYAML is required when selecting YAML configuration or Prometheus rules")
    return yaml


def read_yaml(text, path):
    yaml = yaml_backend()
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        # Parser diagnostics can quote a line with a secret.
        fail(f"Cannot parse the reviewed YAML: {path}")


def prometheus_rules(config, relative):
    if not isinstance(config, dict):
        fail(f"Expected a Prometheus configuration mapping: {relative}")
    parent = PurePosixPath(relative).parent
    rule_files = config.get("rule_files") or []
    if not isinstance(rule_files, list):
        fail(f"Invalid Prometheus rule_files list: {relative}")
    for pattern in rule_files:
        if not isinstance(pattern, str):
            fail(f"Invalid Prometheus rule_files entry: {relative}")
        candidate = PurePosixPath(pattern)
        if candidate.is_absolute():
            candidate = PurePosixPath(*candidate.parts[1:])
        else:
            candidate = parent / candidate
        if ".." in candidate.parts or not candidate.as_posix().startswith(WALL + "/prometheus/"):
            # Site-managed includes are not product rules in this profile.
            continue
        yield candidate.as_posix()


def reference_matches(path, pattern):
    parts = PurePosixPath(path).parts
    segments = PurePosixPath(pattern).parts
    return len(parts) == len(segments) and all(
        fnmatch.fnmatchcase(part, segment) for part, segment in zip(parts, segments)
    )


def clean_prometheus(config, jobs, relative):
    if not jobs or any(not isinstance(name, str) or not name for name in jobs):
        fail("Review a nonempty prometheus_jobs list when including prometheus.yml")
    if len(jobs) != len(set(jobs)):
        fail("Duplicate reviewed Prometheus job")
    out = {}
    global_fields = dict(config.get("global") or {})
    global_fields.pop("external_labels", None)
    if global_fields:
        out["global"] = global_fields
    selected = {}
    for job in config.get("scrape_configs") or []:
        if not isinstance(job, dict):
            fail(f"Invalid Prometheus scrape job: {relative}")
        name = job.get("job_name")
        if name not in jobs:
            continue
        if name in selected or job.get("metrics_path") == "/federate":
            fail(f"Duplicate or federation job in reviewed Prometheus defaults: {relative}")
        portable = {
            key: value for key, value in job.items()
            if key != "static_configs" and not key.endswith("_sd_configs")
            and key not in {
                "basic_auth", "authorization", "oauth2", "tls_config", "bearer_token",
                "bearer_token_file", "proxy_url", "proxy_from_environment", "proxy_connect_header",
                "http_headers",
            }
        }
        # Blackbox exporter address/port can be specific to the source site.
        for field in ("relabel_configs", "metric_relabel_configs"):
            if field in portable:
                portable[field] = [
                    item for item in portable[field]
                    if not private_address(str(item.get("replacement", "")))
                ]
        selected[name] = portable
    if set(selected) != set(jobs):
        fail("At least one reviewed Prometheus job is absent from the source")
    out["scrape_configs"] = [selected[name] for name in jobs]
    inspect_model(out, relative)
    return yaml_backend().safe_dump(out, sort_keys=False)


def clean_grafana_ini(text, relative):
    global_section = "__wall_global__"
    source = configparser.ConfigParser(interpolation=None, strict=True, delimiters=("=",))
    try:
        # Grafana's INI syntax permits app_mode and other global keys
        # before its first named section.
        source.read_string(f"[{global_section}]\n" + text.lstrip("\ufeff"))
    except configparser.Error:
        fail(f"Cannot parse the reviewed Grafana INI: {relative}")
    result = configparser.ConfigParser(interpolation=None)
    omitted = []
    for section, entries in ((source.default_section, source.defaults()), *(
        (name, source[name]) for name in source.sections()
    )):
        result[section] = {}
        for key, value in entries.items():
            if is_secret_key(key) or private_address(value) or (
                section == "database" and key in {"url", "host", "user", "name", "path"}
            ):
                omitted.append(f"{section}.{key}")
                continue
            inspect_text(value, relative)
            result[section][key] = value
    if not set(result.sections()) - {global_section}:
        fail(f"Grafana INI contains no configuration sections: {relative}")
    output = io.StringIO()
    result.write(output)
    return output.getvalue().replace(f"[{global_section}]\n", "", 1), sorted(set(omitted))


def candidate_files(root):
    for relative in (*DEFAULT_POLICIES, SITE_PORTS_HELPER, *sorted(WALL_TLS)):
        try:
            path = source_at(root, relative)
        except FileNotFoundError:
            continue
        if path.is_file():
            yield relative
    for unit in UNITS.values():
        parent = "etc/systemd/system/" + unit + ".d"
        try:
            directory = source_at(root, parent)
        except FileNotFoundError:
            continue
        for child in sorted(directory.iterdir()):
            relative = child.relative_to(root).as_posix()
            if default_policy(relative):
                yield relative
    for relative in (*(PLUGIN_DIR + name for name in sorted(PRODUCT_PLUGINS)), GRAFANA + "/conf/provisioning"):
        try:
            base = source_at(root, relative)
        except FileNotFoundError:
            continue
        for path in sorted(base.rglob("*")):
            child = path.relative_to(base).as_posix()
            if excluded(child) or path.is_dir():
                continue
            target = relative + "/" + child
            if default_policy(target):
                yield target


def survey(root):
    candidates = set(candidate_files(root))
    rules_status = "no-config"
    if PROMETHEUS_CONFIG in candidates:
        try:
            text, _ = read_text(root, PROMETHEUS_CONFIG)
            config = read_yaml(text, PROMETHEUS_CONFIG)
            for pattern in prometheus_rules(config, PROMETHEUS_CONFIG):
                candidates.update(
                    path.relative_to(root).as_posix() for path in root.glob(pattern)
                    if path.is_file() and
                    default_policy(path.relative_to(root).as_posix()) == "merge-approved-prometheus-rules"
                )
            rules_status = "inspected"
        except ValueError:
            rules_status = "unavailable"
    return {
        "paths": {
            "/" + path: {
                "sha256": file_digest(source_at(root, path)),
                "policy": default_policy(path),
            }
            for path in sorted(candidates)
        },
        "prometheus_rule_scan": rules_status,
        "plugin_descriptor_present": PLUGIN_ROOT + "/plugin.json" in candidates,
    }


def plugin_metadata(root, paths, selected):
    names = {path[len(PLUGIN_DIR):].split("/", 1)[0] for path in paths}
    candidates = set(candidate_files(root)) if names else set()
    return {name: inspect_plugin(root, name, paths, selected, candidates) for name in sorted(names)}


def inspect_plugin(root, name, paths, selected, candidates):
    # Compare the complete eligible on-disk distribution to the reviewed set.
    prefix = PLUGIN_DIR + name + "/"
    expected = {path for path in candidates if path.startswith(prefix)}
    required = {prefix + "plugin.json", prefix + "module.js"}
    if expected != {path for path in paths if path.startswith(prefix)} or not required.issubset(paths):
        fail(f"The reviewed {name} plugin must contain its complete eligible distribution")
    descriptor, _ = read_text(root, prefix + "plugin.json", selected[prefix + "plugin.json"])
    try:
        plugin = json.loads(descriptor)
        if plugin.get("id") != name or not plugin["info"]["version"]:
            fail(f"Invalid plugin identity or version: {name}")
        if plugin.get("backend"):
            executable = plugin["executable"] + "_linux_amd64"
            target = prefix + safe_relative(executable).as_posix()
            if target not in paths:
                fail(f"Plugin distribution is missing its Linux amd64 backend: {name}")
            with regular_stream(source_at(root, target)) as stream:
                header = stream.read(20)
                if (
                    header[:6] != b"\x7fELF\x02\x01"
                    or int.from_bytes(header[18:20], "little") != 62
                    or not stat.S_IMODE(os.fstat(stream.fileno()).st_mode) & 0o111
                ):
                    fail(f"Plugin backend is not an executable Linux amd64 ELF: {name}")
        return {
            "version": plugin["info"]["version"],
            "grafana_dependency": plugin.get("dependencies", {}).get("grafanaDependency"),
            "signed_manifest_present": prefix + "MANIFEST.txt" in paths,
        }
    except (KeyError, TypeError, AttributeError):
        fail(f"Invalid plugin metadata: {name}")


def verify_plugin_versions(plugins, grafana_version):
    comparisons = {'=': operator.eq, '>=': operator.ge, '>': operator.gt, '<=': operator.le, '<': operator.lt}
    version = r'(\d+)\.(\d+)\.(\d+)(-[\w.-]+)?(?:\+[\w.-]+)?'

    def comparable(match):
        major, minor, patch, prerelease = match.groups()[-4:]
        return (int(major), int(minor), int(patch), prerelease is None)

    installed = re.fullmatch(version, grafana_version or '')
    for name, descriptor in plugins.items():
        constraint = descriptor.get('grafana_dependency')
        if not constraint or constraint == '*':
            continue
        if not installed:
            fail(f'Cannot verify Grafana version required by {name}; package with --probe-versions')
        for bound in re.sub(r'([<>=]+)\s+', r'\1', constraint).split():
            match = re.fullmatch(r'([<>]=?|=)?' + version, bound)
            if not match or match.group(5):
                fail(f'Unverified Grafana version constraint for {name}: {constraint}')
            if not comparisons[match.group(1) or '='](comparable(installed), comparable(match)):
                fail(f'Grafana {grafana_version} does not satisfy {name}: {constraint}')


def normalized_distribution(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def reviewed_wheels(root, approvals, imports):
    if not isinstance(approvals, dict):
        fail("python_wheels must map absolute template wheel paths to SHA-256")
    entries, metadata, requires = [], {}, set()
    for absolute, sha256 in sorted(approvals.items()):
        if (
            not isinstance(absolute, str) or not absolute.startswith("/")
            or not isinstance(sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", sha256)
        ):
            fail("Python wheels require reviewed template paths and SHA-256")
        relative = safe_relative(absolute[1:]).as_posix()
        name = PurePosixPath(relative).name
        if excluded(relative) or not re.fullmatch(r"[a-zA-Z0-9_.+-]+\.whl", name):
            fail("Invalid reviewed Python wheel path")
        source = source_at(root, relative)
        if file_digest(source) != sha256:
            fail(f"Reviewed Python wheel changed: {name}")
        try:
            with regular_stream(source) as stream, zipfile.ZipFile(stream) as archive:
                members = [entry for entry in archive.infolist()
                           if entry.filename.endswith(".dist-info/METADATA")]
                if len(members) != 1 or members[0].file_size > 256 * 1024:
                    fail(f"Invalid Python wheel metadata: {name}")
                metadata_file = BytesParser().parsebytes(archive.read(members[0]))
        except zipfile.BadZipFile:
            fail(f"Invalid Python wheel: {name}")
        distribution = normalized_distribution(metadata_file.get("Name", ""))
        version = metadata_file.get("Version", "")
        if (
            not distribution or not version or distribution in metadata
            or normalized_distribution(name.split("-")[0]) != distribution
        ):
            fail(f"Invalid or duplicate Python wheel distribution: {name}")
        dependencies = metadata_file.get_all("Requires-Dist", [])
        inspect_text("\n".join([version, *dependencies]), name)
        metadata[distribution] = {"version": version, "requires_dist": dependencies}
        for requirement in dependencies:
            match = re.match(r"[A-Za-z0-9._-]+", requirement)
            if match:
                requires.add(normalized_distribution(match.group()))
        entries.append((WHEEL_STAGE + name, source, {
            "source_path": absolute, "source_sha256": sha256, "policy": "stage-python-wheel",
        }))
    direct = {normalized_distribution(PYTHON_DEPENDENCIES[name])
              for name in imports.intersection(PYTHON_DEPENDENCIES) if name != "ablestack"}
    if metadata and (not direct.intersection(metadata) or set(metadata) - direct - requires):
        fail("Reviewed Python wheels must support the selected template scripts")
    return entries, metadata


def collect_defaults(root, plan, *, reconfigure=False, serving_dir=None, require_ccvm_tls=False):
    if not isinstance(plan, dict) or set(plan) - {"files", "prometheus_jobs", "required_plugins", "python_wheels"}:
        fail("Invalid product defaults approval plan")
    selected = {}
    for path, checksum in plan["files"].items():
        if not isinstance(path, str) or not path.startswith("/") or not isinstance(checksum, str):
            fail("Product defaults require absolute source paths and SHA-256 strings")
        relative = safe_relative(path[1:]).as_posix()
        if (default_policy(relative) in {None, "stage-python-wheel"}
                or (relative == SITE_PORTS_HELPER and not reconfigure)
                or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            fail(f"Unapproved product defaults path or checksum: {relative}")
        selected[relative] = checksum
    if not selected:
        fail("Product defaults approval plan is empty")
    native_config = SITE_PORTS_HELPER in selected
    if reconfigure and not native_config:
        try:
            source_at(root, SITE_PORTS_HELPER)
        except FileNotFoundError:
            pass
        else:
            fail('Approve the template site_ports.py checksum in the reconfiguration plan')
    if serving_dir and not WALL_SERVING_PAIR <= selected.keys():
        fail('A staged Wall serving certificate needs approved wall.crt and wall.key hashes')
    tls_files = {path: source_at(serving_dir, PurePosixPath(path).name)
                 if serving_dir and path in WALL_SERVING_PAIR else source_at(root, path)
                 for path in WALL_TLS & selected.keys()}
    if tls_files and not reconfigure:
        fail('Wall TLS files are only approved for the private wall-reconfigure bundle')
    verify_wall_tls(tls_files, require_ccvm=bool(serving_dir) or require_ccvm_tls)
    if reconfigure and RECONFIGURE_REQUIRED - selected.keys():
        missing = ", ".join("/" + path for path in sorted(RECONFIGURE_REQUIRED - selected.keys()))
        fail(f"Reconfiguration approval lacks required template files: {missing}")

    plugins = plugin_metadata(root, [p for p in selected if p.startswith(PLUGIN_DIR)], selected)
    required_plugins = plan.get("required_plugins", [])
    if not isinstance(required_plugins, list) or any(name not in plugins for name in required_plugins):
        fail("A reviewed required product plugin is absent from the bundle")
    rules = [p for p in selected if default_policy(p) == "merge-approved-prometheus-rules"]
    jobs = plan.get("prometheus_jobs", [])
    if not isinstance(jobs, list) or (jobs and (PROMETHEUS_CONFIG not in selected or reconfigure)):
        fail("prometheus_jobs requires an approved prometheus.yml")
    config = None
    if PROMETHEUS_CONFIG in selected or rules:
        config = read_yaml(
            read_text(root, PROMETHEUS_CONFIG, selected.get(PROMETHEUS_CONFIG))[0],
            PROMETHEUS_CONFIG,
        )
        includes = tuple(prometheus_rules(config, PROMETHEUS_CONFIG))
        if any(not any(reference_matches(path, pattern) for pattern in includes) for path in rules):
            fail("Reviewed rule is absent from the template's Prometheus rule_files")
        if rules and PROMETHEUS_CONFIG not in selected:
            fail("Review prometheus.yml with rules to bind their source configuration")

    entries, imports = [], set()
    for path, checksum in sorted(selected.items()):
        policy = default_policy(path)
        source = tls_files[path] if path in tls_files else source_at(root, path)
        info = source.stat()
        attributes = {
            "source_path": "/" + path, "source_sha256": checksum, "policy": policy,
            "source_mode": format(stat.S_IMODE(info.st_mode), "04o"),
            "source_uid": info.st_uid, "source_gid": info.st_gid,
        }
        if reconfigure:
            if policy == 'install-missing-wall-tls':
                attributes['apply_policy'] = 'install-tls-when-missing'
            elif path.endswith(".py") or policy == "replace-product-plugin":
                attributes["apply_policy"] = "replace-approved-product-file"
            elif policy == "reference-scvm-only":
                attributes["apply_policy"] = "reference-only"
            else:
                attributes["apply_policy"] = "stage-default-preserve-site"
        if policy == "replace-product-plugin":
            # A plugin may contain a Linux executable. Bind every file to the
            # approved distribution and keep the files byte-for-byte identical.
            entries.append((path, source, attributes))
            continue
        if policy == 'install-missing-wall-tls':
            if serving_dir and path in WALL_SERVING_PAIR:
                attributes['source_path'] = 'approved-tls/' + PurePosixPath(path).name
            if path.endswith('/wall.cnf'):
                inspect_text(read_text(root, path, checksum)[0], path, allow_private_addresses=True)
            entries.append((path, source, attributes))
            continue
        text, _ = read_text(root, path, checksum)
        if reconfigure and path == WALL_CONFIG and not native_config:
            # Existing templates can still produce a bundle for the legacy updater path.
            remove_reviewed_monitoring_cleanup(text)
            updated = use_site_mold_db_password(text)
            if updated != text:
                text = updated
                attributes["transformation"] = "reference-site-mold-db-password-file"
        elif reconfigure and path.startswith(WALL + "/python/"):
            check_monitoring_data_removal(text)
        if reconfigure and path == WALL_CONFIG:
            updated = use_site_mold_db_port(text)
            if updated != text:
                text = updated
                attributes.setdefault("transformation", "site-mold-db-port")
        if path == PROMETHEUS_CONFIG and not reconfigure:
            data = clean_prometheus(config, jobs, path).encode("utf-8")
            attributes["transformation"] = "approved-jobs-without-site-targets"
        elif policy == "merge-grafana-defaults":
            if reconfigure:
                try:
                    inspect_text(text, path, allow_private_addresses=True)
                except BundleError:
                    attributes["transformation"] = "ini-with-protected-keys-omitted"
            if not reconfigure or "transformation" in attributes:
                text, omitted = clean_grafana_ini(text, path)
                inspect_text(text, path)
                attributes["transformation"] = "ini-with-protected-keys-omitted"
                attributes["omitted_keys"] = omitted
            data = text.encode("utf-8")
        else:
            checked = mask_netdive_credential_paths(text) if policy == "merge-netdive-defaults" else text
            if reconfigure and path == WALL + "/python/config_wall.py":
                checked = re.sub(r'''(?m)^JAVA_TRUSTSTORE_PASSWORD *= *(['"])changeit\1 *$''', '', checked)
            inspect = inspect_api_script if path in WALL_API_SCRIPTS else inspect_text
            inspect(checked, path, allow_private_addresses=reconfigure)
            if path.endswith((".yaml", ".yml")):
                model = read_yaml(checked, path)
                inspect_model(model, path, allow_private_addresses=reconfigure)
                if policy == "merge-approved-prometheus-rules" and (
                    not isinstance(model, dict) or not isinstance(model.get("groups"), list)
                ):
                    fail(f"Expected a Prometheus rule group list: {path}")
            elif path.endswith(".json"):
                inspect_model(json.loads(text), path, allow_private_addresses=reconfigure)
            if path.endswith(".py"):
                imports.update(python_imports(text, path))
            data = text.encode("utf-8")
        payload = source if reconfigure and "transformation" not in attributes else data
        entries.append((path, payload, attributes))
    if "wall_release" in imports and WALL + "/python/wall_release.py" not in selected:
        fail("An approved configuration script needs its template wall_release.py companion")
    if 'wall_api' in imports and WALL + '/python/wall_api.py' not in selected:
        fail('An approved Grafana API script needs its template wall_api.py companion')
    wheels, distributions = reviewed_wheels(root, plan.get("python_wheels", {}), imports)
    entries.extend(wheels)
    return entries, {
        "value": None,
        "source": "reviewed-reconfiguration-files" if reconfigure else "reviewed-template-defaults",
        "plugins": plugins,
        "python_imports": sorted(imports),
        "python_dependencies": {name: PYTHON_DEPENDENCIES[name]
                                for name in sorted(imports.intersection(PYTHON_DEPENDENCIES))},
        "python_wheels": distributions,
    }
