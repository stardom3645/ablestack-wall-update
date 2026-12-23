"""Read deployed Diplo endpoints and hand verified ports to config_wall.py."""

import argparse
import collections
import configparser
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


WALL = Path('/usr/share/ablestack/ablestack-wall')
PENDING_PROFILE = WALL / 'properties' / 'pending.site-ports.json'
RELEASE_MARKER = WALL / 'properties' / 'wall-release'
CLUSTER = Path('/etc/cluster.json')
INITIAL_ADMIN = {'diplo': 'admin', 'europa': 'ablestack'}
MOLD_CONFIG = Path('usr/share/cloudstack-management/webapp/config.json')
MOLD_RELEASE_VERSION = re.compile(
    r'v[0-9]+\.[0-9]+\.[0-9]+-(Diplo|Europa)-[0-9]{8}(?:-(?:ALPHA|BETA|RC)[0-9]+)?',
    re.IGNORECASE,
)
PORT_NAMES = frozenset('''wall_prometheus libvirt_exporter node_exporter process_exporter
    blackbox_exporter ipmi_exporter license_exporter cube_service mold_service mold_db
    wall_grafana netdive_analyzer wall_loki'''.split())
DATASOURCE_PORTS = {
    'Wall': 'wall_prometheus', 'Loki': 'wall_loki', 'Mold': 'mold_db',
    'Glue': 'glue_prometheus', 'yesoreyeram-infinity-datasource': 'wall_grafana',
}
NETDIVE_NAMES = ('netdive', 'skydive', '넷다이브')
DIRECT_JOBS = {
    'libvirt': ('cube', 'libvirt_exporter'),
    'cube': ('cube', 'node_exporter'),
    'ipmi': ('cube', 'ipmi_exporter'),
    'host-license': ('cube', 'license_exporter'),
    'cube-process-exporter': ('cube', 'process_exporter'),
    'ccvm': ('ccvm', 'node_exporter'),
    'ccvm-process-exporter': ('ccvm', 'process_exporter'),
    'scvm': ('scvm', 'node_exporter'),
    'scvm-process-exporter': ('scvm', 'process_exporter'),
}


class PortError(ValueError):
    pass


class ReleaseNotFound(PortError):
    pass


def require(condition, message):
    if not condition:
        raise PortError(message)


def read_site_release(path=Path('/etc/os-release')):
    root = path.parent.parent
    try:
        config = json.loads((root / MOLD_CONFIG).read_text(encoding='utf-8'))
    except FileNotFoundError:
        config = {}
    except (json.JSONDecodeError, UnicodeError):
        raise PortError('Invalid Mold webapp config.json') from None
    require(isinstance(config, dict), 'Invalid Mold webapp config.json')
    version = config.get('buildVersion')
    match = MOLD_RELEASE_VERSION.fullmatch(version.strip()) if isinstance(version, str) else None
    mold_release = match.group(1).lower() if match else None

    try:
        os_release = path.read_text()
    except FileNotFoundError:
        os_release = ''
    values = dict(re.findall(r'^([A-Z_]+)=(.*)$', os_release, re.MULTILINE))
    names = ' '.join(values.get(key, '') for key in ('NAME', 'PRETTY_NAME', 'VERSION_CODENAME', 'VERSION')).lower()
    releases = {release for release in INITIAL_ADMIN if re.search(r'\b' + release + r'\b', names)}
    marker = root / RELEASE_MARKER.relative_to('/')
    if marker.is_file():
        release = marker.read_text().strip().lower()
        require(release in INITIAL_ADMIN, 'Invalid configured Wall release')
        releases.add(release)
    if mold_release:
        require(not releases or releases == {mold_release}, 'Mold buildVersion conflicts with the deployed CCVM release')
        return mold_release
    if not releases:
        raise ReleaseNotFound('Cannot identify a single deployed Wall release')
    require(len(releases) == 1, 'Conflicting deployed CCVM release indicators')
    return releases.pop()


def port(value):
    require(re.fullmatch(r'[0-9]{1,5}', str(value)) is not None and 0 < int(value) < 65536,
            'Expected an explicit TCP port between 1 and 65535')
    return int(value)


def address_port(address):
    if ':' not in address:
        raise PortError('Expected an explicit port in a listener or target address')
    return port(address.rsplit(':', 1)[1])


def target_host(address):
    return address.rsplit(':', 1)[0].strip('[]')


def serves_target(row, address):
    url = urlsplit(row['scrapeUrl'])
    actual_port = url.port or {'http': 80, 'https': 443}.get(url.scheme)
    return url.hostname == target_host(address).lower() and actual_port == address_port(address)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=10, stderr=subprocess.DEVNULL)


def option(argv, name):
    selected = None
    for index, arg in enumerate(argv):
        key, equals, value = arg.partition('=')
        if key.lstrip('-') == name:
            selected = value if equals else argv[index + 1]
    return selected


