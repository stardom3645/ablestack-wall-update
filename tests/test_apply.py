import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'update'))
import wall_update
from product_defaults import use_site_mold_db_password


class ApplyTest(unittest.TestCase):
    active = ['grafana-server.service', 'prometheus.service', 'loki.service', 'promtail.service']

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        self.root = self.work / 'site'
        self.backup = self.work / 'backup'
        self.backup.mkdir(mode=0o700)
        self.config = wall_update.CONFIG
        self.added = wall_update.GRAFANA + '/public/new-asset.js'
        self.preserved = {
            wall_update.WALL + '/properties/notification.json': b'configured locally',
            'wall/prometheus/wal/00000001': b'time series',
            'wall/loki/chunks/chunk': b'log data',
            'tmp/positions.yaml': b'positions',
        }
        for name, data in self.preserved.items():
            self.write(name, data)
        self.write(self.config, b'old script')
        self.write(wall_update.PROFILE, b'prior profile')
        self.write(wall_update.LIVE_DB, b'')
        with sqlite3.connect(self.root / wall_update.LIVE_DB) as db:
            db.execute('CREATE TABLE retained(x)')
            db.execute('INSERT INTO retained VALUES (7)')
        self.profile = {
            'ports': {'wall_prometheus': 13001}, 'hosts': {'ccvm': ['192.0.2.1'], 'cube': ['192.0.2.2'], 'scvm': []},
            'scrape_file': '/' + wall_update.WALL + '/prometheus/prometheus.yml',
        }
        payload = self.work / 'incoming'
        payload.write_bytes(b'new product file')
        self.plan = {name: (payload, 0o644, os.getuid(), os.getgid()) for name in (self.config, self.added)}

    def write(self, path, data):
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)

    def assert_site_data_preserved(self):
        for name, original in self.preserved.items():
            self.assertEqual((self.root / name).read_bytes(), original)
        for path in (self.root / wall_update.LIVE_DB, self.backup / 'grafana.db'):
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT x FROM retained').fetchone(), (7,))

    def test_apply_backs_up_before_install_and_passes_profile_to_existing_config(self):
        def check_profile(command, **kwargs):
            self.assertEqual((self.backup / 'files' / self.config).read_bytes(), b'old script')
            self.assertTrue((self.backup / 'grafana.db').exists())
            self.assertEqual((self.root / self.config).read_bytes(), b'new product file')
            self.assertEqual(command[3], 'checkSitePorts')
            return 'ready\n'

        with patch.object(wall_update, 'active_units', side_effect=[self.active, []]) as status, patch.object(
            wall_update, 'systemctl',
        ) as services, patch.object(wall_update.subprocess, 'check_output', side_effect=check_profile):
            count = wall_update.run_apply(self.root, self.backup, self.plan, self.profile, [])
        self.assertEqual(count, 3)
        self.assertEqual(services.call_args_list, [
            call('stop', 'promtail.service'),
            call('stop', *[unit for unit in self.active if unit != 'promtail.service']),
        ])
        self.assertEqual(status.call_args_list, [call(), call()])
        self.assertEqual(json.loads((self.root / wall_update.PROFILE).read_text()), self.profile)
        inventory = json.loads((self.backup / 'files.json').read_text())
        self.assertEqual(inventory['active_units'], self.active)
        self.assert_site_data_preserved()

    def test_files_only_is_selected_for_inactive_native_site_without_profile(self):
        relative = wall_update.PORT_HELPER
        native = {'files': [{'path': 'reconfigure/' + relative, 'source_path': '/' + relative}]}
        with patch.object(wall_update, 'active_units', return_value=[]) as states:
            self.assertFalse(wall_update.can_apply_files_only(self.root, native))
            states.assert_not_called()
            (self.root / wall_update.PROFILE).unlink()
            self.assertFalse(wall_update.can_apply_files_only(self.root, {'files': []}))
            self.assertTrue(wall_update.can_apply_files_only(self.root, native))
            states.return_value = self.active
            self.assertFalse(wall_update.can_apply_files_only(self.root, native))

    def test_unconfigured_apply_backs_up_without_running_services_or_config(self):
        (self.root / wall_update.PROFILE).unlink()
        (self.root / wall_update.LIVE_DB).unlink()
        with patch.object(wall_update, 'active_units', return_value=[]), patch.object(
            wall_update, 'systemctl',
        ) as services, patch.object(wall_update.subprocess, 'check_output') as configure:
            count = wall_update.run_apply(self.root, self.backup, self.plan, None, [])
        self.assertEqual(count, 2)
        self.assertEqual((self.backup / 'files' / self.config).read_bytes(), b'old script')
        self.assertEqual((self.root / self.config).read_bytes(), b'new product file')
        self.assertFalse((self.root / wall_update.PROFILE).exists())
        self.assertFalse((self.root / wall_update.LIVE_DB).exists())
        for name, original in self.preserved.items():
            self.assertEqual((self.root / name).read_bytes(), original)
        services.assert_not_called()
        configure.assert_not_called()

    def test_unconfigured_apply_rejects_a_prior_profile_or_running_services(self):
        with self.assertRaisesRegex(ValueError, '기존 사이트 포트 프로필'):
            wall_update.run_apply(self.root, self.backup, self.plan, None, [])
        (self.root / wall_update.PROFILE).unlink()
        with patch.object(wall_update, 'active_units', return_value=self.active), patch.object(
            wall_update, 'systemctl',
        ) as services:
            with self.assertRaisesRegex(ValueError, '비활성 상태'):
                wall_update.run_apply(self.root, self.backup, self.plan, None, [])
        self.assertEqual((self.root / self.config).read_bytes(), b'old script')
        services.assert_not_called()

    def test_failed_config_check_restores_replaced_and_added_files(self):
        with patch.object(wall_update, 'active_units', side_effect=[self.active, []]), patch.object(
            wall_update, 'systemctl',
        ) as services, patch.object(wall_update.subprocess, 'check_output', return_value='invalid\n'):
            with self.assertRaisesRegex(ValueError, 'did not validate'):
                wall_update.run_apply(self.root, self.backup, self.plan, self.profile, [])
        self.assertEqual((self.root / self.config).read_bytes(), b'old script')
        self.assertEqual((self.root / wall_update.PROFILE).read_bytes(), b'prior profile')
        self.assertFalse((self.root / self.added).exists())
        self.assertEqual([call.args for call in services.call_args_list], [
            ('stop', 'promtail.service'), ('stop', *[unit for unit in self.active if unit != 'promtail.service']),
            ('start', *self.active),
        ])
        self.assert_site_data_preserved()

    def test_service_state_inventory_is_limited_to_ccvm_wall_units(self):
        with patch.object(wall_update.subprocess, 'check_output', return_value='active\n') as status:
            units = wall_update.active_units()
        self.assertCountEqual(units, [
            'grafana-server.service', 'prometheus.service', 'loki.service', 'promtail.service',
            'node-exporter.service', 'process-exporter.service', 'blackbox-exporter.service',
            'netdive-analyzer.service',
        ])
        self.assertEqual([probe.args[0][-1] for probe in status.call_args_list], units)

    def test_europa_common_bundle_validates_the_actual_target_release(self):
        self.write('etc/os-release', b'PRETTY_NAME="ABLESTACK Diplo"\n')
        manifest = {'role': 'europa-ccvm', 'target_releases': ['diplo', 'europa']}
        wall_update.check_target_release(manifest, 'diplo', self.root)
        with self.assertRaisesRegex(ValueError, 'Selected target release differs'):
            wall_update.check_target_release(manifest, 'europa', self.root)
        with self.assertRaisesRegex(ValueError, 'Bundle release differs'):
            wall_update.check_target_release({'role': 'europa-ccvm'}, 'diplo', self.root)
        self.assertEqual(wall_update.check_target_release(manifest, None, self.root), ('diplo', False))
        self.write('etc/os-release', b'PRETTY_NAME="Rocky Linux"\n')
        self.write(wall_update.WALL + '/properties/wall-release', b'europa\n')
        wall_update.check_target_release(manifest, 'europa', self.root)
        self.assertEqual(wall_update.check_target_release(manifest, None, self.root), ('europa', False))
        self.assertEqual(wall_update.check_target_release({'role': 'europa-ccvm'}, None, self.root), ('europa', False))
        with self.assertRaisesRegex(ValueError, 'Bundle release differs'):
            wall_update.check_target_release({'role': 'diplo-ccvm'}, None, self.root)
        with self.assertRaisesRegex(ValueError, 'not supported by this common bundle'):
            wall_update.check_target_release(dict(manifest, target_releases=['diplo']), None, self.root)

    def test_auto_release_rejects_mold_version_only_and_conflicting_ccvm_markers(self):
        manifest = {'role': 'europa-ccvm', 'target_releases': ['diplo', 'europa']}
        self.write('etc/os-release', b'PRETTY_NAME="Rocky Linux"\n')
        self.write('usr/share/cloudstack-management/webapp/config.json', b'{"buildVersion": "V4.0-4.0.15"}')
        with self.assertRaises(wall_update.site_ports.ReleaseNotFound):
            wall_update.check_target_release(manifest, None, self.root)
        self.assertEqual(wall_update.check_target_release(manifest, 'diplo', self.root), ('diplo', True))
        self.write('etc/os-release', b'PRETTY_NAME="ABLESTACK Diplo"\n')
        self.write(wall_update.WALL + '/properties/wall-release', b'europa\n')
        with self.assertRaisesRegex(ValueError, 'Conflicting deployed CCVM release indicators'):
            wall_update.check_target_release(manifest, 'diplo', self.root)

    def test_manual_release_without_version_files_must_match_the_bundle(self):
        manifest = {'role': 'europa-ccvm', 'target_releases': ['europa']}
        with self.assertRaises(wall_update.site_ports.ReleaseNotFound):
            wall_update.check_target_release(manifest, None, self.root)
        self.assertEqual(wall_update.check_target_release(manifest, 'europa', self.root), ('europa', True))
        with self.assertRaisesRegex(ValueError, 'not supported by this common bundle'):
            wall_update.check_target_release(manifest, 'diplo', self.root)

    def test_auto_release_reads_the_codename_from_mold_build_version(self):
        manifest = {'role': 'europa-ccvm', 'target_releases': ['diplo', 'europa']}
        mold_config = 'usr/share/cloudstack-management/webapp/config.json'
        for build_version, release in (
            ('v4.5.0-Diplo-20261223', 'diplo'),
            ('v4.7.5-Europa-20261223-RC1', 'europa'),
        ):
            with self.subTest(build_version=build_version):
                self.write(mold_config, json.dumps({'buildVersion': build_version}).encode())
                self.assertEqual(wall_update.check_target_release(manifest, None, self.root), (release, False))
        self.write('etc/os-release', b'PRETTY_NAME="ABLESTACK Diplo"\n')
        with self.assertRaisesRegex(ValueError, 'Mold buildVersion conflicts'):
            wall_update.check_target_release(manifest, None, self.root)

    def test_common_mold_dashboard_update_uses_the_site_database_port(self):
        source = '''def configMoldUserDashboard():
    connection = pymysql.connect(host='localhost', port=13306)
'''
        staged = wall_update.adapt_mold_connection_port(source)
        self.assertIn("port=int(mold_db_port.lstrip(':'))", staged)
        self.assertEqual(wall_update.adapt_mold_connection_port(staged), staged)
        compile(staged, 'config_wall.py', 'exec')

    def test_legacy_mold_access_reuses_only_the_installed_password(self):
        installed = self.work / 'installed.py'
        staged = self.work / 'staged.py'
        source = '''def configMoldUserDashboard():
    connection = pymysql.connect(
        password='template-fixture',
    )
'''
        installed.write_text(source.replace('template-fixture', 'site-fixture'))
        staged.write_text(use_site_mold_db_password(source))
        wall_update.keep_legacy_mold_access(installed, staged)
        applied = staged.read_text()
        self.assertIn('site-fixture', applied)
        self.assertNotIn('template-fixture', applied)
        self.assertIn('port=int(mold_db_port.lstrip', applied)
        compile(applied, str(staged), 'exec')
        installed.write_text(applied)
        staged.write_text(use_site_mold_db_password(source))
        wall_update.keep_legacy_mold_access(installed, staged)
        self.assertEqual(staged.read_text(), applied)

    def test_install_adds_missing_wall_ca_and_keeps_a_different_serving_pair(self):
        tls = wall_update.GRAFANA + '/tls/'
        for name in ('wall.crt', 'wall.key'):
            self.write(tls + name, b'existing site pair')
        stage = self.work / 'stage'
        files = []
        for name in ('rootCA.crt', 'wall.crt', 'wall.key', 'wall.cnf', 'wall.csr', self.config):
            relative = name if name == self.config else tls + name
            payload = 'reconfigure/' + relative
            path = stage / payload
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'template bytes')
            files.append({'path': payload, 'mode': '0600', 'uid': 0, 'gid': 0,
                          'policy': 'review-bootstrap-source' if name == self.config else 'install-missing-wall-tls'})
        manifest = {'profiles': ['wall-reconfigure'], 'role': 'diplo-ccvm', 'files': files}
        with patch.object(wall_update, 'check_seeds'), patch.object(wall_update, 'verify_wall_tls'), patch.object(
            wall_update, 'stage_ccvm_config',
        ):
            plan, kept = wall_update.deployment_plan(self.root, stage, manifest)
        self.assertIn(tls + 'rootCA.crt', plan)
        for name in ('wall.crt', 'wall.key', 'wall.cnf', 'wall.csr'):
            self.assertIn('reconfigure/' + tls + name, kept)

    def test_native_bundle_installs_both_verified_scripts_verbatim(self):
        stage = self.work / 'stage'
        scripts = {
            wall_update.CONFIG: b'credential = mold_db_config["passwordFile"]\r\n',
            wall_update.PORT_HELPER: b'# bundled site ports helper\r\n',
        }
        files = []
        for relative, content in scripts.items():
            payload = 'reconfigure/' + relative
            path = stage / payload
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            files.append({'path': payload, 'source_path': '/' + relative, 'mode': '0644',
                          'uid': os.getuid(), 'gid': os.getgid()})
        manifest = {'profiles': ['wall-reconfigure'], 'role': 'europa-ccvm',
                    'target_releases': ['diplo', 'europa'], 'files': files}
        netdive = wall_update.NETDIVE + '/netdive.yml'
        self.write(netdive, b'{}\n')
        with patch.object(wall_update, 'check_seeds'), patch.object(wall_update, 'stage_ccvm_config') as patch_config, \
                patch.object(wall_update, 'keep_legacy_mold_access') as rewrite:
            with self.assertRaisesRegex(ValueError, 'absolute Mold DB passwordFile'):
                wall_update.deployment_plan(self.root, stage, manifest, 'europa')
            self.write(netdive, b'mold:\n  db:\n    passwordFile: /fixture-secret\n')
            self.write('fixture-secret', b'fixture-value')
            plan, kept = wall_update.deployment_plan(self.root, stage, manifest, 'diplo')
            patch_config.assert_not_called()
            rewrite.assert_not_called()
        self.assertEqual(kept, [])
        records = wall_update.snapshot_files(self.root, self.backup, plan)
        wall_update.install_files(self.root, plan, records, [], install_label=lambda _: None)
        for relative, content in scripts.items():
            self.assertEqual(plan[relative][0], stage / 'reconfigure' / relative)
            self.assertEqual((self.root / relative).read_bytes(), content)

    def test_diplo_stages_mold_password_file_and_preserves_the_native_script(self):
        original = b'mold:\n  db:\n    host: localhost\n    port: 3306\n    user: cloud\nanalyzer:\n  listen: 0.0.0.0:8082\n'
        self.write(wall_update.NETDIVE_CONFIG, original)
        self.write(self.config, b'def configMoldUserDashboard():\n    pymysql.connect(password="legacy-fixture")\n')
        stage = self.work / 'stage'
        stage.mkdir()
        staged = stage / 'config_wall.py'
        staged.write_text('mold_db_config["passwordFile"]\n')

        plan = wall_update.check_mold_access(self.root, staged, True, stage, 'diplo')
        credential = plan[wall_update.MOLD_DB_SECRET][0]
        self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
        self.assertEqual(credential.read_text(), 'legacy-fixture\n')
        self.assertEqual(staged.read_text(), 'mold_db_config["passwordFile"]\n')
        model = wall_update.read_yaml(plan[wall_update.NETDIVE_CONFIG][0].read_text(), 'netdive fixture')
        self.assertEqual(model['analyzer']['listen'], '0.0.0.0:8082')
        self.assertEqual(model['mold']['db'], {
            'host': 'localhost', 'port': 3306, 'user': 'cloud', 'passwordFile': '/' + wall_update.MOLD_DB_SECRET,
        })
        self.assertEqual((self.root / wall_update.NETDIVE_CONFIG).read_bytes(), original)
        plan[wall_update.MOLD_DB_SECRET] = (credential, 0o600, os.getuid(), os.getgid())

        with patch.object(wall_update, 'active_units', side_effect=[self.active, []]), patch.object(
            wall_update, 'systemctl',
        ), patch.object(wall_update.subprocess, 'check_output', return_value='invalid\n'):
            with self.assertRaisesRegex(ValueError, 'did not validate'):
                wall_update.run_apply(self.root, self.backup, plan, self.profile, [])
        self.assertEqual((self.root / wall_update.NETDIVE_CONFIG).read_bytes(), original)
        self.assertFalse((self.root / wall_update.MOLD_DB_SECRET).exists())

        retry_backup = self.work / 'retry-backup'
        retry_backup.mkdir(mode=0o700)
        with patch.object(wall_update, 'active_units', return_value=[]), patch.object(
            wall_update.subprocess, 'check_output', return_value='ready\n',
        ):
            wall_update.run_apply(self.root, retry_backup, plan, self.profile, [])
        installed = self.root / wall_update.MOLD_DB_SECRET
        self.assertEqual(installed.read_text(), 'legacy-fixture\n')
        self.assertEqual(installed.stat().st_mode & 0o777, 0o600)
        self.assertEqual(wall_update.check_mold_access(self.root, staged, True, stage, 'diplo'), {})

    def test_diplo_migration_reuses_inline_password_and_rejects_conflicting_file(self):
        self.write(wall_update.NETDIVE_CONFIG, b'mold:\n  db:\n    password: inline-fixture\n')
        stage = self.work / 'stage'
        stage.mkdir()
        staged = stage / 'config_wall.py'
        plan = wall_update.check_mold_access(self.root, staged, True, stage, 'diplo')
        self.assertEqual(plan[wall_update.MOLD_DB_SECRET][0].read_text(), 'inline-fixture\n')
        self.assertNotIn('inline-fixture', plan[wall_update.NETDIVE_CONFIG][0].read_text())

        self.write(wall_update.MOLD_DB_SECRET, b'different-fixture\n')
        next_stage = self.work / 'next-stage'
        next_stage.mkdir()
        with self.assertRaisesRegex(ValueError, 'credential file differ'):
            wall_update.check_mold_access(self.root, staged, True, next_stage, 'diplo')

    def test_product_path_through_a_symlink_is_rejected(self):
        external = self.work / 'elsewhere'
        external.mkdir()
        linked = self.root / wall_update.GRAFANA / 'public'
        linked.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symbolic link'):
            wall_update.target_at(self.root, self.added, create_parents=True)

    def test_seed_pair_requires_matching_migrations_and_no_authentication_state(self):
        seed = {}
        for variant, relative in wall_update.SEED_FILES.items():
            seed[variant] = self.work / 'reconfigure' / relative
            seed[variant].parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(seed[variant]) as db:
                for table, columns in wall_update.SEED_COLUMNS.items():
                    names = columns | {'type'} if table == 'data_source' else columns
                    db.execute(f'CREATE TABLE {table} ({", ".join(sorted(names))})')
                db.execute('CREATE TABLE user (id)')
                db.execute("INSERT INTO migration_log (migration_id, success) VALUES ('shared', 1)")
        wall_update.check_seeds(self.work)
        with sqlite3.connect(seed['gfs']) as db:
            db.execute("UPDATE migration_log SET migration_id='other'")
        with self.assertRaisesRegex(ValueError, 'different or empty'):
            wall_update.check_seeds(self.work)
        with sqlite3.connect(seed['gfs']) as db:
            db.execute('CREATE TABLE api_key (id)')
            db.execute('INSERT INTO api_key VALUES (1)')
        with self.assertRaisesRegex(ValueError, 'authentication state'):
            wall_update.check_seeds(self.work)

        from source_io import file_digest
        approval = {'grafana-product-db': {'retain_template_auth': True,
                                           'seeds': {name: file_digest(path) for name, path in seed.items()}},
                    'grafana': {'value': None}}
        with self.assertRaisesRegex(ValueError, 'different or empty'):
            wall_update.check_seeds(self.work, {'files': [], 'components': approval})
        with sqlite3.connect(seed['gfs']) as db:
            db.execute("UPDATE migration_log SET migration_id='shared'")
        with self.assertRaisesRegex(ValueError, 'approved offline template'):
            wall_update.check_seeds(self.work, {'files': [], 'components': approval})
        approval['grafana-product-db']['seeds']['gfs'] = file_digest(seed['gfs'])
        wall_update.check_seeds(self.work, {'files': [], 'components': approval})
        with sqlite3.connect(seed['gfs']) as db:
            db.execute('DROP TABLE api_key')
            db.execute('INSERT INTO user VALUES (1)')
        with self.assertRaisesRegex(ValueError, 'authentication state .*user'):
            wall_update.check_seeds(self.work)

    def test_plugin_grafana_version_gate_checks_prerelease_and_unsupported_constraints(self):
        plugin = {'grafana-clock-panel': {'grafana_dependency': '>=11.4.0 <12.0.0'}}
        wall_update.verify_plugin_versions(plugin, '11.4.0')
        with self.assertRaisesRegex(ValueError, 'does not satisfy'):
            wall_update.verify_plugin_versions(plugin, '11.4.0-pre')
        with self.assertRaisesRegex(ValueError, 'Cannot verify'):
            wall_update.verify_plugin_versions(plugin, None)
        plugin['grafana-clock-panel']['grafana_dependency'] = '^11.4.0'
        with self.assertRaisesRegex(ValueError, 'Unverified Grafana version constraint'):
            wall_update.verify_plugin_versions(plugin, '11.4.0')

    def test_seed_discovers_required_panel_datasource_and_enabled_app(self):
        seed = self.work / 'product.db'
        with sqlite3.connect(seed) as db:
            db.executescript('''
                CREATE TABLE dashboard(data);
                CREATE TABLE alert_rule(data, annotations);
                CREATE TABLE data_source(type, url, json_data);
                CREATE TABLE plugin_setting(plugin_id, enabled, json_data);
                CREATE TABLE user(id);
                INSERT INTO dashboard VALUES ('{"panels":[{"type":"row","panels":[{"type":"grafana-clock-panel"}]}]}');
                INSERT INTO data_source VALUES ('yesoreyeram-infinity-datasource', '', '{}');
                INSERT INTO plugin_setting VALUES ('mahendrapaipuri-dashboardreporter-app', 1, '{}');
            ''')
        self.assertEqual(wall_update.check_database(seed, 'org'), {
            'grafana-clock-panel', 'yesoreyeram-infinity-datasource', 'mahendrapaipuri-dashboardreporter-app',
        })
