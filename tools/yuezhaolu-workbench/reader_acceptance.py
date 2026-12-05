#!/usr/bin/env python3
"""使用既有 HEO 验收清单检查本机、备用站或正式官网，逐项输出只读回执。"""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
from ipaddress import IPv4Address
from http.client import HTTPSConnection
import socket
import json
from pathlib import Path
import re
import tarfile
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, build_opener
import xml.etree.ElementTree as ET

PRODUCTION = 'https://yuezhaolu.com'
MAX_RESPONSE = 16 * 1024 * 1024


def _origin(url):
    parts = urlsplit(url)
    if parts.username or parts.password or not parts.hostname:
        raise ValueError('验收地址不允许携带账号或密码')
    return parts.scheme.lower(), parts.hostname.lower(), parts.port or (443 if parts.scheme == 'https' else 80)


def standby_origin(host):
    host = host.lower()
    labels = host.split('.')
    if (len(host) > 253 or len(labels) < 2 or labels[-1].isdigit()
            or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                   for label in labels)):
        raise ValueError('备用入口请填写完整域名，例如 standby.example.org')
    if host in ('yuezhaolu.com', 'www.yuezhaolu.com'):
        raise ValueError('此域名是现有正式入口，请提供独立备用域名')
    return 'https://' + host


def route_url(origin, route):
    if not isinstance(route, str) or not route.startswith('/'):
        raise ValueError('验收清单仅接受站内绝对路径')
    decoded = unquote(route)
    if decoded.startswith('//') or '\\' in decoded or any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        raise ValueError('验收路径包含外域或无效字符')
    return origin + quote(route, safe='/%?=&#')


class SameOriginRedirect(HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, origin):
        self.origin = _origin(origin)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != self.origin:
            raise ValueError('已阻止跨域或更换协议的重定向')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class OriginAddressHandler(HTTPSHandler):
    def __init__(self, address):
        super().__init__()
        self.address = address

    def https_open(self, request):
        def connection(host, **kwargs):
            conn = HTTPSConnection(host, **kwargs)
            # 只替换 TCP 目的地，HTTPSConnection 仍用请求域名校验证书和发送 SNI。
            def connect_to_origin(destination, timeout, source_address):
                return socket.create_connection((self.address, destination[1]), timeout, source_address)
            conn._create_connection = connect_to_origin
            return conn
        return self.do_open(connection, request)


def fetcher(origin, address=None):
    def get(path):
        # 用直连避免系统代理将本机请求转发。正式 HTTPS 仍按系统信任链验证。
        client = build_opener(ProxyHandler({}), SameOriginRedirect(origin), *([OriginAddressHandler(address)] if address else []))
        try:
            reply = client.open(route_url(origin, path), timeout=20)
        except HTTPError as error:
            reply = error
        with reply:
            body = reply.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise ValueError('响应大小超出验收限制')
            return reply.code, body
    return get


def checklist(path):
    if path.name.endswith(('.tar.gz', '.tgz')):
        with tarfile.open(path, 'r:gz') as archive:
            member = archive.getmember('HEO/qa/验收清单.json')
            if not member.isfile() or member.size > MAX_RESPONSE:
                raise ValueError('归档验收清单无效')
            data = json.load(archive.extractfile(member))
    else:
        data = json.loads(path.read_text(encoding='utf-8'))
    if not re.fullmatch(r'[a-f0-9]{64}', data['releaseId']):
        raise ValueError('不识别此发布版本')
    works, order, sizes = (data[key] for key in ('works', 'homeOrder', 'pageSizes'))
    if (len(set(order)) != len(order) or not set(order) <= {work['workId'] for work in works}
            or not sizes or any(type(size) is not int or size < 0 for size in sizes) or sum(sizes) != len(order)):
        raise ValueError('验收清单中的作品与分页不一致')
    paths = [route for work in works for route in work['routes']]
    if len(paths) != len(set(paths)):
        raise ValueError('验收清单有重复文章地址')
    for route in paths + [work['canonical'] for work in works] + [item['name'] for item in data['media']] + [
        item['path'] for item in data['feeds'] + data.get('pageCases', [])
    ]:
        route_url(PRODUCTION, route)
    return data


def next_props(content):
    document = re.search(rb'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', content, re.S)
    if not document:
        raise ValueError('响应缺少 Next 页面数据')
    return json.loads(document[1])['props'].get('pageProps', {})


class RegistrationFooter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.footer_depth = 0
        self.href = None
        self.fragments = []

    def handle_starttag(self, tag, attributes):
        if tag == 'footer':
            self.footer_depth += 1
        if tag == 'a' and self.footer_depth:
            self.href = dict(attributes).get('href')

    def handle_endtag(self, tag):
        if tag == 'footer':
            self.footer_depth -= 1
        if tag == 'a':
            self.href = None

    def handle_data(self, content):
        if self.footer_depth and content.strip():
            self.fragments.append((content.strip(), self.href))


