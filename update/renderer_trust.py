"""Manage trust for the local Image Renderer without changing Wall TLS files."""

import hashlib
import ipaddress
import json
import os
import pwd
import re
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

import site_ports
from policy import GRAFANA, PLUGIN_DIR
from source_io import fail


PEM_CERT = re.compile(rb'-----BEGIN CERTIFICATE-----\s+.*?-----END CERTIFICATE-----', re.S)


def certificate(path):
    match = PEM_CERT.search(path.read_bytes())
    if match is None:
        fail(f'No public certificate found in {path}')
    return match.group() + b'\n'


def fingerprint(pem):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem.decode('ascii'))).hexdigest()


def verifies(leaf, trust, host, *, self_signed=False):
    try:
        ipaddress.ip_address(host)
    except ValueError:
        name_option = '-verify_hostname'
    else:
        name_option = '-verify_ip'
    command = ['openssl', 'verify', '-purpose', 'sslserver', name_option, host]
    if self_signed:
        command.append('-check_ss_sig')
    trusted_pem = None
    if trust is not None:
        trusted_pem = certificate(trust)
        command.extend(['-trusted', '/dev/stdin'])
    return subprocess.run([*command, '-untrusted', str(leaf), str(leaf)],
                          input=trusted_pem, capture_output=True, timeout=10).returncode == 0


def trust_certificate(leaf, ca, host):
    if ca.is_file() and verifies(leaf, ca, host):
        return certificate(ca), 'C'
    # A legacy self-signed leaf is trusted as a peer, never as a CA.
    if verifies(leaf, leaf, host, self_signed=True):
        return certificate(leaf), 'P'
    if verifies(leaf, None, host):
        return None
    fail('Wall certificate does not verify for the local Image Renderer with the site Root CA or system trust')


class RendererTrust:
    def __init__(self, account, home, database, certutil, leaf, ca, host):
        self.account = account
        self.home = home
        self.database = database
        self.certutil = certutil
        self.leaf = leaf
        self.ca = ca
        self.host = host
        self.change = None

    def run(self, *args, payload=None):
        return self.run_as_renderer(self.certutil, '-d', f'sql:{self.database}', *args, payload=payload)

    def run_as_renderer(self, *command, payload=None):
        account = self.account
        return subprocess.run(command, input=payload, capture_output=True, check=True, timeout=15,
                              user=account.pw_uid, group=account.pw_gid,
                              extra_groups=os.getgrouplist(account.pw_name, account.pw_gid),
                              env={'HOME': str(self.home), 'LC_ALL': 'C', 'PATH': os.defpath})

    def entries(self):
        result = {}
        for line in self.run('-L').stdout.decode().splitlines():
            fields = line.strip().rsplit(None, 1)
            if len(fields) == 2 and re.fullmatch(r'[A-Za-z]*,[A-Za-z]*,[A-Za-z]*', fields[1]):
                result[fields[0]] = fields[1]
        return result

    def entry_fingerprint(self, nickname):
        return fingerprint(self.run('-L', '-n', nickname, '-a').stdout)

    def install(self, backup):
        selected = trust_certificate(self.leaf, self.ca, self.host)
        if selected is None:
            return
        pem, required = selected
        digest = fingerprint(pem)
        if not (self.database / 'cert9.db').exists():
            self.run_as_renderer('mkdir', '-p', '-m', '0700', str(self.database))
            self.run('-N', '--empty-password')
        entries = self.entries()
        nickname = 'ABLESTACK Wall ' + digest
        matching = [name for name in entries if self.entry_fingerprint(name) == digest]
        if any(required in entries[name].split(',')[0] for name in matching):
            return
        if any('p' in entries[name].split(',')[0] for name in matching):
            fail('The Image Renderer trust store explicitly distrusts the Wall certificate')
        if nickname in entries and nickname not in matching:
            fail('The Image Renderer trust store already uses the Wall certificate nickname')
        if matching:
            nickname = matching[0]
        previous = entries.get(nickname)
        trust = required + ',,'
        if previous is not None:
            ssl_flags, email_flags, signing_flags = previous.split(',')
            trust = ','.join((ssl_flags + required, email_flags, signing_flags))
        change = {'database': str(self.database), 'nickname': nickname, 'sha256': digest,
                  'previous_trust': previous, 'new_trust': trust}
        (backup / 'renderer-trust.json').write_text(json.dumps(change, indent=2) + '\n')
        self.change = change
        if previous is None:
            self.run('-A', '-a', '-n', nickname, '-t', trust, payload=pem)
        else:
            self.run('-M', '-n', nickname, '-t', trust)
        if (required not in self.entries().get(nickname, '').split(',')[0]
                or self.entry_fingerprint(nickname) != digest):
            fail('Could not verify the Image Renderer certificate registration')

    def rollback(self):
        if self.change is None:
            return
        nickname = self.change['nickname']
        previous = self.change['previous_trust']
        current = self.entries().get(nickname)
        if current is None or current == previous:
            return
        if self.entry_fingerprint(nickname) != self.change['sha256']:
            fail('The Image Renderer certificate changed during apply and needs manual rollback')
        if previous is None:
            self.run('-D', '-n', nickname)
        else:
            expected = self.change['new_trust']
            if [set(flags) for flags in current.split(',')] != [set(flags) for flags in expected.split(',')]:
                fail('Image Renderer trust flags changed outside this update and need manual rollback')
            self.run('-M', '-n', nickname, '-t', previous)
        if self.entries().get(nickname) != previous:
            fail('Could not verify the Image Renderer trust rollback')


def prepare(root, profile):
    if profile.get('protocols', {}).get('wall_grafana') != 'https':
        return None
    if not (root / PLUGIN_DIR / 'grafana-image-renderer/plugin.json').is_file():
        return None
    executable = shutil.which('certutil')
    if not executable:
        print('certutil이 없어 Image Renderer 인증서 자동 등록은 건너뜁니다. Wall 업데이트는 계속합니다.',
              file=sys.stderr)
        return None
    live = site_ports.ListenerCheck()
    unit = 'grafana-server.service'
    pid, argv, _ = live.service(unit)
    proc = Path('/proc') / str(pid)
    environ = (proc / 'environ').read_bytes().split(b'\0')
    config = site_ports.ini(live.config(unit, 'config'))
    if site_ports.grafana_setting(config, argv, environ, 'rendering', 'server_url', '')[0]:
        return None
    host = site_ports.grafana_setting(config, argv, environ, 'server', 'http_addr', '')[0] or 'localhost'
    cert = Path(profile.get('grafana_cert_file', ''))
    if not cert.is_absolute() or not cert.is_file():
        fail('Cannot locate the Wall TLS certificate used by the local Image Renderer')
    identity = (proc / 'status').read_text()
    account = pwd.getpwuid(int(re.search(r'^Uid:\s+\d+\s+(\d+)', identity, re.M).group(1)))
    home = Path(next((entry[5:].decode() for entry in environ if entry.startswith(b'HOME=')), account.pw_dir))
    if not home.is_absolute() or not home.is_dir():
        fail('Cannot locate the Image Renderer account home directory')
    legacy = home / '.pki/nssdb'
    modern = home / '.local/share/pki/nssdb'
    database = modern if (modern / 'cert9.db').is_file() and not (legacy / 'cert9.db').is_file() else legacy
    return RendererTrust(account, home, database, executable, cert, root / GRAFANA / 'tls/rootCA.crt', host)
