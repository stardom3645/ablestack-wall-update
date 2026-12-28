"""Read-only Diplo CCVM package creation and verification (Python 3.9+)."""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from policy import (
    COMPONENTS, DEFAULT_PROFILES, EXECUTABLES, GRAFANA, NETDIVE, PROFILES, PROMTAIL_ALIASES, RELEASES, UNITS,
    RECONFIGURE_REQUIRED, SEED_FILES, SITE_PORTS_HELPER, WALL, WALL_CONFIG, WALL_SERVING_PAIR,
    content_path, default_policy, excluded, payload_allowed,
)
from product_defaults import collect_defaults, survey, verify_plugin_versions
from product_seed import approved_product_seeds, prepare_diplo_seeds, prepare_system_vm_seeds
from seed_content import export_seed
from source_safety import inspect_model, inspect_text

from source_io import BundleError, digest, fail, file_digest, regular_stream, safe_relative, source_at


ARCHIVE = "wall-payload.tar.gz"
MANIFEST = "manifest.json"
SUMS = "SHA256SUMS"
SCHEMA_VERSION = 1
MANIFEST_LIMIT = 32 * 1024 * 1024
HASH_RE = re.compile(r"[a-f0-9]{64}")
VERSION_RE = re.compile(r"\b\d+\.\d+\.\d+(?:[+._-][a-zA-Z0-9][a-zA-Z0-9+._-]*)?")
SENSITIVE_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|glsa_)[A-Za-z0-9_]{16,}"
    r"|https?://[^\s/@:]+:[^\s/@]+@"
    r"|(?im:^[ \t]*(?:password|secret|token|api_key|secret_key|bearer_token)"
    r"[ \t]*:[ \t]*(?![\"']?(?:\${|\{\{|$|#))\S+)"
)
SECRET_KEYS = {
    "authorization", "password", "secret", "token", "apikey",
    "secretkey", "bearertoken", "securejsondata",
}


def json_bytes(document):
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def file_fields(info):
    return {
        "mode": format(stat.S_IMODE(info.st_mode), "04o"),
        "uid": info.st_uid,
        "gid": info.st_gid,
        "size": info.st_size,
    }


def elf_architecture(header, relative):
    if len(header) < 20 or header[:6] != b"\x7fELF\x02\x01":
        fail(f"Expected a Linux 64-bit little-endian ELF: {relative}")
    if int.from_bytes(header[18:20], "little") != 62:
        fail(f"Expected a Diplo x86_64 executable: {relative}")
    return "x86_64"


def inspect_file(root, relative, component, archived_path=None):
    path = source_at(root, relative)
    with regular_stream(path) as stream:
        first = os.fstat(stream.fileno())
        fields = file_fields(first)
        if first.st_mode & (stat.S_ISUID | stat.S_ISGID):
            fail(f"Unexpected set-id mode: {relative}")
        target = archived_path or relative
        if target in EXECUTABLES:
            if not first.st_mode & 0o111:
                fail(f"Source executable has no execute bit: {relative}")
            fields["architecture"] = elf_architecture(stream.read(20), relative)
            stream.seek(0)
        if target.endswith(".yaml") or component == "grafana-content":
            if first.st_size > MANIFEST_LIMIT:
                fail(f"Configuration or export is too large: {relative}")
            data = stream.read()
            text = data.decode("utf-8")
            if SENSITIVE_TEXT.search(text):
                fail(f"Credential-like value in configuration or export: {relative}")
            if target.endswith(".yaml"):
                inspect_text(text, relative)
            if component == "grafana-content":
                validate_export(data, target)
            stream.seek(0)
        checksum = digest(stream)
        last = os.fstat(stream.fileno())
        if (first.st_ctime_ns, first.st_mtime_ns, first.st_size) != (
            last.st_ctime_ns, last.st_mtime_ns, last.st_size,
        ):
            fail(f"Source changed during inspection: {relative}")
    return {"path": target, "component": component, "sha256": checksum, **fields}, path


