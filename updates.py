"""Check and stage verified releases from this project's GitHub repository.

Nothing in this module executes, installs, or replaces an application. Downloads
start only when stage_update is called; check_for_update fetches metadata only.
"""
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

REPOSITORY = 'Mesosot/Logitech-G-HUB-Profile-Indicator'
REPO_URL = 'https://github.com/'+REPOSITORY
LATEST_URL = 'https://api.github.com/repos/'+REPOSITORY+'/releases/latest'
ZIP_NAME = 'Logitech-G-HUB-Profile-Indicator-Windows-x64.zip'
SUMS_NAME = 'Logitech-G-HUB-Profile-Indicator-SHA256SUMS.txt'
EXE_NAME = 'GHubIndicator.exe'
MAX_METADATA = 1024*1024
MAX_CHECKSUMS = 16*1024
MAX_ARCHIVE = 128*1024*1024
MAX_EXE = 128*1024*1024
MAX_UNPACKED = 256*1024*1024
TIMEOUT = 10
TRANSFER_SECONDS = 120
CHUNK = 128*1024
_VERSION = re.compile(r'v?(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\Z')
_HEX = re.compile(r'[0-9a-fA-F]{64}\Z')


class UpdateError(Exception):
    """A release could not be checked, downloaded or verified safely."""


class UpdateCancelled(UpdateError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    url: str
    archive: Asset
    checksums: Asset


@dataclass(frozen=True)
class StagedUpdate:
    exe_path: Path
    version: str
    exe_sha256: str


def _version(value):
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise UpdateError('A stable three-part version is required')
    return tuple(int(part) for part in match.groups())


def _https_parts(url):
    if not isinstance(url, str):
        raise UpdateError('The release contains an unapproved URL')
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.fragment
                or parsed.port not in (None, 443) or len(url) > 16384):
            raise ValueError()
        return parsed
    except (TypeError, ValueError):
        raise UpdateError('The release contains an unapproved URL') from None


def _asset_url(url, tag, name):
    parsed = _https_parts(url)
    expected = '/'+REPOSITORY+'/releases/download/'+tag+'/'+name
    if parsed.hostname != 'github.com' or parsed.path != expected or parsed.query:
        raise UpdateError('The release asset is outside the project repository')


class _PinnedRedirects(HTTPRedirectHandler):
    max_redirections = 3
    max_repeats = 1

    def __init__(self, initial, asset):
        self.initial, self.asset = initial, asset

    def validate(self, url):
        parsed = _https_parts(url)
        if url == self.initial:
            return
        # The initial URL is an exact pinned repository/tag/filename. GitHub then
        # serves that asset through its signed release CDN; other hosts are denied.
        if (self.asset and parsed.hostname == 'release-assets.githubusercontent.com'
                and re.fullmatch(r'/github-production-release-asset(?:-[A-Za-z0-9-]+)?/\d+/[A-Za-z0-9-]+',
                                 parsed.path)):
            return
        raise UpdateError('GitHub redirected to an unapproved location')

    def redirect_request(self, request, fp, code, message, headers, newurl):
        self.validate(newurl)
        return super().redirect_request(request, fp, code, message, headers, newurl)


def _cancel(event):
    if event is not None and event.is_set():
        raise UpdateCancelled('Update download cancelled')


def _transfer(url, limit, *, expected=None, target=None, cancel_event=None, asset=False):
    redirects = _PinnedRedirects(url, asset)
    redirects.validate(url)
    headers = {'User-Agent': 'Logitech-G-HUB-Profile-Indicator',
               'Accept': 'application/octet-stream' if asset else 'application/vnd.github+json',
               'Accept-Encoding': 'identity'}
    if not asset:
        headers['X-GitHub-Api-Version'] = '2022-11-28'
    request = Request(url, headers=headers, method='GET')
    deadline = time.monotonic()+(TRANSFER_SECONDS if asset else 20)
    count, chunks, digest = 0, [], hashlib.sha256()
    _cancel(cancel_event)
    with build_opener(redirects).open(request, timeout=TIMEOUT) as response:
        redirects.validate(response.geturl())
        length = response.headers.get('Content-Length')
        if length is not None:
            if not re.fullmatch(r'\d+', length) or int(length) > limit:
                raise UpdateError('The download exceeds its size limit')
            if expected is not None and int(length) != expected:
                raise UpdateError('The release asset size changed')
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise UpdateError('Unexpected download encoding')
        while True:
            _cancel(cancel_event)
            if time.monotonic() > deadline:
                raise UpdateError('The download took too long')
            block = response.read(min(CHUNK, limit-count+1))
            _cancel(cancel_event)
            if not block:
                break
            count += len(block)
            if count > limit:
                raise UpdateError('The download exceeds its size limit')
            digest.update(block)
            if target is None:
                chunks.append(block)
            else:
                target.write(block)
    if expected is not None and count != expected:
        raise UpdateError('The release asset download was incomplete')
    return b''.join(chunks), digest.hexdigest()


