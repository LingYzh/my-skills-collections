"""Read-only verification of a known static HTML entry and its own JS/CSS, no browser.
Never discover additional sites from HTML. Compare against a verified, immutable local root.
"""
import argparse
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import sys
import time
from urllib.parse import urljoin, urlsplit

LIMIT = 16 * 1024 * 1024
MIME = {'html': {'text/html'}, 'css': {'text/css'},
        'js': {'text/javascript', 'application/javascript', 'application/x-javascript'}}


class VerificationError(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise VerificationError(reason)


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.base = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == 'base' and 'href' in props and self.base is None:
            self.base = props['href'] or ''
        if tag == 'script' and 'src' in props:
            self.links.append(('js', props['src']))
        if tag == 'link':
            rel = (props.get('rel') or '').lower().split()
            if 'stylesheet' in rel:
                self.links.append(('css', props.get('href')))
            elif 'modulepreload' in rel:
                self.links.append(('js', props.get('href')))


def path_ok(path):
    return (bool(re.fullmatch(r'/[a-zA-Z0-9_./@~-]*', path)) and '//' not in path and
            not any(part in ('.', '..') for part in path.split('/')))


def parse(url):
    require(url and url.isascii() and not re.search(r'[\s\\?#]', url), '仅支持无查询串、无片段的明确 URL')
    u = urlsplit(url)
    require(u.scheme in ('https', 'http') and u.hostname and u.username is None and u.password is None
            and re.fullmatch(r'[a-zA-Z0-9.\-:]+', u.hostname) and path_ok(u.path or '/')
            and u.port != 0, '不支持此地址或路径')
    return u


def origin(u):
    return u.scheme, u.hostname, u.port or (443 if u.scheme == 'https' else 80)


def fetch(u, pin, kind, deadline):
    remaining = deadline - time.monotonic()
    require(remaining > 0, '检查超时')
    cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
    connection = cls(u.hostname, u.port, timeout=min(remaining, 15))
    if pin:
        # Override only the socket address. Host, certificate verification and SNI use the original name.
        connection._create_connection = lambda addr, *a, **k: socket.create_connection((pin, addr[1]), *a, **k)
    try:
        connection.request('GET', u.path or '/', headers={'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        require(response.status == 200, f'{kind} HTTP {response.status}，不会跟随跳转或自动补斜杠')
        mime = response.getheader('Content-Type', '').partition(';')[0].strip().lower()
        require(mime in MIME[kind], f'{kind} 响应类型错误，核对 SPA 回退和缓存')
        require(response.getheader('Content-Encoding', 'identity').lower() == 'identity', '响应经过额外编码')
        data = response.read(LIMIT+1)
        require(0 < len(data) <= LIMIT, '响应为空或超过 16 MiB')
        length = response.getheader('Content-Length')
        require(length is None or str(len(data)) == length.strip(), '响应长度不完整')
        require(time.monotonic() <= deadline, '检查超时')
        return data
    finally:
        connection.close()


def check(entry, root, *, prefix='/', pin=None, http=False, required=(), timeout=45):
    # URL fragments are client-side only. This checks the document, not client routing.
    entry = entry.partition('#')[0]
    start = parse(entry)
    require(http or start.scheme == 'https', '明文站点需要显式 --allow-http。不得发送任何凭据')
    require(path_ok(prefix) and prefix.endswith('/') and (start.path or '/').startswith(prefix),
            '入口不在已核实的部署前缀内')
    if pin:
        pin = str(ipaddress.ip_address(pin))
    real = root.resolve(strict=True)
    require(real.is_dir() and real != real.parent, '需要具体站点根目录')
    deadline = time.monotonic() + timeout
    proof = []

    def compare(u, relative, kind):
        path = real / relative
        require(path.resolve(strict=True) == path and path.is_file() and 0 < path.stat().st_size <= LIMIT,
                '本地文件无效、经过软链或超过 16 MiB')
        expected = path.read_bytes()
        actual = fetch(u, pin, kind, deadline)
        require(actual == expected, f'{kind} 与已核实的本地文件不一致')
        proof.append(dict(path=u.path or '/', type=kind, status=200, size=len(actual),
                          sha256=hashlib.sha256(actual).hexdigest()))
        return expected

    source = compare(start, 'index.html', 'html')
    html = References()
    html.feed(source.decode('utf-8-sig'))
    html.close()
    base = urljoin(entry, html.base) if html.base else entry
    require(origin(parse(base)) == origin(start), '跨域 base 需按项目单独验证，不发送请求')
    links = {}
    for kind, ref in html.links:
        require(ref and not re.search(r'[\s\\?#]', ref), '资源含动态参数或地址不明确，需按项目适配')
        u = parse(urljoin(base, ref))
        require(origin(u) == origin(start), '跨域引用需独立核定，未向外站请求')
        require(u.path.startswith(prefix), '资源实际 URL 超出部署前缀，核对构建 base 与反代路径')
        rel = u.path[len(prefix):]
        require(rel and rel.endswith(('.js', '.mjs') if kind == 'js' else '.css'), '引用类型与文件名不匹配')
        links[(kind, rel)] = u
    require(0 < len(links) <= 64, '未找到入口资源或资源过多，请使用项目探针')
    require(set(required) <= {k for k, _ in links}, '缺少项目指定的资源类型')
    for (kind, relative), url in links.items():
        compare(url, relative, kind)
    require(root.resolve(strict=True) == real, '核对期间站点版本发生变动')
    return proof


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('entry', help='用户实际访问的完整 URL，保留路径和尾斜杠')
    cli.add_argument('root', type=Path, help='已验收产物目录，含 index.html')
    cli.add_argument('--public-base', default='/', help='静态文件映射前缀，例如 /console/')
    cli.add_argument('--origin-ip', help='已核准的指定源站 IP，省略时走正常 DNS')
    cli.add_argument('--allow-http', action='store_true', help='仅供既有 HTTP 环境')
    cli.add_argument('--require', action='append', choices=['css', 'js'], default=[])
    args = cli.parse_args()
    try:
        proof = check(args.entry, args.root, prefix=args.public_base, pin=args.origin_ip,
                      http=args.allow_http, required=args.require)
    except VerificationError as exc:
        cli.exit(2, str(exc)+'\n')
    except (ValueError, OSError, RuntimeError, http.client.HTTPException):
        cli.exit(2, '无法核实入口、站点文件、TLS 或网络。请核对本地映射与授权目标。\n')
    print(json.dumps(dict(state='matched', route='origin' if args.origin_ip else 'dns', files=proof), indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
