"""Offline regressions for Electron pins and the packaging fail-closed boundary.

All archive bytes, hashes and npm integrity values created below are synthetic.
No Electron process, macOS command or live network request runs in this suite.
"""
import base64
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts import build_desktop
from scripts.check_electron import (
    RuntimePinError, checksum_for_archive, validate_runtime,
    verify_archive, verify_official, verify_installed,
)


class RuntimeFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='modelbridge-runtime-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'desktop').mkdir()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.bytes = b'synthetic Electron archive; never executed'
        self.version = '45.7.0'
        self.pin = {
            'version': self.version,
            'platform': 'darwin',
            'arch': 'arm64',
            'archive': f'electron-v{self.version}-darwin-arm64.zip',
            'sha256': hashlib.sha256(self.bytes).hexdigest(),
            'checksums_source': (
                'https://github.com/electron/electron/releases/download/'
                f'v{self.version}/SHASUMS256.txt'
            ),
            'checksums_file': f'electron-v{self.version}-SHASUMS256.txt',
        }
        self.package = {
            'name': 'modelbridge-desktop', 'version': '0.3.2',
            'devDependencies': {'electron': self.version},
        }
        self.lock = {
            'lockfileVersion': 3,
            'packages': {
                '': {'devDependencies': {'electron': self.version}},
                'node_modules/electron': {
                    'version': self.version,
                    'resolved': (
                        'https://registry.npmjs.org/electron/-/'
                        f'electron-{self.version}.tgz'
                    ),
                    'integrity': 'sha512-' + base64.b64encode(
                        hashlib.sha512(b'synthetic npm tarball').digest()
                    ).decode('ascii'),
                },
            },
        }
        self.write_metadata()
        self.checksums = self.root / 'desktop' / self.pin['checksums_file']
        self.checksums.write_text(self.checksum_line(), encoding='utf8')
        self.notice = self.root / 'THIRD_PARTY_NOTICES.md'
        self.notice.write_text(
            '| Component | Version | License / source | Included notice |\n'
            '| --- | --- | --- | --- |\n'
            f'| Electron | {self.version} | '
            f'[MIT](https://github.com/electron/electron/blob/v{self.version}/LICENSE) '
            '| `Contents/Resources/LICENSE` |\n', encoding='utf8',
        )

    def write_metadata(self):
        for name, value in (
            ('desktop/runtime.json', self.pin),
            ('package.json', self.package),
            ('package-lock.json', self.lock),
        ):
            (self.root / name).write_text(json.dumps(value), encoding='utf8')

    def checksum_line(self):
        return self.pin['sha256'] + '  ' + self.pin['archive'] + '\n'

    def prepare(self, electron_zip=None):
        with mock.patch.object(build_desktop, 'ROOT', self.root), \
                mock.patch.object(Path, 'home', return_value=self.home):
            return build_desktop.prepare_electron_archive(self.pin, electron_zip)


