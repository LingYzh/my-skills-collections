"""Render an SFTP candidate, optionally with gated release routes in a new directory. Never edits the repository."""
import argparse
import hashlib
import json
import re
from pathlib import Path

import task_matrix

assets = Path(__file__).resolve().parent.parent / "assets"
parser = argparse.ArgumentParser()
parser.add_argument("stack", choices=["web", "java", "php"])
parser.add_argument("environment", help="Exact Bitbucket environment name")
parser.add_argument("output", type=Path, help="New scratch directory")
parser.add_argument("--id", help="Short identifier for the environment in server reports")
parser.add_argument("--pnpm-version", help="Pinned x.y.z for a web project with pnpm-lock.yaml")
parser.add_argument("--release-scope", help="Opt in to release routes with a unique app-environment scope")
parser.add_argument("--stage-name", help="Descriptive label on the shared deployment stage")
parser.add_argument("--manual-name", help="Exact custom pipeline key, also pinned by the server policy")
parser.add_argument("--authorization", choices=["direct", "allowlist", "allowlist_or_approval", "per_run"],
                    help="Trusted release service policy for this target (default: direct)")
parser.add_argument("--allowed-creator", action="append", default=[], help="Bitbucket user UUID in braces, repeatable")
parser.add_argument("--confirm-deployment", action="store_true", help="Pause the deployment stage in Bitbucket")
parser.add_argument("--retention", type=int, help="Keep this many proven successes per target (2–1000)")
parser.add_argument("--repo", help="Exact workspace/repository for release mode")
parser.add_argument("--branch", help="Exact release branch")
parser.add_argument("--tasks", type=Path, help="Complete reviewed task list replacing the built-in lint and unit examples")
task_matrix.naming_options(parser)
args = parser.parse_args()
scope = args.release_scope
if args.retention is not None and not 2 <= args.retention <= 1000:
    parser.error("Retention must be between 2 and 1000")
if not scope and (args.retention is not None or args.authorization is not None or args.allowed_creator or args.confirm_deployment):
    parser.error("Authorization options require a release scope")
mode = args.authorization or "direct"
members = args.allowed_creator
if bool(members) != (mode in ("allowlist", "allowlist_or_approval")):
    parser.error("Supply --allowed-creator only and always for allowlist modes")
if (any(not re.fullmatch(r"\{[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}\}", m) for m in members)
        or len({m.lower() for m in members}) != len(members)):
    parser.error("Expected unique Bitbucket user UUIDs, including braces")
if any(v is not None for v in (scope, args.repo, args.branch, args.stage_name, args.manual_name)):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,45}", scope or ""):
        parser.error("Supply --release-scope with a lowercase application and environment ID")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*", args.repo or ""):
        parser.error("Supply --repo workspace/repository")
    if not task_matrix.valid_branch(args.branch):
        parser.error("Supply --branch with one literal branch")
if args.pnpm_version is not None and (
    args.stack != "web" or not re.fullmatch(r"[1-9][0-9]*\.[0-9]+\.[0-9]+", args.pnpm_version)
):
    parser.error("--pnpm-version requires web and a pinned x.y.z version")
name = args.environment
slug = name.lower() if args.id is None else args.id
if not re.fullmatch("[a-z][a-z0-9_-]{0,47}", slug):
    parser.error("Supply --id using a letter followed by lowercase letters, digits, _ or -")
if not name.strip() or name != name.strip() or not name.isprintable() or "$" in name:
    parser.error("Invalid environment name")
stack_label = {"web": "前端", "java": "Java 服务", "php": "PHP 应用"}[args.stack]
selection = scope or slug.replace("_", "-")
# Keep the actual environment and policy ID unchanged. Localize only the menu label.
label = {"test": "测试环境", "staging": "预发布环境", "production": "生产环境"}.get(name.casefold(), name)
if not re.fullmatch(r"[\w .()（）-]{1,32}", label):
    label = "目标环境"
