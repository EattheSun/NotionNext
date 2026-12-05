"""在已构建的 HEO 生产模式中，对两个公开选集执行只读回环验收。"""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
from urllib.parse import quote, urlencode

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('runtime', type=Path)
parser.add_argument('visible', type=Path)
parser.add_argument('hidden', type=Path)
parser.add_argument('output', type=Path)
parser.add_argument('--node', default='node')
args = parser.parse_args()
runtime, visible, hidden, output = (value.resolve() for value in (args.runtime, args.visible, args.hidden, args.output))
workbench = Path(__file__).resolve().parents[1]
before, after = [json.loads((bundle/'manifest.json').read_bytes()) for bundle in (visible, hidden)]
target = '/tech/ai-build-my-website'
record = next(p for p in json.loads((visible/'lib/db/confirmed.json').read_bytes()) if p['href'] == target)
exclusive = record['pageCover']
current = [{asset['name']: asset['sha256'] for asset in manifest['media']} for manifest in (before, after)]
shared = sorted(current[0].keys() & current[1].keys())[0]
assert exclusive in current[0] and exclusive not in current[1]

with socket.socket() as listener:
    listener.bind(('127.0.0.1', 0))
    port = listener.getsockname()[1]

checks = []
def verify(stage, path, status, *, method='GET', headers=None, version=None):
    conn = HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        conn.request(method, quote(path, safe='/:?&=%'), headers=headers or {})
        response = conn.getresponse()
        data = response.read()
        assert response.status == status, (stage, path, method, status, response.status)
        if version is not None:
            assert response.getheader('X-Yuezhaolu-Release') == version, (stage, path, '选集不符')
        checks.append(dict(stage=stage, path=path, method=method, status=status))
        return [(key.lower(), value) for key, value in response.getheaders()], data
    finally:
        conn.close()

with tempfile.TemporaryDirectory() as scratch, (runtime/'ssr-resource-start.log').open('w') as log:
    state = Path(scratch)
    bundles = []
    for name, src, manifest in (('heo-visible', visible, before), ('heo-hidden', hidden, after)):
        dest = state/name/'bundle'
        dest.mkdir(parents=True)
        (dest/'manifest.json').symlink_to(src/'manifest.json')
        (dest/'lib').symlink_to(src/'lib')
        public = dest/'public'
        public.mkdir()
        for item in ('media', 'rss'):
            (public/item).symlink_to(src/'public'/item)
        if (src/'public/llms.txt').is_file():
            (public/'llms.txt').symlink_to(src/'public/llms.txt')
        else:
            generator = workbench/'HEO本地预览/机器读取入口.cjs'
            js = """
            const fs = require('node:fs')
            const { renderMachineIndex } = require(process.argv[1])
            const { site, entries } = JSON.parse(fs.readFileSync(process.argv[2]))
            const records = JSON.parse(fs.readFileSync(process.argv[3]))
            process.stdout.write(renderMachineIndex(site, records, entries))
            """
            (public/'llms.txt').write_bytes(subprocess.check_output(
                [args.node, '-e', js, generator, src/'manifest.json', src/'lib/db/confirmed.json']))
        bundles.append(dest)

    def activate(slot, manifest):
        staged = state/'pointer.pending'
        staged.write_text(json.dumps(dict(slot=slot, receipt=dict(verified=True, releaseId=manifest['releaseId']))))
        staged.replace(state/'verified.json')

    activate('heo-visible', before)
    command = [args.node, 'node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', str(port)]
    env = dict(os.environ, YUEZHAOLU_PUBLIC_RELEASE_STATE=scratch, NEXT_TELEMETRY_DISABLED='1')
    proc = subprocess.Popen(command, cwd=runtime, env=env, stdout=log, stderr=log)
    try:
        for _ in range(45):
            assert proc.poll() is None, '生产回环进程退出'
            try:
                _, home = verify('公开', '/', 200)
                break
            except ConnectionRefusedError:
                time.sleep(.2)
        else:
            raise RuntimeError('生产回环未启动')
        build_id = json.loads(re.search(rb'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', home, re.S)[1])['buildId']
        resources = ('/rss/feed.xml', '/rss/atom.xml', '/rss/feed.json', '/llms.txt')
        for stage, manifest, bundle in (('公开', before, bundles[0]), ('撤下', after, bundles[1])):
            if stage == '撤下':
                activate('heo-hidden', after)
            release_id = manifest['releaseId']
            for path in resources:
                headers, body = verify(stage, path, 200, version=release_id)
                assert dict(headers).get('cache-control') == 'no-store', (stage, path, headers)
                assert body == (bundle/'public'/path[1:]).read_bytes(), (stage, path, '内容与公开选集不一致')
                assert (target.encode() in body) == (stage == '公开'), (stage, path, '文章地址未与状态对齐')
                _, head = verify(stage, path, 200, method='HEAD', version=release_id)
                assert not head
            for asset in manifest['media']:
                path = asset['name']
                headers, body = verify(stage, path, 200, version=release_id)
                assert dict(headers).get('cache-control') == 'no-store', (stage, path, headers)
                assert hashlib.sha256(body).hexdigest() == asset['sha256'], (stage, path, '媒体摘要不符')
            if stage == '公开':
                verify(stage, target, 200)
            else:
                verify(stage, target, 404)
                for path in sorted(current[0].keys() - current[1].keys()):
                    headers, data = verify(stage, path, 404, headers={
                        'If-None-Match': '"stale-value"',
                        'If-Modified-Since': 'Wed, 21 Oct 2015 07:28:00 GMT',
                        'Range': 'bytes=0-15'
                    })
                    assert not data and dict(headers).get('cache-control') == 'no-store', (path, headers, data)
                verify(stage, exclusive, 404, method='HEAD')
                verify(stage, '/_next/image?' + urlencode({'url': exclusive, 'w': 640, 'q': 75}), 404)
                verify(stage, shared, 200, method='HEAD', version=release_id)
        assert proc.poll() is None
        output.write_text(json.dumps(dict(nextVersion='15.5.20', build=build_id, before=before['releaseId'],
                                            after=after['releaseId'], checks=checks), ensure_ascii=False, indent=2)+'\n')
        print(f'{len(checks)}/{len(checks)} 项通过，构建 {build_id}')
    finally:
        proc.terminate()
        proc.wait(timeout=15)
