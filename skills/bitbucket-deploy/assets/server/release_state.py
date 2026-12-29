"""Protocol 2. Import in a trusted, single-target Linux release service; never install in an upload area.
A site adapter must observe live slot+tree, prepare immutable releases, atomically switch and probe.
See references/release-v2.md. No network listener, privileged installation or auto-registration."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from contextlib import contextmanager

from authorize_release import authorize, identify, uuid
from verify_upload import check_step

FIELDS = ('protocol', 'repository', 'environment', 'scope', 'branch', 'manual_selector', 'commands')
CODES = {'STALE_COMMIT', 'BASELINE_MISMATCH', 'ARTIFACT_MISMATCH', 'AUTH_REJECTED',
         'PROTOCOL_MISMATCH', 'ROLLED_BACK', 'RECOVERY_PENDING', 'ROLLBACK_FAILED', 'UNKNOWN_RESULT'}


class Halt(RuntimeError):
    pass


def need(ok, code='BASELINE_MISMATCH'):
    if not ok:
        raise Halt(code)


def contract(policy):
    raw = {k: policy[k] for k in FIELDS}
    return hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def valid(value, pattern):
    return isinstance(value, str) and bool(re.fullmatch(pattern, value))


def number(value):
    return valid(value, r'[1-9][0-9]{0,15}')


def sha(value):
    return valid(value, '[a-f0-9]{40}')


def digest(value):
    return valid(value, '[a-f0-9]{64}')


def run_id(value):
    return valid(value, r'\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}')


def sync_dir(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save(path, value, public=False):
    data = value if isinstance(value, bytes) else (json.dumps(value, sort_keys=True) + '\n').encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            if public:
                os.chmod(tmp, 0o644)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def load(path):
    need(not path.is_symlink() and path.is_file())
    return json.loads(path.read_bytes())


def slot(row):
    return row['slot'], row['tree']


def checked_slot(value):
    key, tree = value
    need(valid(key, r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}') and digest(tree))
    return key, tree


def failed(code, env, build, commit, run):
    need(code in CODES and valid(env, r'[a-z][a-z0-9_-]{0,47}') and number(str(build))
         and sha(commit) and run_id(run), 'UNKNOWN_RESULT')
    return f'FAILED {env} {build} {commit} {run} {code}\n'.encode('ascii')


class ReleaseState:
    """One private durable root per target. status/ and results/ are server-writable, client read-only."""
    def __init__(self, policy, root, status, results, site):
        self.p = policy
        need(policy['protocol'] == 2 and policy['contract'] == contract(policy), 'PROTOCOL_MISMATCH')
        self.keep = policy.get('retention', 20)
        need(type(self.keep) is int and 2 <= self.keep <= 1000, 'PROTOCOL_MISMATCH')
        self.bound = {k: policy[k] for k in ('protocol', 'repository', 'branch', 'scope', 'environment', 'contract')}
        self.root, self.status, self.results = map(Path, (root, status, results))
        for d in (self.root, self.status, self.results):
            need(d.is_dir() and not d.is_symlink())
            if os.name == 'posix':
                need(d.stat().st_uid == os.geteuid() and not d.stat().st_mode & (0o077 if d == self.root else 0o022))
        areas = [p.resolve(strict=True) for p in (self.root, self.status, self.results)]
        for i, directory in enumerate(areas):
            need(all(not directory.is_relative_to(other) and not other.is_relative_to(directory)
                     for other in areas[i+1:]), 'PROTOCOL_MISMATCH')
        self.current = self.root / 'current.json'
        self.pending = self.root / 'pending.json'
        self.snapshot = self.status / 'accepted.json'
        self.site = site

    @contextmanager
    def lock(self):
        with (self.root / 'release.lock').open('a+b') as f:
            if os.name == 'posix':
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:  # For offline rehearsal only.
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            yield

    def _observe(self, row, code='BASELINE_MISMATCH'):
        need(checked_slot(self.site.live()) == checked_slot(slot(row)), code)
        need(self.site.healthy(slot(row)) is True, code)
        need(self.site.live() == slot(row), code)

    def _expose(self, row):
        # Never expose private paths or callback/exception text to the uploader.
        keys = ('state', 'tree', 'history', 'build', 'commit', 'marker', 'base',
                'run', 'digest', 'success', 'initialized')
        save(self.snapshot, {**self.bound, **{k: row[k] for k in keys if k in row},
                             'checked_at': int(time.time())}, True)

    def _receipt(self, row):
        return self.results / ('b' + row['build'] + '-' + row['commit'] + '.txt')

    def _ok(self, row):
        return ('OK {environment} {build} {commit} {run} {digest}\n'.format(**row)).encode('ascii')

    def _proof(self, row):
        need(all(row[k] == self.bound[k] for k in self.bound if k != 'contract'))
        checked_slot(slot(row))
        need(type(row['history']) is int and digest(row.get('contract'))
             and 'pending' not in row and 'drift' not in row)
        if row['state'] == 'bootstrap':
            need(row['initialized'] is True and row['history'] == 0 and row['build'] == '0'
                 and row['commit'] == 'bootstrap' and not any(k in row for k in ('marker','base','run','digest','success')))
            return
        need(row['state'] == 'accepted' and 'initialized' not in row and number(row['build']) and sha(row['commit']) and
             digest(row['digest']) and run_id(row['run']) and row['success'] is True)
        need((row['history'] == 1 and row['marker'] == '0' and row['base'] == 'bootstrap') or
             (row['history'] > 1 and number(row['marker']) and int(row['marker']) < int(row['build']) and sha(row['base'])))

    def _active(self):
        need(not self.pending.exists(), 'RECOVERY_PENDING')
        row = load(self.current)
        self._proof(row)
        initial = load(self.root / 'initialized.json')['initial']
        self._proof(initial)
        need(load(self.root / 'last.json') == row)
        if row['state'] == 'bootstrap':
            need(initial == row and not any(self.root.glob('verified-*.json')))
        else:
            need(row['history'] >= initial['history'] and int(row['build']) >= int(initial['build']))
            if row['history'] == initial['history']:
                need(row == initial)
        if row['state'] == 'accepted':
            need(self._receipt(row).read_bytes() == self._ok(row))
            need(load(self.root / ('verified-' + row['build'] + '.json')) == row)
        self._observe(row)
        return row

    def initialize(self, verify_history, prior=None):
        """Explicit operator migration only. verify_history must inspect independent records and the live site.
        None means a confirmed first takeover. Never call initialize as error recovery."""
        with self.lock():
            need(not any(p.name != 'release.lock' for p in self.root.iterdir()) and not self.snapshot.exists()
                 and not any(self.results.iterdir()))
            key, tree = checked_slot(self.site.live())
            need(verify_history(self.bound.copy(), prior, (key, tree)) is True)
            if prior is None:
                row = dict(self.bound, state='bootstrap', initialized=True, history=0, build='0',
                           commit='bootstrap', slot=key, tree=tree)
            else:
                row = dict(prior)
                need(row['state'] == 'accepted' and all(row[k] == self.bound[k] for k in self.bound))
            self._proof(row)
            self._observe(row)
            save(self.root / 'initialized.json', {'initial': row})
            if prior is not None:
                self._record(row)
            save(self.current, row)
            save(self.root / 'last.json', row)
            self._expose(row)
            return row

    def refresh(self):
        """Operator/preflight refresh. A failed probe must invalidate the old public record."""
        with self.lock():
            try:
                row = self._active()
            except Exception:
                self._expose({'state': 'pending' if self.pending.exists() else 'drift'})
                raise
            self._expose(row)

    def _record(self, row):
        self._proof(row)
        record = self.root / ('verified-' + row['build'] + '.json')
        if record.exists():
            need(load(record) == row)
        else:
            save(record, row)
        receipt = self._receipt(row)
        if receipt.exists():
            need(not receipt.is_symlink() and receipt.read_bytes() == self._ok(row))
        else:
            save(receipt, self._ok(row), True)

    def _finish(self, tx, committed):
        row = tx['after'] if committed else tx['before']
        self._observe(row, 'RECOVERY_PENDING')
        if committed:
            self._record(row)
        else:
            after = tx['after']
            code = failed('ROLLED_BACK', self.p['environment'], after['build'], after['commit'], after['run'])
            path = self._receipt(after)
            if path.exists():
                need(path.read_bytes() == code)
            else:
                save(path, code, True)
        save(self.root / 'last.json', row)
        self.pending.unlink()
        sync_dir(self.root)
        self._expose(row)

    def _recover(self):
        tx = load(self.pending)
        old, new = tx['before'], tx['after']
        self._proof(old)
        self._proof(new)
        need(new['marker'] == old['build'] and new['base'] == old['commit'] and
             new['history'] == old['history'] + 1 and old['slot'] != new['slot'], 'RECOVERY_PENDING')
        current = load(self.current)
        need(current in (old, new), 'RECOVERY_PENDING')
        live = self.site.live()
        if current == old and live == slot(new):
            need(self.site.available(slot(old)) is True, 'ROLLBACK_FAILED')
            self.site.switch(slot(old))
        self._observe(current, 'RECOVERY_PENDING' if current == new else 'ROLLBACK_FAILED')
        self._finish(tx, current == new)
        return 'ACCEPTED' if current == new else 'ROLLED_BACK'

    def recover(self):
        with self.lock():
            if self.pending.exists():
                return self._recover()
            row = self._active()
            self._expose(row)
            return 'CLEAN'

    def _check_request(self, request, row, n, commit, run):
        need(isinstance(request, dict) and set(request) == {'protocol','run','marker','base','tree','plan','contract'}
             and type(request['protocol']) is int, 'PROTOCOL_MISMATCH')
        need(request['protocol'] == 2 and request['contract'] == self.p['contract'], 'PROTOCOL_MISMATCH')
        need(request['run'] == run and type(n) is int and number(str(n)) and int(row['build']) < n and
             run_id(run) and sha(commit) and request['plan'] in ('smart','manual'))
        need((request['marker'], request['base'], request['tree']) == (row['build'], row['commit'], row['tree']))
        need(request['plan'] == 'manual' or (row['state'] == 'accepted' and row['commit'] != commit))

    def publish(self, get, request, run, step, n, commit, private_archive):
        """Caller supplies a private immutable copy and authenticated API client. No SFTP-provided code."""
        with self.lock():
            old = self._active()
            self._check_request(request, old, n, commit, run)
            need(not os.path.lexists(self._receipt({'build':str(n), 'commit':commit})))
            expected = authorize(self.p, get, self.root, run, step, n, commit, private_archive)
            # The adapter verifies extraction, payload type, isolation and health before returning.
            key, tree = checked_slot(self.site.prepare(n, private_archive, expected))
            need(key != old['slot'] and self.site.available((key, tree)) is True, 'ARTIFACT_MISMATCH')
            after = dict(self.bound, state='accepted', build=str(n), commit=commit, history=old['history'] + 1,
                         tree=tree, slot=key, success=True, run=run, digest=expected, marker=old['build'], base=old['commit'])
            self._proof(after)
            need(not self._receipt(after).exists() and self._active() == old)
            need(identify(self.p, get, run, n, commit) == load(self.root / f'{n}.used')['identity'], 'STALE_COMMIT')
            tx = {'before': old, 'after': after}
            save(self.pending, tx)
            self._expose({'state': 'pending'})
            try:
                self.site.switch(slot(after))
                self._observe(after)
                save(self.current, after)  # durable commit point
                self._finish(tx, True)
            except Exception as error:
                if not self.pending.exists():
                    raise Halt('UNKNOWN_RESULT') from error
                try:
                    outcome = self._recover()
                except Exception as failure:
                    raise Halt('ROLLBACK_FAILED' if str(failure) == 'ROLLBACK_FAILED' else 'RECOVERY_PENDING') from failure
                if outcome != 'ACCEPTED':
                    raise Halt('ROLLED_BACK') from error
            return after

    def handle(self, get, request, run, step, n, commit, private_archive):
        """Service entry. Report a final rejection only for a verified running workflow and its upload.
        An untrusted caller must not reserve a future build number by causing a public failure."""
        try:
            return self.publish(get, request, run, step, n, commit, private_archive)
        except (ValueError, Halt) as exc:
            reason = str(exc)
            if isinstance(exc, Halt):
                code = reason if reason in CODES else 'UNKNOWN_RESULT'
            elif reason in ('Stale or unexpected commit', 'Run changed'):
                code = 'STALE_COMMIT'
            elif reason in ('Missing manual approval', 'Approval invalid or expired', 'Initiator not allowed'):
                code = 'AUTH_REJECTED'
            elif reason in ('Archive digest mismatch', 'Invalid archive', 'missing, ambiguous or mismatched upload record'):
                code = 'ARTIFACT_MISMATCH'
            else:
                code = 'UNKNOWN_RESULT'
            if code in ('BASELINE_MISMATCH','ARTIFACT_MISMATCH','PROTOCOL_MISMATCH','AUTH_REJECTED'):
                with self.lock():
                    # Re-check under lock: a successful or pending request always wins.
                    try:
                        identity = identify(self.p, get, run, n, commit)
                        path = '/pipelines/' + uuid(run) + '/steps/' + uuid(step)
                        commands = check_step(get(path), run, step)
                        need(commands == self.p['commands'] and request.get('run') == run)
                        row = self._active()
                        need(n > int(row['build']) and identity['run'] == run)
                        receipt = self._receipt(dict(build=str(n), commit=commit))
                        if not os.path.lexists(receipt):
                            save(receipt, failed(code, self.p['environment'], n, commit, run), True)
                    except Exception:
                        raise Halt('UNKNOWN_RESULT') from exc
            raise Halt(code) from exc

    def retention(self, *, apply=False):
        """Call after confirmed success. The adapter owns immutable slots, never delete by directory age."""
        with self.lock():
            current = self._active()
            verified = {}
            for f in self.root.glob('verified-*.json'):
                try:
                    row = load(f)
                    self._proof(row)
                    if (row['state'] == 'accepted' and f.name == 'verified-' + row['build'] + '.json'
                            and self._receipt(row).read_bytes() == self._ok(row)):
                        verified[row['build']] = row
                except (ValueError, KeyError, TypeError, OSError, Halt):
                    continue
            chain, item = [], current
            while item['build'] in verified and item == verified[item['build']]:
                chain.append(item)
                prior = verified.get(item['marker'])
                if not prior or prior['commit'] != item['base'] or prior['history'] + 1 != item['history']:
                    break
                item = prior
            protected = {v['slot'] for v in chain[:self.keep]}
            plan = []
            for row in chain[self.keep:]:
                if row['slot'] in protected or self.site.available(slot(row)) is not True:
                    continue
                plan.append(row['build'])
                if apply:
                    need(self._active() == current)
                    self.site.discard(slot(row))
            return plan
