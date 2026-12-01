"""Updater checks with mocked HTTP streams; never contact GitHub or run a binary."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request
import zipfile

import updates


def digest(value):
    return hashlib.sha256(value).hexdigest()


def pe(machine=0x8664, magic=0x20B):
    value = bytearray(512)
    value[:2] = b'MZ'
    struct.pack_into('<I', value, 60, 128)
    value[128:132] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', value, 132, machine, 1, 0, 0, 0, 240, 2)
    struct.pack_into('<H', value, 152, magic)
    return bytes(value)


class Response(io.BytesIO):
    def __init__(self, data, url, headers=None, cancel=None):
        super().__init__(data)
        self.url = url
        self.headers = {'Content-Length': str(len(data))} if headers is None else headers
        self.cancel = cancel

    def geturl(self):
        return self.url

    def read(self, size=-1):
        value = super().read(size)
        if self.cancel is not None:
            self.cancel.set()
        return value


class Fixture:
    def __init__(self, version='1.0.6', *, executable=None, extra=(), exe_checksum=None):
        self.version, self.tag = version, 'v'+version
        self.exe = pe() if executable is None else executable
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED) as bundle:
            bundle.writestr('Logitech-G-HUB-Profile-Indicator-'+version+'/'+updates.EXE_NAME, self.exe)
            for name, value in extra:
                if isinstance(name, str):
                    item = zipfile.ZipInfo(name)
                    # Keep malicious separators in the actual ZIP metadata; Windows'
                    # ZipInfo constructor otherwise normalizes them before writing.
                    item.filename = item.orig_filename = name
                else:
                    item = name
                bundle.writestr(item, value)
        self.archive = buffer.getvalue()
        self.sums = ('\ufeff'+(exe_checksum or digest(self.exe))+'  '+updates.EXE_NAME+'\n'+
                     digest(self.archive)+'  '+updates.ZIP_NAME+'\n').encode('utf-8')
        self.meta = {'tag_name': self.tag, 'draft': False, 'prerelease': False,
            'html_url': updates.REPO_URL+'/releases/tag/'+self.tag,
            'assets': [self.asset(updates.ZIP_NAME, self.archive), self.asset(updates.SUMS_NAME, self.sums)]}
        self.requests = []
        self.overrides = {}

    def asset(self, name, value):
        return {'name': name, 'state': 'uploaded', 'size': len(value),
                'digest': 'sha256:'+digest(value),
                'browser_download_url': updates.REPO_URL+'/releases/download/'+self.tag+'/'+name}

    def open(self, request, timeout):
        self.requests.append(request.full_url)
        if request.get_method() != 'GET' or timeout != updates.TIMEOUT:
            raise AssertionError('Only bounded GET requests are permitted')
        url = request.full_url
        if url in self.overrides:
            override = self.overrides[url]
            if isinstance(override, Exception):
                raise override
            data, headers, cancel = override
            return Response(data, url, headers, cancel)
        if url == updates.LATEST_URL:
            data = json.dumps(self.meta).encode()
        elif url == self.meta['assets'][0]['browser_download_url']:
            data = self.archive
        elif url == self.meta['assets'][1]['browser_download_url']:
            data = self.sums
        else:
            raise AssertionError('Unapproved fixture URL')
        return Response(data, url)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)/'updates'
        self.fixture = Fixture()
        self.patcher = patch.object(updates, 'build_opener')
        self.opener = self.patcher.start().return_value
        self.opener.open.side_effect = lambda request, timeout: self.fixture.open(request, timeout)

    def tearDown(self):
        self.patcher.stop()
        self.folder.cleanup()

    def release(self, current='1.0.5'):
        return updates.check_for_update(current)

    def test_newer_stable_metadata_only_then_verified_x64_staging(self):
        release = self.release()
        self.assertEqual((release.version, release.url),
                         ('1.0.6', updates.REPO_URL+'/releases/tag/v1.0.6'))
        self.assertEqual(self.fixture.requests, [updates.LATEST_URL])
        staged = updates.stage_update(release, self.root)
        self.assertEqual(staged.version, '1.0.6')
        self.assertEqual(staged.exe_sha256, digest(self.fixture.exe))
        self.assertEqual(staged.exe_path.read_bytes(), self.fixture.exe)
        self.assertTrue(staged.exe_path.is_relative_to(self.root))
        self.assertEqual([path.name for path in self.root.rglob('*') if path.is_file()], [updates.EXE_NAME])

    def test_numeric_versions_and_no_downgrades(self):
        for latest, current, newer in [('1.0.3', '1.0.5', False), ('1.0.5', '1.0.5', False),
                                        ('1.0.10', '1.0.9', True), ('1.1.0', '1.0.99', True)]:
            with self.subTest(latest=latest, current=current):
                self.fixture = Fixture(latest)
                self.assertEqual(self.release(current) is not None, newer)
                self.assertEqual(self.fixture.requests, [updates.LATEST_URL])

    def test_prereleases_drafts_and_nonstable_tags_cannot_update(self):
        for field in ('draft', 'prerelease'):
            self.fixture = Fixture()
            self.fixture.meta[field] = True
            self.assertIsNone(self.release())
        for tag in ('v1.0.6-beta', 'latest', 'v01.0.6', '1.0', 'v1.0.6/../x'):
            self.fixture = Fixture()
            self.fixture.meta['tag_name'] = tag
            with self.subTest(tag=tag), self.assertRaises(updates.UpdateError):
                self.release()

    def test_missing_or_duplicate_assets_and_missing_github_digest_are_rejected(self):
        for mutation in ('missing', 'duplicate', 'digest'):
            self.fixture = Fixture()
            if mutation == 'missing':
                self.fixture.meta['assets'].pop()
            elif mutation == 'duplicate':
                self.fixture.meta['assets'].append(dict(self.fixture.meta['assets'][0]))
            else:
                self.fixture.meta['assets'][0].pop('digest')
            with self.subTest(mutation=mutation), self.assertRaises(updates.UpdateError):
                self.release()

    def test_malformed_metadata_url_is_a_bounded_update_error(self):
        for url in (None, {}, []):
            self.fixture = Fixture()
            self.fixture.meta['assets'][0]['browser_download_url'] = url
            with self.subTest(url=url), self.assertRaises(updates.UpdateError):
                self.release()

    def test_asset_url_must_be_exact_https_repository_tag_and_filename(self):
        url = self.fixture.meta['assets'][0]['browser_download_url']
        for wrong in (url.replace('https:', 'http:'), url.replace('github.com', 'evil.test'),
                      url.replace('Mesosot/', 'someone/'), url+'?x=1', url+'#fragment',
                      url.replace('github.com', 'user@github.com'), url.replace('github.com', 'github.com:444')):
            self.fixture = Fixture()
            self.fixture.meta['assets'][0]['browser_download_url'] = wrong
            with self.subTest(url=wrong), self.assertRaises(updates.UpdateError):
                self.release()

    def test_only_github_signed_release_cdn_redirect_is_accepted(self):
        url = self.fixture.meta['assets'][0]['browser_download_url']
        handler = updates._PinnedRedirects(url, True)
        handler.validate('https://release-assets.githubusercontent.com/github-production-release-asset-2e65be/123/abc-123?sig=x')
        handler.validate('https://release-assets.githubusercontent.com/github-production-release-asset/123/abc-123?sig=x')
        for wrong in ('http://release-assets.githubusercontent.com/github-production-release-asset-2e65be/123/abc',
                      'https://evil.test/x', updates.REPO_URL+'/releases/download/v1.0.6/other.exe',
                      'https://release-assets.githubusercontent.com/other/path'):
            with self.subTest(url=wrong), self.assertRaises(updates.UpdateError):
                handler.redirect_request(Request(url), None, 302, 'Found', {}, wrong)
        with self.assertRaises(updates.UpdateError):
            updates._PinnedRedirects(updates.LATEST_URL, False).validate(
                'https://release-assets.githubusercontent.com/github-production-release-asset-x/1/abc')

    def test_metadata_and_stream_download_sizes_are_bounded(self):
        self.fixture.overrides[updates.LATEST_URL] = (b' '*(updates.MAX_METADATA+1), {}, None)
        with self.assertRaises(updates.UpdateError):
            self.release()
        self.fixture = Fixture()
        release = self.release()
        self.fixture.overrides[release.archive.url] = (b'x'*1025, {}, None)
        with patch.object(updates, 'MAX_ARCHIVE', 1024), self.assertRaises(updates.UpdateError):
            updates.stage_update(release, self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_truncated_download_and_checksums_never_leave_staged_exe(self):
        for failure in ('truncated', 'archive_digest', 'sums_digest', 'exe_digest'):
            self.fixture = Fixture(exe_checksum='0'*64 if failure == 'exe_digest' else None)
            release = self.release()
            if failure == 'truncated':
                self.fixture.overrides[release.archive.url] = (self.fixture.archive[:-1], {}, None)
            elif failure == 'archive_digest':
                changed = bytearray(self.fixture.archive)
                changed[100] ^= 1
                self.fixture.overrides[release.archive.url] = (bytes(changed), {}, None)
            elif failure == 'sums_digest':
                changed = bytearray(self.fixture.sums)
                changed[8] ^= 1
                self.fixture.overrides[release.checksums.url] = (bytes(changed), {}, None)
            with self.subTest(failure=failure), self.assertRaises(updates.UpdateError):
                updates.stage_update(release, self.root)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_checksum_file_and_github_archive_digest_must_agree_before_zip_download(self):
        self.fixture.sums = (digest(self.fixture.exe)+'  '+updates.EXE_NAME+'\n'+
                             '0'*64+'  '+updates.ZIP_NAME+'\n').encode()
        self.fixture.meta['assets'][1] = self.fixture.asset(updates.SUMS_NAME, self.fixture.sums)
        release = self.release()
        with self.assertRaises(updates.UpdateError):
            updates.stage_update(release, self.root)
        self.assertNotIn(release.archive.url, self.fixture.requests)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_transfer_has_total_deadline_as_well_as_socket_timeout(self):
        release = self.release()
        with patch.object(updates.time, 'monotonic', side_effect=[0, updates.TRANSFER_SECONDS+1]):
            with self.assertRaises(updates.UpdateError):
                updates.stage_update(release, self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_zip_slip_absolute_backslash_symlink_and_duplicate_exe_are_rejected(self):
        symlink = zipfile.ZipInfo('link')
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for extra in [('../escape.txt', b'x'), ('/absolute.txt', b'x'), ('folder\\escape.txt', b'x'),
                      ('C:/escape.txt', b'x'), (symlink, b'../target'), (updates.EXE_NAME, pe())]:
            self.fixture = Fixture(extra=[extra])
            with self.subTest(name=str(extra[0])), self.assertRaises(updates.UpdateError):
                updates.stage_update(self.release(), self.root)
            self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse((Path(self.folder.name)/'escape.txt').exists())

    def test_non_windows_or_wrong_architecture_is_rejected_even_with_valid_hashes(self):
        for executable in (b'not an exe'*100, pe(0x14C, 0x10B), pe(0xAA64, 0x20B)):
            self.fixture = Fixture(executable=executable)
            with self.subTest(machine=executable[132:134]), self.assertRaises(updates.UpdateError):
                updates.stage_update(self.release(), self.root)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_cancellation_before_and_during_transfer_cleans_partial_files(self):
        event = threading.Event()
        release = self.release()
        event.set()
        with self.assertRaises(updates.UpdateCancelled):
            updates.stage_update(release, self.root, event)
        self.assertFalse(self.root.exists())
        event.clear()
        self.fixture.overrides[release.archive.url] = (self.fixture.archive, {}, event)
        with self.assertRaises(updates.UpdateCancelled):
            updates.stage_update(release, self.root, event)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_constructed_release_cannot_bypass_pins(self):
        release = self.release()
        for invalid in (replace(release, url='https://evil.test'),
                        replace(release, archive=replace(release.archive, url='https://evil.test/file')),
                        replace(release, archive=replace(release.archive, sha256=None))):
            with self.assertRaises(updates.UpdateError):
                updates.stage_update(invalid, self.root)

    def test_http_absent_latest_is_none_and_transport_failure_is_bounded(self):
        self.fixture.overrides[updates.LATEST_URL] = HTTPError(updates.LATEST_URL, 404, 'Not found', {}, None)
        self.assertIsNone(self.release())
        self.fixture.overrides[updates.LATEST_URL] = URLError('offline')
        with self.assertRaises(updates.UpdateError):
            self.release()


if __name__ == '__main__':
    unittest.main()
