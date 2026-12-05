"""从原库快照生成独立关于页的私有验收目录。"""
import hashlib
import json
import re
import sys
from html import escape
from pathlib import Path
from uuid import UUID

PAGE = UUID('d08abf3c-5b2b-83ab-81db-0150dd09aa66')


def build(source, output):
    def read(name):
        return json.loads((source / name).read_text(encoding='utf-8'))

    fields = read('Notion恢复-现行字段快照.json')
    if fields['complete'] is not True:
        raise ValueError('独立页来源快照不完整')
    matches = [row for row in fields['items'] if UUID(row['notionPageId']) == PAGE]
    if not matches:
        return False
    if len(matches) != 1:
        raise ValueError('独立页标识重复')
    page = matches[0]
    flags = read('Notion恢复-密码字段核对.json')['passwordSetByPage']
    restrictions = {UUID(key): value for key, value in flags.items()}
    if type(restrictions.get(PAGE)) is not bool or len(restrictions) != len(flags):
        raise ValueError('原独立页公开范围需要核对')
    if page['type'] != 'Page' or page['notionStatus'] != 'Published' or restrictions[PAGE]:
        return False
    original = next(row for row in read('Notion恢复-页面正文暂存.json')['items'] if UUID(row['notionPageId']) == PAGE)
    if original['truncated'] or original['unknownBlockCount']:
        raise ValueError('原独立页正文不完整')
    assets = {row['reference']: row for row in read('Notion恢复-附件原件/附件核对.json')}
    images = {}
    blocks = []
    for line in map(str.strip, original['body'].splitlines()):
        if not line or line == '<p />' or re.fullmatch(r'</?synced-block-reference(?: [^>]*)?>', line):
            continue
        image = re.fullmatch(r'<image source="([^"]+)" />', line)
        if image:
            asset = assets[image[1]]
            name = asset['file']
            if not re.fullmatch(r'[0-9a-f]{64}\.jpg', name):
                raise ValueError('附件文件名不合法')
            data = (source / 'Notion恢复-附件原件' / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != name[:-4]:
                raise ValueError('附件校验失败')
            images[name] = data
            blocks.append(f'<img src="/media/{name}" alt="关于月昭配图">')
            continue
        heading = re.match(r'^(#{1,6}) (.*)', line)
        tag = 'h' + str(min(6, len(heading[1]) + 1)) if heading else 'p'
        text = '<br>'.join(map(escape, re.split(r'<br\s*/?>', heading[2] if heading else line)))
        blocks.append(f'<{tag}>{text}</{tag}>')
    title = escape(page['title'])
    html = (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>'
            '<style>main{max-width:45rem;margin:3rem auto;padding:0 1rem;line-height:1.7}img{max-width:100%;height:auto}</style>'
            f'<main data-page-id="{PAGE}"><h1>{title}</h1>' + '\n'.join(blocks) + '</main></html>')
    output.mkdir(exist_ok=False, parents=True)
    (output / 'media').mkdir()
    for name, data in images.items():
        (output / 'media' / name).write_bytes(data)
    for alias in (str(PAGE), PAGE.hex):
        directory = output / 'article' / alias
        directory.mkdir(parents=True)
        (directory / 'index.html').write_text(html, encoding='utf-8')

    return True


if __name__ == '__main__':
    if not build(Path(__file__).resolve().parent / '90-工作计划', Path(sys.argv[1])):
        sys.exit('原独立页不在公开范围内。')
