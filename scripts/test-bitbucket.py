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
        self.assertIsNotNone(result.stderr, '子进程的错误输出无法按 UTF-8 解码')
        self.assertEqual(result.returncode == 0, ok, (args, result.stdout, result.stderr))
        return result.stdout.strip()

    def render(self, stack='web', pnpm=False, release=True, extra=()):
        args = [sys.executable, DEPLOY / 'scripts/render.py', stack, '华东 QA', self.root / 'tree', '--id', 'qa-east']
        if pnpm:
            args += ['--pnpm-version', '11.24.0']
        if release:
            args += ['--repo', 'team/app', '--branch', 'dev', '--release-scope', 'site-qa']
        self.cmd(*args, *extra)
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
        if (self.root/'ci/site-qa.json').exists():
            self.mock_status(base)
        return base

    def mock_status(self, base):
        config = json.loads((self.root/'ci/site-qa.json').read_bytes())
        self.status = {k:config[k] for k in ('repository','environment','scope','protocol','contract','branch')}
        self.status.update(checked_at=int(time.time()), state='accepted', build='9', commit=base, tree='e'*64,
                           success=True, history=1, digest='d'*64, run=RUN, marker='0', base='bootstrap')
        self.env.update(STATUS_HOST='offline.invalid', STATUS_USER='readonly', STATUS_KEY_B64='eA==',
                        STATUS_KNOWN_HOSTS='offline.invalid dummy')
        hook = self.root/'.git'/'mock-sftp.mjs'
        hook.write_bytes(b"""
import cp from 'node:child_process'
import {syncBuiltinESMExports} from 'node:module'
import {writeFileSync} from 'node:fs'
import {join} from 'node:path'
const real = cp.execFileSync
cp.execFileSync = (cmd, args, opts) => {
    if (cmd === 'git') return real(cmd, args, opts)
    if (cmd !== 'sftp' || !['get /status/accepted.json record','get /status/checks.json record'].includes(opts.input.trim()) ||
        args.at(-1) !== 'readonly@offline.invalid') throw Error('unexpected command')
    const json = JSON.parse(process.env.TEST_REPLIES)
    if (!json.length) throw Error('unexpected status call')
    writeFileSync(join(opts.cwd, 'record'), JSON.stringify(json.shift()))
    process.env.TEST_REPLIES = JSON.stringify(json)
}
syncBuiltinESMExports()
""")
        self.env.update(NODE_OPTIONS='--import=' + hook.as_uri(), TEST_REPLIES=json.dumps([self.status]*4))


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
                                 ['RELEASE_ACTION=' + expected, 'RELEASE_BASE=' + base, 'RELEASE_MARKER=9',
                                  'RELEASE_PLAN=' + mode, 'RELEASE_TREE=' + 'e'*64])
        decision('smart', 'skip')
        decision('manual', 'run')
        self.cmd(*gate, '--deploy', 'manual', '--check-base', base, '--check-marker', '9', '--check-tree', 'e'*64)
        self.cmd(*gate, '--deploy', 'smart', '--check-base', base, '--check-marker', '9', '--check-tree', 'e'*64, ok=False)
        self.snapshot('index.html', 'change [skip deploy]')
        decision('smart', 'run')
        decision('auto', None)
        decision('manual', 'run')
        (self.root / 'ci.json').write_text('{"inputs":"all"}')
        self.assertIn('decision: run', self.cmd('node', PIPELINE / 'assets/ci/change-gate.mjs',
                                              '--config', 'ci.json', '--base', base))
        self.snapshot('README.md', 'docs\n\n[skip deploy]')
        decision('smart', 'run')
        decision('manual', None, BITBUCKET_BRANCH='main')
        decision('manual', None, BITBUCKET_REPO_FULL_NAME='other/app')
        decision('manual', None, BITBUCKET_BUILD_NUMBER='9')
        self.git('tag', 'deploy/site-qa/10', base)
        self.cmd(*gate, '--deploy', 'manual', '--check-base', base, '--check-marker', '9', '--check-tree', 'e'*64, ok=False)
        self.git('remote', 'set-url', 'origin', 'absent')
        decision('manual', None)

    def test_default_and_parity(self):
        tree = self.render(release=False)['pipelines']
        self.assertNotIn('branches', tree)
        self.assertNotIn('deployment', str(tree))
        pages = [(d / 'references/release-controls.md').read_text(encoding='utf8') for d in (DEPLOY, PIPELINE)]
        self.assertEqual(*(p.split('## 推送与手动发布')[1] for p in pages))
        for path in ('references/intake.md','scripts/intake.py','assets/intake.html.in','references/onboarding.md', 'references/task-selection.md', 'assets/handover.md',
                     'assets/tasks.json','scripts/plan_work.py','scripts/check_yaml.py','scripts/verify_draft.py',
                     'assets/ci/release-state.mjs','assets/ci/status-reader.mjs','assets/server/release_state.py',
                     'assets/server/rehearse.py','assets/server/receive_once.py','assets/server/static_site.py',
                     'references/release-v2.md','references/decision-examples.md','scripts/inspect_repo.py',
                     'references/project-parameters.md', 'assets/ci/select-tasks.mjs', 'scripts/task_matrix.py',
                     'assets/server/authorize_release.py', 'assets/server/verify_upload.py',
                     'assets/ci/change-gate.mjs', 'assets/ci/pnpm-inputs.mjs', 'assets/release/release.yml.in',
                     'assets/release/release.sh.in', 'references/native-deployments.md'):
            self.assertEqual((DEPLOY / path).read_bytes(), (PIPELINE / path).read_bytes())


class TaskSelection(Fixture):
    def picked(self, entry, ok=True, **override):
        inputs = {v['name']: v['default'] for v in entry[0].get('variables', [])}
        first = entry[bool(inputs)]['step']
        output = self.root / 'vars'
        output.unlink(missing_ok=True)
        self.cmd(*first['script'][0].split(), ok=ok, **{**inputs, **override})
        if not ok:
            self.assertFalse(output.exists())
            return
        result = dict(line.split('=', 1) for line in output.read_text().splitlines()) if output.exists() else {}
        self.assertEqual(sorted(result), sorted(first.get('output-variables', [])))
        return result

    def test_release_choices(self):
        pipelines = self.render()['pipelines']
        auto = pipelines['branches']['dev']
        manual = pipelines['custom']['发布华东 QA 前端（site-qa）']
        select = pipelines['custom']['选择检查任务（site-qa）']
        self.init()
        self.assertEqual([item['step']['script'][-1] for item in auto], ['npm run lint', 'npm test'])
        self.assertNotIn('deploy', str(auto))
        self.assertNotIn('select-tasks', str(auto))
        self.assertEqual(self.picked(manual), dict(BB_DO_LINT='run', BB_DO_UNIT='run', BB_DO_DEPLOY='run'))
        self.assertEqual(self.picked(manual, RUN_LINT='skip'), dict(BB_DO_LINT='skip', BB_DO_UNIT='run', BB_DO_DEPLOY='run'))
        self.assertEqual(self.picked(manual, RUN_DEPLOY='skip'), dict(BB_DO_LINT='run', BB_DO_UNIT='run', BB_DO_DEPLOY='skip'))
        self.assertEqual(self.picked(select), dict(BB_DO_LINT='run', BB_DO_UNIT='run'))
        self.assertNotIn('environment', str(select))
        self.picked(manual, False, RUN_DEPLOY='yes')
        self.picked(manual, False, RUN_LINT='skip && anything')
        self.picked(manual, False, RUN_UNIT='false')
        for title in ('[only deploy]', '[run deploy]', '[only lint] [skip deploy]', '[skip lint] [run lint]',
                      '[only unknown]', '[skip foo]', '[skip Deploy]', '[only lint, deploy]', '[skip deploy'):
            self.snapshot('README.md', title)
            self.cmd('node','ci/select-tasks.mjs','ci/tasks-site-qa.json','push',ok=False)

    def test_release_gates(self):
        tree = self.render()['pipelines']
        manual = tree['custom']['发布华东 QA 前端（site-qa）']
        config = self.root / 'ci/site-qa.json'
        obj = json.loads(config.read_bytes())
        obj['changes']['skip'] = ['README.md']
        config.write_bytes(json.dumps(obj).encode())
        self.init()
        command = manual[-3]['step']['script'][0]
        for title, mode, expected, overrides in [
                ('docs', '智能判断', 'skip', {}), ('[skip deploy]', '强制全量', 'run', {}),
                ('docs again', '智能判断', 'run', {}), ('ordinary', '强制全量', 'skip', {'RUN_DEPLOY': 'skip'})]:
            self.snapshot('README.md' if title.startswith('docs') else 'index.html', title)
            values = self.picked(manual, **overrides)
            self.cmd(BASH, '-ec', command, RELEASE_MODE=mode, **values)
            result = dict(line.split('=', 1) for line in (self.root / 'vars').read_text().splitlines())
            self.assertEqual(result['RELEASE_ACTION'], expected)
            if values['BB_DO_DEPLOY'] == 'run':
                self.assertEqual(result['RELEASE_PLAN'], 'smart' if mode == '智能判断' else 'manual')
            else:
                self.assertNotIn('RELEASE_PLAN', result)
            for step in (manual[-2]['step'], manual[-1]['stage']):
                self.assertEqual(step['condition']['state'], 'RELEASE_ACTION == "run"')
            self.assertEqual(self.git('tag'), 'deploy/site-qa/9')
        self.cmd(BASH,'-ec',command,ok=False,BB_DO_DEPLOY='invalid',RELEASE_MODE='强制全量')
        self.cmd(BASH,'-ec',command,ok=False,BB_DO_DEPLOY='run',RELEASE_MODE='other')

    def test_no_checks(self):
        tasks = self.root / 'empty.json'
        tasks.write_bytes(b'[]')
        project = json.loads((DEPLOY/'assets/project-multi.json').read_bytes())
        project['tasks'] = str(tasks)
        (self.root/'project.json').write_bytes(json.dumps(project).encode())
        self.cmd(sys.executable,DEPLOY/'scripts/render_project.py','project.json','empty')
        self.root /= 'empty'
        tree = yaml.safe_load((self.root/'bitbucket-pipelines.yml').read_bytes())['pipelines']
        self.assertNotIn('branches', tree)
        self.assertNotIn('选择项目检查任务',tree['custom'])
        self.assertNotIn('npm test',str(tree))
        route = tree['custom']['发布测试环境前端（site-qa）']
        self.assertEqual(self.picked(route),dict(BB_DO_DEPLOY='run'))
        self.assertEqual(self.picked(route,RUN_DEPLOY='skip'),dict(BB_DO_DEPLOY='skip'))

    def test_custom_lists(self):
        tasks = json.loads((PIPELINE / 'assets/tasks.json').read_bytes())
        tasks[1]['mode'] = 'required'
        tasks.append(dict(id='smoke-test', name='烟雾测试', mode='off', needs=['docs'],
                          image='node:22', script=['npm run smoke']))
        script = PIPELINE / 'scripts/task_matrix.py'
        spec = self.root / 'tasks.json'
        spec.write_text(json.dumps(tasks))
        self.cmd(sys.executable, script, spec, 'draft', '--branch', 'dev', '--push-select')
        self.root /= 'draft'
        self.cmd(sys.executable, PIPELINE / 'scripts/check_yaml.py', 'bitbucket-pipelines.yml')
        pipelines = yaml.safe_load((self.root / 'bitbucket-pipelines.yml').read_bytes())['pipelines']
        entry = pipelines['custom']['选择检查任务（ci）']
        self.assertNotIn('condition', entry[3]['step'])
        self.assertNotIn('RUN_UNIT', str(entry))
        self.assertNotIn('DEPLOY', str(pipelines))
        self.assertEqual(self.picked(entry), dict(BB_DO_LINT='run', BB_DO_DOCS='skip', BB_DO_SMOKE_TEST='skip'))
        self.picked(entry, False, RUN_SMOKE_TEST='run')
        self.assertEqual(self.picked(entry, RUN_DOCS='run', RUN_SMOKE_TEST='run')['BB_DO_SMOKE_TEST'], 'run')
        self.init()
        auto = pipelines['branches']['dev']
        self.snapshot('notes', 'x [only docs,smoke-test]')
        self.assertEqual(self.picked(auto), dict(BB_DO_LINT='skip', BB_DO_DOCS='run', BB_DO_SMOKE_TEST='run'))
        for title in ('[skip unit]', '[only smoke-test]', '[run deploy]'):
            self.snapshot('notes', title)
            self.picked(auto, False)
        self.snapshot('notes', '[run docs] [skip lint]')
        self.assertEqual(self.picked(auto), dict(BB_DO_LINT='skip', BB_DO_DOCS='run', BB_DO_SMOKE_TEST='skip'))
        self.cmd(sys.executable, script, spec, 'manual')
        self.assertNotIn('branches', yaml.safe_load((self.root / 'manual/bitbucket-pipelines.yml').read_bytes())['pipelines'])
        self.cmd(sys.executable, DEPLOY / 'scripts/render.py', 'web', 'QA', 'full', '--tasks', spec,
                 '--repo', 'team/app', '--branch', 'dev', '--release-scope', 'app-qa')
        project = yaml.safe_load((self.root / 'full/bitbucket-pipelines.yml').read_bytes())['pipelines']
        self.assertEqual(len(project['branches']['dev']), 2)
        self.assertNotIn('docs', str(project['branches']))
        for route in [project['custom']['发布 QA 前端（app-qa）'],
                      project['custom']['构建并暂存 QA 前端（app-qa）']]:
            steps = [s['step'] for s in route if 'step' in s]
            self.assertNotIn('condition', steps[2])
            self.assertEqual(steps[2]['name'], '运行单元测试')
        for change in [dict(id='deploy'), dict(id='lint'), dict(needs=['missing']), dict(mode='maybe'),
                       dict(script=[]), dict(needs=['lint'], mode='required'), dict(environment='prod')]:
            spec.write_text(json.dumps(tasks + [{**tasks[0], 'id': 'extra', **change}]))
            self.cmd(sys.executable, script, spec, 'bad', ok=False)
            self.assertFalse((self.root / 'bad').exists())


