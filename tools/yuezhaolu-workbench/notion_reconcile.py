"""三方比较旧迁移基线、工作台现稿、Notion 暂存快照，只输出核对报告。"""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from uuid import UUID

CONTENT = ('title', 'body')
MISSING = object()


def _id(value):
    if not isinstance(value, str):
        raise ValueError('无效的作品或 Notion 页面标识')
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise ValueError('无效的作品或 Notion 页面标识') from exc


def _index(items):
    if not isinstance(items, list):
        raise ValueError('快照条目必须为数组')
    by_work, by_page = {}, {}
    normalized = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('无效的快照条目')
        row = dict(item)
        for field, index in (('workId', by_work), ('notionPageId', by_page)):
            if row.get(field) is not None:
                key = row[field] = _id(row[field])
                if key in index:
                    raise ValueError(f'快照含重复标识 {field} {key}')
                index[key] = row
        if not row.get('workId') and not row.get('notionPageId'):
            raise ValueError('快照行缺少作品标识和页面标识')
        for field in CONTENT:
            if field in row and not isinstance(row[field], str):
                raise ValueError(f'快照字段 {field} 必须为文字，未读到时应省略字段')
        for field in ('archived', 'complete'):
            if field in row and type(row[field]) is not bool:
                raise ValueError(f'快照字段 {field} 必须为布尔值')
        normalized.append(row)
    return normalized, by_work, by_page


def _snapshot(document):
    if not isinstance(document, dict) or document.get('schemaVersion') != 1 or type(document.get('complete')) is not bool:
        raise ValueError('暂存快照须注明结构版本及分页完整性')
    if 'failures' in document and not isinstance(document['failures'], list):
        raise ValueError('快照失败记录必须为数组')
    if document.get('databaseId') is not None:
        _id(document['databaseId'])
    return document


def _field(base, local, source, complete, archived):
    if source is MISSING or local is MISSING:
        return 'unobserved'
    if local == source:
        return 'same'
    if archived:
        return 'archived_review'
    if not complete:
        return 'observe_partial'
    if base is MISSING:
        return 'no_baseline_conflict'
    if local == base:
        return 'review_source_change'
    if source == base:
        return 'keep_local'
    return 'conflict'


def _digest(row):
    if row is None:
        return {}
    return {
        name: value if name == 'title' else hashlib.sha256(value.encode()).hexdigest()
        for name in CONTENT if isinstance(value := row.get(name), str)
    }


def _result(outcome, local=None, source=None, baseline=None, fields=None):
    local, source = local or {}, source or {}
    return {
        'outcome': outcome,
        'workId': local.get('workId') or source.get('workId'),
        'notionPageId': local.get('notionPageId') or source.get('notionPageId'),
        'sourceWorkId': source.get('workId'),
        'sourcePageId': source.get('notionPageId'),
        'localStatus': local.get('publicationStatus'),
        'manualStatus': local.get('manual', False),
        'localPosition': local.get('position'),
        'localHistoricalUrl': local.get('historicalUrl'),
        'sourceStatus': source.get('publicationStatus'),
        'sourcePosition': source.get('position'),
        'sourceArchived': source.get('archived'),
        'sourceMetadata': {key: source[key] for key in ('canonicalPath', 'publishDate', 'category', 'tags', 'lastEditedAt') if key in source},
        'sourceAttachments': len(source['attachments']) if isinstance(source.get('attachments'), list) else None,
        'fields': fields or {},
        'versions': {'baseline': _digest(baseline), 'local': _digest(local), 'source': _digest(source)},
    }


def compare(baseline, local, staged):
    staged = _snapshot(staged)
    if isinstance(baseline, dict):
        baseline = _snapshot(baseline)
        if baseline.get('databaseId') and staged.get('databaseId') and _id(baseline['databaseId']) != _id(staged['databaseId']):
            raise ValueError('基线与暂存快照来自不同的 Notion 库')
        if not baseline['complete'] or baseline.get('failures'):
            raise ValueError('共同基线必须来自完整且无失败的快照')
        baseline = baseline.get('items')
        if any(isinstance(row, dict) and row.get('complete') is False for row in baseline or []):
            raise ValueError('共同基线包含读取不完整的条目')
    _, base_work, base_page = _index(baseline)
    local_rows, _, local_page = _index(local)
    sources, source_work, source_page = _index(staged.get('items'))
    if any(not row.get('notionPageId') for row in sources):
        raise ValueError('Notion 暂存行缺少页面标识')
    seen = set()
    results = []
    complete = staged['complete'] and not staged.get('failures', [])
    for row in local_rows:
        work, page = row.get('workId'), row.get('notionPageId')
        by_page, by_work = source_page.get(page), source_work.get(work)
        incoming = by_page or by_work
        if incoming:
            seen.add(incoming['notionPageId'])
        conflict = incoming and (
            (by_work and by_page and by_work is not by_page)
            or (incoming.get('workId') and incoming['workId'] != work)
            or (page and incoming['notionPageId'] != page)
            or (not page and incoming['notionPageId'] != base_work.get(work, {}).get('notionPageId'))
        )
        base = base_work.get(work) or base_page.get(page)
        if base and (
            (base.get('workId') and base['workId'] != work)
            or (page and base.get('notionPageId') and base['notionPageId'] != page)
        ):
            conflict = True
        if conflict:
            if by_work:
                seen.add(by_work['notionPageId'])
            results.append(_result('identity_conflict', row, incoming, base))
        elif incoming:
            fields = {
                field: _field(
                    (base or {}).get(field, MISSING), row.get(field, MISSING),
                    incoming.get(field, MISSING), complete and incoming.get('complete', True), incoming.get('archived', False)
                ) for field in CONTENT
            }
            results.append(_result('archived_review' if incoming.get('archived') else 'matched', row, incoming, base, fields))
        else:
            outcome = 'local_only'
            if page:
                outcome = 'source_missing_review' if complete else 'source_unobserved_partial'
            results.append(_result(outcome, row, baseline=base))
    for row in sources:
        page = row['notionPageId']
        if page in seen or page in local_page:
            continue
        base = base_page.get(page)
        outcome = 'archived_review' if row.get('archived') else 'source_only_review'
        if base and not row.get('archived'):
            outcome = 'local_missing_review'
        results.append(_result(outcome, source=row, baseline=base))
    return {
        'schemaVersion': 1, 'mode': 'read-only-reconcile', 'sourceComplete': complete,
        'sourceDatabaseId': staged.get('databaseId'), 'counts': dict(Counter(row['outcome'] for row in results)),
        'items': results,
    }


