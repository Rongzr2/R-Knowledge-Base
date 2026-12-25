"""按来源与内容识别笔记，只在指定私人页追加完整记录。"""

import html
import xml.etree.ElementTree as ET

from archive import key
from read import children, feishu

MARK = "知识记录 "


# 逐级核对真实节点，拒绝快捷方式、共享空间和同名目标。
def destination(path, topic):
    space = feishu("wiki", "spaces", "get", "--params", '{"space_id":"my_library"}')["space"]
    if space["space_type"] != "my_library" or space["visibility"] != "private":
        raise ValueError("非私人文档库。")
    parent = None
    for name in path:
        items = [n for n in children(parent) if n["title"] == name]
        if len(items) != 1:
            raise ValueError("私人目录缺失或重名。")
        node = items[0]
        if node["node_type"] != "origin" or node["space_id"] != space["space_id"]:
            raise ValueError("无法确认目标为私人原始节点。")
        parent = node["node_token"]
    if node.get("has_child") and topic != node["title"]:
        exact = [n for n in children(parent) if n["title"] == topic]
        if exact:
            if len(exact) != 1 or exact[0]["node_type"] != "origin" or exact[0]["space_id"] != space["space_id"]:
                raise ValueError("已有专题归属不明确。")
            node = exact[0]
    if node["obj_type"] != "docx" or node["title"] in ("知识地图", "个人知识库｜首页"):
        raise ValueError("需指定可追加的私人文档。")
    return "https://www.feishu.cn/wiki/" + node["node_token"], node["title"]


# 同一事件的多次实验使用同一专题标识，不同证据仍可独立追溯。
def event_id(note):
    return key(note["category"] + "/" + note["topic"].strip().casefold())[:16]


# 原话和方法单独保存，避免把被用户删去的上下文带回飞书。
def fields(note):
    return [(label, text) for label, text in note.items() if label not in ("topic", "category")]


# 对正文和专题计算稳定指纹，忽略字段排列及来源差异。
def fingerprint(note):
    return key(event_id(note) + str(sorted(fields(note))))[:24]


# 把技术状态、日期和本地来源放进同一段，换种问法检索时仍能追溯。
def lines(item):
    note = item["note"]
    return [note["topic"], *(f"{label}｜{text}" for label, text in fields(note)),
            f"来源｜{item['date']} · 本机会话 {item['sid']} · 专题 {event_id(note)} · {fingerprint(note)[:8]}",
            MARK + fingerprint(note)]


# 通过同一链接回读标题、版本和段落，禁止对截断的结果执行写入。
def fetch(url, title):
    data = feishu("docs", "+fetch", "--doc", url, "--detail", "with-ids")
    doc = data["document"]
    root = ET.fromstring("<root>" + doc["content"] + "</root>")
    if (root.findtext("title") != title or data.get("has_more") or doc.get("has_more")
            or int(doc["revision_id"]) <= 0):
        raise ValueError("目标标题、版本或完整性不符。")
    return str(doc["revision_id"]), ["".join(c.itertext()) for c in root]


# 先检查远端指纹及完整正文，再用最新版本追加，绝不覆盖人工内容。
def append(item, path, persist):
    expected = lines(item)
    url, title = destination(path, expected[0])
    if item.get("url", url) != url:
        raise ValueError("写入目标发生变化。")
    rev, before = fetch(url, title)
    marker = expected[-1]
    if marker in before:
        end = before.index(marker) + 1
        actual = before[end-len(expected):end]
        if (before.count(marker) != 1 or actual[:-2] != expected[:-2]
                or not actual[-2].startswith("来源｜") or ("revision" in item and actual != expected)):
            raise ValueError("原记录被手工修改，请核对。")
        return url, item.get("operation", "跳过")
    if item.get("revision") and item["revision"] != rev:
        raise ValueError("上次写入结果不明且版本已变化，请核对。")
    if any(marker in line for line in before) or expected[-2] in before:
        raise ValueError("检测到不完整记录。")
    operation = "补充" if expected[0] in before else "新增"
    item.update(url=url, revision=rev, operation=operation)
    persist()
    body = "<h2>" + html.escape(expected[0]) + "</h2>"
    body += "".join(f"<p>{html.escape(line)}</p>" for line in expected[1:])
    feishu("docs", "+update", "--doc", url, "--revision-id", rev,
           "--command", "append", "--doc-format", "xml", "--content", "-", body=body)
    _, after = fetch(url, title)
    if after != before + expected:
        raise ValueError("写后核对未通过。")
    return url, operation
