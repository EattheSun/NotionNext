"""比较拟恢复范围与隔离包的作品、规范地址及历史网址。"""
import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from html.parser import HTMLParser
from xml.etree import ElementTree
from pathlib import Path


def compare(expected, entries):
    issues = []
    for rows, label in ((expected, "恢复清单"), (entries, "发布包")):
        if len({row["workId"] for row in rows}) != len(rows):
            issues.append(label + "有重复作品标识")
    route_owners = {}
    for row in entries:
        for route in {row["canonicalPath"], *row["aliases"]}:
            owner = route_owners.setdefault(route, row["workId"])
            if owner != row["workId"]:
                issues.append("同一网址指向多个作品 " + route)
    by_id = {row["workId"]: row for row in entries}
    wanted = {row["workId"] for row in expected}
    for extra in sorted(by_id.keys() - wanted):
        issues.append("多收作品 " + extra)
    for row in expected:
        item = by_id.get(row["workId"])
        if item is None:
            issues.append("漏收作品 " + row["workId"])
            continue
        if row["canonicalPath"] != item["canonicalPath"]:
            issues.append("规范地址变化 " + row["workId"])
        accepted = set(item["aliases"]) | {item["canonicalPath"]}
        for route in sorted(set(row["requiredRoutes"]) - accepted):
            issues.append("缺少旧地址 " + route)
    return issues


class BodyImages(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = set()

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.sources.add(dict(attrs).get("src", ""))


def check_outputs(bundle, manifest, records):
    issues = []
    origin = manifest["site"]["origin"]
    posts = [r for r in records if r["type"] == "Post"]
    expected = [(r["feedId"], origin + r["href"]) for r in posts]
    rss = bundle / "public/rss"
    items = json.loads((rss / "feed.json").read_text())["items"]
    atom = ElementTree.parse(rss / "atom.xml").findall("{*}entry")
    xml = ElementTree.parse(rss / "feed.xml").findall("./channel/item")
    for name, actual in (
        ("JSON Feed", [(r["id"], r["url"]) for r in items]),
        ("Atom", [(r.findtext("{*}id"), r.find("{*}link").get("href")) for r in atom]),
        ("RSS", [(r.findtext("guid"), r.findtext("link")) for r in xml]),
    ):
        if actual != expected:
            issues.append(name + "的作品、顺序或网址与正文索引不符")
    images = BodyImages()
    for r in records:
        images.feed(r["localHtml"])
        if r["pageCoverThumbnail"]:
            images.sources.add(r["pageCoverThumbnail"])
    media = {m["name"]: m["sha256"] for m in manifest["media"]}
    actual_files = {"/" + f.relative_to(bundle / "public").as_posix()
                    for f in (bundle / "public/media").rglob("*") if f.is_file()}
    if images.sources != media.keys() or images.sources != actual_files:
        issues.append("正文、封面、清单和公开目录中的配图集合不一致")
    for name, digest in media.items():
        if not re.fullmatch(r"/media/[a-f0-9]{64}\.(png|jpe?g|gif|webp)", name):
            issues.append("配图路径格式有误")
            continue
        f = bundle / "public" / name[1:]
        if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            issues.append("配图缺失或内容有变：" + name)
    return issues


def check_current_permissions(database, records):
    from local_server import publication_fields

    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        rows = db.execute('SELECT articles.*, historicalUrl FROM articles LEFT JOIN historical_routes USING(id)')
        live = {row['id'] for row in rows if publication_fields(db, row)['publicationStatus'] == 'live'}
    packaged = {record['workId'] for record in records}
    return ([f'包中作品已无公开授权：{work}' for work in sorted(packaged - live)]
            + [f'包中缺少当前上线作品：{work}' for work in sorted(live - packaged)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", type=Path, help="拟恢复范围 JSON")
    parser.add_argument("bundle", type=Path, help="隔离包目录")
    parser.add_argument("--receipt", type=Path, help="对照同一候选已归档的实机验收清单，核查正文摘要")
    parser.add_argument("--current-workbench", type=Path, help="切换或回退前，以只读方式比对当前工作台的公开授权")
    args = parser.parse_args()
    scope = json.loads(args.scope.read_text())
    manifest = json.loads((args.bundle / "manifest.json").read_text())
    records = json.loads((args.bundle / "lib/db/confirmed.json").read_text())
    if manifest["scope"] != "isolated-publication":
        parser.exit(1, "发布包类型不匹配\n")
    issues = compare(scope["works"], manifest["entries"])
    actual = [dict(workId=r["workId"], canonicalPath=r["href"], aliases=r["aliases"]) for r in records]
    issues.extend("正文索引：" + issue for issue in compare(scope["works"], actual))
    issues.extend(check_outputs(args.bundle, manifest, records))
    if args.current_workbench:
        issues.extend(check_current_permissions(args.current_workbench, records))
    if args.receipt:
        receipt = json.loads(args.receipt.read_text())
        if receipt["releaseId"] != manifest["releaseId"]:
            issues.append("验收清单属于其他发布版本")
        expected_bodies = {r["workId"]: r["bodySha256"] for r in receipt["works"]}
        bodies = {r["workId"]: hashlib.sha256(r["localHtml"].encode()).hexdigest() for r in records}
        if expected_bodies != bodies:
            issues.append("正文内容与已归档版本不符")
    if issues:
        parser.exit(1, "\n".join(issues) + "\n")
    print(f"范围与网址相符，共 {len(actual)} 条。部署时机按切换流程确认。")


if __name__ == "__main__":
    main()
