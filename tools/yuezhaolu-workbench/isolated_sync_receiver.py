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


def read(port, path, *, release_id=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=90)
    try:
        conn.request('GET', quote(path, safe='/:?=&%'))
        response = conn.getresponse()
        if release_id is not None and response.status == 200:
            if response.getheader('X-Yuezhaolu-Release') != release_id:
                raise ValueError('读者回读版本不一致 '+path)
            directives = {part.strip().lower() for part in response.getheader('Cache-Control', '').split(',')}
            if 'no-store' not in directives:
                raise ValueError('公开快照响应缺少禁止缓存 '+path)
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


def check(port, bundle, previous_bundle=None, *, production=False):
    records = json.loads((bundle/'lib/db/confirmed.json').read_bytes())
    manifest = json.loads((bundle/'manifest.json').read_bytes())
    def checked(path):
        code, _, data, _ = read(port, path, release_id=manifest['releaseId']) if production else read(port, path)
        if code != 200:
            raise ValueError('读者回读失败 '+path)
        return data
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
    resources = ('/rss/feed.xml', '/rss/atom.xml', '/rss/feed.json')
    if production:
        resources += ('/llms.txt',)
        checked('/sitemap.xml')
    for path in resources:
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


class PreviousFileUnavailable(ValueError):
    pass


def unpack(payload, bundle, previous_bundle=None):
    files = payload['files']
    previous_names = set()

    def decode(name):
        entry = files[name]
        if entry.get('reuse') is True:
            if name not in previous_names:
                raise PreviousFileUnavailable('没有可复用的上个已验证选集文件')
            prior = previous_bundle/name
            try:
                if prior.resolve() != prior or not prior.is_file():
                    raise PreviousFileUnavailable('上个已验证选集缺少复用文件')
                raw = prior.read_bytes()
            except OSError as error:
                raise PreviousFileUnavailable('无法读取复用文件') from error
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise PreviousFileUnavailable('复用文件校验失败')
            return raw
        raw = base64.b64decode(entry['data'], validate=True)
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('传输校验失败')
        return raw
    manifest_bytes = decode('manifest.json')
    manifest = json.loads(manifest_bytes)
    if manifest['releaseId'] != payload['releaseId'] or set(files) != set(public_sync.filenames(manifest)):
        raise ValueError('选集清单不匹配')
    if previous_bundle is not None and any(entry.get('reuse') is True for entry in files.values()):
        prior_manifest = previous_bundle/'manifest.json'
        try:
            if prior_manifest.resolve() != prior_manifest:
                raise ValueError('上个选集清单路径无效')
            previous_names = set(public_sync.filenames(json.loads(prior_manifest.read_bytes())))
        except (ValueError, OSError, TypeError, KeyError) as error:
            raise PreviousFileUnavailable('无法校验上个已验证选集清单') from error
    records_name = 'lib/db/confirmed.json'
    record_bytes = decode(records_name)
    records = json.loads(record_bytes)
    if [r['workId'] for r in records] != [r['workId'] for r in manifest['entries']] or any(r.get('status') != 'Published' for r in records):
        raise ValueError('公开作品清单不匹配')
    decoded = {'manifest.json': manifest_bytes, records_name: record_bytes}
    for name in files:
        dest = bundle/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(decoded[name] if name in decoded else decode(name))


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
            expected_generation = payload.get('expectedPreviousGeneration', state['generation'])
            if (type(expected_generation) is not int or expected_generation != state['generation']
                    or state['releaseId'] != payload['expectedPrevious'] or generation <= state['generation']):
                raise ValueError('接收器版本冲突')
            slot = Path(tempfile.mkdtemp(prefix='heo-', dir=self.root))
            bundle = slot/'bundle'
            unpack(payload, bundle, previous[3] if previous else None)
            self.prepare(slot, bundle)
            return self.activate(slot, payload['releaseId'], generation, previous, started)

    def prepare(self, slot, bundle):
        runtime = slot/'runtime'
        shutil.copytree(self.candidate, runtime, ignore=shutil.ignore_patterns('node_modules','.git','.next','.env','.env.local','media'))
        (runtime/'node_modules').symlink_to((self.candidate/'node_modules').resolve())
        adapter = Path(__file__).parent/'HEO本地预览/发布包适配.cjs'
        subprocess.run(['node', str(adapter.resolve()), str(bundle), str(runtime)], check=True, capture_output=True)

    def fingerprints(self, bundle):
        manifest = json.loads((bundle/'manifest.json').read_bytes())
        result = {}
        for name in public_sync.filenames(manifest):
            file = bundle/name
            if file.resolve() != file or not file.is_file():
                raise ValueError('已保存的公开文件路径无效')
            result[name] = hashlib.sha256(file.read_bytes()).hexdigest()
        return result

    def persist(self, slot, receipt, state_directory=None):
        state_directory = self.root if state_directory is None else state_directory
        bundle = slot/'bundle'
        files = self.fingerprints(bundle)
        if state_directory == self.root:
            directories = {slot, bundle}
            for name in files:
                path = bundle/name
                self.sync_path(path)
                directory = path.parent
                while directory != bundle:
                    directories.add(directory)
                    directory = directory.parent
            for directory in sorted(directories, key=lambda path: (-len(path.parts), path)):
                self.sync_path(directory)
            self.sync_path(self.root)
        state = dict(slot=slot.name, receipt=receipt, files=files)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=state_directory, delete=False) as out:
            json.dump(state, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(out.name, state_directory/'verified.json')
        self.sync_path(state_directory)

    @staticmethod
    def sync_path(path):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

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


class ProductionReceiver(Receiver):
    def __init__(self, runtime, root, reader_port, node='node'):
        super().__init__(runtime, root, reader_port)
        self.node = node
        self.standalone = (runtime/'server.js').is_file() and (runtime/'.next/required-server-files.json').is_file()
        next_cli = runtime/'node_modules/next/dist/bin/next'
        if not (runtime/'.next/BUILD_ID').is_file() or not (self.standalone or next_cli.is_file()):
            raise ValueError('需要已构建的 Next 生产运行目录')

    def reader_failed(self):
        active = self.active
        return active is not None and active[1].poll() is not None

    def prepare(self, slot, bundle):
        # 候选已经从包解出。生产版本共用同一构建。
        pass

    def start_reader(self, state_directory, port, log_path):
        with socket.socket() as reserved:
            reserved.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            reserved.bind(('127.0.0.1', port))
        command = [self.node, 'server.js'] if self.standalone else [
            self.node, 'node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', str(port)]
        env = dict(os.environ, HOSTNAME='127.0.0.1', PORT=str(port), NODE_ENV='production',
                   NEXT_TELEMETRY_DISABLED='1', YUEZHAOLU_PUBLIC_RELEASE_STATE=str(state_directory))
        # 鉴权仅由控制进程持有。
        env.pop('YUEZHAOLU_SYNC_TOKEN', None)
        env.pop('YUEZHAOLU_ISOLATED_SYNC_TOKEN', None)
        env.pop('YUEZHAOLU_PRODUCTION_SYNC_TOKEN', None)
        with log_path.open('ab') as log:
            proc = subprocess.Popen(command, cwd=self.candidate, env=env,
                                    stdout=log, stderr=log, start_new_session=True)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise ValueError('生产读者进程退出')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.2):
                        if proc.poll() is None:
                            return proc
                except OSError:
                    time.sleep(.2)
            raise ValueError('生产读者端口未就绪')
        except Exception:
            self.stop((port, proc))
            raise

    def validate_candidate(self, slot, receipt, previous_bundle):
        with tempfile.TemporaryDirectory(prefix='preflight-', dir=self.root) as directory:
            stage = Path(directory)
            (stage/slot.name).symlink_to(slot, target_is_directory=True)
            self.persist(slot, receipt, state_directory=stage)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            proc = self.start_reader(stage, port, slot/'preflight.log')
            try:
                return check(port, slot/'bundle', previous_bundle, production=True)
            finally:
                self.stop((port, proc))

    def activate(self, slot, release_id, generation, previous, started, restored=None):
        bundle = slot/'bundle'
        running = previous and previous[1].poll() is None
        receipt = restored or dict(releaseId=release_id, generation=generation, verified=True)
        if restored is None:
            receipt['articles'] = self.validate_candidate(slot, receipt, previous[3] if previous else None)
            receipt['elapsedSeconds'] = round(time.monotonic()-started, 2)
        proc = previous[1] if running else self.start_reader(self.root, self.reader_port, self.root/'reader.log')
        try:
            if restored is None:
                self.persist(slot, receipt)
            elif check(self.reader_port, bundle, production=True) != receipt['articles']:
                raise ValueError('恢复版本的文章数量不匹配')
        except Exception:
            if not running:
                self.stop((self.reader_port, proc))
            raise
        self.active = (self.reader_port, proc, receipt, bundle)
        self.verified = receipt
        return receipt