def _baseline(path):
    records = json.loads(path.read_text(encoding='utf-8').split('=', 1)[1].strip().rstrip(';'))
    return [
        dict(workId=record['id'], notionPageId=record.get('notionId') or None, title=record['title'], body=record['body'])
        for record in records if record.get('source') in ('正式站 RSS 全文', '原博客数据库本地导出')
    ]


def local_records(database, identities, drafts):
    _, by_work, _ = _index(identities)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        columns = {r[1] for r in connection.execute("PRAGMA table_info(article_metadata_versions)")}
        effective_title = "a.title"
        if "website_title" in columns:
            effective_title = """COALESCE((SELECT m.website_title FROM article_metadata_versions m
                WHERE m.id=a.id ORDER BY m.version DESC LIMIT 1), a.title)"""
        has_origins = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notion_article_origins'"
        ).fetchone()
        imported = {r[0] for r in connection.execute("SELECT id FROM notion_article_origins")} if has_origins else set()
        rows = connection.execute(f"""
            SELECT a.id, {effective_title} AS title, a.body, h.historicalUrl, o.position,
                   e.status AS publication_status, e.rule_version
            FROM articles a
            LEFT JOIN historical_routes h ON h.id=a.id
            LEFT JOIN article_order o ON o.id=a.id
            LEFT JOIN publication_events e ON e.sequence=(
                SELECT sequence FROM publication_events WHERE id=a.id ORDER BY sequence DESC LIMIT 1
            )
            ORDER BY o.position IS NULL, o.position, a.rowid
        """).fetchall()
    records = []
    for row in rows:
        work = _id(row['id'])
        mapped_page = work if work in imported else by_work.get(work, {}).get('notionPageId')
        historical = urlsplit(row['historicalUrl'] or '')
        historical_page = None
        if historical.scheme == 'https' and historical.netloc == 'yuezhaolu.com' and historical.path.startswith('/article/'):
            historical_page = _id(historical.path.split('/')[-1])
        # DB 路由与导入映射相左就拒绝生成可能误配的对账。
        if mapped_page and historical_page and mapped_page != historical_page:
            raise ValueError(f'本地作品 {work} 的历史地址与导入映射不一致')
        body = row['body']
        draft = drafts / (work + '.md')
        if draft.is_symlink():
            raise ValueError(f'本地作品 {work} 的编辑稿使用了符号链接')
        if draft.is_file():
            body = draft.read_text(encoding='utf-8')
        status = row['publication_status'] or ('unverified' if row['historicalUrl'] else 'draft')
        if row['rule_version'] == 1 and status in ('offline', 'hidden', 'live'):
            status = 'unverified'
        records.append(dict(
            workId=work, notionPageId=mapped_page or historical_page, title=row['title'], body=body,
            publicationStatus=status, manual=row['rule_version'] == 3, position=row['position'],
            historicalUrl=row['historicalUrl'],
        ))
    return records


def main():
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('staged', type=Path, help='已标准化的 Notion 暂存快照 JSON')
    parser.add_argument('--baseline', type=Path, help='已核对的共同基线 JSON，默认使用 data.js 初次导入项')
    parser.add_argument('--database', type=Path, default=root / '官网文章.sqlite3', help='本地数据库路径，以只读方式打开')
    parser.add_argument('--drafts', type=Path, default=root / '官网编辑稿', help='当前 Markdown 编辑稿目录')
    args = parser.parse_args()
    try:
        identities = _baseline(root / 'data.js')
        baseline = json.loads(args.baseline.read_text(encoding='utf-8')) if args.baseline else identities
        staged = json.loads(args.staged.read_text(encoding='utf-8'))
        report = compare(baseline, local_records(args.database, identities, args.drafts), staged)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(2, f'对账失败：{exc}\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
