"""Render static CI steps and a list of per-run choices, never a shell command from user input."""
import argparse
import hashlib
import json
from pathlib import Path
import re

ASSETS = Path(__file__).resolve().parent.parent / 'assets'


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def validate(tasks):
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 30:
        raise ValueError('Provide 1 to 30 reviewed tasks')
    modes = {}
    for item in tasks:
        allowed = {'id', 'name', 'mode', 'needs', 'image', 'script', 'caches', 'artifacts', 'push'}
        if not isinstance(item, dict) or set(item) - allowed:
            raise ValueError('Unknown task setting')
        key = item.get('id')
        if not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9-]{0,29}', key) or (
                key in modes or key in ('ci', 'deploy', 'all')):
            raise ValueError('Use unique task IDs, reserving ci, deploy and all')
        mode = item.setdefault('mode', 'on')
        if mode not in ('on', 'off', 'required'):
            raise ValueError('Unknown mode for ' + key)
        if 'push' in item and (type(item['push']) is not bool or key not in ('lint','unit') or
                               (mode == 'required' and not item['push'])):
            raise ValueError('push is an optional boolean for lint/unit and may not disable a required task')
        for field in ['name', 'image']:
            if not isinstance(item.get(field), str) or not item[field].strip() or not item[field].isprintable():
                raise ValueError('Supply ' + field + ' for ' + key)
        for field in ['script', 'needs', 'caches', 'artifacts']:
            values = item.get(field, [])
            if not isinstance(values, list) or (field != 'needs' and field in item and not values) or not all(
                    isinstance(x, str) and x.strip() and x.isprintable() for x in values):
                raise ValueError('Invalid ' + field + ' for ' + key)
        if not item.get('script'):
            raise ValueError('Supply script for ' + key)
        for need in item.setdefault('needs', []):
            if need not in modes or (mode == 'required' and modes[need] != 'required') or (
                    mode == 'on' and modes[need] == 'off'):
                raise ValueError('Missing, later or incompatible dependency for ' + key)
        modes[key] = mode
    return tasks


def unique(pairs):
    obj = {}
    for name, value in pairs:
        if name in obj:
            raise ValueError('Duplicate JSON key ' + name)
        obj[name] = value
    return obj


def valid_branch(value):
    return bool(isinstance(value, str) and re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_./-]*', value)
                and value != 'HEAD' and not value.endswith(('/', '.')) and '..' not in value and
                all(part and not part.startswith('.') and not part.endswith('.lock') for part in value.split('/')))


def load(path, *, allow_empty=False):
    rows = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique)
    if allow_empty and rows == []:
        return []
    return validate(rows)


def assets_for(tasks, scope, release):
    if not re.fullmatch('[a-z][a-z0-9-]{0,47}', scope):
        raise ValueError('Invalid selection scope')
    plan = dict(deploy=release, tasks=[{k: t[k] for k in ('id', 'mode', 'needs', 'push') if k in t} for t in tasks])
    return {f'ci/tasks-{scope}.json': json.dumps(plan, indent=4) + '\n',
            'ci/select-tasks.mjs': (ASSETS / 'ci/select-tasks.mjs').read_text(encoding='utf8')}


def enable_reuse(route, tasks, target, draft):
    """Opt-in only for independently repeatable checks. Do not suppress required tasks or producers."""
    allowed = target['reuse_checks']
    consumers = {need for t in tasks for need in t['needs']}
    eligible = {t['id']: t for t in tasks if t['mode'] in ('on','off') and t.get('push', t['mode']=='on') and t['id'] in ('lint', 'unit')
                and not t['needs'] and t['id'] not in consumers and not t.get('artifacts')}
    if len(allowed) != len(set(allowed)) or set(allowed) - eligible.keys():
        raise ValueError('Only independent optional lint/unit checks may be reused')
    scope = target['scope']
    path = draft / f'ci/tasks-{scope}.json'
    plan = json.loads(path.read_bytes())
    policy = json.loads((draft/'server/upload-policy.json').read_bytes())
    rules = {key: hashlib.sha256(json.dumps(eligible[key], sort_keys=True,
                    separators=(',', ':')).encode()).hexdigest() for key in allowed}
    plan['reuse'] = {**{k: policy[k] for k in ('scope','repository','branch','environment','contract')}, 'rules': rules}
    path.write_bytes((json.dumps(plan,indent=4) + '\n').encode())
    (draft/'server/check-rules.json').write_bytes((json.dumps(plan['reuse'],indent=4)+'\n').encode())
    route[1]['step']['environment'] = target['environment']
    for field in route[0]['variables']:
        if field['name'] in {'RUN_' + key.upper() for key in allowed}:
            field['allowed-values'].append('reuse')
            field['description'] += '。reuse 只复用同提交同规则的成功检查，缺少证据时重新执行。'


