"""Generate one repository draft with a fixed, manual-only release entry per environment. Requires PyYAML."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml
import task_matrix as tm


def check(ok, message):
    if not ok:
        raise ValueError(message)


def literal(x):
    return isinstance(x, str) and x and x == x.strip() and x.isprintable()


def build_settings(target, stack):
    """Only operator-reviewed, static commands are placed in YAML. Run inputs are enumerations."""
    script = target['build']
    check(isinstance(script, list) and script and all(literal(s) for s in script), 'Supply reviewed build commands')
    controls, seen, guards = [], set(), []
    params = target.get('parameters', [])
    check(isinstance(params, list), 'Expected a list of non-secret parameters')
    for param in params:
        check(set(param) == {'name', 'description', 'default', 'allowed-values'}, 'Invalid parameter schema')
        key, choices = param['name'], param['allowed-values']
        check(literal(key) and re.fullmatch(r'BUILD_[A-Z][A-Z0-9_]{0,40}', key) and key not in seen,
              'Use unique BUILD_* variables')
        check(literal(param['description']) and isinstance(choices, list) and len(choices) >= 2
              and all(literal(x) and re.fullmatch(r'[\w][\w.-]{0,63}', x) for x in choices)
              and len(set(choices)) == len(choices) and param['default'] in choices, 'Invalid option or default: ' + key)
        seen.add(key)
        controls.append(param)
        guards.append('case "$' + key + '" in ' + '|'.join("'" + x + "'" for x in choices) + ') ;; *) exit 2 ;; esac')
    used = set(re.findall(r'\$(?:\{)?(BUILD_[A-Z][A-Z0-9_]*)', '\n'.join(script)))
    check(seen == used, 'BUILD_* controls and build command references must match')
    return controls, ['set -eu', *guards, 'mkdir payload', *script, 'sh ci/package.sh ' + stack]


def merge(project):
    spec = json.loads(project.read_text(encoding='utf-8-sig'), object_pairs_hook=tm.unique)
    check(not set(spec) - {'strategy','repository','stack','tasks','targets','pnpm_version','image','caches'},
          'Unknown project field')
    strategy, targets = spec['strategy'], spec['targets']
    check(strategy in ('single','multi') and isinstance(targets, list) and targets, 'Choose single or multi and list targets')
    for t in targets:
        check(all(literal(t[k]) for k in ('id','environment','scope','branch')), 'Required non-empty target fields')
    branches = list(dict.fromkeys(t['branch'] for t in targets))
    check((len(branches) == 1) == (strategy == 'single'), 'Branch count and strategy disagree')
    for field in ('environment','id','scope'):
        values = [t[field].casefold() for t in targets]
        check(len(values) == len(set(values)), 'Duplicate target ' + field)
    task_file = project.parent / spec['tasks']
    tasks = tm.load(task_file, allow_empty=True)
    paths, custom, automatic, receivers = {}, {}, {}, []
    definitions = {}
    dispatcher = ['#!/bin/sh', 'set -eu', 'test "$#" -eq 2', 'case "$1" in']
    def store(path, content):
        check(path not in paths or paths[path] == content, 'Conflicting script or settings ' + path)
        paths[path] = content
    for num, target in enumerate(targets):
        check(not set(target) - {'environment','id','scope','branch','manual_name','stage_name','build','parameters','changes',
                                 'authorization','allowed_creators','confirm_deployment','retention','reuse_checks'},
              'Unknown target field')
        env, slug, scope, branch = (target[k] for k in ('environment','id','scope','branch'))
        stack = spec['stack']
        controls, script = build_settings(target, stack)
        if 'reuse_checks' in target:
            check(isinstance(target['reuse_checks'], list) and target['reuse_checks'], 'Choose tasks to reuse')
        with tempfile.TemporaryDirectory() as scratch:
            draft = Path(scratch) / 'candidate'
            args = [sys.executable, Path(__file__).with_name('render.py'), stack, env, draft,
                    '--id', slug, '--repo', spec['repository'], '--branch', branch, '--release-scope', scope,
                    '--tasks', task_file, '--select-name', '选择项目检查任务']
            mode = target.get('authorization', 'direct')
            members = target.get('allowed_creators', [])
            confirm = target.get('confirm_deployment', False)
            check(mode in ('direct', 'allowlist', 'allowlist_or_approval', 'per_run'), 'Unknown authorization')
            check(isinstance(members, list) and all(literal(x) for x in members)
                  and ('allowed_creators' not in target or members), 'Expected a non-empty list of user UUIDs')
            check(isinstance(confirm, bool), 'confirm_deployment must be a boolean')
            args.extend(['--authorization', mode])
            if 'retention' in target:
                check(type(target['retention']) is int, 'Integer retention required')
                args.extend(['--retention', str(target['retention'])])
            for member in members:
                args.append('--allowed-creator=' + member)
            if confirm:
                args.append('--confirm-deployment')
            for source, field in [(target,'manual_name'),(target,'stage_name'),(spec,'pnpm_version')]:
                if field in source:
                    args.extend(['--' + field.replace('_','-'), source[field]])
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
            doc = yaml.safe_load((draft / 'bitbucket-pipelines.yml').read_bytes())
            caches = spec.get('caches', doc['definitions']['caches'])
            check(isinstance(caches, dict), 'Expected named caches')
            if caches:
                definitions['caches'] = caches
            for task in tasks:
                check(set(task.get('caches', [])) <= set(caches), 'Unknown cache in ' + task['id'])
            if 'branches' in doc['pipelines']:
                checks = doc['pipelines']['branches'][branch]
                check(branch not in automatic or automatic[branch] == checks, 'Branch check conflict')
                automatic[branch] = checks
            builds_rendered = 0
            for key, route in doc['pipelines']['custom'].items():
                if key == '选择项目检查任务' and num:
                    continue
                check(key not in custom, 'Duplicate custom entry ' + key)
                is_release = 'stage' in route[-1]
                for entry in route:
                    if entry.get('step', {}).get('script') == ['python -B server/rehearse.py']:
                        entry['step']['script'] = [f'python -B server/{scope}/rehearse.py']
                if is_release and target.get('reuse_checks'):
                    tm.enable_reuse(route, tasks, target, draft)
                if is_release:
                    receivers.append(({**target, 'stack': stack}, key, controls))
                    if controls:
                        # Git-only baselines cannot tell if an option used for a previous build changed.
                        choices = route[0]['variables']
                        choices[:] = [x for x in choices if x['name'] != 'RELEASE_MODE']
                        step = route[-3]['step']
                        step['script'][0] = 'RELEASE_MODE=强制全量\n' + step['script'][0]
                if controls and '--preview' in str(route[-1].get('step', {}).get('script', [])):
                    route.pop(0)
                    first = route[0]['step']
                    first['script'][0] = ('echo "该目标含外部构建选项，预演按全量计划计算。"\n'
                                          'RELEASE_MODE=强制全量\n' + first['script'][0])
                builds = [item['step'] for item in route if 'step' in item and
                          'bundle/**' in item['step'].get('artifacts', []) and
                          'sh ci/package.sh ' + stack in item['step']['script']]
                if builds:
                    builds_rendered += 1
                    check(len(builds) == 1, 'Expected one build')
                    build = builds[0]
                    build['name'] = '构建并打包 ' + env + '（' + scope + '）'
                    build['script'] = script
                    if 'image' in spec:
                        check(literal(spec['image']), 'Supply a build image')
                        build['image'] = spec['image']
                    if 'caches' in spec:
                        build.pop('caches', None)
                        if caches:
                            build['caches'] = list(caches)
                    if controls:
                        if 'variables' not in route[0]:
                            route.insert(0, {'variables': []})
                        route[0]['variables'].extend(dict(c) for c in controls)
                custom[key] = route
            check(builds_rendered == 3, 'Build settings were not propagated to all routes')
            for item in sorted(draft.rglob('*')):
                if not item.is_file():
                    continue
                name = item.relative_to(draft).as_posix()
                if not name.startswith(('ci/', 'server/')):
                    continue
                content = item.read_text(encoding='utf8')
                if name.startswith('server/'):
                    name = 'server/' + scope + '/' + name[7:]
                elif name == 'ci/upload-artifact.sh':
                    name = 'ci/upload-artifact-' + slug + '.sh'
                    dispatcher.append(f"""    '{slug}') exec sh {name} "$@" ;;""")
                elif name == 'ci/' + scope + '.json' and 'changes' in target:
                    check(isinstance(target['changes'], dict) and 'inputs' in target['changes'], 'Missing changes.inputs')
                    content = json.dumps({**json.loads(content), 'changes':target['changes']}, indent=4) + '\n'
                store(name, content)
    check(len(receivers) == len(targets), 'Expected one deployment per target')
    store('ci/upload-artifact.sh', '\n'.join(dispatcher + ['    *) exit 2 ;;', 'esac', '']))
    pipelines = {'custom': custom}
    if automatic:
        pipelines['branches'] = automatic
    result = {'pipelines':pipelines}
    if definitions:
        result['definitions'] = definitions
    # Keep multi-line gate commands literal and reparse to verify the final YAML.
    class Writer(yaml.SafeDumper):
        pass
    Writer.add_representer(str, lambda obj, val: obj.represent_scalar(
        'tag:yaml.org,2002:str', val, style='|' if '\n' in val else None))
    body = yaml.dump(result, Dumper=Writer, sort_keys=False, allow_unicode=True, width=140)
    check(yaml.safe_load(body) == result, 'Generated YAML did not round-trip')
    store('bitbucket-pipelines.yml', body)
    store('parameters.md', tm.guide(tasks, list(automatic), list(custom), receivers, project.name, spec['tasks']))
    return paths


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('project', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    try:
        files = merge(args.project)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        cli.error(str(error))
    args.output.mkdir(parents=True, exist_ok=False)
    for filename, content in files.items():
        dest = args.output / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content.encode('utf8'))
    print('已生成新草稿和参数指南，待与原配置合并。', args.output)
    print('核对平台环境和服务端现行策略。已有 Test 不表示已有审批，未知时不要覆盖。先运行 verify_draft.py，再逐个目标运行 rehearse.py。')
