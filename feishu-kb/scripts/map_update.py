"""只维护知识地图中的一个专用块，其他块由用户管理。"""

import html
from collections import Counter
import xml.etree.ElementTree as ET

from archive import key
from read import feishu

MARKER = "新增资料与关联建议 · 自动维护"


# 对比文字和链接，忽略飞书分配的块标识与样式。
def signature(block):
    if block is None:
        return ""
    return key("".join(block.itertext()).strip() + "\n" + "\n".join(a.get("href", "") for a in block.iter("a")))


# 读取受保护的原目录和独立自动块，禁止把不明确的位置当成写入目标。
def inspect_map(content):
    root = ET.fromstring(f"<root>{content}</root>")
    if root.findtext("title") != "知识地图":
        raise ValueError("知识地图标题不符，未写入。")
    regions = [c for c in root if c.tag == "callout" and MARKER in "".join(c.itertext())]
    if len(regions) > 1:
        raise ValueError("发现重复自动区域，未写入。")
    current = regions[0] if regions else None
    if current is not None:
        root.remove(current)
    links = {a.get("href", "").split("?")[0].rstrip("/").split("/")[-1] for a in root.iter("a")}
    return current, links, signature(root)


# 将原文标题安全地放入链接，不把月记正文或个人摘录复制到地图。
def link(doc):
    return f'<a href="{html.escape(doc["url"])}">{html.escape(doc["title"] or "未命名")}</a>'


# 补齐原目录没有的文档，并用可回查的链接展示相似主题。
def render(index, links):
    docs = index["docs"]
    missing = [d for d in docs.values() if d["url"].split("/")[-1] not in links]
    missing.sort(key=lambda d: (-int(d["edited"]), d["url"]))
    count = sum(bool(r[2]) for r in index["rows"])
    texts = len({r[0] for r in index["rows"] if r[2]})
    lines = [f"<p><b>{MARKER}</b></p>",
             f"<p>本机可检索 {texts} 篇正文、{count} 个段落片段。另有 {len(docs)-texts} 条仅收录标题。首页和本地图不参与检索。</p>",
             f"<p><b>原目录之外的资料</b>　{len(missing)} 条</p>"]
    for i in range(0, len(missing), 4):
        lines.append("<p>" + "　·　".join(link(d) for d in missing[i:i+4]) + "</p>")
    lines.append("<p><b>近期关联建议</b>　根据段落相似度匹配，请以原文为准。</p>")
    pairs, shown = set(), Counter()
    labels = ("仿射", "坐标", "旋转中心", "标定", "相机", "调平", "模板", "曝光", "光学", "部署",
              "日志", "代码", "算法", "面试", "羽毛球", "轮转", "步伐", "睡眠", "饮食", "训练", "写作")
    for r in index["highlights"]:
        left, right = r["uid"], r["related"]
        pair = frozenset((left, right))
        if not right or pair in pairs or shown[left] >= 2:
            continue
        topic = next((t for t in labels if t in r["text"] and t in r["evidence"]), "")
        if not topic and r["score"] < 0.78:
            continue
        pairs.add(pair)
        shown[left] += 1
        lines.append(f'<p>{topic or "语义相近"}　{link(docs[left])}　↔　{link(docs[right])}</p>')
        if len(pairs) == 6:
            break
    if not pairs:
        lines.append("<p>暂无新的跨文档匹配。</p>")
    return '<callout emoji="🔎" background-color="light-blue">' + "".join(lines) + "</callout>"


# 通过最新版本号增补或替换单块，写后核对手工区域及自动区域。
def publish(target, index, previous):
    url = "https://www.feishu.cn/wiki/" + target

    # 每次操作都读取实时版本，避免沿用旧的块 ID。
    def snapshot():
        doc = feishu("docs", "+fetch", "--doc", url, "--detail", "with-ids")["document"]
        return doc["revision_id"], *inspect_map(doc["content"])

    revision, current, links, original = snapshot()
    body = render(index, links)
    expected = signature(ET.fromstring(body))
    if expected == signature(current):
        return expected, "地图已是最新"
    if signature(current) != previous:
        raise RuntimeError("地图自动区域已被其他操作改动，保留现状，请核对后再同步。")
    command = ["append"] if current is None else ["block_replace", "--block-id", current.attrib["id"]]
    feishu("docs", "+update", "--doc", url, "--revision-id", str(revision),
           "--command", *command, "--doc-format", "xml", "--content", "-", body=body)
    _, after, _, untouched = snapshot()
    if signature(after) != expected or original != untouched:
        raise RuntimeError("地图写后核对未通过，停止后续写入。")
    return expected, "自动区域已更新，原目录未变"
