"""按作品 ID 维护可在 Mac 编辑器打开的官网工作稿。"""
import json
import re
import subprocess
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

def prepare(db, root, article_id):
    file = path(root, article_id)
    row = db.execute('SELECT title,body FROM articles WHERE id=?',(article_id,)).fetchone()
    if row is None:
        works = json.loads((root/'data.js').read_text().split('=',1)[1].strip().rstrip(';'))
        source = next((w for w in works if w['id']==article_id),{})
        title = source.get('title') or '未命名文章'
        body = source.get('body') or '# '+title+'\n'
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
