"""Restore the private PM-DOS R12 snapshot. Existing files are never overwritten."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from zipfile import ZipFile, BadZipFile

INDEX = Path(__file__).resolve().with_name('PM020-R12-index.json')
INDEX_SHA256 = '69df97758d3812186f4e4333f42443294144be0c0393af760e43b0e49c168afb'
REPO = '11sj817/PlanarMag-Design-OS'
TAG = 'data-pm020-r12-20261229-01a2c024'
RELEASE = 502423788
API = 'https://api.github.com/repos/' + REPO + '/releases/'
EXPERIMENT = 'artifacts/experiments/PM020-20261229-01a2c024'


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_index():
    raw = INDEX.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == INDEX_SHA256, '归档清单 SHA-256 不符')
    data = json.loads(raw)
    check(data['tag'] == TAG and data['repo'] == REPO, '归档标识不符')
    return data


def long_path(path):
    resolved = str(path.resolve())
    if os.name != 'nt' or resolved.startswith('\\\\?\\'):
        return Path(resolved)
    if resolved.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + resolved[2:])
    return Path('\\\\?\\' + resolved)


def checked_path(root, name):
    path = PurePosixPath(name)
    check(not path.is_absolute() and '..' not in path.parts and ':' not in name and '\\' not in name, '路径不合法')
    target = root
    for part in path.parts:
        target = target / part
        check(not target.is_symlink() and not target.is_junction(), '路径包含链接 ' + name)
    check(target.resolve().is_relative_to(root), '目标越界 ' + name)
    return target


class GithubSource:
    """Use the Git credential helper for this repository, or use --from-dir offline."""
    def __init__(self):
        import requests
        self.requests = requests
        url = 'https://github.com/' + REPO + '.git'
        result = subprocess.run(['git', '-c', 'credential.interactive=never', 'credential', 'fill'],
                                input=('url=' + url + '\n\n').encode('ascii'),
                                capture_output=True, timeout=30,
                                env={**os.environ, 'GCM_INTERACTIVE':'never', 'GIT_TERMINAL_PROMPT':'0'})
        check(result.returncode == 0, '请先完成私有仓库的 Git 认证，或使用 --from-dir')
        auth = dict(row.split(b'=', 1) for row in result.stdout.splitlines() if b'=' in row)
        check(auth.get(b'protocol') == b'https' and auth.get(b'host') == b'github.com' and auth.get(b'password'), 'GitHub 认证不可用')
        self.api = requests.Session()
        self.api.headers['Authorization'] = 'Bearer ' + auth[b'password'].decode('ascii')
        self.api.headers['User-Agent'] = 'PM-DOS-R12-restore'
        with self.api.get(API + str(RELEASE), timeout=(15, 45), allow_redirects=False) as result:
            check(result.status_code == 200, 'GitHub 归档读取失败 HTTP ' + str(result.status_code))
            info = result.json()
        check(info['id'] == RELEASE and info['tag_name'] == TAG, 'GitHub 发布标识错误')
        with self.api.get(API + str(RELEASE) + '/assets?per_page=100', timeout=(15, 45), allow_redirects=False) as result:
            check(result.status_code == 200, '附件列表读取失败 HTTP ' + str(result.status_code))
            self.assets = {asset['name']: asset for asset in result.json()}

    @contextmanager
    def open(self, name, meta):
        item = self.assets[name]
        check(item['state'] == 'uploaded' and item['size'] == meta['size'], '附件状态错误 ' + name)
        endpoint = API + 'assets/' + str(int(item['id']))
        response = self.api.get(endpoint, headers={'Accept':'application/octet-stream'},
                                stream=True, timeout=(20, 120), allow_redirects=False)
        if response.status_code == 302:
            location = response.headers['location']
            response.close()
            parts = urlsplit(location)
            allowed = {'release-assets.githubusercontent.com', 'objects.githubusercontent.com', 'github-releases.githubusercontent.com'}
            check(parts.scheme == 'https' and parts.hostname in allowed, '下载主机不匹配')
            response = self.requests.get(location, stream=True, timeout=(20, 120), allow_redirects=False)
        with tempfile.TemporaryFile() as stream:
            with response:
                check(response.status_code == 200, '下载失败 HTTP ' + str(response.status_code))
                for block in response.iter_content(1024 * 1024):
                    check(stream.tell() + len(block) <= meta['size'], '附件超出清单大小')
                    stream.write(block)
            stream.seek(0)
            check(hashlib.file_digest(stream,'sha256').hexdigest() == meta['sha256'], '附件 SHA-256 不符 ' + name)
            stream.seek(0)
            yield stream


class FolderSource:
    def __init__(self, directory):
        self.root = long_path(directory)

    @contextmanager
    def open(self, name, meta):
        with checked_path(self.root, name).open('rb') as stream:
            check(hashlib.file_digest(stream, 'sha256').hexdigest() == meta['sha256'], '本地附件 SHA-256 不符 ' + name)
            stream.seek(0)
            yield stream


@contextmanager
def lock_existing_project(root):
    path = checked_path(root, EXPERIMENT + '/.writer')
    if not path.exists():
        yield
        return
    with path.open('r+b') as handle:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def extract(zipped, name, target, meta):
    entry = zipped.getinfo(name)
    check(entry.file_size == meta['size'], '文件长度不符 ' + name)
    target.parent.mkdir(exist_ok=True, parents=True)
    dest = tempfile.NamedTemporaryFile(dir=target.parent, prefix='pm-', suffix='.part', delete=False)
    temp = Path(dest.name)
    try:
        with dest, zipped.open(entry) as src:
            shutil.copyfileobj(src, dest, 1024 * 1024)
        check(digest(temp) == meta['sha256'], '成员 SHA-256 不符 ' + name)
        if os.name == 'nt':
            temp.rename(target)
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def restore(args, root, scope, data):
    missing = defaultdict(list)
    for name, meta in scope.items():
        path = checked_path(root, name)
        if path.exists():
            check(path.is_file() and digest(path) == meta['sha256'], '发现本地差异，已保留 ' + name)
        else:
            missing[meta['asset']].append(name)
    absent = sum(map(len, missing.values()))
    required = sum(scope[f]['size'] for items in missing.values() for f in items)
    print(json.dumps({'selected':len(scope),'existing':len(scope)-absent,'missing':absent,
                      'required_bytes':required,'packages':len(missing)}, ensure_ascii=False), flush=True)
    if args.check or not missing:
        return int(bool(missing))
    root.mkdir(parents=True, exist_ok=True)
    check(shutil.disk_usage(root).free > required + 512*1024**2, '恢复空间不足')
    source = GithubSource() if args.github else FolderSource(args.from_dir)
    for asset, names in sorted(missing.items()):
        print('恢复', asset, len(names), flush=True)
        with source.open(asset, data['assets'][asset]) as stream, ZipFile(stream) as zipped:
            for name in names:
                extract(zipped, name, checked_path(root, name), scope[name])
    for name, meta in scope.items():
        check(digest(checked_path(root, name)) == meta['sha256'], '落盘复核失败 ' + name)
    print(json.dumps({'verified': len(scope), 'restored':absent, 'restored_bytes':required}))
    return 0


def main():
    p = argparse.ArgumentParser(description='恢复 PM-DOS V0.2.0 R12，默认只补齐已归档的历史结果。已有文件逐项校验。')
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--github', action='store_true', help='使用 Git 凭据和 requests 逐包下载')
    mode.add_argument('--from-dir', type=Path, help='从已下载 ZIP 的文件夹恢复')
    mode.add_argument('--check', action='store_true', help='只读核对，缺文件退出 1')
    select = p.add_mutually_exclusive_group()
    select.add_argument('--all', action='store_true', help='完整 R12 快照，建议指定独立空目录')
    select.add_argument('--case', help='只恢复指定算例，例如 bare.axial.0.fine')
    p.add_argument('--to', type=Path, default=Path.cwd(), help='目标工程根目录，默认当前目录')
    args = p.parse_args()
    root = long_path(args.to)
    data = read_index()
    if not args.all:
        check((root/EXPERIMENT/'preregistered.json').is_file(), '请从 PM-DOS 工程根目录运行，或使用 --all --to 新目录')
    scope = {name: meta for name, meta in data['files'].items() if args.all or meta['offload']}
    if args.case:
        scope = {name:meta for name,meta in scope.items() if name.startswith(EXPERIMENT+'/runs/'+args.case+'/')}
    check(scope, '指定算例没有历史归档')
    with lock_existing_project(root):
        return restore(args, root, scope, data)


if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, BadZipFile, ImportError, subprocess.SubprocessError) as exc:
        if type(exc).__module__.startswith('requests'):
            print('GitHub 网络错误', type(exc).__name__, '可用同一命令续传', file=sys.stderr)
        else:
            print(type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(2)