class LinuxTemplates(Fixture):
    def test_template_bindings(self):
        self.render()
        base = self.root / 'server/linux'
        env = (base / 'preflight.env').read_text()
        self.assertIn('REPO=team/app\nSTACK=web', env)
        self.assertIn('MIN_FREE_KIB=REPLACE_', env)
        self.assertIn('ASSET_PATH=REPLACE_', env)
        self.assertIn('listen 127.0.0.1:', (base / 'nginx-shadow.conf').read_text())
        self.assertIn('DisableForwarding yes', (base / 'sshd-match.conf').read_text())
        self.assertIn('SITE_ROOT=/srv/bitbucket/qa-east/site/current', env)
        self.assertIn('RELEASE_DIR=/srv/bitbucket/qa-east/site/releases', env)
        self.assertIn('root /srv/bitbucket/qa-east/site/current;', (base / 'nginx-shadow.conf').read_text())
        status = (base / 'sshd-status.conf').read_text()
        self.assertIn('Match User bb-status-qa-east', status)
        self.assertIn('ChrootDirectory /srv/bitbucket/qa-east/readonly', status)
        self.assertIn('ForceCommand internal-sftp -R -d /status', status)
        self.assertNotIn('bb-upload-', status)
        self.assertIn('User=bb-release-qa-east', (base / 'bb-preflight-qa-east.service').read_text())
        self.assertIn('Unit=bb-preflight-qa-east.service', (base / 'bb-preflight-qa-east.timer').read_text())
        for path in base.iterdir():
            self.assertNotIn('@ID@', path.read_text())
        self.cmd(sys.executable, DEPLOY / 'scripts/render.py', 'php', 'QA', 'php-test')
        php = self.root / 'php-test/server/linux'
        self.assertFalse((php / 'sshd-status.conf').exists())
        self.assertFalse((php / 'web-runtime.sh').exists())
        self.assertFalse((php / 'nginx-shadow.conf').exists())
        self.assertIn('REPO=REPLACE_REPO\nSTACK=php', (php / 'preflight.env').read_text())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux runtime probe and systemd verification')
    def test_web_preflight(self):
        import shutil
        self.render()
        folder = self.root / 'server/linux'
        if shutil.which('systemd-analyze'):
            self.cmd('systemd-analyze', 'verify', *sorted(folder.glob('bb-preflight-*')))
        probe = folder / 'web-runtime.sh'
        probe.chmod(0o750)
        for name in ['bin', 'site', 'status', 'releases', 'incoming']:
            (self.root / name).mkdir()
        home = self.root / 'site'
        (home / 'index.html').write_text('page')
        (home / 'app.js').write_text('asset')
        curl = self.root / 'bin/curl'
        curl.write_bytes(br'''#!/usr/bin/env bash
set -eu
[[ $* == *'--resolve site.example.org:443:127.0.0.1'* ]]
while [[ $# -gt 0 ]]; do
    if [[ $1 == --output ]]; then file=$2; fi
    last=$1
    shift
done
case "$last" in
    https://site.example.org/) printf page > "$file" ;;
    https://site.example.org/app.js) printf %s "$BODY" > "$file" ;;
    *) exit 23 ;;
esac
printf %s "$CODE"
''')
        curl.chmod(0o755)
        paths = dict(SITE_ROOT=home, STATUS_DIR=self.root / 'status', INCOMING_DIR=self.root / 'incoming',
                     RELEASE_DIR=self.root / 'releases', RUNTIME_CHECK=probe)
        self.env.update({k: str(v) for k, v in paths.items()})
        self.env.update(PATH=str(self.root / 'bin') + ':' + self.env['PATH'], SITE_HOST='site.example.org',
                        ASSET_PATH='app.js', ORIGIN_IPV4='127.0.0.1', REPO='team/app', MIN_FREE_KIB='1',
                        STACK='web', BODY='asset', CODE='200')
        report = self.root / 'status/preflight'
        self.cmd(BASH, 'server/preflight.sh')
        self.assertRegex(report.read_text(), r'^PASS team/app qa-east web \d{10}\n$')
        for bad in [dict(BODY='page'), dict(CODE='302'), dict(SITE_HOST='replace.example.invalid'),
                    dict(ASSET_PATH='../app.js'), dict(STACK='java'), dict(MIN_FREE_KIB='REPLACE')]:
            self.cmd(BASH, 'server/preflight.sh', ok=False, **bad)
            self.assertEqual(report.read_text(), 'FAIL unavailable\n')
        self.cmd(BASH, 'server/preflight.sh')
        self.assertTrue(report.read_text().startswith('PASS '))


