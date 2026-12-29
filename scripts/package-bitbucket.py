"""Build a two-skill offline kit in a new output directory, without modifying installed skills."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOP = 'Bitbucket Pipelines 通用配置与部署 SOP.md'
GUIDE = 'Bitbucket Pipelines 发布授权与验收.md'
STARTER = 'bitbucket-pipelines-starter.zip'
NAMES = ('bitbucket-deploy', 'bitbucket-pipeline')


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf8'))


def archive(path, files):
    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as z:
        for key, body in sorted(files.items()):
            # Preserve the original offline kit's ZIP metadata across hosts and rebuilds.
            entry = zipfile.ZipInfo(key, date_time=(2026, 12, 21, 23, 25, 14))
            entry.create_system = 0
            entry.external_attr = 0o600 << 16
            z.writestr(entry, body, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(path) as z:
        if z.testzip() or any(z.read(key) != data for key, data in files.items()):
            raise ValueError('Invalid package')


def content(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


def checksums(files):
    return ''.join(f'{hashlib.sha256(body).hexdigest()}  {key}\n' for key, body in sorted(files.items()))


def intake_examples(base, deploy):
    sys.path.insert(0, str(deploy / 'scripts'))
    try:
        api = runpy.run_path(str(deploy / 'scripts/intake.py'))
    finally:
        sys.path.pop(0)
    common = {
        'repo': 'team/app', 'branch': 'main', 'sha': '9d6f3e98f21e0774c75f969fd799458470ae334b',
        'access.identity':'ci-maintainer','access.role':'write',
        'access.capabilities':'已读分支、运行和配置，环境变量由仓库管理员维护',
        'project.module':'web', 'project.toolchain':'Vue 3 · Node 22 · npm',
        'project.install':'npm ci 已与 package-lock.json 逐项核对',
        'existing.entrypoints':'已有手动单元测试，保留原有命令',
        'existing.effects':'推送运行静态检查，不自动部署',
        'tasks.trigger':'main 分支推送', 'tasks.checks':'npm run lint 和 npm test',
        'tasks.skip':'只改说明文档时按项目规则跳过', 'tasks.cache':'按锁文件缓存 npm 下载目录',
        'operator':'agent', 'boundary.local':'allow', 'boundary.commit':'deny', 'boundary.push':'deny',
        'boundary.platform':'deny', 'boundary.checks':'deny'
    }
    migration = {**common, 'environment.name':'QA East', 'environment.type':'Test',
                 'build.command':'npm run build', 'build.profile':'qa', 'build.artifact':'dist/',
                 'host.page':'https://shop.example.org/', 'host.api':'/api/',
                 'connection.method':'ssh', 'connection.address':'qa-origin',
                 'connection.user':'site-admin', 'connection.trust':'资产记录与现有固定记录一致',
                 'connection.runner':'仓库托管公钥与目标上传身份一致',
                 'policy.start':'manual', 'policy.approval':'keep',
                 'policy.rules':'沿用原服务端逐次批准', 'operator':'step', 'boundary.inspect':'allow',
                 'boundary.server':'allow', 'legacy.channel':'人工上传静态文件',
                 'legacy.writers':'已有可核对的独立目录记录', 'recovery.accept':'首页与引用的 JS、CSS 均与归档一致'}
    launch = {**migration, 'environment.name':'Production East', 'environment.type':'Production',
              'access.role':'admin','build.profile':'production',
              'connection.address':'prod-origin','host.page':'https://portal.example.org/',
              'host.login':'/login','connection.port':'22','operator':'', 'policy.approval':'',
              'connection.trust':'','connection.user':'', 'connection.runner':'', 'policy.rules':'',
              'boundary.limit':'不付费扩容，不改其他站点','access.quota':'团队设有硬性上限，超限停止'}
    for k in list(launch):
        if k.startswith('boundary.') and k != 'boundary.limit':
            del launch[k]
    outputs = []
    for name, intent, kind, values in [
            ('ci','ci','ci',common), ('migration','configure','migrate',migration),
            ('launch','configure-release','migrate',launch)]:
        fields = {k:[v,'示例用户明确指定' if k.startswith('boundary.') or k=='operator' else '虚构的只读核对示例']
                  for k,v in values.items() if v}
        if name=='launch':
            fields['branch'][1]='待确认分支，已读取 main'
            fields['sha'][1]='待确认分支，已读取 main 的完整提交号'
        demo = api['issue'](dict(intent=intent, kind=kind, fields=fields, layout='split'), example=True)
        for ext, render in [('html', 'webpage'), ('md', 'markdown')]:
            path = f'intake-{name}.{ext}'
            write(base / path, api[render](demo))
            outputs.append(path)
    return outputs


def verify_sources():
    doc = ROOT / 'docs/bitbucket-pipelines'
    flow = (doc / 'release-flow.mmd').read_text(encoding='utf8').strip()
    for path in [doc/SOP, *(ROOT/'skills'/name/'references/release-controls.md' for name in NAMES)]:
        blocks = re.findall(r'^```mermaid\n(.*?)^```', path.read_text(encoding='utf8'), flags=re.M | re.S)
        if not flow or [part.strip() for part in blocks] != [flow]:
            raise ValueError(f'发布流程图与 release-flow.mmd 不一致，请检查 {path.name} 所属目录 {path.parent}')
    diagram = (doc/'release-flow.png').read_bytes()
    if not diagram.startswith(b'\x89PNG\r\n\x1a\n') or any(
            (ROOT/'skills'/name/'assets/release-flow.png').read_bytes() != diagram for name in NAMES):
        raise ValueError('两个 Skill 的首轮流程图必须与 SOP 配套的 release-flow.png 一致')
    for rel in ['scripts/intake.py', 'scripts/intake_parts.py', 'scripts/plan_work.py', 'assets/intake.html.in', 'scripts/bitbucket_read.py',
                'references/intake.md', 'references/platform-access.md', 'scripts/inspect_repo.py',
                'references/decision-examples.md', 'assets/handover.md', 'references/onboarding.md']:
        if len({(ROOT/'skills'/name/rel).read_bytes() for name in NAMES}) != 1:
            raise ValueError('两个技能的共用组件不一致 ' + rel)


def build(out):
    verify_sources()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for name in NAMES:
            src = ROOT / 'skills' / name
            shutil.copytree(src, base / 'skills' / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.codex-plugin', '.claude-plugin', '.DS_Store'))
        doc = ROOT / 'docs/bitbucket-pipelines'
        sop = re.sub(r'^使用 \[部署模板\].*$', '[Bitbucket Pipelines 通用配置模板包](' + STARTER +
                     ')（ZIP，含单分支与多分支示例、手动多环境部署、参数表、任务清单、Linux 草稿与授权校验器）',
                     (doc / SOP).read_text(encoding='utf8'), flags=re.M)
        write(base / SOP, sop)
        start = sop.index('## 预演、首发和中断恢复')
        end = sop.index('\n# 3.', start)
        guide = sop[start:end].strip().replace('### 每个环境如何选择发布授权', '## 每个环境如何选择发布授权')
        write(base / GUIDE, '# Bitbucket Pipelines 发布授权与验收\n\n' + guide + '\n')
        for ext in ['png', 'mmd']:
            shutil.copyfile(doc / ('release-flow.' + ext), base / ('release-flow.' + ext))
        (base / 'scripts').mkdir()
        shutil.copyfile(ROOT / 'scripts/test-bitbucket.py', base / 'scripts/test-bitbucket.py')
        archive(base / 'bitbucket-skills.zip', content(base / 'skills'))
        deploy = base / 'skills/bitbucket-deploy'
        files = {name: body for name, body in content(deploy).items()
                 if name.startswith(('assets/', 'references/', 'scripts/'))}
        files['scripts/check_yaml.py'] = (base / 'skills/bitbucket-pipeline/scripts/check_yaml.py').read_bytes()
        files['README.md'] = re.sub(r'^\[Bitbucket Pipelines 通用配置模板包\].*\n', '', sop, flags=re.M).encode()
        files['release-flow.png'] = (base / 'release-flow.png').read_bytes()
        files['release-flow.mmd'] = (base / 'release-flow.mmd').read_bytes()
        files[GUIDE] = (base / GUIDE).read_bytes()
        samples = intake_examples(base, deploy)
        for sample in samples:
            files[sample] = (base / sample).read_bytes()
        archive(base / STARTER, files)
        subprocess.run([sys.executable, deploy / 'scripts/task_matrix.py', deploy / 'assets/tasks.json',
                        base / 'examples/checks', '--scope', 'checks', '--branch', 'dev'], check=True)
        subprocess.run([sys.executable, deploy / 'scripts/render.py', 'web', 'Test', base / 'examples/manual-name',
                        '--id', 'qa-east', '--repo', 'team/app', '--branch', 'dev', '--release-scope', 'site-qa',
                        '--manual-name', '发布测试环境前端（东区）', '--stage-name', '部署测试环境前端'],
                       check=True, stdout=subprocess.DEVNULL)
        for strategy in ('single', 'multi'):
            subprocess.run([sys.executable, deploy/'scripts/render_project.py',
                            deploy/f'assets/project-{strategy}.json', base/'examples'/f'{strategy}-branch'],
                           check=True, stdout=subprocess.DEVNULL)
        for variant in ['npm', 'pnpm', 'java', 'php']:
            stack = 'web' if variant in ['npm', 'pnpm'] else variant
            args = [sys.executable, deploy / 'scripts/render.py', stack, 'QA East', base / 'examples' / variant,
                    '--id', 'qa-east', '--repo', 'team/app', '--branch', 'dev', '--release-scope', variant + '-qa']
            if variant == 'pnpm':
                args += ['--pnpm-version', '11.24.0']
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
        for example in sorted((base/'examples').iterdir()):
            if (example / 'server').is_dir():
                subprocess.run([sys.executable, '-B', deploy/'scripts/verify_draft.py', example],
                               check=True, stdout=subprocess.DEVNULL)
        write(base / 'README.md', """# Bitbucket Pipelines 离线套件