def properties(path):
    return dict(re.findall(r'^\s*([\w.]+)\s*=\s*([^\s#;]+)', path.read_text(), re.MULTILINE))


def ini(path):
    reader = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#', ';'), strict=False)
    reader.read_string(path.read_text())
    return reader


def grafana_setting(config, arguments, environ, section, key, default=None):
    flags = (f'cfg:{section}.{key}=', f'cfg:default.{section}.{key}=')
    for argument in reversed(arguments):
        if argument.startswith(flags):
            return argument.split('=', 1)[1], argument.split('=', 1)[0]
    env_key = f'GF_{section.upper()}_{key.upper()}'
    prefix = env_key.encode() + b'='
    env_value = next((entry[len(prefix):].decode() for entry in environ if entry.startswith(prefix)), None)
    if env_value is not None:
        return env_value, env_key
    return config.get(section, key, fallback=default), f'[{section}].{key}'


class ListenerCheck:
    def __init__(self):
        self.listeners = collections.defaultdict(set)
        self.services = {}
        self.evidence = {}
        for line in output('ss', '-H', '-ltnp').splitlines():
            fields = line.split(maxsplit=5)
            if len(fields) == 6:
                for pid in re.findall(r'\bpid=(\d+)', fields[5]):
                    self.listeners[int(pid)].add(address_port(fields[3]))

    def service(self, unit):
        requested = ('MainPID', 'ActiveState', 'FragmentPath', 'DropInPaths', 'NeedDaemonReload')
        if unit not in self.services:
            state = dict(line.split('=', 1) for line in output(
                'systemctl', 'show', unit, *('--property=' + item for item in requested),
            ).splitlines())
            pid = int(state['MainPID'])
            require(state['ActiveState'] == 'active' and pid > 0, unit + ' has no active main process')
            require(state['NeedDaemonReload'] == 'no', unit + ' has unit files pending daemon-reload')
            process = Path('/proc') / str(pid)
            argv = (process / 'cmdline').read_bytes().decode().rstrip('\0').split('\0')
            self.services[unit] = (pid, argv, [state['FragmentPath'], *state['DropInPaths'].split()])
        return self.services[unit]

    def config(self, unit, flag):
        _, argv, _ = self.service(unit)
        path = option(argv, flag)
        require(path and Path(path).is_absolute(), unit + ' has no explicit absolute ' + flag + ' path')
        return Path(path)

    def verify(self, key, unit, value, field, source=None):
        pid, _, paths = self.service(unit)
        number = port(value)
        require(number in self.listeners[pid], unit + ': configured port does not match its TCP listener (' + field + ')')
        self.evidence[key] = {'port': number, 'unit': unit, 'unit_files': paths, 'setting': field}
        if source:
            self.evidence[key]['file'] = str(source)
        return number

    def web(self, unit, key):
        _, argv, _ = self.service(unit)
        setting = 'web.listen-address'
        address = option(argv, setting)
        require(address, unit + ' has no explicit ' + setting)
        return self.verify(key, unit, address_port(address), setting)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(origin, path, read_json=True):
    try:
        with build_opener(ProxyHandler({}), NoRedirects()).open(origin + path, timeout=6) as response:
            return json.load(response)['data'] if read_json else response.status
    except (OSError, URLError, ValueError, KeyError):
        raise PortError('Read-only HTTP check failed for ' + path.split('?')[0]) from None


def read_cluster():
    cluster = json.loads(CLUSTER.read_text())['clusterConfig']
    cluster_type = cluster['type']
    require(cluster_type in {'ablestack-hci', 'ablestack-standalone', 'ablestack-hci-filesystem'},
            'Unsupported Diplo cluster type')
    hosts = {
        'ccvm': [cluster['ccvm']['ip']],
        'cube': [host['ablecube'] for host in cluster['hosts']],
        'scvm': [host['scvmMngt'] for host in cluster['hosts']] if cluster_type != 'ablestack-standalone' else [],
    }
    for role, addresses in hosts.items():
        require(len(addresses) == len(set(addresses)) and all(addresses), 'Invalid cluster hosts for ' + role)
    require(hosts['cube'] and (cluster_type == 'ablestack-standalone' or hosts['scvm']), 'Cluster is missing required hosts')
    return cluster_type, hosts


def add_port(ports, key, number):
    require(ports.setdefault(key, number) == number,
            key + ' uses multiple ports or differs from the local listener. Existing config_wall.py requires one port per service.')


