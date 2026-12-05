"""为工作台生成本机隔离发布版本与回执。"""
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlsplit

import about_page_preview
import editable_document
import site_navigation

ORIGIN = "https://yuezhaolu.com"
RELEASE_VERSION = "workbench-1"


class ReleaseError(ValueError):
    """可在工作台直接显示的问题。"""


def restricted_work_ids(db):
    return {row[0] for row in db.execute('SELECT id FROM restricted_articles')}


def initialize(db):
    db.execute("CREATE TABLE IF NOT EXISTS restricted_articles(id TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS article_metadata_versions(
        version INTEGER PRIMARY KEY, id TEXT NOT NULL, summary TEXT NOT NULL, tags TEXT NOT NULL, category TEXT, website_title TEXT)""")
    if "category" not in {row[1] for row in db.execute("PRAGMA table_info(article_metadata_versions)")}:
        db.execute("ALTER TABLE article_metadata_versions ADD COLUMN category TEXT")
    if "website_title" not in {row[1] for row in db.execute("PRAGMA table_info(article_metadata_versions)")}:
        db.execute("ALTER TABLE article_metadata_versions ADD COLUMN website_title TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS metadata_by_article ON article_metadata_versions(id,version)")

    db.execute("""
        CREATE TABLE IF NOT EXISTS site_release_receipts(
            sequence INTEGER PRIMARY KEY,
            release_id TEXT NOT NULL,
            article_count INTEGER NOT NULL,
            settings_version INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """)


def latest_receipt(db):
    row = db.execute("""
        SELECT release_id AS releaseId, article_count AS articleCount,
               settings_version AS settingsVersion, created_at AS createdAt
        FROM site_release_receipts ORDER BY sequence DESC LIMIT 1
    """).fetchone()
    return dict(row) if row else None


def _candidate(root):
    return (root.parents[2] / "天命工具/03-专项项目/月昭录博客建设维护/08-工作计划"
            / "2026-12-02-广州官网迁移预验收/完整HEO候选")


def _metadata(root, candidate):
    works = json.loads((root / "data.js").read_text().split("=", 1)[1].strip().rstrip(";"))
    baseline = json.loads((candidate / "lib/db/confirmed.json").read_text())
    snapshot = root / "90-工作计划/Notion恢复-现行字段快照.json"
    if snapshot.is_file():
        fields = json.loads(snapshot.read_text())
        if fields.get("complete"):
            by_page = {item["notionPageId"].replace("-", ""): item for item in fields["items"]}
            existing = {row["id"] for row in baseline}
            for work in works:
                page_id = work.get("notionId")
                if page_id and page_id not in existing and page_id.replace("-", "") in by_page:
                    baseline.append({"id": page_id})
                    existing.add(page_id)
            for row in baseline:
                source = by_page.get(row["id"].replace("-", ""))
                if not source:
                    continue
                if not row.get("summary") and source.get("summary"):
                    row["summary"] = re.sub(r"<br\s*/?>", "\n", source["summary"], flags=re.I)
                if not row.get("tags") and source.get("tags"):
                    tags = source["tags"]
                    row["tags"] = json.loads(tags) if isinstance(tags, str) else tags
    feed = json.loads((candidate / "public/rss/feed.json").read_text())
    feed_ids = {}
    for item in feed['items']:
        legacy_id = urlsplit(item['url']).path.rstrip('/').split('/')[-1]
        if re.fullmatch(editable_document.UUID, legacy_id):
            feed_ids[legacy_id] = item.get('id') or item['url']
    return {work['id']: work for work in works}, {row['id']: row for row in baseline}, feed_ids


def article_metadata(db, article_id, inherited):
    row = db.execute("SELECT version,summary,tags,category FROM article_metadata_versions WHERE id=? ORDER BY version DESC LIMIT 1", (article_id,)).fetchone()
    category = inherited.get("category") or ""
    if row:
        return dict(version=row[0], summary=row[1], tags=json.loads(row[2]), category=category if row[3] is None else row[3])
    return dict(version=0, summary=inherited.get('summary') or '', tags=inherited.get('tags') or [], category=category)


def _identity(article, works, baseline, feed_ids):
    work = works.get(article['id'], {})
    legacy_id = work.get('notionId', '')
    historic = urlsplit(article['historicalUrl'] or '')
    if not article['historicalUrl'] and work.get('source') not in ('正式站 RSS 全文', '原博客数据库本地导出'):
        work_id = article['id']
        if not re.fullmatch(editable_document.UUID, work_id) or not article['firstLiveAt']:
            raise ReleaseError(f"「{article['title']}」缺少稳定的作品标识或上线选择时间。")
        route = '/article/' + work_id
        selected_at = article['firstLiveAt'].replace(' ', 'T') + 'Z'
        return dict(legacyId=work_id, canonicalPath=route, aliases=[], feedId=ORIGIN + route,
                    publishDate=selected_at, lastEditedDate=selected_at, type='Post',
                    tags=[], summary='', category=work.get('category', ''))
    if not re.fullmatch(editable_document.UUID, legacy_id) or historic.scheme != 'https' or historic.netloc != 'yuezhaolu.com' or historic.path != '/article/' + legacy_id:
        raise ReleaseError(f"「{article['title']}」的官网旧地址尚未登记，无法生成隔离版。")
    registered = baseline.get(legacy_id, {})
    published = registered.get('publishDate')
    if not published:
        try:
            published = date.fromisoformat(work.get('date') or '').isoformat() + 'T00:00:00Z'
        except ValueError as exc:
            raise ReleaseError(f"「{article['title']}」缺少已登记的官网发布日期。") from exc
    return dict(
        legacyId=legacy_id,
        canonicalPath=registered.get('href') or historic.path,
        aliases=['/about'] if registered.get('slug') == 'notes/about' else [],
        feedId=feed_ids.get(legacy_id) or historic.geturl(),
        publishDate=published,
        lastEditedDate=registered.get('lastEditedDate') or published,
        type=registered.get('type', 'Post'),
        tags=registered.get('tags', []),
        summary=registered.get('summary', ''),
        category=registered.get('category', work.get('category', '')),
    )


def _copy_frozen_media(db, directory, snapshot):
    for attachment in snapshot['articles'][0]['attachments']:
        source = attachment['source']
        parts = source.split('/')
        checksum = attachment['sha256']
        if not re.fullmatch(r'[a-f0-9]{64}', checksum) or len(parts) < 3 or parts[:2] != ['assets', 'articles'] or any(
            part in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9._-]+', part) for part in parts
        ):
            raise ReleaseError("预览配图路径无效，请重新检查文稿。")
        asset = db.execute("SELECT data FROM preview_media WHERE digest=?", (checksum,)).fetchone()
        if not asset or hashlib.sha256(asset['data']).hexdigest() != checksum:
            raise ReleaseError("预览缺少可验证的配图，请检查文稿后重试。")
        target = directory.joinpath(*parts)
        if target.exists():
            if target.read_bytes() != asset['data']:
                raise ReleaseError("两篇文章引用了同名但内容不同的配图，请检查文稿。")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(asset['data'])


def generate(db, root, settings, get_publication, freeze_preview, *, candidate=None, output=None, node=None, allow_empty_preview=False):
    """调用方持有写事务，保证排序、设置、状态及稿件来自同一读取时点。"""
    candidate = candidate or _candidate(root)
    output = output or (root.parent / "月昭录官网隔离发布")
    node = node or (Path.home() / ".local/bin/node")
    if not output.parent.is_dir() or output.is_symlink():
        raise ReleaseError("隔离发布目录不可用。")
    articles = db.execute("""
        SELECT articles.*, historicalUrl,
               (SELECT checked FROM publication_events
                WHERE publication_events.id=articles.id AND publication_events.status='live'
                ORDER BY sequence LIMIT 1) AS firstLiveAt
        FROM articles
        LEFT JOIN historical_routes USING(id)
        LEFT JOIN article_order USING(id)
        ORDER BY position IS NULL, position, articles.rowid
    """).fetchall()
    selected = [article for article in articles if get_publication(db, article)['publicationStatus'] == 'live']
    if restricted_work_ids(db).intersection(article['id'] for article in selected):
        raise ReleaseError("上线清单包含原库设有密码的文章，请先将受限稿移出公开清单。")
    previous = latest_receipt(db)
    if not selected and not previous and not allow_empty_preview:
        raise ReleaseError("还没有设为上线的文章。请先选定首批文章，再生成隔离版。")
    works, baseline, feed_ids = _metadata(root, candidate)
    site = settings['values']
    manifest = {
        'schemaVersion': 1, 'scope': 'isolated-publication', 'rendererVersion': RELEASE_VERSION,
        'site': dict(origin=ORIGIN, title=site['TITLE'], description=site['DESCRIPTION'], author=site['AUTHOR'],
                     showPostCover=site.get('HEO_POST_LIST_COVER', 'true') == 'true',
                     heroRecommendTag=site.get('HEO_HERO_RECOMMEND_POST_TAG', '推荐'),
                     heroRecommendSortByUpdated=site.get('HEO_HERO_RECOMMEND_POST_SORT_BY_UPDATE_TIME', 'false') == 'true',
                     postsPerPage=int(site.get('POSTS_PER_PAGE', '12')),
                     postsSortBy=site.get('POSTS_SORT_BY', 'manual'),
                     beiAn=site.get('BEI_AN'), beiAnLink=site.get('BEI_AN_LINK'), beiAnGongAn=site.get('BEI_AN_GONGAN'),
                     customRightClickMenu=site.get('CUSTOM_RIGHT_CLICK_CONTEXT_MENU', 'false') == 'true',
                     contactEmail=site.get('CONTACT_EMAIL'), notice=site.get('SITE_NOTICE'),
                     navigationItems=site_navigation.read(db)['items']),
        'items': [],
    }
    with tempfile.TemporaryDirectory(prefix='moon-release-input-') as temporary:
        directory = Path(temporary)
        source = root / '90-工作计划'
        if (source / 'Notion恢复-现行字段快照.json').is_file():
            about = directory / 'about'
            try:
                if about_page_preview.build(source, about):
                    manifest['aboutPageId'] = str(about_page_preview.PAGE)
            except (OSError, KeyError, ValueError, StopIteration) as exc:
                raise ReleaseError('关于页原稿、公开范围或附件校验失败。') from exc
        for article in selected:
            identity = _identity(article, works, baseline, feed_ids)
            fields = article_metadata(db, article['id'], identity)
            identity.update(summary=fields['summary'], tags=fields['tags'], category=fields['category'])
            snapshot = freeze_preview(db, article)
            _copy_frozen_media(db, directory, snapshot)
            revision = db.execute("SELECT saved_at FROM revisions WHERE id=? ORDER BY version DESC LIMIT 1", (article['id'],)).fetchone()
            if revision:
                identity['lastEditedDate'] = revision['saved_at'].replace(' ', 'T') + 'Z'
            manifest['items'].append(dict(
                identity, workId=article['id'], previewVersion=snapshot['version'], snapshot=snapshot,
            ))
        input_file = directory / 'selection.json'
        input_file.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        try:
            result = subprocess.run(
                [str(node), str(root / "隔离发布包.cjs"), str(input_file), str(directory), str(candidate), str(output)],
                check=True, capture_output=True, text=True, timeout=90,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReleaseError("隔离发布包生成失败，请检查候选依赖、配图和路径后重试。") from exc
        version = Path(result.stdout.strip()).resolve()
        if not re.fullmatch(r'[a-f0-9]{64}', version.name) or version.parent != output.resolve():
            raise ReleaseError("未能验证隔离发布包的版本号。")
        created = json.loads((version / "manifest.json").read_text())
        if created.get('releaseId') != version.name or len(created.get('entries', [])) != len(selected):
            raise ReleaseError("发布清单与本次选中的文章不一致。")
    if not previous or (previous['releaseId'], previous['settingsVersion']) != (version.name, settings['version']):
        db.execute(
            "INSERT INTO site_release_receipts(release_id,article_count,settings_version) VALUES(?,?,?)",
            (version.name, len(selected), settings['version']),
        )
    return latest_receipt(db)