def block(tasks, scope, route, release=False):
    switches = {t['id'].upper().replace('-', '_'): t['mode'] for t in tasks if t['mode'] != 'required'}
    if release:
        switches['DEPLOY'] = 'on'
    labels = {t['id'].upper().replace('-', '_'): t['name'] for t in tasks}
    labels['DEPLOY'] = '手动发布，选 skip 时仅执行所选检查'
    lines = []
    if route != 'push' and switches:
        lines.append('- variables:')
        for key, mode in switches.items():
            default = 'run' if mode == 'on' else 'skip'
            lines += [f'      - name: RUN_{key}', f'        default: "{default}"',
                      '        description: ' + quote(labels[key]),
                      '        allowed-values: ["run", "skip"]']
    if release:
        lines += ['      - name: RELEASE_MODE', '        default: "智能判断"',
                  '        allowed-values: ["智能判断", "强制全量"]',
                  '        description: "核实首次接管后自动全量，之后按净变化发布。状态不明时停止。"']
    lines += ['- step:', '      name: 选择本次任务', '      image: node:22-bookworm',
              '      script:', f'          - node ci/select-tasks.mjs ci/tasks-{scope}.json {route}']
    if switches:
        lines.append('      output-variables: ' + quote(['BB_DO_' + key for key in switches]))
    for task in tasks:
        lines += ['- step:', '      name: ' + quote(task['name']), '      image: ' + quote(task['image'])]
        if task['mode'] != 'required':
            key = task['id'].upper().replace('-', '_')
            lines += ['      condition:', f'          state: BB_DO_{key} == "run"']
        for key in ['caches', 'script', 'artifacts']:
            if key in task:
                lines.append(f'      {key}: ' + quote(task[key]))
    return ''.join('            ' + line + '\n' for line in lines)


