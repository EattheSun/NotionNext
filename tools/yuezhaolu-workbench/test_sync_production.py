import base64
from email.message import Message
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import isolated_sync_receiver
import public_sync


def release_payload(release_id, generation, previous):
    manifest = dict(scope='isolated-publication', releaseId=release_id, entries=[], site={}, media=[])
    content = {name: b'[]' for name in public_sync.filenames(manifest)}
    content['manifest.json'] = json.dumps(manifest).encode()
    files = {name: dict(sha256=hashlib.sha256(data).hexdigest(), data=base64.b64encode(data).decode())
             for name, data in content.items()}
    return dict(releaseId=release_id, generation=generation, expectedPrevious=previous, files=files)


class ProductionSyncTest(unittest.TestCase):
    def test_reader_exit_escapes_control_loop_for_service_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder)
            for relative in ('.next/BUILD_ID', 'node_modules/next/dist/bin/next'):
                file = runtime/relative
                file.parent.mkdir(parents=True)
                file.touch()
            receiver = isolated_sync_receiver.ProductionReceiver(runtime, runtime, 100)
            proc = Mock()
            proc.poll.return_value = None
            active = (100, proc, {}, runtime)

            def tick(server):
                server.service_actions()  # Bootstrap with no reader.
                receiver.active = active
                server.service_actions()  # A running reader keeps serving.
                proc.poll.return_value = -9
                server.service_actions()

            server = isolated_sync_receiver.ThreadingHTTPServer
            with patch.object(server, 'server_bind'), patch.object(server, 'server_activate'), \
                 patch.object(server, 'serve_forever', tick), patch.object(receiver, 'stop') as stop:
                with self.assertRaisesRegex(RuntimeError, '生产读者进程已退出'):
                    isolated_sync_receiver.serve(receiver, 'unused-test-token', 0)
                stop.assert_called_once_with(active)

    def test_formal_public_confirmation_requires_new_version_and_no_store(self):
        release_id = 'a'*64
        response = Mock(status=200)
        response.headers = Message()
        response.headers['X-Yuezhaolu-Release'] = release_id
        response.headers['Cache-Control'] = 'private'
        response.headers['Cache-Control'] = 'no-store'
        with patch.object(public_sync, 'build_opener') as build:
            opener = build.return_value
            opener.open.return_value.__enter__.return_value = response
            self.assertTrue(public_sync.public_release_matches(release_id))
            requests = [call.args[0] for call in opener.open.call_args_list]
            self.assertEqual([request.full_url for request in requests],
                             ['https://yuezhaolu.com/', 'https://yuezhaolu.com/archive',
                              'https://yuezhaolu.com/rss/feed.json'])
            self.assertTrue(all(request.get_method() == 'HEAD' and not request.has_header('Authorization')
                                for request in requests))
            invalid_headers = (
                ('Age', '18'), ('Cache-Control', 's-maxage=60'),
                ('Cache-Control', 'stale-while-revalidate=60'),
                ('Cache-Control', 'public'), ('X-Yuezhaolu-Release', release_id),
                ('X-Yuezhaolu-Release', 'b'*64),
            )
            for name, value in invalid_headers:
                with self.subTest(name=name, value=value):
                    valid = response.headers
                    response.headers = Message()
                    for key, old_value in valid.items():
                        response.headers[key] = old_value
                    response.headers[name] = value
                    self.assertFalse(public_sync.public_release_matches(release_id))
                    response.headers = valid
            response.headers['Age'] = '0'
            self.assertTrue(public_sync.public_release_matches(release_id))
            response.headers['Age'] = '0'
            self.assertFalse(public_sync.public_release_matches(release_id))
            del response.headers['Age']
            del response.headers['Cache-Control']
            response.headers['Cache-Control'] = 's-maxage=0'
            self.assertFalse(public_sync.public_release_matches(release_id))
            response.headers['Cache-Control'] = 'no-store'
            self.assertTrue(public_sync.public_release_matches(release_id))
            response.headers.replace_header('X-Yuezhaolu-Release', 'b'*64)
            self.assertFalse(public_sync.public_release_matches(release_id))

    def test_readback_requires_release_header_and_no_store(self):
        release_id = 'a'*64
        headers = {'X-Yuezhaolu-Release': 'b'*64, 'Cache-Control': 'no-store'}
        response = Mock(status=200)
        response.getheader.side_effect = headers.get
        response.read.return_value = b'body'
        with patch.object(isolated_sync_receiver.http.client, 'HTTPConnection') as connect:
            connect.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(ValueError, '读者回读版本不一致'):
                isolated_sync_receiver.read(100, '/', release_id=release_id)
            headers.update({'X-Yuezhaolu-Release': release_id, 'Cache-Control': 'public'})
            with self.assertRaisesRegex(ValueError, '公开快照响应缺少禁止缓存'):
                isolated_sync_receiver.read(100, '/', release_id=release_id)
            headers.update({'Cache-Control': 'private, no-store'})
            self.assertEqual(isolated_sync_receiver.read(100, '/', release_id=release_id)[2], b'body')

    def test_failed_preview_keeps_pointer_and_success_reuses_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            runtime, state = root/'app', root/'state'
            build = runtime/'.next/BUILD_ID'
            cli = runtime/'node_modules/next/dist/bin/next'
            for file in (build, cli):
                file.parent.mkdir(parents=True)
                file.write_text('fixture')
            state.mkdir()

            receiver = isolated_sync_receiver.ProductionReceiver(runtime, state, 100)
            permanent = Mock()
            permanent.poll.return_value = None
            ephemeral = Mock()
            staged = []

            def start(directory, port, log_path):
                if directory == state:
                    return permanent
                self.assertNotEqual(directory, state)
                marker = json.loads((directory/'verified.json').read_text())
                manifest = directory/marker['slot']/'bundle'/'manifest.json'
                self.assertEqual(marker['receipt']['releaseId'], json.loads(manifest.read_text())['releaseId'])
                staged.append(marker['receipt']['releaseId'])
                return ephemeral

            first, rejected, next_release = ('a'*64, 'b'*64, 'c'*64)
            # 驱动真实收包和指针逻辑，HTTP 及进程由测试替身控制。
            with patch.object(receiver, 'start_reader', side_effect=start) as launch, \
                 patch.object(receiver, 'stop') as stop, \
                 patch.object(isolated_sync_receiver.socket, 'socket') as reserve, \
                 patch.object(isolated_sync_receiver, 'check', side_effect=[0, ValueError('回读失败'), 0, 0]):
                reserve.return_value.__enter__.return_value.getsockname.return_value = ('127.0.0.1', 101)
                receipt = receiver.receive(release_payload(first, 1, None))
                before = (state/'verified.json').read_bytes()
                self.assertEqual(receiver.active[1], permanent)

                stale = release_payload(rejected, 3, first)
                stale['expectedPreviousGeneration'] = 0
                with self.assertRaisesRegex(ValueError, '接收器版本冲突'):
                    receiver.receive(stale)
                self.assertEqual(receiver.status(), receipt)
                self.assertEqual((state/'verified.json').read_bytes(), before)

                with self.assertRaisesRegex(ValueError, '回读失败'):
                    receiver.receive(release_payload(rejected, 2, first))
                self.assertEqual((state/'verified.json').read_bytes(), before)
                self.assertEqual(receiver.status(), receipt)
                self.assertEqual(receiver.active[1], permanent)

                delta = release_payload(next_release, 3, first)
                stylesheet = 'styles/workbench-article.css'
                previous_stylesheet = receiver.active[3]/stylesheet
                entry = delta['files'][stylesheet]
                entry.pop('data')
                entry['reuse'] = True

                entry['sha256'] = '0'*64
                with self.assertRaises(isolated_sync_receiver.PreviousFileUnavailable):
                    receiver.receive(delta)
                self.assertEqual((state/'verified.json').read_bytes(), before)
                self.assertEqual(receiver.status(), receipt)

                entry['sha256'] = hashlib.sha256(b'[]').hexdigest()
                result = receiver.receive(delta)
                current_stylesheet = receiver.active[3]/stylesheet
                self.assertEqual(current_stylesheet.read_bytes(), previous_stylesheet.read_bytes())
                self.assertNotEqual(current_stylesheet.stat().st_ino, previous_stylesheet.stat().st_ino)
                self.assertEqual(staged, [first, rejected, next_release])
                self.assertEqual(json.loads((state/'verified.json').read_bytes())['receipt'], result)
                self.assertEqual(receiver.active[1], permanent)
                self.assertEqual([call for call in launch.call_args_list if call.args[0] == state],
                                 [unittest.mock.call(state, 100, state/'reader.log')])
                self.assertTrue(all(call.args[0][1] is ephemeral for call in stop.call_args_list))

                restarted = isolated_sync_receiver.ProductionReceiver(runtime, state, 100)
                with patch.object(restarted, 'start_reader', return_value=permanent):
                    restarted.restore()
                self.assertEqual(restarted.status(), result)
