"""List trigger coverage and reject duplicate YAML keys. Requires PyYAML, no network."""
import argparse
import json
import sys
from pathlib import Path

import yaml


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            name = (key.tag, key.value)
            if name in seen:
                raise ValueError(f"Duplicate key on line {key.start_mark.line + 1}")
            seen.add(name)
        return super().construct_mapping(node, deep)


def indexed_routes(pipelines):
    """Return resolved route definitions, with no expansion of globs or external imports."""
    if not isinstance(pipelines, dict) or not pipelines:
        raise ValueError('缺少既有 pipelines，先确认比较对象')
    routes = {}
    for event, group in pipelines.items():
        if event == 'default':
            routes['default'] = group
        elif isinstance(event, str) and isinstance(group, dict):
            for name, steps in group.items():
                if not isinstance(name, str):
                    raise ValueError('入口名须为字符串，检查 YAML 中的引号')
                routes[event + '/' + name] = steps
        else:
            raise ValueError('无法按静态入口比对，请复核原有流程')
    return routes


def retained(previous, proposed, planned):
    original = yaml.load(previous.read_text(encoding='utf-8-sig'), Loader=StrictLoader)
    before, after = indexed_routes(original['pipelines']), indexed_routes(proposed)
    changes = sorted(key for key in before if key in after and before[key] != after[key])
    deleted = sorted(before.keys() - after.keys())
    allowed = set(planned)
    if len(allowed) != len(planned) or allowed - set(changes):
        raise ValueError('仅对确实改动的既有入口逐一传 --change，不接受错拼、重复或已删除的入口')
    issues = ['旧入口丢失 ' + key for key in deleted]
    issues += ['发现未列明的旧入口变化 ' + key for key in changes if key not in allowed]
    result = dict(added=sorted(after.keys() - before.keys()), changed=changes, removed=deleted,
                  preserved=sorted(set(before) - set(changes) - set(deleted)),
                  scope='仅比对解析后的入口。另查脚本、顶层配置、导入、分支覆盖和供应方设置。')
    return issues, result


