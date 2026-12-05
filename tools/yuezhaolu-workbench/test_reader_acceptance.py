import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from urllib.request import Request

from reader_acceptance import OriginAddressHandler, SameOriginRedirect, audit, checklist, route_url, standby_origin


class ReaderAcceptanceTest(unittest.TestCase):
    def test_standby_host(self):
        self.assertEqual(standby_origin('Backup.Example.Org'), 'https://backup.example.org')
        for value in ('yuezhaolu.com', 'WWW.yuezhaolu.com', 'a@b.example', 'backup.example/a',
                      'http://backup.example', 'backup.example:8080', 'backup.example?q=x', '127.0.0.1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                standby_origin(value)

    def test_origin_ip_preserves_tls_hostname(self):
        handler = OriginAddressHandler('192.0.2.10')
        request = Request('https://yuezhaolu.com/')
        socket_connection = Mock()
        tls_context = Mock()

        def open_connection(factory, req):
            connection = factory(req.host, context=tls_context, timeout=4)
            connection.connect()

        with patch.object(handler, 'do_open', side_effect=open_connection), patch(
            'reader_acceptance.socket.create_connection', return_value=socket_connection
        ) as connect:
            handler.https_open(request)

        connect.assert_called_once_with(('192.0.2.10', 443), 4, None)
        tls_context.wrap_socket.assert_called_once_with(socket_connection, server_hostname='yuezhaolu.com')

    def test_same_origin_only(self):
        base='https://yuezhaolu.com'
        self.assertEqual(route_url(base,'/分类?q=文章'), 'https://yuezhaolu.com/%E5%88%86%E7%B1%BB?q=%E6%96%87%E7%AB%A0')
        for target in ('https://example.com', '//other.host/image', '/%2Fevil.example', '/%5Cevil.example', 'http://yuezhaolu.com/'):
            with self.assertRaises(ValueError):
                route_url(base,target)

    def test_redirects_never_reach_another_origin(self):
        request = Request('https://yuezhaolu.com/old')
        policy = SameOriginRedirect('https://yuezhaolu.com')
        moved = policy.redirect_request(request, None, 302, 'Found', {}, 'https://yuezhaolu.com/new')
        self.assertEqual(moved.full_url, 'https://yuezhaolu.com/new')
        for target in ('https://example.com/a', 'https://yuezhaolu.com:8443/a', 'http://yuezhaolu.com/a'):
            with self.assertRaises(ValueError):
                policy.redirect_request(request, None, 302, 'Found', {}, target)

    def test_network_and_parse_failures_are_per_path(self):
        expected = dict(releaseId='a'*64,works=[],media=[],feeds=[],homeOrder=[],pageSizes=[0],pageCases=[])
        requested=[]
        def fetch(path):
            requested.append(path)
            if path == '/':
                raise TimeoutError('慢服务')
            if path == '/sitemap.xml':
                return 200, b'invalid xml'
            return 404, b'not found'
        report=audit(expected,fetch,workers=1)
        self.assertFalse(report['passed'])
        failure={r['path']:r for r in report['checks'] if 'error' in r}
        self.assertIn('/',failure)
        self.assertIn('/sitemap.xml',failure)
        self.assertIn('/moon-unregistered-page-9157',requested)

    def test_sitemap_checks_encoded_canonical_urls_and_domain(self):
        expected = dict(releaseId='a'*64, works=[dict(canonical='/新分类/小记', routes=[], title='小记')],
                        feeds=[], media=[], homeOrder=[], pageSizes=[0])
        paths = ['/', '/archive', '/category', '/tag', '/search', '/rss/feed.xml', '/新分类/小记']
        for host, should_pass in [('https://yuezhaolu.com', True), ('https://example.org', False)]:
            urls = [route_url(host, path) for path in paths]
            payload = ('<urlset>' + ''.join('<url><loc>' + url + '</loc></url>' for url in urls)
                       + '</urlset>').encode()
            report = audit(expected, lambda path: (200, payload) if path == '/sitemap.xml'
                           else (404, b''), workers=1)
            result = next(row for row in report['checks'] if row['path'] == '/sitemap.xml')
            self.assertEqual(result['passed'], should_pass)

    def test_missing_or_mismatched_expected_inventories(self):
        with tempfile.TemporaryDirectory() as temporary:
            p=Path(temporary)/'checklist.json'
            p.write_text(json.dumps(dict(releaseId='a'*64,works=[],media=[],feeds=[],homeOrder=['extra'],pageSizes=[1])))
            with self.assertRaises(ValueError):
                checklist(p)

if __name__=='__main__':
    unittest.main()