def _asset(raw, name, tag, maximum):
    if not isinstance(raw, dict) or raw.get('name') != name or raw.get('state') != 'uploaded':
        raise UpdateError('A required release asset is missing')
    size, digest, url = raw.get('size'), raw.get('digest'), raw.get('browser_download_url')
    if type(size) is not int or not 0 < size <= maximum:
        raise UpdateError('A release asset exceeds its size limit')
    if not isinstance(digest, str) or not digest.startswith('sha256:') or not _HEX.fullmatch(digest[7:]):
        raise UpdateError('GitHub did not provide the required SHA-256 digest')
    _asset_url(url, tag, name)
    return Asset(name, url, size, digest[7:].lower())


def check_for_update(current_version):
    """Return a newer stable release; metadata only, never download executable data."""
    current = _version(current_version)
    try:
        payload, _ = _transfer(LATEST_URL, MAX_METADATA)
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise UpdateError('GitHub returned invalid release metadata')
        if data.get('draft') is not False or data.get('prerelease') is not False:
            return None
        tag = data.get('tag_name')
        if _version(tag) <= current:
            return None
        version = '.'.join(str(part) for part in _version(tag))
        url = REPO_URL+'/releases/tag/'+tag
        if data.get('html_url') != url:
            raise UpdateError('The release is outside the project repository')
        assets = data.get('assets')
        if not isinstance(assets, list) or len(assets) > 64:
            raise UpdateError('GitHub returned invalid release assets')
        selected = []
        for name, maximum in ((ZIP_NAME, MAX_ARCHIVE), (SUMS_NAME, MAX_CHECKSUMS)):
            matching = [item for item in assets if isinstance(item, dict) and item.get('name') == name]
            if len(matching) != 1:
                raise UpdateError('A required release asset is missing or ambiguous')
            selected.append(_asset(matching[0], name, tag, maximum))
        return Release(version, tag, url, *selected)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise UpdateError('GitHub could not check for updates') from exc
    except (URLError, OSError, ValueError, UnicodeError, RecursionError) as exc:
        raise UpdateError('GitHub could not check for updates') from exc


def _checksums(payload):
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeError as exc:
        raise UpdateError('The checksum file is invalid') from exc
    values = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'([0-9a-fA-F]{64})[ \t]+\*?([^\r\n]+)', line)
        if not match or match[2] in values:
            raise UpdateError('The checksum file is invalid or ambiguous')
        values[match[2]] = match[1].lower()
    if ZIP_NAME not in values or EXE_NAME not in values:
        raise UpdateError('Required archive and executable checksums are missing')
    return values


def _verify_pe(path):
    size = path.stat().st_size
    with path.open('rb') as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b'MZ':
            raise UpdateError('The update is not a Windows executable')
        offset = struct.unpack_from('<I', header, 60)[0]
        if not 64 <= offset <= min(1024*1024, size-26):
            raise UpdateError('The Windows executable header is invalid')
        stream.seek(offset)
        pe = stream.read(26)
        if (pe[:4] != b'PE\0\0' or struct.unpack_from('<H', pe, 4)[0] != 0x8664
                or struct.unpack_from('<H', pe, 24)[0] != 0x20B
                or not struct.unpack_from('<H', pe, 22)[0] & 2):
            raise UpdateError('The update is not a Windows x64 executable')


