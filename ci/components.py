"""Lock, fetch and verify component sources. Run from the core repository root."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

LOCK = Path('components.lock.json')
LANG = 'luci-i18n-tpac-zh-cn'
ID = 'tpac-device-identification'
DASH = 'luci-app-tpac-vantage-dashboard'
MAP = 'luci-app-tpac-floorplan'
NAMES = (LANG, ID, DASH, MAP)


def git(repo, *args, **kwargs):
    return subprocess.check_output(['git', '-C', str(repo), *args], **kwargs)


def files(repo, rev):
    raw = git(repo, 'archive', '--format=tar', rev)
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for item in tar:
            if item.isdir():
                continue
            if not item.isfile() or Path(item.name).is_absolute() or '..' in Path(item.name).parts:
                raise ValueError(item.name)
            yield item.name, bool(item.mode & 0o111), tar.extractfile(item).read()


def digest(entries):
    # Git archive metadata vary between build hosts.
    h = hashlib.sha256()
    for name, executable, data in sorted(entries):
        h.update(name.encode() + b'\0' + bytes([executable]) + hashlib.sha256(data).digest())
    return h.hexdigest()


def pin(name, repo, revision, version):
    rev = git(repo, 'rev-parse', '--verify', revision + '^{commit}').decode().strip()
    entries = list(files(repo, rev))
    if name == MAP and version == 'source-only':
        version = None
    elif not any(key == 'ci/build.sh' for key, _, _ in entries):
        raise ValueError('Missing ci/build.sh for ' + name)
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    lock[name] = dict(commit=rev, version=version, sha256=digest(entries))
    LOCK.write_text(json.dumps(lock, indent=2, sort_keys=True) + '\n')


def failure_reason(error):
    # Never print raw Git diagnostics: remote URLs or headers may contain credentials.
    if isinstance(error, subprocess.TimeoutExpired):
        return 'timeout'
    message = (error.stderr or b'').lower()
    for pattern, reason in (
        (b'job token', 'job token access denied'),
        (b'certificate', 'TLS certificate verification failed'),
        (b'could not resolve', 'DNS lookup failed'),
        (b'failed to connect', 'connection failed'),
        (b'not our ref', 'pinned revision not available'),
        (b'authentication failed', 'authentication failed'),
        (b'403', 'HTTP 403'),
        (b'404', 'HTTP 404'),
        (b'not found', 'project or access not found'),
        (b'could not read password', 'credential helper unavailable'),
    ):
        if pattern in message:
            return reason
    return f'git exit {error.returncode}'


def download(name, rev):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    with tempfile.TemporaryDirectory() as temp:
        if os.environ.get('GITLAB_CI') == 'true':
            host = os.environ['CI_SERVER_URL']
            if not host.startswith('https://'):
                raise ValueError('HTTPS required')
            if Path('ci/gitlab-ca.pem').is_file():
                env['GIT_SSL_CAINFO'] = str(Path('ci/gitlab-ca.pem').resolve())
            helper = Path(temp) / 'ask'
            helper.write_text('#!/bin/sh\nprintf "%s\\n" "$CI_JOB_TOKEN"\n')
            helper.chmod(0o700)
            env['GIT_ASKPASS'] = str(helper)
            url = host.replace('https://', 'https://gitlab-ci-token@', 1)
        elif os.environ.get('GITHUB_ACTIONS') == 'true':
            url = 'https://github.com'
        else:
            # Local builds fetch from the same host and namespace as the origin.
            origin = git('.', 'remote', 'get-url', 'origin').decode().strip()
            match = re.fullmatch(r'(https://[^/]+/|git@[^:]+:)ChristianSwift/luci-app-tpac(?:\.git)?/?', origin)
            if not match:
                raise SystemExit('Expected a ChristianSwift/luci-app-tpac HTTPS or SSH origin')
            url = match[1]
        git(temp, 'init', '-q')
        try:
            git(temp, '-c', 'http.followRedirects=false', 'fetch', '-q', '--no-tags',
                '--depth=1', (url if url.endswith(('/', ':')) else url + '/') + 'ChristianSwift/' + name + '.git', rev,
                timeout=60, env=env, stderr=subprocess.PIPE)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise SystemExit(f'{name}: direct fetch failed ({failure_reason(error)})') from None
        if git(temp, 'rev-parse', 'FETCH_HEAD').decode().strip() != rev:
            raise ValueError('Unexpected revision')
        return list(files(temp, rev))


def extract(name, dest):
    record = json.loads(LOCK.read_text())[name]
    rev = record['commit']
    if not re.fullmatch('[0-9a-f]{40}', rev):
        raise ValueError(name)
    entries = download(name, rev)
    if digest(entries) != record['sha256']:
        raise ValueError('Component digest mismatch ' + name)
    if record['version'] is None:
        if name != MAP or not any(key == 'prototype/index.html' for key, _, _ in entries):
            raise ValueError('Invalid source-only component ' + name)
        print(name, 'remote', rev, 'source-only', flush=True)
        return
    print(name, 'remote', rev, record['version'], flush=True)
    dest.mkdir(parents=True, exist_ok=False)
    for key, executable, data in entries:
        if Path(key).is_absolute() or '..' in Path(key).parts:
            raise ValueError(key)
        path = dest / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as output:
            output.write(data)
        path.chmod(0o755 if executable else 0o644)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest='cmd', required=True)
    add = subs.add_parser('pin')
    add.add_argument('name', choices=NAMES)
    add.add_argument('repo')
    add.add_argument('revision')
    add.add_argument('version')
    get = subs.add_parser('prepare')
    get.add_argument('dest', type=Path)
    args = parser.parse_args()
    if args.cmd == 'pin':
        pin(args.name, args.repo, args.revision, args.version)
    else:
        keys = set(json.loads(LOCK.read_text()))
        if keys != set(NAMES):
            raise SystemExit('Missing or unexpected component')
        for key in sorted(keys):
            extract(key, args.dest / key)
