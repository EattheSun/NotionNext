"""从独立本地预期逐篇验收 HTTP 读者页面、发布日期、阅读统计及封面。"""
import argparse
import hashlib
import html
import json
from pathlib import Path
import re
from reader_acceptance import fetcher


def read(path):
    return json.loads(path.read_text())


def original_word_count(text):
    collapsed = re.sub(r'[\x00-\xff]+', '*', re.sub(r'\s+', '龘', text))
    return len(collapsed.replace('龘', '').encode('utf-16-le')) // 2


def check(origin, bundle, address=None, expected_build=None):
    source = Path(__file__).resolve().parent / '90-工作计划'
    dates = read(source / '官网发布日期逐篇隔离核对.json')
    covers = {r['workId']: r for r in read(source / 'Notion恢复-17篇公开文章封面回执.json')}
    records = {r['workId']: r for r in read(bundle / 'lib/db/confirmed.json')}
    by_id = {r['作品ID']: r for r in dates['逐作品']}
    if len(by_id) != 17 or set(records) != set(by_id) or set(covers) != set(by_id):
        raise ValueError('工作台日期、原图与隔离包作品清单不一致')
    get = fetcher(origin, address)

    def body(path):
        status, data = get(path)
        if status != 200:
            raise ValueError(f'{path} HTTP {status}')
        return data

    def page_markup(path):
        document = body(path).decode()
        markup, marker, data = document.partition('<script id="__NEXT_DATA__"')
        if not marker:
            raise ValueError(f'{path} 缺少页面构建信息')
        payload = json.loads(data.split('>', 1)[1].split('</script>', 1)[0])
        build = payload.get('buildId')
        if not build or (expected_build and build != expected_build):
            raise ValueError(f'{path} 页面构建标识与验收版本不符')
        return markup, build

    homepage, build_id = page_markup('/')
    section = homepage.partition('最新发布')[2]
    actual = [[html.unescape(title), day] for title, day in re.findall(
        r'<div class="line-clamp-2 menu-link">([^<]+)</div><div class="text-gray-400">([^<]+)</div>', section)]
    expected = [[by_id[k]['作品'], by_id[k]['工作台发布日期']] for k in dates['隔离最新发布前六项']]
    if actual != expected:
        raise ValueError(f'最新发布顺序或日期不符 {actual}')
    results = []
    for key, row in records.items():
        content, article_build = page_markup(row['href'])
        if article_build != build_id:
            raise ValueError(f"{row['href']} 与首页构建标识不同")
        header = content.partition('id="post-bg"')[2].partition('</section>')[0]
        def required(pattern):
            match = re.search(pattern, header)
            if not match:
                raise ValueError(f"{row['href']} 缺少 {pattern}")
            return match.group(1)
        day = required(r'发布\s*(?:<!--.*?-->\s*)*(\d{4}-\d\d-\d\d)')
        words = int(required(r'id="wordCount">(\d+)</span>'))
        minutes = int(required(r'id="readTime">(\d+)</span>'))
        image = required(r'(?:data-src|src)="(/media/[a-f0-9]{64}\.[a-z]+)"[^>]*id="post-cover"')
        digest = hashlib.sha256(body(image)).hexdigest()
        count = original_word_count(row['searchText'])
        expected_values = (by_id[key]['工作台发布日期'], count, count // 400 + 1, covers[key]['sha256'])
        if (day, words, minutes, digest) != expected_values:
            raise ValueError(f"{row['href']} 读者页面与本地预期不符")
        results.append(dict(作品ID=key, 地址=row['href'], 发布日期=day, 字数=words, 阅读分钟=minutes, 头图=image, 原图摘要=digest))
    return dict(入口=origin, 候选=bundle.name, 构建标识=build_id, 最新发布=actual, 文章=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin')
    parser.add_argument('bundle', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--address', help='指定 HTTPS 源站 IP，保留域名与证书校验')
    parser.add_argument('--build-id', help='交付包内的 Next.js 构建标识')
    args = parser.parse_args()
    result = check(args.origin.rstrip('/'), args.bundle, args.address, args.build_id)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(f"通过 {len(result['文章'])} 篇详情和 {len(result['最新发布'])} 项侧栏")
