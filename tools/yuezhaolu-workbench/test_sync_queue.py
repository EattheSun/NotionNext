"""验证同步的事务边界、失败重试、重启、并发编辑与撤下。"""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import fcntl
import os
import uuid

import local_server as s
import sync_queue as q


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.root_patch = patch.object(s, 'ROOT', self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        (self.root/'data.js').write_text('items=[]')
        self.key = str(uuid.uuid4())
        self.metadata = patch.object(s.site_release, '_metadata', return_value=({}, {}, {}))
        self.metadata.start()
        self.addCleanup(self.metadata.stop)
        s.initialize()
        self.target = q.SyncTarget('http://127.0.0.1:12345', 'test-only-token', 'isolated')
        self.release = 'b'*64
        self.built = []
        self.sent = []

    def insert(self, sql, params=()):
        with closing(s.database()) as db, db:
            db.execute(sql, params)

    def state(self):
        with closing(s.database()) as db:
            return q.status(db, self.target)

    def build(self, db):
        self.built.append(1)
        return self.release

    def send(self, release, generation):
        self.sent.append((release, generation))

    def test_saved_receipt_must_match_receiver(self):
        config = self.target
        self.insert("""UPDATE public_sync_queue SET generation=2, verified=2,
                       phase='verified', previous_receipt=?""", (self.release,))
        saved = self.state()
        remote = dict(releaseId=self.release, generation=2, verified=True)
        with patch.object(q.public_sync, 'status', return_value=remote) as read:
            self.assertEqual(q.confirm_reader(saved, config), saved)
            read.assert_called_once_with(config.endpoint, config.token, timeout=4)
            read.return_value = dict(remote, releaseId='c'*64, generation=3)
            self.assertEqual(q.confirm_reader(saved, config)['state'], 'changed')
            read.return_value = dict(remote, generation=4)
            self.assertEqual(q.confirm_reader(saved, config)['state'], 'changed')
            read.return_value = dict(remote, verified=False)
            self.assertEqual(q.confirm_reader(saved, config)['state'], 'changed')
            read.side_effect = TimeoutError()
            self.assertEqual(q.confirm_reader(saved, config)['state'], 'unreachable')
            read.reset_mock()
            self.assertEqual(q.confirm_reader(dict(saved, state='pending'), config)['state'], 'pending')
            read.assert_not_called()
        self.assertEqual(self.state(), saved)

    def test_production_requires_public_match_before_recording_receipt(self):
        target = self.target._replace(name='production')
        remote = dict(releaseId=self.release, generation=1, verified=True)
        self.insert("UPDATE public_sync_queue SET generation=1, phase='pending'")
        with patch.object(q, 'configuration', return_value=target), \
             patch.object(q, 'start') as worker, \
             patch.object(q.public_sync, 'status', return_value=remote), \
             patch.object(q.public_sync, 'send_release') as upload, \
             patch.object(q.public_sync, 'public_release_matches', return_value=False) as public:
            s.start_isolated_sync()
            send = worker.call_args.args[3]
            self.assertTrue(q.process(s.database, self.build, send))
            self.assertEqual(self.state()['state'], 'failed')
            self.assertEqual(self.state()['verifiedGeneration'], 0)
            self.insert("UPDATE public_sync_queue SET retry_at=0")
            public.return_value = True
            self.assertTrue(q.process(s.database, self.build, send))
            self.assertEqual(self.state()['state'], 'verified')
            self.assertEqual(self.state()['verifiedGeneration'], 1)
            upload.assert_not_called()
            with closing(s.database()) as db:
                saved = q.status(db, target)
            self.assertEqual(saved['target'], 'production')
            self.assertEqual(q.confirm_reader(saved, target), saved)
            public.assert_called_with(self.release, paths=('/',))
            public.return_value = False
            self.assertEqual(q.confirm_reader(saved, target)['state'], 'changed')
            public.side_effect = TimeoutError()
            self.assertEqual(q.confirm_reader(saved, target)['state'], 'unreachable')

    def test_pending_formal_save_cannot_override_a_receiver_rollback(self):
        target = self.target._replace(name='production')
        previous = 'a'*64
        rolled_back = dict(releaseId=previous, generation=4, verified=True,
                           generationGuard=q.public_sync.GENERATION_GUARD)
        self.insert("""UPDATE public_sync_queue SET generation=8, verified=2,
                       previous_receipt=?, phase='pending'""", (previous,))
        with patch.object(q, 'configuration', return_value=target), \
             patch.object(q, 'start') as worker, \
             patch.object(q.public_sync, 'status', return_value=rolled_back) as read, \
             patch.object(q.public_sync, 'send_release') as upload:
            s.start_isolated_sync()
            send = worker.call_args.args[3]
            self.assertTrue(q.process(s.database,self.build,send))
            self.assertEqual(self.state()['state'], 'changed')
            self.assertEqual(self.state()['verifiedGeneration'], 2)
            upload.assert_not_called()

            # 可核对、尚未被外部更改的前序才能作为提交条件。
            acknowledged = dict(rolled_back, generation=2)
            read.side_effect = [acknowledged, dict(acknowledged, releaseId=self.release, generation=8)]
            self.insert("UPDATE public_sync_queue SET retry_at=0")
            with patch.object(q.public_sync, 'public_release_matches', return_value=True):
                self.assertTrue(q.process(s.database,self.build,send))
            self.assertEqual(upload.call_args.kwargs['expected_generation'], 2)
            self.assertEqual(self.state()['state'], 'verified')

    def test_new_save_can_follow_an_accepted_release_still_waiting_for_public_readback(self):
        target = self.target._replace(name='production')
        first, accepted = 'a'*64, self.release
        receiver = dict(releaseId=first, generation=1, verified=True,
                        generationGuard=q.public_sync.GENERATION_GUARD)
        self.insert("""UPDATE public_sync_queue SET generation=2, verified=1,
                       previous_receipt=?, phase='pending'""", (first,))

        def upload(_bundle, _endpoint, _token, *, generation, expected_previous, expected_generation, **_):
            self.assertEqual(expected_previous, receiver['releaseId'])
            self.assertEqual(expected_generation, receiver['generation'])
            if generation == 3:
                raise ConnectionError('接收端尚未收到这次请求')
            receiver.update(releaseId=self.release, generation=generation)

        with patch.object(q, 'configuration', return_value=target), \
             patch.object(q, 'start') as worker, \
             patch.object(q.public_sync, 'status', side_effect=lambda *a, **k: receiver.copy()), \
             patch.object(q.public_sync, 'send_release', side_effect=upload), \
             patch.object(q.public_sync, 'public_release_matches', side_effect=[False, True]):
            s.start_isolated_sync()
            send = worker.call_args.args[3]
            self.assertTrue(q.process(s.database,self.build,send))
            self.assertEqual((receiver['releaseId'], receiver['generation']), (accepted, 2))
            self.assertEqual(self.state()['verifiedGeneration'], 1)
            self.release = 'c'*64
            self.insert("UPDATE public_sync_queue SET generation=3, phase='pending', retry_at=0")
            self.assertTrue(q.process(s.database,self.build,send))
            self.assertEqual(self.state()['state'], 'failed')
            self.release = 'd'*64
            self.insert("UPDATE public_sync_queue SET generation=4, phase='pending', retry_at=0")
            self.assertTrue(q.process(s.database,self.build,send))
            self.assertEqual(self.state()['verifiedGeneration'], 4)
            self.assertEqual((receiver['releaseId'], receiver['generation']), (self.release, 4))

    def test_operator_aligns_only_the_current_local_receiver_and_public_release(self):
        target = self.target._replace(name='production')
        remote = dict(releaseId=self.release, generation=6, articles=2, verified=True,
                      generationGuard=q.public_sync.GENERATION_GUARD)
        self.insert("UPDATE public_sync_queue SET generation=9, phase='pending'")
        before = self.state()

        def build(db):
            db.execute("INSERT INTO articles VALUES(?,?,?,?)", (self.key,'临时','稿件','draft'))
            return dict(releaseId=self.release, articleCount=2)

        with patch.object(q, 'configuration', return_value=target), \
             patch.object(s, 'build_sync_release', side_effect=build), \
             patch.object(q.public_sync, 'status', return_value=remote) as read, \
             patch.object(q.public_sync, 'public_release_matches', return_value=False) as public, \
             patch.object(q.public_sync, 'send_release') as upload:
            with self.assertRaisesRegex(ValueError, '本地当前公开选集'):
                s.confirm_sync_base('a'*64)
            read.assert_not_called()
            with self.assertRaisesRegex(ValueError, '公网读者'):
                s.confirm_sync_base(self.release)
            self.assertEqual(self.state(), before)
            with closing(s.database()) as db:
                self.assertIsNone(db.execute('SELECT id FROM articles').fetchone())

            public.return_value = True
            read.side_effect = [remote, dict(remote, generation=7)]
            with self.assertRaisesRegex(ValueError, '对齐期间'):
                s.confirm_sync_base(self.release)
            self.assertEqual(self.state(), before)

            read.side_effect = [remote, remote]
            result = s.confirm_sync_base(self.release)
            self.assertEqual((result['generation'], result['verifiedGeneration'], result['state']), (6, 6, 'verified'))
            self.assertEqual(result['releaseId'], self.release)
            self.assertFalse(q.process(s.database, self.build, self.send))
            upload.assert_not_called()

    def test_sync_base_alignment_requires_the_worker_to_release_its_lock(self):
        with (self.root/q.SYNC_LOCK_FILE).open('a') as lock, \
             patch.object(q, 'configuration', return_value=self.target._replace(name='production')), \
             patch.object(s, 'build_sync_release') as build:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, '同步进程正在运行'):
                s.confirm_sync_base(self.release)
            build.assert_not_called()

    def test_sync_requires_one_explicit_loopback_target(self):
        isolated = {'YUEZHAOLU_ISOLATED_SYNC_URL': self.target.endpoint,
                    'YUEZHAOLU_ISOLATED_SYNC_TOKEN': self.target.token}
        production = {'YUEZHAOLU_PRODUCTION_SYNC_URL': self.target.endpoint,
                      'YUEZHAOLU_PRODUCTION_SYNC_TOKEN': self.target.token}
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(q.configuration())
            os.environ.update(isolated)
            self.assertEqual(q.configuration(), self.target)
            os.environ.update(production)
            self.assertIsNone(q.configuration())
        with patch.dict(os.environ, production, clear=True):
            self.assertEqual(q.configuration(), self.target._replace(name='production'))
            os.environ['YUEZHAOLU_PRODUCTION_SYNC_URL'] = 'https://yuezhaolu.com/'
            self.assertIsNone(q.configuration())

    def test_atomic_retry_and_concurrent_edit(self):
        self.insert("INSERT INTO articles VALUES(?,?,?,?)", (self.key,'测试','稿件','draft'))
        self.assertEqual(self.state()['generation'],0)
        with closing(s.database()) as db:
            db.execute("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,'live','','',3)", (self.key,))
            db.rollback()
        self.assertEqual(self.state()['generation'],0)
        self.insert("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,'live','','',3)", (self.key,))
        fail = lambda *args: (_ for _ in ()).throw(ConnectionError())
        q.process(s.database, self.build, fail)
        self.assertEqual(self.state()['state'],'failed')
        self.insert("UPDATE public_sync_queue SET retry_at=0")
        s.initialize()
        def send_and_edit(release,generation):
            self.send(release,generation)
            self.insert("UPDATE articles SET body='新文' WHERE id=?", (self.key,))
        q.process(s.database,self.build,send_and_edit)
        self.assertEqual(self.state()['state'],'pending')
        q.process(s.database,self.build,self.send)
        self.assertEqual((len(self.built), self.sent), (2, [(self.release,1),(self.release,2)]))
        self.assertEqual(self.state()['verifiedGeneration'],2)
        self.assertFalse(q.process(s.database,self.build,self.send))

    def test_restricted_and_empty_publication(self):
        real = Path(s.__file__).resolve().parent
        (self.root/'隔离发布包.cjs').symlink_to(real/'隔离发布包.cjs')
        self.insert("INSERT INTO articles VALUES(?,?,?,?)",(self.key,'测试','公开正文','ready'))
        self.insert("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,'live','','',3)",(self.key,))
        def generate(db):
            result = s.site_release.generate(db, self.root, s.site_settings(db), s.publication_fields, s.freeze_preview,
                candidate=s.site_release._candidate(real), output=self.root/'output', allow_empty_preview=True, exclude_restricted=True)
            return result['releaseId']
        def entries():
            self.assertTrue(q.process(s.database, generate, self.send))
            self.assertEqual(self.state()['state'],'verified')
            bundle = self.root/'output'/self.state()['releaseId']
            return json.loads((bundle/'manifest.json').read_text())['entries']
        self.assertEqual(len(entries()),1)
        self.insert('INSERT INTO restricted_articles VALUES(?)',(self.key,))
        self.assertEqual(entries(),[])
        self.insert('DELETE FROM restricted_articles WHERE id=?',(self.key,))
        self.assertEqual(len(entries()),1)
        self.insert("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,'hidden','','',3)",(self.key,))
        self.assertEqual(entries(),[])
