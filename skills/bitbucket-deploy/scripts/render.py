"""Render an SFTP candidate, optionally with gated release routes in a new directory. Never edits the repository."""
import argparse
import json
import re
from pathlib import Path

assets = Path(__file__).resolve().parent.parent / "assets"
parser = argparse.ArgumentParser()
parser.add_argument("stack", choices=["web", "java", "php"])
parser.add_argument("environment", help="Exact Bitbucket environment name")
parser.add_argument("output", type=Path, help="New scratch directory")
parser.add_argument("--id", help="Short identifier for the environment in server reports")
parser.add_argument("--pnpm-version", help="Pinned x.y.z for a web project with pnpm-lock.yaml")
parser.add_argument("--release-scope", help="Opt in to release routes with a unique app-environment scope")
parser.add_argument("--repo", help="Exact workspace/repository for release mode")
parser.add_argument("--branch", help="Exact release branch")
args = parser.parse_args()
scope = args.release_scope
if any(v is not None for v in (scope, args.repo, args.branch)):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,45}", scope or ""):
        parser.error("Supply --release-scope with a lowercase application and environment ID")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*", args.repo or ""):
        parser.error("Supply --repo workspace/repository")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]*", args.branch or "") or any(
        v in args.branch for v in ("..", "//", "/.")) or args.branch.endswith(("/", ".", ".lock")):
        parser.error("Supply --branch with one literal branch")
if args.pnpm_version is not None and (
    args.stack != "web" or not re.fullmatch(r"[1-9][0-9]*\.[0-9]+\.[0-9]+", args.pnpm_version)
):
    parser.error("--pnpm-version requires web and a pinned x.y.z version")
name = args.environment
slug = args.id or name.lower()
if not re.fullmatch("[a-z][a-z0-9_-]{0,47}", slug):
    parser.error("Supply --id using a letter followed by lowercase letters, digits, _ or -")
if not name.strip() or name != name.strip() or not name.isprintable() or "$" in name:
    parser.error("Invalid environment name")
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

if scope:
    def expand(template):
        text = (assets / "release" / template).read_text(encoding="utf-8")
        return (text.replace("@SCOPE@", scope).replace("@STACK@", args.stack).replace("@ID@", slug)
                .replace("@BRANCH@", json.dumps(args.branch)).replace("@ENV@", json.dumps(name, ensure_ascii=False)))

    files["bitbucket-pipelines.yml"] = files["bitbucket-pipelines.yml"].rstrip() + "\n" + expand("release.yml.in")
    files[f"ci/release-{scope}.sh"] = expand("release.sh.in")
    binding = dict(repository=args.repo, branch=args.branch, scope=scope)
    policy = json.loads(files["server/upload-policy.json"])
    files["server/upload-policy.json"] = json.dumps({**policy, **binding}, indent=4) + "\n"
    # Only exclude known non-inputs after reviewing the project's actual build.
    files[f"ci/{scope}.json"] = json.dumps(dict(**binding, changes={"inputs": "all", "skip": []}), indent=4) + "\n"
    for extra in ("server/authorize_release.py", "ci/change-gate.mjs", "ci/pnpm-inputs.mjs"):
        files[extra] = (assets / extra).read_text(encoding="utf-8")

args.output.mkdir(parents=True, exist_ok=False)
for path, text in files.items():
    target = args.output / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    print(target)