**普通推送只运行项目已确认的 lint 和单元测试。所有新环境默认手动触发、直接发布。** 项目有一条代码线用 `examples/single-branch`，不同版本线分别受控用 `examples/multi-branch`。每个环境独立选择中文入口、构建和授权方式，不以标题触发部署。

从 [通用 SOP](Bitbucket%20Pipelines%20通用配置与部署%20SOP.md) 开始，查看 [发布流程图](release-flow.png) 或编辑 [Mermaid 源码](release-flow.mmd)。

## 第一次用

**第一轮只读核实项目和 Bitbucket，交付预填清单，在回复中展示整体流程图后结束。** 资料齐全，用户在下一条消息里回复“没问题”即可。若资料不齐仍希望继续，先在对话正文和清单开头指出受阻步骤、每项后果和可做的范围，再指导补齐。只在用户明确限定且该部分已核对时按范围继续。实际操作仍受本次授权和项目权限限制。

- 在首轮回复中使用 `issue` 的 `reply_markdown` 展示清单链接、当前位置、适用范围及整体流程图。HTML 自带可放大的图片，传递 Markdown 时保留同目录的 `release-flow.png`。
- 打开[仅检查](intake-ci.html)、[只配置接管](intake-migration.html)或[配置并发布一次](intake-launch.html)的示例。各项独立填写，勾选各自的授权范围，点击「只看待补项」定位缺口。可以分批导出回填 JSON，再用同一张表恢复。示例不可开工。备用表格有 [CI](intake-ci.md)、[接管](intake-migration.md)、[配置并发布](intake-launch.md)。
- 两个 Skill 和独立模板均有 [分项清单说明](skills/bitbucket-deploy/references/intake.md) 和 `scripts/intake.py`。在各自根目录运行 `python -B scripts/intake.py fields configure-release migrate --guide` 看选项，去掉 `--guide` 获取可填写的事实表。仅接入选 `configure`，仅发布选 `release`。配置并发布时同一原单分两阶段核对。每阶段核对范围和实际动作，发布前复读远端版本。若有本次唯一配置提交，见说明中的 `--handoff`。
- [如何理解简短要求](skills/bitbucket-deploy/references/decision-examples.md) 给出“配齐但暂不发”、纯 CI 和只读排查的交付范围。先运行 `python skills/bitbucket-deploy/scripts/plan_work.py configure` 看清单。
- [预演、首发和恢复](skills/bitbucket-deploy/references/release-v2.md) 说明协议 2、只读状态、预演与正式发布的区别。新目标默认智能判断。确认为首次接管时自动全量，有过发布记录但状态丢失时停止。外部参数未进入比较时固定全量。