class Server(Fixture):
    def setUp(self):
        super().setUp()
        self.root.chmod(0o700)
        self.policy = dict(scope='site-qa', repository='team/app', branch='dev', environment='qa-east',
                           commands=['sh ci/upload-artifact.sh qa-east web'])
        self.runinfo = dict(uuid=RUN, build_number=20, state=dict(name='IN_PROGRESS'), creator=dict(uuid=ACTOR, type='user'),
                            repository=dict(full_name='team/app'),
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

    def test_direct_no_grant_keeps_provenance_and_replay_protection(self):
        if os.name == 'nt':
            self.enter_mock()
        self.policy.update(authorization='direct')
        self.assertRaises(ValueError, self.approve)
        self.assertFalse((self.root/'20.grant').exists())
        for obj, key, val in [
                (self.runinfo['repository'], 'full_name', 'team/other'), (self.runinfo['creator'], 'type', 'app'),
                (self.runinfo['creator'], 'uuid', 'oops'), (self.runinfo['state'], 'name', 'COMPLETED'),
                (self.runinfo['trigger'], 'name', 'PUSH'), (self.runinfo['trigger'], 'type', 'pipeline_trigger_schedule'),
                (self.runinfo['target'], 'ref_name', 'other'), (self.runinfo['target']['selector'], 'pattern', 'other'),
                (self.step, 'uuid', ACTOR), (self.step['state']['result'], 'name', 'FAILED'),
                (self.step, 'script_commands', [{'command':'other'}])]:
            with self.subTest(key=key), patch.dict(obj, {key:val}):
                self.assertRaises(ValueError, self.check)
        for key, val in [('head','b'*40),('log',self.log+b'\n'+self.log),('log',b'')]:
            with patch.object(self,key,val):
                self.assertRaises(ValueError,self.check)
        self.archive.write_bytes(b'bad')
        self.assertRaises(ValueError,self.check)
        self.archive.write_bytes(b'fixture')
        self.runinfo['creator']['uuid'] = STEP
        self.check()
        record=json.loads((self.root/'20.used').read_bytes())
        self.assertEqual((record['authorization'],record['identity']['creator']),('direct',STEP))
        self.assertRaises(ValueError,self.check)

    def test_restricted_modes(self):
        if os.name == 'nt':
            self.enter_mock()
        self.policy.update(authorization='allowlist',allowed_creators=[STEP])
        self.assertRaises(ValueError,self.check)
        self.assertRaises(ValueError,self.approve)
        self.policy['allowed_creators']=[ACTOR]
        self.check()
        self.assertEqual(json.loads((self.root/'20.used').read_bytes())['authorization'],'allowlist')

    def test_hybrid_and_per_run(self):
        if os.name == 'nt':
            self.enter_mock()
        for mode,members in [('per_run',[]),('allowlist_or_approval',[STEP]),('allowlist_or_approval',[ACTOR])]:
            directory=self.root/(mode+str(len(members) and members[0][1]))
            directory.mkdir(mode=0o700)
            with self.subTest(mode=mode,members=members),patch.object(self,'root',directory),patch.dict(self.policy,authorization=mode):
                if members:
                    self.policy['allowed_creators']=members
                if ACTOR not in members:
                    self.assertRaises(ValueError,self.check)
                    self.approve()
                    with patch.object(time,'time',return_value=time.time()+1801):
                        self.assertRaises(ValueError,self.check)
                    with patch.dict(self.runinfo['creator'],uuid=RUN):
                        self.assertRaises(ValueError,self.check)
                else:
                    self.assertRaises(ValueError,self.approve)
                self.check()
                self.assertRaises(ValueError,self.check)
                self.assertEqual(json.loads((directory/'20.used').read_bytes())['authorization'],
                                 'allowlist' if ACTOR in members else 'per_run')

    def test_invalid_policy(self):
        if os.name=='nt':
            self.enter_mock()
        for extra in [dict(authorization='typo'),dict(authorization=None),dict(authorization='allowlist'),
                      dict(authorization='direct',allowed_creators=[ACTOR]),dict(authorization='allowlist',allowed_creators=[ACTOR]*2),
                      dict(authorization='allowlist_or_approval',allowed_creators=['not-a-uuid'])]:
            with patch.dict(self.policy,extra):
                self.assertRaises(ValueError,self.check)
                self.assertRaises(ValueError,self.approve)
        file=self.root/'policy.json'
        file.write_bytes(b'{"authorization":"per_run","authorization":"direct"}')
        self.assertRaises(ValueError,auth.load_policy,file)

    def test_manual_selector(self):
        if os.name == 'nt':
            self.enter_mock()
        key = '手动全量发布测试环境前端'
        self.policy['manual_selector'] = key
        self.assertRaises(ValueError, self.approve)
        self.runinfo['target']['selector']['pattern'] = key
        self.approve()
        with patch.dict(self.policy, {'manual_selector': 'release-site-qa'}):
            self.assertRaises(ValueError, self.check)
        self.check()
        self.assertRaises(ValueError, self.check)

    def test_push(self):
        if os.name == 'nt':
            self.enter_mock()
        self.runinfo.update(trigger=dict(name='PUSH', type='pipeline_trigger_push'))
        self.runinfo['target']['selector'] = dict(type='branches', pattern='dev')
        self.assertRaises(ValueError, self.approve)
        self.assertRaises(ValueError, self.check)
        self.assertFalse((self.root / '20.used').exists())


class ProjectDraft(Fixture):
    def test_per_target_authorization(self):
        project = json.loads((DEPLOY/'assets/project-single.json').read_bytes())
        project['tasks']=str(DEPLOY/'assets/tasks.json')
        qa,prod=project['targets']
        qa.pop('authorization')
        prod.update(environment='Production',authorization='allowlist_or_approval',allowed_creators=[ACTOR],confirm_deployment=True)
        filename=self.root/'project.json'
        filename.write_bytes(json.dumps(project).encode())
        self.cmd(sys.executable,DEPLOY/'scripts/render_project.py',filename,'mixed')
        folder=self.root/'mixed'
        self.cmd(sys.executable,PIPELINE/'scripts/check_yaml.py',folder/'bitbucket-pipelines.yml','--manual-only')
        yml=(folder/'bitbucket-pipelines.yml').read_bytes()
        self.assertNotIn(ACTOR.encode(),yml)
        self.assertNotIn(ACTOR.encode(),(folder/'parameters.md').read_bytes())
        menu=yaml.safe_load(yml)['pipelines']['custom']
        for target,mode in [(qa,'direct'),(prod,'allowlist_or_approval')]:
            policy=auth.load_policy(folder/'server'/target['scope']/'upload-policy.json')
            self.assertEqual(policy['authorization'],mode)
            self.assertEqual(policy.get('allowed_creators',[]),target.get('allowed_creators',[]))
            stage=menu[policy['manual_selector']][-1]['stage']
            self.assertEqual(stage.get('trigger','automatic'),'manual' if target is prod else 'automatic')
        for bad in [{'authorization':'unknown'},{'confirm_deployment':'false'},{'allowed_creators':[]},
                    {'authorization':'allowlist','allowed_creators':['bad']},{'authorization':'direct'}]:
            with patch.dict(prod,bad):
                filename.write_bytes(json.dumps(project).encode())
                self.cmd(sys.executable,DEPLOY/'scripts/render_project.py',filename,'bad',ok=False)
                self.assertFalse((self.root/'bad').exists())

    def test_single_target_modes(self):
        for i,mode in enumerate(['direct','per_run','allowlist','allowlist_or_approval']):
            args=['--authorization',mode]
            if 'allowlist' in mode:
                args+=['--allowed-creator',ACTOR,'--allowed-creator',STEP]
            if i==1:
                args.append('--confirm-deployment')
            with patch.object(self,'root',self.root/str(i)):
                self.root.mkdir()
                self.render('java',extra=args)
                policy=auth.load_policy(self.root/'server/upload-policy.json')
                self.assertEqual(policy['authorization'],mode)
                self.assertEqual(policy.get('allowed_creators',[]),[ACTOR,STEP] if i>1 else [])
    def render_project(self, mode):
        self.cmd(sys.executable, DEPLOY/'scripts/render_project.py', DEPLOY/f'assets/project-{mode}.json', mode)
        self.root /= mode
        self.cmd(sys.executable, PIPELINE/'scripts/check_yaml.py','bitbucket-pipelines.yml')
        return yaml.safe_load((self.root / 'bitbucket-pipelines.yml').read_bytes())['pipelines']

    def test_modes_and_isolation(self):
        for strategy, branches in [('single', ['main']), ('multi', ['develop','main'])]:
            parent = self.root
            tree = self.render_project(strategy)
            self.assertEqual(list(tree['branches']), branches)
            for steps in tree['branches'].values():
                self.assertEqual([s['step']['script'][-1] for s in steps], ['npm run lint','npm test'])
                self.assertTrue(all(set(x['step']) <= {'script','name','image','caches'} for x in steps))
            report = (self.root/'parameters.md').read_text(encoding='utf8')
            for key in tree['custom']:
                self.assertIn(key, report)
            releases = {k:v for k,v in tree['custom'].items() if 'stage' in v[-1]}
            self.assertEqual(len(releases), 2)
            for slug, env, branch in [('qa','Test',branches[0]), ('stage','Staging',branches[-1])]:
                policy = json.loads((self.root/f'server/site-{slug}/upload-policy.json').read_bytes())
                self.assertEqual((policy['branch'], policy['environment'], policy['scope']), (branch,slug,'site-'+slug))
                self.assertEqual(policy['authorization'],'direct')
                route = releases[policy['manual_selector']]
                step, stage = route[-2]['step'], route[-1]['stage']
                self.assertEqual(stage['deployment'],env)
                self.assertEqual(stage['steps'][0]['step']['script'],policy['commands'])
                self.assertIn('site-' + slug,route[-3]['step']['script'][0])
                self.assertEqual(stage['condition'],step['condition'])
                self.assertIn('npm run build:'+slug,' '.join(step['script']))
                params = {v['name']:v for v in route[0]['variables']}
                self.assertEqual('BUILD_LOCALE' in params, slug=='qa')
                self.assertEqual('RELEASE_MODE' in params, slug!='qa')
                self.cmd(BASH,f'ci/intake-{slug}.sh','check','web',ok=False,ALLOWED_BRANCH='other',BITBUCKET_BRANCH='other')
            for script in (self.root/'ci').glob('*.sh'):
                self.cmd(BASH,'-n',script.relative_to(self.root).as_posix())
            self.cmd(BASH,'ci/upload-artifact.sh','unknown','web',ok=False)
            self.root = parent

    def test_shell_keyword_literal(self):
        spec=json.loads((DEPLOY/'assets/project-single.json').read_bytes())
        spec['tasks']=str(DEPLOY/'assets/tasks.json')
        spec['targets'][0]['id']='esac'
        spec['targets'][0]['parameters'][0]['allowed-values'].insert(0,'esac')
        (self.root/'project.json').write_bytes(json.dumps(spec).encode())
        self.cmd(sys.executable,DEPLOY/'scripts/render_project.py','project.json','shell')
        self.root /= 'shell'
        self.cmd(BASH,'-n','ci/upload-artifact.sh')
        menu=yaml.safe_load((self.root/'bitbucket-pipelines.yml').read_bytes())['pipelines']['custom']
        script=menu['仅构建前端（site-qa）'][-1]['step']['script']
        self.cmd(BASH,'-ec','\n'.join(script[:script.index('mkdir payload')]), BUILD_LOCALE='esac')

    def test_option_guards(self):
        routes=self.render_project('single')['custom']
        count=0
        for route in routes.values():
            opts = [p for p in route[0].get('variables', []) if p['name']=='BUILD_LOCALE']
            if not opts:
                continue
            count+=1
            step=next(x['step'] for x in route if 'bundle/**' in x.get('step',{}).get('artifacts',[]))
            script=step['script']
            guards='\n'.join(script[:script.index('mkdir payload')])
            self.assertEqual(opts[0]['default'],'zh-CN')
            for choice in opts[0]['allowed-values']:
                self.cmd(BASH,'-ec',guards,BUILD_LOCALE=choice)
            for bad in ('', 'de', '$(touch should-not-exist)', 'zh-CN|invalid'):
                self.cmd(BASH,'-ec',guards,ok=False,BUILD_LOCALE=bad)
            self.assertFalse((self.root/'should-not-exist').exists())
        self.assertEqual(count,3)

    def test_reject_inconsistent_config(self):
        spec=json.loads((DEPLOY/'assets/project-single.json').read_bytes())
        spec['tasks']=str(DEPLOY/'assets/tasks.json')
        a,b=spec['targets']
        arg=a['parameters'][0]
        for obj,override in [(a,dict(id='')), (b,dict(branch='other')),(b,dict(scope=a['scope'])),(b,dict(id=a['id'])),
                             (b,dict(environment=a['environment'])),(arg,dict(default='bad')),
                             (arg,dict(name='SFTP_USER')),(arg,{'allowed-values':['zh-CN','$(id)']}),
                             (a,dict(parameters=[])),(a,dict(build=[])),(a,dict(unknown='x'))]:
            with self.subTest(change=override),patch.dict(obj,override):
                (self.root/'project.json').write_bytes(json.dumps(spec).encode())
                self.cmd(sys.executable,DEPLOY/'scripts/render_project.py','project.json','bad',ok=False)
                self.assertFalse((self.root/'bad').exists())

    def test_duplicate_keys_and_branch(self):
        script = PIPELINE / 'scripts/task_matrix.py'
        render = DEPLOY/'scripts/render.py'
        tasks = PIPELINE/'assets/tasks.json'
        (self.root/'bad.json').write_bytes(tasks.read_bytes().replace(b'"mode": "on"', b'"mode":"required","mode":"off"'))
        for branch in ('HEAD', 'test.lock/feature', 'dev'):
            src = 'bad.json' if branch=='dev' else tasks
            self.cmd(sys.executable, script, src, 'bad', '--branch',branch,ok=False)
            self.cmd(sys.executable, render, 'web','Test','bad','--branch',branch,'--repo','team/app',
                     '--release-scope','qa','--tasks',src,ok=False)
            self.assertFalse((self.root/'bad').exists())

    def test_manual_only_audit(self):
        tree = self.render_project('single')
        checker = [sys.executable,PIPELINE/'scripts/check_yaml.py','--manual-only']
        self.cmd(*checker,'bitbucket-pipelines.yml')
        for leak in ({'deployment':'Test'}, {'environment':'Staging'},
                     {'script':['sh ci/upload-artifact.sh qa web']}, {'script':['sh ci/release-test.sh']}):
            with patch.dict(tree['branches']['main'][0]['step'],leak):
                (self.root/'bad.yml').write_bytes(yaml.safe_dump({'pipelines':tree}).encode())
                self.cmd(*checker,'bad.yml',ok=False)

    def test_missing_units_no_fake_command(self):
        task=json.loads((PIPELINE/'assets/tasks.json').read_bytes())[0]
        task['script']=['composer run-script style']
        (self.root/'tasks.json').write_bytes(json.dumps([task]).encode())
        self.cmd(sys.executable,PIPELINE/'scripts/task_matrix.py','tasks.json','out','--branch','main')
        doc=yaml.safe_load((self.root/'out/bitbucket-pipelines.yml').read_bytes())
        self.assertEqual(len(doc['pipelines']['branches']['main']),1)
        self.assertNotIn('RUN_UNIT',str(doc))
        self.assertNotIn('npm test',str(doc))
        self.assertIn('未启用自动 `unit`',(self.root/'out/parameters.md').read_text(encoding='utf8'))


class Routes(Fixture):
    def test_stacks(self):
        for stack, pnpm in [('web', False), ('web', True), ('java', False), ('php', False)]:
            with self.subTest(stack=stack, pnpm=pnpm):
                parent = self.root
                self.root = parent / (stack + str(pnpm))
                self.root.mkdir()
                tree = self.render(stack, pnpm)
                label = {'web': '前端', 'java': 'Java 服务', 'php': 'PHP 应用'}[stack]
                expected = f'发布华东 QA {label}（site-qa）'
                manual = tree['pipelines']['custom'][expected]
                auto = tree['pipelines']['branches']['dev']
                policy = json.loads((self.root / 'server/upload-policy.json').read_bytes())
                self.assertEqual(policy['manual_selector'], expected)
                self.assertEqual(policy['authorization'], 'direct')
                stage = manual[-1]['stage']
                build = manual[-2]['step']
                self.assertEqual(len(auto), 2)
                self.assertEqual([x['step']['name'] for x in auto], ['检查代码规范','运行单元测试'])
                self.assertNotIn('deploy', str(auto))
                self.assertNotIn('build', str(auto))
                self.assertNotIn('environment', str(auto))
                self.assertEqual(stage['deployment'], '华东 QA')
                self.assertIs(stage['condition'], build['condition'])
                self.assertIn('caches', build)
                upload, publish = [x['step'] for x in stage['steps']]
                self.assertEqual(upload['script'], policy['commands'])
                self.assertEqual(publish['script'], ['sh ci/release-site-qa.sh "$RELEASE_PLAN"'])
                self.assertEqual(publish['concurrency-group'], 'release-site-qa')
                for child in (upload, publish):
                    self.assertFalse({'deployment', 'environment', 'condition', 'trigger'} & child.keys())
                self.assertEqual(manual[-3]['step']['environment'], '华东 QA')
                self.assertNotIn('deployment', manual[-3]['step'])
                self.assertNotIn('environment', manual[-2]['step'])
                for entry in [auto, manual[:-3]]:
                    for item in entry:
                        self.assertFalse({'environment', 'deployment'} & item.get('step', {}).keys())
                custom = tree['pipelines']['custom']
                check_name = '检查华东 QA（site-qa）'
                prepare_name = f'构建并暂存华东 QA {label}（site-qa）'
                build_name = '仅构建' + (' ' if label[0].isascii() else '') + label + '（site-qa）'
                others = [build_name, check_name, prepare_name, '选择检查任务（site-qa）']
                preview = '预演华东 QA ' + label + '发布（site-qa）'
                drill = '验证发布程序与异常恢复（site-qa）'
                self.assertEqual(list(custom), others + [drill, preview, expected])
                self.assertNotIn('environment', str(custom[drill]))
                self.assertNotIn('deployment', str(custom[preview]))
                self.assertEqual(custom[preview][-1]['step']['environment'], '华东 QA')
                self.cmd(sys.executable,DEPLOY/'scripts/verify_draft.py','.')
                for key in (check_name, prepare_name):
                    self.assertEqual(custom[key][-1]['step']['environment'], '华东 QA')
                for key in others:
                    self.assertNotIn('deployment', str(custom[key]))
                self.assertEqual(custom[prepare_name][-1]['step']['trigger'], 'manual')
                self.assertIn('--deploy "$plan"', manual[-3]['step']['script'][0])
                lint = auto[0]['step']
                self.assertNotIn('condition', lint)
                self.assertEqual(lint['caches'], build['caches'])
                self.assertEqual(lint['script'], manual[2]['step']['script'])
                self.assertIn('test',auto[1]['step']['script'][-1])
                self.assertNotIn('environment', lint)
                self.assertIn('checkstyle:check' if stack == 'java' else 'lint', lint['script'][-1])
                for script in self.root.rglob('*.sh'):
                    self.cmd(BASH, '-n', script.relative_to(self.root).as_posix())
                self.root = parent

    def test_chinese_defaults_and_legacy(self):
        cmd = [sys.executable, DEPLOY / 'scripts/render.py', 'web']
        args = ['--id', 'qa-east', '--repo', 'team/app', '--branch', 'dev', '--release-scope', 'site-qa']
        for env, label in [('Test', '测试环境'), ('Staging', '预发布环境'), ('Production', '生产环境')]:
            self.cmd(*cmd, env, env, *args)
            folder = self.root / env
            spec = yaml.safe_load((folder / 'bitbucket-pipelines.yml').read_bytes())['pipelines']
            key = f'发布{label}前端（site-qa）'
            self.assertEqual(spec['custom'][key][-1]['stage']['deployment'], env)
            self.assertEqual(json.loads((folder / 'server/upload-policy.json').read_bytes())['manual_selector'], key)
        self.cmd(*cmd, 'Test', 'legacy', *args, '--legacy-names')
        legacy = yaml.safe_load((self.root / 'legacy/bitbucket-pipelines.yml').read_bytes())['pipelines']
        self.assertEqual(list(legacy['custom']), ['build-only', 'check-qa-east', 'prepare-qa-east',
                                                   'select-site-qa', 'drill-site-qa', 'preview-site-qa', 'release-site-qa'])
        self.assertEqual(json.loads((self.root / 'legacy/server/upload-policy.json').read_bytes())['manual_selector'],
                         'release-site-qa')
        self.cmd(*cmd, 'Test', 'mixed', *args, '--legacy-names', '--manual-name', '手动全量发布测试环境前端（东区）')
        mixed = yaml.safe_load((self.root / 'mixed/bitbucket-pipelines.yml').read_bytes())['pipelines']
        self.assertEqual(legacy['custom']['release-site-qa'], mixed['custom']['手动全量发布测试环境前端（东区）'])
        self.assertEqual(legacy['branches'], mixed['branches'])
        for bad in ('检查测试环境（site-qa）', 'release-site-qa', '部署*', ''):
            self.cmd(*cmd, 'Test', 'bad', *args, '--select-name', bad, ok=False)

    def test_ci_menu(self):
        cmd = [sys.executable, PIPELINE / 'scripts/task_matrix.py', PIPELINE / 'assets/tasks.json']
        for folder, args, name in [('cn', [], '选择检查任务（ci）'), ('old', ['--legacy-names'], 'select-ci'),
                                   ('friendly', ['--select-name', '仅检查代码规范和单元测试'], '仅检查代码规范和单元测试')]:
            self.cmd(*cmd, folder, *args)
            spec = yaml.safe_load((self.root / folder / 'bitbucket-pipelines.yml').read_bytes())['pipelines']
            self.assertEqual(list(spec['custom']), [name])
            self.assertNotIn('deployment', str(spec))
        for stack in ('web', 'java', 'php'):
            raw = yaml.safe_load((DEPLOY / 'assets' / stack / 'bitbucket-pipelines.yml').read_bytes())
            self.assertTrue(all(not key.isascii() for key in raw['pipelines']['custom']))

    def test_custom_name_and_stage(self):
        key = '手动全量发布测试环境前端'
        title = '部署测试环境前端'
        for bad in ('', 'bad*', 'select-site-qa', 'prepare-qa-east', 'check-qa-east', 'build-only',
                    '选择检查任务（site-qa）', '检查测试环境（site-qa）', '仅构建前端（site-qa）'):
            self.cmd(sys.executable, DEPLOY / 'scripts/render.py', 'web', 'Test', 'bad', '--manual-name', bad,
                     '--repo', 'team/app', '--branch', 'dev', '--release-scope', 'site-qa', '--id', 'qa-east', ok=False)
        tree = self.render(extra=['--manual-name', key, '--stage-name', title])
        stage = tree['pipelines']['custom'][key][-1]['stage']
        self.assertEqual(stage['name'], title)
        self.assertEqual(json.loads((self.root / 'server/upload-policy.json').read_bytes())['manual_selector'], key)
        check = [sys.executable, PIPELINE / 'scripts/check_yaml.py']
        info = json.loads(self.cmd(*check, 'bitbucket-pipelines.yml'))
        self.assertEqual([r['route'] for r in info['routes'] if r['deployments']], ['custom/' + key])
        for change in ({'condition': {}}, {'trigger': 'manual'}, {'environment': 'Prod'}, {'deployment': 'Test'},
                       {'script': [{'unquoted': 'oops'}]}):
            with patch.dict(stage['steps'][0]['step'], change):
                (self.root / 'bad.yml').write_bytes(yaml.safe_dump(tree).encode())
                self.cmd(*check, 'bad.yml', ok=False)
        stage['steps'][0] = {'parallel': []}
        (self.root / 'bad.yml').write_bytes(yaml.safe_dump(tree).encode())
        self.cmd(*check, 'bad.yml', ok=False)

    def test_receipt(self):
        stage = self.render()['pipelines']['custom']['发布华东 QA 前端（site-qa）'][-1]['stage']
        upload, publish = [x['step']['script'][0] for x in stage['steps']]
        base = self.init()
        self.env.update(RELEASE_PLAN='manual', RELEASE_ACTION='run', RELEASE_BASE=base, RELEASE_MARKER='9', RELEASE_TREE='e'*64)
        files = self.root / 'bin'
        files.mkdir()
        (files / 'sftp').write_bytes(br'''#!/bin/bash
set -eu
batch=$(cat)
path=$(printf '%s\n' "$batch" | awk '/^get /{gsub(/"/,"",$3);print $3}')
if [[ $batch == *'/status/preflight'* ]]; then
    printf 'PASS team/app qa-east web %s\n' "$(date +%s)" > "$path"
elif [[ $batch == *'/results/'* ]]; then
    if [[ $RESULT == ROLLED_BACK ]]; then
        printf 'FAILED qa-east 20 %s %s ROLLED_BACK\n' "$BITBUCKET_COMMIT" "$BITBUCKET_PIPELINE_UUID" > "$path"
        exit 0
    fi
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
        log = self.cmd(BASH, '-c', setup + upload)
        self.assertIn('ARTIFACT_UPLOAD_V1 qa-east 20 ' + base, log)
        self.cmd(BASH, '-c', setup + publish, ok=False, RELEASE_PLAN='bad', RESULT='OK')
        self.cmd(BASH, '-c', setup + publish, ok=False, RESULT='FAILED')
        self.cmd(BASH, '-c', setup + publish, ok=False, RESULT='ROLLED_BACK')
        self.assertEqual(self.git('tag'), 'deploy/site-qa/9')
        self.cmd(BASH, '-c', setup + publish, RESULT='OK')
        self.assertEqual(self.git('rev-parse', 'deploy/site-qa/20'), base)


class FirstRelease(Fixture):
    def setUp(self):
        super().setUp()
        self.render()
        self.base = self.init()
        self.gate = ['node','ci/change-gate.mjs','--tags','site-qa','--config','ci/site-qa.json','--prefix','RELEASE']
        self.out = self.root/'vars'
        self.file = self.root/'.git'/'state.json'

    def initial(self):
        self.git('tag','-d','deploy/site-qa/9')
        row = {k:v for k,v in self.status.items() if k not in ('marker','base','digest','run','success')}
        return dict(row,state='bootstrap',build='0',commit='bootstrap',initialized=True,history=0)

    def offline(self, row, ok=True, mode='smart'):
        self.file.write_text(json.dumps(row))
        return self.cmd(*self.gate, '--deploy',mode,'--preview','--snapshot',self.file,ok=ok,
                        BITBUCKET_PIPELINE_UUID='',BITBUCKET_COMMIT='',TEST_REPLIES='[]')

    def check(self,row,ok=True,mode='smart',later=None,*args):
        return self.cmd(*self.gate, '--deploy',mode,*args,ok=ok,
                        TEST_REPLIES=json.dumps([row]+[later or row]*4))

    def test_first_then_recheck(self):
        row = self.initial()
        self.assertIn('FIRST_FULL',self.offline(row))
        self.assertEqual(self.git('tag'),'')
        self.assertFalse(self.out.exists())
        self.assertIn('FIRST_FULL',self.check(row))
        self.assertEqual(self.out.read_text().splitlines(),['RELEASE_ACTION=run','RELEASE_BASE=bootstrap',
                         'RELEASE_MARKER=0','RELEASE_PLAN=manual','RELEASE_TREE='+'e'*64])
        self.out.unlink()
        self.check(row,True,'manual',None,'--check-base','bootstrap','--check-marker','0','--check-tree',row['tree'])
        self.check(row,False,'smart',None,'--check-base','bootstrap','--check-marker','0','--check-tree',row['tree'])
        self.assertFalse(self.out.exists())
        self.assertEqual(self.git('tag'),'')

    def test_no_fallback_for_lost_or_inconsistent_state(self):
        row = self.initial()
        for bad in [dict(initialized=False),dict(history=1),dict(checked_at=1),dict(checked_at=int(time.time())+3600),
                    dict(state='pending'),dict(state='drift'),dict(pending=True),dict(base='bootstrap'),
                    dict(success=True),dict(protocol=1),dict(contract='1'*64),dict(tree='broken'),dict(branch='main')]:
            self.check(dict(row,**bad),False,'manual')
        self.check(row,False,later=dict(row,tree='f'*64))
        self.cmd(*self.gate,'--deploy','smart',ok=False,TEST_REPLIES='[]')
        self.git('tag','deploy/site-qa/12')
        self.check(row,False)
        self.offline(row,False)
        self.assertFalse(self.out.exists())

    def test_no_local_snapshot_in_real_workflow(self):
        self.file.write_text(json.dumps(self.status))
        self.cmd(*self.gate,'--deploy','smart','--snapshot',self.file,ok=False)
        self.cmd(*self.gate,'--deploy','smart','--snapshot',self.file,'--preview',ok=False)
        self.cmd(*self.gate,'--deploy','smart','--snapshot','','--preview',ok=False)
        self.assertFalse(self.out.exists())

    def test_first_tag_lost_not_first_release(self):
        self.git('tag','-d','deploy/site-qa/9')
        info=self.offline(self.status)
        self.assertIn('TAG_MISSING',info)
        self.assertNotIn('FIRST_FULL',info)
        self.assertIn('decision: skip',info)
        self.assertEqual(self.git('tag'),'')
        self.check(self.status,False,later=dict(self.status,tree='b'*64))
        self.assertEqual(self.git('tag'),'')
        self.assertIn('TAG_REPAIRED',self.check(self.status))
        self.assertEqual(self.git('rev-parse','deploy/site-qa/9'),self.base)
        self.assertIn('RELEASE_ACTION=skip',self.out.read_text())

    def test_missing_successor_and_revert(self):
        version_b = self.snapshot('index.html','new business version')
        self.snapshot('index.html','base')
        state = dict(self.status, build='10', marker='9', base=self.base, history=2, commit=version_b)
        info = self.offline(state)
        self.assertIn('TAG_MISSING',info)
        self.assertIn('decision: run',info)
        self.assertIn('index.html',info)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.git('tag'),'deploy/site-qa/9')
        for bad in [dict(marker='8'),dict(base=version_b),dict(run=''),dict(success=False),dict(history=1)]:
            self.check(dict(state,**bad),False)
        self.assertEqual(self.git('tag'),'deploy/site-qa/9')
        self.assertIn('TAG_REPAIRED',self.check(state))
        self.assertEqual(self.git('rev-parse','deploy/site-qa/10'),version_b)
        self.assertIn('RELEASE_ACTION=run',self.out.read_text())
        self.out.unlink()
        self.check(dict(state,commit=self.base),False)
        self.assertFalse(self.out.exists())

    def test_preview_never_writes(self):
        self.out.write_text('kept')
        before=self.git('show-ref')
        self.cmd(*self.gate,'--deploy','smart','--preview')
        self.assertIn('FULL',self.offline(self.status,mode='manual'))
        self.assertEqual(self.git('show-ref'),before)
        self.assertEqual(self.out.read_text(),'kept')
        self.assertIn('decision: skip',self.offline(self.status))

class IntakeTests(Fixture):
    def facts(self, intent='ci', operator='agent', kind=None):
        if not kind:
            kind = 'ci' if intent == 'ci' else 'migrate'
        fields = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/intake.py', 'fields', intent, kind, '--legacy'))['fields']
        data = {key: [key + ' verified', '只读核对'] for key in fields}
        data.update(repo=['team/app','已读仓库'], branch=['feature/ui','用户指定'], sha=[SHA,'分支头'],
                    operator=[operator,'用户选择'])
        return dict(intent=intent, kind=kind, fields=data)

    def store(self, name, data):
        path = self.root/name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
        return path

    def issue(self, data, name='round1', skill=DEPLOY, ok=True):
        raw = self.cmd(sys.executable, skill/'scripts/intake.py', 'issue', self.store(name+'.json',data), name, ok=ok)
        if not ok:
            return
        report = json.loads(raw)
        self.assertTrue(report['stop'])
        return report

    def review(self, data, confirmed=True, answers=None, ok=False, name='round1'):
        args = ['--issued', self.root/name/'issued.json', '--current', self.store('current.json', data)]
        if confirmed:
            args += ['--confirmed']
        if answers is not None:
            args += ['--answers', self.store('answers.json', answers)]
        raw = self.cmd(sys.executable, PIPELINE/'scripts/intake.py', 'review', *args, ok=ok)
        if raw:
            result = json.loads(raw)
            self.assertEqual(result['stop'], not ok)
            return result

    def test_willingness_to_proceed_is_not_a_missing_fact(self):
        data = self.facts('configure')
        del data['fields']['host']
        first = self.issue(data)
        for message in ('我接受风险','先继续','没问题','暂不补','继续吧！'):
            data['fields']['host'] = [message, '用户回复']
            report = self.review(data, answers={'id':first['id'],'changes':{'host':message}})
            self.assertTrue(report['stop'])
            self.assertEqual(report['warning']['first'],'host')
            self.assertEqual(report['state'],'needs_input')

    def test_partial_confirmation_explains_each_blocker_before_actions(self):
        data = self.facts('configure')
        for key in ('host','legacy','recovery'):
            del data['fields'][key]
        first = self.issue(data)
        self.assertTrue(first['stop'])
        self.assertEqual(first['warning']['first'],'host')
        self.assertTrue(first['warning']['alternative'])
        review = self.review(data,confirmed=True)
        self.assertEqual(review['warning'],first['warning'])
        self.assertEqual([r['id'] for r in review['impacts']],['host','legacy','recovery'])
        self.assertEqual(review['state'],'needs_input')
        md=(self.root/'round1/checklist.md').read_text(encoding='utf8')
        self.assertLess(md.index(first['warning']['headline']),md.index('| repo |'))
        for row in first['missing']:
            self.assertTrue(row['stage'] and row['impact'] and row['help'])
            self.assertIn(row['impact'], md)
            self.assertIn(row['stage'], md)
        for src in [DEPLOY,PIPELINE]:
            plan=json.loads(self.cmd(sys.executable,src/'scripts/plan_work.py','configure',
                            '--issued','round1/issued.json','--current','round1.json',
                            '--operator','agent','--confirmed','--allow','push','--allow','server','--allow','publish'))
            self.assertTrue(plan['intake']['stop'] and plan['read_only'])
            self.assertIn(first['warning']['impact'],plan['stop'])
            self.assertEqual(plan['in_scope']+plan['eligible_after_checks']+plan['confirm_each'],[])

    def test_partial_responses_move_the_first_affected_step(self):
        data = self.facts('configure')
        prior = {key:data['fields'].pop(key) for key in ['access','host','recovery']}
        first = self.issue(data)
        self.assertEqual(first['warning']['first'],'access')
        self.assertFalse(first['warning']['alternative'])
        edits = dict(id=first['id'],changes={})
        for k, following in [('access','host'),('host','recovery'),('recovery',None)]:
            data['fields'][k] = prior[k]
            edits['changes'][k] = prior[k][0]
            r = self.review(data,answers=edits,ok=not following)
            if following:
                self.assertTrue(r['stop'])
                self.assertEqual(r['warning']['first'],following)
                self.assertNotIn(k, [x['id'] for x in r['impacts']])
            else:
                self.assertEqual(r['state'],'ready')
                self.assertNotIn('warning',r)
                self.assertNotIn('impacts',r)

    def test_forecasts_respect_intent_and_input_conflicts(self):
        data = self.facts('ci')
        data['fields']['project'] = ['锁文件不匹配','只读检查']
        first = self.issue(data)
        self.assertEqual(first['warning']['first'],'project')
        self.assertIn('安装',first['warning']['impact'])
        self.assertFalse(first['warning']['alternative'])
        data = self.facts('release')
        del data['fields']['connection']
        r = self.issue(data,'publish')
        self.assertEqual(r['warning']['first'],'connection')
        self.assertFalse(r['warning']['alternative'])
        data = self.facts('configure')
        first = self.issue(data,'mismatch')
        self.assertNotIn('warning',first)
        bad = dict(id=first['id'],changes={'environment':'different-site'})
        report = self.review(data,name='mismatch',answers=bad)
        self.assertTrue(report['stop'])
        self.assertEqual(report['warning']['first'],'environment')
        self.assertFalse(report['warning']['alternative'])
        self.assertNotIn('different-site', json.dumps(report,ensure_ascii=False))
        self.assertNotIn('提交',report['warning']['stage'])

    def test_all_fields_have_matching_web_and_cli_forecasts(self):
        import re
        seen=set()
        for kind in ('ci','new','migrate','unknown'):
            intent = 'ci' if kind=='ci' else 'configure'
            first = self.issue(dict(intent=intent,kind=kind,fields={}),kind)
            html = (self.root/kind/'checklist.html').read_text(encoding='utf8')
            model=json.loads(re.search(r'<script id="model" type="application/json">(.*?)</script>',html).group(1))
            rows={r['id']:r for r in model['rows']}
            self.assertEqual(first['warning']['first'], min(rows,key=lambda k:rows[k]['priority']))
            self.assertEqual(set(rows),{q['id'] for q in first['missing']})
            for row in first['missing']:
                seen.add(row['id'])
                for prop in ('stage','impact','help','priority'):
                    self.assertEqual(row[prop],rows[row['id']][prop])
            if kind=='ci':
                self.assertEqual(model['options'],{})
                self.assertNotIn('environment',rows)
        self.assertEqual(len(seen),17)

    def test_first_reply_contains_usable_flow_and_offline_copy(self):
        import base64
        import re
        from urllib.parse import unquote
        for skill, intent, kind, route in (
            (PIPELINE,'ci','ci','CI 检查'), (DEPLOY,'configure','migrate','本次不发布'),
            (PIPELINE,'draft','ci','隔离目录'), (DEPLOY,'release','new','已有入口'),
            (DEPLOY,'configure-release','migrate','发布一次')):
            with self.subTest(intent=intent):
                facts = self.split_facts(intent,kind)
                if intent=='configure-release':
                    del facts['fields']['host.root']
                folder='首轮 #('+intent+')'
                report=self.issue(facts,name=folder,skill=skill)
                reply=report['reply_markdown']
                self.assertIn(route,reply)
                self.assertIn('第 1 步',reply)
                self.assertNotIn('issued.json',reply)
                self.assertNotIn('data:image/',reply)
                self.assertEqual(report['state'],'needs_input' if intent=='configure-release' else 'await_confirmation')
                if report['missing']:
                    self.assertLess(reply.index(report['warning']['impact']),reply.index('!['))
                else:
                    self.assertIn('无需回传',reply)
                links=re.findall(r'\]\(([^)]+)\)',reply)
                self.assertEqual([Path(unquote(link)) for link in links],
                                 [self.root.resolve()/folder/n for n in ('checklist.html','release-flow.png','release-flow.png')])
                emitted=self.root/folder
                png=(emitted/'release-flow.png').read_bytes()
                self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertEqual(png,(skill/'assets/release-flow.png').read_bytes())
                md=(emitted/'checklist.md').read_text(encoding='utf8')
                self.assertRegex(md,r'!\[[^\]]+\]\(release-flow\.png\)')
                page=(emitted/'checklist.html').read_text(encoding='utf8')
                self.assertIn(route,page)
                self.assertIn('img-src data:',page)
                self.assertNotRegex(page,r'<(?:script|img|iframe)[^>]*\ssrc=["\'](?!data:image/png;base64,)')
                encoded=re.findall(r'src="data:image/png;base64,([^"]+)"',page)
                self.assertEqual(len(encoded),1)
                self.assertEqual(base64.b64decode(encoded[0],validate=True),png)
                self.assertNotIn('data:image/',(emitted/'issued.json').read_text(encoding='utf8'))
                self.assertFalse((self.root/'bitbucket-pipelines.yml').exists())

    def test_first_plan_requires_flow_but_read_only_answers_do_not(self):
        for skill in (DEPLOY,PIPELINE):
            for task in ('ci','configure-release','preview','diagnose'):
                plan=json.loads(self.cmd(sys.executable,skill/'scripts/plan_work.py',task))
                should_issue=task in ('ci','configure-release')
                self.assertEqual(any('整体流程图' in item for item in plan['deliver']),should_issue)
                self.assertEqual(plan['intake']['stop'],should_issue)
                self.assertEqual(plan['eligible_after_checks'],[])

    def test_complete_first_round_stops_then_confirmation_needs_no_file(self):
        data = self.facts()
        first = self.issue(data)
        self.assertEqual(first['state'], 'await_confirmation')
        self.assertFalse(first['missing'])
        self.assertEqual({p.name for p in (self.root/'round1').iterdir()}, {'issued.json','checklist.md','checklist.html','release-flow.png'})
        self.assertEqual(self.review(data, confirmed=False)['state'], 'await_confirmation')
        self.assertEqual(self.review(data, ok=True)['state'], 'ready')
        self.assertFalse((self.root/'bitbucket-pipelines.yml').exists())
        self.issue(data, name='round1', ok=False)

    def test_short_confirm_cannot_fill_gaps_or_accept_silent_additions(self):
        data = self.facts('configure')
        del data['fields']['host']
        data['fields']['legacy'] = ['已知旧渠道，仍缺版本','待核实最近一次发布']
        first = self.issue(data, skill=PIPELINE)
        self.assertEqual([r['id'] for r in first['missing']], ['host','legacy'])
        self.assertTrue(all(q['help'] for q in first['missing']))
        self.assertEqual(self.review(data)['state'], 'needs_input')
        data['fields']['host'] = ['web-qa /srv/qa', '台账']
        answers = dict(id=first['id'], changes={'host':'web-qa /srv/qa'})
        self.assertEqual([q['id'] for q in self.review(data,answers=answers)['missing']], ['legacy'])
        data['fields']['legacy'] = ['保留上次验收版本','已查旧任务']
        self.assertEqual(self.review(data,answers=answers)['state'], 'await_confirmation')
        answers['changes']['legacy'] = '保留上次验收版本'
        self.assertEqual(self.review(data,answers=answers,ok=True)['state'], 'ready')
        answers['changes']['host'] = '另一个目标'
        self.assertEqual(self.review(data,answers=answers)['pending'], ['host'])
        updated = self.issue(data,'round2')
        self.assertNotEqual(first['id'],updated['id'])
        self.assertIsNone(self.review(data,answers=answers,name='round2'))
        self.assertEqual(self.review(data,name='round2',ok=True)['state'], 'ready')

    def test_manifest_and_lock_agree_before_issuing_complete_checklist(self):
        for src in (DEPLOY, PIPELINE):
            def inspect():
                return json.loads(self.cmd(sys.executable,src/'scripts/inspect_repo.py',self.root))['warnings']
            manifest = {'devDependencies': {'eslint': '9.9.0'}}
            self.store('package.json', manifest)
            lock = {'lockfileVersion': 3}
            self.store('package-lock.json',lock)
            self.assertEqual(len(inspect()),1)
            lock.update(packages={'':{}, 'node_modules/eslint':{'version':'9.9.0'}})
            self.store('package-lock.json',lock)
            self.assertEqual(len(inspect()),1)
            lock['packages'][''] = manifest
            self.store('package-lock.json',lock)
            self.assertEqual(inspect(),[])
            self.store('package.json',{})
            self.store('package-lock.json',dict(lockfileVersion=3,packages={'':{}}))
            self.assertEqual(inspect(),[])
        data=self.facts()
        data['fields']['project']=['本地声明与锁文件不匹配','项目文件']
        data['fields']['tasks']=['推送 lint，需先核实安装方式','现有脚本']
        self.assertEqual([q['id'] for q in self.issue(data)['missing']],['project','tasks'])
        self.assertTrue(self.review(data)['stop'])

    def test_refuse_output_in_repository_and_unresolved_phrases(self):
        data = self.facts()
        self.init()
        self.issue(data, 'in-project', ok=False)
        self.assertFalse((self.root/'in-project').exists())
        self.assertFalse((self.root/'bitbucket-pipelines.yml').exists())

    def test_pending_approval_or_request_for_help_needs_input(self):
        data = self.facts('configure')
        data['fields']['policy'] = ['Test 已有，实际审批待查','平台读取']
        data['fields']['legacy'] = ['请指导','用户回复']
        first = self.issue(data)
        self.assertEqual([i['id'] for i in first['missing']], ['policy','legacy'])
        self.assertEqual(self.review(data)['state'],'needs_input')

    def test_drift_reissues_and_preserves_original(self):
        data = self.facts('configure')
        self.issue(data)
        original = self.root/'round1/issued.json'
        before = original.read_bytes()
        for key in ['repo','branch','sha','environment','access','existing','boundary','operator']:
            prior = data['fields'][key][0]
            data['fields'][key][0] = {'operator':'step', 'repo':'other/app', 'sha':'b'*40}.get(key,'different')
            self.assertEqual(self.review(data)['changed'], [key])
            data['fields'][key][0] = prior
        self.assertEqual(self.review(self.facts('release'))['state'],'reissue')
        self.assertEqual(original.read_bytes(),before)
        forged = json.loads(before)
        forged['data']['fields']['repo'][0] = 'another/app'
        self.store('round1/issued.json',forged)
        self.assertIsNone(self.review(data))

    def test_only_applicable_inputs_and_no_guessed_legacy_policy(self):
        ci = self.facts()
        self.assertFalse(set(ci['fields']) & {'environment','host','connection','policy','build','recovery','legacy'})
        offline = self.facts('draft', kind='ci')
        self.assertEqual(ci['fields'],offline['fields'])
        unknown = self.facts('configure',kind='unknown')
        self.assertIn('kind',[r['id'] for r in self.issue(unknown,'unknown')['missing']])
        new = self.facts('configure',kind='new')
        new['fields']['policy'] = ['手动启动后直接发布','建议，运维确认没有既有策略']
        self.assertNotIn('legacy',new['fields'])
        self.assertFalse(self.issue(new,'new')['missing'])
        old = self.facts('configure')
        old['fields']['policy'] = new['fields']['policy']
        self.assertEqual([r['id'] for r in self.issue(old,'old')['missing']],['policy'])

    def test_operator_aliases_and_evidence_validation(self):
        for i, (raw, canon) in enumerate([('全包','agent'),('Agent 全包','agent'),('用户手操','user'),('逐项代办','step')]):
            data = self.facts(operator=raw)
            name = 'case'+str(i)
            self.assertFalse(self.issue(data,name)['missing'])
            issued = json.loads((self.root/name/'issued.json').read_bytes())
            self.assertEqual(issued['data']['fields']['operator'][0],canon)
            plan = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/plan_work.py','ci','--operator',canon,
                                      '--issued',self.root/name/'issued.json','--current',name+'.json','--confirmed'))
            self.assertEqual(plan['intake']['state'],'ready')
        self.issue(self.facts(operator='仅改文件并继续等待'),'malformed',ok=False)
        data = self.facts()
        data['fields']['repo'][0] = 'app'
        data['fields']['sha'][0] = '123'
        data['fields']['access'][1] = ''
        data['fields']['existing'][0] = '待核实触发'
        self.assertEqual([r['id'] for r in self.issue(data)['missing']],['repo','sha','access','existing'])

    def test_data_is_inert_offline_and_obvious_secrets_rejected(self):
        data = self.facts()
        untrusted = '</script><img src=x onerror="alert(1)">[link](https://example.invalid)|x'
        data['fields']['project'][0] = untrusted
        first = self.issue(data)
        for ext in ['md','html']:
            text = (self.root/f'round1/checklist.{ext}').read_text(encoding='utf8')
            self.assertNotIn(untrusted,text)
            self.assertNotIn('<img src=x',text)
        self.assertIsNone(self.review(data,answers=dict(id=first['id'],changes={'approve':'yes'})))
        self.assertIsNone(self.review(data,answers=dict(id=first['id'],changes={},confirmed=True)))
        for val in ['-----BEGIN OPENSSH PRIVATE KEY-----','https://user:pass@invalid.example','TOKEN=example','Bearer example']:
            data['fields']['access'][0] = val
            self.issue(data,'unsafe',ok=False)
            self.assertFalse((self.root/'unsafe').exists())
        bad = self.root/'bad.json'
        bad.write_text('{"intent":"ci","intent":"ci","kind":"ci","fields":{}}')
        self.cmd(sys.executable,DEPLOY/'scripts/intake.py','issue',bad,'bad',ok=False)

    def test_plan_needs_matching_review_and_separate_authority(self):
        for src in (DEPLOY,PIPELINE):
            for mode in ('ci','configure','draft','release'):
                cmd = [sys.executable,src/'scripts/plan_work.py',mode,'--operator','agent','--allow','push','--allow','publish']
                first = json.loads(self.cmd(*cmd))
                self.assertTrue(first['read_only'] and first['intake']['stop'])
                self.assertEqual(first['eligible_after_checks']+first['confirm_each'],[])
                self.cmd(*cmd,'--confirmed',ok=False)
        data = self.facts()
        self.issue(data)
        def scope(mode,operator,*flags):
            return json.loads(self.cmd(sys.executable,DEPLOY/'scripts/plan_work.py',mode,'--operator',operator,
                            '--issued','round1/issued.json','--current','round1.json','--confirmed',*flags))
        self.assertEqual(scope('ci','agent')['eligible_after_checks'],[])
        self.assertEqual(scope('configure','agent','--allow','server')['intake']['state'],'scope_mismatch')
        self.assertEqual(scope('ci','step','--allow','push')['confirm_each'],[])
        self.assertEqual(scope('ci','agent','--allow','push')['eligible_after_checks'],['推送'])

    def test_candidate_branch_pins_sha_without_manual_copy(self):
        data = self.facts()
        data['fields']['branch'] = ['main', '待确认分支，远端默认分支']
        data['fields']['sha'] = [SHA, '已读 main，待确认分支']
        first = self.issue(data)
        self.assertEqual([(r['id'], r['owner']) for r in first['missing']], [('branch','user'), ('sha','agent')])
        data['fields']['branch'][1] = '用户选定'
        data['fields']['sha'][1] = '再次读取相同分支头'
        answers = dict(id=first['id'], changes={'branch':'就是main'})
        self.assertEqual(self.review(data, answers=answers, ok=True)['state'], 'ready')
        self.assertEqual(self.review(data, answers=answers, confirmed=False)['state'], 'await_confirmation')
        for reply in ['main 或 dev','不要 main','main/next', 'MAIN', 'main，顺便推送']:
            conflict = dict(id=first['id'], changes={'branch':reply})
            self.assertEqual(self.review(data, answers=conflict)['pending'], ['branch'])
        data['fields']['sha'][0] = 'b'*40
        self.assertEqual(self.review(data, answers=answers)['changed'], ['sha'])
        data['fields']['sha'][0] = SHA
        data['fields']['branch'][0] = 'other'
        answers['changes']['branch'] = 'other'
        self.assertTrue(self.review(data, answers=answers)['stop'])

    def test_executor_is_not_authorization_and_unknown_can_be_resolved(self):
        data = self.facts('configure',kind='unknown')
        data['fields']['operator'] = ['agent', '指定子代理执行，主代理监督']
        first = self.issue(data)
        self.assertEqual({r['id'] for r in first['missing']}, {'kind','operator'})
        original = json.loads((self.root/'round1/issued.json').read_bytes())
        self.assertEqual(original['data']['fields']['operator'][0], '')
        new = self.facts('configure',kind='migrate')
        answers = dict(id=first['id'], changes={'kind':'migrate','operator':'Agent 全包'})
        self.assertEqual(self.review(new, answers=answers)['state'], 'await_confirmation')
        answers['changes']['legacy'] = new['fields']['legacy'][0]
        self.assertEqual(self.review(new, answers=answers, ok=True)['state'], 'ready')
        new['fields']['environment'][0] = 'other'
        self.assertEqual(self.review(new, answers=answers)['state'], 'reissue')

    def dom_fixture(self):
        return r'''
const assert = require('node:assert/strict')
const html = require('node:fs').readFileSync('round1/checklist.html','utf8')
const elements = {}
const make = tag => ({
    tagName: tag.toUpperCase(), children: [], style:{}, hidden:false,
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items},
    setAttribute(){}, addEventListener(){}, focus(){}, select(){}, scrollIntoView(){},
})
const getElementById = id => elements[id] ??= make('div')
global.document={createElement:make,getElementById}
global.window={addEventListener(){}}
global.Option=class {}
getElementById('model').textContent=html.match(/<script id="model" type="application\/json">(.*?)<\/script>/s)[1]
const run=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1]
require('node:vm').runInThisContext(run+'\n;global.formFields=fields')
'''

    def test_split_offline_page_restore_and_hidden_fields(self):
        data = self.split_facts()
        del data['fields']['connection.user']
        del data['fields']['boundary.push']
        first = self.issue(data)
        code = self.dom_fixture() + r'''
