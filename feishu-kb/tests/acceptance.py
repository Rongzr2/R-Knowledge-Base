"""仅在获准时显式运行。使用私人首页下的独立测试页和虚构数据。"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from capture import BASE, empty, enqueue, rules_from
from notes import append, destination, fetch
from read import children, feishu, node_token
from turns import extract

TITLE = "知识库 V2.0 验收｜虚构样例"
NOTICE = "本页仅供检索和去重验收。所有数值、现象及结论均为虚构，请勿用作实际项目依据。"
TARGET = ["个人知识库｜首页", TITLE]


# 只允许在指定私人首页新建一次；遇到同名人工页面则停止。
def prepare(write):
    space = feishu("wiki", "spaces", "get", "--params", '{"space_id":"my_library"}')["space"]
    if space["visibility"] != "private" or space["space_type"] != "my_library":
        raise ValueError("不是私人库。")
    home = node_token(TARGET[0])
    root = next(n for n in children() if n["node_token"] == home)
    if root["node_type"] != "origin" or root["space_id"] != space["space_id"]:
        raise ValueError("首页归属不符。")
    if not any(n["title"] == TITLE for n in children(home)):
        if not write:
            print("未找到验收页。")
            return
        feishu("docs", "+create", "--parent-token", home, "--title", TITLE,
               "--doc-format", "xml", "--content", "-", body=f"<p>{NOTICE}</p>")
    url, title = destination(TARGET, TITLE)
    _, before = fetch(url, title)
    if NOTICE not in before:
        raise ValueError("同名页面缺少测试说明，停止。")
    print("验收页", url, "记录数", sum(s.startswith("知识记录 ") for s in before), flush=True)
    return url


# 在独立进程同步索引并换词检索，屏蔽未命中的其他私人笔记。
def check_search(url):
    cmd = [sys.executable, "-B", "-X", "utf8", str(BASE / "scripts/kb.py")]
    subprocess.run([*cmd, "sync"], check=True)
    result = subprocess.run([*cmd, "search", "虚构案例里相机看到物体往右，平台该朝哪边走？",
                             "--limit", "10"], capture_output=True, encoding="utf-8", check=True)
    token = url.rsplit("/", 1)[1]
    lines = result.stdout.splitlines()
    for i, line in enumerate(lines):
        if TITLE in line and token in line:
            context = "\n".join(lines[i+1:i+3])
            if all(word in context for word in ("20 px", "Y 轴还没测", "2026-12-22", "demo-calibration")):
                print("独立进程检索已核对原链接、日期、来源和后续实测。")
                return
    raise ValueError("检索未找到带完整后续证据的验收记录。")


# 只测试两个固定的虚构事件，每条写后另起请求核对远端去重。
def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-test-page", action="store_true")
    parser.add_argument("--verify-search", action="store_true")
    args = parser.parse_args()
    url = prepare(args.write_test_page)
    if not args.write_test_page:
        if args.verify_search:
            if not url:
                raise ValueError("缺少验收页，无法核对检索。")
            check_search(url)
        return
    examples = json.loads((BASE / "examples.json").read_text(encoding="utf-8-sig"))
    rules = rules_from(BASE / "rules.example.json")
    state = empty()
    for row in (examples[0], examples[-1]):
        note = extract(row["user"], row["answer"])
        note["topic"] = "虚构样例｜" + note["topic"]
        _, uid = enqueue(state, rules, row["session"], row["date"], row["user"], note)
        item = state["pending"][uid]
        _, result = append(item.copy(), TARGET, lambda: None)
        print(result, row["date"], flush=True)
        if append(item.copy(), TARGET, lambda: None)[1] != "跳过":
            raise ValueError("未通过重复写入检查。")
        print("回读与重复执行通过", flush=True)
    if args.verify_search:
        check_search(url)


if __name__ == "__main__":
    run()