class RuntimeMetadataTests(RuntimeFixture):
    def test_consistent_pin_passes_without_network(self):
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('offline check')):
            self.assertEqual(validate_runtime(self.root), self.pin)

    def test_npm_only_upgrade_reproduces_original_drift_and_is_rejected(self):
        self.package['devDependencies']['electron'] = '46.0.0'
        self.lock['packages']['']['devDependencies']['electron'] = '46.0.0'
        self.lock['packages']['node_modules/electron']['version'] = '46.0.0'
        self.lock['packages']['node_modules/electron']['resolved'] = (
            'https://registry.npmjs.org/electron/-/electron-46.0.0.tgz'
        )
        self.write_metadata()
        with self.assertRaises(RuntimePinError):
            validate_runtime(self.root)

    def test_each_npm_version_location_must_match_runtime(self):
        locations = (
            self.package['devDependencies'],
            self.lock['packages']['']['devDependencies'],
            self.lock['packages']['node_modules/electron'],
        )
        for location, key in zip(locations, ('electron', 'electron', 'version')):
            with self.subTest(location=key, object_id=id(location)):
                original = location[key]
                location[key] = '44.7.1'
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)
                location[key] = original
        self.write_metadata()

    def test_dependency_ranges_and_prereleases_are_rejected(self):
        for version in ('^45.7.0', '~45.7.0', 'latest', '45.7', 'v45.7.0', '45.7.0-beta.1'):
            with self.subTest(version=version):
                self.package['devDependencies']['electron'] = version
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)

    def test_runtime_version_must_be_stable_exact_semver(self):
        for version in ('../45.7.0', '45.7.0-beta.1', '45.7.0+local', '45.7', 45, None):
            with self.subTest(version=version):
                self.pin['version'] = version
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)

    def test_unsupported_platform_arch_and_archive_paths_are_rejected(self):
        for key, value in (
            ('platform', 'linux'), ('arch', 'x64'), ('arch', '../arm64'),
            ('archive', '../electron.zip'),
            ('archive', f'electron-v{self.version}-darwin-x64.zip'),
            ('archive', f'electron-v{self.version}-darwin-arm64.zip/extra'),
            ('checksums_file', '../outside-SHASUMS256.txt'),
            ('checksums_file', '/tmp/SHASUMS256.txt'),
        ):
            with self.subTest(key=key, value=value):
                original = self.pin[key]
                self.pin[key] = value
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)
                self.pin[key] = original
        self.write_metadata()

    def test_checksum_source_must_be_the_matching_official_https_release(self):
        for source in (
            'http://github.com/electron/electron/releases/download/v45.7.0/SHASUMS256.txt',
            'https://example.invalid/electron/SHASUMS256.txt',
            self.pin['checksums_source'].replace('v45.7.0', 'v44.7.1'),
            self.pin['checksums_source'] + '?source=elsewhere',
        ):
            with self.subTest(source=source):
                self.pin['checksums_source'] = source
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)

    def test_malformed_or_well_formed_but_wrong_sha256_is_rejected(self):
        for digest in ('', 'a' * 63, 'g' * 64, 'A' * 64, '0' * 64, None):
            with self.subTest(digest=digest):
                self.pin['sha256'] = digest
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)

    def test_missing_or_corrupt_metadata_fails_with_actionable_pin_error(self):
        for name in ('desktop/runtime.json', 'package.json', 'package-lock.json'):
            path = self.root / name
            original = path.read_bytes()
            with self.subTest(name=name, problem='missing'):
                path.unlink()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)
                path.write_bytes(original)
            with self.subTest(name=name, problem='invalid JSON'):
                path.write_text('{broken', encoding='utf8')
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)
                path.write_bytes(original)

    def test_missing_or_wrong_official_checksum_snapshot_is_rejected(self):
        self.checksums.unlink()
        with self.assertRaises(RuntimePinError):
            validate_runtime(self.root)
        self.checksums.write_text('0' * 64 + '  ' + self.pin['archive'] + '\n')
        with self.assertRaises(RuntimePinError):
            validate_runtime(self.root)

    def test_lock_resolution_and_integrity_cannot_drift(self):
        entry = self.lock['packages']['node_modules/electron']
        for key, value in (
            ('resolved', 'https://example.invalid/electron.tgz'),
            ('resolved', 'https://registry.npmjs.org/electron/-/electron-44.7.1.tgz'),
            ('integrity', ''), ('integrity', 'sha512-not-base64'),
            ('integrity', 'sha512-' + base64.b64encode(b'too short').decode()),
            ('integrity', 'sha1-' + base64.b64encode(b'x' * 64).decode()),
        ):
            with self.subTest(key=key, value=value):
                original = entry[key]
                entry[key] = value
                self.write_metadata()
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)
                entry[key] = original
        self.write_metadata()

    def test_missing_lock_entry_or_unsupported_lock_format_is_rejected(self):
        entry = self.lock['packages'].pop('node_modules/electron')
        self.write_metadata()
        with self.assertRaises(RuntimePinError):
            validate_runtime(self.root)
        self.lock['packages']['node_modules/electron'] = entry
        self.lock['lockfileVersion'] = 1
        self.write_metadata()
        with self.assertRaises(RuntimePinError):
            validate_runtime(self.root)

    def test_third_party_notice_version_and_license_tag_must_match(self):
        original = self.notice.read_text()
        for content in (
            original.replace(f'| {self.version} |', '| 42.11.15 |'),
            original.replace(f'/v{self.version}/LICENSE', '/v42.11.15/LICENSE'),
            '# Notices without Electron attribution\n',
        ):
            with self.subTest(content=content):
                self.notice.write_text(content)
                with self.assertRaises(RuntimePinError):
                    validate_runtime(self.root)

    def test_official_verification_checks_exact_asset_without_updating_files(self):
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(
                self.checksum_line().encode('utf8'))) as fetch:
            verify_official(self.pin)
        self.assertEqual(fetch.call_args.args[0], self.pin['checksums_source'])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(
                ('0' * 64 + '  ' + self.pin['archive'] + '\n').encode('utf8'))):
            with self.assertRaises(RuntimePinError):
                verify_official(self.pin)