space = " " if label[-1].isascii() or stack_label[0].isascii() else ""
label = (" " if label[0].isascii() else "") + label
unit = (" " if stack_label[0].isascii() else "") + stack_label
target = label + space + stack_label
suffix = f"（{selection}）"
original = [f"仅构建{stack_label}", "检查部署环境", f"构建并暂存{stack_label}"]
legacy = ["build-only", "check-" + slug, "prepare-" + slug]
defaults = [f"仅构建{unit}{suffix}", f"检查{label}{suffix}", f"构建并暂存{target}{suffix}"]
keys = legacy if args.legacy_names else defaults
preview_name = ("preview-" + scope if args.legacy_names else f"预演{target}发布{suffix}") if scope else ""
drill_name = ("drill-" + scope if args.legacy_names else f"验证发布程序与异常恢复{suffix}") if scope else ""
try:
    select_name = task_matrix.selection_name(selection, args.legacy_names, args.select_name)
    if select_name in legacy + defaults + [preview_name, drill_name]:
        raise ValueError("Check selection conflicts with a reserved custom key")
    if scope:
        stage_name = args.stage_name if args.stage_name is not None else f"部署{stack_label}至 {name}（{scope}）"
        if not stage_name.strip() or not stage_name.isprintable() or "$" in stage_name:
            raise ValueError("Supply a non-empty literal stage name")
        default = "release-" + scope if args.legacy_names else f"发布{target}{suffix}"
        manual_name = task_matrix.check_name(default if args.manual_name is None else args.manual_name)
        if manual_name in legacy + defaults + [select_name, preview_name, drill_name, "select-" + scope, task_matrix.selection_name(scope)]:
            raise ValueError("Release conflicts with a reserved custom key")
        if select_name in ("release-" + scope, f"发布{target}{suffix}"):
            raise ValueError("Check selection conflicts with the release key")
except ValueError as error:
    parser.error(str(error))
files = {}
for sub in [args.stack + "/bitbucket-pipelines.yml", "ci/package.sh",
            "ci/intake.sh", "ci/upload-artifact.sh", "server/preflight.sh",
            "server/verify_upload.py", args.stack + "/upload-policy.json"]:
    content = (assets / sub).read_text(encoding="utf-8")
    if sub.endswith(".yml"):
        if args.pnpm_version:
            major = args.pnpm_version.split(".")[0]
            content = content.replace("npm-node22", f"pnpm-node22-v{major}")
            content = content.replace("package-lock.json", "pnpm-lock.yaml")
            content = content.replace("~/.npm/_cacache", ".pnpm-store")
            content = content.replace("- npm ci --prefer-offline", (
                f"- npm install --global pnpm@{args.pnpm_version}\n"
                "                  - pnpm install --frozen-lockfile --prefer-offline --store-dir .pnpm-store"
            ))
            content = content.replace("- npm test", "- pnpm test").replace("- npm run build", "- pnpm run build")
        if content.count("environment: staging") != 2:
            parser.error("Unexpected environment bindings in template")
        content = content.replace("environment: staging", "environment: @TARGET@")
        content = content.replace("staging", slug).replace("@TARGET@", json.dumps(name, ensure_ascii=False))
        content = content.replace("ci/intake.sh", f"ci/intake-{slug}.sh")
        for src_name, dest_name in zip(original, keys):
            src_line = f"        {task_matrix.quote(src_name)}:\n"
            if content.count(src_line) != 1:
                parser.error("Unexpected template entry")
            content = content.replace(src_line, f"        {task_matrix.quote(dest_name)}:\n")
        sub = "bitbucket-pipelines.yml"
    elif sub.endswith("upload-policy.json"):
        content = content.replace("staging", slug)
        sub = "server/upload-policy.json"
    elif sub.endswith("upload-artifact.sh"):
        content = content.replace("= staging", f"= {slug}").replace("ci/intake.sh", f"ci/intake-{slug}.sh")
    elif sub.endswith("intake.sh"):
        content = content.replace("== staging ", f"== {slug} ").replace("$repo staging ", f"$repo {slug} ")
        sub = f"ci/intake-{slug}.sh"
    elif sub.endswith("preflight.sh"):
        content = content.replace("%s %s staging %s", f"%s %s {slug} %s")
    files[sub] = content

