"""只传输生成器产生的公开选集；隔离回环协议。"""
import base64
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

FIXED = ('manifest.json', 'lib/db/confirmed.json', 'styles/workbench-article.css',
         'public/llms.txt', 'public/rss/feed.xml', 'public/rss/atom.xml', 'public/rss/feed.json')


def filenames(manifest):
    if manifest.get('scope') != 'isolated-publication' or not re.fullmatch('[0-9a-f]{64}', manifest['releaseId']):
        raise ValueError('非公开选集')
    names = list(FIXED)
    for media in manifest['media']:
        if not re.fullmatch(r'/media/[0-9a-f]{64}\.(png|jpe?g|webp|gif)', media['name']):
            raise ValueError('媒体路径无效')
        names.append('public'+media['name'])
    return names


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(receiver_url, route, token, payload=None, *, timeout=240):
    target = urlsplit(receiver_url)
    if target.scheme != 'http' or target.hostname != '127.0.0.1' or target.username or target.password or target.path not in ('', '/') or target.query or target.fragment:
        raise ValueError('需要隔离接收器回环地址')
    headers = {'Authorization': 'Bearer '+token, 'Content-Type': 'application/json'}
    req = Request(receiver_url.rstrip('/')+route, data=json.dumps(payload).encode() if payload else None, headers=headers)
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as response:
        return json.load(response)


def status(receiver_url, token, *, timeout=240):
    return request(receiver_url, '/sync/status', token, timeout=timeout)


def send_release(bundle_path, receiver_url, token, expected_previous=None, generation=None):
    root = Path(bundle_path).resolve()
    manifest = json.loads((root/'manifest.json').read_bytes())
    if manifest['releaseId'] != root.name:
        raise ValueError('目录与选集版本不一致')
    files = {}
    for name in filenames(manifest):
        p = root/name
        if p.resolve() != p or not p.is_file():
            raise ValueError('发布文件无效')
        data = p.read_bytes()
        files[name] = dict(sha256=hashlib.sha256(data).hexdigest(), data=base64.b64encode(data).decode())
    return request(receiver_url, '/sync/release', token, dict(files=files, releaseId=root.name,
                   expectedPrevious=expected_previous, generation=generation))
