"""使用临时数据库、合成文章与实际 HTTP 和发布生成器验证官网字段。"""
from email.utils import parsedate_to_datetime
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree

import local_server as server
import site_release as release


class MetadataTest(unittest.TestCase):
    def test_legacy_metadata_table(self):
        import sqlite3
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE article_metadata_versions(version INTEGER PRIMARY KEY,id TEXT,summary TEXT,tags TEXT)')
            db.execute("INSERT INTO article_metadata_versions VALUES(1,'old','旧版摘要','[]')")
            release.initialize(db)
            inherited = release.article_metadata(db, 'old', {'category':'历史分类'})
            self.assertEqual((inherited['summary'], inherited['category']), ('旧版摘要','历史分类'))

    def test_http_to_release(self):
        source = server.ROOT
        candidate = release._candidate(source)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            work, hidden, legacy = (str(uuid4()) for _ in range(3))
            works = [dict(id=key, title='示例', body='公开测试正文', source='原博客数据库本地导出',
                          notionId=remote, category='作品分类') for key, remote in ((work, legacy), (hidden, str(uuid4())))]
            (root / 'data.js').write_text('items='+json.dumps(works))
            (root / '隔离发布包.cjs').symlink_to(source / '隔离发布包.cjs')
            metadata = ({w['id']: w for w in works}, {legacy: dict(category='历史分类', summary='历史摘要', tags=['历史'],
                        publishDate='2020-01-01', href='/test/read')}, {})
            with patch.object(server, 'ROOT', root), patch.object(release, '_metadata', return_value=metadata):
                server.initialize()
                with server.database() as db:
                    db.execute("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?, 'live','','',3)", (work,))
                with server.HTTPServer(('127.0.0.1', 0), server.Handler) as httpd, patch.object(server, 'PORT', httpd.server_port):
                    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                    thread.start()
                    def request(method, data=None, key=work, path=None):
                        conn = http.client.HTTPConnection('127.0.0.1', httpd.server_port, timeout=5)
                        try:
                            path = path or ('/api/article-metadata/'+key if key else '/api/articles')
                            conn.request(method, path, json.dumps(data) if data else None,
                                         {'Origin': 'http://127.0.0.1:'+str(httpd.server_port)})
                            response = conn.getresponse()
                            return response.status, json.load(response) if response.status == 200 else None
                        finally:
                            conn.close()

                    with server.database() as db:
                        db.execute('INSERT INTO restricted_articles VALUES(?)', (hidden,))
                    self.assertEqual(request('PUT', {'status': 'live'}, path='/api/publication/'+hidden)[0], 403)
                    with server.database() as db:
                        db.execute('INSERT INTO restricted_articles VALUES(?)', (work,))
                        with self.assertRaisesRegex(release.ReleaseError, '设有密码'):
                            release.generate(db, root, {}, server.publication_fields, server.freeze_preview, candidate=candidate)
                        db.execute('DELETE FROM restricted_articles WHERE id=?', (work,))

                    def generate(menu_enabled=False, notice=""):
                        with server.database() as db:
                            receipt = release.generate(db, root, server.site_settings(db), server.publication_fields,
                                                       server.freeze_preview, candidate=candidate, output=root/'output')
                        path = root/'output'/receipt['releaseId']/'lib/db/confirmed.json'
                        manifest = json.loads((root/'output'/receipt['releaseId']/'manifest.json').read_text())
                        self.assertIs(manifest['site']['customRightClickMenu'], menu_enabled)
                        self.assertEqual(manifest['site']['notice'], notice)
                        records = json.loads(path.read_text())
                        self.assertEqual([r['workId'] for r in records], [work])
                        self.assertEqual(records[0]['href'], '/test/read')
                        feed_dir = path.parents[2] / 'public' / 'rss'
                        item, = json.loads((feed_dir / 'feed.json').read_text())['items']
                        rss_item, = ElementTree.parse(feed_dir / 'feed.xml').findall('./channel/item')
                        atom_item, = ElementTree.parse(feed_dir / 'atom.xml').findall('{*}entry')
                        self.assertEqual(item['date_published'], records[0]['publishDate'])
                        self.assertEqual(item['id'], rss_item.findtext('guid'))
                        self.assertEqual(item['id'], atom_item.findtext('{*}id'))
                        self.assertEqual(
                            parsedate_to_datetime(rss_item.findtext('pubDate')).date().isoformat(),
                            records[0]['publishDay'],
                        )
                        self.assertEqual(atom_item.findtext('{*}updated'), item['date_modified'])
                        return records[0]

                    try:
                        self.assertEqual(request('GET'), (200, dict(title='示例', slug='', category='历史分类', summary='历史摘要', tags=['历史'], version=0, publishDate='2020-01-01', publishDateOverride='')))
                        self.assertEqual(request('GET', key=hidden)[1]['category'], '作品分类')
                        edit = dict(version=0, slug='hello-world', title='官网专用标题', category='新分类', summary='新摘要', tags=[' 专题 ', '专题'])
                        self.assertEqual(request('PUT', dict(edit, slug='../admin'))[0], 400)
                        self.assertEqual(request('PUT', dict(edit, publishDateOverride='2026-02-30'))[0], 400)
                        code, saved = request('PUT', dict(edit, publishDateOverride='2024-02-29'))
                        self.assertEqual(code, 200)
                        self.assertEqual(saved['slug'], 'hello-world')
                        self.assertEqual(request('GET'), (200, saved))
                        self.assertEqual(request('PUT', edit)[0], 409)
                        options_path = '/api/article-metadata-options'
                        expected_options = dict(categories=['新分类'], tags=['专题'])
                        self.assertEqual(request('GET', path=options_path), (200, expected_options))
                        self.assertEqual(request('PUT', edit, hidden)[0], 200)
                        _, hidden_metadata = request('GET', key=hidden)
                        self.assertEqual(request('PUT', dict(version=hidden_metadata['version'], summary='', category='', tags=[]), hidden)[0], 200)
                        listed = {r['id']:r for r in request('GET', key=None)[1]}
                        self.assertEqual(listed[work]['title'], '官网专用标题')
                        self.assertEqual(listed[work]['sourceTitle'], '示例')
                        self.assertEqual(listed[work]['date'], '2024-02-29')
                        self.assertEqual((listed[work]['category'], listed[work]['tags']), ('新分类', ['专题']))
                        new_id = str(uuid4())
                        with server.database() as db:
                            db.execute("INSERT INTO articles VALUES(?,'未命名文章','新建正文','draft')", (new_id,))
                        self.assertEqual(request('PUT', dict(version=0,title='新建稿标题',summary='',tags=[]), new_id)[0], 200)
                        self.assertEqual(request('GET', key=new_id)[1]['title'], '新建稿标题')
                        published = generate()
                        self.assertEqual((published['summary'], published['tags']), ('新摘要', ['专题']))
                        self.assertEqual(published['title'], '官网专用标题')
                        self.assertEqual(published['publishDay'], '2024-02-29')
                        with server.database() as db:
                            original = db.execute('SELECT title,body FROM articles WHERE id=?', (work,)).fetchone()
                            self.assertEqual(tuple(original), ('示例', '公开测试正文'))
                        self.assertEqual(published['category'], '新分类')
                        _, saved = request('PUT', dict(version=saved['version'], summary='旧客户端', tags=[]))
                        self.assertEqual(saved['title'], '官网专用标题')
                        self.assertEqual(saved['category'], '新分类')
                        self.assertEqual(saved['slug'], 'hello-world')
                        self.assertEqual(saved['publishDateOverride'], '2024-02-29')
                        code, restored = request('PUT', dict(category='', version=saved['version'], summary='', tags=[], publishDateOverride=''))
                        self.assertEqual((code, restored['publishDate']), (200, '2020-01-01'))
                        baseline = generate()
                        self.assertEqual(baseline['publishDay'], '2020-01-01')
                        self.assertEqual(baseline['feedId'], published['feedId'])
                        self.assertEqual(request('GET', path=options_path), (200, expected_options))
                        settings_path = '/api/site-settings'
                        _, settings = request('GET', path=settings_path)
                        name = 'CUSTOM_RIGHT_CLICK_CONTEXT_MENU'
                        self.assertEqual(settings['values'][name], 'false')
                        settings['values'][name] = 'invalid'
                        self.assertEqual(request('PUT', settings, path=settings_path)[0], 400)
                        settings['values'][name] = 'true'
                        code, settings = request('PUT', settings, path=settings_path)
                        self.assertEqual(code, 200)
                        del settings['values'][name]
                        _, persisted = request('PUT', settings, path=settings_path)
                        self.assertEqual(persisted['values'][name], 'true')
                        notice = '欢迎来到测试站。\n这里写作。'
                        persisted['values']['SITE_NOTICE'] = notice
                        code, persisted = request('PUT', persisted, path=settings_path)
                        self.assertEqual(code, 200)
                        self.assertEqual(request('GET', path=settings_path)[1]['values']['SITE_NOTICE'], notice)
                        cleared = generate(menu_enabled=True, notice=notice)
                        persisted['values']['SITE_NOTICE'] = ''
                        self.assertEqual(request('PUT', persisted, path=settings_path)[0], 200)
                        generate(menu_enabled=True)
                        self.assertEqual(cleared['category'], '')
                        self.assertEqual((cleared['summary'], cleared['tags']), ('', []))
                    finally:
                        httpd.shutdown()
                        thread.join()
