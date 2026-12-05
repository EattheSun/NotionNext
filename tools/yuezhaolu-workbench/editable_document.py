"""按作品 ID 维护可在 Mac 编辑器打开的官网工作稿。"""
import json
import re
import subprocess
from urllib.parse import unquote, urlsplit
from pathlib import Path

UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'

def path(root, article_id):
    if not re.fullmatch(UUID, article_id):
        raise ValueError('作品标识无效')
    folder = root / '官网编辑稿'
    file = folder / (article_id + '.md')
    if folder.is_symlink() or file.is_symlink():
        raise ValueError('编辑稿路径无效')
    return file

def synchronize(db, root):
    for row in db.execute('SELECT id,title,body,status FROM articles').fetchall():
        if not re.fullmatch(UUID, row['id']):
            continue
        file = path(root, row['id'])
        if not file.is_file():
            continue
        body = file.read_text(encoding='utf-8')
        if body == row['body']:
            continue
        db.execute('INSERT INTO revisions(id,title,body,status) VALUES(?,?,?,?)',tuple(row))
        db.execute("UPDATE articles SET body=?,status='draft' WHERE id=?", (body,row['id']))

def initial_body(root, source, title):
    if source.get('body'):
        return source['body']
    archives = [item['path'] for item in source.get('materials', [])
                if item.get('label') == '公众号归档原文']
    if len(archives) == 1:
        reference = urlsplit(archives[0])
        archive = (root / unquote(reference.path)).resolve()
        library = (root.parents[1] / '02-资料库' / '20-整理版资料').resolve()
        if (not reference.scheme and not reference.netloc and archive.is_relative_to(library)
                and archive.suffix.lower() == '.md' and archive.is_file()):
            return archive.read_text(encoding='utf-8')
    return '# ' + title + '\n'


def prepare(db, root, article_id, *, use_template=False):
    file = path(root, article_id)
    row = db.execute('SELECT title,body FROM articles WHERE id=?',(article_id,)).fetchone()
    if row is None:
        works = json.loads((root/'data.js').read_text().split('=',1)[1].strip().rstrip(';'))
        source = next((w for w in works if w['id']==article_id),{})
        title = source.get('title') or '未命名文章'
        body = initial_body(root, source, title)
        if use_template and not source and not file.exists():
            body += "\n" + (root / "官网文章模板.md").read_text(encoding="utf-8")
        db.execute("INSERT INTO articles(id,title,body,status) VALUES(?,?,?,'draft')",(article_id,title,body))
    else:
        body = row['body']
    file.parent.mkdir(exist_ok=True)
    try:
        with file.open('x',encoding='utf-8') as draft:
            draft.write(body)
    except FileExistsError:
        pass
    return file

def launch(file):
    subprocess.run(['/usr/bin/open','-R',str(file)],check=True,timeout=10)