def _extract_exe(archive, target, version, expected_hash, cancel_event):
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if not 1 <= len(entries) <= 512 or sum(item.file_size for item in entries) > MAX_UNPACKED:
            raise UpdateError('The archive exceeds its extraction limits')
        names, candidates = set(), []
        allowed = {EXE_NAME, 'Logitech-G-HUB-Profile-Indicator-'+version+'/'+EXE_NAME}
        for item in entries:
            name = item.filename
            parts = PurePosixPath(name).parts
            mode = item.external_attr >> 16
            if (not name or '\0' in item.orig_filename or '\\' in item.orig_filename
                    or '\\' in name or ':' in name or name.startswith('/')
                    or any(part in ('..', '.') for part in name.split('/'))
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or name.casefold() in names or item.flag_bits & 1):
                raise UpdateError('The archive contains an unsafe entry')
            names.add(name.casefold())
            if parts and parts[-1].casefold() == EXE_NAME.casefold():
                if name not in allowed or item.is_dir():
                    raise UpdateError('The executable has an unexpected archive path')
                candidates.append(item)
        if len(candidates) != 1 or not 64 <= candidates[0].file_size <= MAX_EXE:
            raise UpdateError('The archive must contain one bounded Windows executable')
        digest, count = hashlib.sha256(), 0
        with bundle.open(candidates[0]) as source, target.open('xb') as output:
            while True:
                _cancel(cancel_event)
                block = source.read(CHUNK)
                if not block:
                    break
                count += len(block)
                if count > MAX_EXE:
                    raise UpdateError('The executable exceeds its size limit')
                digest.update(block)
                output.write(block)
        if count != candidates[0].file_size or not hmac.compare_digest(digest.hexdigest(), expected_hash):
            raise UpdateError('The executable checksum does not match')
    _verify_pe(target)


def stage_update(release, folder=None, cancel_event=None):
    """Download and verify a release into a unique per-user staging directory."""
    if not isinstance(release, Release) or _version(release.version) != _version(release.tag):
        raise UpdateError('Invalid release selected')
    if release.url != REPO_URL+'/releases/tag/'+release.tag:
        raise UpdateError('Invalid release selected')
    for asset, name, maximum in ((release.archive, ZIP_NAME, MAX_ARCHIVE),
                                  (release.checksums, SUMS_NAME, MAX_CHECKSUMS)):
        if not isinstance(asset, Asset):
            raise UpdateError('Invalid release asset selected')
        _asset_url(asset.url, release.tag, name)
        if (asset.name != name or type(asset.size) is not int or not 0 < asset.size <= maximum
                or not isinstance(asset.sha256, str) or not _HEX.fullmatch(asset.sha256)):
            raise UpdateError('Invalid release asset selected')
    if folder is None and not os.environ.get('LOCALAPPDATA'):
        raise UpdateError('The per-user update folder is unavailable')
    root = (Path(folder) if folder is not None else
            Path(os.environ['LOCALAPPDATA'])/'GHubIndicator'/'updates').resolve()
    _cancel(cancel_event)
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='download-', dir=root) as temporary:
            work = Path(temporary)
            sums, sums_hash = _transfer(release.checksums.url, MAX_CHECKSUMS,
                expected=release.checksums.size, asset=True, cancel_event=cancel_event)
            if not hmac.compare_digest(sums_hash, release.checksums.sha256):
                raise UpdateError('The checksum asset does not match GitHub')
            expected = _checksums(sums)
            if not hmac.compare_digest(expected[ZIP_NAME], release.archive.sha256):
                raise UpdateError('The archive checksums disagree')
            archive = work/'release.zip'
            with archive.open('xb') as target:
                _, digest = _transfer(release.archive.url, MAX_ARCHIVE,
                    expected=release.archive.size, target=target, asset=True, cancel_event=cancel_event)
            if not hmac.compare_digest(digest, release.archive.sha256):
                raise UpdateError('The archive checksum does not match GitHub')
            exe = work/EXE_NAME
            _extract_exe(archive, exe, release.version, expected[EXE_NAME], cancel_event)
            _cancel(cancel_event)
            staged = Path(tempfile.mkdtemp(prefix=release.version+'-', dir=root))
            try:
                destination = staged/EXE_NAME
                exe.replace(destination)
            except OSError:
                staged.rmdir()
                raise
            return StagedUpdate(destination, release.version, expected[EXE_NAME])
    except (URLError, OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise UpdateError('The update could not be downloaded or staged') from exc