def walk_tree(root, relative):
    tree = source_at(root, relative)
    if not tree.is_dir():
        fail(f"Expected a source directory: {relative}")

    def on_error(error):
        raise error

    for directory, subdirs, files in os.walk(tree, onerror=on_error):
        directory = Path(directory)
        subdirs[:] = sorted(
            name for name in subdirs if not excluded((directory / name).relative_to(root).as_posix())
        )
        for name in subdirs:
            source_at(root, (directory / name).relative_to(root).as_posix())
        for name in sorted(files):
            file_path = (directory / name).relative_to(root).as_posix()
            if not excluded(file_path):
                yield file_path


def validate_export(data, relative):
    payload = json.loads(data)
    if not isinstance(payload, dict):
        fail(f"Expected a JSON object: {relative}")
    parts = safe_relative(relative).parts
    resource = payload.get("dashboard", payload) if parts[2] == "dashboards" else payload
    uid = PurePosixPath(relative).stem
    if not isinstance(resource, dict) or resource.get("uid") != uid:
        fail(f"Export UID must match the filename: {relative}")
    if parts[2] == "dashboards" and not isinstance(resource.get("panels"), list):
        fail(f"Expected a dashboard model: {relative}")
    if parts[2] == "alerts" and not isinstance(resource.get("data"), list):
        fail(f"Expected a per-UID alert model: {relative}")
    pending = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                normalized = re.sub(r"[^a-z]", "", key.lower())
                if normalized in SECRET_KEYS and child:
                    fail(f"Sensitive field in reviewed export: {relative}")
                if isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)


def source_paths(root, component):
    spec = COMPONENTS[component]
    yield from spec["required"]
    for optional in spec["optional"]:
        try:
            source_at(root, optional)
        except FileNotFoundError:
            continue
        yield optional
    for tree, required in spec["trees"]:
        try:
            source_at(root, tree)
        except FileNotFoundError:
            if required:
                fail(f"Required source directory absent: {tree}")
            continue
        yield from (path for path in walk_tree(root, tree) if path not in spec["required"])


def inspect_component_file(root, relative, component, release):
    if release == "europa" and relative in PROMTAIL_ALIASES:
        try:
            source_at(root, relative)
        except FileNotFoundError:
            alias = PROMTAIL_ALIASES[relative]
            item, source = inspect_file(root, alias, component, relative)
            return {**item, "source_path": "/" + alias, "source_sha256": item["sha256"]}, source
    return inspect_file(root, relative, component)


def validate_grafana_assets(selected):
    name = GRAFANA + "/public/build/assets-manifest.json"
    files = {entry["path"]: (entry, path) for entry, path in selected}
    entry, source = files[name]
    with regular_stream(source) as stream:
        manifest = stream.read(MANIFEST_LIMIT + 1)
    if len(manifest) > MANIFEST_LIMIT or hashlib.sha256(manifest).hexdigest() != entry["sha256"]:
        fail("Grafana assets manifest changed during inspection or exceeds the size limit")
    try:
        entrypoints = json.loads(manifest)["entrypoints"]
        app_js = entrypoints["app"]["assets"]["js"]
        if not isinstance(app_js, list) or not app_js:
            fail("Grafana assets manifest has no app JavaScript entrypoint")
        for entrypoint in entrypoints.values():
            for resources in entrypoint["assets"].values():
                if not isinstance(resources, list):
                    fail("Unsupported Grafana assets manifest entrypoint")
                for resource in resources:
                    relative = safe_relative(resource).as_posix()
                    if not relative.startswith("public/build/") or GRAFANA + "/" + relative not in files:
                        fail(f"Grafana entrypoint asset is missing: {relative}")
    except (KeyError, TypeError, AttributeError):
        fail("Unsupported Grafana assets manifest format")


def probe_command(argv):
    return subprocess.run(
        argv,
        cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=10, check=False,
    )


