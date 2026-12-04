"""从本地 Notion 恢复快照导入尚未登记的官网稿件。"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import UUID

from local_server import article_digest
from notion_reconcile import _baseline, local_records


def indexed(items, key):
    result = {str(UUID(item[key])): item for item in items}
    if len(result) != len(items):
        raise ValueError('快照包含重复页面标识')
    return result


def load_articles(directory):
    def read(name):
        return json.loads((directory / f'Notion恢复-{name}.json').read_text())

    fields = read('现行字段快照')
    report = read('作品标识对账')
    if not fields['complete'] or not report['sourceComplete'] or UUID(fields['databaseId']) != UUID(report['sourceDatabaseId']):
        raise ValueError('需要来自同一原库的完整字段快照和对账')
    metadata = indexed(fields['items'], 'notionPageId')
    bodies = indexed(read('页面正文暂存')['items'], 'notionPageId')
    results = indexed(report['items'], 'sourcePageId')
    if metadata.keys() != bodies.keys() or metadata.keys() != results.keys():
        raise ValueError('字段、正文与对账的页面范围不一致')
    flags = read('密码字段核对')['passwordSetByPage']
    restricted = {str(UUID(key)): value for key, value in flags.items()}
    if (len(flags) != len(restricted) or restricted.keys() != metadata.keys()
            or any(type(flag) is not bool for flag in restricted.values())):
        raise ValueError('访问限制快照必须包含同一批页面的逐项核对结果')
    for page, row in metadata.items():
        if row['type'] != 'Post' or results[page]['outcome'] != 'source_only_review':
            continue
        document = bodies[page]
        if document['truncated'] or document['unknownBlockCount'] or not document['body'].strip():
            raise ValueError(f'正文需要核对：{page}')
        tags = json.loads(row.get('tags') or '[]')
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError(f'标签格式有误：{page}')
        yield page, {**row, 'pageDisplayTitle': document['title'], 'passwordSet': restricted[page]}, document['body'], tags


def sync(db, rows, existing):
    db.execute("""CREATE TABLE IF NOT EXISTS notion_article_origins(
        id TEXT PRIMARY KEY REFERENCES articles(id), source TEXT NOT NULL)""")
    db.execute('CREATE TABLE IF NOT EXISTS restricted_articles(id TEXT PRIMARY KEY)')
    counts = dict(hidden=0, unverified=0, already_imported=0, restrictions_added=0)
    for page, source, body, tags in rows:
        imported = db.execute('SELECT 1 FROM notion_article_origins WHERE id=?', (page,)).fetchone()
        if not imported and (page in existing or db.execute('SELECT 1 FROM articles WHERE id=?', (page,)).fetchone()):
            raise ValueError(f'页面标识已关联本地作品：{page}')
        if source['passwordSet']:
            counts['restrictions_added'] += db.execute(
                'INSERT OR IGNORE INTO restricted_articles(id) VALUES(?)', (page,)).rowcount
        if imported:
            counts['already_imported'] += 1
            continue
        title = source['title']
        status = 'hidden' if source['notionStatus'] == 'Invisible' else 'unverified'
        db.execute('INSERT INTO articles(id,title,body,status) VALUES(?,?,?,?)',
                   (page, title, body, 'draft'))
        db.execute('INSERT INTO notion_article_origins VALUES(?,?)',
                   (page, json.dumps(source, ensure_ascii=False)))
        db.execute('INSERT INTO article_metadata_versions(id,summary,tags,category) VALUES(?,?,?,?)',
                   (page, source.get('summary') or '', json.dumps(tags, ensure_ascii=False), source.get('category') or ''))
        db.execute('INSERT INTO publication_events(id,status,evidence,digest,rule_version) VALUES(?,?,?,?,2)',
                   (page, status, f'原 Notion 状态：{source["notionStatus"]}',
                    article_digest(dict(id=page, title=title, body=body))))
        counts[status] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbench', type=Path)
    parser.add_argument('--backup', type=Path, help='写入前创建 SQLite 备份。省略时只预演。')
    args = parser.parse_args()
    root = args.workbench
    path = root / '官网文章.sqlite3'
    rows = list(load_articles(root / '90-工作计划'))
    records = local_records(path, _baseline(root / 'data.js'), root / '官网编辑稿')
    existing = {row['notionPageId'] for row in records}
    with closing(sqlite3.connect(path.resolve().as_uri() + ('?mode=rw' if args.backup else '?mode=ro'), uri=True)) as source:
        with closing(sqlite3.connect(':memory:')) as preview:
            source.backup(preview)
            counts = sync(preview, rows, existing)
        if args.backup and (counts['hidden'] or counts['unverified'] or counts['restrictions_added']):
            args.backup.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(args.backup)) as backup:
                source.backup(backup)
            with source:
                source.execute('BEGIN IMMEDIATE')
                counts = sync(source, rows, existing)
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == '__main__':
    main()
