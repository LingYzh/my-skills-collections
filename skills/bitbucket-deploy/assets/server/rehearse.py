"""Offline drill. Uses only a new temporary tree, a simulated site and fake API. No arguments or credentials."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import release_state as rs
import authorize_release as auth

RUN, STEP, USER = ['{' + n * 8 + ('-' + n * 4) * 3 + '-' + n * 12 + '}' for n in '123']
SHA = 'a' * 40


class PowerLoss(BaseException):
    pass


class FakeSite:
    def __init__(self):
        self.old = ('old', '1' * 64)
        self.version = self.old
        self.slots = {self.old}
        self.bad = set()
        self.crash = False

    def live(self):
        return self.version

    def healthy(self, slot):
        return self.live() == slot and slot[0] not in self.bad

    def prepare(self, n, archive, expected):
        if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
            raise ValueError('Unexpected artifact')
        candidate = (f'r{n}', '2' * 64)
        self.slots.add(candidate)
        return candidate

    def available(self, slot):
        return slot in self.slots

    def switch(self, slot):
        if not self.available(slot):
            raise RuntimeError('Unavailable')
        self.version = slot
        if self.crash:
            self.crash = False
            raise PowerLoss()

    def discard(self, slot):
        if slot == self.version:
            raise RuntimeError('Refusing to discard live version')
        self.slots.remove(slot)


class Drill(unittest.TestCase):
    def setUp(self):
        if os.name == 'nt':
            # Real POSIX ownership is tested on Linux. Only the offline Windows fixture uses a substitute.
            check = patch.object(auth, 'private', lambda p, directory=False: None)
            check.start()
            self.addCleanup(check.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        dirs = [root / name for name in ('private', 'status', 'results')]
        for d in dirs:
            d.mkdir(mode=0o700)
        self.archive = root / 'sample.bin'
        self.archive.write_bytes(b'fixture')
        self.digest = hashlib.sha256(b'fixture').hexdigest()
        self.p = dict(repository='sample/app', branch='main', scope='site-demo', environment='test',
                      manual_selector='发布测试环境', commands=['sh ci/upload-artifact.sh test web'],
                      protocol=2, authorization='direct')
        self.p['contract'] = rs.contract(self.p)
        self.site = FakeSite()
        self.store = rs.ReleaseState(self.p, *dirs, self.site)
        self.old = self.store.initialize(lambda *_: True)
        self.head = SHA
        self.trigger = 'MANUAL'
        self.n = 1

    def get(self, path, raw=False):
        if path.startswith('/refs/'):
            return {'target': {'hash': self.head}}
        if raw:
            return f'ARTIFACT_UPLOAD_V1 test {self.n} {SHA} {self.digest}'.encode()
        if '/steps/' in path:
            return dict(uuid=STEP, pipeline={'uuid': RUN}, script_commands=[{'command': self.p['commands'][0]}],
                        state={'name': 'COMPLETED', 'result': {'name': 'SUCCESSFUL'}})
        return dict(uuid=RUN, build_number=self.n, state={'name': 'IN_PROGRESS'}, creator={'uuid': USER, 'type': 'user'},
                    repository={'full_name': 'sample/app'}, trigger={'name': self.trigger, 'type': 'pipeline_trigger_manual'},
                    target=dict(ref_type='branch', ref_name='main', commit={'hash': SHA},
                                selector={'type': 'custom', 'pattern': '发布测试环境'}))

    def send(self, n=1, **overrides):
        self.n = n
        prior = rs.load(self.store.current)
        request = dict(protocol=2, run=RUN, contract=self.p['contract'], plan='manual', marker=prior['build'],
                       base=prior['commit'], tree=prior['tree'])
        request.update(overrides)
        return self.store.publish(self.get, request, RUN, STEP, n, SHA, self.archive)

    def test_bootstrap_requires_explicit_record(self):
        self.assertEqual(self.old['state'], 'bootstrap')
        self.assertRaises(rs.Halt, self.send, plan='smart')
        self.assertRaises(rs.Halt, self.store.initialize, lambda *_: True)
        self.store.current.unlink()
        self.assertRaises(rs.Halt, self.store.refresh)
        self.assertEqual(rs.load(self.store.snapshot)['state'], 'drift')
        self.assertRaises(rs.Halt, self.store.initialize, lambda *_: True)

    def test_accepted_then_identical_full_build(self):
        self.send()
        self.assertRaises(rs.Halt, self.send, 2, plan='smart')
        v = self.send(2)
        self.assertEqual((v['marker'], v['history'], v['build']), ('1', 2, '2'))
        self.assertEqual(self.site.live(), ('r2', '2' * 64))

    def test_mismatched_protocol_and_replay(self):
        self.assertRaisesRegex(rs.Halt, 'PROTOCOL', self.send, protocol=1)
        self.assertRaisesRegex(rs.Halt, 'PROTOCOL', self.send, contract='f' * 64)
        self.assertRaises(rs.Halt, self.send, marker='3')
        self.send()
        self.assertRaises(rs.Halt, self.send)
        self.assertEqual(self.site.live()[0], 'r1')

    def test_old_branch_and_nonmanual(self):
        self.head = 'b' * 40
        self.assertRaises(ValueError, self.send)
        self.head, self.trigger = SHA, 'PUSH'
        self.assertRaises(ValueError, self.send)
        self.assertEqual(self.site.live(), self.site.old)

    def test_tampered_archive(self):
        self.archive.write_bytes(b'wrong contents')
        self.assertRaises(ValueError, self.send)
        self.assertEqual(self.site.live(), self.site.old)

    def test_live_drift(self):
        self.site.version = ('old', 'e' * 64)
        self.assertRaises(rs.Halt, self.send)
        self.assertRaises(rs.Halt, self.store.refresh)
        self.assertEqual(rs.load(self.store.snapshot)['state'], 'drift')

    def test_failed_probe_rolls_back_and_rechecks(self):
        self.site.bad.add('r1')
        self.assertRaisesRegex(rs.Halt, 'ROLLED_BACK', self.send)
        self.assertEqual(self.site.live(), self.site.old)
        self.assertEqual(self.store.recover(), 'CLEAN')
        self.assertIn(b'ROLLED_BACK', next(self.store.results.glob('*.txt')).read_bytes())

    def test_crash_after_switch(self):
        self.site.crash = True
        self.assertRaises(PowerLoss, self.send)
        self.assertEqual(rs.load(self.store.snapshot)['state'], 'pending')
        self.assertRaises(rs.Halt, self.send, 2)
        self.assertRaises(rs.Halt, self.store.retention)
        self.assertEqual(self.store.recover(), 'ROLLED_BACK')
        self.assertEqual(self.site.live(), self.site.old)
        self.assertEqual(self.store.recover(), 'CLEAN')

    def test_identical_bytes_still_restore_correct_slot(self):
        self.send()
        self.site.crash = True
        self.assertRaises(PowerLoss, self.send, 2)
        self.assertEqual(self.store.recover(), 'ROLLED_BACK')
        self.assertEqual(self.site.live()[0], 'r1')

    def test_crash_after_acceptance(self):
        with patch.object(self.store, '_record', side_effect=PowerLoss()):
            self.assertRaises(PowerLoss, self.send)
        self.assertTrue(self.store.pending.exists())
        self.assertEqual(self.store.recover(), 'ACCEPTED')
        self.assertEqual(self.store.recover(), 'CLEAN')
        self.assertEqual(self.site.live()[0], 'r1')
        self.assertTrue(next(self.store.results.glob('*.txt')).read_bytes().startswith(b'OK test 1 '))

    def test_missing_rollback_point_stays_blocked(self):
        self.site.crash = True
        self.assertRaises(PowerLoss, self.send)
        self.site.slots.remove(self.site.old)
        self.assertRaisesRegex(rs.Halt, 'ROLLBACK_FAILED', self.store.recover)
        self.assertTrue(self.store.pending.is_file())

    def test_failed_recovery_probe_is_retryable(self):
        self.site.crash = True
        self.assertRaises(PowerLoss, self.send)
        self.site.bad.add('old')
        self.assertRaises(rs.Halt, self.store.recover)
        self.assertTrue(self.store.pending.is_file())
        self.site.bad.clear()
        self.assertEqual(self.store.recover(), 'ROLLED_BACK')

    def test_retain_twenty_preserve_unknown(self):
        for i in range(1, 23):
            self.send(i)
        unknown = ('unknown', 'f' * 64)
        self.site.slots.add(unknown)
        self.assertEqual(self.store.retention(), ['2', '1'])
        self.assertTrue(any(x[0] == 'r1' for x in self.site.slots))
        self.store.retention(apply=True)
        self.assertIn(unknown, self.site.slots)
        self.assertEqual(self.store.retention(), [])
        self.assertEqual(sum(s.startswith('r') for s, _ in self.site.slots), 20)

    def test_written_state_without_receipt_blocks_refresh(self):
        row = self.send()
        self.store._receipt(row).unlink()
        self.assertRaises(OSError, self.store.refresh)
        self.assertEqual(rs.load(self.store.snapshot)['state'], 'drift')

    def test_invalid_initial_proof_blocks(self):
        (self.store.root / 'initialized.json').unlink()
        self.assertRaises(rs.Halt, self.store.refresh)
        self.assertEqual(rs.load(self.store.snapshot)['state'], 'drift')

    def test_initial_cannot_replace_history(self):
        self.send()
        rs.save(self.store.current, self.old)
        rs.save(self.store.root / 'last.json', self.old)
        self.site.version = self.site.old
        self.assertRaises(rs.Halt, self.store.refresh)

    def handle(self, **changes):
        req = dict(protocol=2, run=RUN, contract=self.p['contract'], plan='manual', marker='0',
                   base='bootstrap', tree=self.old['tree'])
        req.update(changes)
        return self.store.handle(self.get, req, RUN, STEP, 1, SHA, self.archive)

    def test_public_rejection_is_bound_and_immutable(self):
        self.archive.write_bytes(b'bad')
        self.assertRaisesRegex(rs.Halt, 'ARTIFACT_MISMATCH', self.handle)
        receipt = next(self.store.results.glob('*.txt'))
        expected = rs.failed('ARTIFACT_MISMATCH', 'test', 1, SHA, RUN)
        self.assertEqual(receipt.read_bytes(), expected)
        self.assertRaises(rs.Halt, self.handle, protocol=1)
        self.assertEqual(receipt.read_bytes(), expected)
        self.assertEqual(self.site.version, self.site.old)

    def test_unverified_source_cannot_write_a_receipt(self):
        self.trigger = 'PUSH'
        self.assertRaises(rs.Halt, self.handle)
        self.assertEqual(list(self.store.results.iterdir()), [])

    def test_receipt_stays_successful_after_replay(self):
        self.handle()
        proof = next(self.store.results.glob('*.txt'))
        first = proof.read_bytes()
        self.assertTrue(first.startswith(b'OK '))
        self.assertRaises(rs.Halt, self.handle)
        self.assertEqual(proof.read_bytes(), first)

    def test_only_log_redirect_drops_credentials(self):
        from urllib.request import Request
        req = Request('https://api.bitbucket.org/test',headers={'Authorization':'Bearer example','Cookie':'example'})
        handler = auth.LogRedirect()
        clean = handler.redirect_request(req, None, 302, '', {}, 'https://cdn.invalid/object')
        self.assertFalse(clean.has_header('Authorization'))
        self.assertFalse(clean.has_header('Cookie'))
        self.assertRaises(ValueError, handler.redirect_request, req, None, 302, '', {}, 'http://invalid')
        self.assertIsNone(auth.NoRedirect().redirect_request(req, None, 302, '', {}, 'https://invalid'))

    @unittest.skipUnless(os.name == 'posix' and (Path(__file__).parent/'static_site.py').is_file(),
                         'Linux web adapter drill')
    def test_static_intake_real_links_and_recovery(self):
        import io
        import tarfile
        import json
        from static_site import StaticSite
        from receive_once import receive, load_unique
        base = self.archive.parent
        home = base/'site'
        old = home/'releases'/'legacy'
        old.mkdir(parents=True)
        (old/'index.html').write_bytes(b'old')
        (home/'current').symlink_to(old)
        failures = set()
        site = StaticSite(home, lambda p: (p/'index.html').is_file(),
                          lambda p: p.name not in failures and (home/'current/index.html').read_bytes() == (p/'index.html').read_bytes())
        folders = [base/name for name in ('web-private','web-status','web-results','incoming','requests')]
        for d in folders:
            d.mkdir(mode=0o700)
        state = rs.ReleaseState(self.p,*folders[:3],site)
        state.initialize(lambda *_: True)
        incoming, queue = folders[-2:]
        def deliver(n, invalid=False):
            self.n = n
            current = rs.load(state.current)
            key = 'b' + str(n) + '-' + SHA
            packet = incoming/key
            packet.mkdir()
            req = dict(protocol=2,run=RUN,contract=self.p['contract'],marker=current['build'],
                       base=current['commit'],tree=current['tree'],plan='manual')
            name = key + '.request'
            (queue/name).write_text(json.dumps(req))
            (packet/'upload.json').write_text(json.dumps(dict(pipeline_uuid=RUN,step_uuid=STEP)))
            (packet/'identity.txt').write_text(f'sample/app {SHA} {n} web\n')
            archive = packet/'app.tar.gz'
            with tarfile.open(archive,'w:gz') as bundle:
                item = tarfile.TarInfo('../escape' if invalid else './index.html')
                body = ('version-' + str(n)).encode()
                item.size = len(body)
                bundle.addfile(item,io.BytesIO(body))
            self.digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            return receive(state,self.get,incoming,queue,name)
        self.assertRaises(rs.Halt,load_unique,b'{"n":1,"n":2}')
        self.assertRaises(rs.Halt,receive,state,self.get,incoming,queue,'../escape.request')
        self.assertRaises(rs.Halt,deliver,1,True)
        self.assertEqual(site.live()[0],'legacy')
        self.assertFalse((base/'escape').exists())
        self.assertEqual(deliver(2)['build'],'2')
        failures.add('build-3')
        self.assertRaisesRegex(rs.Halt,'ROLLED_BACK',deliver,3)
        self.assertEqual(site.live()[0],'build-2')
        self.assertEqual((home/'current/index.html').read_bytes(),b'version-2')
        self.assertRaises(rs.Halt,site.discard,site.live())
        self.assertEqual(state.recover(),'CLEAN')
        state.keep = 2
        deliver(4)
        deliver(5)
        self.assertEqual(state.retention(), ['2'])
        self.assertEqual(state.retention(apply=True), ['2'])
        self.assertEqual(state.retention(), [])
        self.assertEqual(site.live()[0], 'build-5')
        self.assertTrue(old.exists())
        self.assertTrue((home/'releases/build-3').exists())

    def test_upload_cannot_overlap_control_directories(self):
        nested = self.store.root / 'export'
        nested.mkdir(mode=0o700)
        self.assertRaisesRegex(rs.Halt, 'PROTOCOL_MISMATCH', rs.ReleaseState, self.p,
                               self.store.root, nested, self.store.results, self.site)
        if os.name == 'posix':
            from receive_once import receive
            incoming = self.archive.parent/'incoming'
            incoming.mkdir()
            self.assertRaisesRegex(rs.Halt, 'PROTOCOL_MISMATCH', receive, self.store, self.get,
                                   incoming, nested, 'b2-' + SHA + '.request')

    def test_unknown_results_never_imply_success(self):
        self.assertRaises(rs.Halt, rs.failed, 'success', 'test', '1', SHA, RUN)
        self.assertRaises(rs.Halt, rs.failed, 'AUTH_REJECTED', 'bad name', '1', SHA, RUN)


if __name__ == '__main__':
    if os.name == 'posix':
        with tempfile.TemporaryDirectory() as probe_dir:
            if Path(probe_dir).stat().st_mode & 0o077:
                sys.exit('临时目录无法保证 0700 权限。请将 TMPDIR 指向 Linux 原生私有目录后重试，禁止放宽断言。')
    unittest.main(verbosity=2)