def probe_version(root, component):
    spec = COMPONENTS[component]
    unit = UNITS[component]
    executable = source_at(root, spec["required"][0])
    service = probe_command([
        "/usr/bin/systemctl", "show", "--property=ExecStart", "--value", unit,
    ])
    paths = re.findall(rb"\{\s*path=([^\s;]+)", service.stdout)
    if service.returncode != 0 or paths != [os.fsencode(executable)]:
        fail(f"Effective ExecStart differs from the allowlist or cannot be read: {unit}")
    result = probe_command([str(executable), *spec["version_args"]])
    match = VERSION_RE.search(result.stdout.decode("utf-8", errors="replace"))
    if result.returncode != 0 or match is None:
        fail(f"Version probe failed: {component}")
    return {"value": match.group(), "source": "version-command", "unit": unit}


def load_plan(path):
    with regular_stream(path) as stream:
        return json.load(stream)


def staged_bytes(path, component, data, attributes):
    return {
        "path": path, "component": component, "size": len(data),
        "mode": "0600", "uid": 0, "gid": 0,
        "sha256": hashlib.sha256(data).hexdigest(), **attributes,
    }, data


def collect(args):
    root = args.root.resolve(strict=True)
    if not root.is_dir():
        fail("Source root is not a directory")
    if args.probe_versions and root != Path("/"):
        fail("--probe-versions is supported only on the running Linux template")
    if args.probe_versions and not sys.platform.startswith("linux"):
        fail("--probe-versions requires Linux")
    release = args.release
    profiles = args.profiles or DEFAULT_PROFILES
    if len(set(profiles)) != len(profiles):
        fail("Duplicate profiles")
    has_content = args.content_dir is not None or args.seed_plan is not None
    if ("wall-content" in profiles) != has_content:
        fail("Select wall-content with one of --content-dir or --seed-plan")
    if ("wall-defaults" in profiles) != (args.defaults_plan is not None):
        fail("Select wall-defaults and --defaults-plan together")
    reconfigure = "wall-reconfigure" in profiles
    if reconfigure != (args.reconfigure_plan is not None) or (reconfigure and len(profiles) != 1):
        fail("Select wall-reconfigure on its own and provide --reconfigure-plan")
    reconfigure_plan = load_plan(args.reconfigure_plan) if reconfigure else {}
    if reconfigure and (not isinstance(reconfigure_plan, dict)
                        or not {"defaults", "seeds"} <= reconfigure_plan.keys()
                        or reconfigure_plan.keys() - {"defaults", "seeds", "retain_template_auth"}
                        or type(reconfigure_plan.get("retain_template_auth", False)) is not bool):
        fail("Reconfiguration plan needs defaults and seeds approvals")
    common_dir = args.common_seed_dir.resolve(strict=True) if args.common_seed_dir else None
    if common_dir and (release != 'europa' or not reconfigure or not reconfigure_plan.get('retain_template_auth')):
        fail('Common seeds require an Europa wall-reconfigure build with approved initial authentication')
    template_seeds = common_dir == root / GRAFANA / 'data'
    serving_dir = args.serving_tls_dir.resolve(strict=True) if args.serving_tls_dir else None
    if serving_dir and not common_dir:
        fail('A reviewed Wall serving pair is only accepted for the Europa common bundle')
    if args.template_id and not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", args.template_id):
        fail("Template ID must be an opaque label of letters, digits, hyphens or underscores")
    files, sources, versions = [], {}, {}
    for profile in profiles:
        for component in PROFILES[profile]:
            if component in {"product-defaults", "reconfigure-defaults"}:
                selected = []
                raw = component == "reconfigure-defaults"
                plan = reconfigure_plan["defaults"] if raw else load_plan(args.defaults_plan)
                defaults, version = collect_defaults(root, plan, reconfigure=raw, serving_dir=serving_dir if raw else None,
                                                     require_ccvm_tls=raw and template_seeds)
                for path, source, attributes in defaults:
                    target = ("reconfigure/" if raw else "defaults/") + path
                    if isinstance(source, bytes):
                        entry, data = staged_bytes(target, component, source, attributes)
                        if raw:
                            entry.update(mode=attributes["source_mode"], uid=attributes["source_uid"],
                                         gid=attributes["source_gid"])
                        selected.append((entry, data))
                    else:
                        if raw and serving_dir and path in WALL_SERVING_PAIR:
                            entry, source = inspect_file(serving_dir, PurePosixPath(path).name, component, target)
                        else:
                            relative = attributes["source_path"].lstrip("/")
                            entry, source = inspect_file(root, relative, component, target)
                        if entry["sha256"] != attributes["source_sha256"]:
                            fail(f"Reviewed product asset changed: {path}")
                        if attributes['policy'] == 'install-missing-wall-tls' and path.endswith('/wall.key'):
                            entry['mode'] = '0600'
                        if default_policy(path) == "replace-product-plugin" and path.endswith((".json", ".ini", ".conf")):
                            if entry["size"] > MANIFEST_LIMIT:
                                fail(f"Reviewed plugin configuration exceeds the size limit: {path}")
                            with regular_stream(source) as stream:
                                data = stream.read(MANIFEST_LIMIT + 1)
                            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                                fail(f"Reviewed plugin source changed: {path}")
                            inspect_text(data.decode("utf-8"), path)
                            if path.endswith(".json"):
                                inspect_model(json.loads(data), path)
                        selected.append(({**entry, **attributes}, source))
                if raw and common_dir and '/' + SITE_PORTS_HELPER not in plan["files"]:
                    helper = Path(__file__).resolve().parents[2] / 'update/site_ports.py'
                    with regular_stream(helper) as stream:
                        data = stream.read(MANIFEST_LIMIT + 1)
                    if len(data) > MANIFEST_LIMIT:
                        fail('Wall site ports helper exceeds the package size limit')
                    selected.append(staged_bytes('reconfigure/' + SITE_PORTS_HELPER, component, data, {
                        'mode': '0644', 'source_path': 'tool/update/site_ports.py',
                        'source_sha256': hashlib.sha256(data).hexdigest(), 'policy': 'install-bundled-site-port-helper',
                    }))
            elif component == "grafana-product-db":
                retain_template_auth = reconfigure_plan.get("retain_template_auth", False)
                seeds, dependencies = approved_product_seeds(root, reconfigure_plan["seeds"],
                                                             retain_template_auth=retain_template_auth, common_dir=common_dir)
                if set(dependencies) - versions["reconfigure-defaults"]["plugins"].keys():
                    fail("Approved product seeds require missing Grafana plugins: " + ", ".join(
                        sorted(set(dependencies) - versions["reconfigure-defaults"]["plugins"].keys()),
                    ))
                selected = []
                for variant, checksum in seeds.items():
                    relative = SEED_FILES[variant]
                    external_seeds = common_dir and not template_seeds
                    source_relative = PurePosixPath(relative).name if external_seeds else relative
                    entry, source = inspect_file(common_dir if external_seeds else root, source_relative, component,
                                                 "reconfigure/" + relative)
                    if entry["sha256"] != checksum:
                        fail(f"Product seed changed after inspection: {variant}")
                    selected.append(({
                        **entry, "source_path": ('common/' + source_relative if external_seeds else '/' + relative),
                        "source_sha256": checksum,
                        "policy": "install-seed-for-config-wall-initDB", "variant": variant,
                    }, source))
                version = {"value": None, "source": "approved-product-seeds", "seeds": seeds,
                           "datasource_plugin_types": dependencies}
                if retain_template_auth:
                    version["retain_template_auth"] = True
            elif component == "grafana-content" and args.seed_plan is not None:
                assets, version = export_seed(root, load_plan(args.seed_plan))
                selected = [staged_bytes(target, component, data, attributes)
                            for target, data, attributes in assets]
            elif component == "grafana-content":
                content_root = args.content_dir.resolve(strict=True)
                selected = []
                for variant in ("org", "gfs"):
                    for kind in ("dashboards", "alerts"):
                        try:
                            zone = source_at(content_root, f"{variant}/{kind}")
                        except FileNotFoundError:
                            continue
                        for child in sorted(zone.iterdir()):
                            rel = child.relative_to(content_root).as_posix()
                            if content_path("content/" + rel):
                                selected.append(inspect_file(
                                    content_root, rel, component, "content/" + rel,
                                ))
                if not selected:
                    fail("No reviewed dashboard or alert exports found")
                version = {"value": None, "source": "reviewed-exports"}
            else:
                selected = [
                    inspect_component_file(root, relative, component, release)
                    for relative in source_paths(root, component)
                ]
                version = {"value": None, "source": "unprobed"}
                if args.probe_versions:
                    version = probe_version(root, component)
                if component == "grafana":
                    validate_grafana_assets(selected)
            versions[component] = version
            for item, source in selected:
                files.append(item)
                sources[item["path"]] = source
    if {"grafana-content", "product-defaults"}.issubset(versions):
        dependencies = set(versions["grafana-content"].get("datasource_plugin_types", ()))
        if dependencies - versions["product-defaults"]["plugins"].keys():
            fail("The seed references Infinity but its approved distribution is absent")
    if {"grafana", "product-defaults"}.issubset(versions):
        if "defaults/" + GRAFANA + "/conf/defaults.ini" not in sources:
            fail("Review Grafana conf/defaults.ini when bundling the runtime with product defaults")
    if reconfigure and versions["grafana"]["value"]:
        verify_plugin_versions(versions["reconfigure-defaults"]["plugins"], versions["grafana"]["value"])
    inventory = {
        "schema_version": SCHEMA_VERSION, "role": release + "-ccvm",
        "template_id": args.template_id,
        "profiles": list(profiles), "components": versions,
        "files": sorted(files, key=lambda item: item["path"]),
    }
    if common_dir:
        inventory['target_releases'] = list(RELEASES)
    return inventory, sources