def audit(expected, fetch, *, workers):
    jobs = []

    def check(kind, path, validate, **context):
        jobs.append((kind, path, validate, context))

    def execute(job):
        kind, path, validate, context = job
        result = {'kind': kind, 'path': path, **context}
        try:
            status, body = fetch(path)
            result['status'] = status
            result['passed'] = bool(validate(status, body))
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as error:
            result.update(passed=False, error=str(error))
        return result

    def article_matches(status, html, item):
        if status != 200:
            return False
        post = next_props(html).get('post') or {}
        body = post.get('localHtml') or ''
        return (post.get('workId') == item['workId'] and post.get('title') == item['title']
                and sha256(body.encode()).hexdigest() == item['bodySha256']
                and body.count('class="article-original-statement"') == 1)

    for item in expected['works']:
        for route in item['routes']:
            check('正文', route, lambda status, body, item=item: article_matches(status, body, item), workId=item['workId'])
    for asset in expected['media']:
        check('媒体', asset['name'], lambda status, body, asset=asset: status == 200 and sha256(body).hexdigest() == asset['sha256'])

    def page_matches(status, body, case):
        if status != case['expectedStatus']:
            return False
        if case.get('expectedItemCount') is None:
            return True
        props = next_props(body)
        return len(props.get('posts', [])) == case['expectedItemCount'] and props.get('postCount') == case['expectedPostCount']

    for case in expected.get('pageCases', []):
        check('分页边界', case['path'], lambda status, body, case=case: page_matches(status, body, case), expectedStatus=case['expectedStatus'])

    if 'machineIndex' in expected:
        index = expected['machineIndex']
        def machine_matches(status, payload):
            if status != 200 or sha256(payload).hexdigest() != index['sha256']:
                return False
            section = payload.decode().split('## 当前公开文章与页面', 1)[-1]
            links = re.findall(r'\]\((https://[^)\s]+)\)$', section, re.M)
            return links == index['articleUrls']
        check('机器读取入口及规范文章顺序', '/llms.txt', machine_matches)

    if 'registration' in expected:
        registration = expected['registration']
        def registration_matches(status, payload):
            parser = RegistrationFooter()
            parser.feed(payload.decode(errors='replace'))
            if registration['text']:
                visible = [href for text, href in parser.fragments if text == registration['text']]
                return status == 200 and visible == [registration['href']]
            return status == 200 and not any('ICP备' in text for text, _ in parser.fragments)
        for path in ('/', '/archive'):
            check('备案页脚可见性和链接', path, registration_matches)

    offset = 0
    for page, size in enumerate(expected['pageSizes'], 1):
        path = '/' if page == 1 else f'/page/{page}'
        wanted = expected['homeOrder'][offset:offset+size]
        check('首页顺序', path, lambda status, html, wanted=wanted: status == 200 and [
            record.get('workId') for record in next_props(html).get('posts', [])
        ] == wanted, expectedItemCount=size)
        offset += size

    for entry in expected['feeds']:
        check('订阅全文与顺序', entry['path'], lambda status, body, entry=entry:
              status == 200 and sha256(body).hexdigest() == entry['sha256'], expectedItemCount=entry['count'])

    sitemap_paths = {item['canonical'] for item in expected['works']} | {'/', '/archive', '/category', '/tag', '/search', '/rss/feed.xml'}
    check('站点地图', '/sitemap.xml', lambda status, body: status == 200 and {
        node.text for node in ET.fromstring(body).findall('.//{*}loc')
    } == {route_url(PRODUCTION, path) for path in sitemap_paths})
    check('归档', '/archive', lambda status, body: status == 200 and all(
        item['title'] in unescape(body.decode(errors='replace')) for item in expected['works']
    ))
    check('中文全文检索', '/search/失眠', lambda status, body: status == 200 and '企业家失眠'.encode() in body)
    for path in ('/category', '/tag', '/subscribe'):
        check('公开入口', path, lambda status, body: status == 200 and len(body) > 500)
    check('静态品牌资源', '/images/yuezhao/logo/favicon-256.png',
          lambda status, body: status == 200 and body.startswith(bytes.fromhex('89504e470d0a1a0a')))
    check('未知网址', '/moon-unregistered-page-9157', lambda status, body: status == 404)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        checks = list(pool.map(execute, jobs))
    return {'releaseId': expected['releaseId'], 'workCount': len(expected['works']),
            'passed': all(item['passed'] for item in checks), 'checks': checks}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('checklist', type=Path, help='已归档验收清单 JSON 或原始 Ubuntu tar.gz')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--port', type=int, default=3398, help='本机回环端口，默认 3398')
    mode.add_argument('--production', action='store_true', help='只读验收 https://yuezhaolu.com，最多并行两个请求')
    mode.add_argument('--standby-host', type=standby_origin, metavar='域名', help='匿名验收独立 HTTPS 备用域名')
    mode.add_argument('--origin-ip', type=IPv4Address, metavar='IPv4', help='以正式域名校验证书，直连指定源站')
    parser.add_argument('--output', type=Path, required=True, help='新回执文件路径')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('端口须在 1 至 65535')
    origin = PRODUCTION if args.production or args.origin_ip else (args.standby_host or f'http://127.0.0.1:{args.port}')
    try:
        expected = checklist(args.checklist)
        with args.output.open('x', encoding='utf-8') as receipt:
            report = audit(expected, fetcher(origin, str(args.origin_ip) if args.origin_ip else None), workers=2 if args.production or args.origin_ip or args.standby_host else 4)
            report['origin'] = origin
            if args.origin_ip:
                report['originIp'] = str(args.origin_ip)
            json.dump(report, receipt, ensure_ascii=False, indent=2)
            receipt.write('\n')
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError) as error:
        parser.exit(2, f'无法读取验收清单或保存回执：{error}\n')
    for item in report['checks']:
        print('PASS' if item['passed'] else 'FAIL', item['kind'], item['path'], item.get('error', ''))
    print(f"{sum(item['passed'] for item in report['checks'])}/{len(report['checks'])} 项，{origin}")
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
