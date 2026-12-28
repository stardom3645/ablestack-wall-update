import hashlib
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'update'))
import wall_update


trust = wall_update.renderer_trust


class RendererTrustTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = pathlib.Path(scratch.name)
        self.leaf = self.directory / 'wall.crt'
        self.ca = self.directory / 'rootCA.crt'
        self.browser = trust.RendererTrust(None, self.directory, self.directory, 'certutil',
                                           self.leaf, self.ca, 'localhost')
        (self.directory / 'cert9.db').touch()
        self.store = {}
        self.operations = []
        self.browser.entries = lambda: self.store.copy()
        self.fingerprints = {}
        self.browser.entry_fingerprint = self.fingerprints.__getitem__
        self.browser.run = self.certutil
        self.pem = b'public fixture'
        self.digest = hashlib.sha256(self.pem).hexdigest()

    def certutil(self, *args, payload=None):
        self.operations.append(args[0])
        nickname = args[args.index('-n') + 1]
        if args[0] == '-D':
            del self.store[nickname]
            del self.fingerprints[nickname]
        else:
            self.store[nickname] = args[args.index('-t') + 1]
            if args[0] == '-A':
                self.fingerprints[nickname] = hashlib.sha256(payload).hexdigest()

    def test_missing_certutil_leaves_trust_unchanged_and_allows_apply_to_continue(self):
        plugin = self.directory / trust.PLUGIN_DIR / 'grafana-image-renderer/plugin.json'
        plugin.parent.mkdir(parents=True)
        plugin.touch()
        profile = {'protocols': {'wall_grafana': 'https'}}
        with patch.object(trust.shutil, 'which', return_value=None), patch.object(
            trust.site_ports, 'ListenerCheck',
        ) as listeners, patch('sys.stderr') as stderr:
            self.assertIsNone(trust.prepare(self.directory, profile))
        listeners.assert_not_called()
        self.assertIn('Wall 업데이트는 계속합니다.', ''.join(call.args[0] for call in stderr.write.call_args_list))

    def test_peer_is_registered_once_and_removed_only_by_its_own_rollback(self):
        with patch.object(trust, 'trust_certificate', return_value=(self.pem, 'P')), patch.object(
            trust, 'fingerprint', side_effect=lambda pem: hashlib.sha256(pem).hexdigest(),
        ):
            self.browser.install(self.directory)
            nickname = 'ABLESTACK Wall ' + self.digest
            self.assertEqual(self.store, {nickname: 'P,,'})
            change = self.browser.change
            self.browser.change = None
            self.browser.install(self.directory)
        self.assertEqual(self.operations, ['-A'])
        self.browser.rollback()
        self.assertEqual(self.store, {nickname: 'P,,'})
        self.browser.change = change
        self.browser.rollback()
        self.assertEqual(self.operations, ['-A', '-D'])
        self.assertEqual(self.store, {})

    def test_existing_candidate_keeps_other_trust_settings_and_rollback_restores_them(self):
        self.store['Retained alias'] = ',u,'
        self.fingerprints['Retained alias'] = self.digest
        with patch.object(trust, 'trust_certificate', return_value=(self.pem, 'P')), patch.object(
            trust, 'fingerprint', return_value=self.digest,
        ):
            self.browser.install(self.directory)
        self.assertEqual(self.store, {'Retained alias': 'P,u,'})
        self.browser.rollback()
        self.assertEqual(self.operations, ['-M', '-M'])
        self.assertEqual(self.store, {'Retained alias': ',u,'})

    def test_ca_is_registered_as_ca_and_a_matching_trusted_alias_is_reused(self):
        self.store['Existing site CA'] = 'C,,'
        self.fingerprints['Existing site CA'] = self.digest
        with patch.object(trust, 'trust_certificate', return_value=(self.pem, 'C')), patch.object(
            trust, 'fingerprint', return_value=self.digest,
        ):
            self.browser.install(self.directory)
            self.assertEqual(self.operations, [])
            self.store.clear()
            self.fingerprints.clear()
            self.browser.install(self.directory)
        self.assertEqual(self.store, {'ABLESTACK Wall ' + self.digest: 'C,,'})

    def test_rollback_removes_registration_even_if_import_failed_after_writing(self):
        def interrupted(*args, **kwargs):
            self.certutil(*args, **kwargs)
            if args[0] == '-A':
                raise subprocess.CalledProcessError(1, 'certutil')

        self.browser.run = interrupted
        with patch.object(trust, 'trust_certificate', return_value=(self.pem, 'P')), patch.object(
            trust, 'fingerprint', return_value=self.digest,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                self.browser.install(self.directory)
        self.browser.rollback()
        self.assertEqual(self.operations, ['-A', '-D'])
        self.assertEqual(self.store, {})

    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL required')
    def test_self_signed_leaf_and_matching_ca_are_selected_for_the_render_host(self):
        def openssl(*args):
            subprocess.run(['openssl', *args], cwd=self.directory, capture_output=True, check=True)

        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=localhost',
                '-addext', 'subjectAltName=DNS:localhost', '-keyout', 'wall.key', '-out', 'wall.crt')
        self.assertEqual(trust.trust_certificate(self.leaf, self.ca, 'localhost'), (trust.certificate(self.leaf), 'P'))
        with self.assertRaisesRegex(ValueError, 'does not verify'):
            trust.trust_certificate(self.leaf, self.ca, 'wrong-host')
        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=Fixture CA',
                '-addext', 'basicConstraints=critical,CA:TRUE', '-keyout', 'rootCA.key', '-out', 'rootCA.crt')
        openssl('req', '-new', '-key', 'wall.key', '-subj', '/CN=localhost', '-out', 'wall.csr')
        (self.directory / 'san.cnf').write_text('subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\n')
        openssl('x509', '-req', '-in', 'wall.csr', '-days', '1', '-CA', 'rootCA.crt', '-CAkey', 'rootCA.key',
                '-CAcreateserial', '-extfile', 'san.cnf', '-out', 'wall.crt')
        self.assertEqual(trust.trust_certificate(self.leaf, self.ca, 'localhost'), (trust.certificate(self.ca), 'C'))
        self.leaf.write_bytes(self.leaf.read_bytes() + self.ca.read_bytes())
        self.assertFalse(trust.verifies(self.leaf, self.leaf, 'localhost', self_signed=True))