def scrape_ports(jobs, active, probes, hosts, ports, mold_ports):
    active = {(row['scrapePool'], row['discoveredLabels'].get('__address__')): row for row in active}
    evidence = []

    def configured(job, address, label):
        row = active.get((job, address))
        require(row, job + ': configured target is missing from the active scrape configuration')
        require(row['labels'].get(label) == address, job + ': target label differs from the value config_wall.py can generate')
        return row

    def targets(job):
        return jobs[job]['static_configs'][0]['targets']

    direct_addresses = set()
    for job, (role, key) in DIRECT_JOBS.items():
        if not hosts[role] or (job == 'host-license' and job not in jobs):
            continue
        addresses = targets(job)
        require(collections.Counter(map(target_host, addresses)) == collections.Counter(hosts[role]),
                job + ': product scrape hosts do not match cluster hosts')
        healthy = False
        for address in addresses:
            row = configured(job, address, 'instance')
            require(serves_target(row, address), job + ': loaded scrape endpoint differs from the saved target')
            add_port(ports, key, address_port(address))
            direct_addresses.add(address)
            healthy |= row['health'] == 'up'
            evidence.append({'job': job, 'target': address, 'instance': row['labels']['instance'], 'health': row['health']})
        require(healthy, job + ': no target confirms the configured exporter port')

    tcp_job = 'blackbox-tcp'
    tcp_targets = targets(tcp_job)
    relabel = [rule for rule in jobs[tcp_job]['relabel_configs'] if rule.get('target_label') == '__address__']
    require(len(relabel) == 1, 'blackbox-tcp has no unique exporter endpoint')
    exporter = relabel[0]['replacement']
    require(target_host(exporter) in hosts['ccvm'] and address_port(exporter) == ports['blackbox_exporter'],
            'blackbox-tcp exporter endpoint differs from the CCVM listener')
    successes = {row['metric'].get('pingip') for row in probes if row['value'][1] == '1'}

    def verify_probe(address):
        row = configured(tcp_job, address, 'pingip')
        require(row['health'] == 'up', 'blackbox-tcp: exporter scrape is unhealthy')
        require(serves_target(row, exporter), 'blackbox-tcp: loaded exporter differs from the saved endpoint')
        require(address in successes, 'blackbox-tcp: configured TCP probe did not succeed')
        evidence.append({'job': tcp_job, 'target': address, 'pingip': row['labels']['pingip']})

    for host in hosts['cube']:
        cockpit = [address for address in tcp_targets if target_host(address) == host and address not in direct_addresses]
        require(len(cockpit) == 1, 'Cube Cockpit port is ambiguous in blackbox-tcp')
        verify_probe(cockpit[0])
        add_port(ports, 'cube_service', address_port(cockpit[0]))

    mold = [address for address in tcp_targets if target_host(address) in hosts['ccvm'] and address_port(address) in mold_ports]
    require(len(mold) == 1, 'Mold service port is ambiguous in blackbox-tcp')
    verify_probe(mold[0])
    ports['mold_service'] = address_port(mold[0])
    return evidence