def preflight(args):
    inventory, _ = collect(args)
    sys.stdout.buffer.write(json_bytes(inventory))


def inspect_defaults(args):
    root = args.root.resolve(strict=True)
    if not root.is_dir():
        fail("Source root is not a directory")
    sys.stdout.buffer.write(json_bytes(survey(root)))


def uses_template_wall_scripts(manifest):
    return any(item["path"] == "reconfigure/" + SITE_PORTS_HELPER
               and item.get("source_path") == "/" + SITE_PORTS_HELPER for item in manifest["files"])


def manifest_files(manifest):
    profiles = manifest["profiles"]
    if 'target_releases' in manifest and (
        manifest['role'] != 'europa-ccvm' or manifest['target_releases'] != list(RELEASES)
        or profiles != ['wall-reconfigure']
        or manifest['components']['grafana-product-db'].get('retain_template_auth') is not True
    ):
        fail('Invalid Europa common bundle target releases')
    if (
        manifest["schema_version"] != SCHEMA_VERSION or manifest["role"] not in {r + "-ccvm" for r in RELEASES}
        or not profiles or len(profiles) != len(set(profiles))
        or any(profile not in PROFILES for profile in profiles)
    ):
        fail("Unsupported manifest")
    components = {part for profile in profiles for part in PROFILES[profile]}
    if set(manifest["components"]) != components:
        fail("Manifest component inventory differs from selected profiles")
    seed_metadata = manifest["components"].get("grafana-product-db", {})
    if type(seed_metadata.get("retain_template_auth", False)) is not bool:
        fail("Invalid product seed authentication policy")
    files = {}
    owners = set()
    native_config = uses_template_wall_scripts(manifest)
    for item in manifest["files"]:
        path = safe_relative(item["path"]).as_posix()
        component = item["component"]
        if path in files or component not in components or not payload_allowed(component, path):
            fail(f"Unexpected or duplicate payload path: {path}")
        if (
            not re.fullmatch(r"0[0-7]{3}", item["mode"])
            or item["size"] < 0 or item["uid"] < 0 or item["gid"] < 0
            or not HASH_RE.fullmatch(item["sha256"])
        ):
            fail(f"Invalid manifest metadata: {path}")
        if component == "promtail" and "source_path" in item:
            alias = PROMTAIL_ALIASES.get(path)
            if (manifest["role"] != "europa-ccvm" or alias is None
                    or item["source_path"] != "/" + alias or item.get("source_sha256") != item["sha256"]):
                fail(f"Unexpected Promtail source alias: {path}")
        if component in {"product-defaults", "reconfigure-defaults"}:
            raw = component == "reconfigure-defaults"
            source_path = path[len("reconfigure/" if raw else "defaults/"):]
            policy = default_policy(source_path)
            approved_source = item.get("source_path")
            if raw and source_path == SITE_PORTS_HELPER and approved_source == 'tool/update/site_ports.py':
                if 'target_releases' not in manifest or (item['mode'], item['uid'], item['gid']) != ('0644', 0, 0):
                    fail('Invalid legacy common bundle site ports helper provenance')
            elif raw and 'target_releases' in manifest and source_path in WALL_SERVING_PAIR and (
                approved_source == 'approved-tls/' + PurePosixPath(source_path).name
            ):
                pass
            elif policy == "stage-python-wheel":
                if (
                    not isinstance(approved_source, str) or not approved_source.startswith("/")
                    or safe_relative(approved_source[1:]).name != PurePosixPath(source_path).name
                    or item.get("source_sha256") != item["sha256"]
                ):
                    fail(f"Invalid Python wheel provenance: {path}")
            elif approved_source != "/" + source_path:
                fail(f"Invalid product defaults source path: {path}")
            if (
                item.get("policy") != policy
                or not HASH_RE.fullmatch(item.get("source_sha256", ""))
            ):
                fail(f"Invalid product defaults provenance: {path}")
            if policy == 'install-missing-wall-tls' and source_path.endswith('/wall.key') and int(item['mode'], 8) & 0o077:
                fail('Wall serving key must be private to its owner')
            transformation = item.get("transformation")
            site_port_transform = source_path == WALL_CONFIG and transformation == "site-mold-db-port"
            approved_transform = {
                WALL_CONFIG: "reference-site-mold-db-password-file",
                GRAFANA + "/conf/defaults.ini": "ini-with-protected-keys-omitted",
            }.get(source_path)
            if raw and native_config and source_path in {WALL_CONFIG, SITE_PORTS_HELPER} and (
                ("transformation" in item or item["source_sha256"] != item["sha256"])
                and not site_port_transform
            ):
                fail(f"Native Wall Python file differs from its approved template source: {path}")
            if raw and item["source_sha256"] != item["sha256"] and not (
                site_port_transform or (approved_transform is not None and transformation == approved_transform)
            ):
                fail(f"Reconfiguration file differs from its approved template source: {path}")
        if component == "grafana-product-db":
            variant = item.get("variant")
            relative = SEED_FILES.get(variant)
            approved_paths = {"/" + relative} if relative else set()
            if relative and 'target_releases' in manifest:
                approved_paths.add('common/' + PurePosixPath(relative).name)
            if (
                relative is None or path != "reconfigure/" + relative
                or item.get("source_path") not in approved_paths
                or item.get("source_sha256") != item["sha256"]
                or item.get("sha256") != manifest["components"][component]["seeds"].get(variant)
                or item.get("policy") != "install-seed-for-config-wall-initDB"
            ):
                fail(f"Invalid Grafana product seed provenance: {path}")
        if component == "grafana-content" and "seed_objects" in manifest["components"][component]:
            variant = PurePosixPath(path).parts[1]
            seed = manifest["components"][component]["seed_objects"].get(variant)
            if (
                seed is None or item.get("source_path") != "/" + SEED_FILES[variant]
                or item.get("source_sha256") != seed.get("sha256")
                or not HASH_RE.fullmatch(item.get("source_sha256", ""))
                or item.get("policy") != "merge-grafana-object-by-uid"
            ):
                fail(f"Invalid seed object provenance: {path}")
        files[path] = item
        owners.add(component)
    if owners != components:
        fail("A selected component has no payload")
    for component in components.intersection(COMPONENTS):
        if any(path not in files or files[path]["component"] != component
               for path in COMPONENTS[component]["required"]):
            fail(f"Missing required payload for {component}")
    if "grafana-product-db" in components:
        required = {"reconfigure/" + path for path in RECONFIGURE_REQUIRED | set(SEED_FILES.values())}
        if required - files.keys():
            fail("Reconfiguration bundle is missing core template files or Grafana seeds")
    return files


