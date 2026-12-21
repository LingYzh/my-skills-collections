"""Resolve a collection release version without reusing a tag from another commit."""
from pathlib import Path
import re
import subprocess
import sys


TAG = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
EXPLICIT = re.compile(TAG.pattern + r'(?:[.-][0-9A-Za-z][0-9A-Za-z.-]*)?')


def resolve(floor, tags, current, requested=''):
    if requested:
        if not EXPLICIT.fullmatch(requested) or '..' in requested or requested.endswith('.'):
            raise ValueError('Invalid explicit version tag')
        if requested in tags and requested not in current:
            raise ValueError('Tag belongs to another commit')
        return requested

    def version(tag):
        return tuple(map(int, TAG.fullmatch(tag).groups()))

    if not TAG.fullmatch(floor):
        raise ValueError('Expected vMAJOR.MINOR.PATCH in .release-version')
    here = [tag for tag in current if TAG.fullmatch(tag)]
    if here:
        return max(here, key=version)
    latest = max((version(t) for t in tags if TAG.fullmatch(t)), default=None)
    if latest is None or version(floor) > latest:
        return floor
    major, minor, patch = latest
    return f'v{major}.{minor}.{patch + 1}'


if __name__ == '__main__':
    def git(*args):
        return subprocess.check_output(['git', *args], encoding='utf-8').splitlines()

    print(resolve(Path('.release-version').read_text().strip(), git('tag', '--list', 'v*'),
                  git('tag', '--points-at', 'HEAD'), *sys.argv[1:]))