def capture():
    import yaml

    def read_yaml(path):
        try:
            return yaml.safe_load(path.read_text())
        except yaml.YAMLError:
            raise PortError('Cannot parse deployed YAML: ' + str(path)) from None

    cluster_type, hosts = read_cluster()
    live = ListenerCheck()
    grafana = 'grafana-server.service'
    grafana_config = live.config(grafana, 'config')
    pid, argv, _ = live.service(grafana)
    grafana_ini = ini(grafana_config)
    environ = (Path('/proc') / str(pid) / 'environ').read_bytes().split(b'\0')
    grafana_port, listener_setting = grafana_setting(grafana_ini, argv, environ, 'server', 'http_port')
    grafana_protocol, _ = grafana_setting(grafana_ini, argv, environ, 'server', 'protocol', 'http')
    protocols = {'wall_grafana': grafana_protocol.lower()}
    disable_admin, _ = grafana_setting(grafana_ini, argv, environ, 'security', 'disable_initial_admin_creation', 'false')
    require(disable_admin.lower() in {'true', 'false'}, 'Cannot verify Grafana initial administrator policy')
    db_type, _ = grafana_setting(grafana_ini, argv, environ, 'database', 'type', 'sqlite3')
    require(db_type == 'sqlite3', 'The verified product seed flow requires Grafana SQLite')
    data_path, _ = grafana_setting(grafana_ini, argv, environ, 'paths', 'data', 'data')
    db_path, _ = grafana_setting(grafana_ini, argv, environ, 'database', 'path', 'grafana.db')
    home = (Path('/proc') / str(pid) / 'cwd').resolve()
    cert_file, _ = grafana_setting(grafana_ini, argv, environ, 'server', 'cert_file')
    db = (home / data_path / db_path).resolve()
    require(db == (WALL / 'grafana/data/grafana.db').resolve(),
            'Grafana is using a SQLite path outside the verified product layout')

    ports = {'wall_grafana': live.verify('wall_grafana', grafana, grafana_port, listener_setting, grafana_config)}
    for unit, key in (
        ('prometheus', 'wall_prometheus'), ('node-exporter', 'node_exporter'),
        ('process-exporter', 'process_exporter'), ('blackbox-exporter', 'blackbox_exporter'),
    ):
        ports[key] = live.web(unit + '.service', key)

    for unit, key in (('loki', 'wall_loki'), ('promtail', 'promtail')):
        unit += '.service'
        path = live.config(unit, 'config.file')
        field = 'http_listen_port'
        server = read_yaml(path)['server']
        number = live.verify(key, unit, server[field], 'server.' + field, path)
        if key == 'wall_loki':
            ports[key] = number
            protocols[key] = 'https' if server.get('http_tls_config') else 'http'

    unit = 'netdive-analyzer.service'
    path = live.config(unit, 'conf')
    ports['netdive_analyzer'] = live.verify('netdive_analyzer', unit, address_port(
        read_yaml(path)['analyzer']['listen']), 'analyzer.listen', path)

    path = Path('/etc/cloudstack/management/server.properties')
    mold_config = properties(path)
    mold_ports = set()
    for scheme in ('http', 'https'):
        field = scheme + '.port'
        if mold_config.get(scheme + '.enable', '').lower() == 'false':
            continue
        if field in mold_config and mold_config[field] != '0':
            mold_ports.add(live.verify(field, 'mold.service', mold_config[field], field, path))
    path = Path('/etc/my.cnf.d/ablestack.cnf')
    if path.is_file():
        with path.open() as config:
            mysql = configparser.ConfigParser(interpolation=None, allow_no_value=True, strict=False)
            mysql.read_file(config)
        mysql_port = mysql['mysqld']['port']
    else:
        path = Path('/etc/my.cnf')
        _, argv, _ = live.service('mysqld.service')
        defaults_file = option(argv, 'defaults-file')
        if defaults_file:
            path = Path(defaults_file)
        defaults = subprocess.check_output(['my_print_defaults', '--defaults-file=' + str(path), 'mysqld'],
                                           text=True, timeout=6).splitlines()
        mysql_port = option(argv, 'port') or option(defaults, 'port') or '3306'
    ports['mold_db'] = live.verify('mold_db', 'mysqld.service', mysql_port, '[mysqld].port', path)

    prom = 'prometheus.service'
    scrape_path = live.config(prom, 'config.file')
    _, argv, _ = live.service(prom)
    web_config = option(argv, 'web.config.file')
    tls = web_config and read_yaml(Path(web_config)).get('tls_server_config')
    protocols['wall_prometheus'] = 'https' if tls else 'http'
    origin = protocols['wall_prometheus'] + '://127.0.0.1:' + str(ports['wall_prometheus'])
    # Respect the configured route prefix without exposing web configuration or credentials.
    prefix = option(argv, 'web.route-prefix')
    if prefix is None:
        prefix = urlsplit(option(argv, 'web.external-url') or '').path
    origin += '/' + prefix.strip('/') if prefix.strip('/') else ''
    jobs = {job['job_name']: job for job in read_yaml(scrape_path)['scrape_configs']}
    scrape_hosts = hosts if cluster_type == 'ablestack-hci' else dict(hosts, scvm=[])
    evidence = scrape_ports(jobs, get(origin, '/api/v1/targets?state=active')['activeTargets'], get(
        origin, '/api/v1/query?' + urlencode({'query': 'probe_success{job="blackbox-tcp"}'}),
    )['result'], scrape_hosts, ports, mold_ports)
    endpoints = capture_grafana_endpoints(db, ports, cluster_type, live.evidence)

    profile = {'version': 1, 'cluster_type': cluster_type, 'hosts': hosts, 'ports': ports,
               'listeners': live.evidence, 'scrape_file': str(scrape_path), 'targets': evidence, 'protocols': protocols,
               'grafana_endpoints': endpoints, 'grafana_disable_initial_admin_creation': disable_admin.lower() == 'true',
               'mold_web_ports': {scheme: live.evidence[scheme + '.port']['port']
                                  for scheme in ('http', 'https') if scheme + '.port' in live.evidence},
               'mold_scheme': 'https' if ports['mold_service'] == live.evidence.get('https.port', {}).get('port') else 'http'}
    if protocols['wall_grafana'] == 'https' and cert_file:
        profile['grafana_cert_file'] = str(home / cert_file)
    validate(profile, cluster_type, hosts)
    return profile


def endpoint_url(value, number, *, mysql=False):
    parsed = urlsplit('//' + value if mysql else value)
    require(parsed.hostname and not (parsed.username or parsed.password) and not parsed.query and not parsed.fragment
            and (mysql or parsed.scheme in {'http', 'https'}), 'Unsupported or credential-bearing Grafana endpoint')
    host = f'[{parsed.hostname}]' if ':' in parsed.hostname else parsed.hostname
    parsed = parsed._replace(netloc=f'{host}:{number}')
    return parsed.geturl()[2:] if mysql else parsed.geturl()