def guide(tasks, branches, menu, receivers=(), project='', task_source='', selectable=False):
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n',' ')
    lines = ['# 本项目参数与操作指南', '', '此表来自生成草稿。交付前补入实际文件链接、权限、生效时间、验证与恢复方式，不记录密钥值。', '',
             '## 推送与手动入口', '']
    active = [t['name'] for t in tasks if (selectable or t['id'] in ('lint','unit')) and t.get('push', t['mode'] != 'off')]
    if branches and active:
        lines.append('推送 ' + '、'.join(branches) + ' 默认执行 ' + '、'.join(active) + '。不发布。')
        if selectable:
            lines.append('本项目已显式启用 CI 标题选择。按最后一次提交的第一行选择，不能用标题发版。')
    else:
        lines.append('此草稿没有自动推送任务。')
    for k in ('lint','unit'):
        if not any(t['id']==k and t.get('push', t['mode']!='off') for t in tasks):
            lines.append('未启用自动 `' + k + '`。交付时注明原因与补齐办法。')
    lines += ['', '打开 **Branches → 目标分支 → Run pipeline**，选择以下完整入口。', '']
    lines.extend('- `custom: ' + key + '`' for key in menu)
    lines += ['', '以上仅列本次生成的入口。合并时补录原有入口并用 `check_yaml.py --previous` 对照旧 YAML。'
              '推送分支范围不会隐藏其他携带同一 YAML 的分支上的手动入口。受限操作另查实际分支与权限。'
              '本模板的手动名称不含斜杠，例如使用“选择控制台检查”。']
    lines += ['', '## 任务与本次选择', '', '| 任务 ID | 动作 | 手动参数 | 默认值 | 前置 |',
              '| --- | --- | --- | --- | --- |']
    if not tasks:
        lines.append('| 暂无独立检查 | 交接时说明缺口 | 无 | 未启用 | 无 |')
    for t in tasks:
        key = 'RUN_' + t['id'].upper().replace('-', '_') if t['mode']!='required' else '无开关'
        lines.append('| ' + ' | '.join(map(cell, [t['id'], t['name'],key,{'on':'run','off':'skip','required':'必跑'}[t['mode']],
                                                 ', '.join(t['needs']) or '无'])) + ' |')
    if tasks:
        lines += ['', '任务参数在各自入口的 `variables` 中配置，选择器读取后交给同一入口的检查步骤。运行镜像与缓存如下。', '']
        for t in tasks:
            lines.append('- `' + t['id'] + '` 使用 `' + t['image'] + '`，缓存 ' +
                         ('、'.join(t.get('caches', [])) or '未指定') + '。')
    lines += ['', '在带任务选择的手动入口按需选 `run` 或 `skip`，只影响这次独立步骤。已有必跑检查、内嵌构建测试与审批仍生效。']
    lines += ['', '若需新增检查，先在任务文件填写 id、固定 script、镜像与前置。例如新增 docs 时设 mode 为 off，只在手动入口打开 RUN_DOCS。已有同名任务直接编辑。']
    if receivers:
        lines += ['', '## 按环境选择', '', '发布入口默认 `RUN_DEPLOY=run`。选 `skip` 只运行所选检查。审批与触发分开，普通推送无部署阶段。']
    for t, key, params in receivers:
        scope = t['scope']
        prefix = 'server/' + (scope + '/' if project else '')
        lines += ['', '### ' + t['environment'] + ' · ' + t['branch'], '',
                  '- `' + key + '`，环境 ID `' + t['id'] + '`，验收标签 `deploy/' + scope + '/<编号>`。',
                  '- 变更判断见 `ci/' + scope + '.json`。发布策略见 `' + prefix + 'upload-policy.json`，修改入口须同步策略和调用方。']
        lines.append(f'- 从审核过的草稿运行 `python3 -I -B {prefix}linux/check_takeover.py --installed /ABS/INSTALL`，按环境替换实际安装目录。另查服务顺序、运行身份和恢复演练。')
        if t.get('stack') == 'web':
            lines.append(f'- 静态页面验收示例 `python3 -I -B {prefix}linux/verify_site.py https://site.example.org/index /ABS/BUILD --require js --require css`。换成真实页面及产物目录。子路径按实际映射传 `--public-base`，保留原路径与尾斜杠，接口单独验收。')
        mode = t.get('authorization', 'direct')
        explain = {'direct': '直接发布，无需服务器单次批准',
                   'allowlist': '仅名单内账号可发布，其他账号拒绝',
                   'allowlist_or_approval': '名单内直接发布，其他账号需单次批准',
                   'per_run': '每次均需单次批准'}[mode]
        lines.append(f'- 服务端 `authorization={mode}`，{explain}。' +
                     ('构建后还需在 Bitbucket 手动继续部署阶段。' if t.get('confirm_deployment') else '没有额外的网页确认步骤。'))
        if mode in ('per_run', 'allowlist_or_approval'):
            lines.append('- 需批准时，管理员在运行中且请求抵达前核准，批准起 30 分钟有效。未获批直接失败，不排队等候。')
        lines.append('- 仓库 `ci/intake-' + t['id'] + '.sh` 读取对应环境的连接配置。受控端 `' + prefix + 'linux/preflight.env` 是服务器预检设置草稿，投用前填写真实容量、目录和探针。')
        lines.append(f'- 协议 2。受控服务的 retention 默认 {t.get("retention",20)}，仅计算有验收回执的版本。先预览再按授权应用。服务端保留同一目标的私有状态，迁移不得重置。')
        lines.append('- 预演、状态判断和启用复用的选择步骤通过 environment 读取状态。物理隔离需独立只读环境或凭据代理。状态有效 300 秒，刷新 preflight 不会刷新 accepted.json。')
        lines.append('- 同一目标 Variables 中配置只读状态账户 `STATUS_HOST`、`STATUS_USER`、`STATUS_PORT`（默认 22）、受保护的 `STATUS_KEY_B64` 与已核验的 `STATUS_KNOWN_HOSTS`。只读预演读取 `/status/accepted.json`，过期先刷新，不能直接使用上传密钥。')
        lines.append('- 本地只读预演用 `node ci/change-gate.mjs --preview --snapshot accepted.json --tags ' + scope + ' --deploy ' + ('manual' if params else 'smart') + ' --config ci/' + scope + '.json`。使用最新受信快照和完整本地引用，预演不会补标签。')
        if t.get('reuse_checks'):
            lines.append('- 允许为 ' + '、'.join(t['reuse_checks']) + ' 手动选择 `reuse`。缺少同提交、同规则的可信成功记录时重新运行。')
        if params:
            lines.append('- 本环境含影响产物的参数，固定全量。以下选项用于仅构建、构建并暂存、手动发布。')
            for p in params:
                lines.append('- `' + p['name'] + '` ' + p['description'] + '。默认 `' + p['default'] + '`，可选 ' + '、'.join(p['allowed-values']) + '。')
        else:
            lines.append('- `RELEASE_MODE` 默认“智能判断”，可选“强制全量”。已确认零历史的首次手动发布自动全量，此后比较已验收版本与目标提交。外部输入无法比较时使用全量。')
        lines += ['- 在 **Repository settings → Pipelines → Deployments → ' + t['environment'] + ' → Variables** 添加或修改 `ALLOWED_BRANCH=' + t['branch'] + '`、`SFTP_HOST`、`SFTP_USER`、`SFTP_PORT`（默认 22）、受保护的 `SFTP_KEY_B64` 和核验过的 `SFTP_KNOWN_HOSTS`。仅给对应环境授权。']
    lines += ['', '## 新增、修改与恢复', '',
              '1. 临时覆盖只在当次 Run pipeline 表单生效。长期变更在受版本管理的源文件中完成。任务源为 ' +
              ('`' + task_source + '`' if task_source else '内置示例，复制 `assets/tasks.json` 并用 `--tasks` 替换') +
              '。新增任务使用唯一 id、固定 image 和 script，按依赖顺序填写 needs。mode 控制手动默认值，可选 on、off、required。lint、unit 可另用布尔字段 push 独立设置推送，未指定时沿用 mode。不得用 push 关闭必跑任务。']
    if project:
        lines += ['2. 修改 `' + project + '` 的 targets。新增环境复制一个目标，替换 branch、environment、id、scope、build 和入口。新增非敏感参数在 parameters 填 name、description、default 和 allowed-values，在 build 的固定命令中以双引号读取。从模板根目录执行，清单路径按源文件位置填写。例如 `python scripts/render_project.py "' + project + '" new-draft` 生成新草稿。']
    else:
        lines += ['2. 复用生成命令，改用新的输出目录。长期调整手动变量需同步 `bitbucket-pipelines.yml → pipelines.custom → 对应入口 → variables`、允许值校验和消费脚本。']
    lines += ['3. 对比 YAML、ci 脚本和原配置后按审批合入。用 `check_yaml.py`、平台编辑器、正常及越界输入测试和实际运行记录验收。保留旧配置与版本，失败先停止操作，分别恢复配置与实际版本。']
    if receivers:
        lines.append('授权由管理员按目标维护。新环境默认 `direct`，可选 `allowlist`、`allowlist_or_approval`、`per_run`。' +
                     ('改受控清单 targets 中的 authorization、名单模式的 allowed_creators 和 confirm_deployment。' if project else
                      '重新生成时用 --authorization、名单模式重复 --allowed-creator，另可选 --confirm-deployment。') +
                     '核对差异并安装受保护的服务端策略。不要把策略放进运行表单。')
        lines += ['', '**旧站升级** 先核实实际发布程序。已有 Test 不代表已有审批。未知审批不能擅设或覆盖。旧授权程序的策略确实缺少 authorization 时仍需逐次批准，新草稿默认 direct。'
                  '要保留旧限制，请显式选 per_run 并沿用原入口，检查线上策略差异后再安装。', '']
        lines.append('4. 在平台的 Repository settings → Pipelines → Deployments 选实际环境，进入 Variables 修改既有项，新增时填名称、值与保护选项。密钥从保管处更新，先预检再停用旧值。不要用工作区级变量代替环境密钥。')
        lines.append('5. 改保留份数用单目标 --retention 或清单 targets[].retention。服务端策略重新审核安装后生效，校验只读预演、缺少基准、冲突与恢复。先测试 server 下的 rehearse.py，再核对真实适配器。')
        lines.append('6. 目标端以受控监听器接入 receive_once.receive，查实回退点和探针。静态站示例须提供 validate_payload 和 probe。只做配置时不触发发布、上传或历史清理。')
        lines.append('7. 目标端由管理员维护预检配置、服务身份与只读 API 凭据。平台设置独立生效，回滚 Git 不会恢复环境变量、策略和站点。')
    return '\n'.join(lines) + '\n'