def verify_bundle(directory, stage=None):
    manifest_path, archive_path = directory / MANIFEST, directory / ARCHIVE
    with regular_stream(directory / SUMS) as stream:
        declared = stream.read(1024).decode("ascii")
    computed = "".join(f"{file_digest(directory / name)}  {name}\n"
                       for name in (MANIFEST, ARCHIVE))
    if declared != computed:
        fail("Bundle SHA-256 verification failed")
    with regular_stream(manifest_path) as stream:
        external_manifest = stream.read(MANIFEST_LIMIT + 1)
    if len(external_manifest) > MANIFEST_LIMIT:
        fail("Manifest exceeds size limit")
    manifest = json.loads(external_manifest)
    expected = manifest_files(manifest)
    seen = set()
    with regular_stream(archive_path) as archive_stream:
        with tarfile.open(fileobj=archive_stream, mode="r|gz") as archive:
            for member in archive:
                if not member.isfile() or member.name in seen:
                    fail("Archive contains a duplicate member or non-regular file")
                seen.add(member.name)
                stream = archive.extractfile(member)
                if member.name == MANIFEST:
                    if member.size != len(external_manifest) or stream.read() != external_manifest:
                        fail("Archive manifest differs from external manifest")
                    continue
                if not member.name.startswith("payload/"):
                    fail("Unexpected archive member")
                relative = safe_relative(member.name[len("payload/"):]).as_posix()
                item = expected.get(relative)
                if item is None or (
                    member.size, member.mode, member.uid, member.gid
                ) != (item["size"], int(item["mode"], 8), item["uid"], item["gid"]):
                    fail(f"Archive metadata mismatch: {relative}")
                if stage is None:
                    checksum = digest(stream)
                else:
                    destination = stage / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with destination.open("xb") as staged:
                        shutil.copyfileobj(stream, staged)
                        # Validation checks executable plugin backends in this private staging tree.
                        os.fchmod(staged.fileno(), 0o700 if member.mode & 0o111 else 0o600)
                    checksum = file_digest(destination)
                if checksum != item["sha256"]:
                    fail(f"Archive payload checksum mismatch: {relative}")
    if seen != {MANIFEST} | {"payload/" + path for path in expected}:
        fail("Archive payload is incomplete")
    return manifest


