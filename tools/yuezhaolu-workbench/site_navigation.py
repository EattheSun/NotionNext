"""月昭录网站导航的两层排序、版本保存及 HEO 投影。"""

import json
import re
from urllib.parse import unquote, urlsplit

MAX_ITEMS = 100
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
PRIVATE_ROOTS = {
    "_next", "api", "workbench", "preview", "preview-media", "官网编辑稿", "月昭录官网隔离发布",
}
DEFAULT_LINKS = (
    ("home", "首页", "/"), ("archive", "归档", "/archive"), ("categories", "分类", "/category"),
    ("tags", "标签", "/tag"), ("search", "搜索", "/search"), ("about", "关于", "/about"),
    ("subscribe", "订阅", "/subscribe"),
)


class NavigationError(ValueError):
    """菜单配置有误，可在工作台直接显示。"""


class NavigationConflict(NavigationError):
    """编辑时导航已被另一个窗口更新。"""


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS site_navigation_versions(
            version INTEGER PRIMARY KEY, items_json TEXT NOT NULL
        )
    """)


def read(db):
    row = db.execute("SELECT version, items_json FROM site_navigation_versions ORDER BY version DESC LIMIT 1").fetchone()
    if row:
        return {"version": row[0], "items": json.loads(row[1])}
    return {
        "version": 0,
        "items": [
            {"id": id_, "label": label, "href": href, "parentId": None, "enabled": True}
            for id_, label, href in DEFAULT_LINKS
        ],
    }


def _href(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise NavigationError("菜单链接格式不正确。")
    href = value.strip()
    if not href:
        return href
    decoded = unquote(href)
    if "\\" in decoded or any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        raise NavigationError("菜单链接中含有无效字符。")
    try:
        parts = urlsplit(href)
        if href.startswith('/'):
            route = unquote(parts.path)
            if (parts.netloc or route.startswith('//') or
                    any(segment in ('.', '..') for segment in route.split('/')) or
                    route.split('/')[1].casefold() in PRIVATE_ROOTS):
                raise NavigationError("菜单只能链接到官网公开路径。")
            return href
        if parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password:
            _ = parts.port
            if any(char.isspace() for char in parts.hostname):
                raise NavigationError("菜单域名不正确。")
            return href
    except NavigationError:
        raise
    except ValueError as exc:
        raise NavigationError("菜单链接格式不正确。") from exc
    raise NavigationError("菜单链接请使用站内路径或完整的 HTTP、HTTPS 地址。")


def validate(items):
    """清理并核对菜单项。数组顺序代表同级显示顺序。"""
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise NavigationError(f"菜单最多支持 {MAX_ITEMS} 项。")
    cleaned = []
    by_id = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"id", "label", "href", "parentId", "enabled"}:
            raise NavigationError("菜单项字段缺失或包含未支持的字段。")
        id_, parent = item["id"], item["parentId"]
        if not isinstance(id_, str) or not ID.fullmatch(id_) or id_ in by_id:
            raise NavigationError("菜单项标识无效或重复。")
        if parent is not None and (not isinstance(parent, str) or not ID.fullmatch(parent)):
            raise NavigationError("上级菜单标识无效。")
        label = item["label"]
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 40 or any(ord(char) < 32 for char in label):
            raise NavigationError("请输入不超过 40 个字符的菜单名。")
        if not isinstance(item["enabled"], bool):
            raise NavigationError("菜单启用状态无效。")
        row = {"id": id_, "label": label.strip(), "href": _href(item["href"]), "parentId": parent, "enabled": item["enabled"]}
        cleaned.append(row)
        by_id[id_] = row
    parents = {item["parentId"] for item in cleaned if item["parentId"] is not None}
    for item in cleaned:
        parent = item["parentId"]
        if parent is not None and (parent not in by_id or by_id[parent]["parentId"] is not None):
            raise NavigationError("子菜单必须归属一级菜单，导航只支持两层。")
        if not item["href"] and (parent is not None or item["id"] not in parents):
            raise NavigationError("请为没有子菜单的项目填写链接。")
    return cleaned


def save(db, version, items):
    """调用方使用 BEGIN IMMEDIATE 锁住读取和保存。"""
    current = read(db)
    if type(version) is not int or version != current["version"]:
        raise NavigationConflict("导航已在其他窗口更新，请重新加载后再保存。")
    items = validate(items)
    if items != current["items"]:
        db.execute("INSERT INTO site_navigation_versions(items_json) VALUES(?)", (json.dumps(items, ensure_ascii=False),))
    return read(db)


def heo_menu(items):
    """映射到 HEO 的 name、title、show、href、subMenus。"""
    def link(item):
        return {
            "id": item["id"], "name": item["label"], "title": item["label"], "href": item["href"],
            "target": "_self" if item["href"].startswith('/') else "_blank",
            "show": True, "to": item["href"],
        }

    groups = {}
    for item in items:
        if item["parentId"] is not None and item["enabled"]:
            groups.setdefault(item["parentId"], []).append(link(item))
    result = []
    for item in items:
        if item["parentId"] is not None or not item["enabled"]:
            continue
        children = groups.get(item["id"], [])
        if not children and not item["href"]:
            continue
        menu = link(item)
        if children:
            menu["subMenus"] = children
        result.append(menu)
    return result
