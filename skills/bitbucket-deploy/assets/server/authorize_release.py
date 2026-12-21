"""Linux release-service component. Use a trusted policy and private, persistent state directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPRedirectHandler

from verify_upload import verify_upload


def require(condition, message):
    if not condition:
        raise ValueError(message)


def uuid(value):
    require(isinstance(value, str) and re.fullmatch(
        r'\{[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}', value), 'Invalid UUID')
    return quote(value, safe='')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def client(policy):
    repo = policy['repository']
    require(re.fullmatch(r'[\w.-]+/[\w.-]+', repo, re.ASCII)
            and all(part not in ('.', '..') for part in repo.split('/')), 'Bad repository')
    root = 'https://api.bitbucket.org/2.0/repositories/' + repo
    token = os.environ['BITBUCKET_READ_TOKEN']
    require(token.strip(), 'Missing server API access')
    opener = build_opener(NoRedirect())

    def get(path, raw=False):
        request = Request(root + path, headers={'Authorization': 'Bearer ' + token})
        with opener.open(request, timeout=15) as response:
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
    manual = kind == ('MANUAL', 'pipeline_trigger_manual', 'custom', 'release-' + policy['scope'])
    if manual:
        creator = run['creator']['uuid']
        uuid(creator)
        if actor is not None:
            require(actor == creator, 'Unexpected initiator')
    else:
        require(actor is None and kind == ('PUSH', 'pipeline_trigger_push', 'branches', branch),
                'Unexpected trigger or selector')
        creator = None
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
    require(not (state / f'{number}.used').exists(), 'Build already consumed')
    write_once(state / f'{number}.grant', dict(identity=identity, issued=int(time.time())))


def authorize(policy, get, state, run_id, step_id, number, sha, archive):
    """Call under the application/environment lock on a private, immutable archive before switching."""
    private(state, True)
    require(type(number) is int and number > 0, 'Invalid build number')
    used = state / f'{number}.used'
    require(not used.exists(), 'Build already consumed')
    identity = identify(policy, get, run_id, number, sha)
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
    if identity['creator']:
        grant = state / f'{number}.grant'
        require(grant.exists(), 'Missing manual approval')
        require(grant.exists(), 'Missing manual approval')
        private(grant)
        record = json.loads(grant.read_bytes())
        require(record['identity'] == identity and type(record['issued']) is int
                and 0 <= time.time() - record['issued'] < 1800, 'Approval invalid or expired')
    write_once(used, dict(identity=identity, digest=expected, consumed=int(time.time())))
    return expected


def main():
    cli = argparse.ArgumentParser(description='Approve one in-progress manual release. Does not deploy.')
    cli.add_argument('--policy', type=Path, required=True)
    cli.add_argument('--state', type=Path, required=True)
    cli.add_argument('--run', required=True)
    cli.add_argument('--build', required=True, type=int)
    cli.add_argument('--commit', required=True)
    cli.add_argument('--actor', required=True)
    args = cli.parse_args()
    policy = json.loads(args.policy.read_bytes())
    approve(policy, client(policy), args.state, args.run, args.build, args.commit, args.actor)
    print('Manual release approved for 30 minutes, build', args.build)


if __name__ == '__main__':
    main()