def check_name(value):
    if (not re.fullmatch(r'\w[\w .()（）-]{0,99}', value)
            or value != value.strip() or not value.isprintable()):
        raise ValueError('入口名使用 1 到 100 个字符，首字符为文字、数字或下划线。可用空格、点、短横线和中英文圆括号，不能含 / 或尾随空格。例如 选择控制台检查。')
    return value


def selection_name(scope, legacy=False, override=None):
    default = 'select-' + scope if legacy else f'选择检查任务（{scope}）'
    return check_name(default if override is None else override)


def naming_options(parser):
    parser.add_argument('--legacy-names', action='store_true', help='Keep the previous English custom keys')
    parser.add_argument('--select-name', help='Exact custom key for running checks without deployment')


def push_block(tasks, scope, selectable=False):
    # Only explicit, reviewed opt-in enables project-specific title selection. Never adds a deploy task.
    if selectable:
        return block(tasks, scope, 'push')
    rows = []
    included = set()
    for task in tasks:
        key = task['id']
        if key not in ('lint', 'unit') or not task.get('push', task['mode'] != 'off'):
            if task['mode'] == 'required':
                raise ValueError('Resolve extra mandatory push checks before merging: ' + key)
            continue
        if not set(task['needs']) <= included:
            raise ValueError('Missing automatic prerequisite for ' + key)
        included.add(key)
        rows.append('- step:')
        for field in ('name', 'image', 'caches', 'script', 'artifacts'):
            if field in task:
                rows.append(f'      {field}: ' + quote(task[field]))
    return ''.join('            ' + line + '\n' for line in rows)