const api = require('node:vm').runInThisContext('({restoreAnswers,collect,byKey,setValue,model})')
const restored = {id:api.model.id, changes:{'connection.user':'deploy','boundary.push':'allow'}}
assert.throws(()=>api.restoreAnswers({...restored,id:'other'}))
assert.throws(()=>api.restoreAnswers({...restored,changes:{'sha':'c'.repeat(40)}}))
assert.throws(()=>api.restoreAnswers({...restored,changes:{'connection.method':'platform','connection.user':'guest'}}))
api.restoreAnswers(restored)
assert.deepEqual(api.collect().changes,restored.changes)
api.setValue(api.byKey.get('project.module'),'.')
assert.equal(api.collect().count,0)
api.setValue(api.byKey.get('host.root'),'/')
assert.equal(api.collect().count,1)
for(const key of ['project.module','host.root']){
    const r=api.byKey.get(key)
    api.setValue(r,r.value)
}
assert.throws(()=>api.restoreAnswers(restored))
api.setValue(api.byKey.get('connection.method'),'platform')
const managed=api.collect().changes
assert.equal(managed['connection.method'],'platform')
assert.ok(!Object.hasOwn(managed,'connection.user'))
api.setValue(api.byKey.get('connection.method'),'ssh')
elements.show.onclick()
assert.ok(!elements.reply.value.includes('sha ='))
assert.ok(elements.reply.value.includes('connection.user = deploy'))
api.setValue(api.byKey.get('connection.key'),'https://test:private@example.invalid/')
assert.equal(api.collect(),null)
console.log(JSON.stringify(restored))
'''
        answers = json.loads(self.cmd('node','-e',code))
        self.assertEqual(answers['id'],first['id'])
        self.assertEqual(self.review(self.split_facts(),answers=answers,ok=True)['state'],'ready')

    def test_no_browser_form_replies(self):
        data = self.facts()
        data['fields']['branch'][1] = '待确认候选'
        data['fields']['sha'][1] = '待确认后重读'
        self.issue(data)
        # Exercise the shipped JS against a tiny in-memory DOM, without a browser or network.
        result = self.cmd('node', '-e', self.dom_fixture() + r'''