def is_netdive_link(value):
    return any(name in str(value.get('title', '')).lower() for name in NETDIVE_NAMES) and isinstance(value.get('url'), str)


def capture_grafana_endpoints(db, ports, cluster_type, evidence):
    sources, links = {}, set()
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as connection:
        for org, name, url in connection.execute('SELECT org_id, name, url FROM data_source WHERE url IS NOT NULL'):
            if not url or name not in DATASOURCE_PORTS or (name == 'Glue' and cluster_type != 'ablestack-hci'):
                continue
            if name == 'Glue' and org == 1:
                glue = urlsplit(url)
                ports['glue_prometheus'] = port(glue.port)
                endpoint_url(url, glue.port)
                require(get(url.rstrip('/'), '/-/ready', read_json=False) == 200, 'Glue listener is not ready')
                evidence['glue_prometheus'] = {'file': str(db), 'setting': 'org 1 Glue datasource URL',
                                               'port': glue.port, 'host': glue.hostname}
            sources.setdefault(str(org), {})[name] = url
        if cluster_type == 'ablestack-hci':
            require('glue_prometheus' in ports, 'Grafana org 1 has no configured Glue datasource')
        for org_sources in sources.values():
            for name, url in org_sources.items():
                org_sources[name] = endpoint_url(url, ports[DATASOURCE_PORTS[name]], mysql=name == 'Mold')
        for (raw,) in connection.execute('SELECT data FROM dashboard WHERE org_id=1 AND is_folder=0'):
            if not raw:
                continue
            for link in json.loads(raw).get('links', []):
                if is_netdive_link(link):
                    value = urlsplit(link['url'])
                    if value.scheme in {'http', 'https'} and value.port == ports['netdive_analyzer']:
                        url = value._replace(path='', query='', fragment='').geturl()
                        links.add(endpoint_url(url, ports['netdive_analyzer']))
    require(len(links) <= 1, 'Netdive dashboard links use multiple site origins')
    return {'datasources': sources, 'netdive': next(iter(links), None)}


def validate(profile, cluster_type, hosts):
    require(profile['version'] == 1 and profile['cluster_type'] == cluster_type, 'Port profile version or cluster type differs')
    require(all(sorted(profile['hosts'][role]) == sorted(hosts[role] or []) for role in ('cube', 'ccvm', 'scvm')),
            'Port profile hosts differ from config_wall.py inputs')
    expected = PORT_NAMES | ({'glue_prometheus'} if cluster_type == 'ablestack-hci' else set())
    required = expected - {'license_exporter'}
    require(required <= profile['ports'].keys() <= expected, 'Port profile has missing or unexpected service ports')
    ports = {key: port(value) for key, value in profile['ports'].items()}
    require(profile.get('mold_scheme', 'https') in {'http', 'https'}, 'Invalid Mold protocol in site profile')
    protocols = profile.get('protocols', {})
    require(isinstance(protocols, dict) and protocols.keys() <= {'wall_grafana', 'wall_prometheus', 'wall_loki'}
            and all(value in {'http', 'https'} for value in protocols.values()), 'Invalid Wall protocol in site profile')
    mold_web = profile.get('mold_web_ports', {})
    require(isinstance(mold_web, dict) and mold_web.keys() <= {'http', 'https'}, 'Invalid Mold web port map')
    for value in mold_web.values():
        port(value)
    endpoints = profile.get('grafana_endpoints', {})
    require(isinstance(endpoints, dict), 'Invalid Grafana endpoints in site profile')
    datasource_endpoints = endpoints.get('datasources', {})
    require(isinstance(datasource_endpoints, dict), 'Invalid datasource endpoint map in site profile')
    for org, sources in datasource_endpoints.items():
        require(org.isdecimal() and isinstance(sources, dict), 'Invalid Grafana organization in site profile')
        for name, value in sources.items():
            expected_port = ports.get(DATASOURCE_PORTS.get(name))
            require(expected_port is not None and isinstance(value, str), 'Invalid datasource in site profile')
            require(endpoint_url(value, expected_port, mysql=name == 'Mold') == value,
                    'Datasource URL does not match its verified port')
    netdive = endpoints.get('netdive')
    if netdive is not None:
        require(isinstance(netdive, str) and endpoint_url(netdive, ports['netdive_analyzer']) == netdive,
                'Netdive URL does not match its verified port')
    return {key + '_port': ':' + str(number) for key, number in ports.items()}


