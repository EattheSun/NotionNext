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
        work, other = str(uuid4()), str(uuid4())
        with tempfile.TemporaryDirectory() as directory, patch.object(server, 'ROOT', Path(directory)):
            (server.ROOT/'data.js').write_text('items=[]')
            server.initialize()
            with server.database() as db:
                db.execute("INSERT INTO articles VALUES(?,'稿件','正文','draft')", (work,))
                db.execute("INSERT INTO articles VALUES(?,'另一篇','正文','draft')", (other,))
            with server.HTTPServer(('127.0.0.1', 0), server.Handler) as httpd, patch.object(server, 'PORT', httpd.server_port):
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                def request(method, path, body=None, version=0, mime='application/octet-stream'):
                    connection = http.client.HTTPConnection('127.0.0.1', server.PORT)
                    try:
                        connection.request(method, path, body, {'If-Match': str(version), 'Origin': f'http://127.0.0.1:{server.PORT}', 'Content-Type': mime})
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
                    options_url = '/api/article-cover-options'
                    expect = item['digest']
                    self.assertEqual(json.loads(request('GET', options_url)[1])[0]['uses'], 1)
                    reference = json.dumps({'digest': expect}).encode()
                    other_url = '/api/article-cover/' + other
                    status, reused = request('PUT', other_url, reference, mime='application/json')
                    self.assertEqual((status, json.loads(reused)['digest']), (200, expect))
                    self.assertEqual(request('PUT', other_url, reference, mime='application/json')[0], 409)
                    self.assertEqual(json.loads(request('GET', options_url)[1])[0]['uses'], 2)
                    status, payload = request('PUT',url,b'',version)
                    self.assertEqual((status,json.loads(payload)['digest']), (200,''))
                    self.assertEqual(request('GET','/preview-media/'+expect), (200, data))
                    self.assertEqual(json.loads(request('GET', options_url)[1])[0]['uses'], 1)
                    bad = json.dumps({'digest': 'a'*64}).encode()
                    self.assertEqual(request('PUT', other_url, bad, json.loads(reused)['version'], 'application/json')[0], 400)
                    with server.database() as db:
                        self.assertEqual(server.cover_store.current(db, work), json.loads(payload))
                finally:
                    httpd.shutdown()