const sha=formFields.find(r=>r.id==='sha')
assert.equal(sha.input.readOnly,true)
const branch=formFields.find(r=>r.id==='branch')
branch.node.children[1].children.find(x=>x.tagName==='BUTTON').onclick()
elements.show.onclick()
assert.equal(elements.requestLimit.hidden,true)
console.log(elements.reply.value)
''')
        self.assertIn('branch = feature/ui',result)
        self.assertIn('Agent',result)
        self.assertNotIn('请指导我补齐核对版本',result)
        self.assertNotIn('sha =',result)

    def split_facts(self, intent='configure-release', kind='migrate', operator='agent'):
        spec = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/intake.py', 'fields', intent, kind, '--guide'))
        fields = {}
        for key, row in spec.items():
            if row['optional'] or (row['when'] and row['when'][0]=='kind') or key=='kind':
                continue
            fields[key] = [next(iter(row['choices']), key+' verified'), '本次用户明确指定']
        fields.update(repo=['team/app','已读仓库'], branch=['main','用户指定'], sha=[SHA,'已核对分支头'],
                      operator=[operator,'本次用户选择'])
        if 'connection.user' in fields:
            fields['connection.user'] = ['deploy','运维记录']
            fields['connection.address'] = ['origin.example.invalid','运维记录']
        return dict(layout='split',intent=intent,kind=kind,fields=fields)

    def split_plan(self, data, *actions, phase=None, handoff=None, operator=None, ok=True, answers=None):
        args = ['--operator', operator or data['fields']['operator'][0], '--confirmed', '--issued', self.root/'round1/issued.json',
                '--current', self.store('fresh.json', data)]
        if phase:
            args += ['--phase',phase]
        if handoff is not None:
            args += ['--handoff',self.store('handoff.json',handoff)]
        if answers is not None:
            args += ['--answers',self.store('forplan.json',answers)]
        for action in actions:
            args += ['--allow',action]
        raw = self.cmd(sys.executable, PIPELINE/'scripts/plan_work.py',data['intent'],*args,ok=ok)
        if ok:
            return json.loads(raw)

    def test_split_utf8_help_and_incorrect_current_input(self):
        data = self.split_facts('ci','ci')
        self.issue(data)
        issued = self.root/'round1/issued.json'
        def run(script, *args):
            return subprocess.run([sys.executable,script,*args],env={**self.env,'PYTHONIOENCODING':'gbk','PYTHONUTF8':'0'},
                                  capture_output=True,encoding='utf-8',cwd=self.root,timeout=40)
        guide = run(DEPLOY/'scripts/intake.py','fields','ci','ci','--guide')
        self.assertEqual(guide.returncode,0)
        self.assertIn('依据',guide.stderr)
        self.assertIn('仓库',json.loads(guide.stdout)['repo']['title'])
        for script, intent in [(DEPLOY/'scripts/intake.py','review'),(PIPELINE/'scripts/plan_work.py','ci')]:
            result = run(script,intent,'--issued',issued,'--current',issued,'--confirmed')
            self.assertEqual(result.returncode,2 if intent=='ci' else 1)
            self.assertIn('原单',result.stderr)
            self.assertIn('data',result.stderr)
            self.assertNotIn('Traceback',result.stderr)

    def test_split_defaults_and_legacy_do_not_mix(self):
        for intent, kind in [('ci','ci'),('configure','new'),('draft','unknown'),('release','migrate')]:
            args = ['fields',intent,kind]
            current = json.loads(self.cmd(sys.executable, PIPELINE/'scripts/intake.py',*args))
            legacy = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/intake.py',*args,'--legacy'))
            self.assertEqual(current['layout'],'split')
            self.assertNotIn('layout',legacy)
            self.assertIn('access.role',current['fields'])
            self.assertIn('access',legacy['fields'])
            self.assertEqual('connection.user' in current['fields'],intent in ('configure','release'))
            self.assertEqual('boundary.publish' in current['fields'],intent=='release')
        self.cmd(sys.executable, PIPELINE/'scripts/intake.py','fields','configure-release','migrate','--legacy',ok=False)
        data = self.split_facts()
        self.issue(data)
        self.review(self.facts('configure'),ok=False)
        self.assertEqual(json.loads((self.root/'round1/issued.json').read_text(encoding='utf8'))['version'],2)

    def test_split_combined_limits_configuration_and_release(self):
        data = self.split_facts()
        self.assertEqual(self.issue(data)['state'],'await_confirmation')
        self.assertEqual(self.review(data,confirmed=False)['state'],'await_confirmation')
        self.assertEqual(self.split_plan(data,'publish')['action_state'],'choose_phase')
        a = self.split_plan(data,'publish','push','server','build',phase='configure')
        self.assertEqual(a['eligible_after_checks'],['推送','更新服务端配置'])
        self.assertEqual(a['ignored_out_of_scope'],['启动本次发布'])
        self.assertEqual(a['blocked_by_form'],['云端仅构建'])
        b = self.split_plan(data,'publish','rollback','push','server',phase='release')
        self.assertEqual(set(b['eligible_after_checks']),{'启动本次发布','发布失败时回退'})
        self.assertFalse(self.split_plan(data,'rollback',phase='release')['eligible_after_checks'])
        self.assertTrue(self.split_plan(data,'inspect',phase='configure')['read_only'])
        self.assertFalse(self.split_plan(data,phase='release')['eligible_after_checks'])
        self.assertEqual(self.split_plan(data,'publish',phase='release',operator='step')['intake']['state'],'scope_mismatch')

    def test_split_preselection_and_permission_do_not_grant_an_action(self):
        data = self.split_facts()
        data['fields']['boundary.publish'] = ['allow','建议，之前的历史授权']
        first = self.issue(data)
        self.assertEqual(first['warning']['first'],'boundary.publish')
        saved = json.loads((self.root/'round1/issued.json').read_text(encoding='utf8'))
        self.assertEqual(saved['data']['fields']['boundary.publish'][0],'')
        data['fields']['boundary.publish'] = ['deny','用户本次明确回答']
        answers = dict(id=first['id'],changes={'boundary.publish':'不允许'})
        result = self.split_plan(data,'publish','rollback',phase='release',answers=answers)
        self.assertEqual(result['intake']['state'],'ready')
        self.assertEqual(result['action_state'],'no_actions')
        self.assertEqual(result['blocked_by_form'],['启动本次发布'])
        self.assertEqual(result['eligible_after_checks'],[])
        self.assertEqual(self.review(data)['state'],'await_confirmation')

    def test_split_optional_build_cannot_be_granted_by_a_silent_refresh(self):
        data = self.split_facts()
        first = self.issue(data)
        data['fields']['boundary.build'] = ['allow','本次用户要求']
        self.assertEqual(self.review(data)['state'],'await_confirmation')
        self.assertEqual(self.split_plan(data,'build',phase='configure')['eligible_after_checks'],[])
        answers = dict(id=first['id'],changes={'boundary.build':'allow'})
        self.assertEqual(self.split_plan(data,'build',phase='configure',answers=answers)['eligible_after_checks'],['云端仅构建'])

    def test_split_configuration_and_ci_do_not_upgrade(self):
        for intent, kind in [('ci','ci'),('configure','new')]:
            data = self.split_facts(intent,kind)
            self.issue(data,name=intent)
            args = [intent,'--operator','agent','--issued',self.root/intent/'issued.json','--current',self.store('fresh.json',data),
                    '--confirmed','--allow','publish','--allow','local']
            result = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/plan_work.py',*args))
            self.assertEqual(result['eligible_after_checks'],['修改本地仓库'])
            self.assertIn('启动本次发布',result['forbidden'])
            self.cmd(sys.executable, DEPLOY/'scripts/plan_work.py',*args,'--phase','release',ok=False)

    def test_split_operator_and_per_step_stay_distinct(self):
        data = self.split_facts('release','new','step')
        self.issue(data)
        result = self.split_plan(data,'publish')
        self.assertEqual(result['action_state'],'confirm_each')
        self.assertEqual(result['eligible_after_checks'],[])
        self.assertEqual(result['confirm_each'],['启动本次发布'])
        data['fields']['operator'][0] = 'user'
        self.issue(data,name='manual')
        args = ['release','--operator','user','--issued',self.root/'manual/issued.json','--current',self.store('user.json',data),
                '--confirmed','--allow','publish']
        result = json.loads(self.cmd(sys.executable, DEPLOY/'scripts/plan_work.py',*args))
        self.assertEqual(result['action_state'],'user')
        self.assertEqual(result['eligible_after_checks'],[])

    def test_split_unknown_site_requires_new_legacy_answers(self):
        data = self.split_facts(kind='unknown')
        initial = self.issue(data)
        self.assertEqual([m['id'] for m in initial['missing']],['kind'])
        new = self.split_facts(kind='migrate')
        answer = dict(id=initial['id'],changes={'kind':'migrate'})
        self.assertEqual(self.review(new,answers=answer)['state'],'await_confirmation')
        answer['changes'].update({k:v[0] for k,v in new['fields'].items() if k.startswith('legacy.')})
        self.assertEqual(self.review(new,answers=answer,ok=True)['state'],'ready')
        self.assertEqual(self.review(self.split_facts(kind='new'),answers=dict(id=initial['id'],changes={'kind':'new'}),ok=True)['state'],'ready')
        tip = 'b'*40
        new['fields']['sha'][0] = tip
        handoff = dict(id=initial['id'],parents=[SHA],local_sha=tip,remote_sha=tip,branch='main',repo='team/app',
                       environment=new['fields']['environment.name'][0],diff_reviewed=True,checks_passed=True)
        released = self.split_plan(new,'publish',answers=answer,phase='release',handoff=handoff)
        self.assertEqual(released['eligible_after_checks'],['启动本次发布'])

    def test_split_module_root_is_distinct_from_server_root(self):
        data = self.split_facts()
        data['fields']['host.login'] = ['/','公开入口']
        for index,root in enumerate(('.','./','项目根目录')):
            data['fields']['project.module'] = [root,'项目清单']
            self.assertEqual(self.issue(data,name=f'root{index}')['state'],'await_confirmation')
        data['fields']['project.module'][0] = '/'
        data['fields']['host.root'] = ['/','目标待查']
        first = self.issue(data)
        self.assertEqual({m['id'] for m in first['missing']},{'project.module','host.root'})
        self.assertIn('项目根目录',next(m for m in first['missing'] if m['id']=='project.module')['gap'])

    def test_split_ssh_is_independent_of_the_site_and_optional_for_managed_hosts(self):
        data = self.split_facts()
        for key in ['connection.user','connection.key','connection.trust','connection.method']:
            del data['fields'][key]
        first = self.issue(data)
        self.assertEqual([r['id'] for r in first['missing']],['connection.method'])
        ssh = self.split_facts()
        reply = dict(id=first['id'],changes={'connection.method':'ssh'})
        self.assertEqual(self.review(ssh,answers=reply)['state'],'await_confirmation')
        reply['changes'].update({k:ssh['fields'][k][0] for k in ['connection.user','connection.trust','connection.key']})
        self.assertEqual(self.review(ssh,answers=reply,ok=True)['state'],'ready')
        data['fields']['connection.method'] = ['platform','托管商确认']
        self.assertEqual(self.review(data,answers=dict(id=first['id'],changes={'connection.method':'platform'}),ok=True)['state'],'ready')
        data['fields']['connection.user'] = ['root','旧资料']
        self.issue(data,name='hidden',ok=False)

    def test_split_help_is_a_pending_question_and_safety_is_checked(self):
        data = self.split_facts()
        data['fields']['host.root'] = ['请 Agent 只读核实','用户回答']
        data['fields']['connection.port'] = ['99999','旧配置']
        data['fields']['connection.user'] = ['guest@host','用户回答']
        first = self.issue(data)
        self.assertEqual({r['id'] for r in first['missing']},{'host.root','connection.port','connection.user'})
        self.assertEqual(first['warning']['first'],'host.root')
        self.assertIn('覆盖',first['warning']['impact'])
        self.assertTrue(self.split_plan(data,'publish',phase='release')['read_only'])
        data['fields']['connection.key'] = ['https://user:pass@example.invalid/','无效输入']
        self.issue(data,name='unsafe',ok=False)
        data['fields']['connection.key'] = ['~/.ssh/key','用户回答']
        data['fields']['boundary.publish'] = ['maybe','用户回答']
        self.issue(data,name='bad',ok=False)

    def test_split_target_drift_and_authority_expansion_are_visible(self):
        data = self.split_facts()
        data['fields']['boundary.publish'] = ['deny','用户回答']
        self.issue(data)
        data['fields']['connection.user'][0] = 'someone'
        data['fields']['boundary.publish'][0] = 'allow'
        review = self.review(data)
        self.assertEqual(review['state'],'reissue')
        self.assertEqual(set(review['changed']),{'connection.user','boundary.publish'})
        self.assertEqual(self.split_plan(data,'publish',phase='release')['eligible_after_checks'],[])

    def test_split_combined_handoff_excludes_other_commits_and_environments(self):
        data = self.split_facts()
        first = self.issue(data)
        tip = 'b'*40
        data['fields']['sha'] = [tip,'最新分支头']
        self.assertEqual(self.review(data)['state'],'reissue')
        evidence = dict(id=first['id'],parents=[SHA],local_sha=tip,remote_sha=tip,branch='main',repo='team/app',
                        environment=data['fields']['environment.name'][0],diff_reviewed=True,checks_passed=True)
        result = self.split_plan(data,'publish',phase='release',handoff=evidence)
        self.assertEqual(result['intake']['configured_revision'],dict(base=SHA,target=tip))
        self.assertEqual(result['eligible_after_checks'],['启动本次发布'])
        for key, val in [('parents',[SHA,'c'*40]),('parents',['d'*40]),('id','foreign'),('diff_reviewed',False),
                         ('remote_sha','c'*40),('local_sha','c'*40),('environment','other'),('checks_passed',False)]:
            self.split_plan(data,'publish',phase='release',handoff={**evidence,key:val},ok=False)
        self.split_plan(data,'publish',phase='configure',handoff=evidence,ok=False)
        data['fields']['connection.address'][0] = 'other.example.invalid'
        self.assertEqual(self.split_plan(data,'publish',phase='release',handoff=evidence)['action_state'],'waiting')
        data['fields']['boundary.push'][0] = 'deny'
        self.split_plan(data,'publish',phase='release',handoff=evidence,ok=False)

    def test_vite_build_hints_are_scoped_and_redacted(self):
        (self.root/'package.json').write_text(json.dumps({'scripts':{
            'build:qa':'vite build --mode qaEast', 'build':'vite build',
            'build:bad':'vite build --mode $BUILD_MODE', 'dev':'vite serve'}}))
        (self.root/'.env.qaEast').write_text("VITE_APP_BASE_API='https://private.invalid/'\nSECRET=sensitive")
        (self.root/'.env.production').write_text("VITE_APP_BASE_API='https://prod.invalid/'")
        (self.root/'vite.config.ts').write_text("throw Error('do not execute')")
        out=self.cmd(sys.executable,PIPELINE/'scripts/inspect_repo.py',self.root)
        self.assertNotIn('private.invalid',out)
        self.assertNotIn('sensitive',out)
        entries={r['script']:r for r in json.loads(out)['directories'][0]['vite_builds']}
        self.assertEqual(entries['build:qa']['endpoint_keys'],[{'file':'.env.qaEast','key':'VITE_APP_BASE_API'}])
        self.assertEqual(entries['build']['env_files'],['.env.production'])
        self.assertIsNone(entries['build:bad']['mode'])
        self.assertNotIn('dev',entries)


class PlatformReads(Fixture):
    def setUp(self):
        super().setUp()
        import importlib.util, base64
        spec=importlib.util.spec_from_file_location('bb_read',DEPLOY/'scripts/bitbucket_read.py')
        self.bb=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bb)
        blob=b'\0\0\0\x0bssh-ed25519\0\0\0\x20'+bytes(range(32))
        self.pub='ssh-ed25519 '+base64.b64encode(blob).decode()
        self.fingerprint='SHA256:'+base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
        from types import SimpleNamespace
        self.args=SimpleNamespace(repo='team/ui',branch='feature/ui',ssh=True,repo_variables=False,environment=RUN)
        self.ops=list(self.bb.operations(self.args))

    def test_plan_is_offline_get_only_and_ci_is_limited(self):
        for src in (DEPLOY, PIPELINE):
            plan=json.loads(self.cmd(sys.executable,'-I','-B',src/'scripts/bitbucket_read.py','team/ui','--branch','feature/ui'))
            self.assertEqual(plan['state'],'plan_only')
            self.assertEqual(plan['write_access'],'unverified')
            self.assertEqual([x['check'] for x in plan['operations']],['branch'])
            self.assertEqual(plan['operations'][0]['path'],'/refs/branches/feature%2Fui')
            for slug in ('../repo','team/ui/../admin','https://other.invalid','team/app?bad'):
                self.cmd(sys.executable,src/'scripts/bitbucket_read.py',slug,'--ssh',ok=False)
        self.assertRaises(ValueError,self.bb.authorization,{})
        self.assertRaises(ValueError,self.bb.authorization,{'BB_READ_BEARER':'example','BB_READ_API_TOKEN':'other'})
        self.assertRaises(ValueError,self.bb.authorization,{'BB_READ_BEARER':'example\nNEXT'})
        self.assertTrue(self.bb.authorization({'BB_READ_EMAIL':'name@example.invalid','BB_READ_API_TOKEN':'sample'}).startswith('Basic '))

    def test_only_allowlisted_settings_and_no_variable_values(self):
        from io import BytesIO
        from unittest.mock import Mock
        from urllib.parse import parse_qs,urlsplit
        responses=iter([{'name':'feature/ui','target':{'hash':SHA}},
                        {'public_key':self.pub+' note', 'private_key':'never-show'},
                        {'values':[{'hostname':'qa.example.org','public_key':{'key':self.pub}}]},
                        {'values':[{'key':'DEPLOY_KEY','secured':True,'value':'never-show'}],
                         'size':2,'next':self.bb.API+self.args.repo+self.ops[-1][1]+'?page=2'},
                        {'values':[{'key':'DEPLOY_PATH','secured':False,'value':'never-show'}],'size':2}])
        seen=[]
        def reply(req,timeout):
            self.assertEqual(req.get_method(),'GET')
            self.assertEqual(urlsplit(req.full_url).netloc,'api.bitbucket.org')
            self.assertNotIn('never-show',req.full_url)
            seen.append(parse_qs(urlsplit(req.full_url).query)['fields'][0])
            body=BytesIO(json.dumps(next(responses)).encode())
            body.status,body.geturl=200,lambda:req.full_url
            return body
        opener=Mock()
        opener.open.side_effect=reply
        result,key=self.bb.collect(self.args,self.ops,{'BB_READ_BEARER':'never-show'},opener)
        self.assertEqual(len(seen),5)
        self.assertNotIn('values.value',' '.join(seen))
        self.assertEqual(result['environment_variables']['count'],2)
        self.assertEqual(result['hosts']['items'][0]['fingerprint'],self.fingerprint)
        self.assertEqual(result['key']['fingerprint'],self.fingerprint)
        self.assertNotIn('never-show',json.dumps(result))
        self.assertNotIn(self.pub,json.dumps(result))
        dest=self.root/'target.pub'
        self.bb.save_public(dest,key)
        self.assertEqual(dest.read_text().strip(),self.pub)
        self.assertRaises(FileExistsError,self.bb.save_public,dest,key)
        (self.root/'.git').mkdir()
        self.assertRaises(ValueError,self.bb.save_public,self.root/'another.pub',key)

    def test_denied_and_incomplete_are_never_empty_or_write_authority(self):
        from urllib.error import HTTPError
        for failure in (HTTPError('x',403,'denied',{},None), {'values':[],'size':1},
                        {'values':[],'next':'https://other.invalid/?page=2'}, {'values':[{'key':'EXAMPLE'}]}):
            kw={'side_effect':failure} if isinstance(failure,Exception) else {'return_value':failure}
            with patch.object(self.bb,'get',**kw) as req:
                result,_=self.bb.collect(self.args,[self.ops[-1]],{'BB_READ_BEARER':'test'},None)
            self.assertEqual(req.call_count,1)
            self.assertEqual(result['environment_variables']['status'],'unknown')
            self.assertNotIn('count', result['environment_variables'])
        self.assertIsNone(self.bb.NoRedirect().redirect_request(None,None,302,'',{},'https://other.invalid'))


class SiteVerification(Fixture):
    def setUp(self):
        super().setUp()
        import importlib.util
        self.tools=DEPLOY/'assets/server/linux'
        spec=importlib.util.spec_from_file_location('verify_site',self.tools/'verify_site.py')
        self.probe=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.probe)
        self.page=b'<html><script type="module" src="/static/app.js"></script><link rel="stylesheet" href="/static/main.css"></html>'
        (self.root/'index.html').write_bytes(self.page)
        (self.root/'static').mkdir()
        (self.root/'static/app.js').write_bytes(b'alert(1)')
        (self.root/'static/main.css').write_bytes(b'p{}')

    def test_exact_origin_get_and_alias_must_not_rewrite_assets(self):
        from http.server import HTTPServer, BaseHTTPRequestHandler
        from threading import Thread
        seen=[]
        docs={'/index':('text/html',self.page), '/alias/':('text/html',self.page),
              '/static/app.js':('application/javascript',b'alert(1)'),'/static/main.css':('text/css',b'p{}')}
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.headers['Host'],self.path))
                mime,body=docs.get(self.path,('text/html',b''))
                self.send_response(200 if body else 404)
                self.send_header('Content-Type',mime)
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args):
                pass
        server=HTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            host=f'qa.example.invalid:{server.server_port}'
            url='http://'+host
            def run(path,**kwargs):
                return self.probe.check(url+path,self.root,http=True,pin='127.0.0.1',required=['js','css'],**kwargs)
            self.assertRaises(self.probe.VerificationError,self.probe.check,url+'/index',self.root)
            proof=run('/index')
            self.assertEqual(seen,[(host,'/index'),(host,'/static/app.js'),(host,'/static/main.css')])
            self.assertEqual(proof[1]['sha256'],hashlib.sha256(b'alert(1)').hexdigest())
            self.assertEqual(run('/index#/home'), proof)
            with self.assertRaisesRegex(self.probe.VerificationError,'404'):
                run('/alias')
            with self.assertRaises(self.probe.VerificationError):
                run('/alias/', prefix='/alias/')
            self.assertNotIn((host,'/alias/static/app.js'),seen)
            for invalid in [('text/html',self.page),('text/javascript',b'different')]:
                docs['/static/app.js']=invalid
                self.assertRaises(self.probe.VerificationError,run,'/index')
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()

    def test_cross_origin_and_changed_html_never_fetch_secondary_files(self):
        for html in (b'<script src="//other.invalid/file.js"></script>',b'<base href="https://other.invalid/"><script src="app.js"></script>'):
            (self.root/'index.html').write_bytes(html)
            with patch.object(self.probe,'fetch',return_value=html) as request:
                self.assertRaises(self.probe.VerificationError,self.probe.check,'https://qa.example.org/',self.root)
                self.assertEqual(request.call_count,1)
        with patch.object(self.probe,'fetch',return_value=self.page) as request:
            self.assertRaises(self.probe.VerificationError,self.probe.check,'https://qa.example.org/',self.root)
            self.assertEqual(request.call_count,1)

    def test_install_checks_real_files_and_missing_policy(self):
        import shutil
        self.render()
        verification=[sys.executable,'-I','-B','server/linux/check_takeover.py','--installed','installed']
        shutil.copytree(self.root/'server',self.root/'installed')
        outcome=json.loads(self.cmd(*verification))
        self.assertIn('upload-policy.json',outcome['verified'])
        self.assertEqual(outcome['service_state'],'unverified')
        (self.root/'installed/upload-policy.json').unlink()
        self.cmd(*verification,ok=False)
        shutil.copyfile(self.root/'server/upload-policy.json',self.root/'installed/upload-policy.json')
        (self.root/'installed/verify_upload.py').write_text('# changed')
        self.cmd(*verification,ok=False)
        (self.root/'server/linux/verify_site.py').unlink()
        self.cmd(sys.executable, DEPLOY/'scripts/verify_draft.py',self.root,ok=False)

    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux directory exchange')
    def test_exchange_and_reverse_stay_in_scratch(self):
        scratch=self.root/'scratch'
        scratch.mkdir(mode=0o700)
        probe=[sys.executable,'-I','-B',self.tools/'check_takeover.py','--exercise-at',scratch]
        result=json.loads(self.cmd(*probe))
        self.assertFalse(result['live_switch'])
        self.assertFalse(list(scratch.iterdir()))
        scratch.chmod(0o755)
        self.cmd(*probe,ok=False)




class GuideTests(Fixture):
    def test_typed_boundaries(self):
        for src in (DEPLOY,PIPELINE):
            def scope(mode,operator):
                flags = []
                if mode not in ('diagnose','preview'):
                    from uuid import uuid4
                    name = uuid4().hex
                    fields = json.loads(self.cmd(sys.executable,src/'scripts/intake.py','fields',mode,
                                                'ci' if mode == 'ci' else 'new','--legacy'))
                    for key in fields['fields']:
                        fields['fields'][key] = [dict(operator=operator,repo='team/app',sha=SHA).get(key,'verified'),'证据']
                    facts = self.root/(name+'.json')
                    facts.write_text(json.dumps(fields),encoding='utf8')
                    self.cmd(sys.executable,src/'scripts/intake.py','issue',facts,name)
                    flags = ['--issued', self.root/name/'issued.json','--current',facts,'--confirmed']
                plan = json.loads(self.cmd(sys.executable,src/'scripts/plan_work.py',mode,
                    '--operator',operator,'--allow','push','--allow','server','--allow','publish',*flags))
                self.assertFalse(plan['intake']['stop'])
                return plan
            for mode in ('preview','draft','diagnose'):
                self.assertEqual(scope(mode,'agent')['eligible_after_checks'],[])
            self.assertEqual(scope('configure','agent')['eligible_after_checks'],['推送','更新服务端配置'])
            self.assertIn('启动本次发布',scope('configure','agent')['ignored_out_of_scope'])
            self.assertTrue(scope('configure','step')['confirm_each'])
            self.assertFalse(scope('configure','user')['eligible_after_checks'])
            self.assertEqual(scope('ci','agent')['eligible_after_checks'],['推送'])
            self.assertEqual(scope('release','agent')['eligible_after_checks'],['启动本次发布'])

    def test_scoped_push_and_independent_defaults(self):
        tasks=json.loads((DEPLOY/'assets/tasks.json').read_bytes())[:2]
        tasks[0].update(mode='off',push=True)
        tasks[1].update(mode='on',push=False)
        def render(ok):
            (self.root/'tasks.json').write_text(json.dumps(tasks))
            self.cmd(sys.executable,PIPELINE/'scripts/task_matrix.py','tasks.json','ci-draft',
                     '--scope','checks','--branch','feature/ui',ok=ok)
        render(True)
        y=self.root/'ci-draft/bitbucket-pipelines.yml'
        doc=yaml.safe_load(y.read_bytes())['pipelines']
        self.assertEqual(len(doc['branches']['feature/ui']),1)
        variables=next(iter(doc['custom'].values()))[0]['variables']
        self.assertEqual([v['default'] for v in variables],['skip','run'])
        cmd=[sys.executable,PIPELINE/'scripts/check_yaml.py',y,'--push-step',tasks[0]['name'],'--manual-only']
        self.cmd(*cmd,ok=False)
        self.cmd(*cmd,'--branch','feature/ui')
        self.cmd(*cmd,'--branch','main',ok=False)
        self.cmd(*cmd,'--branch','feature/*',ok=False)
        tasks[0].update(mode='required',push=False)
        (self.root/'bad.json').write_text(json.dumps(tasks))
        self.cmd(sys.executable,PIPELINE/'scripts/task_matrix.py','bad.json','new','--scope','checks',ok=False)
        self.assertFalse((self.root/'new').exists())

    def test_merge_preserves_original_routes(self):
        self.render()
        path = self.root / 'bitbucket-pipelines.yml'
        new = yaml.safe_load(path.read_bytes())
        prior = {'pipelines': {'custom': {'输出版本': [{'step': {'script': ['node --version']}}]},
                               'branches': {'feature/ui': [{'step': {'script': ['npm test']}}]}}}
        old = self.root / 'before.yml'
        old.write_bytes(yaml.safe_dump(prior).encode())
        check = [sys.executable, PIPELINE/'scripts/check_yaml.py',path,'--previous',old]
        self.cmd(*check,ok=False)
        for group in ('branches','custom'):
            new['pipelines'][group].update(prior['pipelines'][group])
        def dump():
            path.write_bytes(yaml.safe_dump(new).encode())
        dump()
        result=json.loads(self.cmd(*check))['comparison']
        self.assertEqual(result['preserved'], ['branches/feature/ui','custom/输出版本'])
        new['pipelines']['branches']['feature/ui'][0]['step']['script']=['npm run lint']
        dump()
        self.cmd(*check,ok=False)
        self.cmd(*check,'--change','branches/feature/ui')
        self.cmd(*check,'--change','branches/feature/*',ok=False)
        del new['pipelines']['custom']['输出版本']
        dump()
        self.cmd(*check,'--change','branches/feature/ui','--change','custom/输出版本',ok=False)

    def test_inspector(self):
        for name in ['server_test.go','ui.spec.ts','ThingTest.java','LoginTest.php','test_view.py','core.test.mjs']:
            (self.root/name).touch()
        (self.root/'package.json').write_text('{"scripts":{"test":"node --test"}}')
        (self.root/'node_modules').mkdir()
        (self.root/'node_modules/ignored.test.js').touch()
        data=json.loads(self.cmd(sys.executable,DEPLOY/'scripts/inspect_repo.py',self.root))
        self.assertEqual(data['test_candidates']['count'],6)

    def test_audit_pair_and_drill(self):
        doc=self.render(extra=['--retention','12'])
        verify=[sys.executable,DEPLOY/'scripts/verify_draft.py',self.root]
        data=json.loads(self.cmd(*verify))['targets'][0]
        self.assertEqual(data['retention'],12)
        self.assertEqual(data['authorization'],'direct')
        self.assertEqual(data['protocol'],2)
        self.cmd(sys.executable,'-B','server/rehearse.py')
        original=self.root/'bitbucket-pipelines.yml'
        routes=doc['pipelines']['custom']
        def broken():
            original.write_bytes(yaml.safe_dump(doc,allow_unicode=True).encode())
            self.cmd(*verify,ok=False)
        pairs=routes[data['release']][-1]['stage']
        with patch.dict(pairs,condition={}):
            broken()
        with patch.dict(pairs['steps'][0]['step'],script=['sh wrong.sh']):
            broken()
        with patch.dict(routes[data['preview']][-1]['step'],{'after-script':['echo unexpected']}):
            broken()
        with patch.dict(pairs,trigger='manual'):
            broken()
        with patch.dict(routes[data['preview']][-1]['step'],script=['--preview --tags site-qa unsafe','git push']):
            broken()
        original.write_bytes(yaml.safe_dump(doc,allow_unicode=True).encode())
        self.cmd(*verify)
        status_reader = self.root/'ci/status-reader.mjs'
        previous = status_reader.read_bytes()
        status_reader.write_bytes(previous+b'// version mismatch')
        self.cmd(*verify,ok=False)
        status_reader.write_bytes(previous)
        p=self.root/'server/upload-policy.json'
        policy=json.loads(p.read_bytes())
        p.write_text(json.dumps(dict(policy,manual_selector='other')))
        self.cmd(*verify,ok=False)

    def test_optional_check_reuse(self):
        config=json.loads((DEPLOY/'assets/project-single.json').read_bytes())
        t=dict(config['targets'][1],scope='site-qa',branch='dev',reuse_checks=['lint','unit'])
        config['targets']=[t]
        tasks=json.loads((DEPLOY/'assets/tasks.json').read_bytes())[:2]
        tasks[1].update(mode='off',push=True)
        (self.root/'project.json').write_text(json.dumps(config))
        (self.root/'tasks.json').write_text(json.dumps(tasks))
        gen=[sys.executable,DEPLOY/'scripts/render_project.py','project.json']
        self.cmd(*gen,'draft')
        tasks[0]['mode']='required'
        (self.root/'tasks.json').write_text(json.dumps(tasks))
        self.cmd(*gen,'bad',ok=False)
        self.root/='draft'
        self.cmd(sys.executable,DEPLOY/'scripts/verify_draft.py',self.root)
        base=self.init()
        rule=json.loads((self.root/'server/site-qa/check-rules.json').read_bytes())
        status=dict(rule,commit=base,event='PUSH',result='SUCCESSFUL',checked_at=int(time.time()))
        self.cmd('node','ci/select-tasks.mjs','ci/tasks-site-qa.json','release',
                 RUN_LINT='run',RUN_UNIT='reuse',RUN_DEPLOY='run',TEST_REPLIES=json.dumps([status]))
        self.assertIn('BB_DO_UNIT=skip',(self.root/'vars').read_text())
        (self.root/'vars').unlink()
        for bad in [None,dict(checked_at=1),dict(rules={}),dict(commit='f'*40),dict(contract='e'*64),
                    dict(result='FAILED'),dict(event='MANUAL'),dict(branch='wrong')]:
            item=status if bad is None else dict(status,**bad)
            self.cmd('node','ci/select-tasks.mjs','ci/tasks-site-qa.json','release',
                     RUN_LINT='reuse',RUN_UNIT='run',RUN_DEPLOY='run',TEST_REPLIES=json.dumps([item]))
            text=(self.root/'vars').read_text()
            self.assertIn('BB_DO_UNIT=run',text)
            self.assertIn('BB_DO_LINT='+('skip' if bad is None else 'run'),text)
            (self.root/'vars').unlink()


if __name__ == '__main__':
    unittest.main(verbosity=2)
