"""Opt-in Linux adapter for an existing static root/current -> releases/<id> layout.
No listener, sudo, shell commands or direct writes to the currently served version.
Use a dedicated non-root account with exclusive control over root and releases.
A project must supply its own payload validator and HTTP/asset health probe."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile
import tempfile

from release_state import need, sync_dir, checked_slot, number


def directory(path):
    st = path.lstat()
    need(stat.S_ISDIR(st.st_mode) and path.resolve(strict=True) == path and
         st.st_uid == os.geteuid() and not st.st_mode & 0o022)
    return path


def hash_file(path):
    st = path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.geteuid()
         and not st.st_mode & 0o022, 'ARTIFACT_MISMATCH')
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.digest()


def tree(path):
    directory(path)
    h = hashlib.sha256()
    for entry in sorted(path.rglob('*')):
        if stat.S_ISDIR(entry.lstat().st_mode):
            directory(entry)
            continue
        h.update(entry.relative_to(path).as_posix().encode() + b'\0')
        h.update(hash_file(entry))
    need((path/'index.html').stat().st_size > 0, 'ARTIFACT_MISMATCH')
    return h.hexdigest()


class StaticSite:
    def __init__(self, root, validate_payload, probe):
        need(os.name == 'posix' and callable(validate_payload) and callable(probe))
        self.root = directory(Path(root))
        self.releases = directory(self.root/'releases')
        self.current = self.root/'current'
        need(self.current.is_symlink())
        self.validate_payload, self.probe = validate_payload, probe

    def live(self):
        directory(self.root)
        directory(self.releases)
        need(self.current.is_symlink())
        target = self.current.resolve(strict=True)
        need(target.parent == self.releases)
        return checked_slot((target.name, tree(target)))

    def available(self, pair):
        key, digest = checked_slot(pair)
        try:
            return tree(self.releases/key) == digest
        except FileNotFoundError:
            # An earlier retention pass may already have discarded this immutable version.
            return False

    def healthy(self, pair):
        key, _ = checked_slot(pair)
        return self.live() == pair and self.probe(self.releases/key) is True and self.live() == pair

    def prepare(self, n, archive, expected):
        need(type(n) is int and number(str(n)))
        need(0 < archive.lstat().st_size <= 64 * 1024 * 1024 and
             hash_file(archive).hex() == expected, 'ARTIFACT_MISMATCH')
        key = 'build-' + str(n)
        target = directory(self.releases)/key
        need(not os.path.lexists(target), 'ARTIFACT_MISMATCH')
        with tempfile.TemporaryDirectory(dir=self.releases, prefix='.checking-') as tmp:
            out = Path(tmp)/'payload'
            out.mkdir(mode=0o700)
            total = 0
            with tarfile.open(archive, mode='r|gz') as src:
                for count, member in enumerate(src, 1):
                    path = PurePosixPath(member.name)
                    need(count <= 10000 and not path.is_absolute() and (member.isdir() or member.isfile())
                         and (member.isdir() or bool(path.parts)) and not member.issparse()
                         and all(not p.startswith('.') and '\\' not in p and p.isprintable() for p in path.parts),
                         'ARTIFACT_MISMATCH')
                    total += member.size
                    need(0 <= member.size and total <= 256 * 1024 * 1024, 'ARTIFACT_MISMATCH')
                    dest = out.joinpath(*path.parts)
                    if member.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    need(not re.search(r'(?i)(\.pem|\.key|\.php\d*|\.phtml|\.cgi|^auth\.json)$', path.name),
                         'ARTIFACT_MISMATCH')
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with src.extractfile(member) as source, dest.open('xb') as f:
                        shutil.copyfileobj(source, f, 1024 * 1024)
                        need(f.tell() == member.size, 'ARTIFACT_MISMATCH')
                        os.fchmod(f.fileno(), 0o644)
                        f.flush()
                        os.fsync(f.fileno())
            need(self.validate_payload(out) is True, 'ARTIFACT_MISMATCH')
            digest = tree(out)
            for d in [p for p in out.rglob('*') if p.is_dir()] + [out]:
                directory(d)
                d.chmod(0o755)
                sync_dir(d)
            need(not os.path.lexists(target))
            out.rename(target)
            sync_dir(self.releases)
        return key, digest

    def switch(self, pair):
        key, _ = checked_slot(pair)
        need(self.available(pair) and self.current.is_symlink())
        with tempfile.TemporaryDirectory(dir=self.root, prefix='.switch-') as tmp:
            link = Path(tmp)/'next'
            link.symlink_to(self.releases/key, target_is_directory=True)
            os.replace(link, self.current)
            sync_dir(self.root)
        need(self.live() == pair, 'RECOVERY_PENDING')

    def discard(self, pair):
        # Called only by the verified retention plan under the target lock.
        key, _ = checked_slot(pair)
        need(bool(re.fullmatch(r'build-[1-9][0-9]{0,15}', key)) and self.live()[0] != key and
             self.available(pair) and shutil.rmtree.avoids_symlink_attacks)
        shutil.rmtree(directory(self.releases/key))
        sync_dir(self.releases)
