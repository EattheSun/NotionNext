import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from site_release import initialize, _assign_local_route, ReleaseError


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        initialize(self.db)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)

    def assign(self, work, slug, category='科技 | 观势知变'):
        return _assign_local_route(self.db, work, category, slug, self.output)

    def test_first_route_and_freeze(self):
        route = self.assign('one', 'original')
        self.assertEqual(route[0], '/tech/original')
        self.assertEqual(self.assign('one', 'renamed', '玄黄本元'), route)
        with self.assertRaises(ReleaseError):
            self.assign('two', 'original')

    def test_hidden_history(self):
        release = 'f' * 64
        (self.output / release).mkdir()
        entry = dict(workId='one', canonicalPath='/tech/original', aliases=['/tech/old'], feedId='original-feed')
        (self.output / release / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))
        self.db.execute('INSERT INTO site_release_receipts(release_id,article_count,settings_version) VALUES(?,1,1)', (release,))
        for slug in ['original', 'old']:
            with self.assertRaises(ReleaseError):
                self.assign('two', slug)
        self.assertEqual(self.assign('one', 'new'), ('/tech/original', 'original-feed'))

    def test_missing_history(self):
        self.db.execute('INSERT INTO site_release_receipts(release_id,article_count,settings_version) VALUES(?,1,1)', ('1' * 64,))
        with self.assertRaisesRegex(ReleaseError, '清单缺失'):
            self.assign('two', 'hello')
        self.assertEqual(self.db.execute('SELECT count(*) FROM assigned_public_routes').fetchone()[0], 0)

    def test_hidden_original(self):
        with self.assertRaises(ReleaseError):
            _assign_local_route(self.db, 'two', '科技｜观势知变', 'original', self.output,
                                {'one': {'href': '/tech/original'}})
