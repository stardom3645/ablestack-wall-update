"""Test reviewed product defaults and restricted Grafana seed conversion."""

import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "packaging/package-wall.sh"
WALL = "usr/share/ablestack/ablestack-wall"
GRAFANA = WALL + "/grafana"
PROM = WALL + "/prometheus"
INFINITY = "yesoreyeram-infinity-datasource"
PLUGIN = GRAFANA + "/data/plugins/" + INFINITY


class ProductScopeTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "root"
        self.output = self.work / "output"
        self.root.mkdir()
        self.output.mkdir()

    def run_cli(self, *args, success=True):
        result = subprocess.run([str(CLI), *map(str, args)], capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def checksum(self, relative):
        return hashlib.sha256((self.root / relative).read_bytes()).hexdigest()

    def plan(self, name, data):
        path = self.work / (name + ".json")
        path.write_text(json.dumps(data))
        return path

    def defaults_plan(self, *files, **extra):
        return self.plan("defaults", {"files": {"/" + path: self.checksum(path) for path in files}, **extra})

    def build(self, *args, success=True):
        return self.run_cli("build", "--root", self.root, "--output-dir", self.output,
                            *args, success=success)

    def read_bundle(self, result):
        bundle = Path(result.stdout.strip())
        self.run_cli("verify", bundle)
        with tarfile.open(bundle / "wall-payload.tar.gz") as archive:
            return {member.name: archive.extractfile(member).read() for member in archive}

    def test_api_scripts_include_runtime_token_reads_but_exclude_stored_keys(self):
        shared = WALL + '/python/wall_api.py'
        script = WALL + '/python/create_noti_channel.py'
        key = WALL + '/properties/api.key'
        source = 'from wall_api import read_token\nheaders = {"Authorization": "Bearer " + read_token()}\n'
        self.write(shared, 'def read_token():\n    return token_path.read_text().strip()\n')
        self.write(script, source)
        self.write(key, 'fixture-issued-token')
        archive = self.read_bundle(self.build('--profile', 'wall-defaults', '--defaults-plan',
                                              self.defaults_plan(shared, script)))
        self.assertEqual(archive['payload/defaults/' + script], source.encode())
        self.assertNotIn('payload/defaults/' + key, archive)
        blocked = self.build('--profile', 'wall-defaults', '--defaults-plan', self.defaults_plan(shared, key), success=False)
        self.assertIn('Unapproved product defaults path', blocked.stderr)
        self.write(script, 'headers = {"Authorization": "Bearer " + "fixture-issued-token"}\n')
        literal = self.build('--profile', 'wall-defaults', '--defaults-plan', self.defaults_plan(shared, script), success=False)
        self.assertIn('Literal credential', literal.stderr)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML required for YAML configuration")
    def test_netdive_bundles_exact_credential_file_references_only(self):
        netdive = "usr/share/ablestack/ablestack-netdive"
        config = netdive + "/netdive.yml"
        key = netdive + "/secrets/mold-api-key"
        source = f'mold:\n  api:\n    apiKeyFile: "/{key}"\n'
        self.write(key, "fixture secret")
        self.write(config, source)
        package = self.read_bundle(self.build("--profile", "wall-defaults", "--defaults-plan",
                                              self.defaults_plan(config)))
        self.assertEqual(package["payload/defaults/" + config], source.encode())
        self.assertNotIn("payload/defaults/" + key, package)
        self.write(config, source.replace("/" + key, "inline-fixture-secret"))
        result = self.build("--profile", "wall-defaults", "--defaults-plan", self.defaults_plan(config), success=False)
        self.assertIn("Credential-like assignment", result.stderr)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML required for YAML configuration")
    def test_mixed_configuration_and_template_rule(self):
        address = ".".join(["10", "1", "2", "3"])
        prom = PROM + "/prometheus.yml"
        rule = PROM + "/rules/product.yml"
        ini = GRAFANA + "/conf/defaults.ini"
        unit = "etc/systemd/system/grafana-server.service"
        script = WALL + "/python/wall_release.py"
        self.write(prom, f"""
global:
  scrape_interval: 15s
  external_labels: {{site: private-fixture}}
rule_files:
  - rules/*.yml
scrape_configs:
  - job_name: product
    static_configs: [{{targets: ["{address}:3001"]}}]
  - job_name: private-site
    metrics_path: /federate
    static_configs: [{{targets: ["{address}:9090"]}}]
remote_write: [{{url: "http://{address}/write"}}]
""")
        self.write(rule, "groups:\n  - name: product\n    rules: [{alert: Healthy, expr: up == 0}]\n")
        self.write(ini, f"app_mode = production\n[server]\nprotocol = https\n[security]\nadmin_password = fixture-only\n"
                       f"[database]\nhost = {address}\n")
        self.write(unit, "[Service]\nExecStart=/usr/share/example/grafana-server\n")
        self.write(script, "import re\n")
        self.write(GRAFANA + "/conf/custom.ini", "[security]\nsecret_key=discard\n")
        plan = self.defaults_plan(prom, rule, ini, unit, script, prometheus_jobs=["product"])
        package = self.read_bundle(self.build("--profile", "wall-defaults", "--defaults-plan", plan))
        self.assertIn("payload/defaults/" + rule, package)
        projected_ini = package["payload/defaults/" + ini]
        self.assertTrue(projected_ini.startswith(b"app_mode = production"))
        self.assertIn(b"protocol = https", projected_ini)
        self.assertNotIn(b"fixture-only", projected_ini)
        self.assertNotIn(address.encode(), b"\n".join(package.values()))
        config = package["payload/defaults/" + prom]
        self.assertIn(b"job_name: product", config)
        for removed in (b"static_configs", b"private-site", b"remote_write", b"rule_files"):
            self.assertNotIn(removed, config)
        manifest = json.loads(package["manifest.json"])
        self.assertEqual(manifest["components"]["product-defaults"]["python_imports"], ["re"])
        self.assertEqual(len(manifest["files"]), 5)
        self.assertEqual(len({item["policy"] for item in manifest["files"]}), 5)

    def test_scope_and_nested_secret_in_unit_fail_closed(self):
        unit = "etc/systemd/system/netdive-analyzer.service"
        self.write(unit, '[Service]\nEnvironment="WALL_API_TOKEN=fixture-credential"\n')
        plan = self.defaults_plan(unit)
        result = self.build("--profile", "wall-defaults", "--defaults-plan", plan, success=False)
        self.assertIn("Credential-like assignment", result.stderr)
        self.assertNotIn("fixture-credential", result.stderr)
        self.write(unit, "[Service]\nEnvironmentFile=-/etc/sysconfig/product-example\n")
        result = self.build("--profile", "wall-defaults", "--defaults-plan", plan, success=False)
        self.assertIn("Reviewed source changed", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_plugin_requires_the_entire_approved_distribution(self):
        descriptor = PLUGIN + "/plugin.json"
        assets = PLUGIN + "/module.js"
        self.write(descriptor, json.dumps({"id": INFINITY, "info": {"version": "1.0.0"}}))
        self.write(assets, "export {};\n")
        result = self.build("--profile", "wall-defaults", "--defaults-plan",
                            self.defaults_plan(descriptor, required_plugins=[INFINITY]), success=False)
        self.assertIn("complete eligible distribution", result.stderr)
        plan = self.defaults_plan(descriptor, assets, required_plugins=[INFINITY])
        package = self.read_bundle(self.build("--profile", "wall-defaults", "--defaults-plan", plan))
        plugins = json.loads(package["manifest.json"])["components"]["product-defaults"]["plugins"]
        self.assertEqual(plugins[INFINITY]["version"], "1.0.0")
        self.assertIn("payload/defaults/" + assets, package)

    def make_seed(self):
        relative = GRAFANA + "/data/grafana_org.db"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE dashboard(org_id, uid, data, folder_uid, is_folder, deleted);
                CREATE TABLE alert_rule(org_id, uid, title, condition, data, namespace_uid, rule_group,
                    interval_seconds, no_data_state, exec_err_state, "for", annotations, labels,
                    dashboard_uid, panel_id, is_paused, record, notification_settings);
                CREATE TABLE data_source(org_id, type, secure_json_data);
            """)
            for org in (1, 2):
                model = {
                    "uid": "product-dashboard", "title": f"org-{org}", "id": 22, "version": 5,
                    "panels": [], "templating": {"list": [{
                        "type": "query", "name": "host", "current": {"text": "site-value"},
                    }]},
                }
                db.execute("INSERT INTO dashboard VALUES (?, ?, ?, ?, 0, NULL)",
                           (org, model["uid"], json.dumps(model).encode(), "folder"))
            db.execute("INSERT INTO alert_rule VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                1, "product-rule", "Product rule", "A", b'[{"refId":"A"}]', "folder", "group",
                60, "NoData", "Error", 300_000_000_000, "{}", "{}", "product-dashboard",
                2, 0, "null", '{"receiver":"private-fixture"}',
            ))
            db.execute("INSERT INTO data_source VALUES (1, ?, ?)", (INFINITY, "private-fixture"))
        db.close()
        return path, self.plan("seed", {"org": {
            "org_id": 1, "sha256": self.checksum(relative),
            "dashboards": ["product-dashboard"], "alerts": ["product-rule"],
        }})

    def test_seed_exports_uid_models_without_sqlite_or_site_fields(self):
        seed, plan = self.make_seed()
        self.write(GRAFANA + "/data/grafana.db", "runtime database fixture")
        before = seed.read_bytes()
        package = self.read_bundle(self.build("--profile", "wall-content", "--seed-plan", plan))
        dashboard = json.loads(package["payload/content/org/dashboards/product-dashboard.json"])
        self.assertEqual(dashboard["dashboard"]["title"], "org-1")
        self.assertNotIn("current", dashboard["dashboard"]["templating"]["list"][0])
        rule = json.loads(package["payload/content/org/alerts/product-rule.json"])
        self.assertEqual(rule["for"], "300s")
        self.assertEqual(rule["annotations"]["__panelId__"], "2")
        self.assertNotIn("private-fixture", repr(package))
        self.assertTrue(all(not member.endswith(".db") for member in package))
        self.assertEqual(seed.read_bytes(), before)
        seed.with_name(seed.name + "-wal").touch()
        self.assertIn("no SQLite sidecars", self.build(
            "--profile", "wall-content", "--seed-plan", plan, success=False,
        ).stderr)

    def test_seed_dependency_requires_plugin_when_shipping_defaults(self):
        _, plan = self.make_seed()
        default = WALL + "/python/wall_release.py"
        self.write(default, "import re\n")
        result = self.build("--profile", "wall-content", "--seed-plan", plan,
                            "--profile", "wall-defaults", "--defaults-plan",
                            self.defaults_plan(default), success=False)
        self.assertIn("seed references Infinity", result.stderr)

    def test_seed_private_url_requires_a_hash_bound_portable_string(self):
        seed, approval = self.make_seed()
        address = ".".join(["10", "1", "2", "3"])
        previous = "https://" + address + "/dashboards"
        with sqlite3.connect(seed) as db:
            data = json.loads(db.execute("SELECT data FROM dashboard WHERE org_id=1").fetchone()[0])
            data["links"] = [{"url": previous}]
            db.execute("UPDATE dashboard SET data=? WHERE org_id=1", (json.dumps(data),))
        db.close()
        plan = json.loads(approval.read_text())
        plan["org"]["sha256"] = hashlib.sha256(seed.read_bytes()).hexdigest()
        approval.write_text(json.dumps(plan))
        result = self.build("--profile", "wall-content", "--seed-plan", approval, success=False)
        self.assertIn("site address", result.stderr)
        self.assertNotIn(address, result.stderr)
        change = {"path": ["dashboard", "links", 0, "url"],
                  "before_sha256": hashlib.sha256(previous.encode()).hexdigest(),
                  "value": "/dashboards"}
        plan["org"]["portable_strings"] = {"dashboards": {"product-dashboard": [change]}}
        approval.write_text(json.dumps(plan))
        package = self.read_bundle(self.build("--profile", "wall-content", "--seed-plan", approval))
        self.assertIn(b'"/dashboards"', package["payload/content/org/dashboards/product-dashboard.json"])
        self.assertNotIn(address.encode(), b"".join(package.values()))

    def test_reviewed_python_wheel_is_staged_without_installing(self):
        script = WALL + "/python/config_netdive.py"
        self.write(script, "import requests\n")
        filename = "requests-2.0.0-py3-none-any.whl"
        relative = "var/cache/example-wheels/" + filename
        wheel = self.root / relative
        wheel.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("requests-2.0.0.dist-info/METADATA",
                             "Name: requests\nVersion: 2.0.0\n\n")
        plan = self.defaults_plan(script, python_wheels={"/" + relative: self.checksum(relative)})
        package = self.read_bundle(self.build("--profile", "wall-defaults", "--defaults-plan", plan))
        self.assertEqual(package["payload/defaults/dependencies/python/" + filename], wheel.read_bytes())
        components = json.loads(package["manifest.json"])["components"]["product-defaults"]
        self.assertEqual(components["python_wheels"]["requests"]["version"], "2.0.0")


if __name__ == "__main__":
    unittest.main()
