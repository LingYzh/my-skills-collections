"""Plan or perform selected, noninteractive Bitbucket Cloud GETs. Python 3.10+.
No writes to Bitbucket. Never copy tokens into an argument, a file, the checklist or a log.
"""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import UUID

API = 'https://api.bitbucket.org/2.0/repositories/'
REPO = 'read:repository:bitbucket'
PIPE = 'read:pipeline:bitbucket'
LIMIT = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def authorization(env):
    bearer = env.get('BB_READ_BEARER', '')
    email = env.get('BB_READ_EMAIL', '')
    token = env.get('BB_READ_API_TOKEN', '')
    if not all(s.isascii() and s.isprintable() and ' ' not in s for s in (bearer, email, token)):
        raise ValueError
    if bearer and not (email or token):
        return 'Bearer ' + bearer
    if email and token and not bearer and '@' in email and ':' not in email:
        return 'Basic ' + base64.b64encode(f'{email}:{token}'.encode()).decode()
    raise ValueError


def key_info(value):
    if isinstance(value, dict):
        value = value.get('key') or value.get('public_key')
    if not isinstance(value, str) or len(value) > 16384 or any(c in value.strip() for c in '\r\n'):
        raise ValueError
    fields = value.strip().split()
    if not fields:
        raise ValueError
    encoded = fields[1] if len(fields) > 1 else fields[0]
    blob = base64.b64decode(encoded, validate=True)
    size = int.from_bytes(blob[:4], 'big')
    alg = blob[4:4+size].decode('ascii')
    if not re.fullmatch('ssh-(?:rsa|ed25519)|ecdsa-sha2-nistp(?:256|384|521)', alg):
        raise ValueError
    if len(blob) <= 4 + size or (len(fields) > 1 and alg != fields[0]):
        raise ValueError
    fp = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
    return {'algorithm': alg, 'fingerprint': 'SHA256:' + fp}, alg + ' ' + encoded


