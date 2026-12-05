"""显式启用的本机真实 HEO 接收器重启验收。"""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest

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
                    status, _, content, _ = isolated_sync_receiver.read(reader,'/rss/feed.json')
                    self.assertEqual((status, content), (200,(bundle/'public/rss/feed.json').read_bytes()))
                finally:
                    proc.terminate()
                    proc.wait(timeout=30)


class PointerTest(unittest.TestCase):
    def test_damaged_slot_is_rejected_before_start(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            slot = root/'heo-fixture'
            bundle = slot/'bundle'
            data = {'scope':'isolated-publication','releaseId':'a'*64,'media':[]}
            for name in public_sync.filenames(data):
                p = bundle/name
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_text('{}')
            (bundle/'manifest.json').write_text(json.dumps(data))
            receiver = isolated_sync_receiver.Receiver(root,root,0)
            receiver.persist(slot,dict(releaseId=data['releaseId'],generation=3,verified=True,articles=0))
            (bundle/'lib/db/confirmed.json').write_text('[]')
            with self.assertRaisesRegex(ValueError,'文件发生变化'):
                receiver.restore()
            self.assertIsNone(receiver.active)
