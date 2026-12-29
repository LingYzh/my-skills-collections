"""Linux release-service component. Use a trusted policy and private, persistent state directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from verify_upload import verify_upload


def require(condition, message):
    if not condition:
        raise ValueError(message)


def uuid(value):
    require(isinstance(value, str) and re.fullmatch(
        r'\{[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}', value), 'Invalid UUID')
    return quote(value, safe='')


def authorization(policy):
    """Old installed policies without a mode required a grant. Never relax them on upgrade."""
    mode = policy.get('authorization', 'per_run')
    require(mode in ('direct', 'allowlist', 'allowlist_or_approval', 'per_run'), 'Unknown authorization mode')
    members = policy.get('allowed_creators', [])
    require(isinstance(members, list), 'Invalid allowed_creators')
    if mode in ('allowlist', 'allowlist_or_approval'):
        require(members, 'An allowlist cannot be empty')
        for member in members:
            uuid(member)
        require(len(set(m.lower() for m in members)) == len(members), 'Duplicate initiator')
    else:
        require('allowed_creators' not in policy, 'Unexpected allowlist')
    return mode, {m.lower() for m in members}


def decision(policy, identity):
    mode, members = authorization(policy)
    if mode == 'direct':
        return 'direct'
    if identity['creator'].lower() in members:
        return 'allowlist'
    require(mode != 'allowlist', 'Initiator not allowed')
    return 'per_run'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LogRedirect(HTTPRedirectHandler):
    """Bitbucket may redirect step logs to a temporary download URL. Never forward API credentials."""
    max_redirections = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        require(dest.scheme == 'https' and dest.hostname and dest.username is None and dest.password is None,
                'Unsafe step log redirect')
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header('Authorization')
            redirected.remove_header('Cookie')
        return redirected


def client(policy):
    repo = policy['repository']
    require(re.fullmatch(r'[\w.-]+/[\w.-]+', repo, re.ASCII)
            and all(part not in ('.', '..') for part in repo.split('/')), 'Bad repository')
    root = 'https://api.bitbucket.org/2.0/repositories/' + repo
    token = os.environ['BITBUCKET_READ_TOKEN']
    require(token.strip(), 'Missing server API access')
    opener = build_opener(NoRedirect())
    logs = build_opener(LogRedirect())

    def get(path, raw=False):
        request = Request(root + path)
        request.add_unredirected_header('Authorization', 'Bearer ' + token)
        reader = logs if raw and path.endswith('/log') else opener
        with reader.open(request, timeout=15) as response:
            data = response.read(4_000_001)
            require(response.status == 200 and len(data) <= 4_000_000, 'Incomplete or oversized API result')
        return data if raw else json.loads(data)

    return get


def identify(policy, get, run_id, number, sha, actor=None):
    require(type(number) is int and number > 0 and re.fullmatch('[a-f0-9]{40}', sha), 'Invalid build identity')
    path = '/pipelines/' + uuid(run_id)
    run = get(path)
    target = run['target']
    branch = policy['branch']
    require(run['uuid'] == run_id and run['build_number'] == number and
            target['ref_type'] == 'branch' and target['ref_name'] == branch and
            run['state']['name'] == 'IN_PROGRESS', 'Wrong run, branch or state')
    require(target['commit']['hash'] == sha == get('/refs/branches/' + quote(branch, safe=''))['target']['hash'],
            'Stale or unexpected commit')
    trigger = run['trigger']
    selector = target['selector']
    kind = (trigger['name'], trigger['type'], selector['type'], selector['pattern'])
    # Existing policies pin the legacy key. An explicit key replaces it, never adds a second alias.
    manual_key = policy.get('manual_selector', 'release-' + policy['scope'])
    require(isinstance(manual_key, str) and manual_key.strip() and manual_key.isprintable()
            and manual_key == manual_key.strip(), 'Invalid manual selector')
    require(kind == ('MANUAL', 'pipeline_trigger_manual', 'custom', manual_key),
            'Only the approved manual custom route may publish')
    creator = run['creator']['uuid']
    uuid(creator)
    # The API client is pinned to the repository. Never use a caller-supplied actor for access.
    if 'authorization' in policy:
        require(run['creator'].get('type') == 'user' and
                (run.get('repository') or {}).get('full_name') == policy['repository'],
                'Unexpected repository or initiator type')
    if actor is not None:
        require(actor == creator, 'Unexpected initiator')
    return dict(repository=policy['repository'], environment=policy['environment'], scope=policy['scope'],
                branch=branch, build=number, commit=sha, run=run_id, creator=creator,
                policy=hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest())


def private(path, directory=False):
    info = path.lstat()
    require((stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
            and info.st_uid == os.geteuid() and not info.st_mode & 0o077, 'Unsafe approval state')


def write_once(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def approve(policy, get, state, run_id, number, sha, actor):
    """Operator-only action. Call after checking the requested run and the initiator."""
    private(state, True)
    require(type(number) is int and number > 0, 'Invalid build number')
    uuid(actor)
    identity = identify(policy, get, run_id, number, sha, actor)
    require(decision(policy, identity) == 'per_run', 'This run does not accept individual approval')
    require(not (state / f'{number}.used').exists(), 'Build already consumed')
    write_once(state / f'{number}.grant', dict(identity=identity, issued=int(time.time())))


def authorize(policy, get, state, run_id, step_id, number, sha, archive):
    """Call under the application/environment lock on a private, immutable archive before switching."""
    private(state, True)
    require(type(number) is int and number > 0, 'Invalid build number')
    used = state / f'{number}.used'
    require(not used.exists(), 'Build already consumed')
    identity = identify(policy, get, run_id, number, sha)
    route = decision(policy, identity)
    path = '/pipelines/' + uuid(run_id) + '/steps/' + uuid(step_id)
    step = get(path)
    log = get(path + '/log', raw=True)
    expected = verify_upload(step, log, policy, run_id, step_id, number, sha)
    digest = hashlib.sha256()
    require(not archive.is_symlink() and archive.is_file() and archive.stat().st_size, 'Invalid archive')
    with archive.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    require(expected == digest.hexdigest(), 'Archive digest mismatch')
    require(identify(policy, get, run_id, number, sha) == identity, 'Run changed')
    if route == 'per_run':
        grant = state / f'{number}.grant'
        require(grant.exists(), 'Missing manual approval')
        private(grant)
        record = json.loads(grant.read_bytes())
        require(record['identity'] == identity and type(record['issued']) is int
                and 0 <= time.time() - record['issued'] < 1800, 'Approval invalid or expired')
    write_once(used, dict(identity=identity, digest=expected, authorization=route, consumed=int(time.time())))
    return expected


def load_policy(path):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), 'Duplicate policy key')
        return dict(pairs)
    policy = json.loads(path.read_bytes(), object_pairs_hook=unique)
    authorization(policy)
    return policy


def main():
    cli = argparse.ArgumentParser(description='Approve one in-progress manual release. Does not deploy.')
    cli.add_argument('--policy', type=Path, required=True)
    cli.add_argument('--state', type=Path, required=True)
    cli.add_argument('--run', required=True)
    cli.add_argument('--build', required=True, type=int)
    cli.add_argument('--commit', required=True)
    cli.add_argument('--actor', required=True)
    args = cli.parse_args()
    policy = load_policy(args.policy)
    approve(policy, client(policy), args.state, args.run, args.build, args.commit, args.actor)
    print('Manual release approved for 30 minutes, build', args.build)


if __name__ == '__main__':
    main()
