import sqlite3
import tempfile
import unittest
from pathlib import Path

from notion_reconcile import compare, local_records

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
PAGE = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
PAGE2 = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'


def record(work=A, page=PAGE, **fields):
    return dict(workId=work, notionPageId=page, **fields)


def staging(rows, complete=True):
    return {"schemaVersion": 1, "complete": complete, "items": rows}


class NotionReconcileTest(unittest.TestCase):
    def test_three_way_and_protected_values(self):
        baseline = [record(title='旧标题', body='旧正文')]
        local = [record(title='本地标题', body='旧正文', publicationStatus='hidden', manual=True, position=9)]
        incoming = [record(page=PAGE.replace('-', '').upper(), title='旧标题', body='新正文', publicationStatus='Published', position=1)]
        result = compare(baseline, local, staging(incoming))['items'][0]
        self.assertEqual(result['fields'], {'title':'keep_local','body':'review_source_change'})
        self.assertEqual(result['localStatus'], 'hidden')
        self.assertEqual(result['localPosition'], 9)
        self.assertTrue(result['manualStatus'])
        self.assertNotIn('新正文', str(result))

    def test_incomplete_or_archived_never_proposes_update(self):
        baseline = [record(title='旧', body='旧')]
        local = [record(title='旧', body='旧')]
        partial = compare(baseline, local, staging([record(title='新')], False))['items'][0]
        self.assertEqual(partial['fields'], {'title':'observe_partial','body':'unobserved'})
        for complete, expected in ((True,'source_missing_review'),(False,'source_unobserved_partial')):
            self.assertEqual(compare(baseline, local, staging([], complete))['items'][0]['outcome'], expected)
        archived = compare(baseline, local, staging([record(title='新', body='新', archived=True)]))['items'][0]
        self.assertEqual(archived['outcome'],'archived_review')
        self.assertNotIn('review_source_change', archived['fields'].values())
        row_partial = compare(baseline,local,staging([record(title='新',body='新',complete=False)]))['items'][0]
        self.assertEqual(row_partial['fields']['body'],'observe_partial')
        failed = compare(baseline,local,dict(staging([]),failures=[{'code':'fetch_failed'}]))
        self.assertFalse(failed['sourceComplete'])
        self.assertEqual(failed['items'][0]['outcome'],'source_unobserved_partial')

    def test_conflicts_and_new_identity_never_title_join(self):
        baseline = [record(title='旧', body='旧')]
        local = [record(title='本地', body='本地'), record(work=B,page=None,title='重名')]
        incoming = [record(title='远端', body='远端'), record(work=None,page=PAGE2,title='重名')]
        items = compare(baseline, local, staging(incoming))['items']
        self.assertEqual(items[0]['fields'], {'title':'conflict','body':'conflict'})
        self.assertEqual([row['outcome'] for row in items], ['matched','local_only','source_only_review'])
        result = compare(baseline, local, staging([record(work=B,title='旧')]))['items'][0]
        self.assertEqual(result['outcome'],'identity_conflict')
        result = compare([],local,staging([record(title='远端')]))['items'][0]
        self.assertEqual(result['fields']['title'],'no_baseline_conflict')

    def test_read_database_uses_working_markdown_without_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            database = path/'local.sqlite'
            with sqlite3.connect(database) as db:
                db.executescript("""
                  CREATE TABLE articles(id TEXT,title TEXT,body TEXT,status TEXT);
                  CREATE TABLE historical_routes(id TEXT,historicalUrl TEXT);
                  CREATE TABLE publication_events(id TEXT,status TEXT,sequence INT,rule_version INT);
                  CREATE TABLE article_order(id TEXT,position INT);
                """)
                db.execute('INSERT INTO articles VALUES(?,?,?,?)',(A,'标题','库中正文','draft'))
                db.execute('INSERT INTO publication_events VALUES(?,?,?,?)',(A,'hidden',1,3))
                db.execute('INSERT INTO article_order VALUES(?,?)',(A,4))
            drafts = path/'官网编辑稿'; drafts.mkdir()
            (drafts/(A+'.md')).write_text('现有文稿',encoding='utf-8')
            before = database.read_bytes()
            [row] = local_records(database,[record()],drafts)
            self.assertEqual((row['body'], row['publicationStatus'], row['position']), ('现有文稿','hidden',4))
            self.assertEqual(database.read_bytes(),before)
            with sqlite3.connect(database) as db:
                db.execute('CREATE TABLE article_metadata_versions(id TEXT, version INTEGER, website_title TEXT)')
                db.executemany('INSERT INTO article_metadata_versions VALUES(?,?,?)',
                               [(A, 2, '新版官网标题'), (A, 1, '初版官网标题')])
            before = database.read_bytes()
            [renamed] = local_records(database,[record()],drafts)
            self.assertEqual(renamed['title'], '新版官网标题')
            self.assertEqual(database.read_bytes(),before)

    def test_partial_baseline_cannot_authorize_source_change(self):
        for baseline in (
            dict(staging([]), complete=False),
            dict(staging([]), failures=['中断']),
            staging([dict(record(), complete=False)]),
        ):
            with self.assertRaisesRegex(ValueError, '共同基线'):
                compare(baseline, [record()], staging([record()]))

    def test_reject_unknown_completeness_duplicate_ids_and_cross_database(self):
        for bad in ({'schemaVersion':1,'items':[]}, staging([record(),record()])):
            with self.assertRaises(ValueError):
                compare([], [], bad)
        with self.assertRaises(ValueError):
            compare(dict(staging([]),databaseId=PAGE), [], dict(staging([]),databaseId=PAGE2))


if __name__=='__main__':
    unittest.main()
