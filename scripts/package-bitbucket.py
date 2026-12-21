"""Build a two-skill offline kit in a new output directory, without modifying installed skills."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOP = 'Bitbucket Pipelines 通用配置与部署 SOP.md'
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


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for name in NAMES:
            src = ROOT / 'skills' / name
            shutil.copytree(src, base / 'skills' / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.codex-plugin', '.claude-plugin', '.DS_Store'))
        doc = ROOT / 'docs/bitbucket-pipelines'
        sop = re.sub(r'^使用 \[部署模板\].*$', '[Bitbucket Pipelines 通用配置模板包](' + STARTER +
                     ')（ZIP，含三套构建模板、生成器、发布控制、预检、V1 授权校验器与离线说明）',
                     (doc / SOP).read_text(encoding='utf8'), flags=re.M)
        write(base / SOP, sop)
        for ext in ['png', 'mmd']:
            shutil.copyfile(doc / ('release-flow.' + ext), base / ('release-flow.' + ext))
        (base / 'scripts').mkdir()
        shutil.copyfile(ROOT / 'scripts/test-bitbucket.py', base / 'scripts/test-bitbucket.py')
        archive(base / 'bitbucket-skills.zip', content(base / 'skills'))
        deploy = base / 'skills/bitbucket-deploy'
        files = {name: body for name, body in content(deploy).items()
                 if name.startswith('assets/') or name == 'scripts/render.py'}
        files['README.md'] = re.sub(r'^\[Bitbucket Pipelines 通用配置模板包\].*\n', '', sop, flags=re.M).encode()
        files['release-flow.png'] = (base / 'release-flow.png').read_bytes()
        files['release-flow.mmd'] = (base / 'release-flow.mmd').read_bytes()
        archive(base / STARTER, files)
        for variant in ['npm', 'pnpm', 'java', 'php']:
            stack = 'web' if variant in ['npm', 'pnpm'] else variant
            args = [sys.executable, deploy / 'scripts/render.py', stack, 'QA East', base / 'examples' / variant,
                    '--id', 'qa-east', '--repo', 'team/app', '--branch', 'dev', '--release-scope', variant + '-qa']
            if variant == 'pnpm':
                args += ['--pnpm-version', '11.24.0']
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
        write(base / 'README.md', """# Bitbucket Pipelines 离线套件

从 [通用 SOP](Bitbucket%20Pipelines%20通用配置与部署%20SOP.md) 开始，查看 [发布流程图](release-flow.png) 或编辑 [Mermaid 源码](release-flow.mmd)。

## 安装或升级

- 直接复制 `skills/bitbucket-deploy` 和 `skills/bitbucket-pipeline` 到宿主的技能目录。Codex 默认使用 `~/.codex/skills/`。每个目录的顶层应有 `SKILL.md`。更新前保留已有定制副本。也可解压 `bitbucket-skills.zip` 得到同样的两个目录。
- 只需配置部署时使用 `$bitbucket-deploy`，给出仓库和目标环境。创建推送 lint、PR 校验、定时或手动任务时使用 `$bitbucket-pipeline`。也可从 [GitHub 技能合集](https://github.com/LingYzh/my-skills-collections) 选择相应插件，避免重复安装。
- `bitbucket-pipelines-starter.zip` 可独立解压。`examples/` 下有 npm、pnpm、Maven 和 Composer 四套完整草稿。使用前替换示例仓库、分支、环境和应用范围，合并现有检查，检查命令、构建输入、产物与运行时。不要直接推送示例。

## 本地生成

使用 Python 3.10+ 在套件根目录执行，输出目录必须尚未存在。

```sh
python skills/bitbucket-deploy/scripts/render.py web "QA East" candidate --id qa-east
python skills/bitbucket-deploy/scripts/render.py java "QA East" release-draft --id qa-east --repo team/app --branch dev --release-scope orders-qa
```

第一条只生成构建、预检和人工暂存配置。第二条同时生成自动和手动发布路径，需先接入服务端。`[skip deploy]` 仅对已启用该规则的自动部署生效。手动全量要由服务器按实际运行限时批准，不能跳过原有审批。

## 验证

- 在套件根目录运行 `python -B scripts/test-bitbucket.py`。需要 Git、Node 22、Bash、Python 3.10+ 和 PyYAML，Windows 使用 Git Bash。Linux 可单独运行 `python3 -B scripts/test-bitbucket.py Server` 核对 POSIX 权限。
- 测试使用临时仓库、模拟 API、模拟 SSH 传输和回执。接入后分别验收平台、服务端和实际站点。`SHA256SUMS.txt` 列出除自身外所有文件的 SHA-256，可在支持 GNU 工具的环境运行 `sha256sum -c SHA256SUMS.txt`。
- 套件不含凭据、依赖安装包、业务代码或真实审批。部署需要按项目提供只读 API 凭据、受限 SFTP、可信状态目录与环境探针。服务端授权模块必须接入目标项目的受控发布服务，后者负责锁、请求处理、安全解包、切换、健康检查、回滚和只读回执。仅复制脚本不会启动这些服务。
""")
        write(base / 'SHA256SUMS.txt', checksums(content(base)))
        version = json.loads((ROOT / 'skills/bitbucket-deploy/.codex-plugin/plugin.json').read_bytes())['version']
        kit = out / f'bitbucket-pipelines-complete-{version}.zip'
        archive(kit, content(base))
        for name in [SOP, STARTER, 'bitbucket-skills.zip', 'release-flow.png', 'release-flow.mmd']:
            shutil.copyfile(base / name, out / name)
        write(out / (kit.name + '.sha256'), checksums({kit.name: kit.read_bytes()}))
        print(kit, kit.stat().st_size, 'bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
