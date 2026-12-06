"""显式启用的本机真实 HEO 接收器重启验收。"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import isolated_sync_receiver
import public_sync
import site_release


@unittest.skipUnless(os.getenv('YUEZHAOLU_RESTART_TEST_BUNDLE'), '需要已生成的真实公开选集')
class RestartTest(unittest.TestCase):
    def test_reader_and_receipt_survive_restart(self):
        directory = Path(__file__).resolve().parent
        bundle = Path(os.environ['YUEZHAOLU_RESTART_TEST_BUNDLE']).resolve()
        candidate = site_release._candidate(directory)
        token = secrets.token_urlsafe(36)
        with socket.socket() as a, socket.socket() as b:
            a.bind(('127.0.0.1',0))
            b.bind(('127.0.0.1',0))
            control, reader = a.getsockname()[1], b.getsockname()[1]
        url = f'http://127.0.0.1:{control}'
        with tempfile.TemporaryDirectory() as root:
            for run in range(2):
                proc = subprocess.Popen([sys.executable, str(directory/'isolated_sync_receiver.py'),
                       str(candidate),root,'--control-port',str(control),'--reader-port',str(reader)],
                       env=dict(os.environ,YUEZHAOLU_SYNC_TOKEN=token),stderr=subprocess.DEVNULL)
                try:
                    for _ in range(80):
                        self.assertIsNone(proc.poll())
                        try:
                            state = public_sync.status(url,token)
                            break
                        except OSError:
                            time.sleep(.2)
                    else:
                        self.fail('隔离接收器未启动')
                    if run == 0:
                        self.assertFalse(state['verified'])
                        receipt = public_sync.send_release(bundle,url,token,None,1)
                    else:
                        self.assertEqual(state, receipt)
                    for path in ('/rss/feed.xml', '/rss/atom.xml', '/rss/feed.json'):
                        status, _, content, _ = isolated_sync_receiver.read(reader, path)
                        self.assertEqual((status, content), (200, (bundle/('public'+path)).read_bytes()))
                finally:
                    proc.terminate()
                    proc.wait(timeout=30)


class PointerTest(unittest.TestCase):
    def make_slot(self, root, name, release_id):
        slot = root/name
        bundle = slot/'bundle'
        data = {'scope':'isolated-publication','releaseId':release_id,'media':[]}
        for name in public_sync.filenames(data):
            path = bundle/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}')
        (bundle/'manifest.json').write_text(json.dumps(data))
        return slot

    def test_damaged_slot_is_rejected_before_start(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            release_id = 'a'*64
            slot = self.make_slot(root, 'heo-fixture', release_id)
            receiver = isolated_sync_receiver.Receiver(root, root, 0)
            receiver.persist(slot, dict(releaseId=release_id, generation=3, verified=True, articles=0))
            (slot/'bundle/lib/db/confirmed.json').write_text('[]')
            with self.assertRaisesRegex(ValueError, '文件发生变化'):
                receiver.restore()
            self.assertIsNone(receiver.active)

    def test_failed_bundle_sync_cannot_replace_verified_pointer(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            receiver = isolated_sync_receiver.Receiver(root, root, 0)
            previous = self.make_slot(root, 'heo-old', 'a'*64)
            candidate = self.make_slot(root, 'heo-new', 'b'*64)
            receiver.persist(previous, dict(releaseId='a'*64, generation=1, verified=True, articles=0))
            pointer = root/'verified.json'
            previous_pointer = pointer.read_bytes()
            actual_sync = receiver.sync_path

            def fail_file_sync(path):
                if path == candidate/'bundle/lib/db/confirmed.json':
                    raise OSError('fixture: bundle write failed')
                actual_sync(path)

            receipt = dict(releaseId='b'*64, generation=2, verified=True, articles=0)
            with patch.object(receiver, 'sync_path', side_effect=fail_file_sync):
                with self.assertRaisesRegex(OSError, 'bundle write failed'):
                    receiver.persist(candidate, receipt)
            self.assertEqual(pointer.read_bytes(), previous_pointer)

            with patch.object(receiver, 'sync_path', wraps=actual_sync) as sync:
                receiver.persist(candidate, receipt)
            synced = [call.args[0] for call in sync.call_args_list]
            self.assertEqual(synced[-3:], [candidate, root, root])
            self.assertLess(synced.index(candidate/'bundle/lib/db/confirmed.json'),
                            synced.index(candidate/'bundle/lib/db'))
            self.assertLess(synced.index(candidate/'bundle/lib/db'), synced.index(candidate/'bundle'))
            self.assertEqual(json.loads(pointer.read_bytes())['receipt'], receipt)

    def test_readback_rejects_withdrawn_media_and_stale_atom(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shared = '/media/'+'a'*64+'.jpg'
            withdrawn = '/media/'+'b'*64+'.jpg'
            media = lambda path: {'name': path, 'sha256': hashlib.sha256(path.encode()).hexdigest()}
            current, previous = root/'current', root/'previous'
            for bundle, records, manifest_media in (
                (current, [], [media(shared)]),
                (previous, [{'href': '/old-story', 'aliases': ['/alias']}], [media(shared), media(withdrawn)]),
            ):
                (bundle/'lib/db').mkdir(parents=True)
                (bundle/'lib/db/confirmed.json').write_text(json.dumps(records))
                (bundle/'manifest.json').write_text(json.dumps({'site': {}, 'media': manifest_media}))
            (current/'public/rss').mkdir(parents=True)
            for name in ('feed.xml', 'atom.xml', 'feed.json'):
                (current/'public/rss'/name).write_text(name)

            stale = {withdrawn, '/rss/atom.xml'}
            def read(_port, path):
                if path in stale:
                    return 200, None, b'stale', None
                if path in (withdrawn, '/old-story', '/alias'):
                    return 404, None, b'', None
                body = (current/('public'+path)).read_bytes() if path.startswith('/rss/') else path.encode()
                return 200, None, body, None

            with patch.object(isolated_sync_receiver, 'read', side_effect=read):
                with self.assertRaisesRegex(ValueError, '已撤回的地址或媒体仍可访问'):
                    isolated_sync_receiver.check(0, current, previous)
                stale.remove(withdrawn)
                with self.assertRaisesRegex(ValueError, '/rss/atom.xml'):
                    isolated_sync_receiver.check(0, current, previous)
                stale.clear()
                self.assertEqual(isolated_sync_receiver.check(0, current, previous), 0)
