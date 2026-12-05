"""本机隔离验收接收器。每次在新目录运行真实 HEO，验收后切换回环读者入口。"""
import argparse
import base64
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from urllib.parse import quote

import public_sync


def read(port, path):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=90)
    try:
        conn.request('GET', quote(path, safe='/:?=&%'))
        response = conn.getresponse()
        return response.status, response.getheader('Content-Type'), response.read(), response.getheader('Location')
    finally:
        conn.close()


def reader_paths(records, manifest):
    paths = {path for row in records for path in (row['href'], *row['aliases'])}
    paths.update(asset['name'] for asset in manifest['media'])
    about = manifest['site'].get('aboutPage')
    if about:
        page_id = about['id']
        paths.update(('/article/'+page_id, '/article/'+page_id.replace('-', '')))
    return paths


def check(port, bundle, previous_bundle=None):
    records = json.loads((bundle/'lib/db/confirmed.json').read_bytes())
    def checked(path):
        code, _, data, _ = read(port, path)
        if code != 200:
            raise ValueError('读者回读失败 '+path)
        return data
    manifest = json.loads((bundle/'manifest.json').read_bytes())
    about = manifest['site'].get('aboutPage')
    if about:
        for key in (about['id'], about['id'].replace('-', '')):
            if ('data-page-id="'+about['id']+'"').encode() not in checked('/article/'+key):
                raise ValueError('历史关于页回读失败')
    for media in manifest['media']:
        if hashlib.sha256(checked(media['name'])).hexdigest() != media['sha256']:
            raise ValueError('公开媒体回读失败')
    if previous_bundle:
        old = json.loads((previous_bundle/'lib/db/confirmed.json').read_bytes())
        previous_manifest = json.loads((previous_bundle/'manifest.json').read_bytes())
        withdrawn = reader_paths(old, previous_manifest) - reader_paths(records, manifest)
        for path in sorted(withdrawn):
            code, _, _, _ = read(port, path)
            if code != 404:
                raise ValueError('已撤回的地址或媒体仍可访问 '+path)
    for path in ('/', '/archive', '/tag', '/category', '/search'):
        checked(path)
    for path in ('/rss/feed.xml', '/rss/atom.xml', '/rss/feed.json'):
        if checked(path) != (bundle/('public'+path)).read_bytes():
            raise ValueError('订阅回读与选集不一致 '+path)
    for row in records:
        html = checked(row['href']).decode()
        match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        post = json.loads(match[1])['props']['pageProps']['post'] if match else {}
        for field in ('workId', 'title', 'localHtml', 'summary', 'category', 'tags', 'pageCover'):
            if post.get(field) != row.get(field):
                raise ValueError('详情回读字段不一致 '+field)
    return len(records)


def unpack(payload, bundle):
    files = payload['files']
    def decode(name):
        entry = files[name]
        raw = base64.b64decode(entry['data'], validate=True)
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('传输校验失败')
        return raw
    manifest = json.loads(decode('manifest.json'))
    if manifest['releaseId'] != payload['releaseId'] or set(files) != set(public_sync.filenames(manifest)):
        raise ValueError('选集清单不匹配')
    records = json.loads(decode('lib/db/confirmed.json'))
    if [r['workId'] for r in records] != [r['workId'] for r in manifest['entries']] or any(r.get('status') != 'Published' for r in records):
        raise ValueError('公开作品清单不匹配')
    for name in files:
        dest = bundle/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(decode(name))


