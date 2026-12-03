"""比较拟恢复范围与隔离包的作品、规范地址及历史网址。"""
import argparse
import json
from pathlib import Path


def compare(expected, entries):
    issues = []
    for rows, label in ((expected, "恢复清单"), (entries, "发布包")):
        if len({row["workId"] for row in rows}) != len(rows):
            issues.append(label + "有重复作品标识")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", type=Path, help="拟恢复范围 JSON")
    parser.add_argument("bundle", type=Path, help="隔离包目录")
    args = parser.parse_args()
    scope = json.loads(args.scope.read_text())
    manifest = json.loads((args.bundle / "manifest.json").read_text())
    records = json.loads((args.bundle / "lib/db/confirmed.json").read_text())
    if manifest["scope"] != "isolated-publication":
        parser.exit(1, "发布包类型不匹配\n")
    issues = compare(scope["works"], manifest["entries"])
    actual = [dict(workId=r["workId"], canonicalPath=r["href"], aliases=r["aliases"]) for r in records]
    issues.extend("正文索引：" + issue for issue in compare(scope["works"], actual))
    if issues:
        parser.exit(1, "\n".join(issues) + "\n")
    print(f"范围与网址相符，共 {len(actual)} 条。生产公开许可另行确认。")


if __name__ == "__main__":
    main()
