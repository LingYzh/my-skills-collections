"""Read project evidence without running repository code or printing script bodies."""
import argparse
import json
import os
import stat
from pathlib import Path

IGNORE = {".git", ".gradle", ".idea", ".venv", ".next", ".nuxt", ".cache",
          "node_modules", "vendor", "dist", "target", "__pycache__", "coverage"}
LOCKS = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "package-lock.json": "npm",
         "npm-shrinkwrap.json": "npm", "bun.lock": "bun", "bun.lockb": "bun"}
FILES = {"pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle",
         "composer.json": "php", "package.json": "node", "pyproject.toml": "python",
         "requirements.txt": "python", "go.mod": "go", "Cargo.toml": "rust",
         "Dockerfile": "container"}
TOOLS = {"mvnw", "gradlew", "composer.lock", "pnpm-workspace.yaml", ".nvmrc",
         ".node-version", ".java-version", ".tool-versions", "Makefile",
         "bitbucket-pipelines.yml", "AGENTS.md", "settings.gradle", "settings.gradle.kts"}


def linked(path):
    try:
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
        return path.is_symlink() or bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def inspect(root):
    results, warnings = [], []
    for path, dirs, files in os.walk(root, onerror=lambda e: warnings.append(str(e))):
        base = Path(path)
        dirs[:] = sorted(d for d in dirs if d not in IGNORE and not linked(base / d)
                         and not os.path.ismount(base / d))
        names = {f for f in files if not linked(base / f) and (base / f).is_file()}
        found = names & (set(FILES) | set(LOCKS) | TOOLS)
        found |= {n for n in names if n.endswith(".csproj") or n.startswith("Dockerfile.")}
        if not found:
            continue
        rel = base.relative_to(root).as_posix()
        kinds = {FILES[x] for x in names & set(FILES)}
        if any(x.endswith(".csproj") for x in found):
            kinds.add("dotnet")
        item = dict(path=rel, candidates=sorted(kinds), evidence=sorted(found))
        managers = {LOCKS[x] for x in names & set(LOCKS)}
        for f in ("package.json", "composer.json"):
            if f not in found:
                continue
            try:
                data = json.loads((base / f).read_text(encoding="utf-8-sig"))
                item[f] = {"scripts": sorted(data.get("scripts") or {})}
                if f == "package.json":
                    pm = str(data.get("packageManager", "")).split("@")[0]
                    if pm in LOCKS.values():
                        managers.add(pm)
                    item[f]["workspaces"] = bool(data.get("workspaces"))
                    deps = set(data.get("dependencies", {})) | set(data.get("devDependencies", {}))
                    item["framework_hints"] = sorted(deps & {"vite", "vue", "react", "next", "nuxt",
                                                            "express", "@nestjs/core", "@angular/core"})
            except (ValueError, TypeError, AttributeError, OSError):
                warnings.append(f"{rel}/{f}: inspect manifest manually")
        if managers:
            item["managers"] = sorted(managers)
        if len(managers) > 1:
            warnings.append(f"{rel}: inconsistent package manager evidence")
        results.append(item)
    return {"directories": results, "warnings": warnings}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error("Expected a directory")
    print(json.dumps(inspect(args.root.resolve()), ensure_ascii=False, indent=2))