def write_archive(directory, manifest, sources):
    document = json_bytes(manifest)
    (directory / MANIFEST).write_bytes(document)
    with tarfile.open(directory / ARCHIVE, mode="w:gz") as archive:
        meta = tarfile.TarInfo(MANIFEST)
        meta.mode, meta.size = 0o600, len(document)
        archive.addfile(meta, io.BytesIO(document))
        for item in manifest["files"]:
            path = item["path"]
            source = sources[path]
            meta = tarfile.TarInfo("payload/" + path)
            meta.size = item["size"]
            meta.mode = int(item["mode"], 8)
            meta.uid, meta.gid = item["uid"], item["gid"]
            if isinstance(source, bytes):
                archive.addfile(meta, io.BytesIO(source))
                continue
            with regular_stream(source) as stream:
                fields = file_fields(os.fstat(stream.fileno()))
                mode = (item['source_mode'] if item.get('policy') == 'install-missing-wall-tls'
                        and path.endswith('/wall.key') else item['mode'])
                if any(fields[key] != item[key] for key in fields if key != 'mode') or fields['mode'] != mode:
                    fail(f"Source metadata changed after preflight: {path}")
                archive.addfile(meta, stream)
    (directory / SUMS).write_text(
        "".join(f"{file_digest(directory / name)}  {name}\n" for name in (MANIFEST, ARCHIVE)),
        encoding="ascii",
    )


