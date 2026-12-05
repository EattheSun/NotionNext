"""封面回环 HTTP 测试，仅使用临时稿件。"""
import hashlib
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4
from PIL import Image

import local_server as server


class CoverTest(unittest.TestCase):
    def test_cover_lifecycle(self):
        work = str(uuid4())
        with tempfile.TemporaryDirectory() as directory, patch.object(server, 'ROOT', Path(directory)):
            (server.ROOT/'data.js').write_text('items=[]')
            server.initialize()
            with server.database() as db:
                db.execute("INSERT INTO articles VALUES(?,'稿件','正文','draft')", (work,))
            with server.HTTPServer(('127.0.0.1', 0), server.Handler) as httpd, patch.object(server, 'PORT', httpd.server_port):
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                def request(method, path, body=None, version=0):
                    connection = http.client.HTTPConnection('127.0.0.1', server.PORT)
                    try:
                        connection.request(method, path, body, {'If-Match': str(version), 'Origin': f'http://127.0.0.1:{server.PORT}'})
                        response = connection.getresponse()
                        return response.status, response.read()
                    finally:
                        connection.close()
                url = '/api/article-cover/' + work
                try:
                    version = 0
                    for color in ['red', 'blue']:
                        buf = io.BytesIO()
                        Image.new('RGB', (10, 10), color).save(buf, 'PNG')
                        data = buf.getvalue()
                        status, payload = request('PUT', url, data, version)
                        self.assertEqual(status, 200)
                        item = json.loads(payload)
                        self.assertEqual(item['digest'], hashlib.sha256(data).hexdigest())
                        self.assertEqual(request('GET','/preview-media/'+item['digest']), (200, data))
                        self.assertEqual(request('PUT',url,b'',version)[0], 409)
                        version = item['version']
                    self.assertEqual(request('PUT',url,b'corrupt',version)[0], 400)
                    status, payload = request('PUT',url,b'',version)
                    self.assertEqual((status,json.loads(payload)['digest']), (200,''))
                    with server.database() as db:
                        self.assertEqual(server.cover_store.current(db, work), json.loads(payload))
                finally:
                    httpd.shutdown()