- [发布授权与验收](skills/bitbucket-deploy/references/release-controls.md) 说明测试、预发布、生产和自定义环境的直接发布、名单、逐次批准及可选网页确认。使用新策略前先检查已有环境限制。旧服务端策略没有 `authorization` 时仍需批准。

- [分支与参数操作指南](skills/bitbucket-deploy/references/project-parameters.md) 说明如何按项目新增环境、调整构建参数、分配权限与验证。每份生成草稿均有 `parameters.md`，交付时逐项补齐真实路径和增改示例。示例命令和参数均需核实后替换。

- [准备与交接单](skills/bitbucket-deploy/assets/handover.md) 记录访问证据、操作方式、具体改动、例子和回退办法。核对完成后沿用原单，交付时补齐位置和用法。
- [原生部署与运行入口](skills/bitbucket-deploy/references/native-deployments.md) 说明如何匹配已有环境、独立绑定部署阶段及核对记录。`examples/manual-name` 示范 `Test` 环境与中文手动入口，先在隔离环境核实平台展示和服务端 selector。所有新入口默认使用中文。`examples/checks` 展示独立 CI，`examples/npm`、`examples/pnpm`、`examples/java` 和 `examples/php` 按应用与环境生成中文入口。
- [Linux 与 Nginx](skills/bitbucket-deploy/references/linux-nginx.md) 先讲已上线站点如何接管，再讲新站配置。选择用户手操、逐步代办或全包。示例只在本地生成，不能直接安装到生产。
- [按次选择](skills/bitbucket-pipeline/references/task-selection.md) 说明默认推送与手动组合检查。`examples/checks` 是无部署权限的独立 CI 示例。`examples/npm` 等发布示例在手动入口用 `RUN_LINT` 和 `RUN_DEPLOY` 分别选择。