def apply_profile(namespace, profile_path, args):
    """Apply a captured profile to the existing config_wall.py port constants."""
    cluster_type, site_hosts = read_cluster()
    require(cluster_type == namespace['os_type'], 'Port profile consumer and deployed cluster types differ')
    if args.action != 'glueDsUpdate':
        require(all(sorted(getattr(args, role) or []) == sorted(addresses) for role, addresses in site_hosts.items()),
                'config_wall.py inputs differ from the deployed cluster hosts')
    profile = json.loads(Path(profile_path).read_text())
    common_release = namespace.get('wall_common_target_release')
    if common_release:
        require(profile.setdefault('target_release', common_release) == common_release,
                'Wall profile release differs from the installed common bundle')
        profile['retain_template_auth'] = True
    values = validate(profile, cluster_type, site_hosts)
    if 'target_release' in profile:
        require(profile['target_release'] == read_site_release(), 'Wall profile release differs from this CCVM')
    if args.action in {'config', 'checkSitePorts'} and profile.get('retain_template_auth') is not True:
        require(not profile.get('grafana_disable_initial_admin_creation'),
                'Grafana initial admin creation is disabled by the site configuration')
    require(values.keys() <= namespace.keys(), 'config_wall.py is missing port variables required by the profile')
    namespace.update(values)
    namespace['site_has_license_exporter'] = 'license_exporter' in profile['ports']
    return profile


def load_config_profile(namespace, args):
    """Use the saved CCVM profile when the existing Cockpit command runs config."""
    profile_path = args.site_ports
    if not profile_path and args.action in {'config', 'checkSitePorts', 'glueDsUpdate'}:
        try:
            PENDING_PROFILE.lstat()
        except FileNotFoundError:
            if args.action == 'checkSitePorts' or namespace.get('wall_common_target_release'):
                raise PortError('No saved site port profile: ' + str(PENDING_PROFILE)) from None
        else:
            profile_path = PENDING_PROFILE
    if profile_path:
        return apply_profile(namespace, profile_path, args)
    return None


def port_aliases(ports, aliases):
    return {str(base + offset): str(ports[service]) for base, service in aliases.items()
            if service in ports for offset in (0, 10000)}


def rewrite_grafana_model(value, ports, netdive, *, key=None, legacy=False):
    if isinstance(value, list):
        return [rewrite_grafana_model(item, ports, netdive, key=key, legacy=legacy) for item in value]
    if isinstance(value, dict):
        result = {k: rewrite_grafana_model(v, ports, netdive, key=k, legacy=legacy) for k, v in value.items()}
        if is_netdive_link(value):
            parsed = urlsplit(value['url'])
            if parsed.scheme in {'http', 'https'} and parsed.port in {8082, 18082, ports['netdive_analyzer']}:
                result['url'] = parsed._replace(scheme=netdive.scheme, netloc=netdive.netloc).geturl()
        if legacy and value.get('name') == 'cubeips':
            def cube_port(field):
                if isinstance(field, str):
                    return re.sub(r':(?:19090|9090)(?!\d)', ':' + str(ports['cube_service']), field)
                if isinstance(field, dict):
                    return {k: cube_port(v) for k, v in field.items()}
                if isinstance(field, list):
                    return [cube_port(item) for item in field]
                return field
            for field in {'definition', 'query', 'current', 'options'} & result.keys():
                result[field] = cube_port(result[field])
        return result
    if legacy and isinstance(value, str) and key in {'expr', 'definition', 'query'}:
        instance = port_aliases(ports, {3002: 'libvirt_exporter', 3003: 'node_exporter', 3004: 'process_exporter',
                                        3006: 'ipmi_exporter', 3007: 'license_exporter'})
        probe = {**instance, **port_aliases(ports, {8080: 'mold_service', 8443: 'mold_service',
                                                   3306: 'mold_db', 9090: 'cube_service'})}

        def selector(match):
            aliases = instance if match['label'] == 'instance' else probe
            text = re.sub(r':(\d{1,5})(?=$|[|)$.*?])', lambda suffix: ':' + aliases.get(suffix[1], suffix[1]),
                          match['value'])
            return match['prefix'] + text + '"'

        return re.sub(r'(?P<prefix>\b(?P<label>instance|pingip)\s*(?:=~|!~|!=|=)\s*")'
                      r'(?P<value>(?:\\.|[^"\\])*)"', selector, value)
    return value


def rewrite_mold_annotation(annotation, profile, ccvm):
    description = annotation.get('description') if isinstance(annotation, dict) else None
    if isinstance(description, str):
        hosts = '|'.join(re.escape(host) for host in ('[CCVM_IP]', 'ccvm', ccvm))
        web_ports = profile.get('mold_web_ports', {})

        def portal(match):
            scheme = match['scheme'] if match['scheme'] in web_ports else profile.get('mold_scheme', 'https')
            number = web_ports.get(scheme, profile['ports']['mold_service'])
            return f'{scheme}://{match["host"]}:{number}'

        annotation['description'] = re.sub(
            rf'(?P<scheme>https?)://(?P<host>{hosts}):(?:8080|18080|8443|18443)(?=/client(?:[/\s?#\)\]]|$))',
            portal, description,
        )
    return annotation