def serve(receiver, token, control_port):
    production = isinstance(receiver, ProductionReceiver)

    class ControlServer(ThreadingHTTPServer):
        def service_actions(self):
            if production and receiver.reader_failed():
                with receiver.lock:
                    if receiver.reader_failed():
                        raise RuntimeError('生产读者进程已退出，需要重启接收服务')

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
            if production and receiver.reader_failed():
                return self.send_error(503)
            state = receiver.status()
            if self.headers.get('X-Yuezhaolu-Sync') == public_sync.REUSE_PROTOCOL:
                state = dict(state, fileReuse=public_sync.REUSE_PROTOCOL, generationGuard=public_sync.GENERATION_GUARD)
            self.reply(state)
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
            except PreviousFileUnavailable as error:
                return self.send_error(422, explain=str(error))
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                return self.send_error(409, explain=str(error))
            self.reply(receipt)
    with ControlServer(('127.0.0.1', control_port), Control) as control:
        if production:
            try:
                receiver.restore()
                control.serve_forever()
            finally:
                receiver.stop(receiver.active)
            return
        with ThreadingHTTPServer(('127.0.0.1', receiver.reader_port), Reader) as reader:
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
    parser.add_argument('--production-runtime', type=Path, help='使用已构建的 Next 生产目录')
    parser.add_argument('--node', default='node', help='生产读者使用的 Node 路径')
    args = parser.parse_args()
    secret = os.environ['YUEZHAOLU_SYNC_TOKEN']
    if len(secret) < 24:
        raise ValueError('需要独立的隔离同步令牌')
    def terminate(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    root = args.private_directory.resolve()
    receiver = (ProductionReceiver(args.production_runtime.resolve(), root, args.reader_port, args.node)
                if args.production_runtime else Receiver(args.candidate.resolve(), root, args.reader_port))
    serve(receiver, secret, args.control_port)