class Receiver:
    def __init__(self, candidate, root, reader_port):
        self.candidate = candidate
        self.root = root
        self.reader_port = reader_port
        self.active = None
        self.verified = dict(releaseId=None, generation=0, verified=False)
        self.lock = threading.Lock()

    def status(self):
        return self.verified

    @staticmethod
    def stop(active):
        if active and active[1].poll() is None:
            proc = active[1]
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            except ProcessLookupError:
                proc.wait()

    def receive(self, payload):
        with self.lock:
            started = time.monotonic()
            previous = self.active
            state = self.status()
            generation = payload['generation']
            if type(generation) is not int or generation < 1:
                raise ValueError('同步序号无效')
            if generation == state['generation'] and state['releaseId'] == payload['releaseId']:
                return state
            if state['releaseId'] != payload['expectedPrevious'] or generation <= state['generation']:
                raise ValueError('接收器版本冲突')
            slot = Path(tempfile.mkdtemp(prefix='heo-', dir=self.root))
            bundle = slot/'bundle'
            unpack(payload, bundle)
            runtime = slot/'runtime'
            shutil.copytree(self.candidate, runtime, ignore=shutil.ignore_patterns('node_modules','.git','.next','.env','.env.local','media'))
            (runtime/'node_modules').symlink_to((self.candidate/'node_modules').resolve())
            adapter = Path(__file__).parent/'HEO本地预览/发布包适配.cjs'
            subprocess.run(['node', str(adapter.resolve()), str(bundle), str(runtime)], check=True, capture_output=True)
            return self.activate(slot, payload['releaseId'], generation, previous, started)

    def fingerprints(self, bundle):
        manifest = json.loads((bundle/'manifest.json').read_bytes())
        result = {}
        for name in public_sync.filenames(manifest):
            file = bundle/name
            if file.resolve() != file or not file.is_file():
                raise ValueError('已保存的公开文件路径无效')
            result[name] = hashlib.sha256(file.read_bytes()).hexdigest()
        return result

    def persist(self, slot, receipt):
        state = dict(slot=slot.name, receipt=receipt, files=self.fingerprints(slot/'bundle'))
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=self.root, delete=False) as out:
            json.dump(state, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(out.name, self.root/'verified.json')
        directory = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def restore(self):
        pointer = self.root/'verified.json'
        if not pointer.exists():
            return
        state = json.loads(pointer.read_bytes())
        if not re.fullmatch(r'heo-[a-z0-9_]+', state['slot']):
            raise ValueError('已保存的版本目录无效')
        slot = self.root/state['slot']
        if slot.resolve() != slot or self.fingerprints(slot/'bundle') != state['files']:
            raise ValueError('已验证选集文件发生变化')
        receipt = state['receipt']
        manifest = json.loads((slot/'bundle/manifest.json').read_bytes())
        if receipt['releaseId'] != manifest['releaseId'] or receipt.get('verified') is not True:
            raise ValueError('已保存的版本回执不匹配')
        self.activate(slot, receipt['releaseId'], receipt['generation'], None, time.monotonic(), receipt)

    def activate(self, slot, release_id, generation, previous, started, restored=None):
        runtime, bundle = slot/'runtime', slot/'bundle'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        with (slot/'next.log').open('wb') as log:
            proc = subprocess.Popen(['node','node_modules/next/dist/bin/next','dev','-H','127.0.0.1','-p',str(port)],
                                    cwd=runtime, stdout=log, stderr=log, start_new_session=True)
        pending = (port, proc, {}, bundle)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise ValueError('候选进程退出')
                try:
                    with socket.create_connection(('127.0.0.1',port), timeout=.2):
                        break
                except OSError:
                    time.sleep(.2)
            count = check(port, bundle, previous[3] if previous else None)
            receipt = dict(releaseId=release_id, generation=generation, articles=count, verified=True)
            receipt["elapsedSeconds"] = round(time.monotonic()-started, 2)
            if restored is None:
                self.persist(slot, receipt)
            else:
                if count != restored['articles']:
                    raise ValueError('恢复版本的文章数量不匹配')
                receipt = restored
            self.active = (port, proc, receipt, bundle)
            self.verified = receipt
        except Exception:
            self.stop(pending)
            raise
        self.stop(previous)
        return receipt


def serve(receiver, token, control_port):
    class Reader(BaseHTTPRequestHandler):
        def do_GET(self):
            active = receiver.active
            if not active:
                return self.send_error(503)
            try:
                code, mime, data, location = read(active[0], self.path)
            except OSError:
                return self.send_error(502)
            self.send_response(code)
            self.send_header('Cache-Control','no-store')
            if mime:
                self.send_header('Content-Type', mime)
            if location:
                self.send_header('Location',location)
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    class Control(BaseHTTPRequestHandler):
        def reply(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            return hmac.compare_digest(self.headers.get('Authorization',''), 'Bearer '+token)
        def do_GET(self):
            if not self.authorized():
                return self.send_error(403)
            if self.path != '/sync/status':
                return self.send_error(404)
            self.reply(receiver.status())
        def do_POST(self):
            if not self.authorized():
                return self.send_error(403)
            if self.path != '/sync/release':
                return self.send_error(404)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 256 * 1024**2:
                    return self.send_error(413)
                receipt = receiver.receive(json.loads(self.rfile.read(length)))
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                return self.send_error(409, explain=str(error))
            self.reply(receipt)
    with ThreadingHTTPServer(('127.0.0.1', receiver.reader_port), Reader) as reader, ThreadingHTTPServer(('127.0.0.1',control_port),Control) as control:
        threading.Thread(target=reader.serve_forever, daemon=True).start()
        try:
            receiver.restore()
            control.serve_forever()
        finally:
            reader.shutdown()
            receiver.stop(receiver.active)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('candidate', type=Path)
    parser.add_argument('private_directory', type=Path)
    parser.add_argument('--control-port', type=int, required=True)
    parser.add_argument('--reader-port', type=int, required=True)
    args = parser.parse_args()
    secret = os.environ['YUEZHAOLU_SYNC_TOKEN']
    if len(secret) < 24:
        raise ValueError('需要独立的隔离同步令牌')
    def terminate(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    serve(Receiver(args.candidate.resolve(), args.private_directory.resolve(), args.reader_port), secret, args.control_port)
