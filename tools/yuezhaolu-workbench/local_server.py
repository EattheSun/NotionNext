"""月昭录官网本地编辑服务。"""
import argparse
from contextlib import closing
import fcntl
import json
import re
import sqlite3
import sys
import hashlib
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, urljoin
from functools import lru_cache
import mimetypes
import sync_queue
import cover_store
import editable_document
import site_release
import site_navigation
import public_sync

ROOT = Path(__file__).resolve().parent
PORT = 18763
SYNC_OUTPUT_NAME = '月昭录官网隔离发布'
sys.path.insert(0, str(ROOT.parents[1] / "01-总资料" / "排版主题"))
from article_statement import statement_html, strip_statement

SITE_DEFAULTS = {"TITLE": "月昭录", "DESCRIPTION": "月昭的个人博客", "AUTHOR": "月昭", "BIO": site_release.DEFAULT_BIO, "HEO_POST_LIST_COVER": "true",
                 "HEO_HERO_RECOMMEND_POST_TAG": "推荐", "HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME": "false", "POSTS_PER_PAGE": "12", "POSTS_SORT_BY": "manual",
                 "BEI_AN": "粤ICP备2026195796号-2", "BEI_AN_LINK": "https://beian.miit.gov.cn/", "BEI_AN_GONGAN": "", "CONTACT_EMAIL": "", "SITE_NOTICE": "", "CUSTOM_RIGHT_CLICK_CONTEXT_MENU": "false"}
SITE_LIMITS = {"TITLE": 80, "DESCRIPTION": 500, "AUTHOR": 80, "BIO": 120, "HEO_POST_LIST_COVER": 5,
               "HEO_HERO_RECOMMEND_POST_TAG": 80, "HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME": 5, "POSTS_PER_PAGE": 16, "POSTS_SORT_BY": 6,
               "BEI_AN": 120, "BEI_AN_LINK": 2048, "BEI_AN_GONGAN": 120, "CONTACT_EMAIL": 254, "SITE_NOTICE": 1000, "CUSTOM_RIGHT_CLICK_CONTEXT_MENU": 5}

def site_settings(db):
    row = db.execute("SELECT version, values_json FROM site_settings_versions ORDER BY version DESC LIMIT 1").fetchone()
    return {"version": row['version'], "values": {**SITE_DEFAULTS, **json.loads(row['values_json'])}} if row else {"version": 0, "values": SITE_DEFAULTS}

def current_article_metadata(db, article_id):
    works, baseline, _ = site_release._metadata(ROOT, site_release._candidate(ROOT))
    work = works.get(article_id, {})
    inherited = {'category': work.get('category', ''), **baseline.get(work.get('notionId'), {})}
    result = site_release.article_metadata(db, article_id, inherited)
    result['publishDate'] = publication_day(db, article_id, result, inherited, work)
    row = db.execute("SELECT title FROM articles WHERE id=?", (article_id,)).fetchone()
    result["title"] = website_title(db, article_id, row["title"])
    return result


def publication_day(db, article_id, fields, inherited, work):
    day = fields['publishDateOverride'] or inherited.get('publishDate') or work.get('date')
    if not day:
        day = db.execute("SELECT MIN(checked) FROM publication_events WHERE id=? AND status='live'",
                         (article_id,)).fetchone()[0]
    return (day or '')[:10]


def saved_metadata_options(db):
    catalog = ROOT / '90-工作计划' / 'Notion恢复-分类标签选项.json'
    source = json.loads(catalog.read_text(encoding='utf-8')) if catalog.is_file() else {}
    categories = {option['name'] for option in source.get('category', [])}
    tags = {option['name'] for option in source.get('tags', [])}
    for category, encoded_tags in db.execute("SELECT DISTINCT category,tags FROM article_metadata_versions"):
        if category:
            categories.add(category)
        tags.update(json.loads(encoded_tags))
    return dict(categories=sorted(categories), tags=sorted(tags))


def website_title(db, article_id, original):
    row = db.execute("SELECT website_title FROM article_metadata_versions WHERE id=? ORDER BY version DESC LIMIT 1", (article_id,)).fetchone()
    return row[0] if row and row[0] is not None else original