def ci_routes(tasks, scope, branch=None, *, select_name=None, selectable=False):
    name = selection_name(scope, override=select_name)
    text = f'        {quote(name)}:\n' + block(tasks, scope, 'select')
    if branch is not None:
        if not valid_branch(branch):
            raise ValueError('Supply one literal branch name')
        steps = push_block(tasks, scope, selectable)
        if steps:
            text += '    branches:\n        ' + quote(branch) + ':\n' + steps
    return text


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tasks', type=Path, help='Reviewed JSON list with fixed project commands')
    parser.add_argument('output', type=Path, help='New draft directory')
    parser.add_argument('--scope', default='ci')
    parser.add_argument('--branch', help='Opt in to automatic pushes to a single branch')
    parser.add_argument('--push-select', action='store_true', help='Explicit opt-in to CI title directives for reviewed tasks')
    naming_options(parser)
    args = parser.parse_args()
    try:
        rows = load(args.tasks)
        files = assets_for(rows, args.scope, False)
        name = selection_name(args.scope, args.legacy_names, args.select_name)
        files['bitbucket-pipelines.yml'] = ('pipelines:\n    custom:\n'
                                           + ci_routes(rows, args.scope, args.branch, select_name=name, selectable=args.push_select))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    files['parameters.md'] = guide(rows, [args.branch] if args.branch else [], [name],
                                  task_source=args.tasks.name, selectable=args.push_select)
    args.output.mkdir(parents=True, exist_ok=False)
    for filename, text in files.items():
        path = args.output / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
