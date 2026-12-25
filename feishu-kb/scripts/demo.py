"""从虚构问答构造与本机会话相同的增量输入，不访问真实历史或飞书。"""

import json
import sqlite3
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory


# 把模拟问答追加到独立的测试目录，保留跨日会话和一条不应采集的工具消息。
def simulate(home, project, rows):
    folder = home / "sessions"
    folder.mkdir(exist_ok=True)
    db = sqlite3.connect(home / "state_demo.sqlite")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS threads
                   (id PRIMARY KEY, rollout_path, cwd, source, thread_source, agent_role, archived)""")
        for row in rows:
            sid = row["session"]
            path = folder / f"rollout-{sid}.jsonl"
            db.execute("INSERT OR IGNORE INTO threads VALUES (?,?,?,'cli',NULL,NULL,0)", (sid, str(path), project))
            records = []
            if not path.exists():
                records.append(("session_meta", dict(id=sid, cwd=project)))
            records.extend([
                ("event_msg", dict(type="user_message", message=row["user"])),
                ("response_item", dict(type="function_call_output", output="测试工具输出")),
                ("response_item", dict(type="message", role="assistant", phase="final_answer",
                                       content=[dict(type="output_text", text=row["answer"])])),
            ])
            with path.open("a", encoding="utf-8") as f:
                for kind, payload in records:
                    print(json.dumps(dict(timestamp=row["date"] + "T09:00:00+08:00",
                                          type=kind, payload=payload)), file=f)
        db.commit()
    finally:
        db.close()


# 演示离线补跑、排除、跨会话重复、跨天更正与无变化重跑。
def run():
    from capture import BASE, empty, preview, report, rules_from, scan
    examples = json.loads((BASE / "examples.json").read_text(encoding="utf-8-sig"))
    with TemporaryDirectory() as temp:
        home, state = Path(temp), empty()
        project = str(home / "模拟项目")
        rules = rules_from(BASE / "rules.example.json")
        rules.update(projects=[project], since="2026-12-20", auto=["技术"])
        print("仅用虚构数据，自动保存只展示分流结果。")
        for label, rows in (("离线补跑", examples[:-1]), ("跨天更正", examples[-1:]), ("原样复跑", [])):
            simulate(home, project, rows)
            previous = set(state["pending"])
            counts = Counter()
            print("\n" + label)
            scan(state, rules, home, counts, verbose=True)
            report(counts)
            for uid, item in state["pending"].items():
                if uid not in previous:
                    preview(uid, item, True)
