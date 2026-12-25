"""在当前 Windows 用户目录增量缓存飞书正文。"""

import ctypes
import hashlib
import html
import json
import os
import re
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from read import children, feishu, node_token

ROOT = Path(os.environ["LOCALAPPDATA"]) / "feishu-kb"


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


# 用 Windows DPAPI 绑定当前用户，正文和向量均不以明文落盘。
def protect(raw, decrypt=False):
    buf = ctypes.create_string_buffer(raw)
    src, dst = Blob(len(raw), ctypes.addressof(buf)), Blob()
    api = ctypes.windll.crypt32
    transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not transform(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise RuntimeError("Windows 用户加密操作失败。请用建库的 Windows 用户在获准的本机环境运行。")
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


# 用文档标识的摘要命名缓存，防止标题泄露和同名冲突。
def key(value):
    return hashlib.sha256(value.encode()).hexdigest()


# 原子替换本机缓存，保留完整的上一次结果直到新文件写好。
def save(path, value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(protect(zlib.compress(raw, 2)))
    tmp.replace(path)


# 只在本机内存中解密缓存。
def load(path):
    return json.loads(zlib.decompress(protect(path.read_bytes(), decrypt=True)))


# 遍历本人拥有的全部搜索结果，校验域名与分页连续性。
def inventory(order):
    args, seen, records = [], set(), {}
    total = 0
    while True:
        page = feishu("drive", "+search", "--mine", "--query", "", "--page-size", "20",
                      "--sort", order, *args)
        total = max(total, int(page.get("total") or 0))
        for item in page.get("results", []):
            meta = item["result_meta"]
            url = re.split(r"[?#]", meta["url"])[0]
            if not re.fullmatch(r"https://[A-Za-z0-9-]+\.feishu\.cn/[\w/-]+", url):
                raise ValueError("搜索返回非预期文档链接，请检查飞书地址。")
            records[key(meta["token"])] = dict(
                url=url, title=html.unescape(re.sub("<[^>]+>", "", item["title_highlighted"])),
                kind=meta["doc_types"], edited=str(meta["update_time"]))
        if not page.get("has_more"):
            break
        cursor = page.get("page_token")
        if not cursor or cursor in seen:
            raise RuntimeError("分页未完成，保留上一版索引。")
        seen.add(cursor)
        args = [f"--page-token={cursor}"]
    if not records:
        raise RuntimeError("未获取本人资料，保留上一版索引。")
    return records, total


# 按私人空间隔离缓存，确认知识地图属于首页后才允许同步。
def library():
    space = feishu("wiki", "spaces", "get", "--params", '{"space_id":"my_library"}')["space"]
    if space["space_type"] != "my_library" or space["visibility"] != "private":
        raise RuntimeError("目标不是私人文档库，停止同步。")
    home = node_token("个人知识库｜首页")
    target = node_token("知识地图", home)
    directory = ROOT / key(space["space_id"])
    directory.mkdir(exist_ok=True, parents=True)
    return directory, home, target


# 搜索可能漏列已入库的专题，只从登记过的私人目录补查对应原文。
def include_saved_topics(directory, docs):
    state = ROOT / "capture" / "state.dat"
    if not state.exists():
        return
    missing = {}
    for event in load(state)["events"].values():
        if event.get("space") != directory.name or not event.get("parent"):
            continue
        token = event["url"].rstrip("/").split("/")[-1]
        if key(token) not in docs:
            missing.setdefault(event["parent"], {})[token] = event["url"]
    for parent, urls in missing.items():
        for node in children(parent):
            token = node["node_token"]
            if (token in urls and node["parent_node_token"] == parent and key(node["space_id"]) == directory.name
                    and node["node_type"] == "origin" and node["obj_type"] == "docx"):
                docs[key(token)] = dict(title=node["title"], url=urls[token], kind="DOCX",
                                        edited=str(node["obj_edit_time"]))


# 仅更新新增或改过的原文，索引页不回流，失败文档留给下次补齐。
def harvest(directory, home, target, previous):
    docs, total = inventory("create_time")
    # 飞书分页偶有重复条目，预估总数也可能多一条。丢失旧文档时用另一种顺序核对。
    if len(docs) < total - 1 or previous.keys() - docs.keys():
        extra, _ = inventory("edit_time")
        docs.update(extra)
        if len(docs) < total - 1:
            raise RuntimeError("两个排序的合并结果仍有缺口，保留原索引和地图。")
    include_saved_topics(directory, docs)
    for token in (home, target):
        if key(token) not in docs:
            raise RuntimeError("搜索未列出私人首页或地图，停止同步。")
        del docs[key(token)]
    pending = []
    for uid, meta in docs.items():
        path = directory / (uid + ".note")
        if path.exists() and load(path)["meta"] == meta:
            continue
        pending.append((uid, meta))
    print(f"本人资料 {len(docs)}，本轮需更新 {len(pending)}", flush=True)

    # 多个文档独立读取，单篇缺权限时仍能完成其余资料。
    def fetch(pair):
        uid, meta = pair
        content = ""
        if meta["kind"] in ("DOCX", "DOC"):
            try:
                data = feishu("docs", "+fetch", "--doc", meta["url"], "--doc-format", "markdown")
                content = data["document"]["content"]
            except RuntimeError as exc:
                return uid, str(exc)
        save(directory / (uid + ".note"), {"meta": meta, "content": content})
        return uid, None

    failures = {}
    with ThreadPoolExecutor(max_workers=3) as workers:
        for number, (uid, error) in enumerate(workers.map(fetch, pending), 1):
            if error:
                failures[uid] = error
            if number % 30 == 0:
                print(f"已处理 {number}/{len(pending)}", flush=True)
    if failures:
        print(f"正文读取失败 {len(failures)}，示例：{next(iter(failures.values()))}", flush=True)
    return docs, failures