## 无浏览器核对

[平台能力、凭据与连接排查](skills/bitbucket-deploy/references/platform-access.md) 给出按需选择的只读查询。先运行 `python -I -B skills/bitbucket-deploy/scripts/bitbucket_read.py team/app --branch main` 查看计划。默认不联网。接管静态站时参照 [Linux 手册](skills/bitbucket-deploy/references/linux-nginx.md) 核对旧目录、系统服务、入口和真实资源。生成草稿附按环境拆分的本地验收命令。

## 安装或升级

- 直接复制 `skills/bitbucket-deploy` 和 `skills/bitbucket-pipeline` 到宿主的技能目录。Codex 默认使用 `~/.codex/skills/`。每个目录的顶层应有 `SKILL.md`。更新前保留已有定制副本。也可解压 `bitbucket-skills.zip` 得到同样的两个目录。
- 只需配置部署时使用 `$bitbucket-deploy`，给出仓库和目标环境。创建推送 lint、PR 校验、定时或手动任务时使用 `$bitbucket-pipeline`。离线升级以本包的版本为准，避免与已安装的同名插件重复加载。
- `bitbucket-pipelines-starter.zip` 可独立解压。`examples/` 下有 npm、pnpm、Maven 和 Composer 四套完整草稿。使用前替换示例仓库、分支、环境和应用范围，合并现有检查，检查命令、构建输入、产物与运行时。不要直接推送示例。

