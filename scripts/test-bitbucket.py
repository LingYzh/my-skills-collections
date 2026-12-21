"""Offline behavior checks. Requires Git, Node 22, Python 3.10+, PyYAML and Bash (Git Bash on Windows)."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / 'skills/bitbucket-deploy'
PIPELINE = ROOT / 'skills/bitbucket-pipeline'
sys.path.insert(0, str(DEPLOY / 'assets/server'))
sys.dont_write_bytecode = True
import authorize_release as auth

RUN, STEP, ACTOR = ['{' + digit * 8 + ('-' + digit * 4) * 3 + '-' + digit * 12 + '}' for digit in '123']
SHA = 'a' * 40
BASH = 'C:/Program Files/Git/bin/bash.exe' if os.name == 'nt' else 'bash'
ENV = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'BITBUCKET_', 'SFTP_'))}
ENV.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL='file',
           BITBUCKET_PIPELINE_UUID=RUN, BITBUCKET_STEP_UUID=STEP, BITBUCKET_COMMIT=SHA,
           BITBUCKET_BRANCH='dev', BITBUCKET_BUILD_NUMBER='20', BITBUCKET_REPO_FULL_NAME='team/app',
           BITBUCKET_PIPELINES_VARIABLES_PATH='vars', ALLOWED_BRANCH='dev', SFTP_HOST='test.invalid',
           SFTP_USER='test', SFTP_KEY_B64='eA==', SFTP_KNOWN_HOSTS='test.invalid dummy')


class Fixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = ENV.copy()

    def cmd(self, *args, ok=True, **env):
        result = subprocess.run(args, cwd=self.root, env={**self.env, **env}, encoding='utf8',
                                capture_output=True, timeout=40)
        self.assertEqual(result.returncode == 0, ok, (args, result.stdout, result.stderr))
        return result.stdout.strip()

    def render(self, stack='web', pnpm=False, release=True):
        args = [sys.executable, DEPLOY / 'scripts/render.py', stack, '华东 QA', self.root / 'tree', '--id', 'qa-east']
        if pnpm:
            args += ['--pnpm-version', '11.24.0']
        if release:
            args += ['--repo', 'team/app', '--branch', 'dev', '--release-scope', 'site-qa']
        self.cmd(*args)
        self.root /= 'tree'
        self.cmd(sys.executable, PIPELINE / 'scripts/check_yaml.py', 'bitbucket-pipelines.yml')
        return yaml.safe_load((self.root / 'bitbucket-pipelines.yml').read_bytes())

    def git(self, *args):
        return self.cmd('git', *args)

    def snapshot(self, file, title):
        (self.root / file).write_text(title, encoding='utf8')
        self.git('add', file)
        self.git('commit', '-qm', title)
        self.env['BITBUCKET_COMMIT'] = self.git('rev-parse', 'HEAD')
        return self.env['BITBUCKET_COMMIT']

    def init(self):
        self.git('init', '-q', '-b', 'dev')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('remote', 'add', 'origin', '.')
        base = self.snapshot('index.html', 'base')
        self.git('tag', 'deploy/site-qa/9')
        return base


class Decisions(Fixture):
    def test_modes(self):
        self.render()
        base = self.init()
        config = 'ci/site-qa.json'
        gate = ['node', 'ci/change-gate.mjs', '--tags', 'site-qa', '--config', config, '--prefix', 'RELEASE']
        def decision(mode, expected, **env):
            output = self.root / 'vars'
            output.unlink(missing_ok=True)
            self.cmd(*gate, '--deploy', mode, ok=expected is not None, **env)
            if expected is None:
                self.assertFalse(output.exists())
            else:
                self.assertEqual(output.read_text().splitlines(),
                                 ['RELEASE_ACTION=' + expected, 'RELEASE_BASE=' + base, 'RELEASE_MARKER=9'])
        decision('auto', 'skip')
        decision('manual', 'run')
        self.cmd(*gate, '--deploy', 'manual', '--check-base', base, '--check-marker', '9')
        self.cmd(*gate, '--deploy', 'auto', '--check-base', base, '--check-marker', '9', ok=False)
        self.snapshot('index.html', 'change [skip deploy]')
        decision('auto', 'skip')
        decision('manual', 'run')
        (self.root / 'ci.json').write_text('{"inputs":"all"}')
        self.assertIn('decision: run', self.cmd('node', PIPELINE / 'assets/ci/change-gate.mjs',
                                              '--config', 'ci.json', '--base', base))
        self.snapshot('README.md', 'docs\n\n[skip deploy]')
        decision('auto', 'run')
        decision('manual', None, BITBUCKET_BRANCH='main')
        decision('manual', None, BITBUCKET_REPO_FULL_NAME='other/app')
        decision('manual', None, BITBUCKET_BUILD_NUMBER='9')
        self.git('tag', 'deploy/site-qa/10', base)
        self.cmd(*gate, '--deploy', 'manual', '--check-base', base, '--check-marker', '9', ok=False)
        self.git('remote', 'set-url', 'origin', 'absent')
        decision('manual', None)

    def test_default_and_parity(self):
        self.assertNotIn('branches', self.render(release=False)['pipelines'])
        pages = [(d / 'references/release-controls.md').read_text(encoding='utf8') for d in (DEPLOY, PIPELINE)]
        self.assertEqual(*(p.split('## 三种发布方式')[1] for p in pages))
        pages = [(d / 'references/release-controls.md').read_text(encoding='utf8') for d in (DEPLOY, PIPELINE)]
        self.assertEqual(*(p.split('## 三种发布方式')[1] for p in pages))
        for path in ('assets/server/authorize_release.py', 'assets/server/verify_upload.py',
                     'assets/ci/change-gate.mjs', 'assets/ci/pnpm-inputs.mjs', 'assets/release/release.yml.in',
                     'assets/release/release.sh.in'):
            self.assertEqual((DEPLOY / path).read_bytes(), (PIPELINE / path).read_bytes())


class Server(Fixture):
    def setUp(self):
        super().setUp()
        self.root.chmod(0o700)
        self.policy = dict(scope='site-qa', repository='team/app', branch='dev', environment='qa-east',
                           commands=['sh ci/upload-artifact.sh qa-east web'])
        self.runinfo = dict(uuid=RUN, build_number=20, state=dict(name='IN_PROGRESS'), creator=dict(uuid=ACTOR),
                            target=dict(ref_type='branch', ref_name='dev', commit=dict(hash=SHA),
                                        selector=dict(type='custom', pattern='release-site-qa')),
                            trigger=dict(name='MANUAL', type='pipeline_trigger_manual'))
        self.step = dict(uuid=STEP, pipeline=dict(uuid=RUN), name='可自由改名',
                         script_commands=[dict(command=self.policy['commands'][0])],
                         state=dict(name='COMPLETED', result=dict(name='SUCCESSFUL')))
        self.archive = self.root / 'artifact'
        self.archive.write_bytes(b'fixture')
        self.log = ('ARTIFACT_UPLOAD_V1 qa-east 20 ' + SHA + ' ' + hashlib.sha256(b'fixture').hexdigest()).encode()
        self.head = SHA

    def get(self, path, raw=False):
        if path.startswith('/refs/'):
            return dict(target=dict(hash=self.head))
        if raw:
            return self.log
        return self.step if '/steps/' in path else self.runinfo

    def approve(self):
        auth.approve(self.policy, self.get, self.root, RUN, 20, SHA, ACTOR)

    def check(self):
        return auth.authorize(self.policy, self.get, self.root, RUN, STEP, 20, SHA, self.archive)

    @unittest.skipIf(os.name == 'nt', 'POSIX state permissions tested on Linux')
    def test_permissions(self):
        self.root.chmod(0o755)
        self.assertRaises(ValueError, self.approve)

    def test_authorization(self):
        if os.name == 'nt':
            self.enter_mock()
        self.assertRaises((ValueError, FileNotFoundError), self.check)
        self.approve()
        self.assertRaises(FileExistsError, self.approve)
        for entry, field, wrong in [
            (self.runinfo['creator'], 'uuid', RUN), (self.runinfo['target'], 'ref_name', 'main'),
            (self.runinfo['state'], 'name', 'COMPLETED'), (self.runinfo['target']['selector'], 'pattern', 'prepare-qa'),
            (self.runinfo['trigger'], 'name', 'SCHEDULE'), (self.runinfo, 'uuid', STEP),
            (self.runinfo, 'build_number', 21), (self.step, 'uuid', ACTOR),
            (self.step['state']['result'], 'name', 'SKIPPED'), (self.step, 'script_commands', []),
            (self.step, 'script_commands', self.step['script_commands'] * 2), (self.policy, 'environment', 'prod')
        ]:
            with self.subTest(field=field), patch.dict(entry, {field: wrong}):
                self.assertRaises(ValueError, self.check)
        with patch.object(time, 'time', return_value=time.time() + 1801):
            self.assertRaises(ValueError, self.check)
        for attr, value in [('head', 'b' * 40), ('log', self.log + b'\n' + self.log), ('log', b'OLD')]:
            with patch.object(self, attr, value):
                self.assertRaises(ValueError, self.check)
        self.archive.write_bytes(b'corrupt')
        self.assertRaises(ValueError, self.check)
        self.archive.write_bytes(b'fixture')
        self.assertEqual(self.check(), hashlib.sha256(b'fixture').hexdigest())
        self.assertRaises(ValueError, self.check)

    def enter_mock(self):
        # Git Bash on Windows cannot enforce Unix ownership. Exercise policy logic separately.
        mock = patch.object(auth, 'private', lambda *args: None)
        mock.start()
        self.addCleanup(mock.stop)

    def test_push(self):
        if os.name == 'nt':
            self.enter_mock()
        self.runinfo.update(trigger=dict(name='PUSH', type='pipeline_trigger_push'))
        self.runinfo['target']['selector'] = dict(type='branches', pattern='dev')
        self.assertRaises(ValueError, self.approve)
        self.check()
        self.assertRaises(ValueError, self.check)


class Routes(Fixture):
    def test_stacks(self):
        for stack, pnpm in [('web', False), ('web', True), ('java', False), ('php', False)]:
            with self.subTest(stack=stack, pnpm=pnpm):
                parent = self.root
                self.root = parent / (stack + str(pnpm))
                self.root.mkdir()
                tree = self.render(stack, pnpm)
                manual = tree['pipelines']['custom']['release-site-qa']
                auto = tree['pipelines']['branches']['dev']
                self.assertEqual(auto[1:3], manual[1:3])
                policy = json.loads((self.root / 'server/upload-policy.json').read_bytes())
                self.assertEqual(manual[2]['step']['script'], policy['commands'])
                self.assertIn('caches', manual[1]['step'])
                self.assertEqual(manual[2]['step']['environment'], '华东 QA')
                self.assertEqual(tree['pipelines']['custom']['prepare-qa-east'][-1]['step']['trigger'], 'manual')
                self.assertIn('--deploy manual', manual[0]['step']['script'][0])
                for script in self.root.rglob('*.sh'):
                    self.cmd(BASH, '-n', script.relative_to(self.root).as_posix())
                self.root = parent

    def test_receipt(self):
        self.render()
        base = self.init()
        self.env.update(RELEASE_ACTION='run', RELEASE_BASE=base, RELEASE_MARKER='9')
        files = self.root / 'bin'
        files.mkdir()
        (files / 'sftp').write_bytes(br'''#!/bin/bash
set -eu
batch=$(cat)
path=$(printf '%s\n' "$batch" | awk '/^get /{gsub(/"/,"",$3);print $3}')
if [[ $batch == *'/status/preflight'* ]]; then
    printf 'PASS team/app qa-east web %s\n' "$(date +%s)" > "$path"
elif [[ $batch == *'/results/'* ]]; then
    printf '%s qa-east 20 %s %s %s\n' "$RESULT" "$BITBUCKET_COMMIT" "$BITBUCKET_PIPELINE_UUID" "$(cut -d' ' -f1 app.sha256)" > "$path"
elif [[ $batch == *'/requests/'* ]]; then
    grep -q '^rename .*\.request$' <<< "$batch"
else
    grep -q '^rename identity.part identity.txt$' <<< "$batch"
fi
''')
        (files / 'sftp').chmod(0o755)
        (files / 'apt-get').write_bytes(b'#!/bin/sh\nexit 0\n')
        (files / 'apt-get').chmod(0o755)
        setup = 'set -eu; export PATH="$PWD/bin:$PATH"; test "$(command -v sftp)" = "$PWD/bin/sftp"; test "$(command -v apt-get)" = "$PWD/bin/apt-get"; '
        (self.root / 'payload').mkdir()
        (self.root / 'payload/index.html').write_bytes(b'fixture')
        self.cmd(BASH, 'ci/package.sh', 'web')
        log = self.cmd(BASH, '-c', setup + 'sh ci/upload-artifact.sh qa-east web')
        self.assertIn('ARTIFACT_UPLOAD_V1 qa-east 20 ' + base, log)
        self.cmd(BASH, '-c', setup + 'sh ci/release-site-qa.sh manual', ok=False, RESULT='FAILED')
        self.assertEqual(self.git('tag'), 'deploy/site-qa/9')
        self.cmd(BASH, '-c', setup + 'sh ci/release-site-qa.sh manual', RESULT='OK')
        self.assertEqual(self.git('rev-parse', 'deploy/site-qa/20'), base)


if __name__ == '__main__':
    unittest.main(verbosity=2)
