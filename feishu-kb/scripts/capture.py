"""个人知识库对话采集。demo 完全离线，真实处理默认关闭。"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from archive import ROOT, key, load, save
from notes import append, event_id, fields, fingerprint, lines
from turns import BEIJING, OPTOUT, blocked, extract, read_turns, sources

BASE = Path(__file__).resolve().parents[1]
HOME = Path.home() / ".codex"
DIR = ROOT / "capture"
RULES = DIR / "rules.json"
STATE = DIR / "state.dat"
LABELS = {"现象", "最初判断", "排查方法", "验证状态", "可复用经验", "下一步", "更正原因",
          "用户描述", "助手建议", "原话", "想法", "进度", "适用条件", "来源链接"}
COUNTS = ("新增", "补充", "待确认", "跳过", "失败", "预备自动保存")


# 只接受完整授权，防止配置拼错后意外扩大采集和发布范围。
def rules_from(path):
    rules = json.loads(path.read_text(encoding="utf-8-sig"))
    for field in ("projects", "exclude_sessions", "exclude_words", "auto"):
        values = rules[field]
        if not isinstance(values, list) or not all(isinstance(s, str) and s.strip() for s in values):
            raise ValueError("规则列表无效。")
    if (set(rules["auto"]) - {"技术", "创作"} or type(rules["publish_map"]) is not bool
            or any(not Path(p).is_absolute() for p in rules["projects"])):
        raise ValueError("请核对项目绝对路径、自动类别和地图开关。")
    if rules["projects"]:
        date.fromisoformat(rules["since"])
    routes = rules["targets"]
    if not isinstance(routes, dict) or not all(isinstance(p, list) and p and
            all(isinstance(t, str) and t.strip() for t in p) for p in routes.values()):
        raise ValueError("目标必须是从私人根目录开始的标题数组。")
    return rules


# 只保留最小进度、候选摘要及已完成记录的标识和地址。
def empty():
    return dict(offsets={}, pending={}, done={}, events={}, excluded=[], sync=False)


# 严格检查写入字段，原话不能混入整理内容。
def validate(note, rules):
    if (not isinstance(note, dict) or note.get("category") not in rules["targets"]
            or not note.get("topic") or not fields(note) or set(note) - LABELS - {"category", "topic"}
            or ("原话" in note and len(fields(note)) != 1)):
        raise ValueError("笔记字段无效。")
    for label, value in note.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 500 or len(value.splitlines()) != 1:
            raise ValueError("笔记应使用简短、非空的单行字段。")
        if label == "来源链接":
            if not re.fullmatch(r"https://[\w-]+\.feishu\.cn/(wiki|docx)/[\w-]+", value):
                raise ValueError("仅接受明确允许引用的飞书原文链接。")
        elif blocked(value, rules) or OPTOUT.search(value):
            raise ValueError("笔记含排除内容。")


# 只有授权项目里的明确实测方法可进入自动队列，猜测和决策始终留待确认。
def automatic(note, rules):
    status = note.get("验证状态", "")
    return bool(note["category"] in rules["auto"] and "排查方法" in note
                and re.search(r"用户反馈｜.*(实测|复测|验证通过|已验证)", status)
                and not re.search(r"未|不|没|待|猜|怀疑|可能|建议|[?？]|推测|更正|失败", " ".join(note.values())))


# 来源用于防止手动保存后再采集，内容指纹用于跨会话去重。
def enqueue(state, rules, sid, when, source, note, project=""):
    uid = key(sid + "\n" + source.strip())[:24]
    pending, done = state["pending"], state["done"]
    if sid in state["excluded"] + rules["exclude_sessions"]:
        return "跳过", "会话已排除"
    if uid in done:
        return "跳过", done[uid] or "来源已拒绝"
    validate(note, rules)
    digest = fingerprint(note)
    if uid in pending:
        return "跳过", uid
    if digest in done:
        return "跳过", done[digest] or "内容已拒绝"
    if any(fingerprint(i["note"]) == digest for i in pending.values()):
        return "跳过", "内容重复，已有候选"
    auto = bool(project and automatic(note, rules))
    pending[uid] = dict(sid=sid, date=when, note=note, project=project, auto=auto,
                        target=rules["targets"][note["category"]])
    return ("预备自动保存" if auto else "待确认"), uid


# 撤回整段会话的未发布候选，不删除用户已经保存的原文。
def exclude(state, sid):
    if sid not in state["excluded"]:
        state["excluded"].append(sid)
    state["pending"] = {uid: i for uid, i in state["pending"].items() if i["sid"] != sid}
    state["offsets"].pop(sid, None)


# 每个会话成功处理后才提交游标，新增的排除指令优先于此前所有候选。
def scan(state, rules, home, counts, verbose=False):
    if not rules["projects"]:
        print("未授权任何项目，未读取历史会话。")
        return
    excluded = set(rules["exclude_sessions"] + state["excluded"])
    for sid, project, path in sources(home, rules, excluded):
        try:
            turns, stop, opted_out = read_turns(path, sid, project, rules["since"], state["offsets"].get(sid, 0))
        except (OSError, ValueError, KeyError, TypeError):
            counts["失败"] += 1
            print("会话读取失败，保留进度", key(sid)[:12])
            continue
        if opted_out:
            exclude(state, sid)
            counts["跳过"] += 1
            continue
        for when, user, answer in turns:
            reason = "排除或无复用价值"
            result = "跳过"
            if not blocked(user + "\n" + answer, rules):
                note = extract(user, answer)
                if note and all(len(value) <= 500 for value in note.values()):
                    result, reason = enqueue(state, rules, sid, when, user, note, project)
            counts[result] += 1
            if verbose:
                print(result, reason)
        state["offsets"][sid] = stop


# 复核最新授权和候选目标，避免更改配置后旧候选被转投其他页面。
def allowed(item, state, rules):
    project = item["project"]
    return (item["sid"] not in state["excluded"] + rules["exclude_sessions"]
            and (not project or (project in rules["projects"] and item["date"] >= rules["since"]))
            and item["target"] == rules["targets"].get(item["note"]["category"]))


# 列表默认不显示正文，只对用户指定的候选展示整理结果。
def preview(uid, item, detail=False):
    print(uid, item["date"], " / ".join(item["target"]),
          "已有实测且类别获准" if item["auto"] else "需确认内容及范围")
    if detail:
        print(*lines(item)[:-1], sep="\n")


# 对已保存或已拒绝的来源记账，清除候选正文。
def finish(state, uid, item, url=""):
    note = item["note"]
    state["done"][uid] = state["done"][fingerprint(note)] = url
    if url:
        eid = event_id(note)
        state["events"][uid] = dict(event=eid, date=item["date"], url=url)
        state["sync"] = True
    del state["pending"][uid]


# 写前记住版本和目标，回读成功后立即落盘。失败项在下次写入前先核对。
def deliver(state, rules, uid, counts, persist):
    item = state["pending"][uid]
    if not allowed(item, state, rules):
        raise ValueError("来源已排除或目录已变化。")
    validate(item["note"], rules)
    try:
        url, result = append(item, item["target"], persist)
    except (OSError, ValueError, RuntimeError, KeyError, ET.ParseError) as exc:
        counts["失败"] += 1
        print("已保留候选", uid, str(exc) if type(exc) is ValueError else type(exc).__name__)
        return
    finish(state, uid, item, url)
    persist()
    counts[result] += 1
    print(result, url)


# 重试同步时不再写笔记。地图发布继续使用单独的开关。
def refresh(state, rules, counts, persist):
    if not state["sync"]:
        return
    try:
        import kb
        kb.sync(rules["publish_map"])
    except (OSError, ImportError, ValueError, RuntimeError, KeyError, ET.ParseError, SystemExit):
        counts["失败"] += 1
        print("原文已保存，索引或地图同步待重试。")
        return
    state["sync"] = False
    persist()


# 周月复盘按发生日期和专题合并，保留范围内最后一次证据的链接。
def review(state, start, end):
    latest = {}
    for item in sorted(state["events"].values(), key=lambda e: e["date"]):
        if start <= item["date"] <= end:
            latest[item["event"]] = item
    for event, item in latest.items():
        print(event, item["date"], item["url"])
    print(f"合计 {len(latest)} 个专题。")


# 入库清单只给数量和写入结果，不输出对话或候选正文。
def report(counts):
    print("  ".join(f"{name} {counts[name]}" for name in COUNTS))


# 当前对话只接受标准输入中的单条整理稿，原消息只用于生成来源指纹。
def draft(state, rules, sid, data):
    source = data["source"]
    when = data.get("date", datetime.now(BEIJING).date().isoformat())
    date.fromisoformat(when)
    if not isinstance(source, str) or not source.strip() or OPTOUT.search(source):
        raise ValueError("来源为空或会话已要求排除。")
    note = data["note"]
    if "原话" in note and note["原话"] not in source:
        raise ValueError("原话必须逐字来自指定消息。")
    result, uid = enqueue(state, rules, sid, when, source, note)
    if uid in state["pending"]:
        if state["pending"][uid]["note"] != note:
            raise ValueError("该来源已有不同候选，请先查看原候选。")
        preview(uid, state["pending"][uid], True)
    else:
        print(result, uid)


# 确认当前版本后才允许发送，方法模式在任何网络操作前去除其他内容。
def choose(state, rules, uid, decision, counts, persist):
    if uid in state["done"]:
        print("已处理", state["done"][uid] or "已跳过")
        return
    if uid not in state["pending"]:
        raise ValueError("候选不存在。")
    item = state["pending"][uid]
    if decision == "跳过":
        if "revision" in item:
            raise ValueError("有未核实的写入，请先回读。")
        finish(state, uid, item)
        persist()
        counts["跳过"] += 1
        return
    if decision == "只记方法":
        note = item["note"]
        if "排查方法" not in note or ("revision" in item and len(fields(note)) != 1):
            raise ValueError("缺少独立的方法字段或已有未核实的写入。")
        state["done"][fingerprint(note)] = ""
        item["note"] = {k: note[k] for k in ("category", "topic", "排查方法")}
    item["auto"] = False
    persist()
    deliver(state, rules, uid, counts, persist)


# 预演只更新本机队列。自动执行时重新核对授权，读入有缺口则暂停本轮写入。
def daily(state, rules, write, counts, persist):
    scan(state, rules, HOME, counts)
    persist()
    if write and not counts["失败"]:
        for uid, item in list(state["pending"].items()):
            if (item["auto"] and allowed(item, state, rules) and automatic(item["note"], rules)
                    and item["sid"] != os.getenv("CODEX_THREAD_ID")):
                deliver(state, rules, uid, counts, persist)
        counts["预备自动保存"] = sum(i["auto"] for i in state["pending"].values())


# 同一用户的交互命令和每日采集共用一个锁，避免并发覆盖处理进度。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("demo", "init", "draft", "exclude", "retry-sync"):
        sub.add_parser(name)
    sub.add_parser("pending").add_argument("uid", nargs="?")
    choice = sub.add_parser("choose")
    choice.add_argument("uid")
    choice.add_argument("decision", choices=["保存", "只记方法", "跳过"])
    sub.add_parser("daily").add_argument("--write", action="store_true")
    period = sub.add_parser("review")
    period.add_argument("start", type=date.fromisoformat)
    period.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    if args.action == "demo":
        from demo import run
        run()
        return
    if args.action == "init":
        DIR.mkdir(parents=True, exist_ok=True)
        if not RULES.exists():
            shutil.copyfile(BASE / "rules.example.json", RULES)
        rules = rules_from(RULES)
        print(RULES, "历史项目数", len(rules["projects"]), "自动类别数", len(rules["auto"]),
              "发布地图", rules["publish_map"])
        return
    if not RULES.exists():
        parser.error("请先执行 init 创建本机规则。")
    import msvcrt
    with (DIR / "capture.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        rules = rules_from(RULES)
        state = load(STATE) if STATE.exists() else empty()
        counts = Counter()

        # 复用已有的 Windows 用户加密和原子替换。
        def persist():
            save(STATE, state)

        if args.action in ("draft", "exclude"):
            sid = os.getenv("CODEX_THREAD_ID")
            if not sid:
                parser.error("请在当前 Codex 会话中执行。")
            if args.action == "exclude":
                exclude(state, sid)
                print("已排除本次对话。")
            else:
                draft(state, rules, sid, json.load(sys.stdin))
            persist()
            return
        if args.action == "pending":
            for uid, item in state["pending"].items():
                if (not args.uid or args.uid == uid) and allowed(item, state, rules):
                    validate(item["note"], rules)
                    preview(uid, item, bool(args.uid))
            return
        if args.action == "review":
            review(state, args.start.isoformat(), args.end.isoformat())
            return
        if args.action == "daily":
            daily(state, rules, args.write, counts, persist)
        if args.action == "choose":
            choose(state, rules, args.uid, args.decision, counts, persist)
        if (args.action == "retry-sync" or (args.action == "daily" and args.write)
                or (args.action == "choose" and args.decision != "跳过")):
            refresh(state, rules, counts, persist)
        report(counts)
        if counts["失败"]:
            sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as exc:
        sys.exit(str(exc) if isinstance(exc, (RuntimeError, ValueError)) and not isinstance(exc, json.JSONDecodeError)
                 else f"采集停止，请核对规则、输入、用户身份和进程锁。{type(exc).__name__}")
