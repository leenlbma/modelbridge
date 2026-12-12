"""Check Electron's npm and packaged runtime pins without downloading binaries.

The checked-in upstream checksum list makes the default check offline. The
explicit --verify-official mode rechecks the selected entry over HTTPS; it never
updates pins or accepts a newly downloaded digest in place of the reviewed one.
"""
import argparse
import base64
import binascii
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)')
SHA256 = re.compile(r'[0-9a-f]{64}')
RELEASES = 'https://github.com/electron/electron/releases/download'


class RuntimePinError(ValueError):
    """A runtime pin is incomplete, inconsistent, or fails verification."""


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise RuntimePinError(f'Cannot read valid JSON from {path.name}') from error
    if not isinstance(value, dict):
        raise RuntimePinError(f'{path.name} must contain a JSON object')
    return value


def nested(value, *keys):
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def checksum_for_archive(text, archive):
    """Match the full filename, accepting GNU text or binary checksum notation."""
    matches = []
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'([0-9a-f]{64}) [ *](\S+)', line)
        if not match:
            raise RuntimePinError('Malformed entry in Electron SHASUMS256.txt')
        if match[2] == archive:
            matches.append(match[1])
    if len(matches) != 1:
        raise RuntimePinError('Electron checksum list must contain exactly one entry for ' + archive)
    return matches[0]