def main(path, expected, manual_only=False, branch=None, previous=None, planned=()):
    doc = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=StrictLoader)
    pipelines = doc["pipelines"]
    if not isinstance(pipelines, dict) or not pipelines:
        raise ValueError("Missing pipeline map")
    failures, routes = [], []
    delta = {}
    if previous:
        extra, delta = retained(previous, pipelines, planned)
        failures.extend(extra)
    elif planned:
        raise ValueError('--change 需要 --previous 提供原配置')
    if branch:
        if not expected or any(c in branch for c in ('*','?','[',']')):
            raise ValueError('Use --branch with a literal branch and --push-step')
        if branch not in pipelines.get('branches', {}):
            failures.append('Missing explicit branch: ' + branch)
    for event, group in pipelines.items():
        if event == "default":
            group = {"(fallback)": group}
        for pattern, steps in group.items():
            route = f"{event}/{pattern}"
            check_push = (event == 'branches' and pattern == branch) if branch else event in ('default','branches')
            names, deployments, standalone = [], [], []
            if manual_only and event != 'custom':
                def audit(node):
                    if isinstance(node, dict):
                        if {'environment', 'deployment'} & node.keys():
                            failures.append(f"{route}: automatic event holds an environment")
                        if {'import', 'pipe'} & node.keys():
                            failures.append(f"{route}: inspect external automation before approval")
                        for value in node.values():
                            audit(value)
                    elif isinstance(node, list):
                        for value in node:
                            audit(value)
                    elif isinstance(node, str) and any(token in node for token in (
                        'ci/release-', 'ci/upload-artifact', 'ci/intake-', '--deploy ', 'BB_DO_DEPLOY',
                        'deploy/', 'SFTP_', 'STATUS_', 'ci/accepted.mjs', 'ci/status-reader.mjs', 'ci/change-gate.mjs --tags')):
                        failures.append(f"{route}: automatic event references release logic")
                audit(steps)
                if not isinstance(steps, list) or not steps:
                    failures.append(f"{route}: inspect non-static route")

            def inspect_step(body, top):
                name = body.get("name", "(unnamed)")
                commands = body.get("script", [])
                if top:
                    standalone.append(name)
                if top and expected and check_push and name == expected:
                    if "condition" in body or body.get("trigger", "automatic") != "automatic":
                        failures.append(f"{route}: required step cannot be conditional or manual")
                    if not commands or (isinstance(commands, list) and
                                        not any(not isinstance(c, str) or c.strip() for c in commands)):
                        failures.append(f"{route}: required step has no commands")
                    failure = body.get("on-fail")
                    if isinstance(failure, dict) and failure.get("strategy") == "ignore":
                        failures.append(f"{route}: required step ignores failures")
                if not isinstance(commands, list) or any(
                    not isinstance(c, str) and not (isinstance(c, dict) and "pipe" in c) for c in commands
                ):
                    failures.append(f"{route}: check script quoting or pipe syntax")
                if "deployment" in body:
                    deployments.append(dict(environment=body["deployment"], stage=None, steps=[name]))
                return name

            if isinstance(steps, list):
                for item in steps:
                    if isinstance(item, dict) and isinstance(item.get("step"), dict):
                        names.append(inspect_step(item["step"], True))
                    elif isinstance(item, dict) and isinstance(item.get("stage"), dict):
                        stage = item["stage"]
                        title = stage.get("name", "(unnamed stage)")
                        names.append(title)
                        children, labels = stage.get("steps"), []
                        if not isinstance(children, list) or not children:
                            failures.append(f"{route}: empty or invalid stage")
                            continue
                        for child in children:
                            if not isinstance(child, dict) or not isinstance(child.get("step"), dict):
                                failures.append(f"{route}: stage requires sequential steps")
                                continue
                            body = child["step"]
                            if "condition" in body or body.get("trigger") == "manual":
                                failures.append(f"{route}: put conditions and manual triggers on the stage")
                            if "deployment" in stage and ("deployment" in body or "environment" in body):
                                failures.append(f"{route}: child overrides deployment stage environment")
                            labels.append(inspect_step(body, False))
                        if "deployment" in stage:
                            deployments.append(dict(environment=stage["deployment"], stage=title, steps=labels))
                    elif not (isinstance(item, dict) and "variables" in item):
                        names.append("(nested or dynamic, inspect manually)")
            else:
                names.append("(import, inspect manually)")
            routes.append({"route": route, "top_level_steps": names, "deployments": deployments})
            if expected and check_push and standalone.count(expected) != 1:
                failures.append(f"{route}: expected one top-level step named {expected}")
    if expected and not branch and "default" not in pipelines:
        failures.append("No default fallback. Check whether all pushes are covered.")
    print(json.dumps(dict(routes=routes, issues=failures, comparison=delta), ensure_ascii=False, indent=2))
    return int(bool(failures))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cli = argparse.ArgumentParser()
    cli.add_argument("yaml_file", type=Path)
    cli.add_argument("--push-step", help="Check a named standalone step across default and branches")
    cli.add_argument("--branch", help="Limit --push-step to this explicit branch, without requiring a default route")
    cli.add_argument("--manual-only", action="store_true", help="Reject environment bindings and known release steps on automatic events")
    cli.add_argument('--previous', type=Path, help='比较原 YAML，发现旧入口删除或未说明的变化时失败')
    cli.add_argument('--change', action='append', default=[], help='计划修改的旧入口全名，例如 branches/feature/ui，可重复')
    args = cli.parse_args()
    try:
        sys.exit(main(args.yaml_file, args.push_step, args.manual_only, args.branch, args.previous, args.change))
    except yaml.YAMLError as exc:
        line = getattr(getattr(exc, "problem_mark", None), "line", -1)
        sys.exit(f"YAML parse failed near line {line + 1}")
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        sys.exit(str(exc))
