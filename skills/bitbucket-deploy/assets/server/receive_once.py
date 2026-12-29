"""Trusted Linux service integration. Read exactly one published request, never scan or run data from SFTP.
The caller owns the policy, ReleaseState instance, Bitbucket API reader and pinned directories."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from release_state import need, run_id


def load_unique(raw):
    def pairs(values):
        need(len(values) == len(dict(values)), 'PROTOCOL_MISMATCH')
        return dict(values)
    value = json.loads(raw, object_pairs_hook=pairs)
    need(isinstance(value, dict), 'PROTOCOL_MISMATCH')
    return value


def copy_in(folder_fd, name, limit, stream=None):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
    with os.fdopen(fd, 'rb') as src:
        before = os.fstat(fd)
        need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and
             0 < before.st_size <= limit, 'ARTIFACT_MISMATCH')
        data = src.read(limit + 1)
        after = os.fstat(fd)
        need(len(data) == before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns,
             'ARTIFACT_MISMATCH')
        if stream is not None:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        else:
            return data


def receive(state, get, incoming, requests, filename):
    """Call only for a .request finalized by rename. The caller handles the queue and retains evidence."""
    match = re.fullmatch(r'(b([1-9][0-9]{0,15})-([a-f0-9]{40}))\.request', filename)
    need(match is not None, 'PROTOCOL_MISMATCH')
    key, number, commit = match.groups()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for root in (incoming, requests):
        need(root.resolve(strict=True) == root and root.is_dir() and not root.is_symlink())
    protected = [state.root, state.results, state.status]
    if getattr(state.site, 'root', None) is not None:
        protected.append(Path(state.site.root))
    areas = [incoming, requests] + [p.resolve(strict=True) for p in protected]
    for i, directory in enumerate(areas):
        for other in areas[i+1:]:
            need(not directory.is_relative_to(other) and not other.is_relative_to(directory),
                 'PROTOCOL_MISMATCH')
    queue = os.open(requests, flags)
    try:
        request = load_unique(copy_in(queue, filename, 4096))
    finally:
        os.close(queue)
    base = os.open(incoming, flags)
    try:
        release = os.open(key, flags, dir_fd=base)
    finally:
        os.close(base)
    with tempfile.TemporaryDirectory(prefix='verified-', dir=state.root) as tmp:
        archive = Path(tmp)/'app.tar.gz'
        try:
            manifest = load_unique(copy_in(release, 'upload.json', 4096))
            need(set(manifest) == {'pipeline_uuid', 'step_uuid'} and
                 all(run_id(v) for v in manifest.values()) and request.get('run') == manifest['pipeline_uuid'],
                 'AUTH_REJECTED')
            identity = copy_in(release, 'identity.txt', 4096).decode('ascii').split()
            need(len(identity) == 4 and identity[:3] == [state.p['repository'], commit, number]
                 and identity[-1] in ('web','php','java') and
                 state.p['commands'] == ['sh ci/upload-artifact.sh ' + state.p['environment'] + ' ' + identity[-1]],
                 'ARTIFACT_MISMATCH')
            with archive.open('xb') as target:
                os.fchmod(target.fileno(), 0o600)
                copy_in(release, 'app.tar.gz', 64 * 1024 * 1024, target)
        finally:
            os.close(release)
        # The Bitbucket service record, not a checksum sent beside the archive, authenticates its bytes.
        return state.handle(get, request, manifest['pipeline_uuid'], manifest['step_uuid'],
                            int(number), commit, archive)
