import argparse
import io
import json
import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'update'))
import site_ports


class SitePortsTest(unittest.TestCase):
    def test_common_admin_keeps_credentials_and_rejects_collision(self):
        with sqlite3.connect(':memory:') as db:
            db.executescript('''
                CREATE TABLE user(id, login, is_admin, is_disabled, is_service_account, password, salt);
                INSERT INTO user VALUES(1,'ablestack',1,0,0,'fixture-hash','fixture-salt');
                INSERT INTO user VALUES(2,'service-account',0,0,1,NULL,NULL);
            ''')
            self.assertEqual(site_ports.initial_admin(db, 'europa'), 'ablestack')
            login = site_ports.initial_admin(db, 'diplo')
            db.execute('UPDATE user SET login=? WHERE id=1', (login,))
            self.assertEqual(site_ports.initial_admin(db, 'diplo'), 'admin')
            self.assertEqual(db.execute('SELECT login,password,salt FROM user WHERE id=1').fetchone(),
                             ('admin','fixture-hash','fixture-salt'))
            db.execute("INSERT INTO user VALUES(3,'ableSTACK',0,0,0,NULL,NULL)")
            with self.assertRaisesRegex(site_ports.PortError, 'already assigned'):
                site_ports.initial_admin(db, 'europa')

    def test_grafana_configuration_keeps_site_origins_and_updates_product_references(self):
        ports = dict(wall_prometheus=13001, mold_db=13306, wall_loki=13100, wall_grafana=18081, netdive_analyzer=18082,
                     cube_service=19090, mold_service=8080, libvirt_exporter=13002, node_exporter=13003,
                     process_exporter=13004, ipmi_exporter=13006, license_exporter=13007)
        profile = {'ports': ports, 'mold_scheme': 'http', 'protocols': {'wall_loki': 'https'}, 'grafana_endpoints': {
            'datasources': {'1': {'Wall': 'https://ccvm.example:13001/prometheus',
                                  'yesoreyeram-infinity-datasource': 'http://ccvm.example:18081'}},
            'netdive': 'http://netdive.example:18082',
        }}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grafana.db'
            with sqlite3.connect(path) as db:
                db.executescript('''
                    CREATE TABLE dashboard(id, org_id, is_folder, data);
                    CREATE TABLE dashboard_version(id, dashboard_id, data);
                    CREATE TABLE alert_rule(id, org_id, data, annotations);
                    CREATE TABLE data_source(id, org_id, name, url, json_data);
                    CREATE TABLE plugin_setting(id, org_id, plugin_id, json_data);
                    INSERT INTO data_source VALUES(1,1,'Wall','http://localhost:3001','{}');
                    INSERT INTO data_source VALUES(2,1,'yesoreyeram-infinity-datasource','https://ccvm:8081',
                        '{"allowedHosts":["https://ccvm:8081"]}');
                    INSERT INTO data_source VALUES(3,1,'Loki','http://localhost:3100','{}');
                    INSERT INTO plugin_setting VALUES(1,1,'mahendrapaipuri-dashboardreporter-app',
                        '{"appUrl":"https://ccvm:8081/"}');
                ''')
                model = {'expr': 'up{instance="example:3003"}', 'links': [
                    {'title': 'Netdive', 'url': 'https://192.0.2.11:8082/topology?q=1'},
                ]}
                db.execute('INSERT INTO dashboard VALUES(1,1,0,?)', (json.dumps(model),))
                db.execute('INSERT INTO dashboard_version VALUES(1,1,?)', (json.dumps(model).encode(),))
                description = {'description': 'See https://[CCVM_IP]:18443/client/#a and https://example:18443/docs'}
                db.execute('INSERT INTO alert_rule VALUES(1,1,?,?)', (
                    json.dumps({'expr': 'probe_success{pingip="example:18443"}'}), json.dumps(description).encode(),
                ))
            namespace = {'configGlueDsCron': lambda: None}
            for _ in range(2):
                site_ports.configure_grafana(namespace, argparse.Namespace(ccvm=['192.0.2.10']), profile, path)
            with sqlite3.connect(path) as db:
                live = json.loads(db.execute('SELECT data FROM dashboard').fetchone()[0])
                self.assertEqual(db.execute("SELECT url FROM data_source WHERE name='Loki'").fetchone(),
                                 ('https://localhost:13100',))
                self.assertEqual(live['expr'], 'up{instance="example:13003"}')
                self.assertEqual(live['links'][0]['url'], 'http://netdive.example:18082/topology?q=1')
                self.assertEqual(db.execute('SELECT typeof(data) FROM dashboard_version').fetchone(), ('blob',))
                expression, text = db.execute('SELECT data, annotations FROM alert_rule').fetchone()
                self.assertEqual(json.loads(expression)['expr'], 'probe_success{pingip="example:8080"}')
                self.assertIsInstance(text, bytes)
                self.assertEqual(json.loads(text)['description'],
                                 'See http://[CCVM_IP]:8080/client/#a and https://example:18443/docs')
                self.assertEqual(db.execute('SELECT url FROM data_source WHERE id=1').fetchone()[0],
                                 'https://ccvm.example:13001/prometheus')
                self.assertEqual(json.loads(db.execute('SELECT json_data FROM data_source WHERE id=2').fetchone()[0]),
                                 {'allowedHosts': ['http://ccvm.example:18081']})
                self.assertEqual(json.loads(db.execute('SELECT json_data FROM plugin_setting').fetchone()[0]),
                                 {'appUrl': 'http://ccvm.example:18081/'})

            ports['wall_grafana'] = 8081
            profile['protocols']['wall_grafana'] = 'https'
            name = 'yesoreyeram-infinity-datasource'
            profile['grafana_endpoints']['datasources']['1'][name] = 'https://127.0.0.1:8081'
            with sqlite3.connect(path) as db:
                db.execute('UPDATE data_source SET json_data=? WHERE id=2', (json.dumps({'allowedHosts': [
                    'https://127.0.0.1:8081', 'https://metrics.example:8443',
                ], 'tlsSkipVerify': True}),))
                db.execute('UPDATE plugin_setting SET json_data=?', (json.dumps({
                    'appUrl': 'https://127.0.0.1:8081/', 'skipTlsCheck': True,
                }),))
            with patch.object(site_ports, 'verify_ccvm_tls', return_value=True):
                for _ in range(2):
                    site_ports.configure_grafana(namespace, argparse.Namespace(ccvm=['192.0.2.10']), profile, path)
            with sqlite3.connect(path) as db:
                url, settings = db.execute('SELECT url,json_data FROM data_source WHERE id=2').fetchone()
                self.assertEqual(url, 'https://ccvm:8081')
                self.assertEqual(json.loads(settings), {
                    'allowedHosts': ['https://ccvm:8081', 'https://metrics.example:8443'], 'tlsSkipVerify': True,
                })
                self.assertEqual(json.loads(db.execute('SELECT json_data FROM plugin_setting').fetchone()[0]),
                                 {'appUrl': 'https://ccvm:8081/', 'skipTlsCheck': False})
                db.execute('UPDATE data_source SET json_data=? WHERE id=2', (json.dumps({
                    'allowedHosts': ['https://ccvm:8081'], 'tlsSkipVerify': True,
                }),))
            with patch.object(site_ports, 'verify_ccvm_tls', return_value=True):
                site_ports.configure_grafana(namespace, argparse.Namespace(ccvm=['192.0.2.10']), profile, path)
            with sqlite3.connect(path) as db:
                settings = db.execute('SELECT json_data FROM data_source WHERE id=2').fetchone()[0]
                self.assertEqual(json.loads(settings), {'allowedHosts': ['https://ccvm:8081'], 'tlsSkipVerify': False})

    def test_reconfiguration_restarts_logs_without_regenerating_config(self):
        calls = []

        def python3(*command):
            calls.append(command)
            return '{"code":200}'

        namespace = {'os_type': 'ablestack-hci', 'sh': argparse.Namespace(python3=python3)}
        site_ports.restart_log_collection(namespace, argparse.Namespace(ccvm=['ccvm'], cube=['cube'], scvm=['scvm']))
        self.assertEqual(calls[0][1:], ('update', '--ccvm', ['ccvm'], '--cube', ['cube'], '--scvm', ['scvm']))

    def test_mold_annotation_does_not_use_the_probe_port_for_a_served_https_link(self):
        profile = {'ports': {'mold_service': 18080}, 'mold_scheme': 'http',
                   'mold_web_ports': {'http': 18080, 'https': 28443}}
        data = {'description': 'https://[CCVM_IP]:18443/client/ and http://ccvm:8080/client'}
        updated = site_ports.rewrite_mold_annotation(data, profile, '192.0.2.1')
        self.assertEqual(updated['description'], 'https://[CCVM_IP]:28443/client/ and http://ccvm:18080/client')

    def test_existing_cockpit_config_reuses_the_saved_profile(self):
        hosts = {'ccvm': ['192.0.2.10'], 'cube': ['192.0.2.11'], 'scvm': []}
        cluster_type = 'ablestack-standalone'
        ports = {key: 13001 for key in site_ports.PORT_NAMES}
        profile = dict(version=1, cluster_type=cluster_type, hosts=hosts, ports=ports)
        args = argparse.Namespace(action='config', site_ports=None, **hosts)
        original = {'os_type': cluster_type, **{key + '_port': ':3001' for key in ports}}
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / 'pending.site-ports.json'
            with patch.object(site_ports, 'PENDING_PROFILE', pending), patch.object(
                site_ports, 'read_cluster', return_value=(cluster_type, hosts),
            ):
                self.assertFalse(site_ports.load_config_profile(original.copy(), args))
                pending.write_text(json.dumps(profile))
                for _ in range(2):
                    namespace = original.copy()
                    self.assertTrue(site_ports.load_config_profile(namespace, args))
                    self.assertEqual(namespace['wall_prometheus_port'], ':13001')
                self.assertEqual(json.loads(pending.read_text()), profile)
                pending.write_text('invalid JSON')
                untouched = original.copy()
                with self.assertRaises(json.JSONDecodeError):
                    site_ports.load_config_profile(untouched, args)
                self.assertEqual(untouched, original)
                args.action = 'update'
                self.assertFalse(site_ports.load_config_profile(untouched, args))

    def test_prepare_publishes_a_private_profile_and_capture_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / 'pending.site-ports.json'
            profile = {'ports': {'wall_prometheus': 13001}}
            with patch.object(site_ports, 'PENDING_PROFILE', pending), patch.object(site_ports, 'capture', return_value=profile):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(site_ports.main(['capture']), 0)
                self.assertEqual(json.loads(output.getvalue()), profile)
                self.assertFalse(pending.exists())
                pending.write_text('previous successful profile')
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(site_ports.main(['prepare']), 0)
            self.assertEqual(output.getvalue().strip(), str(pending))
            self.assertEqual(json.loads(pending.read_text()), profile)
            self.assertEqual(stat.S_IMODE(pending.stat().st_mode), 0o600)
            self.assertEqual(list(Path(tmp).iterdir()), [pending])

    def test_prepare_preserves_previous_profile_when_capture_or_publish_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / 'pending.site-ports.json'
            with patch.object(site_ports, 'PENDING_PROFILE', pending), redirect_stderr(io.StringIO()):
                with patch.object(site_ports, 'capture', side_effect=site_ports.PortError('listener mismatch')):
                    self.assertEqual(site_ports.main(['prepare']), 1)
                    self.assertFalse(pending.exists())
                    pending.write_text('previous successful profile')
                    self.assertEqual(site_ports.main(['prepare']), 1)
                with patch.object(site_ports, 'capture', return_value={'version': 1}), patch.object(
                    Path, 'replace', side_effect=PermissionError,
                ):
                    self.assertEqual(site_ports.main(['prepare']), 1)
            self.assertEqual(pending.read_text(), 'previous successful profile')
            self.assertEqual(list(Path(tmp).iterdir()), [pending])

    def test_filesystem_profile_accepts_the_scvm_management_host_from_the_wizard(self):
        cluster = {'type': 'ablestack-hci-filesystem', 'ccvm': {'ip': '192.0.2.10'},
                   'hosts': [{'ablecube': '192.0.2.11', 'scvmMngt': '192.0.2.12', 'scvm': '192.0.2.13'}]}
        with tempfile.TemporaryDirectory() as tmp:
            cluster_file = Path(tmp) / 'cluster.json'
            cluster_file.write_text(json.dumps({'clusterConfig': cluster}))
            with patch.object(site_ports, 'CLUSTER', cluster_file):
                cluster_type, hosts = site_ports.read_cluster()
        self.assertEqual(hosts['scvm'], ['192.0.2.12'])
        ports = {key: 1234 for key in site_ports.PORT_NAMES}
        profile = dict(version=1, cluster_type=cluster_type, hosts=hosts, ports=ports)
        self.assertNotIn('glue_prometheus_port', site_ports.validate(profile, cluster_type, hosts))

    def test_consumer_applies_all_ports_and_rejects_another_site_before_changes(self):
        hosts = {'ccvm': ['192.0.2.10'], 'cube': ['192.0.2.11'], 'scvm': []}
        cluster_type = 'ablestack-standalone'
        ports = {key: number for number, key in enumerate(sorted(site_ports.PORT_NAMES), 12000)}
        profile = dict(version=1, cluster_type=cluster_type, hosts=hosts, ports=ports)
        namespace = {'os_type': cluster_type, **{key + '_port': ':1234' for key in ports}}
        args = argparse.Namespace(action='config', **hosts)
        with tempfile.TemporaryDirectory() as tmp, patch.object(site_ports, 'read_cluster', return_value=(cluster_type, hosts)):
            path = Path(tmp) / 'test.site-ports.json'
            path.write_text(json.dumps(profile))
            args.cube = ['192.0.2.12']
            original = namespace.copy()
            with self.assertRaisesRegex(site_ports.PortError, 'deployed cluster hosts'):
                site_ports.apply_profile(namespace, path, args)
            self.assertEqual(namespace, original)
            args.cube = hosts['cube']
            site_ports.apply_profile(namespace, path, args)
            self.assertEqual(namespace['wall_grafana_port'], ':' + str(ports['wall_grafana']))
            self.assertEqual(namespace['node_exporter_port'], ':' + str(ports['node_exporter']))

    def test_target_health_is_distinct_from_tcp_probe_success(self):
        hosts = {'ccvm': ['192.0.2.10'], 'cube': ['192.0.2.11'], 'scvm': []}
        ports = {'node_exporter': 13003, 'process_exporter': 13004, 'blackbox_exporter': 13005}
        numbers = {**ports, 'libvirt_exporter': 13002, 'ipmi_exporter': 13006, 'license_exporter': 13007}
        jobs, active = {}, []

        def add_job(job, addresses, label):
            jobs[job] = {'static_configs': [{'targets': addresses}]}
            for address in addresses:
                endpoint = '192.0.2.10:13005' if job == 'blackbox-tcp' else address
                active.append({'scrapePool': job, 'discoveredLabels': {'__address__': address},
                               'labels': {label: address}, 'health': 'up', 'scrapeUrl': 'http://' + endpoint})

        for job, (role, service) in site_ports.DIRECT_JOBS.items():
            if hosts[role]:
                add_job(job, [hosts[role][0] + ':' + str(numbers[service])], 'instance')
        cockpit, mold = '192.0.2.11:9090', '192.0.2.10:18443'
        add_job('blackbox-tcp', [cockpit, mold], 'pingip')
        jobs['blackbox-tcp']['relabel_configs'] = [{'target_label': '__address__', 'replacement': '192.0.2.10:13005'}]
        probes = [{'metric': {'pingip': address}, 'value': [0, value]} for address, value in ((mold, '1'), (cockpit, '0'))]
        with self.assertRaisesRegex(site_ports.PortError, 'TCP probe did not succeed'):
            site_ports.scrape_ports(jobs, active, probes, hosts, dict(ports), {18443})
        probes[1]['value'][1] = '1'
        site_ports.scrape_ports(jobs, active, probes, hosts, ports, {18443})
        self.assertEqual(ports['cube_service'], 9090)
        self.assertEqual(ports['mold_service'], 18443)
        second_cube = '192.0.2.12'
        hosts['cube'].append(second_cube)
        for job, (role, service) in site_ports.DIRECT_JOBS.items():
            if role == 'cube':
                addresses = jobs[job]['static_configs'][0]['targets']
                add_job(job, [*addresses, second_cube + ':' + str(numbers[service])], 'instance')
        second_cockpit = second_cube + ':9090'
        add_job('blackbox-tcp', [cockpit, second_cockpit, mold], 'pingip')
        jobs['blackbox-tcp']['relabel_configs'] = [{'target_label': '__address__', 'replacement': '192.0.2.10:13005'}]
        probes.append({'metric': {'pingip': second_cockpit}, 'value': [0, '1']})
        libvirt = [row for row in active if row['scrapePool'] == 'libvirt']
        libvirt[-1]['health'] = 'down'
        evidence = site_ports.scrape_ports(jobs, active, probes, hosts, ports, {18443})
        self.assertIn('down', [row.get('health') for row in evidence if row['job'] == 'libvirt'])
        for row in libvirt:
            row['health'] = 'down'
        with self.assertRaisesRegex(site_ports.PortError, 'no target confirms'):
            site_ports.scrape_ports(jobs, active, probes, hosts, ports, {18443})

    def test_different_ports_for_the_same_service_are_rejected(self):
        with self.assertRaisesRegex(site_ports.PortError, 'multiple ports'):
            site_ports.add_port({'node_exporter': 3003}, 'node_exporter', 13003)
