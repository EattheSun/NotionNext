"""在临时库重演旧版上线登记、应用升级、属性编辑和重新确认。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import local_server as server


class PublicationChangeTest(unittest.TestCase):
    def test_old_event_and_property_changes(self):
        work = dict(id='work', title='原题', body='原文', source='原博客数据库本地导出', category='分类')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'data.js').write_text('items=' + json.dumps([work]))
            with patch.object(server, 'ROOT', root), patch.object(server.site_release, '_metadata',
                    return_value=({'work': work}, {}, {})):
                server.initialize()
                with server.database() as db:
                    article = db.execute("SELECT * FROM articles").fetchone()
                    fingerprint = server.article_digest(article, db)
                    db.execute("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES('work','live','',?,3)", (fingerprint,))
                with server.database() as db:
                    self.assertTrue(server.publication_fields(db, article)['publicationPropertiesUnverified'])
                    db.execute("INSERT INTO article_cover_versions(id,digest,mime) VALUES('work','restored','image/png')")
                plans = root/'90-工作计划'
                plans.mkdir()
                (plans/'原线上发布属性基准.json').write_text(json.dumps({
                    'release':'test-release','works':{'work':['', [], '分类', '', '']}}))
                server.initialize()
                with server.database() as db:
                    def changed():
                        return server.publication_fields(db, article)['unpublishedChanges']
                    self.assertTrue(changed())
                    db.execute("INSERT INTO article_cover_versions(id,digest,mime) VALUES('work','','')")
                    self.assertFalse(changed())
                    for summary, tags in [('摘要', []), ('', ['科技'])]:
                        db.execute('INSERT INTO article_metadata_versions(id,summary,tags) VALUES(?,?,?)',
                                   ('work', summary, json.dumps(tags)))
                        self.assertTrue(changed())
                    db.execute("INSERT INTO article_metadata_versions(id,summary,tags) VALUES('work','','[]')")
                    self.assertFalse(changed())
                    db.execute("INSERT INTO article_cover_versions(id,digest,mime) VALUES('work','test','image/png')")
                    self.assertTrue(changed())
                server.initialize()
                with server.database() as db:
                    self.assertTrue(server.publication_fields(db, article)['unpublishedChanges'])
                    event = db.execute("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES('work','live','',?,3)", (fingerprint,))
                    server.save_property_check(db, event.lastrowid, 'work')
                    self.assertFalse(server.publication_fields(db, article)['unpublishedChanges'])