def build(args):
    destination = args.output_dir.resolve(strict=True)
    root = args.root.resolve(strict=True)
    if destination == root:
        fail("Choose a separate output directory")
    for protected in (WALL, NETDIVE, "etc", "nfs", "var/lib"):
        target = (root / protected).resolve()
        if destination == target or target in destination.parents:
            fail("Output must be outside template configuration, installed files and data")
    if args.content_dir:
        content = args.content_dir.resolve()
        if destination == content or content in destination.parents:
            fail("Output must be outside the reviewed export directory")
    inventory, sources = collect(args)
    if args.inventory:
        with regular_stream(args.inventory) as stream:
            previous = json.load(stream)
        if previous != inventory:
            fail("Source files, metadata or profiles differ from the preflight inventory")
    now = datetime.now(timezone.utc)
    prefix = "wall-update" if "target_releases" in inventory else f"{args.release}-wall"
    release_id = f"{prefix}-{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
    manifest = {**inventory, "bundle_id": release_id, "created_at": now.isoformat()}
    estimated_size = sum(item["size"] + 4096 for item in manifest["files"])
    estimated_size += estimated_size // 20 + 2 * len(json_bytes(manifest)) + 1024 * 1024
    if shutil.disk_usage(destination).free < estimated_size:
        fail("Insufficient free space for temporary bundle output")
    with tempfile.TemporaryDirectory(prefix=".wall-package-", dir=destination) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir(mode=0o700)
        write_archive(bundle, manifest, sources)
        verify_bundle(bundle)
        result = destination / release_id
        if result.exists():
            fail("Bundle destination already exists")
        bundle.rename(result)
    print(result)