def localize_notion_attachments(body):
    if 'notion-file-block://' not in body:
        return body
    folder = ROOT / '90-工作计划' / 'Notion恢复-附件原件'
    catalog = folder / '附件核对.json'
    if not catalog.is_file():
        return body
    assets = {row['reference']: row['file'] for row in json.loads(catalog.read_text())}

    def replace(match):
        filename = assets.get(match[2], '')
        if not re.fullmatch(r'[a-f0-9]{64}\.(?:png|jpg|pdf)', filename) or not (folder / filename).is_file():
            return match[0]
        url = '/90-工作计划/Notion恢复-附件原件/' + filename
        if filename.endswith(('.png', '.jpg')):
            return '<img src="' + url + '" alt="文章配图">'
        return '<a href="' + url + '">打开 PDF 附件</a>'

    return re.sub(r'<(image|file|pdf) source="(notion-file-block://[^"]+)"\s*/>', replace, body)


def database():
    db = sqlite3.connect(ROOT / "官网文章.sqlite3")
    db.row_factory = sqlite3.Row
    return db

def initialize():
    with database() as db:
        cover_store.initialize(db)
        site_release.initialize(db)
        site_navigation.initialize(db)
        db.execute("CREATE TABLE IF NOT EXISTS site_settings_versions(version INTEGER PRIMARY KEY, values_json TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS articles(id TEXT PRIMARY KEY,title TEXT,body TEXT,status TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS revisions(version INTEGER PRIMARY KEY,id TEXT,title TEXT,body TEXT,status TEXT,saved_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        db.execute("CREATE TABLE IF NOT EXISTS historical_routes(id TEXT PRIMARY KEY,historicalUrl TEXT,routeEvidence TEXT,checkedStatus TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS article_order(id TEXT PRIMARY KEY,position INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS preview_versions(id TEXT, version TEXT, manifest TEXT NOT NULL, PRIMARY KEY(id,version))")
        db.execute("CREATE TABLE IF NOT EXISTS preview_media(digest TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS local_previews(id TEXT PRIMARY KEY, manifest TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS publication_events(
            sequence INTEGER PRIMARY KEY, id TEXT NOT NULL, status TEXT NOT NULL,
            evidence TEXT NOT NULL, checked TEXT DEFAULT CURRENT_TIMESTAMP, digest TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS publication_by_article ON publication_events(id,sequence)")
        if "rule_version" not in {r[1] for r in db.execute("PRAGMA table_info(publication_events)")}:
            db.execute("ALTER TABLE publication_events ADD COLUMN rule_version INTEGER DEFAULT 1")
        rows = json.loads((ROOT / 'data.js').read_text().split('=', 1)[1].strip().rstrip(';'))
        for row in rows:
            if row['source'] in ('正式站 RSS 全文', '原博客数据库本地导出'):
                db.execute("INSERT OR IGNORE INTO articles VALUES(?,?,?,?)", (row['id'],row['title'],row['body'],'draft'))
                source_id = row.get('notionId','')
                if re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',source_id):
                    url = 'https://yuezhaolu.com/article/' + source_id
                    evidence = 'RSS 原始地址' if row.get('url') == url else '历史文章 ID 与官网路由规则'
                    db.execute("INSERT OR IGNORE INTO historical_routes VALUES(?,?,?,?)",(row['id'],url,evidence,'2026-12-01 快照记录：404'))

        historical = ROOT / '90-工作计划' / '原线上发布属性基准.json'
        if historical.is_file():
            baseline = json.loads(historical.read_text())
            for event in db.execute("""SELECT e.sequence,e.id FROM publication_events e
                LEFT JOIN publication_property_checks p ON p.sequence=e.sequence
                WHERE e.status='live' AND COALESCE(p.source,'')='' AND e.sequence=(
                    SELECT MAX(sequence) FROM publication_events WHERE id=e.id)""").fetchall():
                values = baseline['works'].get(event['id'])
                if values is not None:
                    db.execute("INSERT OR REPLACE INTO publication_property_checks(sequence,digest,source) VALUES(?,?,?)",
                               (event['sequence'], hash_properties(values), baseline['release']))
        sync_queue.initialize(db)


@lru_cache(maxsize=1)
def material_routes():
    """只公开工作台明确登记、位于项目资料区的本地文件。"""
    works = json.loads((ROOT / 'data.js').read_text().split('=', 1)[1].strip().rstrip(';'))
    routes = {}
    for work in works:
        for material in work.get('materials', []):
            reference = material['path']
            parts = urlsplit(reference)
            if parts.scheme or parts.netloc or not parts.path.startswith('../'):
                continue
            target = (ROOT / unquote(parts.path)).resolve()
            if not target.is_relative_to(ROOT.parents[2]) or not target.is_file():
                continue
            route = unquote(urlsplit(urljoin('http://localhost/index.html', reference)).path)
            if route in routes and routes[route] != target:
                raise ValueError('资料链接路径冲突：' + route)
            routes[route] = target
    return routes

def article_digest(article, db=None):
    title = website_title(db, article['id'], article['title']) if db is not None else article['title']
    return hashlib.sha256(json.dumps([title,article['body']],ensure_ascii=False).encode()).hexdigest()

def property_digest(db, work_id, fields=None):
    fields = current_article_metadata(db, work_id) if fields is None else fields
    values = [fields.get(key) for key in ('summary', 'tags', 'category', 'slug')]
    values.append(cover_store.current(db, work_id)['digest'])
    if fields['publishDateOverride']:
        values.append(fields['publishDateOverride'])
    return hash_properties(values)


def hash_properties(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def save_property_check(db, sequence, work_id):
    db.execute("INSERT INTO publication_property_checks(sequence,digest,source) VALUES(?,?,'local-selection')",
               (sequence, property_digest(db, work_id)))


def publication_fields(db, article, metadata=None):
    event = db.execute("SELECT * FROM publication_events WHERE id=? ORDER BY sequence DESC LIMIT 1",(article['id'],)).fetchone()
    status = event['status'] if event else ('unverified' if article['historicalUrl'] else 'draft')
    if event and event['rule_version'] == 1 and status in ('offline','hidden','live'):
        status = 'unverified'
    changed = False
    unknown = False
    if status == 'live':
        changed = article_digest(article, db) != event['digest']
        saved = db.execute("SELECT digest FROM publication_property_checks WHERE sequence=? AND COALESCE(source,'')!=''", (event['sequence'],)).fetchone()
        unknown = saved is None
        if saved and not changed:
            changed = property_digest(db, article['id'], metadata) != saved[0]
    return dict(publicationStatus=status,publicationEvidence=event['evidence'] if event else '',
                publicationCheckedAt=event['checked'] if event else '',
                publicationManual=bool(event and event['rule_version'] == 3),
                unpublishedChanges=changed, publicationPropertiesUnverified=unknown)

def freeze_preview(db, article):
    files = []
    for relative in dict.fromkeys(re.findall(r'!\[[^\]]*\]\((assets/articles/[^)]+)\)', article['body'])):
        file = (ROOT / relative).resolve()
        if not file.is_relative_to(ROOT / 'assets' / 'articles') or file.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.webp', '.gif'} or not file.is_file():
            raise site_release.ReleaseError(f"「{article['title']}」缺少可用配图，请检查文稿。")
        content = file.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        db.execute('INSERT OR IGNORE INTO preview_media VALUES(?,?,?)', (digest, mimetypes.guess_type(file)[0], content))
        files.append(dict(source=relative, url='/preview-media/' + digest, sha256=digest))
    item = dict(id=article['id'], title=website_title(db, article['id'], article['title']), body=article['body'], attachments=files)
    version = hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    snapshot = dict(schemaVersion=1, version=version, scope='local-preview', articles=[item])
    manifest = json.dumps(snapshot, ensure_ascii=False)
    db.execute('INSERT OR IGNORE INTO preview_versions VALUES(?,?,?)', (article['id'], version, manifest))
    db.execute('INSERT OR REPLACE INTO local_previews VALUES(?,?)', (article['id'], manifest))
    return snapshot


class Handler(BaseHTTPRequestHandler):
    def output(self, data, mime='application/json', code=200):
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return self.headers.get('Host') in (f'127.0.0.1:{PORT}',f'localhost:{PORT}')

    def do_GET(self):
        if not self.allowed(): return self.send_error(403)
        path = unquote(urlsplit(self.path).path)
        if path == '/api/article-cover-options':
            with database() as db:
                return self.output(json.dumps(cover_store.catalog(db), ensure_ascii=False).encode())
        if path == '/api/site-sync':
            config = sync_queue.configuration()
            with database() as db:
                result = sync_queue.status(db, config)
            result = sync_queue.confirm_reader(result, config)
            return self.output(json.dumps(result, ensure_ascii=False).encode())
        if path == '/api/article-metadata-options':
            with database() as db:
                result = saved_metadata_options(db)
            return self.output(json.dumps(result, ensure_ascii=False).encode())
        metadata = re.fullmatch('/api/article-metadata/('+editable_document.UUID+')',path)
        if metadata:
            with database() as db:
                if not db.execute("SELECT 1 FROM articles WHERE id=?", (metadata[1],)).fetchone():
                    return self.send_error(404)
                result = current_article_metadata(db, metadata[1])
            return self.output(json.dumps(result, ensure_ascii=False).encode())
        image = re.fullmatch(r'/preview-media/([a-f0-9]{64})',path)
        if image:
            with database() as db:
                asset = db.execute("SELECT mime,data FROM preview_media WHERE digest=?",(image[1],)).fetchone()
            if not asset: return self.send_error(404)
            return self.output(asset['data'],asset['mime'])
        preview = re.fullmatch('/preview/('+editable_document.UUID+')/(?:v/([a-f0-9]{64})/)?((?:manifest|layout)[.]json)?',path)
        if preview:
            with database() as db:
                if preview[2]:
                    row = db.execute("SELECT manifest FROM preview_versions WHERE id=? AND version=?",(preview[1],preview[2])).fetchone()
                else: row = db.execute("SELECT manifest FROM local_previews WHERE id=?",(preview[1],)).fetchone()
            if not row: return self.send_error(404)
            if preview[3] == 'manifest.json': return self.output(row['manifest'].encode())
            if preview[3] == 'layout.json':
                manifest = json.loads(row['manifest'])
                for item in manifest['articles']:
                    item['body'] = localize_notion_attachments(strip_statement(item['body']))
                manifest['statementHtml'] = statement_html("moon", inline=False)
                return self.output(json.dumps(manifest, ensure_ascii=False).encode())
            article = json.loads(row['manifest'])['articles'][0]
            title,body = escape(article['title']),escape(article['body'])
            page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; connect-src 'self'; img-src 'self'; style-src 'self'; base-uri 'none'"><title>{title}</title><link rel="stylesheet" href="/HEO本地预览/黑金排版.css"><main class="yuezhao-article"><small>本机文稿快照</small><h1>{title}</h1><article></article></main><script src="/assets/marked/marked.umd.js"></script><script src="/HEO本地预览/article-layout.js"></script><script src="/snapshot.js"></script></html>"""
            return self.output(page.encode(),'text/html; charset=utf-8')
        if path == '/api/site-navigation':
            with database() as db:
                return self.output(json.dumps(site_navigation.read(db), ensure_ascii=False).encode())
        if path == '/api/site-release':
            with database() as db:
                return self.output(json.dumps(site_release.latest_receipt(db), ensure_ascii=False).encode())
        if path == '/api/site-preview-config':
            with database() as db:
                db.execute("BEGIN")
                config = site_settings(db)
                config['navigation'] = site_navigation.heo_menu(site_navigation.read(db)['items'])
                history = db.execute("""
                    SELECT historicalUrl FROM article_order
                    JOIN historical_routes USING(id) ORDER BY position
                """)
                config['articleOrder'] = [
                    match[1] for row in history
                    if (match := re.fullmatch(r"https://yuezhaolu\.com/article/(" + editable_document.UUID + r")", row['historicalUrl'] or ""))
                ]
                return self.output(json.dumps(config, ensure_ascii=False).encode())
        if path == '/api/notion-pages':
            folder = ROOT / '90-工作计划'
            fields = folder / 'Notion恢复-现行字段快照.json'
            documents = folder / 'Notion恢复-页面正文暂存.json'
            if not fields.is_file() or not documents.is_file():
                return self.send_error(404)
            bodies = {item['notionPageId']: item['body'] for item in json.loads(documents.read_text())['items']}
            pages = [dict(id=row['notionPageId'], title=row['title'], status=row['notionStatus'],
                          slug=row.get('slug', ''), body=bodies[row['notionPageId']],
                          preview=localize_notion_attachments(bodies[row['notionPageId']]))
                     for row in json.loads(fields.read_text())['items'] if row['type'] == 'Page']
            return self.output(json.dumps(pages, ensure_ascii=False).encode())
        if path == '/api/notion-config':
            catalog = ROOT / '90-工作计划' / 'Notion恢复-配置表快照.json'
            if not catalog.is_file(): return self.send_error(404)
            rows = json.loads(catalog.read_text(encoding='utf-8'))['items']
            def plain(value):
                return value.removeprefix('<code>').removesuffix('</code>').replace(r'\_', '_')
            options = [dict(name=plain(row['配置名']), enabled=row['启用'] == '__YES__',
                            value=plain(row['配置值'])) for row in rows if row['配置名'].strip()]
            return self.output(json.dumps(options, ensure_ascii=False).encode())
        if path == '/api/site-settings':
            with database() as db:
                return self.output(json.dumps(site_settings(db), ensure_ascii=False).encode())
        if path == '/api/articles':
            with database() as db:
                editable_document.synchronize(db, ROOT)
                rows = [dict(row) for row in db.execute("""
                    SELECT articles.*, historicalUrl, routeEvidence, checkedStatus,
                           local_previews.manifest AS previewManifest
                    FROM articles
                    LEFT JOIN historical_routes USING(id)
                    LEFT JOIN article_order USING(id)
                    LEFT JOIN local_previews USING(id)
                    ORDER BY position IS NULL, position, articles.rowid
                """)]
                works, baseline, _ = site_release._metadata(ROOT, site_release._candidate(ROOT))
                for row in rows:
                    work = works.get(row['id'], {})
                    inherited = {'category': work.get('category', ''), **baseline.get(work.get('notionId'), {})}
                    metadata = site_release.article_metadata(db, row['id'], inherited)
                    row.update(category=metadata['category'], tags=metadata['tags'], summary=metadata['summary'])
                    row['date'] = publication_day(db, row['id'], metadata, inherited, work)
                    row['cover'] = cover_store.current(db, row['id'])
                    row['sourceTitle'] = row['title']
                    row['title'] = website_title(db, row['id'], row['title'])
                    manifest = row.pop('previewManifest')
                    if manifest:
                        preview_data = json.loads(manifest)
                        preview_article = preview_data['articles'][0]
                        if all(preview_article[key] == row[key] for key in ('title', 'body')):
                            row['previewVersion'] = preview_data['version']
                    row.update(publication_fields(db,row,metadata))
            return self.output(json.dumps(rows,ensure_ascii=False).encode())
        material = material_routes().get(path)
        if material and material.resolve() == material and material.is_file():
            mime = mimetypes.guess_type(material)[0] or 'application/octet-stream'
            if material.suffix.lower() in ('.md','.txt','.html'):
                mime = 'text/plain; charset=utf-8'
            return self.output(material.read_bytes(), mime)
        file = (ROOT / (path.strip('/') or 'index.html')).resolve()
        if not file.is_relative_to(ROOT) or not file.is_file() or file.suffix.lower() not in ('.html','.js','.md','.png','.jpg','.jpeg','.webp','.pdf','.css'):
            return self.send_error(404)
        self.output(file.read_bytes(),mimetypes.guess_type(file)[0] or 'application/octet-stream')

    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin') != 'http://'+self.headers['Host']:
            return self.send_error(403)
        if self.path == '/api/site-sync/retry':
            with database() as db:
                db.execute("""UPDATE public_sync_queue SET retry_at=0
                    WHERE singleton=1 AND phase='failed' AND generation>verified""")
            return self.output(b'{}')
        if self.path == '/api/site-release':
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 1024 or json.loads(self.rfile.read(size)) != {}:
                    raise ValueError
            except (TypeError, ValueError):
                return self.output('{"error":"发布请求格式无效。"}'.encode(), code=400)
            try:
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    editable_document.synchronize(db, ROOT)
                    receipt = site_release.generate(db, ROOT, site_settings(db), publication_fields, freeze_preview)
            except site_release.ReleaseError as exc:
                return self.output(json.dumps({'error': str(exc)}, ensure_ascii=False).encode(), code=409)
            except (OSError, sqlite3.Error, ValueError):
                return self.output('{"error":"暂时无法读取或保存隔离发布版，请检查本机服务后重试。"}'.encode(), code=503)
            return self.output(json.dumps(receipt, ensure_ascii=False).encode())
        preview = re.fullmatch('/api/preview/('+editable_document.UUID+')',self.path)
        if preview:
            try:
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    editable_document.synchronize(db, ROOT)
                    article = db.execute("SELECT id,title,body FROM articles WHERE id=?", (preview[1],)).fetchone()
                    if not article:
                        return self.send_error(404)
                    snapshot = freeze_preview(db, article)
            except site_release.ReleaseError as exc:
                return self.output(json.dumps({'error': str(exc)}, ensure_ascii=False).encode(), code=422)
            version = snapshot['version']
            base = '/preview/'+preview[1]+'/v/'+version+'/'
            return self.output(json.dumps(dict(version=version,previewUrl=base,manifestUrl=base+'manifest.json')).encode())
        match = re.fullmatch('/api/open-document/('+editable_document.UUID+')(/article-template)?',self.path)
        if not match:
            return self.send_error(404)
        try:
            with database() as db:
                file = editable_document.prepare(db, ROOT, match[1], use_template=bool(match[2]))
            editable_document.launch(file)
            self.output(json.dumps({'id':match[1],'path':str(file)}).encode())
        except (OSError,ValueError,editable_document.subprocess.SubprocessError):
            self.send_error(503,'Local editor unavailable')

    def do_PUT(self):
        if not self.allowed() or self.headers.get('Origin') not in (None,'http://'+self.headers['Host']): return self.send_error(403)
        cover = re.fullmatch('/api/article-cover/('+editable_document.UUID+')', self.path)
        if cover:
            if self.headers.get('Origin') != 'http://' + self.headers['Host']:
                return self.send_error(403)
            try:
                length = int(self.headers.get('Content-Length', ''))
                version = int(self.headers['If-Match'])
                if not 0 <= length <= cover_store.MAX_BYTES:
                    return self.send_error(413)
                data = self.rfile.read(length)
                if len(data) != length:
                    return self.send_error(400)
                reuse = None
                if self.headers.get_content_type() == 'application/json':
                    cover_reference = json.loads(data)
                    if not isinstance(cover_reference, dict) or not isinstance(cover_reference.get('digest'), str):
                        return self.send_error(400)
                    reuse = cover_reference['digest']
                with database() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if not db.execute('SELECT 1 FROM articles WHERE id=?', (cover[1],)).fetchone():
                        return self.send_error(404)
                    result = cover_store.save(db, cover[1], version, data, reuse=reuse)
                return self.output(json.dumps(result).encode())
            except RuntimeError:
                return self.send_error(409)
            except (TypeError, ValueError):
                return self.send_error(400)
        metadata = re.fullmatch('/api/article-metadata/('+editable_document.UUID+')',self.path)
        if metadata:
            if self.headers.get('Origin') != 'http://' + self.headers['Host']:
                return self.send_error(403)
            try:
                length = int(self.headers.get('Content-Length',0))
                if not 0 < length <= 131072:
                    return self.send_error(413)
                values = json.loads(self.rfile.read(length))
                summary, tags, version = values['summary'], values['tags'], values['version']
                if not isinstance(summary,str) or not isinstance(tags,list) or type(version) is not int:
                    raise ValueError
                if 'title' in values and (not isinstance(values['title'], str) or not values['title'].strip()):
                    raise ValueError
                if 'slug' in values and (not isinstance(values['slug'], str) or
                                         not re.fullmatch(r'[a-zA-Z0-9_-]*', values['slug'].strip())):
                    raise ValueError
                if 'category' in values and not isinstance(values['category'], str):
                    raise ValueError
                if 'publishDateOverride' in values:
                    day = values['publishDateOverride']
                    if not isinstance(day, str) or (day and date.fromisoformat(day).isoformat() != day):
                        raise ValueError
                if any(not isinstance(t,str) or not t.strip() for t in tags):
                    raise ValueError
                tags = list(dict.fromkeys(t.strip() for t in tags))
            except (KeyError, TypeError, ValueError):
                return self.send_error(400)
            with database() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute("SELECT 1 FROM articles WHERE id=?", (metadata[1],)).fetchone():
                    return self.send_error(404)
                current = current_article_metadata(db, metadata[1])
                if current['version'] != version:
                    return self.send_error(409)
                category = values.get('category', current['category']).strip()
                title = values.get("title", current["title"]).strip()
                slug = values.get("slug", current.get("slug", "")).strip()
                day = values.get('publishDateOverride', current['publishDateOverride'])
                db.execute("INSERT INTO article_metadata_versions(id,summary,tags,category,website_title,slug,publish_day) VALUES(?,?,?,?,?,?,?)",
                           (metadata[1],summary,json.dumps(tags,ensure_ascii=False),category,title,slug,day))
                result = current_article_metadata(db, metadata[1])
            return self.output(json.dumps(result,ensure_ascii=False).encode())
        if self.path == '/api/site-navigation':
            if self.headers.get('Origin') != 'http://' + self.headers['Host']:
                return self.send_error(403)
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 524288:
                    return self.send_error(413)
                payload = json.loads(self.rfile.read(size))
                with database() as db:
                    db.execute('BEGIN IMMEDIATE')
                    result = site_navigation.save(db, payload['version'], payload['items'])
            except site_navigation.NavigationConflict as error:
                return self.output(json.dumps({'error': str(error)}, ensure_ascii=False).encode(), code=409)
            except (TypeError, KeyError, ValueError) as error:
                message = str(error) if isinstance(error, site_navigation.NavigationError) else '菜单保存请求格式有误。'
                return self.output(json.dumps({'error': message}, ensure_ascii=False).encode(), code=400)
            return self.output(json.dumps(result, ensure_ascii=False).encode())
        if self.path == '/api/site-settings':
            if self.headers.get('Origin') != 'http://' + self.headers['Host']:
                return self.send_error(403)
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 8192:
                    return self.send_error(413)
                request = json.loads(self.rfile.read(size))
                values = request['values']
                if not {"TITLE", "DESCRIPTION", "AUTHOR"} <= values.keys() <= SITE_LIMITS.keys():
                    raise ValueError
                if any(not isinstance(value, str) or len(value.strip()) > SITE_LIMITS[key] for key, value in values.items()):
                    raise ValueError
                clean = {key: value.strip() for key, value in values.items()}
                if "BIO" in clean and re.search(r"[\x00-\x1f\x7f]", clean["BIO"]):
                    raise ValueError
                for key, value in clean.items():
                    if not value and key not in ("HEO_HERO_RECOMMEND_POST_TAG", "BEI_AN", "BEI_AN_LINK", "BEI_AN_GONGAN", "CONTACT_EMAIL", "SITE_NOTICE"):
                        raise ValueError
                    if key in ("HEO_POST_LIST_COVER", "HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME", "CUSTOM_RIGHT_CLICK_CONTEXT_MENU") and value not in ("true", "false"):
                        raise ValueError
                    if key == "POSTS_PER_PAGE" and (not re.fullmatch(r"[1-9][0-9]*", value) or int(value) > 9007199254740991):
                        raise ValueError
                    if key == "POSTS_SORT_BY" and value not in ("manual", "date"):
                        raise ValueError
                    if key == "BEI_AN_LINK" and value:
                        link = urlsplit(value)
                        if (link.scheme not in ("http", "https") or not link.hostname or link.username is not None
                                or link.password is not None or re.search(r"[\s\x00-\x1f\x7f\\]", value)):
                            raise ValueError
                        # 读取端口以拒绝无法解析的地址。
                        if link.port is not None and link.port == 0:
                            raise ValueError
                    if key == "BEI_AN_GONGAN" and value and not re.search(r"[0-9]+号?$", value):
                        raise ValueError
                    if key == "CONTACT_EMAIL" and value and not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_\x60{|}~-]{1,64}@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*", value):
                        raise ValueError
            except (TypeError, AttributeError, KeyError, ValueError):
                return self.send_error(400)
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                current = site_settings(db)
                if request.get('version') != current['version']:
                    return self.send_error(409)
                clean = {**current['values'], **clean}
                if clean != current['values']:
                    db.execute("INSERT INTO site_settings_versions(values_json) VALUES(?)", (json.dumps(clean, ensure_ascii=False),))
                result = site_settings(db)
            return self.output(json.dumps(result, ensure_ascii=False).encode())
        publication = re.fullmatch(r'/api/publication/([a-zA-Z0-9_-]{1,128})',self.path)
        if publication:
            try:
                size = int(self.headers.get('Content-Length',0))
                if not 0 < size <= 64000: return self.send_error(413)
                request = json.loads(self.rfile.read(size))
                status = request['status']
                if status not in ('draft','live','hidden','unverified'): raise ValueError
            except (TypeError,KeyError,ValueError): return self.send_error(400)
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                editable_document.synchronize(db,ROOT)
                article = db.execute("SELECT articles.*, historicalUrl FROM articles LEFT JOIN historical_routes USING(id) WHERE articles.id=?",(publication[1],)).fetchone()
                if not article: return self.send_error(404)
                if status == "live" and publication[1] in site_release.restricted_work_ids(db):
                    return self.send_error(403)
                event = db.execute("INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,?,?,?,3)",
                           (publication[1],status,'',article_digest(article, db)))
                if status == 'live':
                    save_property_check(db, event.lastrowid, article['id'])
                fields = publication_fields(db,article)
            return self.output(json.dumps(fields,ensure_ascii=False).encode())
        if self.path == '/api/order':
            try:
                size = int(self.headers.get('Content-Length',0))
                if not 0 < size <= 1_000_000: return self.send_error(413)
                request = json.loads(self.rfile.read(size))
                ids = request['ids']
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    current = [r[0] for r in db.execute('SELECT articles.id FROM articles LEFT JOIN article_order USING(id) ORDER BY position IS NULL,position,articles.rowid')]
                    if 'previous' in request and request['previous'] != current: return self.send_error(409)
                    known = set(current)
                    if not isinstance(ids,list) or len(ids)!=len(known) or set(ids)!=known: raise ValueError
                    db.executemany("INSERT OR REPLACE INTO article_order VALUES(?,?)", ((id_,i) for i,id_ in enumerate(ids)))
                return self.output(b'{"ok":true}')
            except (TypeError,KeyError,ValueError): return self.send_error(400)
        match = re.fullmatch(r'/api/articles/([a-zA-Z0-9_-]{1,128})',self.path)
        if not match: return self.send_error(404)
        try:
            size = int(self.headers.get('Content-Length',0))
            if not 0 < size <= 8_000_000: return self.send_error(413)
            data = json.loads(self.rfile.read(size))
            title,body,status = (data[k] for k in ('title','body','status'))
            if not isinstance(title,str) or not title.strip() or not isinstance(body,str) or status not in ('ready','draft'): raise ValueError
        except (ValueError,TypeError,KeyError): return self.send_error(400)
        if re.fullmatch(editable_document.UUID,match[1]):
            file = editable_document.path(ROOT,match[1])
            if file.exists() and file.read_text(encoding='utf-8') != body:
                return self.send_error(409,'Edit the linked Markdown document')
        values = (match[1],title,body,status)
        with database() as db:
            db.execute('INSERT INTO revisions(id,title,body,status) SELECT id,title,body,status FROM articles WHERE id=?',(match[1],))
            db.execute('INSERT OR REPLACE INTO articles VALUES(?,?,?,?)',values)
        self.output(json.dumps(dict(zip(('id','title','body','status'),values))).encode())

def build_sync_release(db):
    return site_release.generate(db, ROOT, site_settings(db), publication_fields, freeze_preview,
                                 output=ROOT.parent/SYNC_OUTPUT_NAME, allow_empty_preview=True,
                                 exclude_restricted=True)


def confirm_sync_base(expected_release):
    if not re.fullmatch('[0-9a-f]{64}', expected_release):
        raise ValueError('请输入要对齐的完整公开选集标识')
    target = sync_queue.configuration()
    if not target or target.name != 'production':
        raise ValueError('此操作需要配置正式同步目标')
    with (ROOT/sync_queue.SYNC_LOCK_FILE).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('工作台同步进程正在运行，请先停止发送后再对齐') from error
        with closing(database()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            sync_queue.initialize(db)
            editable_document.synchronize(db, ROOT)
            local = build_sync_release(db)
            if local['releaseId'] != expected_release:
                raise ValueError('本地当前公开选集与待对齐版本不一致，保留待同步修改')
            remote = public_sync.status(target.endpoint, target.token, capabilities=True, timeout=4)
            if not isinstance(remote, dict):
                raise ValueError('正式接收端回执无效')
            generation = remote.get('generation')
            if (type(generation) is not int or generation < 1
                    or remote.get('generationGuard') != public_sync.GENERATION_GUARD
                    or not sync_queue.matches_receipt(remote, expected_release, generation)
                    or remote.get('articles') != local['articleCount']):
                raise ValueError('正式接收端回执与本地选集不一致')
            if not public_sync.public_release_matches(expected_release):
                raise ValueError('公网读者尚未确认该选集')
            latest = public_sync.status(target.endpoint, target.token, timeout=4)
            if not sync_queue.matches_receipt(latest, expected_release, generation):
                raise ValueError('对齐期间正式接收端发生变更，请重新核对')
            sync_queue.record_aligned_production_base(db, expected_release, generation)
            return sync_queue.status(db, target)


def start_isolated_sync():
    config = sync_queue.configuration()
    if not config:
        return
    endpoint, token, target = config
    output = ROOT.parent/SYNC_OUTPUT_NAME

    def build(db):
        return build_sync_release(db)['releaseId']

    def send(release, generation):
        previous = public_sync.status(endpoint, token, capabilities=True)
        expected_generation = None
        if target == 'production':
            with database() as db:
                sync_queue.record_production_attempt(db, previous, release, generation)
            expected_generation = previous['generation']
        if not sync_queue.matches_receipt(previous, release, generation):
            public_sync.send_release(output/release, endpoint, token, expected_previous=previous.get('releaseId'),
                                     generation=generation, reuse=previous.get('fileReuse') == public_sync.REUSE_PROTOCOL,
                                     expected_generation=expected_generation)
            latest = public_sync.status(endpoint, token)
            if not sync_queue.matches_receipt(latest, release, generation):
                raise ValueError('接收端回读未匹配本次选集')
        if target == 'production' and not public_sync.public_release_matches(release):
            raise ValueError('公网读者回读未匹配本次选集')

    sync_queue.start(ROOT, database, build, send, lambda db: editable_document.synchronize(db, ROOT))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirm-sync-base', metavar='完整选集标识',
                        help='确认与本地和公网一致的正式接收版本，重新对齐本机同步序号')
    arguments = parser.parse_args()
    if arguments.confirm_sync_base is not None:
        try:
            result = confirm_sync_base(arguments.confirm_sync_base)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        except OSError:
            raise SystemExit('正式同步基线对齐失败，请检查工作台、接收端和读者连接') from None
        print(json.dumps(result, ensure_ascii=False))
    else:
        initialize()
        start_isolated_sync()
        HTTPServer(('127.0.0.1',PORT),Handler).serve_forever()