def validate_runtime(root=ROOT):
    """Return the pin only when every development and packaging source agrees."""
    root = Path(root)
    pin = read_json(root / 'desktop/runtime.json')
    version = pin.get('version')
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise RuntimePinError('Electron version must be an exact stable X.Y.Z version')
    # The bundled uv bootstrap and installer currently support Apple Silicon only.
    if (pin.get('platform'), pin.get('arch')) != ('darwin', 'arm64'):
        raise RuntimePinError('The desktop build supports darwin/arm64 only')
    expected = {
        'archive': f'electron-v{version}-darwin-arm64.zip',
        'checksums_source': f'{RELEASES}/v{version}/SHASUMS256.txt',
        'checksums_file': f'electron-v{version}-SHASUMS256.txt',
    }
    for field, value in expected.items():
        if pin.get(field) != value:
            raise RuntimePinError(f'Electron runtime {field} does not match version/platform/architecture')
    if not isinstance(pin.get('sha256'), str) or not SHA256.fullmatch(pin['sha256']):
        raise RuntimePinError('Electron runtime sha256 must be 64 lowercase hexadecimal characters')

    package = read_json(root / 'package.json')
    lock = read_json(root / 'package-lock.json')
    if lock.get('lockfileVersion') != 3:
        raise RuntimePinError('Electron check requires package-lock.json lockfileVersion 3')
    versions = {
        'package.json devDependencies.electron': nested(package, 'devDependencies', 'electron'),
        'package-lock.json root devDependencies.electron': nested(lock, 'packages', '', 'devDependencies', 'electron'),
        'package-lock.json node_modules/electron.version': nested(lock, 'packages', 'node_modules/electron', 'version'),
    }
    for source, actual in versions.items():
        if actual != version:
            raise RuntimePinError(f'{source} differs from desktop/runtime.json ({version}); update all Electron pins together')
    electron = lock['packages']['node_modules/electron']
    if electron.get('resolved') != f'https://registry.npmjs.org/electron/-/electron-{version}.tgz':
        raise RuntimePinError('Electron lockfile resolved URL does not match the pinned npm release')
    integrity = electron.get('integrity')
    try:
        if not isinstance(integrity, str) or not integrity.startswith('sha512-'):
            raise ValueError('missing SHA512 integrity')
        digest = base64.b64decode(integrity[7:], validate=True)
        if len(digest) != 64:
            raise ValueError('invalid SHA512 length')
    except (ValueError, binascii.Error) as error:
        raise RuntimePinError('Electron lockfile requires a valid sha512 integrity value') from error

    try:
        checksums = (root / 'desktop' / pin['checksums_file']).read_text(encoding='utf-8')
        notices = (root / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
    except (OSError, UnicodeError) as error:
        raise RuntimePinError('Electron upstream checksum snapshot or third-party notices are missing/unreadable') from error
    if checksum_for_archive(checksums, pin['archive']) != pin['sha256']:
        raise RuntimePinError('Electron runtime sha256 differs from the checked-in upstream checksum list')
    rows = [line for line in notices.splitlines() if line.startswith('| Electron |')]
    expected_row = f'| Electron | {version} | [MIT](https://github.com/electron/electron/blob/v{version}/LICENSE) |'
    if len(rows) != 1 or not rows[0].startswith(expected_row):
        raise RuntimePinError('Electron version/license URL in THIRD_PARTY_NOTICES.md differs from the runtime pin')
    return pin


def verify_archive(path, pin):
    """Reject wrong, stale or truncated bytes, including caller-supplied archives."""
    try:
        with Path(path).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError as error:
        raise RuntimePinError('Electron runtime archive is missing or unreadable') from error
    if digest != pin['sha256']:
        raise RuntimePinError('Electron runtime checksum mismatch; nothing was packaged.')


def verify_official(pin):
    # Construct the URL ourselves, even if this helper is called independently.
    version = pin.get('version')
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise RuntimePinError('Electron version must be an exact stable X.Y.Z version')
    url = f'{RELEASES}/v{version}/SHASUMS256.txt'
    if pin.get('checksums_source') != url:
        raise RuntimePinError('Electron checksum URL must point to the pinned official release')
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            # Upstream checksum files are small. Fail rather than consume an unbounded response.
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise RuntimePinError('Electron upstream checksum list is unexpectedly large')
        text = data.decode('utf-8')
    except (OSError, UnicodeError, urllib.error.URLError, http.client.HTTPException) as error:
        raise RuntimePinError('Could not verify official Electron checksums; pins were not changed') from error
    if checksum_for_archive(text, pin['archive']) != pin['sha256']:
        raise RuntimePinError('Official Electron checksum differs from the reviewed runtime pin')


def verify_installed(root, pin):
    if os.environ.get('ELECTRON_OVERRIDE_DIST_PATH'):
        raise RuntimePinError('ELECTRON_OVERRIDE_DIST_PATH bypasses the pinned Electron runtime; unset it before npm start')
    electron = root / 'node_modules/electron'
    if read_json(electron / 'package.json').get('version') != pin['version']:
        raise RuntimePinError('Installed Electron differs from the runtime pin; run npm ci')
    # Electron 42+ downloads lazily. If no binary is present, its installer will
    # fetch the pinned package version on first start. Never execute it here.
    installed_version = electron / 'dist/version'
    if installed_version.exists():
        try:
            version = installed_version.read_text(encoding='utf-8').strip().removeprefix('v')
        except (OSError, UnicodeError) as error:
            raise RuntimePinError('Cannot read installed Electron binary version; run npm ci') from error
        if version != pin['version']:
            raise RuntimePinError('Installed Electron binary differs from the runtime pin; run npm ci')
    elif (electron / 'path.txt').exists() or (electron / 'dist').exists():
        raise RuntimePinError('Installed Electron is incomplete (missing dist/version); run npm ci')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-official', action='store_true', help='recheck the reviewed SHA256 against the official HTTPS checksum list')
    parser.add_argument('--installed', action='store_true', help='also check the installed npm package and any downloaded binary version')
    args = parser.parse_args(argv)
    try:
        pin = validate_runtime()
        if args.installed:
            verify_installed(ROOT, pin)
        if args.verify_official:
            verify_official(pin)
    except RuntimePinError as error:
        parser.exit(1, f'Electron check failed: {error}\n')
    print(f'Electron {pin["version"]}: npm, lockfile, {pin["platform"]}/{pin["arch"]} runtime and checksum pins agree.')
    if args.verify_official:
        print('Official SHASUMS256.txt matches the pinned archive digest.')


if __name__ == '__main__':
    main()