def verify(args):
    manifest = verify_bundle(args.bundle)
    print(f"Verified {manifest['bundle_id']} ({len(manifest['files'])} files)")


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    for name, action in (("preflight", preflight), ("build", build)):
        command = commands.add_parser(name)
        command.set_defaults(action=action)
        command.add_argument("--root", type=Path, default=Path("/"))
        command.add_argument("--release", choices=RELEASES, default="diplo")
        command.add_argument("--profile", dest="profiles", choices=PROFILES, action="append")
        command.add_argument("--probe-versions", action="store_true")
        content = command.add_mutually_exclusive_group()
        content.add_argument("--content-dir", type=Path)
        content.add_argument("--seed-plan", type=Path)
        command.add_argument("--defaults-plan", type=Path)
        command.add_argument("--reconfigure-plan", type=Path)
        command.add_argument('--common-seed-dir', type=Path, help='approved common DB pair for the Europa-built bundle')
        command.add_argument('--serving-tls-dir', type=Path, help='reviewed wall.crt and wall.key signed by the template CA')
        command.add_argument("--template-id")
        if name == "build":
            command.add_argument("--output-dir", required=True, type=Path)
            command.add_argument("--inventory", type=Path)
    command = commands.add_parser("verify")
    command.set_defaults(action=verify)
    command.add_argument("bundle", type=Path)
    command = commands.add_parser("inspect-defaults")
    command.set_defaults(action=inspect_defaults)
    command.add_argument("--root", type=Path, default=Path("/"))
    for name, action in (('prepare-diplo-seeds', prepare_diplo_seeds),
                         ('prepare-system-vm-seeds', prepare_system_vm_seeds)):
        command = commands.add_parser(name)
        command.set_defaults(action=action)
        command.add_argument('--org-db', type=Path, required=True)
        command.add_argument('--gfs-db', type=Path, required=True)
        command.add_argument('--output-dir', type=Path, required=True)
    return cli


def main():
    args = parser().parse_args()
    try:
        args.action(args)
    except (BundleError, OSError, ValueError, KeyError, TypeError, tarfile.TarError,
            subprocess.SubprocessError, sqlite3.Error, EOFError) as error:
        print(f"package-wall: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