def initial_admin(db, release):
    require(release in INITIAL_ADMIN, 'Unsupported release for the Grafana initial administrator')
    login = INITIAL_ADMIN[release]
    row = db.execute('SELECT login FROM user WHERE id=1 AND is_admin=1 AND is_disabled=0 '
                     'AND COALESCE(is_service_account,0)=0').fetchone()
    require(row in {(name,) for name in INITIAL_ADMIN.values()}, 'Unrecognized Grafana initial administrator')
    require(not db.execute('SELECT 1 FROM user WHERE id<>1 AND lower(login)=?', (login,)).fetchone(),
            'Grafana target login is already assigned to another user')
    return login


def verify_ccvm_tls(profile, namespace):
    """Check the configured Grafana leaf against the Root CA installed by configTrustStore."""
    cert_file = profile.get('grafana_cert_file')
    ca_file = namespace.get('ROOT_CA_CERT_PATH')
    if not isinstance(cert_file, str) or not Path(cert_file).is_absolute() or not ca_file:
        return False
    try:
        subprocess.run(['openssl', 'verify', '-purpose', 'sslserver', '-verify_hostname', 'ccvm',
                        '-trusted', ca_file, '-untrusted', cert_file, cert_file],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def configure_grafana(namespace, args, profile, database=None):
    """Apply the saved URLs and adapt product queries after the existing initDB()."""
    ports = profile['ports']
    ccvm = args.ccvm[0]
    host = f'[{ccvm}]' if ':' in ccvm else ccvm
    endpoints = profile.get('grafana_endpoints', {})
    netdive = urlsplit(endpoints.get('netdive') or f'https://{host}:{ports["netdive_analyzer"]}')
    datasources = endpoints.get('datasources', {})
    protocols = profile.get('protocols', {})
    wall_origin = f'{protocols.get("wall_grafana", "https")}://ccvm:{ports["wall_grafana"]}'
    local_wall_hosts = {'ccvm', 'ccvm-mngt', 'localhost', '127.0.0.1', '::1', ccvm.lower()}
    wall_ports = {3000, 8081, 18081, ports['wall_grafana']}

    def wall_url(value, origin):
        if not isinstance(value, str):
            return value
        parsed = urlsplit(value)
        if (parsed.hostname in local_wall_hosts and parsed.scheme in {'http', 'https'}
                and parsed.port in wall_ports and not (parsed.username or parsed.password)):
            return parsed._replace(scheme=origin.scheme, netloc=origin.netloc).geturl()
        return value

    def infinity_url(org):
        name = 'yesoreyeram-infinity-datasource'
        saved = datasources.get(str(org), {}).get(name) or datasources.get('1', {}).get(name) or wall_origin
        return wall_url(saved, urlsplit(wall_origin))

    urls = {
        'Wall': f'{protocols.get("wall_prometheus", "http")}://localhost:{ports["wall_prometheus"]}',
        'Loki': f'{protocols.get("wall_loki", "http")}://localhost:{ports["wall_loki"]}',
        'Mold': f'localhost:{ports["mold_db"]}',
    }
    if 'glue_prometheus' in ports and not datasources.get('1', {}).get('Glue'):
        glue = namespace['findGluePrometheusIp']() or args.scvm[0]
        urls['Glue'] = endpoint_url(f'http://{glue}', ports['glue_prometheus'])
    adapt = namespace.get('adaptGrafanaPorts')
    with closing(sqlite3.connect(database or WALL / 'grafana/data/grafana.db')) as db, db:
        if 'target_release' in profile:
            login = initial_admin(db, profile['target_release'])
            db.execute('UPDATE user SET login=? WHERE id=1 AND login<>?', (login, login))
        for row_id, org, name in db.execute('SELECT id, org_id, name FROM data_source').fetchall():
            if name == 'yesoreyeram-infinity-datasource':
                url = infinity_url(org)
            else:
                url = datasources.get(str(org), {}).get(name) or datasources.get('1', {}).get(name) or urls.get(name)
            if url:
                db.execute('UPDATE data_source SET url=? WHERE id=? AND url IS NOT ?', (url, row_id, url))

        def update_json(table, column, select, transform):
            for row_id, raw in db.execute(select).fetchall():
                if not raw:
                    continue
                original = json.loads(raw)
                updated = transform(json.loads(raw))
                if original != updated:
                    encoded = json.dumps(updated, ensure_ascii=False, separators=(',', ':'))
                    db.execute(f'UPDATE {table} SET {column}=? WHERE id=?',
                               (encoded.encode() if isinstance(raw, bytes) else encoded, row_id))

        def product_model(data):
            value = adapt(data, ccvm) if adapt else data
            return rewrite_grafana_model(value, ports, netdive, legacy=adapt is None)

        for table, query in (
            ('dashboard', 'SELECT id, data FROM dashboard WHERE org_id=1 AND is_folder=0'),
            ('dashboard_version', 'SELECT v.id, v.data FROM dashboard_version v JOIN dashboard d '
                                  'ON d.id=v.dashboard_id WHERE d.org_id=1 AND d.is_folder=0'),
            ('alert_rule', 'SELECT id, data FROM alert_rule WHERE org_id=1'),
        ):
            update_json(table, 'data', query, product_model)
        update_json('alert_rule', 'annotations', 'SELECT id, annotations FROM alert_rule WHERE org_id=1',
                    lambda data: rewrite_mold_annotation(data, profile, ccvm))

        origin = urlsplit(infinity_url(1))
        tls_verified = origin.scheme == 'https' and origin.hostname == 'ccvm' and verify_ccvm_tls(profile, namespace)

        def link_settings(data, key, skip_key):
            value = data.get(key)
            if key in data:
                data[key] = [wall_url(item, origin) for item in value] if isinstance(value, list) else wall_url(value, origin)
                links = data[key] if isinstance(data[key], list) else [data[key]]
                if tls_verified and links and all(isinstance(link, str) and
                                                  urlsplit(link)[:2] == origin[:2] for link in links):
                    data[skip_key] = False
            return data

        update_json('data_source', 'json_data', "SELECT id, json_data FROM data_source WHERE org_id=1 AND "
                    "name='yesoreyeram-infinity-datasource'", lambda data: link_settings(data, 'allowedHosts', 'tlsSkipVerify'))
        update_json('plugin_setting', 'json_data', "SELECT id, json_data FROM plugin_setting WHERE org_id=1 AND "
                    "plugin_id='mahendrapaipuri-dashboardreporter-app'", lambda data: link_settings(data, 'appUrl', 'skipTlsCheck'))
    namespace['configGlueDsCron']()


def refresh_glue(namespace, profile):
    if 'glue_prometheus' not in profile['ports']:
        return
    host = namespace['findGluePrometheusIp']()
    if not host:
        return
    authority = f'[{host}]' if ':' in host else host
    with closing(sqlite3.connect(WALL / 'grafana/data/grafana.db')) as db, db:
        for row_id, value in db.execute("SELECT id, url FROM data_source WHERE name='Glue'"):
            parsed = urlsplit(value)
            secure = parsed.scheme in {'http', 'https'} and not (parsed.username or parsed.password)
            require(secure, 'Unsupported Glue datasource URL')
            target = parsed._replace(netloc=f'{authority}:{profile["ports"]["glue_prometheus"]}').geturl()
            db.execute('UPDATE data_source SET url=? WHERE id=? AND url IS NOT ?', (target, row_id, target))


def restart_log_collection(namespace, args):
    command = [str(WALL / 'python/config_loki.py'), 'update', '--ccvm', args.ccvm, '--cube', args.cube]
    if namespace['os_type'] == 'ablestack-hci':
        command.extend(['--scvm', args.scvm])
    result = json.loads(namespace['sh'].python3(*command))
    require(str(result.get('code')) == '200', 'Existing Loki and Promtail services could not be restarted')


def write_pending_profile(profile, destination):
    """Publish a complete profile in the existing Wall properties directory."""
    temporary = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=destination.parent,
                                            prefix='.pending-', suffix='.site-ports.json', delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            os.fchmod(temporary.fileno(), 0o600)
            json.dump(profile, temporary, indent=2, sort_keys=True)
            temporary.write('\n')
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(destination)
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


@contextmanager
def update_lock(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PortError('Another Wall update or port preparation is running') from None
        yield
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['capture', 'prepare'],
                        help='capture prints verified JSON; prepare saves the verified pending profile')
    args = parser.parse_args(argv)
    try:
        if args.action == 'prepare':
            with update_lock(PENDING_PROFILE.parent):
                profile = capture()
                if PENDING_PROFILE.is_file():
                    try:
                        previous = json.loads(PENDING_PROFILE.read_text())
                    except json.JSONDecodeError:
                        previous = {}
                    if 'target_release' in previous or 'retain_template_auth' in previous:
                        validate(previous, profile['cluster_type'], profile['hosts'])
                        if 'target_release' in previous:
                            require(previous['target_release'] == read_site_release(), 'Wall profile release differs from this CCVM')
                        profile.update({key: previous[key] for key in ('target_release', 'retain_template_auth') if key in previous})
                write_pending_profile(profile, PENDING_PROFILE)
            print(PENDING_PROFILE)
        else:
            print(json.dumps(capture(), indent=2, sort_keys=True))
    except (OSError, ValueError, KeyError, IndexError, TypeError, configparser.Error,
            sqlite3.Error, subprocess.SubprocessError) as error:
        detail = str(error) if isinstance(error, PortError) else type(error).__name__
        print('Wall port preflight failed: ' + detail, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