class InstalledRuntimeTests(RuntimeFixture):
    def setUp(self):
        super().setUp()
        environment = mock.patch.dict(os.environ, {'ELECTRON_OVERRIDE_DIST_PATH': ''})
        environment.start()
        self.addCleanup(environment.stop)
        self.electron = self.root / 'node_modules/electron'
        self.electron.mkdir(parents=True)
        (self.electron / 'package.json').write_text(json.dumps({'version': self.version}))

    def test_lazy_download_allows_missing_dist_and_never_downloads_or_executes(self):
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('offline check')), \
                mock.patch('subprocess.run', side_effect=AssertionError('do not execute Electron')):
            verify_installed(self.root, self.pin)
        self.assertFalse((self.electron / 'dist').exists())

    def test_nonempty_distribution_override_is_rejected_before_launch(self):
        with mock.patch.dict(os.environ, {'ELECTRON_OVERRIDE_DIST_PATH': '/fixture/other-electron'}), \
                mock.patch('subprocess.run', side_effect=AssertionError('do not execute Electron')):
            with self.assertRaises(RuntimePinError):
                verify_installed(self.root, self.pin)

    def test_partial_installs_without_binary_version_are_not_treated_as_lazy_download(self):
        path_file = self.electron / 'path.txt'
        path_file.write_text('Electron.app/Contents/MacOS/Electron')
        with self.subTest(partial_state='path.txt only'):
            with self.assertRaises(RuntimePinError):
                verify_installed(self.root, self.pin)
        path_file.unlink()
        (self.electron / 'dist').mkdir()
        with self.subTest(partial_state='dist only'):
            with self.assertRaises(RuntimePinError):
                verify_installed(self.root, self.pin)
        path_file.write_text('Electron.app/Contents/MacOS/Electron')
        with self.subTest(partial_state='path.txt and dist without version'):
            with self.assertRaises(RuntimePinError):
                verify_installed(self.root, self.pin)

    def test_missing_or_stale_installed_package_requires_reinstallation(self):
        package = self.electron / 'package.json'
        package.write_text(json.dumps({'version': '44.7.1'}))
        with self.assertRaises(RuntimePinError):
            verify_installed(self.root, self.pin)
        package.unlink()
        with self.assertRaises(RuntimePinError):
            verify_installed(self.root, self.pin)

    def test_downloaded_binary_version_must_match_even_when_npm_package_matches(self):
        binary_version = self.electron / 'dist/version'
        binary_version.parent.mkdir()
        binary_version.write_text('v' + self.version + '\n')
        verify_installed(self.root, self.pin)
        binary_version.write_text('v42.11.15\n')
        with self.assertRaises(RuntimePinError):
            verify_installed(self.root, self.pin)


class ChecksumParsingTests(RuntimeFixture):
    def test_selects_exact_filename_among_other_architectures_and_artifacts(self):
        text = (
            '1' * 64 + '  ' + self.pin['archive'].replace('arm64', 'x64') + '\n'
            + self.checksum_line()
            + '2' * 64 + '  ' + self.pin['archive'] + '.sig\n'
        )
        self.assertEqual(checksum_for_archive(text, self.pin['archive']), self.pin['sha256'])

    def test_missing_duplicate_malformed_or_suffix_only_match_is_rejected(self):
        for text in (
            '', self.checksum_line() * 2,
            'bad-digest  ' + self.pin['archive'] + '\n',
            '0' * 64 + '  prefix-' + self.pin['archive'] + '\n',
            '0' * 64 + '  ' + self.pin['archive'] + '.sig\n',
            self.checksum_line() + '0' * 64 + '  ' + self.pin['archive'] + '\n',
        ):
            with self.subTest(text=text):
                with self.assertRaises(RuntimePinError):
                    checksum_for_archive(text, self.pin['archive'])


