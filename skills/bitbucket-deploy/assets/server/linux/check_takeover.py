"""Compare a trusted server draft with a local installation, or exercise Linux directory exchange in scratch.
Does not install, change services, or operate on live paths. Run from the approved draft copy.
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def regular(parent, name):
    path = parent/name
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 4*1024*1024,
            f'缺少或无法核实 {name}')
    return path.read_bytes()


def compare(source, installed):
    source, installed = source.resolve(strict=True), installed.resolve(strict=True)
    require(not source.samefile(installed), '请分开提供已审核的草稿和已安装目录')
    policy = json.loads(regular(source, 'upload-policy.json'))
    require(policy['protocol'] == 2 and len(policy['commands']) == 1, '只适用于完整协议 2 草稿')
    core = ['upload-policy.json', 'verify_upload.py', 'authorize_release.py', 'receive_once.py', 'release_state.py']
    if policy['commands'][0].endswith(' web'):
        core.append('static_site.py')
    verified = {}
    for name in core:
        expected = regular(source, name)
        actual = regular(installed, name)
        require(not (source/name).samefile(installed/name), '草稿和安装文件指向相同对象 ' + name)
        require(expected == actual, '安装内容与已审核草稿不同 ' + name)
        verified[name] = hashlib.sha256(actual).hexdigest()
    return dict(check='core_bytes_only', verified=verified, service_state='unverified')


def exercise(scratch):
    require(sys.platform.startswith('linux'), '仅支持 Linux。请在目标文件系统的独立临时区演练')
    require(scratch.is_absolute() and scratch.resolve(strict=True) == scratch and scratch.parent != scratch,
            '请给出已有的、无软链的独立测试区绝对路径')
    mode = scratch.stat()
    require(stat.S_ISDIR(mode.st_mode) and mode.st_uid == os.geteuid() and mode.st_mode & 0o077 == 0,
            '使用当前演练账号拥有且权限为 0700 的隔离目录')
    libc = ctypes.CDLL(None, use_errno=True)
    require(hasattr(libc, 'renameat2'), '运行库未提供 renameat2，须单独验证项目适配器或改用已授权的其他切换方案')
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    with tempfile.TemporaryDirectory(dir=scratch, prefix='bb-exchange-') as tmp:
        root = Path(tmp)
        entry, saved = root/'entry', root/'baseline'
        entry.mkdir()
        (entry/'version').write_bytes(b'prior')
        inode = entry.stat().st_ino
        saved.symlink_to(saved.name, target_is_directory=True)

        def swap():
            require(rename(-100, os.fsencode(entry), -100, os.fsencode(saved), 2) == 0,
                    '隔离交换失败，禁止将两次普通改名当作等价替代')
        swap()
        require(entry.is_symlink() and not saved.is_symlink() and saved.stat().st_ino == inode and
                (entry/'version').read_bytes() == b'prior', '接管后无法读取原目录')
        swap()
        require(not entry.is_symlink() and entry.stat().st_ino == inode and
                (entry/'version').read_bytes() == b'prior', '回退后目录身份变化')
    return dict(check='scratch_exchange_and_reverse', device=mode.st_dev, live_switch=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--installed', type=Path, help='已安装的核心程序目录，仅读取并逐文件比较')
    actions.add_argument('--exercise-at', type=Path, help='仅在已授权的独立临时区创建样本、交换与复原')
    args = parser.parse_args()
    try:
        result = (compare(Path(__file__).resolve().parents[1], args.installed) if args.installed
                  else exercise(args.exercise_at))
    except (OSError, RuntimeError, UnicodeError, KeyError, TypeError, AttributeError, IndexError, json.JSONDecodeError):
        parser.exit(2, '无法核对路径、权限、草稿或运行库。停止接管。\n')
    except ValueError as exc:
        parser.exit(2, str(exc)+'\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
