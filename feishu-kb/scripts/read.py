"""用 personal-docs 读取飞书个人知识库，不保存文档副本。"""

import argparse
import html
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

CLI = Path(os.environ["APPDATA"]) / "npm/node_modules/@larksuite/cli/bin/lark-cli.exe"
PAGES = (
    "首页", "知识地图", "关于我", "当前目标", "我的能力地图", "正在进行的事情", "个人成长记录",
)


# 沿用 Windows 为飞书配置的网络出口，只影响当前 CLI 进程。
def cli_env():
    env = os.environ.copy()
    if not env.get("HTTPS_PROXY"):
        proxy = urllib.request.getproxies().get("https")
        if proxy and not urllib.request.proxy_bypass("accounts.feishu.cn"):
            env["HTTPS_PROXY"] = proxy
    return env


# 通过已绑定的用户身份调用接口，只显示便于排错的信息。
def feishu(*args, body=None):
    command = [CLI, "--profile", "personal-docs", *args, "--as", "user"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=60, env=cli_env(),
                                input=body.encode("utf-8") if body is not None else None)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"飞书 CLI 无法运行或超时，请检查安装和网络。{exc.__class__.__name__}") from exc

    for raw in (result.stdout, result.stderr):
        if not raw.strip():
            continue
        try:
            reply = json.loads(raw)
        except ValueError:
            continue
        if result.returncode == 0 and reply.get("ok") and reply.get("identity") == "user":
            return reply["data"]
        error = reply.get("error") or {}
        message = re.sub(r"https?://\S+|[A-Za-z0-9_-]{22,}", "[隐藏]", error.get("message", ""))
        raise RuntimeError(f"飞书操作失败 {error.get('type', '')} {error.get('code', '')} {message[:220]}")
    raise RuntimeError(f"飞书未返回可用数据，退出码 {result.returncode}。请检查网络和 personal-docs 登录状态。")


# 分页读取私人目录的直接子节点。
def children(parent=None):
    params = {"space_id": "my_library", "page_size": 50}
    if parent:
        params["parent_node_token"] = parent
    seen = set()
    while True:
        page = feishu("wiki", "nodes", "list", "--params", json.dumps(params))
        yield from page.get("items", [])
        if not page.get("has_more"):
            break
        token = page.get("page_token")
        if not token or token in seen:
            raise RuntimeError("私人目录分页不完整。")
        seen.add(token)
        params["page_token"] = token


# 在指定层级查找唯一同名节点，避免选中其他知识库里的笔记。
def node_token(title, parent=None):
    matches = [item["node_token"] for item in children(parent) if item["title"] == title]
    if len(matches) != 1:
        raise SystemExit(f"找到 {len(matches)} 个「{title}」，请检查个人文档库的目录或直接提供链接。")
    return matches[0]


# 使用当前账号的私人首页和子页，仓库中不存放个人页面地址。
def page_url(name):
    home = node_token("个人知识库｜首页")
    token = home if name == "首页" else node_token(name, home)
    return f"https://www.feishu.cn/wiki/{token}"


# 保留命中行的上级标题，方便区分月记日期和不同项目中的同名文档。
def excerpts(content, words):
    headings = {}
    previous = ()
    found = False
    for line in content.splitlines():
        heading = re.match(r"^(#{1,9})\s", line)
        if heading:
            level = len(heading[1])
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = line
        if not any(word in line.casefold() for word in words):
            continue
        current = tuple(headings.values())
        if current != previous:
            print(*current, sep="\n")
            previous = current
        if not heading:
            print(line)
        found = True
    if not found:
        print("本文未匹配到关键词。")


# 在本人文档中查找候选标题，或读取一个核心页面和指定原文。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page", nargs="?", help="、".join(PAGES) + "，或飞书文档链接")
    parser.add_argument("--find", nargs="+", help="在页面中匹配任意一个关键词")
    parser.add_argument("--search", help="在本人拥有的文档中搜索")
    args = parser.parse_args()
    if args.search is not None:
        if args.page or args.find or not args.search.strip():
            parser.error("--search 只接受独立的非空搜索词")
        data = feishu("drive", "+search", "--mine", "--query", args.search,
                           "--page-size", "20", "--sort", "edit_time")
        rows = data.get("results", [])
        print(f"本页 {len(rows)} 条，后续页{'有' if data.get('has_more') else '无'}")
        for row in rows:
            meta = row["result_meta"]
            title = html.unescape(re.sub(r"<[^>]+>", "", row["title_highlighted"]))
            print(title, meta["doc_types"], meta["url"].split("?")[0])
        return

    url = args.page or ""
    if url in PAGES:
        url = page_url(url)
    url = re.split(r"[?#]", url)[0]
    if not re.fullmatch(r"https://[a-zA-Z0-9-]+\.feishu\.cn/(?:wiki|docx|docs)/[a-zA-Z0-9_-]+/?", url):
        parser.error("请提供核心页名或飞书文档链接")
    doc = feishu("docs", "+fetch", "--doc", url, "--doc-format", "markdown")["document"]
    print(url)
    if args.find:
        excerpts(doc["content"], [word.casefold() for word in args.find])
    else:
        print(doc["content"])


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from error