class ArchiveVerificationTests(RuntimeFixture):
    def test_verified_explicit_archive_is_accepted_without_network(self):
        archive = self.root / 'selected.zip'
        archive.write_bytes(self.bytes)
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('no download')):
            verify_archive(archive, self.pin)
            self.assertEqual(self.prepare(archive), archive)

    def test_missing_explicit_archive_does_not_download_or_use_good_cache(self):
        cache = self.root / '.desktop-build'
        cache.mkdir()
        (cache / self.pin['archive']).write_bytes(self.bytes)
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('no fallback')):
            with self.assertRaises(RuntimePinError):
                self.prepare(self.root / 'missing.zip')

    def test_modified_explicit_archive_is_rejected_without_network(self):
        archive = self.root / 'modified.zip'
        archive.write_bytes(self.bytes + b'tampered')
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('no fallback')):
            with self.assertRaises(RuntimePinError):
                self.prepare(archive)

    def test_verified_local_build_cache_is_reused_without_download(self):
        cache = self.root / '.desktop-build'
        cache.mkdir()
        archive = cache / self.pin['archive']
        archive.write_bytes(self.bytes)
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('cache hit')):
            self.assertEqual(self.prepare(), archive)

    def test_corrupt_existing_cache_is_rejected_and_preserved_for_inspection(self):
        cache = self.root / '.desktop-build'
        cache.mkdir()
        archive = cache / self.pin['archive']
        archive.write_bytes(b'corrupt cached data')
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('no fallback')):
            with self.assertRaises(RuntimePinError):
                self.prepare()
        self.assertEqual(archive.read_bytes(), b'corrupt cached data')

    def test_download_is_published_only_after_digest_verification(self):
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(self.bytes)) as fetch:
            archive = self.prepare()
        self.assertEqual(archive, self.root / '.desktop-build' / self.pin['archive'])
        self.assertEqual(archive.read_bytes(), self.bytes)
        expected = self.pin['checksums_source'].rsplit('/', 1)[0] + '/' + self.pin['archive']
        self.assertEqual(fetch.call_args.args[0], expected)
        self.assertEqual(list(archive.parent.iterdir()), [archive])

    def test_bad_download_is_not_left_as_final_or_partial_cache(self):
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(b'bad download')):
            with self.assertRaises(RuntimePinError):
                self.prepare()
        cache = self.root / '.desktop-build'
        self.assertFalse((cache / self.pin['archive']).exists())
        self.assertEqual(list(cache.iterdir()) if cache.exists() else [], [])

    def test_network_failure_is_not_left_as_final_or_partial_cache(self):
        with mock.patch('urllib.request.urlopen', side_effect=TimeoutError('fixture timeout')):
            with self.assertRaises(RuntimePinError):
                self.prepare()
        cache = self.root / '.desktop-build'
        self.assertFalse((cache / self.pin['archive']).exists())
        self.assertEqual(list(cache.iterdir()) if cache.exists() else [], [])

    def test_interrupted_response_cleans_up_a_partially_written_download(self):
        class InterruptedResponse(io.BytesIO):
            def read(self, size=-1):
                if self.tell():
                    raise http.client.IncompleteRead(b'partial', 100)
                return super().read(size)

        with mock.patch('urllib.request.urlopen', return_value=InterruptedResponse(b'partial')):
            with self.assertRaises(RuntimePinError):
                self.prepare()
        cache = self.root / '.desktop-build'
        self.assertEqual(list(cache.iterdir()) if cache.exists() else [], [])

    def test_missing_archive_is_reported_as_pin_error(self):
        with self.assertRaises(RuntimePinError):
            verify_archive(self.root / 'missing.zip', self.pin)


class PackagingGateTests(RuntimeFixture):
    def test_inconsistent_pin_fails_before_download_public_scan_or_mac_commands(self):
        self.package['devDependencies']['electron'] = '44.7.1'
        self.write_metadata()
        with mock.patch.object(build_desktop, 'ROOT', self.root), \
                mock.patch.object(build_desktop, 'check') as public_check, \
                mock.patch.object(build_desktop, 'prepare_electron_archive') as prepare, \
                mock.patch.object(build_desktop.subprocess, 'run') as run, \
                mock.patch.object(build_desktop.shutil, 'rmtree') as remove:
            with self.assertRaises((RuntimePinError, SystemExit)):
                build_desktop.main([])
            public_check.assert_not_called()
            prepare.assert_not_called()
            run.assert_not_called()
            remove.assert_not_called()
        self.assertFalse((self.root / 'desktop-dist').exists())
        self.assertFalse((self.root / '.desktop-build').exists())

    def test_checksum_failure_preserves_existing_build_before_unpack_or_signing(self):
        output = self.root / 'desktop-dist' / 'ModelBridge-0.3.2-macOS-arm64'
        app = output / 'ModelBridge.app'
        app.mkdir(parents=True)
        sentinel = app / 'keep-existing-build'
        sentinel.write_bytes(b'existing build must survive')
        with mock.patch.object(build_desktop, 'ROOT', self.root), \
                mock.patch.object(build_desktop, 'check'), \
                mock.patch.object(build_desktop, 'source_paths', return_value=[]), \
                mock.patch.object(build_desktop, 'prepare_electron_archive',
                                  side_effect=RuntimePinError('checksum mismatch')), \
                mock.patch.object(build_desktop.subprocess, 'run') as run, \
                mock.patch.object(build_desktop.shutil, 'rmtree') as remove:
            with self.assertRaises((RuntimePinError, SystemExit)):
                build_desktop.main([])
            run.assert_not_called()
            remove.assert_not_called()
        self.assertEqual(sentinel.read_bytes(), b'existing build must survive')