def operations(args):
    repo = args.repo.split('/')
    if len(repo) != 2 or not all(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*', x) for x in repo):
        raise ValueError
    if args.branch:
        b = args.branch
        if not re.fullmatch(r'[\w+./-]+', b) or any(x in ('', '.', '..') for x in b.split('/')):
            raise ValueError
        yield 'branch', '/refs/branches/' + quote(b, safe=''), 'name,target.hash', REPO
    if args.ssh:
        yield 'key', '/pipelines_config/ssh/key_pair', 'public_key', PIPE
        yield 'hosts', '/pipelines_config/ssh/known_hosts', 'values.hostname,values.public_key,next,size', PIPE
    fields = 'values.key,values.secured,next,size'
    if args.repo_variables:
        yield 'repository_variables', '/pipelines_config/variables', fields, PIPE
    if args.environment:
        uid = quote('{' + str(UUID(args.environment)) + '}', safe='')
        yield 'environment_variables', '/deployments_config/environments/' + uid + '/variables', fields, PIPE


def get(opener, auth, url):
    req = Request(url, headers={'Accept': 'application/json', 'Authorization': auth}, method='GET')
    with opener.open(req, timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError
        body = response.read(LIMIT+1)
        if len(body) > LIMIT:
            raise ValueError
        data = json.loads(body)
        if not isinstance(data, dict) or 'error' in data:
            raise ValueError
        return data


def read(op, args, opener, auth):
    name, suffix, fields, _ = op
    base = API + args.repo + suffix
    listing = name not in ('key', 'branch')
    params = {'fields':fields}
    if listing:
        params['pagelen'] = 50
    output = []
    count = None
    for page in range(1, 21):
        if page > 1:
            params['page'] = page
        data = get(opener, auth, base + '?' + urlencode(params))
        if name == 'branch':
            sha = data['target']['hash']
            if data['name'] != args.branch or not re.fullmatch('[0-9a-f]{40}', sha):
                raise ValueError
            return {'sha': sha}, None
        if name == 'key':
            return key_info(data['public_key'])
        if not isinstance(data['values'], list) or (data.get('next') and not data['values']):
            raise ValueError
        if 'size' in data:
            if type(data['size']) is not int or count not in (None, data['size']):
                raise ValueError
            count = data['size']
        for row in data['values']:
            if name == 'hosts':
                if not re.fullmatch(r'[\w.\[\]:-]{1,300}', row['hostname'], re.ASCII):
                    raise ValueError
                info, _ = key_info(row['public_key'])
                output.append({'host': row['hostname'], **info})
            else:
                if not re.fullmatch('[a-zA-Z_][a-zA-Z0-9_]{0,254}', row['key']) or type(row['secured']) is not bool:
                    raise ValueError
                output.append({'key': row['key'], 'secured': row['secured']})
        if data.get('next') is None:
            if count is not None and len(output) != count:
                raise ValueError
            return {'count': len(output), 'items': output}, None
        # Only reconstruct consecutive pages at the fixed endpoint. Never follow returned URLs.
        link, expected = urlsplit(data['next']), urlsplit(base)
        if ((link.scheme, link.netloc, link.path) != (expected.scheme, expected.netloc, expected.path)
                or parse_qs(link.query).get('page') != [str(page+1)]):
            raise ValueError
    raise ValueError


def collect(args, ops, env, opener):
    auth = authorization(env)
    report, public = {}, None
    for op in ops:
        name = op[0]
        try:
            info, key = read(op, args, opener, auth)
            report[name] = {'status': 'read', **info}
            if name == 'key':
                public = key
        except HTTPError as exc:
            report[name] = {'status': 'unknown', 'http': exc.code}
            exc.close()
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError, RecursionError, http.client.HTTPException):
            report[name] = {'status': 'unknown', 'reason': '连接、格式或分页未核实'}
    return report, public


def save_public(path, public):
    # An optional local public key handoff, never a key replacement.
    path = path.absolute()
    parent = path.parent.resolve(strict=True)
    if path.suffix != '.pub' or any((p/'.git').exists() for p in (parent, *parent.parents)):
        raise ValueError
    with (parent/path.name).open('x', encoding='ascii', newline='\n') as file:
        file.write(public + '\n')


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument('repo', help='workspace/repo')
    cli.add_argument('--branch', help='目标分支全名')
    cli.add_argument('--ssh', action='store_true', help='仅查询托管公钥指纹和 Known hosts')
    cli.add_argument('--environment', help='从 Deployments 核实后的环境 UUID，仅读变量名和受保护状态')
    cli.add_argument('--repo-variables', action='store_true')
    cli.add_argument('--fetch', action='store_true', help='明确执行只读请求，省略时只打印计划')
    cli.add_argument('--public-key-file', type=Path, help='有本地写入授权后，另存无注释的仓库公钥到仓库外新 .pub 文件')
    args = cli.parse_args()
    try:
        ops = list(operations(args))
        if not ops or (args.public_key_file and not (args.ssh and args.fetch)):
            raise ValueError
    except ValueError:
        cli.error('确认仓库、分支、环境 UUID 及所需查询。公钥另存需 --ssh --fetch。')
    summary = dict(repository=args.repo, branch=args.branch, environment=args.environment,
                   read_only=True, write_access='unverified',
                   operations=[dict(check=n, scope=s, method='GET', path=p) for n,p,_,s in ops])
    if not args.fetch:
        print(json.dumps(dict(summary, state='plan_only'), ensure_ascii=False, indent=2))
        return 0
    try:
        results, public = collect(args, ops, os.environ, build_opener(NoRedirect()))
    except ValueError:
        cli.error('缺少独立只读认证或认证设置有冲突。请通过受信凭据管理器注入一组身份，不要粘贴令牌。')
    ok = all(r['status'] == 'read' for r in results.values())
    if args.public_key_file and ok:
        try:
            save_public(args.public_key_file, public)
        except (ValueError, OSError, RuntimeError):
            cli.error('公钥另存失败。仅允许仓库外已有目录中的新 .pub 文件，禁止覆盖。')
    print(json.dumps(dict(summary, state='read' if ok else 'incomplete', results=results),
                     ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    sys.exit(main())