# Supply the project's real read-only checks before merging any draft.
if args.stack == "web":
    if args.pnpm_version:
        cache = "pnpm-node22-v" + args.pnpm_version.split(".")[0]
        commands = [f"npm install --global pnpm@{args.pnpm_version}",
                    "pnpm install --frozen-lockfile --prefer-offline --store-dir .pnpm-store", "pnpm run lint"]
    else:
        cache, commands = "npm-node22", ["npm ci --prefer-offline", "npm run lint"]
    image = "node:22-bookworm"
elif args.stack == "java":
    image, cache = "eclipse-temurin:21-jdk-jammy", "maven-jdk21"
    commands = ["sh mvnw -B checkstyle:check"]
else:
    image, cache = "composer:2", "composer-v2"
    commands = ['export COMPOSER_CACHE_DIR="$BITBUCKET_CLONE_DIR/.composer-cache"',
                "composer install --no-interaction --prefer-dist", "composer run-script lint"]
try:
    unit_check = {"web": "pnpm test" if args.pnpm_version else "npm test",
                  "java": "sh mvnw -B test", "php": "composer run-script test"}[args.stack]
    tasks = task_matrix.load(args.tasks, allow_empty=True) if args.tasks else task_matrix.validate([
        dict(id="lint", name="检查代码规范", image=image, caches=[cache], script=commands),
        dict(id="unit", name="运行单元测试", image=image, caches=[cache], script=commands[:-1] + [unit_check])
    ])
    files.update(task_matrix.assets_for(tasks, selection, bool(scope)))
except (ValueError, OSError) as error:
    parser.error(str(error))
yaml_file = "bitbucket-pipelines.yml"
prepare = f"        {task_matrix.quote(keys[2])}:\n"
if files[yaml_file].count(prepare) != 1:
    parser.error("Unexpected prepare binding")
if tasks:
    files[yaml_file] = files[yaml_file].replace(prepare, prepare + task_matrix.block(tasks, selection, "prepare"))
    files[yaml_file] += task_matrix.ci_routes(tasks, selection, select_name=select_name)

