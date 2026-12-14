"""个人知识库的本地检索和增量维护入口。"""

import argparse
import sys
import xml.etree.ElementTree as ET
from datetime import datetime

from archive import ROOT, harvest, library, load, save
from map_update import publish
from semantic import build, encode, extract, matches


# 更新按章节提取的候选，去掉已被改写、删除或失去关联依据的内容。
def highlights(index, added, old):
    current = extract(index, added)
    rows = {(uid, section, text) for uid, section, text in index["rows"]}
    texts = {(uid, text) for uid, _, text in rows}
    fresh = {(h["uid"], h["section"]) for h in current}
    for h in old:
        uid, section = h["uid"], h["section"]
        if (uid, section) in fresh or (uid, section, h["text"]) not in rows:
            continue
        if h["related"] and (h["related"], h["evidence"]) not in texts:
            h = dict(h, related=None, evidence="")
        current.append(h)
    return current, len(fresh)


# 先保存完整的本地快照，再按需发布地图。失败时不写残缺目录。
def sync(write):
    directory, home, target = library()
    path = directory / "index.dat"
    old = load(path) if path.exists() else {}
    if old and old["target"] != target:
        raise RuntimeError("知识地图目标已变化，请核实对应的私人空间。")
    docs, failures = harvest(directory, home, target, old.get("docs", {}))
    if failures:
        raise RuntimeError("有原文读取失败，旧快照及线上地图保持不变。")
    index, added = build(directory, docs, old)
    index["highlights"], count = highlights(index, added, old.get("highlights", []))
    index.update(target=target, synced=datetime.now().astimezone().isoformat(timespec="minutes"),
                 published=old.get("published", ""))
    save(path, index)
    # 只清理本工具创建且本轮确认已不在资料清单内的缓存。
    for uid in old.get("docs", {}).keys() - docs.keys():
        if len(uid) == 64 and all(c in "0123456789abcdef" for c in uid):
            (directory / (uid + ".note")).unlink(missing_ok=True)
    print(f"本轮新增或修订的候选摘录 {count} 条。")
    status(index)
    if write:
        fingerprint, message = publish(target, index, index["published"])
        if fingerprint != index["published"]:
            index["published"] = fingerprint
            save(path, index)
        print(message)


# 报告实际覆盖范围，区分正文、仅标题与推测关联。
def status(index):
    docs = index["docs"]
    passages = [r for r in index["rows"] if r[2]]
    n = len({r[0] for r in passages})
    other = sum(d["kind"] not in ("DOCX", "DOC") for d in docs.values())
    print(f"同步时间 {index['synced']}，资料 {len(docs)}，正文 {n} 篇 / {len(passages)} 个片段，"
          f"仅标题 {len(docs)-n} 条（其中附件、表格等 {other} 条）。")
    print(f"候选摘录 {len(index['highlights'])} 条，有跨文档关联 {sum(bool(h['related']) for h in index['highlights'])} 条。")


# 离线只访问当前用户的唯一快照，跨账号时不自动挑选。
def snapshot():
    paths = list(ROOT.glob("*/index.dat"))
    if len(paths) != 1:
        raise RuntimeError(f"本机存在 {len(paths)} 份索引。请确认账号并运行 sync，不能跨账号混查。")
    return load(paths[0])


# 只读展示最近提取的原句和可回查的相似段落。
def recent(index, count):
    docs = index["docs"]
    for h in index["highlights"][:count]:
        src = docs[h["uid"]]
        print(src["title"], h["section"], src["url"])
        print(h["text"])
        if h["related"]:
            dest = docs[h["related"]]
            print("相似段落（候选）", dest["title"], dest["url"], h["evidence"])


# 检索与同步分离，只有显式的 sync --publish 可以修改飞书。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check")
    sub.add_parser("status")
    sub.add_parser("sync").add_argument("--publish", action="store_true")
    for name in ("search", "recent"):
        command = sub.add_parser(name)
        command.add_argument("--limit", type=int, default=6)
        if name == "search":
            command.add_argument("query")
    args = parser.parse_args()
    if args.action == "check":
        pair = encode(["语义检索", "检索相关知识"])
        print(f"本地模型就绪，向量维度 {pair.shape[1]}")
    elif args.action == "sync":
        sync(args.publish)
    elif args.action == "status":
        status(snapshot())
    else:
        if not 1 <= args.limit <= 100:
            parser.error("--limit 应在 1 到 100 之间")
        index = snapshot()
        print("本地快照", index["synced"])
        if args.action == "recent":
            recent(index, args.limit)
        elif not args.query.strip():
            parser.error("请提供非空问题")
        else:
            for doc, section, text in matches(index, args.query.strip(), args.limit):
                print(doc["title"], section, doc["url"], sep="  ")
                print(text or "仅标题，未索引正文")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
        sys.exit(str(exc))
