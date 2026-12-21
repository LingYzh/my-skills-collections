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


def main(path, expected):
    doc = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=StrictLoader)
    pipelines = doc["pipelines"]
    if not isinstance(pipelines, dict) or not pipelines:
        raise ValueError("Missing pipeline map")
    failures, routes = [], []
    for event, group in pipelines.items():
        if event == "default":
            group = {"(fallback)": group}
        for pattern, steps in group.items():
            route = f"{event}/{pattern}"
            names = []
            if isinstance(steps, list):
                for step in steps:
                    if isinstance(step, dict) and isinstance(step.get("step"), dict):
                        body = step["step"]
                        names.append(body.get("name", "(unnamed)"))
                        commands = body.get("script", [])
                        if expected and event in ("default", "branches") and body.get("name") == expected:
                            if "condition" in body or body.get("trigger", "automatic") != "automatic":
                                failures.append(f"{route}: required step cannot be conditional or manual")
                            if not commands or (isinstance(commands, list) and
                                                not any(not isinstance(c, str) or c.strip() for c in commands)):
                                failures.append(f"{route}: required step has no commands")
                            failure = body.get("on-fail")
                            if isinstance(failure, dict) and failure.get("strategy") == "ignore":
                                failures.append(f"{route}: required step ignores failures")
                        if not isinstance(commands, list) or any(
                            not isinstance(c, str) and not (isinstance(c, dict) and "pipe" in c)
                            for c in commands
                        ):
                            failures.append(f"{route}: check script quoting or pipe syntax")
                    else:
                        names.append("(nested or dynamic, inspect manually)")
            else:
                names.append("(import, inspect manually)")
            routes.append({"route": route, "top_level_steps": names})
            if expected and event in ("default", "branches") and names.count(expected) != 1:
                failures.append(f"{route}: expected one top-level step named {expected}")
    if expected and "default" not in pipelines:
        failures.append("No default fallback. Check whether all pushes are covered.")
    print(json.dumps(dict(routes=routes, issues=failures), ensure_ascii=False, indent=2))
    return int(bool(failures))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cli = argparse.ArgumentParser()
    cli.add_argument("yaml_file", type=Path)
    cli.add_argument("--push-step", help="Check a named standalone step across default and branches")
    args = cli.parse_args()
    try:
        sys.exit(main(args.yaml_file, args.push_step))
    except yaml.YAMLError as exc:
        line = getattr(getattr(exc, "problem_mark", None), "line", -1)
        sys.exit(f"YAML parse failed near line {line + 1}")
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        sys.exit(str(exc))