if scope:
    tokens = {"PREVIEW": task_matrix.quote(preview_name), "SCOPE": scope, "STACK": args.stack, "ID": slug, "BRANCH": json.dumps(args.branch),
              "ENV": task_matrix.quote(name), "STAGE": task_matrix.quote(stage_name),
              "MANUAL": task_matrix.quote(manual_name)}

    def expand(template):
        text = (assets / "release" / template).read_text(encoding="utf-8")
        return re.sub(r"@([A-Z]+)@", lambda match: tokens[match[1]], text)

    manual = expand("release.yml.in")
    if args.confirm_deployment:
        marker = "                  deployment: "
        if manual.count(marker) != 1:
            parser.error("Expected one deployment stage")
        manual = manual.replace(marker, "                  trigger: manual\n" + marker)
    release_key = "        " + tokens["MANUAL"] + ":\n"
    if manual.count(release_key) != 1 or not manual.startswith("        " + tokens['PREVIEW'] + ":\n"):
        parser.error("Unexpected release binding")
    files[yaml_file] += (f"        {task_matrix.quote(drill_name)}:\n"
                         "            - step:\n"
                         "                  name: 在临时目录模拟发布失败与恢复\n"
                         "                  image: python:3.12-slim\n"
                         "                  script:\n"
                         "                      - python -B server/rehearse.py\n")
    files[yaml_file] += manual.replace(release_key, release_key + task_matrix.block(tasks, scope, "release", release=True), 1)
    try:
        checks = task_matrix.push_block(tasks, scope)
    except ValueError as error:
        parser.error(str(error))
    if checks:
        files[yaml_file] += "    branches:\n        " + tokens["BRANCH"] + ":\n" + checks
    files[f"ci/release-{scope}.sh"] = expand("release.sh.in")
    binding = dict(repository=args.repo, branch=args.branch, scope=scope)
    # Bind check, stage-only and publish to the same repository and branch, before opening SFTP.
    intake = f"ci/intake-{slug}.sh"
    files[intake] = files[intake].replace('repo=${BITBUCKET_REPO_FULL_NAME:?}',
        'repo=${BITBUCKET_REPO_FULL_NAME:?}\n'
        f'[[ $repo == "{args.repo}" && $BITBUCKET_BRANCH == "{args.branch}" ]] || die "WRONG_TARGET 仓库或分支与发布目标不匹配，停止连接。"')
    policy = json.loads(files["server/upload-policy.json"])
    wire = {**policy, **binding, "manual_selector": manual_name, "protocol": 2}
    contract = hashlib.sha256(json.dumps(wire, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    files["server/upload-policy.json"] = json.dumps(
        {**wire, "contract": contract, "authorization": mode, "retention": args.retention or 20,
         **({"allowed_creators": members} if members else {})}, ensure_ascii=False, indent=4) + "\n"
    files[intake] = files[intake].replace("@CONTRACT@", contract)
    files[f"ci/{scope}.json"] = json.dumps(
        dict(**binding, changes={"inputs": "all", "skip": []}, environment=slug, protocol=2,
             deployment_name=name, confirm_deployment=args.confirm_deployment,
             contract=contract), indent=4) + "\n"
    if args.stack == 'web':
        files['server/static_site.py'] = (assets/'server/static_site.py').read_text(encoding='utf-8')
    for extra in ("server/receive_once.py", "server/authorize_release.py", "server/release_state.py", "server/rehearse.py",
                  "ci/change-gate.mjs", "ci/release-state.mjs", "ci/status-reader.mjs", "ci/pnpm-inputs.mjs"):
        files[extra] = (assets / extra).read_text(encoding="utf-8")

if not scope:
    files[f"ci/intake-{slug}.sh"] = files[f"ci/intake-{slug}.sh"].replace(
        'if [[ $mode == publish ]]; then', 'if [[ $mode == publish ]]; then\n    die "此草稿只允许检查和暂存"').replace('@CONTRACT@', 'disabled')

linux = assets / "server/linux"
for src in sorted(linux.iterdir()):
    if not src.is_file() or src.suffix not in (".in", ".sh", ".py"):
        continue
    if args.stack != "web" and src.name in ("web-runtime.sh", "nginx-shadow.conf.in", "verify_site.py"):
        continue
    if not scope and src.name in ("sshd-status.conf.in", "check_takeover.py"):
        continue
    out = src.name.removesuffix(".in")
    if out in ("preflight.timer", "preflight.service"):
        out = "bb-preflight-" + slug + src.name.removesuffix(".in")[len("preflight"):]
    files["server/linux/" + out] = (src.read_text(encoding="utf8").replace("@ID@", slug)
                                    .replace("@STACK@", args.stack).replace("@REPO@", args.repo or "REPLACE_REPO"))

receivers = [(dict(scope=scope, stack=args.stack, branch=args.branch, environment=name, id=slug, authorization=mode,
                   confirm_deployment=args.confirm_deployment, retention=args.retention or 20), manual_name, [])] if scope else []
files['parameters.md'] = task_matrix.guide(tasks, [args.branch] if scope else [],
    keys + ([select_name] if tasks else []) + ([drill_name, preview_name, manual_name] if scope else []), receivers, task_source=args.tasks.name if args.tasks else '')
if not scope:
    files['parameters.md'] += (
        f'\n## 暂存环境 {name}\n\n'
        f'此配置不含发布入口。到 Repository settings → Pipelines → Deployments → {name} → Variables，'
        '新增或编辑 ALLOWED_BRANCH、SFTP_HOST、SFTP_USER、SFTP_PORT（默认 22）、受保护的 SFTP_KEY_B64 和 SFTP_KNOWN_HOSTS。'
        f'核对 `ci/intake-{slug}.sh` 与 `server/linux/preflight.env` 的目标，在只读预检通过后再确认暂存。\n')
args.output.mkdir(parents=True, exist_ok=False)
for path, text in files.items():
    target = args.output / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    print(target)
if scope:
    print('草稿授权策略', mode, '| 网页确认', args.confirm_deployment)
    print('仅生成隔离草稿。平台环境与现有发布服务分开核实，旧策略未知时不要安装。请先运行 verify_draft.py 和 server/rehearse.py。')
