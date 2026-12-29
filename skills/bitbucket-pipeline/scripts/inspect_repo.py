"""Read project evidence without running repository code or printing script bodies."""
import argparse
import json
import re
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


def npm_lock_warning(filename, manifest):
    """Report structural inconsistencies without resolving packages or executing npm."""
    try:
        if filename.stat().st_size > 16 * 1024 * 1024:
            return "待核实锁文件，超过只读快速检查大小"
        lock = json.loads(filename.read_text(encoding="utf-8-sig"))
        if not isinstance(lock, dict):
            return "待核实锁文件格式"
        version = lock.get("lockfileVersion")
        if version == 1:
            if (manifest.get("dependencies") or manifest.get("devDependencies")) and not lock.get("dependencies"):
                return "待核实旧版锁文件，未找到依赖记录"
            return None
        if version not in (2, 3):
            return "待核实锁文件版本"
        packages = lock.get("packages")
        if not isinstance(packages, dict) or not isinstance(packages.get(""), dict):
            return "待核实锁文件，缺少根包记录"
        groups = ("dependencies", "devDependencies", "optionalDependencies")
        if any((manifest.get(g) or {}) != (packages[""].get(g) or {}) for g in groups):
            return "待核实锁文件，根包依赖与项目声明不匹配"
        if len(packages) == 1 and (manifest.get("dependencies") or manifest.get("devDependencies")):
            return "待核实锁文件，根包声明依赖但无安装记录"
    except (ValueError, OSError, RecursionError):
        return "待核实锁文件，无法读取或解析"
    return None


def build_hints(base, names, scripts):
    """Only expose Vite mode/evidence names. Never execute scripts or emit .env values."""
    hints = []
    if not isinstance(scripts, dict):
        return hints
    for label, body in sorted(scripts.items()):
        if not isinstance(body, str) or not re.search(r'(?:^|[\s/])vite\s+build(?:\s|$)', body):
            continue
        matches = re.findall(r'(?:^|\s)--mode(?:\s+|=)(?:"([^"]+)"|\'([^\']+)\'|([^\s;&|]+))', body)
        mode = next((x for x in matches[0] if x), '') if len(matches) == 1 else ''
        if not matches and '--mode' not in body and not re.search(r'(?:^|\s)-m(?:\s|=)', body):
            mode = 'production'
        if not re.fullmatch(r'[a-zA-Z0-9_-][\w.-]*', mode) or '..' in mode:
            hints.append(dict(script=label, mode=None, verify='人工核对构建模式和配置覆盖'))
            continue
        files = [n for n in ('.env', '.env.local', '.env.'+mode, '.env.'+mode+'.local') if n in names]
        evidence = []
        for file in files:
            src = base/file
            if src.stat().st_size > 256*1024:
                continue
            text = src.read_text(encoding='utf-8-sig', errors='replace')
            for key in re.findall(r'(?m)^\s*(?:export\s+)?(VITE_[A-Za-z0-9_]+)\s*=', text):
                if re.search('(?:_API|_BASE|_URL|_ORIGIN|_PATH)(?:_|$)', key):
                    evidence.append(dict(file=file, key=key))
        hints.append(dict(script=label, mode=mode, env_files=files, endpoint_keys=evidence,
                          config=sorted(n for n in names if n.startswith('vite.config.')),
                          verify='候选，不代表运行结果。核实命令、环境覆盖、base、路由、API 与产物'))
    return hints


def inspect(root):
    results, warnings, tests = [], [], []
    for path, dirs, files in os.walk(root, onerror=lambda e: warnings.append(str(e))):
        base = Path(path)
        dirs[:] = sorted(d for d in dirs if d not in IGNORE and not linked(base / d)
                         and not os.path.ismount(base / d))
        names = {f for f in files if not linked(base / f) and (base / f).is_file()}
        for name in sorted(names):
            item = (base / name).relative_to(root).as_posix()
            if re.search(r'\.(?:test|spec)\.[cm]?[jt]sx?$', name) or name.endswith('_test.go') or (
                    name.startswith('test_') and name.endswith('.py')) or name.endswith(('Test.java','Test.kt','Test.php')):
                tests.append(item)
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
                    hints = build_hints(base, names, data.get("scripts"))
                    if hints:
                        item["vite_builds"] = hints
                    item[f]["workspaces"] = bool(data.get("workspaces"))
                    for lock in ("npm-shrinkwrap.json", "package-lock.json"):
                        if lock in found:
                            warning = npm_lock_warning(base / lock, data)
                            if warning:
                                warnings.append(f"{rel}/{lock}: {warning}")
                            break
                    deps = set(data.get("dependencies", {})) | set(data.get("devDependencies", {}))
                    item["framework_hints"] = sorted(deps & {"vite", "vue", "react", "next", "nuxt",
                                                            "express", "@nestjs/core", "@angular/core"})
            except (ValueError, TypeError, AttributeError, OSError, RecursionError):
                warnings.append(f"{rel}/{f}: inspect manifest manually")
        if managers:
            item["managers"] = sorted(managers)
        if len(managers) > 1:
            warnings.append(f"{rel}: inconsistent package manager evidence")
        results.append(item)
    return {"directories": results, "warnings": warnings,
            "test_candidates": {"count": len(tests), "examples": tests[:30],
                                "verify": "核对真实测试框架与匹配范围。优先项目的单测脚本，避免在 YAML 枚举文件。"}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error("Expected a directory")
    print(json.dumps(inspect(args.root.resolve()), ensure_ascii=False, indent=2))