## 用户核对通过后本地生成

使用 Python 3.10+ 在套件根目录执行，输出目录必须尚未存在。多环境生成器及检查器还需要 PyYAML。

```sh
python skills/bitbucket-deploy/scripts/render.py web "QA East" candidate --id qa-east
python skills/bitbucket-deploy/scripts/render.py java "QA East" release-draft --id qa-east --repo team/app --branch dev --release-scope orders-qa
python skills/bitbucket-pipeline/scripts/task_matrix.py skills/bitbucket-pipeline/assets/tasks.json checks-draft --scope checks --branch dev
python skills/bitbucket-deploy/scripts/render_project.py skills/bitbucket-deploy/assets/project-single.json single-draft
python skills/bitbucket-deploy/scripts/render_project.py skills/bitbucket-deploy/assets/project-multi.json multi-draft
```

单目标按需追加 `--authorization per_run` 或 `--confirm-deployment`。多目标在清单的各目标内按需设置 `authorization`、名单模式的 `allowed_creators` 以及 `confirm_deployment`。授权模式只交给受信服务端，不能作为运行时自选项。

第一条只生成含检查、构建和暂存的草稿。第二条给一个目标配置手动发布和推送检查，使用前按项目提供 `--tasks`。第三条是纯 CI。最后两条用项目清单生成不同分支策略的多环境草稿，需复制清单和任务文件，按项目替换后再合入。`--manual-name` 同时修改单目标入口和服务端精确策略。旧的英文入口用 `--legacy-names`，不得把旧自动发布策略直接并入。手动触发和服务端核准是两个动作。

## 验证

- `python -B skills/bitbucket-deploy/scripts/verify_draft.py single-draft` 检查成套草稿。`python -B examples/npm/server/rehearse.py` 演练故障、恢复及验收。多目标演练脚本位于 `server/<scope>/`。Linux 上的静态站演练使用临时归档和软链接，Windows 跳过 POSIX 专项，完整演练在 Linux 进行。

- 在套件根目录运行 `python -B scripts/test-bitbucket.py`。需要 Git、Node 22、Bash、Python 3.10+ 和 PyYAML，Windows 使用 Git Bash。Linux 可单独运行 `python3 -B scripts/test-bitbucket.py Server` 核对 POSIX 权限。
- 在套件根目录运行 `python skills/bitbucket-pipeline/scripts/check_yaml.py examples/multi-branch/bitbucket-pipelines.yml --manual-only`，查看运行入口、原生环境和阶段子步骤。独立模板包也包含 `scripts/check_yaml.py`。
- 测试使用临时仓库、模拟 API、模拟 SSH 传输和回执。接入后分别验收平台、服务端和实际站点。`SHA256SUMS.txt` 列出除自身外所有文件的 SHA-256，可在支持 GNU 工具的环境运行 `sha256sum -c SHA256SUMS.txt`。
- 套件不含凭据、依赖安装包、业务代码或真实审批。部署需要按项目提供只读 API 凭据、受限 SFTP、可信状态目录与环境探针。服务端库包含单次请求接收、授权、验收、恢复和静态站参考适配器。项目须接上受控事件监听、实际内容校验和健康探针。Java 与 PHP 需独立接入项目的服务管理和回退方案。仅复制脚本不会启动服务。
""")
        write(base / 'SHA256SUMS.txt', checksums(content(base)))
        version = json.loads((ROOT / 'skills/bitbucket-deploy/.codex-plugin/plugin.json').read_bytes())['version']
        kit = out / f'bitbucket-pipelines-complete-{version}.zip'
        archive(kit, content(base))
        for name in [SOP, GUIDE, STARTER, 'bitbucket-skills.zip', 'release-flow.png', 'release-flow.mmd', *samples]:
            shutil.copyfile(base / name, out / name)
        write(out / (kit.name + '.sha256'), checksums({kit.name: kit.read_bytes()}))
        print(kit, kit.stat().st_size, 'bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
