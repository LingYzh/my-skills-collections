"""Cross-check a generated release draft against its paired policies. Does not execute project files."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from check_yaml import StrictLoader
import yaml


def check(ok, note):
    if not ok:
        raise ValueError(note)


def load_json(path):
    def unique(pairs):
        check(len(dict(pairs)) == len(pairs), '重复字段 ' + path.name)
        return dict(pairs)
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def verify_preview(steps, scope, deploy_name, fixed):
    # Compare the full preview, including image, script list and after-script. Never execute the draft.
    source = (Path(__file__).resolve().parents[1]/'assets/release/release.yml.in').read_text(encoding='utf8')
    raw = source.split('        @MANUAL@:', 1)[0].replace('@PREVIEW@', 'view')
    raw = raw.replace('@SCOPE@', scope).replace('@ENV@', json.dumps(deploy_name, ensure_ascii=False))
    expected = yaml.safe_load(raw)['view']
    if fixed:
        expected.pop(0)
        script = expected[0]['step']['script']
        script[0] = ('echo "该目标含外部构建选项，预演按全量计划计算。"\n'
                     'RELEASE_MODE=强制全量\n' + script[0])
    check(steps == expected, '只读预演与模板不一致，请检查命令、镜像、参数、环境及额外脚本')


def verify(root):
    doc = yaml.load((root / 'bitbucket-pipelines.yml').read_text(encoding='utf8'), Loader=StrictLoader)
    custom = doc['pipelines']['custom']
    assets = Path(__file__).resolve().parents[1]/'assets'
    for asset in ('ci/status-reader.mjs', 'ci/release-state.mjs', 'ci/change-gate.mjs', 'ci/select-tasks.mjs'):
        check((root/asset).read_text(encoding='utf8') == (assets/asset).read_text(encoding='utf8'),
              '判断组件与配套版本不同，请审查变更 ' + asset)
    policies = sorted((root / 'server').glob('**/upload-policy.json'))
    check(policies, '缺少受控服务端策略，不能将暂存草稿当作完整发布配置。')
    actual = [(name, row['stage']) for name, rows in custom.items() for row in rows
              if isinstance(row, dict) and 'deployment' in row.get('stage', {})]
    check(len(actual) == len(policies), '发布阶段数与目标数不符，检查遗漏入口或重复绑定。')
    check(not any('deployment' in row.get('step', {}) for steps in custom.values() for row in steps),
          '请检查未纳入目标策略的独立部署步骤。')
    scopes, slugs, selectors = set(), set(), set()
    result = []
    for path in policies:
        p = load_json(path)
        check(p.get('protocol') == 2, '需要协议 2，旧接收端应先协调迁移。')
        scope, key, slug = p['scope'], p['manual_selector'], p['environment']
        check(re.fullmatch('[a-z][a-z0-9-]{0,45}', scope) and re.fullmatch('[a-z][a-z0-9_-]{0,47}', slug),
              '无效的目标范围')
        check(key in custom and key not in selectors and scope not in scopes and slug not in slugs, '入口或环境绑定冲突')
        selectors.add(key)
        scopes.add(scope)
        slugs.add(slug)
        check(p.get('authorization') in ('direct','per_run','allowlist','allowlist_or_approval')
              and type(p.get('retention')) is int and 2 <= p['retention'] <= 1000, '未定义有效授权或保留数量')
        for required in ['release-state.mjs', 'change-gate.mjs', 'status-reader.mjs', 'release-' + scope + '.sh']:
            check((root / 'ci' / required).is_file(), '缺少发布组件 ' + required)
        wire = {k: p[k] for k in ('repository','environment','branch','protocol','scope','manual_selector','commands')}
        fingerprint = hashlib.sha256(json.dumps(wire,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        cfg = load_json(root / 'ci' / (scope + '.json'))
        check(all(cfg.get(k) == p[k] for k in ('repository','environment','branch','protocol','scope','contract'))
              and p['contract'] == fingerprint, '协议、分支或入口摘要不一致')
        intake = (root / 'ci' / ('intake-' + slug + '.sh')).read_text(encoding='utf8')
        check(fingerprint in intake and p['repository'] in intake and p['branch'] in intake, '上传绑定不匹配')
        for dep in ['release_state.py','authorize_release.py','verify_upload.py','receive_once.py','rehearse.py']:
            check((path.parent / dep).is_file(), '缺少服务端组件 ' + dep)
        for asset in ['release_state.py','authorize_release.py','verify_upload.py','receive_once.py','rehearse.py']:
            check((path.parent/asset).read_text(encoding='utf8') == (assets/'server'/asset).read_text(encoding='utf8'),
                  '服务端组件与配套版本不同，请审查变更 ' + asset)
        check(len(p['commands']) == 1 and p['commands'][0] in [
            'sh ci/upload-artifact.sh ' + slug + ' ' + stack for stack in ('web','java','php')], '未核准的上传命令')
        required_linux = ['linux/check_takeover.py']
        if p['commands'][0].endswith(' web'):
            required_linux.extend(['static_site.py', 'linux/verify_site.py'])
        for item in required_linux:
            local = path.parent / item
            check(local.is_file() and not local.is_symlink(), '缺少已审核的接管组件 ' + item)
            original = assets / 'server' / item
            if original.is_file():
                check(local.read_bytes() == original.read_bytes(), '接管组件与模板不同 ' + item)
        check((root/'ci/upload-artifact.sh').is_file(), '缺少上传脚本')
        rows = custom[key]
        controls = {c['name']: c for c in rows[0]['variables']}
        check(controls['RUN_DEPLOY']['default'] == 'run' and set(controls['RUN_DEPLOY']['allowed-values']) == {'run','skip'},
              '发布开关不完整')
        gate, build, stage = rows[-3]['step'], rows[-2]['step'], rows[-1]['stage']
        condition = {'state': 'RELEASE_ACTION == "run"'}
        check(type(cfg['confirm_deployment']) is bool and
              stage.get('trigger','automatic') == ('manual' if cfg['confirm_deployment'] else 'automatic'),
              '部署阶段的网页确认与目标设置不同')
        check(cfg['deployment_name'] == gate['environment'] == stage['deployment'] and stage.get('condition') == build.get('condition') == condition,
              '目标或整个部署阶段的条件不匹配')
        gate_script = '\n'.join(gate['script'])
        check('ci/change-gate.mjs --tags ' + scope + ' ' in gate_script and 'RELEASE_TREE' in gate['output-variables']
              and '--preview' not in gate_script, '未核对目标验收状态')
        if any(k.startswith('BUILD_') for k in controls):
            check('RELEASE_MODE' not in controls and 'RELEASE_MODE=强制全量' in gate_script, '外部构建参数必须参与比较或固定全量')
        else:
            check(controls['RELEASE_MODE']['default'] == '智能判断'
                  and set(controls['RELEASE_MODE']['allowed-values']) == {'智能判断','强制全量'}, '发布模式不符')
        pair = stage['steps']
        check(len(pair) == 2 and pair[0]['step']['script'] == p['commands'] and
              pair[1]['step']['script'] == ['sh ci/release-' + scope + '.sh "$RELEASE_PLAN"'], '发布命令与策略不一致')
        previews = [(name, steps) for name, steps in custom.items() if any(
            '--preview --tags ' + scope + ' ' in str(item.get('step', {}).get('script')) for item in steps)]
        check(len(previews) == 1, '缺少唯一的只读发布预演')
        view, steps = previews[0]
        probes = [item['step'] for item in steps if 'step' in item]
        check(len(steps) <= 2 and len(probes) == 1 and all('step' in item or 'variables' in item for item in steps)
              and probes[0].get('environment') == stage['deployment'] and 'deployment' not in probes[0]
              and 'output-variables' not in probes[0], '预演不可绑定部署阶段或触发后续动作')
        verify_preview(steps, scope, stage['deployment'], any(k.startswith('BUILD_') for k in controls))
        body = '\n'.join(probes[0]['script'])
        check(not re.search(r'git\s+push|upload-artifact|ci/release-|intake-|--check-base|publish |--snapshot|git\s+tag', body),
              '预演出现写入命令或非受信状态输入')
        drill = (path.parent.relative_to(root)/'rehearse.py').as_posix()
        drills = [r for r in custom.values() if len(r)==1 and
                  r[0].get('step',{}).get('script') == ['python -B ' + drill]]
        check(len(drills)==1 and drills[0][0] == {'step': dict(name='在临时目录模拟发布失败与恢复',
              image='python:3.12-slim',script=['python -B ' + drill])},
              '缺少独立无环境绑定的恢复演练')
        result.append(dict(scope=scope, branch=p['branch'], environment=stage['deployment'], preview=view,
                           release=key, protocol=p['protocol'], authorization=p['authorization'], retention=p['retention']))
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('draft', type=Path)
    args = cli.parse_args()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        import check_yaml
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            status = check_yaml.main(args.draft / 'bitbucket-pipelines.yml', None, True)
        check(not status, 'YAML 检查未通过，使用 check_yaml.py --manual-only 查看细节')
        print(json.dumps(dict(targets=verify(args.draft), evidence='仅核对生成草稿。未验证项目探针、接收服务接线、线上权限或真实切换。'),
                         ensure_ascii=False,indent=2))
    except (ValueError, TypeError, IndexError, KeyError, OSError, yaml.YAMLError, AttributeError) as exc:
        cli.error(str(exc) if isinstance(exc, ValueError) else '草稿结构、组件或必填项不完整，请从目标清单重新生成。')
