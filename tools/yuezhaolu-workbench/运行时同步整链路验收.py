"""用只读复制的工作台数据库验收生产模式读者。"""
import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import tempfile
import threading
import time

import isolated_sync_receiver as receiver
import local_server as workbench


ARTICLE = 'aa959ccd-d713-5c5b-a2dc-d65e4f237483'
PATH = '/tech/ai-build-my-website'
ALIASES = ('/article/379abf3c-5b2b-80f0-aa9c-f056a9530993', '/article/379abf3c5b2b80f0aa9cf056a9530993')
FEEDS = ('/rss/feed.xml', '/rss/atom.xml', '/rss/feed.json')


def free_ports(count):
    from contextlib import ExitStack
    with ExitStack() as stack:
        listeners = [stack.enter_context(socket.socket()) for _ in range(count)]
        for listener in listeners:
            listener.bind(('127.0.0.1', 0))
        return [listener.getsockname()[1] for listener in listeners]


def request(port, path, payload=None):
    connection = HTTPConnection('127.0.0.1', port, timeout=20)
    with closing(connection):
        connection.request('GET' if payload is None else 'PUT', path,
                           body=None if payload is None else json.dumps(payload).encode(),
                           headers={'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json'})
        response = connection.getresponse()
        return response.status, response.read()


def run(runtime, node):
    source = workbench.ROOT
    root = Path(tempfile.mkdtemp(prefix='moon-production-sync-')).resolve()
    print('隔离验收目录', root, flush=True)
    clone = root/'workspace'
    clone.mkdir()
    for name in ('90-工作计划', 'data.js', '隔离发布包.cjs'):
        (clone/name).symlink_to(source/name)
    shutil.copytree(source/'assets', clone/'assets')
    with closing(sqlite3.connect((source/'官网文章.sqlite3').as_uri()+'?mode=ro', uri=True)) as original, \
         closing(sqlite3.connect(clone/'官网文章.sqlite3')) as copy:
        original.backup(copy)

    work, control, reader = free_ports(3)
    token = secrets.token_hex(24)
    os.environ['YUEZHAOLU_ISOLATED_SYNC_URL'] = f'http://127.0.0.1:{control}'
    os.environ['YUEZHAOLU_ISOLATED_SYNC_TOKEN'] = token
    workbench.ROOT, workbench.PORT = clone, work
    candidate = workbench.site_release._candidate(source)
    workbench.site_release._candidate = lambda _: candidate
    workbench.initialize()
    state = root/'receiver'
    state.mkdir()
    rec = receiver.ProductionReceiver(runtime, state, reader, node)
    thread = threading.Thread(target=receiver.serve, args=(rec, token, control), daemon=True)
    thread.start()
    server = workbench.HTTPServer(('127.0.0.1', work), workbench.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    workbench.start_isolated_sync()

    def api(path, payload=None):
        status, content = request(work, path, payload)
        assert status == 200, (path, status)
        return json.loads(content)

    def wait(previous, started):
        for _ in range(200):
            item = api('/api/site-sync')
            if item['state'] == 'failed':
                raise ValueError(item)
            if item['state'] == 'verified' and item['verifiedGeneration'] > previous:
                return {'耗时秒': round(time.monotonic()-started, 2), '同步序号': item['verifiedGeneration'],
                        '版本': item['releaseId']}
            time.sleep(.25)
        raise TimeoutError('等待自动同步回执超时')

    def verify(paths, status, *, includes=None, excludes=None):
        for path in paths:
            code, body = request(reader, path)
            assert code == status, (path, code, status)
            assert includes is None or includes.encode() in body, (path, '内容未更新')
            assert excludes is None or excludes.encode() not in body, (path, '残留旧内容')

    result = []
    restored = None
    try:
        prior = api('/api/site-sync')['generation']
        meta = api('/api/article-metadata/'+ARTICLE)
        meta['summary'] = '隔离实时选集摘要'
        start = time.monotonic()
        api('/api/article-metadata/'+ARTICLE, meta)
        stage = wait(prior, start)
        proc = rec.active[1]
        verify(('/', PATH, '/archive'), 200, includes=meta['summary'])
        result.append(dict(操作='保存摘要', 结果='首页、详情和归档更新', **stage))

        with workbench.database() as db:
            draft = workbench.editable_document.prepare(db, clone, ARTICLE)
        marker = '隔离实时选集正文'
        initial = draft.read_text()
        start = time.monotonic()
        draft.write_text(initial+'\n\n'+marker+'\n')
        stage = wait(stage['同步序号'], start)
        assert rec.active[1] is proc
        verify((PATH, *FEEDS), 200, includes=marker)
        result.append(dict(操作='保存 Markdown 正文', 结果='详情与三种全文订阅更新', **stage))

        config = api('/api/site-settings')
        notice = config['values']['SITE_NOTICE'] = '隔离实时选集公告'
        start = time.monotonic()
        api('/api/site-settings', config)
        stage = wait(stage['同步序号'], start)
        assert rec.active[1] is proc
        verify(('/',), 200, includes=notice)
        result.append(dict(操作='保存站点公告', 结果='首页公告更新', **stage))

        start = time.monotonic()
        api('/api/publication/'+ARTICLE, dict(status='hidden'))
        stage = wait(stage['同步序号'], start)
        assert rec.active[1] is proc
        verify((PATH, *ALIASES), 404)
        verify(('/', '/archive', '/llms.txt', '/sitemap.xml', *FEEDS), 200, excludes=PATH)
        result.append(dict(操作='撤下公开文章', 结果='规范与旧地址 404，列表、订阅和索引移除', **stage))

        rec.stop(rec.active)
        restored = receiver.ProductionReceiver(runtime, state, reader, node)
        restored.restore()
        assert restored.status() == rec.status()
        verify((PATH, *ALIASES), 404)
        verify(('/llms.txt', '/sitemap.xml', *FEEDS), 200, excludes=PATH)
        result.append(dict(操作='重启恢复', 结果='回执与撤下状态保留', 版本=restored.status()['releaseId']))
    finally:
        rec.stop(rec.active)
        if restored:
            restored.stop(restored.active)
        server.shutdown()
        server.server_close()
    return dict(范围='克隆数据库、独立回环、同一 Next.js 生产构建；保存、撤下期间复用读者进程',
                构建=(runtime/'.next/BUILD_ID').read_text().strip(), 结果=result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--node', default='node')
    args = parser.parse_args()
    receipt = run(args.runtime.resolve(), args.node)
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+'\n')
    print(f"{len(receipt['结果'])} 项工作台操作通过，构建 {receipt['构建']}")
