"""只从获准项目读取新增的用户消息和最终答复。"""

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING = timezone(timedelta(hours=8))
OPTOUT = re.compile(r"(?:这次|本次|这个|整[个段])?(?:对话|会话|聊天).{0,5}(?:不要|不许|禁止|别|不)(?:记录|保存|采集|入库)")
PRIVATE = re.compile(r"密码|口令|密钥|令牌|凭据|token\b|password|secret|api[_ -]?key|bearer |sk-"
                     r"|客户|保密|公司|源代码|机密|内部资料|[\w.+-]+@[\w.-]+|\b1[3-9]\d{9}\b"
                     r"|https?://|[a-z]:[\\/]|[a-zA-Z0-9_-]{24,}|\x60\x60\x60|#include|[{};]|<image|!\["
                     r"|健康|就医|过敏|病历|睡眠|饮食|健身|运动|私人生活|家人|隐私", re.I)
REPORT = re.compile(r"^(\s*#*\s*)(Automation:|自动化[:：]|每日入库清单|飞书个人[周月]复盘|知识库每日采集)", re.I)


# 排除整轮高风险内容，避免在日志或候选里留下片段。
def blocked(text, rules):
    return PRIVATE.search(text) or any(w.casefold() in text.casefold() for w in rules["exclude_words"])


# 项目路径完全匹配，在打开会话前过滤子代理、自动任务及排除项。
def sources(home, rules, excluded):
    files = list(home.glob("state_*.sqlite"))
    if len(files) != 1:
        raise ValueError("无法唯一定位 Codex 会话目录数据库。")
    db = sqlite3.connect(files[0].as_uri() + "?mode=ro", uri=True)
    try:
        for project in rules["projects"]:
            rows = db.execute(
                """SELECT id, rollout_path FROM threads WHERE cwd = ? COLLATE NOCASE
                   AND source IN ('cli','vscode','appServer','desktop')
                   AND coalesce(thread_source,'') NOT LIKE '%automation%'
                   AND agent_role IS NULL AND archived=0""", (project,))
            for sid, filename in rows:
                if sid in excluded or sid == os.getenv("CODEX_THREAD_ID"):
                    continue
                path = Path(filename).resolve()
                if not path.is_relative_to((home / "sessions").resolve()) or not path.name.endswith(f"-{sid}.jsonl"):
                    raise ValueError("会话路径不符合本机目录约定，已停止读取。")
                yield sid, project, path
    finally:
        db.close()


# 把带时区的消息时间转换为北京时间的发生日期。
def day(timestamp):
    when = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if not when.tzinfo:
        raise ValueError("缺少时区。")
    return when.astimezone(BEIJING).date().isoformat()


# 从上个完整轮次接着读，半行和未完成轮次留给下一次，不把工具结果或过程说明当答复。
def read_turns(path, sid, project, since, offset):
    turns, user, stop = [], None, offset
    with path.open("rb") as stream:
        header = json.loads(stream.readline())
        meta = header["payload"]
        if (header["type"] != "session_meta" or meta["id"] != sid or
                Path(meta["cwd"]) != Path(project) or "automation" in str(meta.get("source", "")).lower()):
            raise ValueError("会话头与授权范围不符。")
        if offset > path.stat().st_size:
            raise ValueError("会话文件变短，需核对进度。")
        if offset:
            stream.seek(offset)
        while line := stream.readline():
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            p = row["payload"]
            kind = p.get("type")
            if row["type"] == "turn_context" and Path(p.get("cwd", project)) != Path(project):
                raise ValueError("会话切换了项目。")
            if row["type"] == "event_msg" and kind == "user_message":
                message = p["message"].strip()
                if OPTOUT.search(message) or REPORT.match(message):
                    return [], stop, True
                user = message if day(row["timestamp"]) >= since else None
                if p.get("images") or p.get("local_images"):
                    user = None
            elif user and row["type"] == "event_msg" and kind == "turn_aborted":
                user = None
            elif user and row["type"] == "response_item" and kind == "message" and (
                    p.get("role") == "assistant" and p.get("phase") == "final_answer"):
                answer = "\n".join(c["text"] for c in p["content"] if c["type"] == "output_text")
                turns.append((day(row["timestamp"]), user, answer.split("<oai-mem-citation>")[0].strip()))
                user = None
            if not user:
                stop = stream.tell()
    return turns, stop, False


# 从短句中提取用户证据与助手方法，证据不足时保留为待核对。
def extract(user, answer):
    category = next((name for name, pattern in (
        ("决定", "职业|人生|长期目标|决定|辞职|跳槽"),
        ("想法", "副业|产品想法|个人思考|创业"),
        ("工作", "项目进度|阶段成果|现场验收|联调|交付"),
        ("日记", "工作日志|日记"),
        ("创作", "提示词|自动化|创作|Codex|写作"),
        ("技术", "标定|相机|图像|光学|算法|机械轴|视觉|实验|排查|校准|曝光|焦距|坐标|测量"),
    ) if re.search(pattern, user + "\n" + answer, re.I)), None)
    if not category or REPORT.match(answer) or re.search("保存项目进度|保存进度|只保留原话|只记方法|不要记录", user):
        return None
    lines = [s.strip(" -*#") for s in re.split(r"[\n。]", answer) if s.strip(" -*#")]
    method = next((s for s in lines if re.search(r"排查方法|实验方法|步骤|先.+再|分别.+记录|做法", s)), "")
    evidence = next((s.strip() for s in re.split(r"[\n。]", user)
                     if re.search("实测|实验证实|验证通过|已验证|更正|复测|测试结果", s)), "")
    if not method and not evidence and category == "技术" and not re.search("怀疑|待验证|推测|可能是", answer):
        return None
    topic = re.split(r"[，,。？！?\n：:]", user)[0].strip(" #*")[:48]
    if not topic or not answer or len(user) > 500 or len(answer) > 1600:
        return None
    note = dict(category=category, topic=topic)
    if evidence:
        note["验证状态"] = "用户反馈｜" + evidence
    else:
        note["用户描述"] = " ".join(user.splitlines())
        if category == "技术":
            note["验证状态"] = "待验证，尚无用户实测依据"
    if method and category in ("技术", "创作"):
        note["排查方法"] = re.sub(r"^(?:排查方法|实验方法|步骤|做法)[:：]\s*", "", method) + "。"
    elif lines and not lines[0].startswith(("下一步：", "最初判断：", "可复用经验：", "更正原因：")):
        note["助手建议"] = lines[0]
    for line in lines:
        if line.startswith(("下一步：", "最初判断：", "可复用经验：", "更正原因：")):
            label, value = line.split("：", 1)
            if value.strip():
                note[label] = value
    return note
