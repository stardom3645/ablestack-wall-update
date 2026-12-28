"""Exercise the CLI against a temporary Diplo-shaped filesystem."""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


TOOL = Path(__file__).resolve().parents[1] / "packaging" / "package-wall.sh"
sys.path.insert(0, str(TOOL.parent / "lib"))
import wall_bundle
from product_defaults import use_site_mold_db_port
from product_seed import LEGACY_VM_QUERIES, SYSTEM_VM_DASHBOARDS, SYSTEM_VM_QUERIES

WALL = "usr/share/ablestack/ablestack-wall"
NETDIVE = "usr/share/ablestack/ablestack-netdive"
GRAFANA = WALL + "/grafana"
ELF_HEADER = b"\x7fELF\x02\x01" + bytes(12) + (62).to_bytes(2, "little")


class PackagingTest(unittest.TestCase):
    def test_mold_dashboard_port_uses_site_profile(self):
        for connection in (
            "pymysql.connect(host='localhost', port=13306, db='cloud')",
            "pymysql.connect(host='localhost', port=3306, db='cloud')",
            "pymysql.connect(host='localhost', db='cloud')",
        ):
            source = "def configMoldUserDashboard():\n    db = " + connection + "\n"
            result = use_site_mold_db_port(source)
            self.assertIn("port=int(mold_db_port.lstrip(':'))", result)
            self.assertEqual(use_site_mold_db_port(result), result)
            compile(result, 'config_wall.py', 'exec')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.root = self.temp / "template root"
        self.output = self.temp / "output"
        self.root.mkdir()
        self.output.mkdir()
        for path in (
            "grafana/bin/grafana-server", "prometheus/prometheus", "prometheus/promtool",
            "loki/loki", "promtail/promtail", "node-exporter/node_exporter",
            "process-exporter/process-exporter", "blackbox-exporter/blackbox_exporter",
        ):
            self.write(WALL + "/" + path, ELF_HEADER, 0o755)
        self.write(NETDIVE + "/ablestack-netdive", ELF_HEADER, 0o755)
        self.write(GRAFANA + "/public/build/runtime.js", b"original")
        self.write(GRAFANA + "/public/build/assets-manifest.json", json.dumps({
            "entrypoints": {"app": {"assets": {"js": ["public/build/runtime.js"]}}},
        }).encode())
        for role in ("ccvm", "cube", "scvm"):
            self.write(WALL + "/promtail/promtail-" + role + "-config.yaml", b"clients: []\n")

    def write(self, relative, value, mode=0o644):
        file_path = self.root / relative
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(value)
        file_path.chmod(mode)
        return file_path

    def command(self, *args, root=True, success=True):
        argv = [str(TOOL), *(str(arg) for arg in args)]
        if root:
            argv.extend(["--root", str(self.root)])
        result = subprocess.run(argv, text=True, capture_output=True, check=False)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def build(self, *args):
        return Path(self.command("build", "--output-dir", self.output, *args).stdout.strip())

    def test_build_default_bundle_and_verify_without_mutating_template(self):
        excluded = (
            GRAFANA + "/data/grafana.db",
            GRAFANA + "/public/ablestack-release.json",
            GRAFANA + "/public/build/debug.env",
            WALL + "/prometheus/prometheus.yml",
            WALL + "/loki/loki-local-config.yaml",
            WALL + "/promtail/promtail-local-config.yaml",
            NETDIVE + "/secrets/key",
            "etc/systemd/system/grafana-server.service",
            "nfs/prometheus/wal/00000001",
        )
        for name in excluded:
            self.write(name, b"excluded")
        before = {f: (f.read_bytes(), f.stat().st_mtime_ns, f.stat().st_mode)
                  for f in self.root.rglob("*") if f.is_file()}
        inventory = self.temp / "preflight.json"
        inventory.write_text(self.command(
            "preflight", "--template-id", "diplo-fixture",
        ).stdout)
        bundle = self.build("--inventory", inventory, "--template-id", "diplo-fixture")
        self.command("verify", bundle, root=False)
        result = json.loads((bundle / "manifest.json").read_text())
        self.assertTrue(bundle.name.startswith("diplo-wall-"))
        self.assertEqual(result["bundle_id"], bundle.name)
        self.assertEqual(result["template_id"], "diplo-fixture")
        self.assertEqual(len(result["components"]), 8)
        files = {item["path"]: item for item in result["files"]}
        self.assertFalse(set(excluded).intersection(files))
        binary = files[GRAFANA + "/bin/grafana-server"]
        self.assertEqual(binary["mode"], "0755")
        self.assertEqual(binary["uid"], os.getuid())
        self.assertEqual(binary["sha256"], hashlib.sha256(ELF_HEADER).hexdigest())
        self.assertEqual(binary["architecture"], "x86_64")
        stage = self.temp / "runtime-stage"
        wall_bundle.verify_bundle(bundle, stage=stage)
        self.assertEqual((stage / binary["path"]).stat().st_mode & 0o777, 0o700)
        after = {f: (f.read_bytes(), f.stat().st_mtime_ns, f.stat().st_mode)
                 for f in self.root.rglob("*") if f.is_file()}
        self.assertEqual(before, after)

    def test_missing_asset_and_symlink_are_rejected(self):
        asset = self.root / GRAFANA / "public/build/runtime.js"
        asset.unlink()
        self.assertIn("entrypoint asset is missing", self.command(
            "preflight", "--profile", "wall-grafana", success=False,
        ).stderr)
        sensitive = self.temp / "outside"
        sensitive.write_text("private fixture")
        asset.symlink_to(sensitive)
        self.assertIn("Unsupported source type", self.command(
            "build", "--profile", "wall-grafana", "--output-dir", self.output, success=False,
        ).stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_promtail_template_fails_without_publishing_bundle(self):
        path = self.root / WALL / "promtail/promtail-scvm-config.yaml"
        path.unlink()
        self.assertIn("promtail-scvm-config.yaml", self.command(
            "build", "--profile", "wall-collector", "--output-dir", self.output, success=False,
        ).stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_inventory_drift_and_template_destination_fail(self):
        inventory = self.temp / "preflight.json"
        inventory.write_text(self.command("preflight", "--profile", "wall-grafana").stdout)
        self.write(GRAFANA + "/public/build/runtime.js", b"modified")
        self.assertIn("preflight inventory", self.command(
            "build", "--profile", "wall-grafana", "--inventory", inventory,
            "--output-dir", self.output, success=False,
        ).stderr)
        self.assertIn("outside template", self.command(
            "build", "--profile", "wall-grafana", "--output-dir", self.root / WALL, success=False,
        ).stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_archive_mutation_fails_even_with_new_outer_checksums(self):
        bundle = self.build("--profile", "wall-grafana")
        archive_path = bundle / "wall-payload.tar.gz"
        with archive_path.open("ab") as stream:
            stream.write(b"tamper")
        self.assertIn("SHA-256", self.command(
            "verify", bundle, root=False, success=False,
        ).stderr)

        with tarfile.open(archive_path, "r:gz") as archive:
            members = [(member, archive.extractfile(member).read()) for member in archive]
        with tarfile.open(archive_path, "w:gz") as archive:
            for member, data in members:
                if member.name.endswith("/runtime.js"):
                    data = b"changed!"
                archive.addfile(member, io.BytesIO(data))
        (bundle / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((bundle / name).read_bytes()).hexdigest()}  {name}\n"
            for name in ("manifest.json", "wall-payload.tar.gz")
        ))
        self.assertIn("payload checksum mismatch", self.command(
            "verify", bundle, root=False, success=False,
        ).stderr)

    def test_reviewed_exports_and_credential_rejection(self):
        content = self.temp / "reviewed"
        dashboard = content / "org/dashboards/example.json"
        dashboard.parent.mkdir(parents=True)
        dashboard.write_text(json.dumps({"uid": "example", "panels": []}))
        bundle = self.build("--profile", "wall-content", "--content-dir", content)
        self.command("verify", bundle, root=False)
        dashboard.write_text(json.dumps({
            "uid": "example", "panels": [], "secureJsonData": {"example": "fixture"},
        }))
        result = self.command(
            "preflight", "--profile", "wall-content", "--content-dir", content, success=False,
        )
        self.assertIn("Sensitive field", result.stderr)

    def test_live_probe_runs_only_the_executable_used_by_the_unit(self):
        deployed = Path("/") / WALL / "prometheus/prometheus"
        unit_output = f"{{ path={deployed} ; argv[]={deployed} }}".encode()
        with patch.object(wall_bundle, "source_at", return_value=deployed):
            with patch.object(wall_bundle, "probe_command", side_effect=[
                subprocess.CompletedProcess([], 0, unit_output),
                subprocess.CompletedProcess([], 0, b"prometheus, version 3.5.1"),
            ]) as runner:
                version = wall_bundle.probe_version(Path("/"), "prometheus")
                self.assertEqual(version["value"], "3.5.1")
                self.assertEqual(runner.call_args.args[0], [str(deployed), "--version"])
            different_unit = subprocess.CompletedProcess([], 0, b"{ path=/other/binary ; }")
            with patch.object(wall_bundle, "probe_command", return_value=different_unit) as runner:
                with self.assertRaisesRegex(wall_bundle.BundleError, "ExecStart differs"):
                    wall_bundle.probe_version(Path("/"), "prometheus")
                self.assertEqual(runner.call_count, 1)

    def reconfiguration_plan(self, *, cleanup=None, credential=False):
        files = {}
        for relative in wall_bundle.RECONFIGURE_REQUIRED:
            if relative.endswith(".yaml") or relative.endswith(".yml"):
                content = b"{}\n"
            elif relative.endswith("defaults.ini"):
                content = b"app_mode = production\n[server]\nprotocol = https\n"
            elif relative.endswith("config_wall.py") and cleanup:
                content = f'import os\nos.system({cleanup!r})\n'.encode()
            elif relative.endswith(".py"):
                content = b"import os\n"
            else:
                content = b"\n"
            self.write(relative, content)
            files["/" + relative] = hashlib.sha256(content).hexdigest()
        seeds = {}
        for variant, relative in wall_bundle.SEED_FILES.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE dashboard(data);
                    CREATE TABLE alert_rule(data, annotations);
                    CREATE TABLE data_source(type, url, json_data, secure_json_data);
                    CREATE TABLE user(password, salt);
                    CREATE TABLE api_key(key);
                    INSERT INTO dashboard VALUES ('{"uid":"product","panels":[]}');
                """)
                if credential:
                    db.execute("INSERT INTO api_key VALUES (?)", ("fixture-key",))
            db.close()
            seeds[variant] = hashlib.sha256(path.read_bytes()).hexdigest()
        plan = self.temp / "reconfiguration.json"
        plan.write_text(json.dumps({"defaults": {"files": files}, "seeds": seeds}))
        return plan

    @unittest.skipUnless(__import__("importlib").util.find_spec("yaml"), "PyYAML required")
    def test_reconfigure_stages_whole_seeds_and_unmodified_product_files(self):
        plan = self.reconfiguration_plan(cleanup="rm -rf cd /nfs/prometheus/ > /dev/null")
        profiles = (WALL + "/properties/pending.site-ports.json", GRAFANA + "/public/pending.site-ports.json")
        for relative in profiles:
            self.write(relative, b'{"ports":{}}')
        bundle = self.build("--profile", "wall-reconfigure", "--reconfigure-plan", plan)
        self.command("verify", bundle, root=False)
        staged = self.temp / 'verified'
        wall_bundle.verify_bundle(bundle, stage=staged)
        for seed in wall_bundle.SEED_FILES.values():
            self.assertEqual((staged / 'reconfigure' / seed).read_bytes(), (self.root / seed).read_bytes())
        manifest = json.loads((bundle / "manifest.json").read_text())
        self.assertEqual(manifest["profiles"], ["wall-reconfigure"])
        with tarfile.open(bundle / "wall-payload.tar.gz") as archive:
            for relative in (*wall_bundle.SEED_FILES.values(), *wall_bundle.RECONFIGURE_REQUIRED):
                self.assertEqual(archive.extractfile("payload/reconfigure/" + relative).read(),
                                 (self.root / relative).read_bytes())
            self.assertNotIn("payload/reconfigure/" + GRAFANA + "/data/grafana.db", archive.getnames())
            self.assertFalse(any(name.endswith(".site-ports.json") for name in archive.getnames()))
        for relative in profiles:
            self.assertEqual((self.root / relative).read_bytes(), b'{"ports":{}}')

    @unittest.skipUnless(__import__("importlib").util.find_spec("yaml"), "PyYAML required")
    def test_reconfigure_rejects_destructive_hci_command(self):
        plan = self.reconfiguration_plan(cleanup="rm -rf /wall/prometheus")
        result = self.command("build", "--output-dir", self.output, "--profile", "wall-reconfigure",
                              "--reconfigure-plan", plan, success=False)
        self.assertIn("can remove monitoring data", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_only_europa_builds_the_common_bundle_and_preserves_approved_seed_bytes(self):
        plan = self.reconfiguration_plan(credential=True)
        approval = json.loads(plan.read_text())
        approval['retain_template_auth'] = True
        plan.write_text(json.dumps(approval))
        common = self.temp / 'common'
        common.mkdir()
        for path in wall_bundle.SEED_FILES.values():
            source = self.root / path
            (common / source.name).write_bytes(source.read_bytes())
            source.write_bytes(b'not the approved common seed')
        args = ('--profile', 'wall-reconfigure', '--reconfigure-plan', plan, '--common-seed-dir', common)
        blocked = self.command('preflight', '--release', 'diplo', *args, success=False)
        self.assertIn('Common seeds require an Europa', blocked.stderr)
        bundle = self.build('--release', 'europa', *args)
        stage = self.temp / 'stage-common'
        manifest = wall_bundle.verify_bundle(bundle, stage=stage)
        self.assertEqual(manifest['target_releases'], ['diplo', 'europa'])
        self.assertRegex(bundle.name, r'^wall-update-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$')
        self.assertEqual(manifest['bundle_id'], bundle.name)
        helper = 'reconfigure/' + wall_bundle.SITE_PORTS_HELPER
        selected = next(item for item in manifest['files'] if item['path'] == helper)
        self.assertEqual(selected['source_path'], 'tool/update/site_ports.py')
        self.assertEqual((stage / helper).read_bytes(),
                         (Path(__file__).resolve().parents[1] / 'update/site_ports.py').read_bytes())
        for path in wall_bundle.SEED_FILES.values():
            selected = next(item for item in manifest['files'] if item['path'] == 'reconfigure/' + path)
            name = Path(path).name
            self.assertEqual(selected['source_path'], 'common/' + name)
            self.assertEqual((stage / 'reconfigure' / path).read_bytes(), (common / name).read_bytes())

    def test_native_wall_scripts_are_packaged_from_the_template_without_transforms(self):
        plan = self.reconfiguration_plan()
        approval = json.loads(plan.read_text())
        common = (self.root / GRAFANA / 'data').resolve()
        config = wall_bundle.WALL_CONFIG
        helper = wall_bundle.SITE_PORTS_HELPER
        helper_bytes = b'# template helper\r\n'
        self.write(helper, helper_bytes)
        approval['retain_template_auth'] = True
        plan.write_text(json.dumps(approval))
        args = ('--release', 'europa', '--profile', 'wall-reconfigure',
                '--reconfigure-plan', plan, '--common-seed-dir', common)
        missing = self.command('preflight', *args, success=False)
        self.assertIn('Approve the template site_ports.py checksum', missing.stderr)
        approval['defaults']['files']['/' + helper] = hashlib.sha256(helper_bytes).hexdigest()
        unsafe = b'import os\nos.system("rm -rf cd /wall/prometheus/ > /dev/null")\n'
        self.write(config, unsafe)
        approval['defaults']['files']['/' + config] = hashlib.sha256(unsafe).hexdigest()
        plan.write_text(json.dumps(approval))
        rejected = self.command('preflight', *args, success=False)
        self.assertIn('can remove monitoring data', rejected.stderr)

        config_bytes = b'from site_ports import load_config_profile\r\n'
        self.write(config, config_bytes)
        approval['defaults']['files']['/' + config] = hashlib.sha256(config_bytes).hexdigest()
        plan.write_text(json.dumps(approval))
        bundle = self.build(*args)
        stage = self.temp / 'stage-native'
        manifest = wall_bundle.verify_bundle(bundle, stage=stage)
        self.assertTrue(wall_bundle.uses_template_wall_scripts(manifest))
        self.assertEqual(manifest['target_releases'], ['diplo', 'europa'])
        for item in manifest['files']:
            if item['component'] == 'grafana-product-db':
                seed = wall_bundle.SEED_FILES[item['variant']]
                self.assertEqual(item['source_path'], '/' + seed)
                self.assertEqual((stage / item['path']).read_bytes(), (self.root / seed).read_bytes())
        for path, content in ((config, config_bytes), (helper, helper_bytes)):
            selected = next(item for item in manifest['files'] if item['path'] == 'reconfigure/' + path)
            self.assertEqual(selected['source_path'], '/' + path)
            self.assertEqual(selected['sha256'], selected['source_sha256'])
            self.assertNotIn('transformation', selected)
            self.assertEqual((stage / 'reconfigure' / path).read_bytes(), content)

    def test_native_bundle_accepts_reviewed_mold_site_port_projection(self):
        plan = self.reconfiguration_plan()
        approval = json.loads(plan.read_text())
        config = wall_bundle.WALL_CONFIG
        helper = wall_bundle.SITE_PORTS_HELPER
        original = b"""import pymysql
mold_db_port = ':13306'
def configMoldUserDashboard():
    return pymysql.connect(host='localhost', port=13306, db='cloud')
"""
        for relative, content in ((config, original), (helper, b'# template helper\n')):
            self.write(relative, content)
            approval['defaults']['files']['/' + relative] = hashlib.sha256(content).hexdigest()
        approval['retain_template_auth'] = True
        plan.write_text(json.dumps(approval))
        bundle = self.build('--release', 'europa', '--profile', 'wall-reconfigure',
                            '--reconfigure-plan', plan,
                            '--common-seed-dir', (self.root / GRAFANA / 'data').resolve())
        stage = self.temp / 'stage-native-site-port'
        manifest = wall_bundle.verify_bundle(bundle, stage=stage)
        self.assertTrue(wall_bundle.uses_template_wall_scripts(manifest))
        path = 'reconfigure/' + config
        item = next(file for file in manifest['files'] if file['path'] == path)
        self.assertEqual(item['source_sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual(item['transformation'], 'site-mold-db-port')
        self.assertEqual((stage / path).read_bytes(),
                         original.replace(b'port=13306', b"port=int(mold_db_port.lstrip(':'))"))
        self.assertEqual((self.root / config).read_bytes(), original)

    def test_prepare_system_vm_seeds_repairs_only_org_queries_and_is_repeatable(self):
        self.reconfiguration_plan()
        org, gfs = (self.root / wall_bundle.SEED_FILES[name] for name in ('org', 'gfs'))
        legacy = {'panels': [{'panels': [{
            'id': 17, 'title': '시스템 VM 현황',
            'targets': [{'refId': key, 'expr': value} for key, value in LEGACY_VM_QUERIES.items()],
        }]}]}
        with sqlite3.connect(org) as db:
            db.executescript('DROP TABLE dashboard; CREATE TABLE dashboard(id INTEGER PRIMARY KEY, uid, org_id, is_folder, data);')
            db.executemany('INSERT INTO dashboard(uid,org_id,is_folder,data) VALUES(?,1,0,?)',
                           [(uid, json.dumps(legacy).encode()) for uid in SYSTEM_VM_DASHBOARDS])
        original = org.read_bytes()
        output = self.temp / 'updated'
        self.command('prepare-system-vm-seeds', '--org-db', org, '--gfs-db', gfs, '--output-dir', output, root=False)
        self.assertEqual(org.read_bytes(), original)
        self.assertEqual((output / gfs.name).read_bytes(), gfs.read_bytes())
        updated = output / org.name
        with sqlite3.connect(updated) as db:
            for raw, in db.execute('SELECT data FROM dashboard'):
                self.assertIsInstance(raw, bytes)
                panel = json.loads(raw)['panels'][0]['panels'][0]
                self.assertEqual({item['refId']: item['expr'] for item in panel['targets']}, SYSTEM_VM_QUERIES)
        repeat = self.temp / 'repeat'
        self.command('prepare-system-vm-seeds', '--org-db', updated, '--gfs-db', gfs, '--output-dir', repeat, root=False)
        self.assertEqual((repeat / org.name).read_bytes(), updated.read_bytes())

    def test_prepare_diplo_seeds_changes_only_the_initial_login(self):
        self.reconfiguration_plan()
        paths = {variant: self.root / relative for variant, relative in wall_bundle.SEED_FILES.items()}
        for path in paths.values():
            with sqlite3.connect(path) as db:
                db.executescript('''
                    ALTER TABLE user ADD COLUMN id;
                    ALTER TABLE user ADD COLUMN login;
                    ALTER TABLE user ADD COLUMN is_admin;
                    ALTER TABLE user ADD COLUMN is_disabled;
                    ALTER TABLE user ADD COLUMN is_service_account;
                    INSERT INTO user VALUES('fixture-password-record','fixture-salt',1,'ablestack',1,0,0);
                ''')
        original = {name: p.read_bytes() for name, p in paths.items()}
        output = self.temp / 'diplo-output'
        args = ('prepare-diplo-seeds', '--org-db', paths['org'], '--gfs-db', paths['gfs'], '--output-dir')
        self.command(*args, output, root=False)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), original[name])
            with sqlite3.connect(output / f'grafana_{name}.db') as db:
                self.assertEqual(db.execute('SELECT * FROM user').fetchone(),
                                 ('fixture-password-record', 'fixture-salt', 1, 'admin', 1, 0, 0))
        with sqlite3.connect(paths['gfs']) as db:
            db.execute("INSERT INTO user VALUES(NULL,NULL,2,'admin',0,0,0)")
        conflict = self.temp / 'conflicting-output'
        result = self.command(*args, conflict, root=False, success=False)
        self.assertIn('already assigned to another user', result.stderr)
        self.assertFalse(conflict.exists())

    @unittest.skipUnless(shutil.which('openssl') and __import__('importlib').util.find_spec('yaml'), 'OpenSSL and PyYAML required')
    def test_reconfigure_bundles_reviewed_tls_and_excludes_ca_key(self):
        plan = self.reconfiguration_plan()
        relative = GRAFANA + '/tls/'
        directory = self.root / relative
        directory.mkdir(parents=True)

        def openssl(*args):
            subprocess.run(['openssl', *args], cwd=directory, check=True, capture_output=True)

        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=Fixture CA',
                '-addext', 'basicConstraints=critical,CA:TRUE', '-keyout', 'rootCA.key', '-out', 'rootCA.crt')
        openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=ccvm',
                '-keyout', 'wall.key', '-out', 'wall.csr')
        (directory / 'wall.cnf').write_text('basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n')
        openssl('x509', '-req', '-in', 'wall.csr', '-CA', 'rootCA.crt', '-CAkey', 'rootCA.key',
                '-CAcreateserial', '-days', '1', '-extfile', 'wall.cnf', '-out', 'wall.crt')
        (directory / 'wall.key').chmod(0o644)
        self.assertNotIn('/' + relative + 'rootCA.key',
                         json.loads(self.command('inspect-defaults').stdout)['paths'])
        approvals = json.loads(plan.read_text())
        for name in ('rootCA.crt', 'wall.crt', 'wall.key', 'wall.cnf', 'wall.csr'):
            approvals['defaults']['files']['/' + relative + name] = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        plan.write_text(json.dumps(approvals))
        bundle = self.build('--profile', 'wall-reconfigure', '--reconfigure-plan', plan)
        files = json.loads((bundle / 'manifest.json').read_text())['files']
        tls = {Path(item['path']).name: item for item in files if item.get('policy') == 'install-missing-wall-tls'}
        self.assertEqual(tls.keys(), {'rootCA.crt', 'wall.crt', 'wall.key', 'wall.cnf', 'wall.csr'})
        self.assertEqual(tls['wall.key']['source_mode'], '0644')
        self.assertEqual(tls['wall.key']['mode'], '0600')
        approvals['defaults']['files']['/' + relative + 'rootCA.key'] = hashlib.sha256((directory / 'rootCA.key').read_bytes()).hexdigest()
        plan.write_text(json.dumps(approvals))
        result = self.command('build', '--output-dir', self.output, '--profile', 'wall-reconfigure',
                              '--reconfigure-plan', plan, success=False)
        self.assertIn('Unapproved product defaults path', result.stderr)

    @unittest.skipUnless(__import__("importlib").util.find_spec("yaml"), "PyYAML required")
    def test_reconfigure_projects_diplo_mold_and_grafana_credentials(self):
        plan = self.reconfiguration_plan()
        config = WALL + "/python/config_wall.py"
        defaults = GRAFANA + "/conf/defaults.ini"
        source = {
            config: b'''import pymysql
JAVA_TRUSTSTORE_PASSWORD = "changeit"
def configMoldUserDashboard():
    database = pymysql.connect(
        user='cloud',
        password='fixture-mold-password',
    )
''',
            defaults: b"[security]\nadmin_password = fixture-grafana-password\n[server]\nprotocol = https\n",
        }
        approvals = json.loads(plan.read_text())
        for relative, content in source.items():
            self.write(relative, content)
            approvals["defaults"]["files"]["/" + relative] = hashlib.sha256(content).hexdigest()
        plan.write_text(json.dumps(approvals))
        bundle = self.build("--profile", "wall-reconfigure", "--reconfigure-plan", plan)
        stage = self.temp / "projected"
        manifest = wall_bundle.verify_bundle(bundle, stage=stage)
        projected = (stage / "reconfigure" / config).read_text()
        compile(projected, config, "exec")
        self.assertIn('mold_db_config["passwordFile"]', projected)
        self.assertIn("port=int(mold_db_port.lstrip", projected)
        self.assertNotIn("fixture-mold-password", projected)
        ini = (stage / "reconfigure" / defaults).read_text()
        self.assertNotIn("admin_password", ini)
        self.assertIn("protocol = https", ini)
        files = {item["path"]: item for item in manifest["files"]}
        for relative, original in source.items():
            item = files["reconfigure/" + relative]
            self.assertEqual(item["source_sha256"], hashlib.sha256(original).hexdigest())
            self.assertNotEqual(item["source_sha256"], item["sha256"])
            self.assertEqual((self.root / relative).read_bytes(), original)

    def test_europa_bundle_preserves_reviewed_source_and_normalizes_promtail_names(self):
        plan = self.reconfiguration_plan(cleanup='rm -rf cd /nfs/prometheus/ > /dev/null')
        for canonical, alternate in wall_bundle.PROMTAIL_ALIASES.items():
            (self.root / canonical).rename(self.root / alternate)
        bundle = self.build('--release', 'europa', '--profile', 'wall-reconfigure', '--reconfigure-plan', plan)
        manifest = wall_bundle.verify_bundle(bundle, stage=self.temp / 'verified-europa')
        self.assertEqual(manifest['role'], 'europa-ccvm')
        self.assertTrue(bundle.name.startswith('europa-wall-'))
        self.assertEqual(manifest['bundle_id'], bundle.name)
        files = {item['path']: item for item in manifest['files']}
        for canonical, alternate in wall_bundle.PROMTAIL_ALIASES.items():
            self.assertEqual(files[canonical]['source_path'], '/' + alternate)
            self.assertEqual((self.temp / 'verified-europa' / canonical).read_bytes(),
                             (self.root / alternate).read_bytes())
        script = WALL + '/python/config_wall.py'
        self.assertEqual((self.temp / 'verified-europa/reconfigure' / script).read_bytes(),
                         (self.root / script).read_bytes())
        unreviewed = b'import os\nos.system("rm -rf /wall/loki")\n'
        self.write(script, unreviewed)
        approvals = json.loads(plan.read_text())
        approvals['defaults']['files']['/' + script] = hashlib.sha256(unreviewed).hexdigest()
        plan.write_text(json.dumps(approvals))
        result = self.command('build', '--output-dir', self.output, '--release', 'europa', '--profile',
                              'wall-reconfigure', '--reconfigure-plan', plan, success=False)
        self.assertIn('can remove monitoring data', result.stderr)

    @unittest.skipUnless(__import__("importlib").util.find_spec("yaml"), "PyYAML required")
    def test_reconfigure_rejects_seed_with_authentication_state(self):
        plan = self.reconfiguration_plan(credential=True)
        result = self.command("build", "--output-dir", self.output, "--profile", "wall-reconfigure",
                              "--reconfigure-plan", plan, success=False)
        self.assertIn("authentication state", result.stderr)
        self.assertNotIn("fixture-key", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_reconfigure_retains_only_explicitly_hash_approved_template_auth(self):
        plan = self.reconfiguration_plan(credential=True)
        approved = json.loads(plan.read_text())
        approved['retain_template_auth'] = True
        plan.write_text(json.dumps(approved))
        bundle = self.build('--release', 'europa', '--profile', 'wall-reconfigure', '--reconfigure-plan', plan)
        stage = self.temp / 'approved-stage'
        manifest = wall_bundle.verify_bundle(bundle, stage=stage)
        self.assertIs(manifest['components']['grafana-product-db']['retain_template_auth'], True)
        for variant, relative in wall_bundle.SEED_FILES.items():
            self.assertEqual((stage / 'reconfigure' / relative).read_bytes(), (self.root / relative).read_bytes())
        modified = self.root / wall_bundle.SEED_FILES['org']
        with modified.open('ab') as stream:
            stream.write(b'changed after approval')
        result = self.command('preflight', '--release', 'europa', '--profile', 'wall-reconfigure',
                              '--reconfigure-plan', plan, success=False)
        self.assertIn('must match the reviewed offline file', result.stderr)


if __name__ == "__main__":
    unittest.main()
